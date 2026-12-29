from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.schemas.clinical import (
    AppleHealthSampleIn,
    HealthConnectSampleIn,
    WearableVitalReadingIn,
    WearableVitalsSyncRequest,
)


@dataclass
class AnomalyEvaluation:
    flagged: bool
    severity: str | None  # "critical" | "warning" | None
    reason: str | None
    computed_status: str


def to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def evaluate_wearable_thresholds(
    *,
    spo2: int | None = None,
    heart_rate: int | None = None,
    systolic_bp: int | None = None,
    diastolic_bp: int | None = None,
    blood_glucose: float | None = None,
    temperature_f: float | None = None,
) -> AnomalyEvaluation:
    """Deterministic physiological threshold checks (zero LLM involvement).

    Thresholds:
    - SpO2 < 92 -> critical low oxygen alert; 92..93 -> warning
    - Heart rate > 130 or < 45 -> critical heart rate alert
    - Systolic BP >= 180 or diastolic BP >= 120 -> severe blood pressure alert
    - Blood glucose < 54 or >= 300 -> urgent glucose alert
    """
    critical_reasons: list[str] = []
    warning_reasons: list[str] = []

    if spo2 is not None:
        if spo2 < 92:
            critical_reasons.append(f"SpO2 {spo2}% (below 92% urgent threshold)")
        elif spo2 < 94:
            warning_reasons.append(f"SpO2 {spo2}% (below 94% caution threshold)")

    if heart_rate is not None:
        if heart_rate > 130:
            critical_reasons.append(f"Heart rate {heart_rate} bpm (above 130 bpm threshold)")
        elif heart_rate < 45:
            critical_reasons.append(f"Heart rate {heart_rate} bpm (below 45 bpm threshold)")

    if (systolic_bp is not None and systolic_bp >= 180) or (diastolic_bp is not None and diastolic_bp >= 120):
        bp_text = f"{systolic_bp or '—'}/{diastolic_bp or '—'} mmHg"
        critical_reasons.append(f"Severe BP {bp_text} (>= 180/120 threshold)")

    if blood_glucose is not None:
        if blood_glucose < 54:
            critical_reasons.append(f"Glucose {blood_glucose:g} mg/dL (below 54 mg/dL urgent threshold)")
        elif blood_glucose >= 300:
            critical_reasons.append(f"Glucose {blood_glucose:g} mg/dL (>= 300 mg/dL urgent threshold)")

    all_reasons = critical_reasons + warning_reasons
    if critical_reasons:
        return AnomalyEvaluation(
            flagged=True,
            severity="critical",
            reason="; ".join(all_reasons)[:255],
            computed_status="critical_alert",
        )
    if warning_reasons:
        return AnomalyEvaluation(
            flagged=True,
            severity="warning",
            reason="; ".join(all_reasons)[:255],
            computed_status="warning",
        )

    # Non-anomalous baseline status classification (matching manual record_patient_vital)
    if (systolic_bp is not None and systolic_bp >= 140) or (diastolic_bp is not None and diastolic_bp >= 90):
        status = "stage_1_hypertension"
    elif (systolic_bp is not None and systolic_bp >= 130) or (diastolic_bp is not None and diastolic_bp >= 85):
        status = "elevated"
    elif temperature_f is not None and temperature_f >= 100.4:
        status = "febrile"
    else:
        status = "normal"
    return AnomalyEvaluation(flagged=False, severity=None, reason=None, computed_status=status)


def _normalize_apple_health(sample: AppleHealthSampleIn) -> WearableVitalReadingIn | None:
    kind = sample.type.strip().lower()
    kwargs: dict = {
        "recorded_at": to_utc(sample.startDate),
        "source": "apple_health",
        "device_name": (sample.sourceName or "Apple Health")[:120],
        "external_reading_id": sample.uuid[:128] if sample.uuid else None,
    }
    if "oxygensaturation" in kind or "spo2" in kind:
        val = sample.value * 100.0 if 0 < sample.value <= 1.0 else sample.value
        kwargs["spo2"] = int(round(val))
    elif "heartrate" in kind or "heart_rate" in kind:
        kwargs["heart_rate"] = int(round(sample.value))
    elif "bloodpressuresystolic" in kind:
        kwargs["systolic_bp"] = int(round(sample.value))
    elif "bloodpressurediastolic" in kind:
        kwargs["diastolic_bp"] = int(round(sample.value))
    elif "bloodglucose" in kind or "glucose" in kind:
        kwargs["blood_glucose"] = round(float(sample.value), 1)
    elif "bodymass" in kind or "weight" in kind:
        kwargs["weight_kg"] = round(float(sample.value), 1)
    elif "bodytemperature" in kind:
        temp = float(sample.value)
        kwargs["temperature_f"] = round(temp * 9 / 5 + 32, 1) if temp < 45 else round(temp, 1)
    else:
        return None
    return WearableVitalReadingIn(**kwargs)


def _normalize_health_connect(sample: HealthConnectSampleIn) -> WearableVitalReadingIn | None:
    kind = sample.recordType.strip().lower()
    kwargs: dict = {
        "recorded_at": to_utc(sample.time),
        "source": "google_health_connect",
        "device_name": (sample.deviceModel or "Google Health Connect")[:120],
        "external_reading_id": sample.metadataId[:128] if sample.metadataId else None,
    }
    if "oxygensaturation" in kind or "spo2" in kind:
        if sample.value is None:
            return None
        val = sample.value * 100.0 if 0 < sample.value <= 1.0 else sample.value
        kwargs["spo2"] = int(round(val))
    elif "heartrate" in kind or "heart_rate" in kind:
        if sample.value is None:
            return None
        kwargs["heart_rate"] = int(round(sample.value))
    elif "bloodpressure" in kind or "blood_pressure" in kind:
        if sample.systolic is None and sample.diastolic is None:
            return None
        kwargs["systolic_bp"] = sample.systolic
        kwargs["diastolic_bp"] = sample.diastolic
    elif "glucose" in kind:
        if sample.value is None:
            return None
        kwargs["blood_glucose"] = round(float(sample.value), 1)
    elif "weight" in kind:
        if sample.value is None:
            return None
        kwargs["weight_kg"] = round(float(sample.value), 1)
    elif "temperature" in kind:
        if sample.value is None:
            return None
        temp = float(sample.value)
        kwargs["temperature_f"] = round(temp * 9 / 5 + 32, 1) if temp < 45 else round(temp, 1)
    else:
        return None
    return WearableVitalReadingIn(**kwargs)


def normalize_sync_payload(payload: WearableVitalsSyncRequest) -> list[WearableVitalReadingIn]:
    normalized: list[WearableVitalReadingIn] = []
    for item in payload.readings:
        has_metric = any(
            getattr(item, field) is not None
            for field in (
                "spo2",
                "heart_rate",
                "systolic_bp",
                "diastolic_bp",
                "blood_glucose",
                "temperature_f",
                "respiratory_rate",
                "weight_kg",
            )
        )
        if not has_metric:
            continue
        normalized.append(item.model_copy(update={"recorded_at": to_utc(item.recorded_at)}))

    for sample in payload.apple_health_samples:
        converted = _normalize_apple_health(sample)
        if converted is not None:
            normalized.append(converted)

    for sample in payload.health_connect_samples:
        converted = _normalize_health_connect(sample)
        if converted is not None:
            normalized.append(converted)

    return normalized


URGENT_GUIDANCE_EN = (
    "One or more synced readings crossed urgent physiological thresholds. This is not a diagnosis — "
    "re-check the sensor reading, contact your clinic promptly, and call 112 or 108 immediately if you "
    "have chest pain, shortness of breath, fainting, confusion, or severe symptoms."
)

URGENT_GUIDANCE_HI = (
    "एक या अधिक सिंक किए गए मान महत्वपूर्ण सुरक्षा सीमा से बाहर हैं। यह चिकित्सकीय निदान नहीं है — "
    "रीडिंग दोबारा जाँचें, अपने क्लिनिक से तुरंत संपर्क करें, और सीने में दर्द, सांस फूलने, बेहोशी या गंभीर लक्षण होने पर तुरंत 112 या 108 पर कॉल करें।"
)
