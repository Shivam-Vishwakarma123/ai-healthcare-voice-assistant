import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.rate_limit import enforce_rate_limit
from app.auth.security import _as_utc, get_current_user, require_roles
from app.core.config import settings
from app.core.database import get_db
from app.core.upload_security import safe_download_filename
from app.models.billing import Invoice, Payment, PaymentWebhookEvent, Refund
from app.models.providers import Appointment, Doctor, Hospital
from app.models.user import User
from app.services.audit_service import record_audit
from app.services.appointment_payment_eligibility import appointment_payment_block_reason
from app.services.notification_service import notify_user
from app.services.outbox_service import drain_notification_outbox
from app.services.payment_service import PaymentProviderError, PaymentService, RazorpayPaymentService
from app.services.pdf_report_service import generate_invoice_pdf, generate_payment_receipt_pdf
from app.services.sla_service import mark_paid_appointment_pending_acceptance

router = APIRouter(prefix="/billing", tags=["Billing"])
logger = logging.getLogger(__name__)


# Instantiates a configured Razorpay payment service client using current application settings.
def _payment_service() -> PaymentService:
    return RazorpayPaymentService(
        settings.razorpay_key_id,
        settings.razorpay_key_secret,
        settings.razorpay_api_base_url,
    )


# Validates request data for issuing a medical invoice to a patient or appointment.
class InvoiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int = Field(gt=0)
    hospital_id: int | None = Field(default=None, gt=0)
    appointment_id: int | None = Field(default=None, gt=0)
    description: str = Field(min_length=2, max_length=240)
    amount_minor: int | None = Field(default=None, gt=0, le=100_000_000)

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Description must contain at least 2 non-space characters.")
        return value

    @model_validator(mode="after")
    def require_amount_for_service(self):
        if self.appointment_id is None and self.amount_minor is None:
            raise ValueError("A service invoice must specify an amount.")
        return self


# Serializes medical invoice details, settlement status, and timestamps.
class InvoiceRead(BaseModel):
    id: int
    invoice_number: str
    description: str
    amount_minor: int
    currency: str
    status: str
    appointment_id: int | None
    created_at: datetime
    paid_at: datetime | None

    model_config = {"from_attributes": True}


# Specifies the invoice identifier to initiate a payment checkout session.
class CheckoutCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_id: int = Field(gt=0)


# Returns payment gateway checkout parameters and order credentials for client SDKs.
class CheckoutOrder(BaseModel):
    order_id: str
    key_id: str | None = None
    amount_minor: int
    currency: str
    invoice_number: str
    description: str
    mode: str


# Encapsulates Razorpay signature verification parameters returned after client payment.
class CheckoutVerify(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_id: int = Field(gt=0)
    razorpay_order_id: str = Field(min_length=1, max_length=80)
    razorpay_payment_id: str = Field(min_length=1, max_length=80)
    razorpay_signature: str = Field(min_length=1, max_length=256)


# Carries the user-chosen outcome for a simulated demo payment transaction.
class DemoCheckoutComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(min_length=1, max_length=80)
    outcome: Literal["success", "failed", "cancelled"]


# Returns the resulting invoice and payment status following a demo checkout execution.
class DemoPaymentResult(BaseModel):
    invoice_id: int
    invoice_number: str
    invoice_status: str
    payment_id: int
    transaction_id: str
    payment_status: str
    amount_minor: int
    currency: str
    demo: Literal[True] = True


# Validates refund creation requests including payment reference and clinical justification.
class RefundCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_id: int = Field(gt=0)
    amount_minor: int = Field(gt=0, le=100_000_000)
    reason: str = Field(min_length=3, max_length=500)


# Serializes refund transaction status, amounts, and audit timestamps.
class RefundRead(BaseModel):
    id: int
    payment_id: int
    provider_refund_id: str | None
    amount_minor: int
    currency: str
    status: str
    reason: str
    created_at: datetime

    model_config = {"from_attributes": True}


# Formats an invoice and payment record into a client-facing checkout order model.
def _checkout_order(invoice: Invoice, payment: Payment) -> CheckoutOrder:
    return CheckoutOrder(
        order_id=payment.provider_order_id,
        key_id=settings.razorpay_key_id if settings.payment_mode in {"live", "test"} else None,
        amount_minor=invoice.amount_minor,
        currency=invoice.currency,
        invoice_number=invoice.invoice_number,
        description=invoice.description,
        mode=settings.payment_mode,
    )


# Enforces that the current authenticated user possesses clinical or administrative staff permissions.
def _require_staff(user: User) -> None:
    if user.role not in {"hospital_staff", "hospital_admin", "platform_admin"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Clinic staff access is required.")


# Exposes payment gateway mode, test status, and checkout capabilities to frontend clients.
@router.get("/config")
def billing_config(_: User = Depends(get_current_user)):
    provider_checkout_enabled = (
        settings.payment_mode in {"live", "test"}
        and bool(settings.razorpay_key_id and settings.razorpay_key_secret)
    )
    demo_payment_enabled = settings.payment_mode == "demo"
    return {
        "payment_mode": settings.payment_mode,
        "online_payment_enabled": provider_checkout_enabled,
        "provider_checkout_enabled": provider_checkout_enabled,
        "provider_test_mode": provider_checkout_enabled and settings.razorpay_key_id.startswith("rzp_test_"),
        "demo_payment_enabled": demo_payment_enabled,
        "checkout_enabled": provider_checkout_enabled or demo_payment_enabled,
    }


# Lists medical invoices scoped to patient ownership or hospital staff facility boundaries.
@router.get("/invoices", response_model=list[InvoiceRead])
def list_invoices(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = select(Invoice).order_by(Invoice.created_at.desc(), Invoice.id.desc())
    if user.role == "patient":
        query = query.where(Invoice.owner_user_id == user.id)
    elif user.role in {"hospital_staff", "hospital_admin"}:
        query = query.where(Invoice.hospital_id == user.hospital_id)
    elif user.role != "platform_admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access invoices.")
    invoices = list(db.scalars(query).all())
    record_audit(db, request, "billing.invoice_list", actor=user, details={"count": len(invoices)})
    db.commit()
    return invoices


# Generates and downloads a print-ready binary PDF invoice with hospital details and fee breakdowns.
@router.get("/invoices/{invoice_id}/pdf")
def download_invoice_pdf(
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    invoice = db.get(Invoice, invoice_id)
    if not invoice:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invoice not found.")

    if user.role == "patient" and invoice.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied: You can only access your own invoices.")
    elif user.role in {"hospital_staff", "hospital_admin"} and invoice.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied: Invoice belongs to another facility.")
    elif user.role not in {"patient", "hospital_staff", "hospital_admin", "platform_admin"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions to download invoices.")

    patient_user = db.get(User, invoice.owner_user_id)
    hospital = db.get(Hospital, invoice.hospital_id) if invoice.hospital_id else None

    doctor_name = None
    appt_ref = None
    if invoice.appointment_id:
        appt = db.get(Appointment, invoice.appointment_id)
        if appt:
            appt_ref = str(appt.id)
            doc = db.get(Doctor, appt.doctor_id)
            if doc:
                doctor_name = doc.full_name

    pdf_bytes = generate_invoice_pdf(
        invoice_number=invoice.invoice_number,
        created_at=invoice.created_at,
        patient_name=patient_user.full_name if patient_user else "Patient",
        patient_email=patient_user.email if patient_user else "",
        hospital_name=hospital.name if hospital else "CareVoice Clinical Network",
        hospital_address=f"{hospital.address}, {hospital.city}, {hospital.state}" if hospital and hospital.address else (f"{hospital.city}, {hospital.state}" if hospital else "CareVoice Health Network"),
        description=invoice.description,
        amount_minor=invoice.amount_minor,
        currency=invoice.currency,
        status=invoice.status,
        paid_at=invoice.paid_at,
        appointment_reference=appt_ref,
        doctor_name=doctor_name,
    )

    record_audit(db, request, "billing.invoice.pdf_download", actor=user, resource_type="invoice", resource_id=invoice.id)
    db.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="invoice-{safe_download_filename(invoice.invoice_number, str(invoice.id))}.pdf"'},
    )


def _build_invoice_receipt_pdf_response(
    invoice_id: int,
    request: Request,
    db: Session,
    user: User,
    *,
    title_uses_invoice_number: bool = True,
) -> Response:
    invoice = db.get(Invoice, invoice_id)
    if not invoice:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invoice not found.")

    if user.role == "patient" and invoice.owner_user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied: You can only access your own payment receipts.")
    elif user.role in {"hospital_staff", "hospital_admin"} and invoice.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied: Receipt belongs to another facility.")
    elif user.role not in {"patient", "hospital_staff", "hospital_admin", "platform_admin"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions to download receipts.")

    if invoice.status not in {"paid", "partially_refunded", "refunded"}:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Payment receipt is available only for paid, partially refunded, or refunded invoices.",
        )

    payment = db.scalar(
        select(Payment)
        .where(Payment.invoice_id == invoice.id, Payment.status.in_(["paid", "partially_refunded", "refunded"]))
        .order_by(Payment.updated_at.desc(), Payment.id.desc())
    )
    if not payment:
        payment = db.scalar(
            select(Payment)
            .where(Payment.invoice_id == invoice.id)
            .order_by(Payment.updated_at.desc(), Payment.id.desc())
        )

    refund_rows = (
        list(
            db.scalars(
                select(Refund)
                .where(Refund.payment_id == payment.id)
                .order_by(Refund.created_at.asc(), Refund.id.asc())
            ).all()
        )
        if payment is not None
        else []
    )
    refunded_amount_minor = sum(r.amount_minor for r in refund_rows if r.status == "processed")
    refund_summaries = [
        {
            "reference": r.provider_refund_id or f"REF-{r.id}",
            "amount_minor": r.amount_minor,
            "status": r.status,
            "reason": r.reason,
            "updated_at": r.updated_at or r.created_at,
        }
        for r in refund_rows
    ]

    patient_user = db.get(User, invoice.owner_user_id)
    hospital = db.get(Hospital, invoice.hospital_id) if invoice.hospital_id else None

    doctor_name = None
    appt_ref = None
    if invoice.appointment_id:
        appt = db.get(Appointment, invoice.appointment_id)
        if appt:
            appt_ref = str(appt.id)
            doc = db.get(Doctor, appt.doctor_id)
            if doc:
                doctor_name = doc.full_name

    transaction_id = (
        (payment.provider_payment_id if payment else None)
        or (payment.provider_order_id if payment else None)
        or invoice.invoice_number
    )
    is_demo = (
        payment.provider_order_id.startswith("demo_")
        if payment
        else (settings.payment_mode == "demo")
    )
    is_test_mode = settings.payment_mode == "test" or (
        bool(settings.razorpay_key_id) and settings.razorpay_key_id.startswith("rzp_test_")
    )
    mode_label = "TEST / DEMO MODE" if (is_demo or is_test_mode or settings.payment_mode != "live") else None
    receipt_no = f"REC-{invoice.invoice_number.replace('DEMO-SEED-V1-', '').replace('INV-', '')}"

    pdf_bytes = generate_payment_receipt_pdf(
        receipt_number=receipt_no,
        transaction_id=transaction_id,
        invoice_number=invoice.invoice_number,
        payment_date=invoice.paid_at or invoice.created_at,
        amount_minor=invoice.amount_minor,
        currency=invoice.currency,
        patient_name=patient_user.full_name if patient_user else "Patient",
        patient_email=patient_user.email if patient_user else "",
        hospital_name=hospital.name if hospital else "CareVoice Clinical Network",
        hospital_address=(
            f"{hospital.address}, {hospital.city}, {hospital.state}"
            if hospital and hospital.address
            else (f"{hospital.city}, {hospital.state}" if hospital else "CareVoice Telemedicine")
        ),
        description=invoice.description,
        payment_method="CareVoice Demo Simulator" if is_demo else ("CareVoice Razorpay Test Mode" if is_test_mode else "CareVoice Razorpay Online"),
        is_demo=is_demo,
        appointment_reference=appt_ref,
        doctor_name=doctor_name,
        receipt_status=invoice.status,
        refunds=refund_summaries,
        refunded_amount_minor=refunded_amount_minor,
        mode_label=mode_label,
        receipt_title=(
            f"CareVoice Payment Receipt - {invoice.invoice_number}"
            if title_uses_invoice_number
            else f"CareVoice Payment Receipt - {receipt_no}"
        ),
    )

    record_audit(db, request, "billing.receipt.pdf_download", actor=user, resource_type="invoice", resource_id=invoice.id)
    db.commit()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="receipt-{safe_download_filename(invoice.invoice_number, str(invoice.id))}.pdf"'},
    )


# Generates and downloads a dynamic Payment & Refund Receipt PDF (canonical Sprint 1 route).
@router.get("/invoices/{invoice_id}/receipt/pdf")
def download_invoice_receipt_pdf(
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient", "hospital_staff", "hospital_admin", "platform_admin")),
):
    return _build_invoice_receipt_pdf_response(invoice_id, request, db, user, title_uses_invoice_number=True)


# Generates and downloads an authenticated payment receipt PDF with transaction identifier and refund details.
@router.get("/receipts/{invoice_id}/pdf")
def download_payment_receipt_pdf(
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient", "hospital_staff", "hospital_admin", "platform_admin")),
):
    return _build_invoice_receipt_pdf_response(invoice_id, request, db, user, title_uses_invoice_number=False)


# Lists payment transaction history including appointment doctor metadata and gateway transaction identifiers.
@router.get("/payments")
def list_payments(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = (
        select(Payment, Invoice, Appointment, Doctor, Hospital)
        .join(Invoice, Invoice.id == Payment.invoice_id)
        .outerjoin(Appointment, Appointment.id == Invoice.appointment_id)
        .outerjoin(Doctor, Doctor.id == Appointment.doctor_id)
        .outerjoin(Hospital, Hospital.id == Appointment.hospital_id)
    )
    if user.role == "patient":
        query = query.where(Invoice.owner_user_id == user.id)
    elif user.role in {"hospital_staff", "hospital_admin"}:
        query = query.where(Invoice.hospital_id == user.hospital_id)
    elif user.role != "platform_admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access payment history.")
    return [
        {
            "id": payment.id,
            "invoice_id": invoice.id,
            "invoice_number": invoice.invoice_number,
            "appointment_id": invoice.appointment_id,
            "appointment_status": appointment.status if appointment else None,
            "doctor_name": doctor.full_name if doctor else None,
            "hospital_name": hospital.name if hospital else None,
            "scheduled_for": _as_utc(appointment.scheduled_for) if appointment else None,
            "transaction_id": payment.provider_payment_id or payment.provider_order_id,
            "status": payment.status,
            "amount_minor": invoice.amount_minor,
            "currency": invoice.currency,
            "paid_at": invoice.paid_at,
            "is_demo": payment.provider_order_id.startswith("demo_"),
            "created_at": payment.created_at,
            "updated_at": payment.updated_at,
        }
        for payment, invoice, appointment, doctor, hospital in db.execute(query.order_by(Payment.created_at.desc(), Payment.id.desc())).all()
    ]


# Lists issued refund records filtered according to the caller's role and facility association.
@router.get("/refunds", response_model=list[RefundRead])
def list_refunds(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = select(Refund, Payment, Invoice).join(Payment, Payment.id == Refund.payment_id).join(Invoice, Invoice.id == Payment.invoice_id)
    if user.role == "patient":
        query = query.where(Invoice.owner_user_id == user.id)
    elif user.role in {"hospital_staff", "hospital_admin"}:
        query = query.where(Invoice.hospital_id == user.hospital_id)
    elif user.role != "platform_admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access refund history.")
    return [refund for refund, _, _ in db.execute(query.order_by(Refund.created_at.desc(), Refund.id.desc())).all()]


# Processes an authorized refund request against a captured payment with strict idempotency and balance validation.
@router.post("/refunds", response_model=RefundRead, status_code=status.HTTP_202_ACCEPTED)
async def create_refund(
    payload: RefundCreate,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=16, max_length=128, pattern="^[A-Za-z0-9._:-]+$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in {"hospital_admin", "platform_admin"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Hospital or platform administrator approval is required for refunds.")
    if settings.payment_mode not in {"live", "test"}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Provider refunds are unavailable in demo mode.")
    if settings.appointment_refund_policy == "no_refunds":
        raise HTTPException(status.HTTP_409_CONFLICT, "The configured cancellation policy does not allow refunds.")
    existing = db.scalar(select(Refund).where(Refund.idempotency_key == idempotency_key))
    payment_id = existing.payment_id if existing is not None else payload.payment_id
    payment = db.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment not found.")
    invoice = db.scalar(select(Invoice).where(Invoice.id == payment.invoice_id).with_for_update())
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invoice not found.")
    if user.role == "hospital_admin" and user.hospital_id != invoice.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only refund payments for your hospital.")
    if existing is not None:
        if existing.payment_id != payload.payment_id or existing.amount_minor != payload.amount_minor:
            raise HTTPException(status.HTTP_409_CONFLICT, "Idempotency key was reused for a different refund request.")
        return existing
    if payment.status != "paid" or not payment.provider_payment_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a provider-confirmed captured payment can be refunded.")
    if invoice.appointment_id is not None:
        appointment = db.get(Appointment, invoice.appointment_id)
        if appointment is None or appointment.status != "cancelled":
            raise HTTPException(status.HTTP_409_CONFLICT, "Cancel the linked appointment before requesting a refund.")
    total_processed = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.payment_id == payment.id, Refund.status == "processed")) or 0
    total_pending = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.payment_id == payment.id, Refund.status.in_(["pending", "processing"]))) or 0
    if payload.amount_minor > invoice.amount_minor - total_processed - total_pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Refund exceeds the remaining refundable balance.")
    refund = Refund(
        payment_id=payment.id,
        requested_by_user_id=user.id,
        idempotency_key=idempotency_key,
        amount_minor=payload.amount_minor,
        currency=invoice.currency,
        status="processing",
        reason=payload.reason.strip(),
    )
    db.add(refund)
    try:
        db.flush()
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.scalar(select(Refund).where(Refund.idempotency_key == idempotency_key))
        if existing is not None:
            return existing
        raise HTTPException(status.HTTP_409_CONFLICT, "A refund is already being processed for this request.") from exc
    try:
        provider_refund = await _payment_service().create_refund(
            payment_id=payment.provider_payment_id,
            amount_minor=refund.amount_minor,
            reason=refund.reason,
        )
    except PaymentProviderError as exc:
        # The call may have timed out after provider acceptance. Keep processing
        # and require webhook/reconciliation; never blindly submit a second refund.
        record_audit(db, request, "billing.refund_submission_uncertain", actor=user, hospital_id=invoice.hospital_id, resource_type="refund", resource_id=refund.id)
        db.commit()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Refund outcome is pending provider reconciliation; do not submit another request.") from exc
    refund.provider_refund_id = provider_refund["id"]
    provider_status = provider_refund.get("status")
    refund.status = "processed" if provider_status == "processed" else "pending"
    if refund.status == "processed":
        processed_total = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.payment_id == payment.id, Refund.status == "processed")) or 0
        payment.status = "refunded" if processed_total >= invoice.amount_minor else "partially_refunded"
        invoice.status = payment.status
    record_audit(db, request, "billing.refund_submitted", actor=user, hospital_id=invoice.hospital_id, resource_type="refund", resource_id=refund.id)
    db.commit()
    db.refresh(refund)
    patient_user = db.get(User, invoice.owner_user_id)
    refund_event = "billing.refund.processed" if refund.status == "processed" else "billing.refund.requested"
    if patient_user is not None:
        notify_user(db, patient_user, refund_event, hospital_id=invoice.hospital_id)
    return refund


# Reconciles a refund's status against Razorpay (test/live) or demo ledger idempotently.
@router.post("/refunds/{refund_id}/sync", response_model=RefundRead)
async def sync_refund_status(
    refund_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("hospital_admin", "platform_admin")),
):
    refund = db.scalar(select(Refund).where(Refund.id == refund_id).with_for_update())
    if refund is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Refund not found.")
    payment = db.scalar(select(Payment).where(Payment.id == refund.payment_id).with_for_update())
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Linked payment not found.")
    invoice = db.scalar(select(Invoice).where(Invoice.id == payment.invoice_id).with_for_update())
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Linked invoice not found.")
    if user.role == "hospital_admin" and invoice.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only reconcile refunds for your hospital.")

    previous_status = refund.status
    if settings.payment_mode == "demo":
        if refund.status in {"pending", "processing"}:
            refund.status = "processed"
            if not refund.provider_refund_id:
                refund.provider_refund_id = f"demo_rf_{refund.id}"
    else:
        if not refund.provider_refund_id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This refund has no provider refund reference yet. Reconcile via webhook or Razorpay dashboard.",
            )
        if refund.status != "processed":
            try:
                provider_refund = await _payment_service().fetch_refund(refund.provider_refund_id)
            except PaymentProviderError as exc:
                record_audit(
                    db,
                    request,
                    "billing.refund_sync_failed",
                    actor=user,
                    hospital_id=invoice.hospital_id,
                    resource_type="refund",
                    resource_id=refund.id,
                    details={"provider_refund_id": refund.provider_refund_id},
                )
                db.commit()
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

            provider_payment_id = provider_refund.get("payment_id")
            provider_amount = provider_refund.get("amount")
            if (provider_payment_id and payment.provider_payment_id and provider_payment_id != payment.provider_payment_id) or (
                type(provider_amount) is int and provider_amount != refund.amount_minor
            ):
                raise HTTPException(status.HTTP_409_CONFLICT, "Provider refund details do not match this ledger record.")

            provider_status = str(provider_refund.get("status") or "").strip().lower()
            if provider_status == "processed":
                refund.status = "processed"
            elif provider_status == "failed":
                refund.status = "failed"
            elif provider_status in {"pending", "processing"}:
                refund.status = "pending"

    db.flush()
    processed_total = (
        db.scalar(
            select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
                Refund.payment_id == payment.id,
                Refund.status == "processed",
            )
        )
        or 0
    )
    if processed_total > 0:
        reconciled_invoice_status = "refunded" if processed_total >= invoice.amount_minor else "partially_refunded"
        payment.status = reconciled_invoice_status
        invoice.status = reconciled_invoice_status

    record_audit(
        db,
        request,
        "billing.refund_synced",
        actor=user,
        hospital_id=invoice.hospital_id,
        resource_type="refund",
        resource_id=refund.id,
        details={
            "previous_status": previous_status,
            "new_status": refund.status,
            "invoice_status": invoice.status,
            "mode": settings.payment_mode,
        },
    )
    db.commit()
    db.refresh(refund)

    if refund.status != previous_status:
        patient_user = db.get(User, invoice.owner_user_id)
        if patient_user is not None:
            event_type = (
                "billing.refund.processed"
                if refund.status == "processed"
                else ("billing.refund.failed" if refund.status == "failed" else "billing.refund.requested")
            )
            notify_user(db, patient_user, event_type, hospital_id=invoice.hospital_id)
    return refund


# Retrieves pending hospital appointments that lack an associated invoice for billing creation.
@router.get("/billable-appointments")
def list_billable_appointments(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_staff(user)
    query = (
        select(Appointment, Doctor)
        .join(Doctor, Doctor.id == Appointment.doctor_id)
        .outerjoin(Invoice, Invoice.appointment_id == Appointment.id)
        .where(Invoice.id.is_(None), Appointment.status != "cancelled")
        .order_by(Appointment.scheduled_for.desc(), Appointment.id.desc())
        .limit(100)
    )
    if user.role in {"hospital_staff", "hospital_admin"}:
        query = query.where(Appointment.hospital_id == user.hospital_id)
    return [
        {
            "appointment_id": appointment.id,
            "patient_user_id": appointment.patient_user_id,
            "hospital_id": appointment.hospital_id,
            "doctor_id": doctor.id,
            "doctor_name": doctor.full_name,
            "scheduled_for": appointment.scheduled_for,
            "fee_minor": doctor.fee_minor,
        }
        for appointment, doctor in db.execute(query).all()
    ]


# Creates a new medical invoice for a patient or consultation appointment.
@router.post("/invoices", response_model=InvoiceRead, status_code=status.HTTP_201_CREATED)
def create_invoice(payload: InvoiceCreate, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_staff(user)
    patient = db.get(User, payload.patient_user_id)
    if patient is None or not patient.is_active or patient.role != "patient":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient account not found.")
    hospital_id = user.hospital_id if user.role != "platform_admin" else payload.hospital_id
    appointment = db.get(Appointment, payload.appointment_id) if payload.appointment_id is not None else None
    amount_minor = payload.amount_minor
    if payload.appointment_id is not None:
        if (
            appointment is None
            or appointment.patient_user_id != patient.id
            or appointment.status == "cancelled"
            or (user.role in {"hospital_staff", "hospital_admin"} and appointment.hospital_id != user.hospital_id)
            or (payload.hospital_id is not None and appointment.hospital_id != payload.hospital_id)
        ):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Eligible appointment not found.")
        doctor = db.get(Doctor, appointment.doctor_id)
        if doctor is None or doctor.fee_minor <= 0:
            raise HTTPException(status.HTTP_409_CONFLICT, "The clinician has no billable consultation fee.")
        if amount_minor is not None and amount_minor != doctor.fee_minor:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invoice amount must match the clinician's recorded fee.")
        amount_minor = doctor.fee_minor
        hospital_id = appointment.hospital_id
    if user.role in {"hospital_staff", "hospital_admin"}:
        if payload.hospital_id is not None and payload.hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only create invoices for your hospital.")
        linked_appointment = db.scalar(
            select(Appointment.id).where(
                Appointment.patient_user_id == patient.id,
                Appointment.hospital_id == user.hospital_id,
            ).limit(1)
        )
        if linked_appointment is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient has no care relationship with this hospital.")
    elif hospital_id is not None and db.get(Hospital, hospital_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found.")
    invoice = Invoice(
        owner_user_id=payload.patient_user_id,
        hospital_id=hospital_id,
        appointment_id=appointment.id if appointment is not None else None,
        invoice_number=f"CV-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        description=payload.description.strip(),
        amount_minor=amount_minor,
        currency="INR",
        status="unpaid",
    )
    db.add(invoice)
    try:
        db.flush()
        record_audit(db, request, "billing.invoice_create", actor=user, hospital_id=hospital_id, resource_type="invoice", resource_id=invoice.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This appointment already has an invoice.") from exc
    db.refresh(invoice)
    notify_user(
        db,
        patient,
        "billing.invoice.created",
        hospital_id=invoice.hospital_id,
    )
    return invoice


# Generates or fetches an upcoming consultation invoice initiated directly by the patient.
@router.post("/appointments/{appointment_id}/invoice", response_model=InvoiceRead)
def create_patient_appointment_invoice(
    appointment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create or retrieve the patient-requested consultation invoice for an upcoming visit."""
    if user.role != "patient":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the appointment's patient can request its invoice.")
    appointment = db.scalar(
        select(Appointment)
        .where(Appointment.id == appointment_id, Appointment.patient_user_id == user.id)
        .with_for_update()
    )
    if appointment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Appointment not found.")
    invoice = db.scalar(select(Invoice).where(Invoice.appointment_id == appointment.id).with_for_update())
    if invoice is not None:
        return invoice
    doctor = db.get(Doctor, appointment.doctor_id)
    if doctor is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The clinician for this appointment is unavailable.")
    block_reason = appointment_payment_block_reason(appointment, doctor.fee_minor)
    if block_reason == "past":
        raise HTTPException(status.HTTP_409_CONFLICT, "Past appointments cannot start a new consultation payment.")
    if block_reason == "cancelled":
        raise HTTPException(status.HTTP_409_CONFLICT, "Cancelled appointments cannot start a new consultation payment.")
    if block_reason:
        raise HTTPException(status.HTTP_409_CONFLICT, "This appointment is not eligible for payment.")
    if doctor.fee_minor <= 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "The clinician has no billable consultation fee.")
    invoice = Invoice(
        owner_user_id=user.id,
        hospital_id=appointment.hospital_id,
        appointment_id=appointment.id,
        invoice_number=f"CV-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        description=f"Consultation with {doctor.full_name}",
        amount_minor=doctor.fee_minor,
        currency="INR",
        status="unpaid",
    )
    db.add(invoice)
    try:
        db.flush()
        record_audit(db, request, "billing.patient_appointment_invoice", actor=user, hospital_id=appointment.hospital_id, resource_type="invoice", resource_id=invoice.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        invoice = db.scalar(select(Invoice).where(Invoice.appointment_id == appointment.id))
        if invoice is not None:
            return invoice
        raise HTTPException(status.HTTP_409_CONFLICT, "The consultation invoice could not be created safely.") from exc
    db.refresh(invoice)
    notify_user(db, user, "billing.invoice.created", hospital_id=invoice.hospital_id)
    return invoice


# Voids an unpaid invoice draft; paid/refunded invoices are legally immutable (CGST Sec 36 / Companies Act).
@router.delete("/invoices/{invoice_id}")
def void_invoice(
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("hospital_staff", "hospital_admin", "platform_admin")),
):
    invoice = db.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invoice not found.")
    if user.role in {"hospital_staff", "hospital_admin"} and invoice.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only void invoices for your hospital.")
    if invoice.status in {"paid", "partially_refunded", "refunded"}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Paid or refunded invoices are legally immutable financial records. Issue a refund instead.",
        )
    if invoice.status == "void":
        return {"id": invoice.id, "status": "void", "voided": True}
    invoice.status = "void"
    record_audit(
        db,
        request,
        "billing.invoice.void",
        actor=user,
        hospital_id=invoice.hospital_id,
        resource_type="invoice",
        resource_id=invoice.id,
    )
    db.commit()
    return {"id": invoice.id, "status": "void", "voided": True}


# Initiates a gateway checkout session and creates a tracking payment record.
@router.post("/checkout", response_model=CheckoutOrder)
async def create_checkout(payload: CheckoutCreate, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    enforce_rate_limit(request, f"user:{user.id}", limit=20, window_seconds=60, message="Too many checkout requests. Please wait before retrying.")
    if user.role != "patient":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the invoice owner can start checkout.")
    invoice = db.scalar(
        select(Invoice)
        .where(Invoice.id == payload.invoice_id, Invoice.owner_user_id == user.id)
        .with_for_update()
    )
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invoice not found.")
    if invoice.status != "unpaid":
        raise HTTPException(status.HTTP_409_CONFLICT, "This invoice is not payable in its current status.")
    if type(invoice.amount_minor) is not int or invoice.amount_minor < 100:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Invoice amount must be at least 100 paise (₹1.00).",
        )
    if invoice.appointment_id is not None:
        appointment = db.scalar(
            select(Appointment).where(Appointment.id == invoice.appointment_id).with_for_update()
        )
        doctor = db.get(Doctor, appointment.doctor_id) if appointment is not None else None
        block_reason = appointment_payment_block_reason(
            appointment, doctor.fee_minor if doctor else 0
        ) if appointment is not None else "not_upcoming"
        if block_reason == "past":
            raise HTTPException(status.HTTP_409_CONFLICT, "Past appointments cannot start a new consultation payment.")
        if block_reason == "cancelled":
            raise HTTPException(status.HTTP_409_CONFLICT, "Cancelled appointments cannot start a new consultation payment.")
        if block_reason:
            raise HTTPException(status.HTTP_409_CONFLICT, "This appointment is not eligible for payment.")
    if settings.payment_mode != "demo" and (not settings.razorpay_key_id or not settings.razorpay_key_secret):
        logger.warning("Razorpay checkout requested while provider credentials are missing.")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Online payments are not configured. Set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in .env.",
        )
    existing_order = db.scalar(
        select(Payment)
        .where(Payment.invoice_id == invoice.id, Payment.status == "created")
        .order_by(Payment.created_at.desc(), Payment.id.desc())
        .limit(1)
    )
    if existing_order is not None:
        existing_is_demo = existing_order.provider_order_id.startswith("demo_")
        if settings.payment_mode == "demo" and existing_is_demo:
            if datetime.now(timezone.utc) - _as_utc(existing_order.created_at) <= timedelta(minutes=15):
                return _checkout_order(invoice, existing_order)
            existing_order.status = "expired"
        elif settings.payment_mode in {"live", "test"} and not existing_is_demo:
            return _checkout_order(invoice, existing_order)
        else:
            existing_order.status = "cancelled"

    if settings.payment_mode == "demo":
        payment = Payment(
            invoice_id=invoice.id,
            provider_order_id=f"demo_{uuid.uuid4().hex}",
            status="created",
        )
        db.add(payment)
        db.flush()
        record_audit(
            db,
            request,
            "billing.demo_checkout_create",
            actor=user,
            hospital_id=invoice.hospital_id,
            resource_type="invoice",
            resource_id=invoice.id,
        )
        db.commit()
        db.refresh(payment)
        return _checkout_order(invoice, payment)

    try:
        order_id = await _payment_service().create_order(
            invoice_id=invoice.id,
            receipt=f"cv_{uuid.uuid4().hex}",
            amount_minor=invoice.amount_minor,
            currency=invoice.currency,
            checkout_config_id=settings.razorpay_checkout_config_id or None,
        )
    except PaymentProviderError as exc:
        logger.warning(
            "Razorpay checkout order creation failed (phase=%s, provider_http_status=%s, provider_code=%s, is_test_mode=%s): %s",
            getattr(exc, "error_phase", None),
            getattr(exc, "provider_http_status", None),
            getattr(exc, "provider_code", None),
            bool(settings.razorpay_key_id and settings.razorpay_key_id.startswith("rzp_test_")),
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            detail={
                "message": str(exc),
                "provider_http_status": getattr(exc, "provider_http_status", None),
                "provider_code": getattr(exc, "provider_code", None),
                "provider_reason": getattr(exc, "provider_reason", None),
                "provider_field": getattr(exc, "provider_field", None),
            },
        ) from exc

    payment = Payment(invoice_id=invoice.id, provider_order_id=order_id, status="created")
    db.add(payment)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        existing_order = db.scalar(
            select(Payment)
            .where(Payment.invoice_id == invoice.id, Payment.status == "created")
            .order_by(Payment.created_at.desc(), Payment.id.desc())
            .limit(1)
        )
        if existing_order is not None:
            return _checkout_order(invoice, existing_order)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The checkout order could not be saved safely.") from exc
    record_audit(db, request, "billing.checkout_create", actor=user, hospital_id=invoice.hospital_id, resource_type="invoice", resource_id=invoice.id)
    db.commit()
    return _checkout_order(invoice, payment)


# Simulates patient checkout completion in local demo environments without contacting Razorpay.
@router.post("/demo/complete", response_model=DemoPaymentResult)
def complete_demo_checkout(
    payload: DemoCheckoutComplete,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if settings.payment_mode != "demo":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demo checkout is not enabled.")
    if user.role != "patient":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the invoice owner can complete checkout.")
    attempt = db.scalar(select(Payment).where(Payment.provider_order_id == payload.order_id))
    if attempt is None or not attempt.provider_order_id.startswith("demo_"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demo checkout attempt not found.")
    invoice = db.scalar(
        select(Invoice)
        .where(Invoice.id == attempt.invoice_id, Invoice.owner_user_id == user.id)
        .with_for_update()
    )
    payment = db.scalar(select(Payment).where(Payment.id == attempt.id).with_for_update())
    if invoice is None or payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demo checkout attempt not found.")

    settled_status = {"success": "paid", "failed": "failed", "cancelled": "cancelled"}[payload.outcome]
    if payment.status in {"paid", "failed", "cancelled"}:
        if payment.status != settled_status:
            raise HTTPException(status.HTTP_409_CONFLICT, "This demo attempt was already completed with a different result.")
        return DemoPaymentResult(
            invoice_id=invoice.id,
            invoice_number=invoice.invoice_number,
            invoice_status=invoice.status,
            payment_id=payment.id,
            transaction_id=payment.provider_payment_id or payment.provider_order_id,
            payment_status=payment.status,
            amount_minor=invoice.amount_minor,
            currency=invoice.currency,
        )
    if payment.status != "created":
        raise HTTPException(status.HTTP_409_CONFLICT, "This demo checkout attempt is no longer pending.")
    if datetime.now(timezone.utc) - _as_utc(payment.created_at) > timedelta(minutes=15):
        payment.status = "expired"
        record_audit(
            db,
            request,
            "billing.demo_payment_expired",
            actor=user,
            hospital_id=invoice.hospital_id,
            resource_type="payment",
            resource_id=payment.id,
        )
        db.commit()
        raise HTTPException(status.HTTP_410_GONE, "This demo checkout attempt has expired. Start a new checkout.")
    if invoice.status != "unpaid":
        raise HTTPException(status.HTTP_409_CONFLICT, "This invoice has already been settled.")

    payment.status = settled_status
    payment.provider_payment_id = f"demo_tx_{uuid.uuid4().hex}"
    if payload.outcome == "failed":
        payment.failure_code = "demo_failure"
        payment.failure_description = "The user selected the simulated failure outcome."
    else:
        payment.failure_code = None
        payment.failure_description = None
    if payload.outcome == "success":
        invoice.status = "paid"
        invoice.paid_at = datetime.now(timezone.utc)
        mark_paid_appointment_pending_acceptance(db, invoice=invoice, trigger_tag="demo_paid")
    record_audit(
        db,
        request,
        f"billing.demo_payment_{payload.outcome}",
        actor=user,
        hospital_id=invoice.hospital_id,
        resource_type="payment",
        resource_id=payment.id,
        details={"demo": True, "invoice_id": invoice.id},
    )
    db.commit()
    try:
        drain_notification_outbox(db, limit=15)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Post-payment outbox drain deferred (%s)", type(exc).__name__)
    db.refresh(payment)
    db.refresh(invoice)
    if payload.outcome == "success":
        notify_user(db, user, "billing.payment.captured", hospital_id=invoice.hospital_id)
        if invoice.hospital_id is not None:
            for staff_user in db.scalars(
                select(User).where(
                    User.hospital_id == invoice.hospital_id,
                    User.role == "hospital_staff",
                    User.is_active.is_(True),
                )
            ).all():
                notify_user(db, staff_user, "billing.payment.captured", hospital_id=invoice.hospital_id)
    return DemoPaymentResult(
        invoice_id=invoice.id,
        invoice_number=invoice.invoice_number,
        invoice_status=invoice.status,
        payment_id=payment.id,
        transaction_id=payment.provider_payment_id,
        payment_status=payment.status,
        amount_minor=invoice.amount_minor,
        currency=invoice.currency,
    )


# Verifies Razorpay checkout HMAC signatures and captures the authorized payment transaction.
@router.post("/verify", response_model=InvoiceRead)
async def verify_checkout(payload: CheckoutVerify, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    enforce_rate_limit(request, f"user:{user.id}", limit=20, window_seconds=60, message="Too many payment verification attempts. Please wait before retrying.")
    if user.role != "patient":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the invoice owner can verify checkout.")
    invoice = db.scalar(
        select(Invoice)
        .where(Invoice.id == payload.invoice_id, Invoice.owner_user_id == user.id)
        .with_for_update()
    )
    payment = db.scalar(
        select(Payment)
        .where(Payment.invoice_id == payload.invoice_id, Payment.provider_order_id == payload.razorpay_order_id)
        .with_for_update()
    )
    if invoice is None or payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Checkout order not found.")
    if payment.provider_order_id.startswith("demo_"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Demo attempts must use the demo completion endpoint.")
    if payment.status in {"paid", "partially_refunded", "refunded"}:
        if payment.provider_payment_id == payload.razorpay_payment_id:
            return invoice
        raise HTTPException(status.HTTP_409_CONFLICT, "This order was already verified with another payment.")
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Razorpay verification is not configured.")
    expected = hmac.new(
        settings.razorpay_key_secret.encode(),
        f"{payload.razorpay_order_id}|{payload.razorpay_payment_id}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, payload.razorpay_signature):
        logger.warning("Razorpay payment signature verification failed for invoice_id=%s.", invoice.id)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment signature is invalid.")

    try:
        captured_payment = await _payment_service().fetch_payment(payload.razorpay_payment_id)
    except PaymentProviderError as exc:
        logger.warning("Razorpay payment status verification failed for invoice_id=%s: %s", invoice.id, exc)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    if (
        captured_payment.get("order_id") != payload.razorpay_order_id
        or type(captured_payment.get("amount")) is not int
        or captured_payment.get("amount") != invoice.amount_minor
        or captured_payment.get("currency") != invoice.currency
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Payment details do not match this invoice.")
    if captured_payment.get("status") == "authorized":
        try:
            captured_payment = await _payment_service().capture_payment(
                payment_id=payload.razorpay_payment_id,
                amount_minor=invoice.amount_minor,
                currency=invoice.currency,
            )
        except PaymentProviderError as exc:
            logger.warning("Razorpay payment auto-capture failed for invoice_id=%s: %s", invoice.id, exc)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    if captured_payment.get("status") != "captured":
        raise HTTPException(status.HTTP_409_CONFLICT, "Payment has not been captured yet.")
    if invoice.status == "paid":
        raise HTTPException(status.HTTP_409_CONFLICT, "This invoice has already been paid by another checkout.")
    payment.status = "paid"
    payment.provider_payment_id = payload.razorpay_payment_id
    payment.failure_code = None
    payment.failure_description = None
    invoice.status = "paid"
    invoice.paid_at = datetime.now(timezone.utc)
    mark_paid_appointment_pending_acceptance(db, invoice=invoice, trigger_tag="rzp_verified")
    record_audit(db, request, "billing.payment_verified", actor=user, hospital_id=invoice.hospital_id, resource_type="invoice", resource_id=invoice.id)
    db.commit()
    try:
        drain_notification_outbox(db, limit=15)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Post-verify outbox drain deferred (%s)", type(exc).__name__)
    db.refresh(invoice)
    notify_user(
        db,
        user,
        "billing.payment.captured",
        hospital_id=invoice.hospital_id,
    )
    if invoice.hospital_id is not None:
        for staff_user in db.scalars(
            select(User).where(
                User.hospital_id == invoice.hospital_id,
                User.role == "hospital_staff",
                User.is_active.is_(True),
            )
        ).all():
            notify_user(db, staff_user, "billing.payment.captured", hospital_id=invoice.hospital_id)
    return invoice


# Ingests and processes asynchronous Razorpay payment and refund webhook notifications with HMAC authentication.
@router.post("/webhooks/razorpay", status_code=status.HTTP_204_NO_CONTENT)
async def razorpay_webhook(
    request: Request,
    db: Session = Depends(get_db),
    signature: str | None = Header(default=None, alias="X-Razorpay-Signature"),
    event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
):
    if settings.payment_mode not in {"live", "test"}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Razorpay webhooks are disabled in demo mode.")
    if not settings.razorpay_webhook_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Razorpay webhook verification is not configured.")
    body = await request.body()
    if len(body) > 1_000_000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Webhook payload is too large.")
    expected = hmac.new(settings.razorpay_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Webhook signature is invalid.")
    payload_hash = hashlib.sha256(body).hexdigest()
    try:
        event = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Razorpay webhook payload.") from exc
    if not isinstance(event, dict) or not isinstance(event.get("event"), str):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Razorpay webhook payload.")

    resolved_event_id = event_id or (event.get("id") if isinstance(event.get("id"), str) else None)
    if not resolved_event_id or len(resolved_event_id) > 100:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A valid Razorpay event ID is required.")

    existing_event = db.scalar(
        select(PaymentWebhookEvent).where(PaymentWebhookEvent.provider_event_id == resolved_event_id)
    )
    if existing_event is not None:
        if not hmac.compare_digest(existing_event.payload_sha256, payload_hash):
            raise HTTPException(status.HTTP_409_CONFLICT, "Razorpay event ID was reused with a different payload.")
        return None

    event_type = event["event"]
    payment = None
    invoice = None
    result = "ignored"
    if event_type in {"refund.processed", "refund.failed"}:
        try:
            refund_data = event["payload"]["refund"]["entity"]
            provider_refund_id = refund_data["id"]
            provider_payment_id = refund_data["payment_id"]
            refund_status = refund_data["status"]
            refund_amount = refund_data["amount"]
        except (KeyError, TypeError) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Razorpay refund event payload.") from exc
        refund = db.scalar(select(Refund).where(Refund.provider_refund_id == provider_refund_id).with_for_update())
        if refund is None:
            payment = db.scalar(select(Payment).where(Payment.provider_payment_id == provider_payment_id).with_for_update())
            candidates = list(db.scalars(select(Refund).where(
                Refund.payment_id == payment.id if payment else False,
                Refund.status == "processing",
                Refund.amount_minor == refund_amount,
            ).with_for_update()).all())
            if len(candidates) == 1:
                refund = candidates[0]
                refund.provider_refund_id = provider_refund_id
        if refund is not None:
            payment = db.scalar(select(Payment).where(Payment.id == refund.payment_id).with_for_update())
            if payment is None or payment.provider_payment_id != provider_payment_id or refund_amount != refund.amount_minor:
                raise HTTPException(status.HTTP_409_CONFLICT, "Refund event does not match its payment.")
            if event_type == "refund.processed" and refund_status == "processed":
                refund.status = "processed"
            elif event_type == "refund.failed" and refund_status == "failed":
                refund.status = "failed"
            else:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Refund webhook status does not match its event.")
            result = refund.status
            invoice = db.get(Invoice, payment.invoice_id)
            if invoice is not None and refund.status == "processed":
                processed_total = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.payment_id == payment.id, Refund.status == "processed")) or 0
                payment.status = "refunded" if processed_total >= invoice.amount_minor else "partially_refunded"
                invoice.status = payment.status
                record_audit(db, request, "billing.refund_processed", hospital_id=invoice.hospital_id, resource_type="refund", resource_id=refund.id)
        else:
            result = "unmatched"
    elif event_type in {"payment.captured", "payment.failed", "order.paid"}:
        try:
            payment_data = event.get("payload", {}).get("payment", {}).get("entity")
            order_data = event.get("payload", {}).get("order", {}).get("entity")
            if payment_data:
                order_id = payment_data.get("order_id") or (order_data.get("id") if order_data else None)
                payment_id = payment_data.get("id")
                amount_minor = payment_data.get("amount")
                currency = payment_data.get("currency")
            elif order_data and event_type == "order.paid":
                order_id = order_data.get("id")
                payment_id = None
                amount_minor = order_data.get("amount")
                currency = order_data.get("currency")
            else:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Razorpay payment event payload.")
        except (KeyError, TypeError) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Razorpay payment event payload.") from exc
        if (
            not isinstance(order_id, str)
            or not order_id
            or (payment_id is not None and (not isinstance(payment_id, str) or not payment_id or len(payment_id) > 80))
            or type(amount_minor) is not int
            or not isinstance(currency, str)
        ):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Razorpay payment event fields.")

        payment = db.scalar(
            select(Payment).where(Payment.provider_order_id == order_id).with_for_update()
        )
        if payment is None:
            result = "unmatched"
        else:
            invoice = db.scalar(select(Invoice).where(Invoice.id == payment.invoice_id).with_for_update())
            if invoice is None:
                payment = None
                result = "unmatched"
            elif amount_minor != invoice.amount_minor or currency != invoice.currency:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment event does not match its invoice amount and currency.")
            elif event_type == "payment.failed":
                if payment.status != "paid":
                    payment.status = "failed"
                    if payment_id:
                        payment.provider_payment_id = payment_id
                    error_info = payment_data or {}
                    payment.failure_code = str(error_info.get("error_code") or "")[:80] or None
                    payment.failure_description = str(error_info.get("error_description") or "")[:2000] or None
                    result = "failed"
                else:
                    result = "already_paid"
            elif payment.status in {"paid", "partially_refunded", "refunded"}:
                if payment_id and payment.provider_payment_id and payment.provider_payment_id != payment_id:
                    raise HTTPException(status.HTTP_409_CONFLICT, "Order was already captured with another payment.")
                result = "already_applied"
            else:
                payment.status = "paid"
                if payment_id:
                    payment.provider_payment_id = payment_id
                payment.failure_code = None
                payment.failure_description = None
                if invoice.status != "paid":
                    invoice.status = "paid"
                    invoice.paid_at = datetime.now(timezone.utc)
                    result = "captured"
                    mark_paid_appointment_pending_acceptance(db, invoice=invoice, trigger_tag="rzp_webhook")
                    record_audit(
                        db,
                        request,
                        "billing.webhook_payment_captured",
                        hospital_id=invoice.hospital_id,
                        resource_type="invoice",
                        resource_id=invoice.id,
                    )
                else:
                    result = "review"
                    record_audit(
                        db,
                        request,
                        "billing.webhook_duplicate_invoice_capture",
                        hospital_id=invoice.hospital_id,
                        resource_type="invoice",
                        resource_id=invoice.id,
                    )

    db.add(
        PaymentWebhookEvent(
            provider_event_id=resolved_event_id,
            event_type=event_type[:80],
            payload_sha256=payload_hash,
            payment_id=payment.id if payment else None,
            result=result,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        duplicate = db.scalar(
            select(PaymentWebhookEvent).where(PaymentWebhookEvent.provider_event_id == resolved_event_id)
        )
        if duplicate is not None and hmac.compare_digest(duplicate.payload_sha256, payload_hash):
            return None
        raise HTTPException(status.HTTP_409_CONFLICT, "Razorpay webhook could not be applied safely.") from exc
    except Exception as exc:
        db.rollback()
        logger.error("Failed to commit Razorpay webhook event: %s", type(exc).__name__)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Failed to persist webhook event.") from exc
    if result == "captured" and invoice is not None:
        try:
            drain_notification_outbox(db, limit=15)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("Webhook outbox drain deferred (%s)", type(exc).__name__)
        invoice_owner = db.get(User, invoice.owner_user_id)
        if invoice_owner is not None:
            notify_user(
                db,
                invoice_owner,
                "billing.payment.captured",
                hospital_id=invoice.hospital_id,
            )
    return None
