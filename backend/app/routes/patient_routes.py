from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from app.controllers.patient_controller import patient_controller
from app.auth.security import get_current_user, require_roles
from app.core.database import get_db
from app.models.clinical import PatientAllergy, Prescription
from app.models.patient import Patient
from app.models.security import NotificationDelivery
from app.schemas.patient import (
    PatientCreate,
    PatientNotificationPage,
    PatientNotificationRead,
    PatientRead,
    PatientUpdate,
)
from app.models.user import User
from app.services.audit_service import record_audit
from app.services.pdf_report_service import generate_emergency_health_card_pdf
from app.services.qr_svg_service import generate_qr_svg

router = APIRouter(prefix="/patients", tags=["Patients"])
patient_user = require_roles("patient")

_EVENT_DETAILS = {
    "appointment.scheduled": {
        "title": "Appointment Scheduled",
        "title_hi": "अपॉइंटमेंट तय हुआ",
        "message": "Your healthcare appointment has been successfully scheduled.",
        "message_hi": "आपका स्वास्थ्य अपॉइंटमेंट सफलतापूर्वक तय हो गया है।",
    },
    "appointment.rescheduled": {
        "title": "Appointment Rescheduled",
        "title_hi": "अपॉइंटमेंट का समय बदला",
        "message": "Your appointment time has been updated.",
        "message_hi": "आपके अपॉइंटमेंट का समय बदल दिया गया है।",
    },
    "appointment.cancelled": {
        "title": "Appointment Cancelled",
        "title_hi": "अपॉइंटमेंट रद्द हुआ",
        "message": "Your appointment has been cancelled.",
        "message_hi": "आपका अपॉइंटमेंट रद्द कर दिया गया है।",
    },
    "billing.invoice.issued": {
        "title": "Invoice Issued",
        "title_hi": "चालान जारी हुआ",
        "message": "A new healthcare service invoice has been issued for your visit.",
        "message_hi": "आपकी मुलाक़ात के लिए एक नया सेवा चालान जारी किया गया है।",
    },
    "billing.payment.captured": {
        "title": "Payment Confirmed",
        "title_hi": "भुगतान की पुष्टि",
        "message": "Your payment has been received and verified.",
        "message_hi": "आपका भुगतान प्राप्त और सत्यापित हो गया है।",
    },
    "billing.refund.requested": {
        "title": "Refund Requested",
        "title_hi": "धनवापसी अनुरोध",
        "message": "A refund request has been submitted for review.",
        "message_hi": "समीक्षा के लिए धनवापसी का अनुरोध दर्ज किया गया है।",
    },
    "billing.refund.processed": {
        "title": "Refund Processed",
        "title_hi": "धनवापसी पूरी हुई",
        "message": "Your refund has been processed successfully.",
        "message_hi": "आपकी धनवापसी सफलतापूर्वक पूरी हो गई है।",
    },
    "account.updated": {
        "title": "Account Updated",
        "title_hi": "खाता अपडेट हुआ",
        "message": "Your account details or permissions have been updated.",
        "message_hi": "आपके खाते का विवरण या अनुमतियाँ अपडेट की गई हैं।",
    },
}


# Lists paginated SMS and email notifications delivered to the authenticated patient.
@router.get("/notifications", response_model=PatientNotificationPage)
def list_patient_notifications(
    request: Request,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = select(NotificationDelivery).where(NotificationDelivery.user_id == user.id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    deliveries = db.scalars(
        query.order_by(NotificationDelivery.created_at.desc(), NotificationDelivery.id.desc())
        .offset(skip)
        .limit(limit)
    ).all()

    items = []
    for item in deliveries:
        meta = _EVENT_DETAILS.get(
            item.event_type,
            {
                "title": item.event_type.replace(".", " ").replace("_", " ").title(),
                "title_hi": item.event_type.replace(".", " ").replace("_", " ").title(),
                "message": f"Update regarding {item.event_type}.",
                "message_hi": f"{item.event_type} के संबंध में सूचना।",
            },
        )
        items.append(
            PatientNotificationRead(
                id=item.id,
                event_type=item.event_type,
                channel=item.channel,
                status=item.status,
                created_at=item.created_at,
                title=meta["title"],
                title_hi=meta["title_hi"],
                message=meta["message"],
                message_hi=meta["message_hi"],
            )
        )

    record_audit(db, request, "patient.notifications.list", actor=user, details={"count": len(items)})
    db.commit()
    return PatientNotificationPage(items=items, total=total, limit=limit, offset=skip)


# Registers a new clinical patient demographic profile owned by the authenticated user.
@router.post("/", response_model=PatientRead, status_code=status.HTTP_201_CREATED)
def create_patient(payload: PatientCreate, request: Request, db: Session = Depends(get_db), user: User = Depends(patient_user)):
    patient = patient_controller.create(db, payload, user.id)
    record_audit(db, request, "patient.create", actor=user, resource_type="patient", resource_id=patient.id)
    db.commit()
    return patient


# Lists patient profiles owned by or linked to the calling patient account.
@router.get("/", response_model=list[PatientRead])
def list_patients(request: Request, skip: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db), user: User = Depends(patient_user)):
    patients = patient_controller.list(db, skip, limit, user.id)
    record_audit(db, request, "patient.list", actor=user, details={"count": len(patients)})
    db.commit()
    return patients


# Retrieves the authenticated patient's primary health profile.
@router.get("/me", response_model=PatientRead)
def get_my_patient_profile(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(patient_user),
):
    patient = patient_controller.get_me(db, user.id)
    record_audit(db, request, "patient.me.read", actor=user, resource_type="patient", resource_id=patient.id)
    db.commit()
    return patient


# Updates (or creates) the authenticated patient's primary health profile.
@router.put("/me", response_model=PatientRead)
def upsert_my_patient_profile(
    payload: PatientUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(patient_user),
):
    patient = patient_controller.upsert_me(db, payload, user)
    record_audit(db, request, "patient.me.update", actor=user, resource_type="patient", resource_id=patient.id)
    db.commit()
    return patient


_SEVERITY_ORDER = {"life_threatening": 0, "severe": 1, "moderate": 2, "mild": 3}


def _build_emergency_card_data(db: Session, user: User, *, include_medications: bool = False) -> dict:
    patient = db.scalar(
        select(Patient).where(Patient.owner_user_id == user.id).order_by(Patient.id.asc()).limit(1)
    )
    allergies_rows = list(
        db.scalars(
            select(PatientAllergy)
            .where(PatientAllergy.patient_user_id == user.id, PatientAllergy.is_active == True)  # noqa: E712
            .order_by(PatientAllergy.created_at.desc(), PatientAllergy.id.desc())
        ).all()
    )
    allergies_rows.sort(key=lambda r: _SEVERITY_ORDER.get(str(r.severity or "mild").lower(), 9))
    allergies = [
        {
            "id": r.id,
            "allergen_or_condition": r.allergen_or_condition,
            "category": r.category,
            "severity": r.severity,
            "reaction": r.reaction,
        }
        for r in allergies_rows
    ]

    # Clinician Primacy: strictly finalized / amended, NEVER AI drafts or draft prescriptions.
    rx_rows = list(
        db.scalars(
            select(Prescription)
            .options(selectinload(Prescription.items))
            .where(
                Prescription.patient_user_id == user.id,
                Prescription.status.in_(["finalized", "amended"]),
                Prescription.is_ai_draft == False,  # noqa: E712
            )
            .order_by(Prescription.finalized_at.desc(), Prescription.id.desc())
            .limit(20)
        ).all()
    )
    finalized_meds: list[dict[str, str]] = []
    seen_meds: set[str] = set()
    for rx in rx_rows:
        for item in rx.items or []:
            key = f"{item.medication_name.strip().lower()}|{(item.strength or '').strip().lower()}"
            if key in seen_meds:
                continue
            seen_meds.add(key)
            finalized_meds.append(
                {
                    "medication_name": item.medication_name,
                    "strength": item.strength or "",
                    "frequency": item.frequency or "",
                    "prescription_number": rx.prescription_number,
                }
            )

    full_name = (patient.full_name if patient else user.full_name) or user.full_name
    age = patient.age if patient else None
    gender = patient.gender if patient else None
    blood_group = patient.blood_group if patient else None
    emergency_contact_name = patient.emergency_contact_name if patient else None
    emergency_contact_relation = patient.emergency_contact_relation if patient else None
    emergency_contact_phone = patient.emergency_contact_phone if patient else None
    chronic_conditions = list(patient.chronic_conditions) if patient and isinstance(patient.chronic_conditions, list) else []
    abha_id = patient.abha_id if patient else None

    # Minimal offline text payload for QR code (never dumps full record/emails/drafts).
    allergy_summary = ", ".join(a["allergen_or_condition"] for a in allergies[:5]) or "None recorded"
    qr_lines = [
        "CAREVOICE ICE CARD",
        f"Name: {full_name}",
        f"Blood: {blood_group or 'N/A'} | Age: {age if age is not None else 'N/A'}",
        f"ICE: {emergency_contact_phone or 'Not set'}"
        + (f" ({emergency_contact_name})" if emergency_contact_name else ""),
        f"Allergies: {allergy_summary}",
    ]
    if include_medications and finalized_meds:
        med_names = ", ".join(
            f"{m['medication_name']}{' ' + m['strength'] if m['strength'] else ''}"
            for m in finalized_meds[:6]
        )
        qr_lines.append(f"Meds: {med_names}")
    qr_lines.append("SOS: 112 / 108 / 14416")
    qr_payload_text = "\n".join(qr_lines)[:420]

    return {
        "full_name": full_name,
        "age": age,
        "gender": gender,
        "blood_group": blood_group,
        "abha_id": abha_id,
        "emergency_contact_name": emergency_contact_name,
        "emergency_contact_relation": emergency_contact_relation,
        "emergency_contact_phone": emergency_contact_phone,
        "chronic_conditions": chronic_conditions,
        "allergies": allergies,
        "finalized_medications": finalized_meds,
        "helplines": [
            {"label": "National Emergency", "label_hi": "राष्ट्रीय आपातकाल", "number": "112"},
            {"label": "Ambulance", "label_hi": "एम्बुलेंस", "number": "108"},
            {"label": "Tele-MANAS 24x7", "label_hi": "टेली-मानस 24×7", "number": "14416"},
        ],
        "include_medications_in_qr": bool(include_medications),
        "qr_payload_text": qr_payload_text,
        "qr_svg": generate_qr_svg(qr_payload_text, box_size=4, border=2, ec_level="M"),
        "profile_exists": patient is not None,
    }


# Returns opt-in Emergency ICE Health Card data with locally generated inline SVG QR code.
@router.get("/me/emergency-card")
def get_my_emergency_card(
    request: Request,
    include_medications: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(patient_user),
):
    card = _build_emergency_card_data(db, user, include_medications=include_medications)
    record_audit(
        db,
        request,
        "patient.emergency_card.read",
        actor=user,
        resource_type="emergency_card",
        details={"include_medications_in_qr": bool(include_medications)},
    )
    db.commit()
    return card


# Downloads a pocket-sized CareVoice Emergency Health Card PDF with explicit non-anonymous /Title metadata.
@router.get("/me/emergency-card/pdf")
def download_my_emergency_card_pdf(
    request: Request,
    include_medications: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(patient_user),
):
    card = _build_emergency_card_data(db, user, include_medications=include_medications)
    pdf_bytes = generate_emergency_health_card_pdf(
        full_name=card["full_name"],
        age=card["age"],
        gender=card["gender"],
        blood_group=card["blood_group"],
        abha_id=card["abha_id"],
        emergency_contact_name=card["emergency_contact_name"],
        emergency_contact_relation=card["emergency_contact_relation"],
        emergency_contact_phone=card["emergency_contact_phone"],
        allergies=card["allergies"],
        medications=card["finalized_medications"],
        chronic_conditions=card["chronic_conditions"],
        qr_payload_text=card["qr_payload_text"],
        include_medications_in_qr=bool(include_medications),
    )
    record_audit(
        db,
        request,
        "patient.emergency_card.pdf",
        actor=user,
        resource_type="emergency_card",
        details={"include_medications_in_qr": bool(include_medications)},
    )
    db.commit()
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="carevoice-emergency-health-card.pdf"',
            "Cache-Control": "no-store",
        },
    )


# Retrieves patient demographic details, emergency contacts, and blood group info.
@router.get("/{patient_id}", response_model=PatientRead)
def get_patient(patient_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(patient_user)):
    patient = patient_controller.get(db, patient_id, user.id)
    record_audit(db, request, "patient.read", actor=user, resource_type="patient", resource_id=patient_id)
    db.commit()
    return patient


# Updates existing patient demographic fields, emergency contacts, or address records.
@router.patch("/{patient_id}", response_model=PatientRead)
def update_patient(patient_id: int, payload: PatientUpdate, request: Request, db: Session = Depends(get_db), user: User = Depends(patient_user)):
    patient = patient_controller.update(db, patient_id, payload, user.id)
    record_audit(db, request, "patient.update", actor=user, resource_type="patient", resource_id=patient_id)
    db.commit()
    return patient


# Deletes a patient profile owned by the authenticated caller and audits the action.
@router.delete("/{patient_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_patient(patient_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(patient_user)):
    patient_controller.delete(db, patient_id, user.id)
    record_audit(db, request, "patient.delete", actor=user, resource_type="patient", resource_id=patient_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
