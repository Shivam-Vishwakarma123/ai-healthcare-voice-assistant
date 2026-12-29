from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


# ============================================================================
# Clinical Notes
# ============================================================================

class ClinicalNoteBase(BaseModel):
    note_type: str = Field(default="consultation_note", description="consultation_note, soap_note, progress_note")
    chief_complaint: str | None = None
    history_of_present_illness: str | None = None
    examination_findings: str | None = None
    assessment: str | None = None
    plan: str | None = None
    follow_up_instructions: str | None = None


class ClinicalNoteCreate(ClinicalNoteBase):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int = Field(gt=0)
    appointment_id: int | None = Field(default=None, gt=0)
    is_ai_draft: bool = False


class ClinicalNoteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chief_complaint: str | None = Field(default=None, max_length=1000)
    history_of_present_illness: str | None = Field(default=None, max_length=8000)
    examination_findings: str | None = Field(default=None, max_length=8000)
    assessment: str | None = Field(default=None, max_length=4000)
    plan: str | None = Field(default=None, max_length=4000)
    follow_up_instructions: str | None = Field(default=None, max_length=4000)


class ClinicalNoteRead(ClinicalNoteBase):
    id: int
    patient_user_id: int
    doctor_id: int
    doctor_name: str | None = None
    hospital_name: str | None = None
    appointment_id: int | None = None
    is_ai_draft: bool
    status: str
    version: int
    finalized_at: datetime | None = None
    finalized_by_user_id: int | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ClinicalNoteAIDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int = Field(gt=0)
    appointment_id: int | None = Field(default=None, gt=0)
    conversation_id: int | None = Field(default=None, gt=0)
    symptoms_context: str | None = Field(default=None, max_length=4000)
    clinician_notes: str | None = Field(default=None, max_length=4000)


# ============================================================================
# Prescriptions
# ============================================================================

class PrescriptionItemBase(BaseModel):
    medication_name: str
    strength: str | None = None
    dosage_form: str = "tablet"
    route: str = "oral"
    frequency: str = "1-0-1 (Twice daily after meals)"
    duration: str = "5 days"
    quantity: str | None = "10 tablets"
    instructions: str | None = "Take after food with plenty of water"


class PrescriptionItemCreate(PrescriptionItemBase):
    model_config = ConfigDict(extra="forbid")


class PrescriptionItemRead(PrescriptionItemBase):
    id: int
    prescription_id: int

    model_config = ConfigDict(from_attributes=True)


class PrescriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int = Field(gt=0)
    appointment_id: int | None = Field(default=None, gt=0)
    diagnosis: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=4000)
    allergy_warnings: list[str] = Field(default_factory=list)
    is_ai_draft: bool = False
    items: list[PrescriptionItemCreate] = Field(default_factory=list, max_length=50)


class PrescriptionRead(BaseModel):
    id: int
    prescription_number: str
    patient_user_id: int
    patient_name: str | None = None
    doctor_id: int
    doctor_name: str | None = None
    hospital_name: str | None = None
    appointment_id: int | None = None
    diagnosis: str | None = None
    notes: str | None = None
    allergy_warnings: list[str] = Field(default_factory=list)
    is_ai_draft: bool
    status: str
    finalized_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    items: list[PrescriptionItemRead] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class PrescriptionAIDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int = Field(gt=0)
    appointment_id: int | None = Field(default=None, gt=0)
    diagnosis_hint: str = Field(max_length=500)
    symptoms_context: str | None = Field(default=None, max_length=4000)


# ============================================================================
# Medical Reports & AI Summaries
# ============================================================================

class MedicalReportCreate(BaseModel):
    patient_user_id: int
    appointment_id: int | None = None
    conversation_id: int | None = None
    report_type: str = "symptom_assessment"
    title: str
    summary: str
    urgency_level: str = "routine"
    red_flags: list[str] = Field(default_factory=list)
    findings: list[dict[str, Any]] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    evidence_sources: list[dict[str, Any]] = Field(default_factory=list)
    uncertainty_notes: str | None = None
    disclaimer: str | None = None
    model_metadata: dict[str, Any] = Field(default_factory=dict)


class MedicalReportRead(BaseModel):
    id: int
    report_id: str
    patient_user_id: int
    doctor_id: int | None = None
    doctor_name: str | None = None
    appointment_id: int | None = None
    conversation_id: int | None = None
    report_type: str
    title: str
    summary: str
    urgency_level: str
    red_flags: list[str] = Field(default_factory=list)
    findings: list[dict[str, Any]] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    evidence_sources: list[dict[str, Any]] = Field(default_factory=list)
    uncertainty_notes: str | None = None
    disclaimer: str
    model_metadata: dict[str, Any] = Field(default_factory=dict)
    status: str
    reviewed_by_doctor_id: int | None = None
    reviewed_by_doctor_name: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class MedicalReportGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int | None = Field(default=None, gt=0)
    conversation_id: int | None = None
    appointment_id: int | None = None
    report_type: Literal[
        "symptom_assessment",
        "conversation_summary",
        "health_timeline",
        "pre_appointment_summary",
        "visit_summary",
        "follow_up_summary",
    ] = "symptom_assessment"


# ============================================================================
# Allergies & Conditions
# ============================================================================

class PatientAllergyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allergen_or_condition: str = Field(min_length=1, max_length=240)
    category: Literal["allergy", "chronic_condition", "medication_reaction"] = "allergy"
    severity: Literal["mild", "moderate", "severe", "life_threatening"] = "mild"
    reaction: str | None = Field(default=None, max_length=500)


class PatientAllergyRead(BaseModel):
    id: int
    patient_user_id: int
    allergen_or_condition: str
    category: str
    severity: str
    reaction: str | None = None
    is_active: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ============================================================================
# Medical Documents
# ============================================================================

class MedicalDocumentRead(BaseModel):
    id: int
    patient_user_id: int
    uploaded_by_user_id: int | None = None
    title: str
    document_type: str
    file_size: int
    mime_type: str
    notes: str | None = None
    extracted_data: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PatientVitalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recorded_at: datetime | None = None
    bp_systolic: int | None = Field(None, ge=50, le=280)
    bp_diastolic: int | None = Field(None, ge=30, le=180)
    heart_rate: int | None = Field(None, ge=30, le=240)
    spo2: int | None = Field(None, ge=50, le=100)
    temperature_f: float | None = Field(None, ge=90.0, le=110.0)
    respiratory_rate: int | None = Field(None, ge=6, le=60)
    blood_glucose: float | None = Field(None, ge=20.0, le=600.0)
    weight_kg: float | None = Field(None, ge=1.0, le=300.0)
    status: str = "normal"
    notes: str | None = None
    source: str = "clinical_encounter"
    encounter_id: int | None = None


class PatientVitalRead(BaseModel):
    id: int | str
    patient_user_id: int
    recorded_at: datetime
    bp_systolic: int | None = None
    bp_diastolic: int | None = None
    heart_rate: int | None = None
    spo2: int | None = None
    temperature_f: float | None = None
    respiratory_rate: int | None = None
    blood_glucose: float | None = None
    weight_kg: float | None = None
    status: str = "normal"
    notes: str | None = None
    source: str = "manual"
    device_name: str | None = None
    external_reading_id: str | None = None
    anomaly_flagged: bool = False
    anomaly_reason: str | None = None
    encounter_id: int | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class WearableVitalReadingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recorded_at: datetime
    spo2: int | None = Field(default=None, ge=50, le=100)
    heart_rate: int | None = Field(default=None, ge=25, le=260)
    systolic_bp: int | None = Field(default=None, ge=50, le=280)
    diastolic_bp: int | None = Field(default=None, ge=30, le=180)
    blood_glucose: float | None = Field(default=None, ge=20.0, le=700.0)
    temperature_f: float | None = Field(default=None, ge=90.0, le=110.0)
    respiratory_rate: int | None = Field(default=None, ge=6, le=60)
    weight_kg: float | None = Field(default=None, ge=1.0, le=300.0)
    source: Literal["manual", "apple_health", "google_health_connect", "wearable_api"] = "wearable_api"
    device_name: str | None = Field(default=None, max_length=120)
    external_reading_id: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=500)


class AppleHealthSampleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=2, max_length=120)
    value: float
    startDate: datetime
    sourceName: str | None = Field(default=None, max_length=120)
    uuid: str | None = Field(default=None, max_length=128)


class HealthConnectSampleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recordType: str = Field(min_length=2, max_length=120)
    value: float | None = None
    systolic: int | None = Field(default=None, ge=50, le=280)
    diastolic: int | None = Field(default=None, ge=30, le=180)
    time: datetime
    deviceModel: str | None = Field(default=None, max_length=120)
    metadataId: str | None = Field(default=None, max_length=128)


class WearableVitalsSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    readings: list[WearableVitalReadingIn] = Field(default_factory=list, max_length=50)
    apple_health_samples: list[AppleHealthSampleIn] = Field(default_factory=list, max_length=50)
    health_connect_samples: list[HealthConnectSampleIn] = Field(default_factory=list, max_length=50)


class WearableAnomalyOut(BaseModel):
    vital_id: int
    recorded_at: datetime
    source: str
    severity: Literal["warning", "critical"]
    reason: str
    device_name: str | None = None


class WearableVitalsSyncResponse(BaseModel):
    inserted_count: int
    skipped_duplicates_count: int
    anomalies: list[WearableAnomalyOut] = Field(default_factory=list)
    urgent_guidance_banner: str | None = None
    urgent_guidance_banner_hi: str | None = None


class CareReminderRead(BaseModel):
    id: int
    patient_user_id: int
    appointment_id: int | None = None
    hospital_id: int | None = None
    reminder_type: str
    scheduled_for: datetime
    channel: str
    status: str
    message_en: str
    message_hi: str
    acknowledged_at: datetime | None = None
    created_at: datetime
    is_due: bool = False
    is_overdue: bool = False

    model_config = ConfigDict(from_attributes=True)


class PatientReminderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reminder_type: Literal["medication_adherence", "post_visit_checkin", "upcoming_appointment"] = "medication_adherence"
    scheduled_for: datetime
    channel: Literal["in_app", "sms", "email"] = "in_app"
    message_en: str = Field(min_length=3, max_length=600)
    message_hi: str | None = Field(default=None, max_length=600)


class ProviderReminderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reminder_type: Literal["post_visit_checkin", "medication_adherence", "upcoming_appointment"] = "post_visit_checkin"
    channel: Literal["in_app", "sms", "email"] = "in_app"
    message_en: str | None = Field(default=None, min_length=5, max_length=600)
    message_hi: str | None = Field(default=None, min_length=5, max_length=600)


class OverdueReminderItem(BaseModel):
    reminder_id: int
    appointment_id: int | None = None
    hospital_id: int | None = None
    reminder_type: str
    scheduled_for: datetime
    hours_overdue: int
    status: str


class OverdueRemindersResponse(BaseModel):
    overdue_count: int
    items: list[OverdueReminderItem] = Field(default_factory=list)


# ============================================================================
# Timeline & Patient Overview
# ============================================================================

class PatientTimelineEvent(BaseModel):
    id: str
    event_type: str  # assessment, conversation, appointment, note, prescription, report, document, allergy
    category: str  # ai, clinician, patient, operational
    title: str
    description: str
    timestamp: datetime
    actor_name: str | None = None
    actor_role: str | None = None
    urgency_level: str | None = None
    status: str | None = None
    resource_id: int | str
    details: dict[str, Any] = Field(default_factory=dict)


class PatientTimelineResponse(BaseModel):
    patient_user_id: int
    patient_name: str
    events: list[PatientTimelineEvent]
    total_count: int


class PatientOverviewResponse(BaseModel):
    patient_user_id: int
    full_name: str
    email: str
    age: int | None = None
    gender: str | None = None
    allergies: list[PatientAllergyRead] = Field(default_factory=list)
    recent_assessments: list[dict[str, Any]] = Field(default_factory=list)
    recent_reports: list[MedicalReportRead] = Field(default_factory=list)
    recent_prescriptions: list[PrescriptionRead] = Field(default_factory=list)
    recent_notes: list[ClinicalNoteRead] = Field(default_factory=list)
    recent_vitals: list[dict[str, Any]] = Field(default_factory=list)
    recent_invoices: list[dict[str, Any]] = Field(default_factory=list)
    upcoming_appointments: list[dict[str, Any]] = Field(default_factory=list)
    past_appointments: list[dict[str, Any]] = Field(default_factory=list)
    total_counts: dict[str, int] = Field(default_factory=dict)
    follow_up_tasks: list[dict[str, Any]] = Field(default_factory=list)
    care_team: list[dict[str, Any]] = Field(default_factory=list)
    health_status_summary: str | None = None


# ============================================================================
# Doctor Workspace Overview
# ============================================================================

class AssignedPatientSummary(BaseModel):
    patient_user_id: int
    patient_name: str
    email: str
    last_appointment: datetime | None = None
    next_appointment: datetime | None = None
    active_allergies_count: int = 0
    pending_ai_assessments_count: int = 0
    total_prescriptions_count: int = 0
    flagged_vitals_count: int = 0
    latest_flagged_vital_at: datetime | None = None


class DoctorWorkspaceResponse(BaseModel):
    doctor_id: int
    doctor_name: str
    specialty: str
    hospital_name: str | None = None
    assigned_patients: list[AssignedPatientSummary]
    today_appointments: list[dict[str, Any]]
    recent_ai_assessments: list[dict[str, Any]]


# ============================================================================
# Ambient Scribe & Protocol Monitor
# ============================================================================

class AmbientScribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transcript: str | None = Field(default=None, max_length=12000)
    patient_user_id: int | None = None
    doctor_id: int | None = None
    appointment_id: int | None = None
    language: str = "en"


class AmbientScribeResponse(BaseModel):
    note_id: int
    is_ai_draft: bool = True
    status: str = "draft"
    subjective: str
    objective: str
    assessment: str
    plan: str
    chief_complaint: str
    follow_up_instructions: str
    vitals_extracted: dict[str, str] = Field(default_factory=dict)
    allergies_noted: list[str] = Field(default_factory=list)
    prescriptions_drafted: list[dict[str, Any]] = Field(default_factory=list)
    signature_required: bool = True
    message: str


class VitalsEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spo2: float | None = None
    heart_rate: int | None = None
    systolic_bp: int | None = None
    diastolic_bp: int | None = None
    blood_glucose: float | None = None
    temperature: float | None = None
    respiratory_rate: int | None = None
    hematocrit: float | None = None
    hematocrit_baseline: float | None = None
    platelet_count: int | None = None
    platelet_count_baseline: int | None = None
    dengue_diagnosed: bool = False
    headache_present: bool = False
    headache_onset_minutes: float | None = None
    headache_snoop_criteria: list[str] = Field(default_factory=list)
    dehydration_signs: list[str] = Field(default_factory=list)
    dehydration_present: bool = False


class VitalsEvaluationResponse(BaseModel):
    critical_alert: bool
    evaluated_at: str
    alerts: list[dict[str, Any]] = Field(default_factory=list)
    protocols_triggered: list[str] = Field(default_factory=list)


class PrescriptionValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int = Field(gt=0)
    medications: list[str] = Field(max_length=50)
    conditions: list[str] = Field(default_factory=list)
    vitals: dict[str, Any] = Field(default_factory=dict)


class PrescriptionValidationResponse(BaseModel):
    is_safe: bool
    hard_blocks: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    duplicate_classes: list[str] = Field(default_factory=list)


class PatientGuideResponse(BaseModel):
    appointment_id: int
    patient_name: str
    doctor_name: str
    specialty: str
    language: str
    title: str
    overview: str
    medications: list[dict[str, str]] = Field(default_factory=list)
    follow_up_instructions: str
    red_flag_warnings: list[str] = Field(default_factory=list)
    emergency_contacts: list[str] = Field(default_factory=list)
    disclaimer: str
    finalized_at: str


class ConsentUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consent_to_store: bool = True
    consent_to_share_with_doctors: bool = True
    consent_anonymized_research: bool = False


class ShareLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_user_id: int = Field(gt=0)
    pin: str = Field(min_length=4, max_length=8)
    expires_hours: int = Field(default=48, ge=1, le=48)


class ShareLinkResponse(BaseModel):
    share_token: str
    expires_at: str
    pin_protected: bool = True
    instructions: str

