from __future__ import annotations

from app.models.security import NotificationDelivery

NOTIFICATION_EVENT_CATALOG: dict[str, dict[str, str]] = {
    "appointment.booked": {
        "category": "appointments",
        "title": "Appointment booked",
        "title_hi": "अपॉइंटमेंट बुक हो गया",
        "message": "Your appointment request has been scheduled.",
        "message_hi": "आपका अपॉइंटमेंट अनुरोध निर्धारित कर दिया गया है।",
    },
    "appointment.scheduled": {
        "category": "appointments",
        "title": "Appointment scheduled",
        "title_hi": "अपॉइंटमेंट निर्धारित हुआ",
        "message": "Your appointment has been booked and added to your schedule.",
        "message_hi": "आपका अपॉइंटमेंट बुक हो गया है और आपकी सूची में जोड़ दिया गया है।",
    },
    "appointment.confirmed": {
        "category": "appointments",
        "title": "Appointment confirmed",
        "title_hi": "अपॉइंटमेंट की पुष्टि हुई",
        "message": "Your upcoming clinical visit has been confirmed by the care team.",
        "message_hi": "देखभाल टीम द्वारा आपकी आगामी क्लिनिकल विज़िट की पुष्टि कर दी गई है।",
    },
    "appointment.rescheduled": {
        "category": "appointments",
        "title": "Appointment rescheduled",
        "title_hi": "अपॉइंटमेंट का समय बदला गया",
        "message": "Your appointment date or time has been updated.",
        "message_hi": "आपके अपॉइंटमेंट की तारीख या समय अपडेट कर दिया गया है।",
    },
    "appointment.cancelled": {
        "category": "appointments",
        "title": "Appointment cancelled",
        "title_hi": "अपॉइंटमेंट रद्द किया गया",
        "message": "An appointment on your schedule has been cancelled.",
        "message_hi": "आपकी सूची का एक अपॉइंटमेंट रद्द कर दिया गया है।",
    },
    "billing.invoice.created": {
        "category": "billing",
        "title": "Invoice ready",
        "title_hi": "बिल तैयार है",
        "message": "A consultation invoice has been generated for your visit.",
        "message_hi": "आपकी विज़िट के लिए परामर्श बिल तैयार किया गया है।",
    },
    "billing.invoice.issued": {
        "category": "billing",
        "title": "Invoice issued",
        "title_hi": "चालान जारी हुआ",
        "message": "A new consultation invoice has been issued and is awaiting payment.",
        "message_hi": "एक नया परामर्श चालान जारी किया गया है और भुगतान की प्रतीक्षा है।",
    },
    "billing.payment.captured": {
        "category": "billing",
        "title": "Payment received",
        "title_hi": "भुगतान प्राप्त हुआ",
        "message": "Your consultation payment has been verified and recorded.",
        "message_hi": "आपका परामर्श भुगतान सत्यापित और दर्ज कर लिया गया है।",
    },
    "billing.refund.requested": {
        "category": "billing",
        "title": "Refund submitted",
        "title_hi": "रिफंड अनुरोध दर्ज",
        "message": "A refund request has been logged for review.",
        "message_hi": "समीक्षा के लिए रिफंड अनुरोध दर्ज किया गया है।",
    },
    "billing.refund.processed": {
        "category": "billing",
        "title": "Refund processed",
        "title_hi": "रिफंड संसाधित हुआ",
        "message": "Your billing refund has been completed.",
        "message_hi": "आपका बिलिंग रिफंड पूरा हो गया है।",
    },
    "clinical.prescription.finalized": {
        "category": "clinical",
        "title": "Signed prescription ready",
        "title_hi": "हस्ताक्षरित प्रिस्क्रिप्शन तैयार है",
        "message": "Your attending doctor has finalized and signed a prescription in Health Records.",
        "message_hi": "आपके चिकित्सक ने हेल्थ रिकॉर्ड्स में एक प्रिस्क्रिप्शन को अंतिम रूप देकर हस्ताक्षर किए हैं।",
    },
    "clinical.note.finalized": {
        "category": "clinical",
        "title": "Consultation summary finalized",
        "title_hi": "परामर्श सारांश अंतिम रूप से तैयार",
        "message": "A signed consultation note is now available in your Health Records.",
        "message_hi": "एक हस्ताक्षरित परामर्श नोट अब आपके हेल्थ रिकॉर्ड्स में उपलब्ध है।",
    },
    "clinical.report.reviewed": {
        "category": "clinical",
        "title": "Assessment report reviewed",
        "title_hi": "मूल्यांकन रिपोर्ट की समीक्षा हुई",
        "message": "A clinician has reviewed your submitted health assessment report.",
        "message_hi": "एक चिकित्सक ने आपकी जमा की गई स्वास्थ्य मूल्यांकन रिपोर्ट की समीक्षा की है।",
    },
    "provider.verification.updated": {
        "category": "account",
        "title": "Verification status updated",
        "title_hi": "सत्यापन स्थिति अपडेट हुई",
        "message": "Your provider verification status has been reviewed.",
        "message_hi": "आपकी प्रदाता सत्यापन स्थिति की समीक्षा की गई है।",
    },
    "hospital.verification.updated": {
        "category": "account",
        "title": "Hospital verification updated",
        "title_hi": "अस्पताल सत्यापन अपडेट हुआ",
        "message": "Your hospital facility verification status has been updated.",
        "message_hi": "आपके अस्पताल की सत्यापन स्थिति अपडेट कर दी गई है।",
    },
    "admin.account.updated": {
        "category": "account",
        "title": "Account permissions updated",
        "title_hi": "खाता अनुमतियां अपडेट हुईं",
        "message": "Your portal account status or role details have been updated.",
        "message_hi": "आपके पोर्टल खाते की स्थिति या भूमिका विवरण अपडेट किए गए हैं।",
    },
    "escalation.created": {
        "category": "escalation",
        "title": "Human callback requested",
        "title_hi": "मानव सहायता अनुरोध दर्ज",
        "message": "A patient has requested follow-up from the clinic care desk.",
        "message_hi": "एक रोगी ने क्लिनिक केयर डेस्क से फ़ॉलो-अप का अनुरोध किया है।",
    },
    "escalation.in_review": {
        "category": "escalation",
        "title": "Request under staff review",
        "title_hi": "अनुरोध स्टाफ समीक्षा में है",
        "message": "A clinic staff member has claimed your callback request and is reviewing it.",
        "message_hi": "क्लिनिक के एक स्टाफ सदस्य ने आपका अनुरोध स्वीकार कर लिया है और इसकी समीक्षा कर रहे हैं।",
    },
    "escalation.resolved": {
        "category": "escalation",
        "title": "Callback request resolved",
        "title_hi": "सहायता अनुरोध हल हुआ",
        "message": "Your callback or review request has been resolved by the clinic desk.",
        "message_hi": "क्लिनिक डेस्क द्वारा आपका सहायता या समीक्षा अनुरोध हल कर दिया गया है।",
    },
    "escalation.abandoned": {
        "category": "escalation",
        "title": "Callback request closed (no response)",
        "title_hi": "अनुरोध बंद (कोई उत्तर नहीं)",
        "message": "A clinic follow-up request was closed as unanswered after outreach.",
        "message_hi": "संपर्क प्रयास के बाद कोई उत्तर न मिलने पर अनुरोध बंद कर दिया गया।",
    },
    "escalation.dismissed": {
        "category": "escalation",
        "title": "Callback request dismissed",
        "title_hi": "सहायता अनुरोध अस्वीकृत",
        "message": "Your request was reviewed and closed by the clinic desk.",
        "message_hi": "क्लिनिक डेस्क द्वारा आपके अनुरोध की समीक्षा करके इसे बंद कर दिया गया है।",
    },
    "escalation.refill_requested": {
        "category": "escalation",
        "title": "Refill request received",
        "title_hi": "दवा रिफिल अनुरोध प्राप्त",
        "message": "A patient submitted a prescription refill review request for the clinic team.",
        "message_hi": "एक रोगी ने क्लिनिक टीम की समीक्षा के लिए दवा रिफिल अनुरोध भेजा है।",
    },
    "followup.reminder": {
        "category": "appointments",
        "title": "Clinic follow-up reminder",
        "title_hi": "क्लिनिक फ़ॉलो-अप अनुस्मारक",
        "message": "Your clinic team sent a follow-up reminder. Open your portal to review or book a visit.",
        "message_hi": "आपकी क्लिनिक टीम ने फ़ॉलो-अप अनुस्मारक भेजा है। विवरण देखने या विज़िट बुक करने के लिए पोर्टल खोलें।",
    },
    "passkey_registered": {
        "category": "security",
        "title": "New passkey added",
        "title_hi": "नई पासकी जोड़ी गई",
        "message": "A new passkey was registered on your CareVoice account. Review Security & Passkeys if this was not you.",
        "message_hi": "आपके CareVoice खाते में एक नई पासकी जोड़ी गई है। यदि यह आपने नहीं किया है, तो सुरक्षा व पासकी जांचें।",
    },
    "passkey_revoked": {
        "category": "security",
        "title": "Passkey revoked",
        "title_hi": "पासकी रद्द की गई",
        "message": "A passkey was removed from your CareVoice account.",
        "message_hi": "आपके CareVoice खाते से एक पासकी हटा दी गई है।",
    },
    "passkey_login": {
        "category": "security",
        "title": "Signed in with passkey",
        "title_hi": "पासकी से साइन इन हुआ",
        "message": "A new session started on your CareVoice account using a registered passkey.",
        "message_hi": "एक पंजीकृत पासकी का उपयोग करके आपके CareVoice खाते में नया सत्र शुरू हुआ।",
    },
    "passkey_clone_suspected": {
        "category": "security",
        "title": "Blocked suspicious passkey sign-in",
        "title_hi": "संदिग्ध पासकी साइन-इन रोका गया",
        "message": "A passkey sign-in was rejected due to a signature counter anomaly. Review and revoke unused passkeys.",
        "message_hi": "हस्ताक्षर काउंटर विसंगति के कारण एक पासकी साइन-इन अस्वीकार किया गया। अप्रयुक्त पासकी की समीक्षा कर रद्द करें।",
    },
    "sessions_revoked_others": {
        "category": "security",
        "title": "Other devices signed out",
        "title_hi": "अन्य डिवाइस साइन आउट किए गए",
        "message": "All other active sessions on your CareVoice account have been revoked.",
        "message_hi": "आपके CareVoice खाते के अन्य सभी सक्रिय सत्र रद्द कर दिए गए हैं।",
    },
    "totp_enabled": {
        "category": "security",
        "title": "Authenticator 2FA enabled",
        "title_hi": "ऑथेंटिकेटर 2FA सक्षम हुआ",
        "message": "Two-factor authentication (TOTP) has been enabled on your CareVoice account.",
        "message_hi": "आपके CareVoice खाते पर दो-कारक प्रमाणीकरण (TOTP) सक्षम कर दिया गया है।",
    },
    "totp_disabled": {
        "category": "security",
        "title": "Authenticator 2FA disabled",
        "title_hi": "ऑथेंटिकेटर 2FA बंद किया गया",
        "message": "Two-factor authentication (TOTP) was disabled on your CareVoice account. Review Security & Passkeys if this was not you.",
        "message_hi": "आपके CareVoice खाते से दो-कारक प्रमाणीकरण (TOTP) बंद किया गया है। यदि यह आपने नहीं किया, तो सुरक्षा व पासकी जांचें।",
    },
    "billing.refund.failed": {
        "category": "billing",
        "title": "Refund status update",
        "title_hi": "रिफंड स्थिति अपडेट",
        "message": "A refund reconciliation reported a failed status. Contact the clinic billing desk if needed.",
        "message_hi": "रिफंड मिलान में विफल स्थिति दर्ज हुई है। आवश्यकता होने पर क्लिनिक बिलिंग डेस्क से संपर्क करें।",
    },
    "vitals_anomaly_alert": {
        "category": "clinical",
        "title": "Urgent wearable vital alert",
        "title_hi": "महत्वपूर्ण वियरेबल वाइटल अलर्ट",
        "message": "A synced wearable reading crossed an urgent safety threshold. Review Health Records or call 112/108 for emergencies.",
        "message_hi": "एक सिंक किया गया वियरेबल मान सुरक्षा सीमा से बाहर है। स्वास्थ्य रिकॉर्ड देखें या आपातकाल में 112/108 पर कॉल करें।",
    },
    "care_reminder_due": {
        "category": "reminders",
        "title": "Post-visit follow-up reminder",
        "title_hi": "विज़िट के बाद फ़ॉलो-अप अनुस्मारक",
        "message": "You have a care follow-up check-in ready. Open CareVoice Reminders to review and acknowledge.",
        "message_hi": "आपका फ़ॉलो-अप चेक-इन तैयार है। समीक्षा और पुष्टि के लिए CareVoice अनुस्मारक खोलें।",
    },
}


def category_for_event(event_type: str) -> str:
    if event_type in NOTIFICATION_EVENT_CATALOG:
        return NOTIFICATION_EVENT_CATALOG[event_type]["category"]
    prefix = (event_type or "").split(".", 1)[0].lower()
    if prefix in {"appointment", "appointments"}:
        return "appointments"
    if prefix in {"billing", "payment", "refund", "invoice"}:
        return "billing"
    if prefix in {"clinical", "records", "prescription", "report"}:
        return "clinical"
    if prefix in {"escalation", "escalations"}:
        return "escalation"
    if prefix in {"provider", "hospital", "admin", "account"}:
        return "account"
    if prefix in {"security", "passkey", "sessions"} or "passkey" in (event_type or "").lower():
        return "security"
    if "reminder" in (event_type or "").lower():
        return "reminders"
    if "vitals" in (event_type or "").lower():
        return "clinical"
    return "general"


def event_prefixes_for_category(category: str | None) -> list[str]:
    normalized = (category or "").strip().lower()
    if normalized in {"appointments", "appointment"}:
        return ["appointment."]
    if normalized == "billing":
        return ["billing."]
    if normalized == "clinical":
        return ["clinical.", "vitals_"]
    if normalized in {"escalation", "escalations"}:
        return ["escalation."]
    if normalized == "account":
        return ["provider.", "hospital.", "admin.", "account."]
    if normalized == "security":
        return ["security.", "passkey_", "sessions_"]
    if normalized in {"reminders", "reminder"}:
        return ["care_reminder"]
    return []


def serialize_notification(item: NotificationDelivery) -> dict:
    copy = NOTIFICATION_EVENT_CATALOG.get(item.event_type)
    if copy is None:
        copy = {
            "category": category_for_event(item.event_type),
            "title": "CareVoice portal update",
            "title_hi": "CareVoice पोर्टल अपडेट",
            "message": f"Account update ({item.event_type}) recorded.",
            "message_hi": f"खाता अपडेट ({item.event_type}) दर्ज किया गया है।",
        }
    return {
        "id": item.id,
        "event_type": item.event_type,
        "category": copy["category"],
        "channel": item.channel,
        "status": item.status,
        "is_read": bool(getattr(item, "is_read", False)),
        "read_at": getattr(item, "read_at", None),
        "created_at": item.created_at,
        "title": copy["title"],
        "title_hi": copy["title_hi"],
        "message": copy["message"],
        "message_hi": copy["message_hi"],
    }
