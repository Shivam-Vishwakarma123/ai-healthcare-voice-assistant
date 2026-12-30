"""Zero-PHI multi-channel transactional messaging adapters (HTTPS Email + TRAI DLT / Global SMS).

Safety invariants:
1. Render free-tier safe: supports HTTPS Email APIs (Resend, Brevo, ZeptoMail, SES webhook) on port 443.
2. Zero-PHI hard gate: rejects/scrubs symptoms, diagnoses, or medications from SMS/Email template vars.
3. India TRAI TCCCPR DLT (2024-2026) ready: PE ID, sender header, typed variable tags ({#alphanumeric#}),
   single-segment GSM-7 ASCII copy (<= 155 chars) so Unicode 70-char splitting never triples cost.
4. Never prints or leaks API keys, auth tokens, or unmasked recipient contact details.
"""

from __future__ import annotations

import logging
import re
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

import httpx

from app.core.config import settings
from app.core.country_registry import DEFAULT_COUNTRY_CODE, get_country_profile

logger = logging.getLogger(__name__)

MAX_SMS_GSM7_CHARS = 155

# Disallowed clinical/PHI terms blocked from leaving the system over unencrypted SMS/Email alerts.
_PHI_BLOCKLIST_PATTERNS = (
    re.compile(r"\b(?:diagnosis|diagnosed|cancer|tumor|hiv|aids|diabetes|asthma|hypertension|tuberculosis|tb|dengue|malaria|covid|depression|suicid|pregnant|pregnancy|abortion)\b", re.I),
    re.compile(r"\b(?:chest\s+pain|breathless|seizure|stroke|bleeding|fever|cough|headache|vomiting|diarrhea|rash|infection|allergy|anaphylaxis)\b", re.I),
    re.compile(r"\b(?:amoxicillin|ibuprofen|paracetamol|metformin|insulin|aspirin|warfarin|azithromycin|ciprofloxacin|lisinopril|losartan|morphine|tramadol|prescription|rx\s+for)\b", re.I),
    re.compile(r"\b\d{4}[\s-]\d{4}[\s-]\d{4}\b"),  # Aadhaar-like
    re.compile(r"\b\d{2}-\d{4}-\d{4}-\d{4}\b"),  # ABHA-like
)

# Allowed keys inside operational Zero-PHI notification templates.
ALLOWED_TEMPLATE_VAR_KEYS = frozenset({
    "booking_ref",
    "doctor_name",
    "hospital_name",
    "local_time",
    "status_label",
    "sla_minutes",
    "portal_url",
    "recipient_name",
})


class ZeroPHIViolationError(ValueError):
    """Raised when a transactional SMS/Email template attempts to include PHI."""


@dataclass(frozen=True)
class DeliveryAttemptResult:
    status: str  # sent | retry_scheduled | skipped_unconfigured | failed_permanent
    provider_name: str
    provider_message_id: str | None = None
    error_code: str | None = None


def mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return ""
    local, domain = email.strip().split("@", 1)
    prefix = local[:2] if len(local) > 2 else local[:1]
    return f"{prefix}***@{domain}"


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    cleaned = phone.strip()
    if len(cleaned) <= 4:
        return "****"
    return f"{cleaned[:3]}****{cleaned[-3:]}"


def sanitize_gsm7_ascii(value: str, max_len: int = MAX_SMS_GSM7_CHARS) -> str:
    """Normalizes SMS copy to single-segment safe GSM-7 ASCII (prevents Unicode 70-char multipart billing)."""
    ascii_only = value.encode("ascii", "ignore").decode("ascii")
    collapsed = re.sub(r"\s+", " ", ascii_only).strip()
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3].rstrip() + "..."


def validate_zero_phi_vars(template_vars: dict[str, Any]) -> dict[str, str]:
    """Hard gate enforcing Zero-PHI operational metadata only."""
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in (template_vars or {}).items():
        key = str(raw_key).strip()
        if key not in ALLOWED_TEMPLATE_VAR_KEYS:
            raise ZeroPHIViolationError(f"Template variable '{key}' is not permitted in Zero-PHI notifications.")
        val = re.sub(r"\s+", " ", str(raw_val or "")).strip()
        if len(val) > 120:
            val = val[:117] + "..."
        for pattern in _PHI_BLOCKLIST_PATTERNS:
            if pattern.search(val):
                raise ZeroPHIViolationError(f"Blocked potential PHI content detected in '{key}'.")
        cleaned[key] = val
    return cleaned


def _dlt_template_id_for_event(event_type: str) -> str | None:
    mapping = {
        "appointment.paid.doctor_alert": settings.dlt_template_id_appt_paid_doctor,
        "appointment.paid.staff_alert": settings.dlt_template_id_appt_paid_doctor,
        "appointment.confirmed": settings.dlt_template_id_appt_confirmed,
        "appointment.rejected": settings.dlt_template_id_appt_rejected,
        "appointment.rescheduled": settings.dlt_template_id_appt_rescheduled,
        "appointment.sla_escalated": settings.dlt_template_id_sla_escalated,
    }
    raw = mapping.get(event_type) or ""
    return raw.strip() or None


# Reference TRAI November 2025 typed-variable template definitions (<=155 GSM-7 chars, >=30% fixed text).
DLT_TEMPLATE_SPECS: dict[str, dict[str, str]] = {
    "appointment.paid.doctor_alert": {
        "header_suffix": "-S",
        "dlt_pattern": "CareVoice: Paid booking {#alphanumeric#} at {#alphanumeric#} for {#alphanumeric#}. Review within {#numeric#}m in your portal.",
    },
    "appointment.confirmed": {
        "header_suffix": "-T",
        "dlt_pattern": "CareVoice: Booking {#alphanumeric#} confirmed with {#alphanumeric#} at {#alphanumeric#} on {#alphanumeric#}. Open portal for details.",
    },
    "appointment.rejected": {
        "header_suffix": "-T",
        "dlt_pattern": "CareVoice: Booking {#alphanumeric#} could not be accepted by {#alphanumeric#}. Refund protection initiated. Open portal to rebook.",
    },
    "appointment.rescheduled": {
        "header_suffix": "-T",
        "dlt_pattern": "CareVoice: Booking {#alphanumeric#} rescheduled with {#alphanumeric#} to {#alphanumeric#}. Open CareVoice portal to review.",
    },
    "appointment.sla_escalated": {
        "header_suffix": "-S",
        "dlt_pattern": "CareVoice Desk: Paid booking {#alphanumeric#} needs urgent review past SLA at {#alphanumeric#}. Open staff queue now.",
    },
}


def render_operational_templates(
    event_type: str,
    template_vars: dict[str, Any],
    *,
    country_code: str = DEFAULT_COUNTRY_CODE,
) -> dict[str, Any]:
    """Validates Zero-PHI variables and renders concise Email + single-segment GSM-7 SMS copy."""
    safe = validate_zero_phi_vars(template_vars)
    profile = get_country_profile(country_code)
    ref = safe.get("booking_ref", "CV")
    doc = safe.get("doctor_name", "your clinician")
    hosp = safe.get("hospital_name", "CareVoice Clinic")
    when = safe.get("local_time", "scheduled time")
    sla = safe.get("sla_minutes", "60")
    portal = safe.get("portal_url") or settings.app_public_url.rstrip("/")

    if event_type in {"appointment.paid.doctor_alert", "appointment.paid.staff_alert"}:
        subject = f"CareVoice: Paid booking {ref} awaiting confirmation"
        email_body = (
            f"A paid consultation booking ({ref}) at {hosp} for {when} is awaiting acceptance.\n"
            f"Please review and accept, propose a reschedule, or decline within {sla} minutes.\n"
            f"Open portal: {portal}\n\n"
            f"यह भुगतान किया गया अपॉइंटमेंट ({ref}) {hosp} में {when} के लिए आपकी पुष्टि की प्रतीक्षा कर रहा है।"
        )
        sms_raw = f"CareVoice: Paid booking {ref} at {hosp} for {when}. Review within {sla}m in your portal."
    elif event_type == "appointment.confirmed":
        subject = f"CareVoice: Appointment {ref} confirmed"
        email_body = (
            f"Your appointment ({ref}) with {doc} at {hosp} on {when} is confirmed.\n"
            f"Open CareVoice for clinic directions and pre-visit updates: {portal}\n\n"
            f"आपका अपॉइंटमेंट ({ref}) {doc}, {hosp} में {when} के लिए पुष्टि हो गया है।"
        )
        sms_raw = f"CareVoice: Booking {ref} confirmed with {doc} at {hosp} on {when}. Open portal for details."
    elif event_type == "appointment.rejected":
        subject = f"CareVoice: Update on appointment {ref} (refund protection initiated)"
        email_body = (
            f"Appointment ({ref}) with {doc} at {hosp} could not be accepted.\n"
            f"Refund protection has been initiated automatically where paid, and clinic staff can help you rebook.\n"
            f"Open CareVoice: {portal}\n\n"
            f"अपॉइंटमेंट ({ref}) स्वीकार नहीं हो सका। भुगतान के लिए रिफंड सुरक्षा शुरू कर दी गई है।"
        )
        sms_raw = f"CareVoice: Booking {ref} could not be accepted by {doc}. Refund protection initiated. Open portal to rebook."
    elif event_type == "appointment.rescheduled":
        subject = f"CareVoice: Appointment {ref} rescheduled"
        email_body = (
            f"Your appointment ({ref}) with {doc} at {hosp} has been rescheduled to {when}.\n"
            f"Open CareVoice to view details: {portal}\n\n"
            f"आपका अपॉइंटमेंट ({ref}) {doc} के साथ {when} के लिए पुनर्निर्धारित किया गया है।"
        )
        sms_raw = f"CareVoice: Booking {ref} rescheduled with {doc} to {when}. Open CareVoice portal to review."
    elif event_type == "appointment.sla_escalated":
        subject = f"CareVoice Staff Alert: Booking {ref} exceeded acceptance SLA"
        email_body = (
            f"Paid booking ({ref}) at {hosp} has exceeded its doctor acceptance SLA.\n"
            f"Open the clinic escalation queue to reassign or initiate refund protection: {portal}"
        )
        sms_raw = f"CareVoice Desk: Paid booking {ref} needs urgent review past SLA at {hosp}. Open staff queue now."
    elif event_type == "appointment.refund_initiated":
        subject = f"CareVoice: Refund protection initiated for booking {ref}"
        email_body = (
            f"Refund protection has been initiated for booking ({ref}) at {hosp}.\n"
            f"Open CareVoice Billing to track status: {portal}\n\n"
            f"बुकिंग ({ref}) के लिए रिफंड सुरक्षा प्रक्रिया शुरू कर दी गई है।"
        )
        sms_raw = f"CareVoice: Refund protection initiated for booking {ref} at {hosp}. Track in portal billing."
    else:
        subject = f"CareVoice notification ({ref})"
        email_body = f"You have a new CareVoice update ({ref}). Sign in to your portal for details: {portal}"
        sms_raw = f"CareVoice: New portal update for ref {ref}. Sign in to your account for details."

    sms_body = sanitize_gsm7_ascii(sms_raw, MAX_SMS_GSM7_CHARS)
    dlt_tpl = _dlt_template_id_for_event(event_type) if profile.sms_compliance_mode == "trai_dlt" else None
    dlt_ent = (settings.dlt_entity_id.strip() or None) if profile.sms_compliance_mode == "trai_dlt" else None
    return {
        "subject": subject[:180],
        "email_body": email_body,
        "sms_body": sms_body,
        "dlt_template_id": dlt_tpl,
        "dlt_entity_id": dlt_ent,
        "safe_vars": safe,
    }


def dispatch_email_https(
    *,
    to_email: str,
    subject: str,
    body_text: str,
) -> DeliveryAttemptResult:
    """Dispatches transactional email over HTTPS (port 443) or legacy SMTP when configured."""
    provider = (settings.email_provider or "none").strip().lower()
    if provider == "none":
        if settings.smtp_host and settings.smtp_from_email:
            provider = "smtp"
        else:
            return DeliveryAttemptResult(status="skipped_unconfigured", provider_name="none", error_code="email_unconfigured")

    from_addr = (settings.email_from or settings.smtp_from_email or "").strip()
    api_key = (settings.email_api_key or "").strip()
    if provider == "smtp":
        if not settings.smtp_host or not from_addr:
            return DeliveryAttemptResult(status="skipped_unconfigured", provider_name="smtp", error_code="smtp_unconfigured")
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = from_addr
            msg["To"] = to_email
            msg.set_content(body_text)
            if settings.smtp_port == 465:
                with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10) as server:
                    if settings.smtp_username:
                        server.login(settings.smtp_username, settings.smtp_password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
                    server.ehlo()
                    if settings.smtp_starttls:
                        server.starttls()
                        server.ehlo()
                    if settings.smtp_username:
                        server.login(settings.smtp_username, settings.smtp_password)
                    server.send_message(msg)
            return DeliveryAttemptResult(status="sent", provider_name="smtp")
        except (OSError, smtplib.SMTPException) as exc:
            logger.warning("SMTP dispatch failed (%s)", type(exc).__name__)
            return DeliveryAttemptResult(status="retry_scheduled", provider_name="smtp", error_code=type(exc).__name__)

    if not api_key or not from_addr:
        return DeliveryAttemptResult(status="skipped_unconfigured", provider_name=provider, error_code="email_api_key_missing")

    timeout = httpx.Timeout(10.0, connect=3.0)
    try:
        if provider == "resend":
            url = (settings.email_api_base_url or "https://api.resend.com/emails").strip()
            resp = httpx.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"from": from_addr, "to": [to_email], "subject": subject, "text": body_text},
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            return DeliveryAttemptResult(status="sent", provider_name="resend", provider_message_id=str(data.get("id") or "")[:128] or None)

        if provider == "brevo":
            url = (settings.email_api_base_url or "https://api.brevo.com/v3/smtp/email").strip()
            resp = httpx.post(
                url,
                headers={"api-key": api_key, "Content-Type": "application/json"},
                json={
                    "sender": {"email": from_addr},
                    "to": [{"email": to_email}],
                    "subject": subject,
                    "textContent": body_text,
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            return DeliveryAttemptResult(status="sent", provider_name="brevo", provider_message_id=str(data.get("messageId") or "")[:128] or None)

        if provider == "zeptomail":
            url = (settings.email_api_base_url or "https://api.zeptomail.in/v1.1/email").strip()
            auth_header = api_key if api_key.lower().startswith("zoho-enczapikey") else f"Zoho-enczapikey {api_key}"
            resp = httpx.post(
                url,
                headers={"Authorization": auth_header, "Content-Type": "application/json"},
                json={
                    "from": {"address": from_addr},
                    "to": [{"email_address": {"address": to_email}}],
                    "subject": subject,
                    "textbody": body_text,
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            req_id = data.get("request_id") or (data.get("data", [{}])[0].get("message_id") if isinstance(data.get("data"), list) else None)
            return DeliveryAttemptResult(status="sent", provider_name="zeptomail", provider_message_id=str(req_id or "")[:128] or None)

        if provider == "ses":
            if not settings.email_api_base_url:
                return DeliveryAttemptResult(status="skipped_unconfigured", provider_name="ses", error_code="ses_endpoint_missing")
            resp = httpx.post(
                settings.email_api_base_url.strip(),
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"from": from_addr, "to": to_email, "subject": subject, "text": body_text},
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            return DeliveryAttemptResult(status="sent", provider_name="ses", provider_message_id=str(data.get("message_id") or "")[:128] or None)
    except httpx.HTTPStatusError as exc:
        code = f"http_{exc.response.status_code}"
        next_status = "failed_permanent" if 400 <= exc.response.status_code < 500 and exc.response.status_code != 429 else "retry_scheduled"
        logger.warning("HTTPS email dispatch failed provider=%s code=%s", provider, code)
        return DeliveryAttemptResult(status=next_status, provider_name=provider, error_code=code)
    except httpx.RequestError as exc:
        logger.warning("HTTPS email request error provider=%s type=%s", provider, type(exc).__name__)
        return DeliveryAttemptResult(status="retry_scheduled", provider_name=provider, error_code=type(exc).__name__)

    return DeliveryAttemptResult(status="skipped_unconfigured", provider_name=provider, error_code="unknown_email_provider")


def dispatch_sms_country_aware(
    *,
    to_phone: str,
    sms_body: str,
    country_code: str,
    template_vars: dict[str, str],
    dlt_template_id: str | None = None,
    dlt_entity_id: str | None = None,
) -> DeliveryAttemptResult:
    """Dispatches single-segment Zero-PHI SMS via India TRAI DLT (MSG91/Fast2SMS) or global Twilio/webhook."""
    if not to_phone:
        return DeliveryAttemptResult(status="skipped_unconfigured", provider_name="none", error_code="no_recipient_phone")

    profile = get_country_profile(country_code)
    provider = (settings.sms_provider or "none").strip().lower()
    if provider == "none":
        if settings.sms_api_url and settings.sms_api_token:
            provider = "webhook"
        else:
            return DeliveryAttemptResult(status="skipped_unconfigured", provider_name="none", error_code="sms_unconfigured")

    safe_sms = sanitize_gsm7_ascii(sms_body, MAX_SMS_GSM7_CHARS)
    timeout = httpx.Timeout(10.0, connect=3.0)
    digits_phone = re.sub(r"\D", "", to_phone)

    try:
        if provider == "msg91":
            if not settings.msg91_authkey or not dlt_template_id:
                return DeliveryAttemptResult(
                    status="skipped_unconfigured",
                    provider_name="msg91",
                    error_code="msg91_authkey_or_dlt_template_missing",
                )
            recipient_entry: dict[str, Any] = {
                "mobiles": digits_phone,
                "var1": template_vars.get("booking_ref", "CV"),
                "var2": template_vars.get("doctor_name", "Doctor"),
                "var3": template_vars.get("hospital_name", "Clinic"),
                "var4": template_vars.get("local_time", "Scheduled"),
            }
            payload = {
                "template_id": dlt_template_id,
                "short_url": "0",
                "recipients": [recipient_entry],
            }
            resp = httpx.post(
                settings.msg91_flow_url,
                headers={"authkey": settings.msg91_authkey, "Content-Type": "application/json"},
                json=payload,
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            # MSG91 quirk: returns HTTP 200 with {"type": "error"} on bad authkey or DLT mismatch.
            if str(data.get("type") or "").lower() == "error":
                logger.warning("MSG91 returned logical error on HTTP 200")
                return DeliveryAttemptResult(
                    status="failed_permanent",
                    provider_name="msg91",
                    error_code="msg91_logical_error",
                )
            msg_id = str(data.get("message") or data.get("request_id") or "")[:128] or None
            return DeliveryAttemptResult(status="sent", provider_name="msg91", provider_message_id=msg_id)

        if provider == "fast2sms":
            sender = (settings.fast2sms_sender_id or settings.dlt_sender_id or "").strip()
            if not settings.fast2sms_api_key or not sender or not dlt_template_id:
                return DeliveryAttemptResult(
                    status="skipped_unconfigured",
                    provider_name="fast2sms",
                    error_code="fast2sms_dlt_config_missing",
                )
            # Strip India 91 prefix for Fast2SMS 10-digit numbers field
            mobile10 = digits_phone[-10:] if len(digits_phone) >= 10 else digits_phone
            var_values = "|".join([
                template_vars.get("booking_ref", "CV"),
                template_vars.get("hospital_name", "Clinic"),
                template_vars.get("local_time", "Scheduled"),
            ])
            resp = httpx.post(
                "https://www.fast2sms.com/dev/bulkV2",
                headers={"authorization": settings.fast2sms_api_key, "Content-Type": "application/json"},
                json={
                    "route": "dlt",
                    "sender_id": sender,
                    "message": dlt_template_id,
                    "variables_values": var_values,
                    "numbers": mobile10,
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            if data.get("return") is False:
                return DeliveryAttemptResult(status="failed_permanent", provider_name="fast2sms", error_code="fast2sms_rejected")
            req_id = str(data.get("request_id") or "")[:128] or None
            return DeliveryAttemptResult(status="sent", provider_name="fast2sms", provider_message_id=req_id)

        if provider == "twilio":
            if not settings.twilio_account_sid or not settings.twilio_auth_token or not (
                settings.twilio_messaging_service_sid or settings.twilio_from_number
            ):
                return DeliveryAttemptResult(
                    status="skipped_unconfigured",
                    provider_name="twilio",
                    error_code="twilio_config_missing",
                )
            twilio_url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}/Messages.json"
            form_data = {"To": to_phone, "Body": safe_sms}
            if settings.twilio_messaging_service_sid:
                form_data["MessagingServiceSid"] = settings.twilio_messaging_service_sid
            else:
                form_data["From"] = settings.twilio_from_number
            resp = httpx.post(
                twilio_url,
                auth=(settings.twilio_account_sid, settings.twilio_auth_token),
                data=form_data,
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            return DeliveryAttemptResult(status="sent", provider_name="twilio", provider_message_id=str(data.get("sid") or "")[:128] or None)

        if provider == "webhook":
            if not settings.sms_api_url or not settings.sms_api_token:
                return DeliveryAttemptResult(status="skipped_unconfigured", provider_name="webhook", error_code="sms_webhook_missing")
            resp = httpx.post(
                settings.sms_api_url,
                json={
                    "to": to_phone,
                    "message": safe_sms,
                    "country_code": profile.country_code,
                    "compliance_mode": profile.sms_compliance_mode,
                    "dlt_template_id": dlt_template_id,
                    "dlt_entity_id": dlt_entity_id,
                },
                headers={"Authorization": f"Bearer {settings.sms_api_token}"},
                timeout=timeout,
            )
            resp.raise_for_status()
            return DeliveryAttemptResult(status="sent", provider_name="webhook")
    except httpx.HTTPStatusError as exc:
        code = f"http_{exc.response.status_code}"
        next_status = "failed_permanent" if 400 <= exc.response.status_code < 500 and exc.response.status_code != 429 else "retry_scheduled"
        logger.warning("SMS dispatch failed provider=%s code=%s", provider, code)
        return DeliveryAttemptResult(status=next_status, provider_name=provider, error_code=code)
    except httpx.RequestError as exc:
        logger.warning("SMS request error provider=%s type=%s", provider, type(exc).__name__)
        return DeliveryAttemptResult(status="retry_scheduled", provider_name=provider, error_code=type(exc).__name__)

    return DeliveryAttemptResult(status="skipped_unconfigured", provider_name=provider, error_code="unknown_sms_provider")
