from datetime import date, datetime, time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator


def _valid_http_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Website must be an absolute HTTP or HTTPS URL.")
    return value.strip()


from app.core.country_registry import DEFAULT_COUNTRY_CODE, validate_postal_code
from app.core.currency import format_minor_units


def _valid_tz(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    try:
        ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ValueError("Timezone must be a valid IANA timezone.") from exc
    return cleaned


class DoctorHospitalGeoRead(BaseModel):
    id: int
    name: str
    address: str | None = None
    city: str | None = None
    state: str | None = None
    country_code: str = DEFAULT_COUNTRY_CODE
    postal_code: str | None = None
    pin_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    is_emergency_capable: bool = False
    directions_url: str | None = None
    google_maps_directions_url: str | None = None
    osm_directions_url: str | None = None

    @model_validator(mode="after")
    def sync_aliases(self):
        if self.pin_code is None and self.postal_code is not None:
            self.pin_code = self.postal_code
        if self.directions_url is None and self.google_maps_directions_url is not None:
            self.directions_url = self.google_maps_directions_url
        if self.google_maps_directions_url is None and self.directions_url is not None:
            self.google_maps_directions_url = self.directions_url
        return self


class HospitalRead(BaseModel):
    id: int
    name: str
    city: str
    state: str
    country_code: str = DEFAULT_COUNTRY_CODE
    postal_code: str | None = None
    pin_code: str | None = None
    digital_address_code: str | None = None
    admin_area_1: str | None = None
    admin_area_2: str | None = None
    locality: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    geocode_source: str | None = None
    geocode_precision: str | None = None
    timezone: str = "Asia/Kolkata"
    currency_code: str = "INR"
    is_emergency_capable: bool = False
    departments: str
    description: str
    address: str | None = None
    phone: str | None = None
    website: str | None = None
    verified: bool
    verification_status: str
    distance_km: float | None = None
    distance_note: str | None = None
    postal_match_level: str | None = None
    directions_url: str | None = None
    google_maps_directions_url: str | None = None
    osm_directions_url: str | None = None
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def populate_pin_alias(self):
        if self.pin_code is None and self.postal_code is not None:
            self.pin_code = self.postal_code
        if self.directions_url is None and self.google_maps_directions_url is not None:
            self.directions_url = self.google_maps_directions_url
        if self.google_maps_directions_url is None and self.directions_url is not None:
            self.google_maps_directions_url = self.directions_url
        return self


class QualificationRead(BaseModel):
    id: int
    degree: str
    institution: str
    completion_year: int | None
    verification_status: str

    model_config = ConfigDict(from_attributes=True)


class QualificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    degree: str = Field(min_length=1, max_length=120)
    institution: str = Field(min_length=1, max_length=180)
    completion_year: int | None = Field(default=None, ge=1950, le=2100)


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day_of_week: int = Field(ge=0, le=6)
    starts_at: time
    ends_at: time
    timezone: str = Field(default="Asia/Kolkata", min_length=1, max_length=64)
    consultation_type: str = Field(default="in_person", pattern="^(in_person|online|phone)$")
    is_active: bool = True

    @model_validator(mode="after")
    def validate_time_range(self):
        if self.starts_at.tzinfo is not None or self.ends_at.tzinfo is not None:
            raise ValueError("Schedule times are local wall-clock times; provide timezone separately.")
        if self.starts_at.second or self.starts_at.microsecond or self.ends_at.second or self.ends_at.microsecond:
            raise ValueError("Schedule boundaries must use whole minutes.")
        if self.starts_at >= self.ends_at:
            raise ValueError("Schedule start time must be before its end time.")
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Schedule timezone must be a valid IANA timezone.") from exc
        return self


class ScheduleRead(ScheduleInput):
    id: int

    model_config = ConfigDict(from_attributes=True)


class DoctorProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bio: str | None = Field(default=None, max_length=2000)
    specialty: str | None = Field(default=None, min_length=2, max_length=120)
    specialties: list[str] | None = Field(default=None, max_length=10)
    languages: list[str] | None = Field(default=None, max_length=12)
    consultation_types: list[str] | None = Field(default=None, max_length=3)
    qualifications: list[QualificationInput] | None = Field(default=None, max_length=20)


class HospitalProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=180)
    city: str | None = Field(default=None, min_length=1, max_length=80)
    state: str | None = Field(default=None, min_length=1, max_length=80)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    postal_code: str | None = Field(default=None, max_length=20)
    pin_code: str | None = Field(default=None, max_length=20)
    digital_address_code: str | None = Field(default=None, max_length=32)
    admin_area_1: str | None = Field(default=None, max_length=100)
    admin_area_2: str | None = Field(default=None, max_length=100)
    locality: str | None = Field(default=None, max_length=100)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    geocode_source: str | None = Field(default=None, max_length=40)
    geocode_precision: str | None = Field(default=None, max_length=24)
    timezone: str | None = Field(default=None, max_length=64)
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    is_emergency_capable: bool | None = None
    departments: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=2000)
    address: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    website: str | None = Field(default=None, max_length=255)

    @field_validator("website")
    @classmethod
    def validate_website(cls, value: str | None) -> str | None:
        return _valid_http_url(value)

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value: str | None) -> str | None:
        return _valid_tz(value)

    @model_validator(mode="after")
    def sync_postal_alias(self):
        if self.postal_code is None and self.pin_code is not None:
            self.postal_code = self.pin_code
        if self.country_code is not None:
            self.country_code = self.country_code.strip().upper()
        if self.currency_code is not None:
            self.currency_code = self.currency_code.strip().upper()
        if self.postal_code is not None and self.postal_code.strip():
            cc = self.country_code or DEFAULT_COUNTRY_CODE
            if not validate_postal_code(self.postal_code, cc, allow_aps=True):
                raise ValueError(f"Invalid postal/PIN code for country {cc}.")
        return self


class VerificationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_status: str = Field(pattern="^(pending|verified|rejected)$")


class DoctorRead(BaseModel):
    id: int
    hospital_id: int | None
    full_name: str
    specialty: str
    languages: list[str]
    specialties: list[str]
    consultation_types: list[str]
    qualifications: list[QualificationRead]
    schedules: list[ScheduleRead]
    bio: str
    fee_minor: int
    verified: bool
    verification_status: str
    is_active: bool
    experience_years: int
    consultation_mode: str
    hospital_name: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    country_code: str = DEFAULT_COUNTRY_CODE
    postal_code: str | None = None
    pin_code: str | None = None
    timezone: str = "Asia/Kolkata"
    currency_code: str = "INR"
    fee_formatted: str | None = None
    is_emergency_capable: bool = False
    distance_km: float | None = None
    distance_note: str | None = None
    postal_match_level: str | None = None
    directions_url: str | None = None
    google_maps_directions_url: str | None = None
    osm_directions_url: str | None = None
    hospital: DoctorHospitalGeoRead | None = None
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def populate_doctor_computed(self):
        if self.pin_code is None and self.postal_code is not None:
            self.pin_code = self.postal_code
        if self.directions_url is None and self.google_maps_directions_url is not None:
            self.directions_url = self.google_maps_directions_url
        if self.google_maps_directions_url is None and self.directions_url is not None:
            self.google_maps_directions_url = self.directions_url
        if self.fee_formatted is None:
            self.fee_formatted = format_minor_units(self.fee_minor, self.currency_code)
        return self


class DoctorRecommendation(BaseModel):
    doctor_id: int
    doctor_name: str
    specialty: str
    hospital_id: int | None = None
    hospital_name: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    score: float
    match_reasons: list[str]
    fee_minor: int
    currency_code: str = "INR"
    fee_formatted: str | None = None
    country_code: str = DEFAULT_COUNTRY_CODE
    postal_code: str | None = None
    pin_code: str | None = None
    timezone: str = "Asia/Kolkata"
    is_emergency_capable: bool = False
    distance_km: float | None = None
    distance_note: str | None = None
    postal_match_level: str | None = None
    next_available_slot_iso: str | None = None
    next_available_slot_local: str | None = None
    directions_url: str | None = None
    google_maps_directions_url: str | None = None
    osm_directions_url: str | None = None
    hospital: DoctorHospitalGeoRead | None = None
    available_slots: list[str] = Field(default_factory=list)
    schedules: list[ScheduleRead] = Field(default_factory=list)
    availability_note: str = "Published recurring hours are not real-time appointment availability."

    @model_validator(mode="after")
    def populate_rec_computed(self):
        if self.pin_code is None and self.postal_code is not None:
            self.pin_code = self.postal_code
        if self.directions_url is None and self.google_maps_directions_url is not None:
            self.directions_url = self.google_maps_directions_url
        if self.google_maps_directions_url is None and self.directions_url is not None:
            self.google_maps_directions_url = self.directions_url
        if self.fee_formatted is None:
            self.fee_formatted = format_minor_units(self.fee_minor, self.currency_code)
        return self


class DoctorPage(BaseModel):
    items: list[DoctorRead]
    total: int
    limit: int
    offset: int


class HospitalPage(BaseModel):
    items: list[HospitalRead]
    total: int
    limit: int
    offset: int


class RecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symptoms: str = Field(default="", max_length=1000)
    specialty: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=80)
    language: str | None = Field(default=None, max_length=80)
    consultation_type: str | None = Field(default=None, pattern="^(in_person|online|phone)$")
    country_code: str = Field(default=DEFAULT_COUNTRY_CODE, min_length=2, max_length=2)
    postal_code: str | None = Field(default=None, max_length=20)
    pin_code: str | None = Field(default=None, max_length=20)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    radius_km: float = Field(default=25.0, ge=1.0, le=500.0)
    emergency_only: bool = False

    @model_validator(mode="after")
    def sync_postal_and_cc(self):
        if self.postal_code is None and self.pin_code is not None:
            self.postal_code = self.pin_code
        self.country_code = self.country_code.strip().upper()
        return self


class HospitalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=180)
    city: str = Field(min_length=1, max_length=80)
    state: str = Field(min_length=1, max_length=80)
    country_code: str = Field(default=DEFAULT_COUNTRY_CODE, min_length=2, max_length=2)
    postal_code: str | None = Field(default=None, max_length=20)
    pin_code: str | None = Field(default=None, max_length=20)
    digital_address_code: str | None = Field(default=None, max_length=32)
    admin_area_1: str | None = Field(default=None, max_length=100)
    admin_area_2: str | None = Field(default=None, max_length=100)
    locality: str | None = Field(default=None, max_length=100)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    geocode_source: str | None = Field(default=None, max_length=40)
    geocode_precision: str | None = Field(default=None, max_length=24)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)
    currency_code: str = Field(default="INR", min_length=3, max_length=3)
    is_emergency_capable: bool = False
    departments: str = Field(default="General Medicine", max_length=1000)
    description: str = Field(default="", max_length=2000)
    address: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    website: str | None = Field(default=None, max_length=255)

    @field_validator("website")
    @classmethod
    def validate_website(cls, value: str | None) -> str | None:
        return _valid_http_url(value)

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value: str) -> str:
        return _valid_tz(value) or "Asia/Kolkata"

    @model_validator(mode="after")
    def sync_postal_fields(self):
        self.country_code = self.country_code.strip().upper()
        self.currency_code = self.currency_code.strip().upper()
        if self.postal_code is None and self.pin_code is not None:
            self.postal_code = self.pin_code
        if self.postal_code and self.postal_code.strip():
            if not validate_postal_code(self.postal_code, self.country_code, allow_aps=True):
                raise ValueError(f"Invalid postal/PIN code for country {self.country_code}.")
        return self


class DoctorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=120)
    specialty: str = Field(min_length=2, max_length=120)
    fee_minor: int = Field(default=0, ge=0, le=10_000_000)
    experience_years: int = Field(default=0, ge=0, le=80)
    bio: str = Field(default="", max_length=2000)


class AppointmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: int = Field(gt=0)
    scheduled_for: datetime
    notes: str | None = Field(default=None, max_length=500)
    consultation_type: str = Field(default="in_person", pattern="^(in_person|online|phone)$")
    conversation_id: int | None = Field(default=None, gt=0)
    assessment_report_id: int | None = Field(default=None, gt=0)
    triage_urgency: str | None = Field(default=None, max_length=32)
    specialty_hint: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def require_timezone(self):
        if self.scheduled_for.tzinfo is None or self.scheduled_for.utcoffset() is None:
            raise ValueError("Appointment time must include a timezone.")
        return self


class AppointmentReject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)


class AppointmentReassign(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_doctor_id: int = Field(gt=0)
    reason: str = Field(default="Reassigned by clinic desk after SLA timeout.", max_length=500)


class AppointmentReschedule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_for: datetime
    consultation_type: str = Field(default="in_person", pattern="^(in_person|online|phone)$")
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_timezone(self):
        if self.scheduled_for.tzinfo is None or self.scheduled_for.utcoffset() is None:
            raise ValueError("Appointment time must include a timezone.")
        return self


class AppointmentCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class AppointmentSlotRead(BaseModel):
    scheduled_for: datetime
    local_date: date
    local_time: time
    timezone: str
    consultation_type: str


class AppointmentEventRead(BaseModel):
    id: int
    appointment_id: int
    actor_user_id: int | None
    event_type: str
    from_status: str | None
    to_status: str
    previous_scheduled_for: datetime | None
    scheduled_for: datetime | None
    reason: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AppointmentRead(BaseModel):
    id: int
    patient_user_id: int
    doctor_id: int
    hospital_id: int | None
    scheduled_for: datetime
    duration_minutes: int
    consultation_type: str = "in_person"
    status: str
    notes: str | None
    created_at: datetime
    doctor_name: str | None = None
    hospital_name: str | None = None
    specialty: str | None = None
    fee_minor: int = 0
    invoice_id: int | None = None
    invoice_status: str | None = None
    payment_status: str | None = None
    payment_transaction_id: str | None = None
    payment_is_demo: bool = False
    can_start_payment: bool = False
    payment_block_reason: str | None = None
    acceptance_status: str = "not_required"
    acceptance_sla_deadline_at: datetime | None = None
    doctor_decided_at: datetime | None = None
    doctor_decision_reason: str | None = None
    pre_visit_conversation_id: int | None = None
    pre_visit_report_id: int | None = None
    currency_code: str = "INR"
    fee_formatted: str | None = None
    timezone: str = "Asia/Kolkata"
    directions_url: str | None = None
    google_maps_directions_url: str | None = None
    osm_directions_url: str | None = None
    notification_summary: dict[str, str] | None = None
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def populate_appt_fee_formatted(self):
        if self.directions_url is None and self.google_maps_directions_url is not None:
            self.directions_url = self.google_maps_directions_url
        if self.google_maps_directions_url is None and self.directions_url is not None:
            self.google_maps_directions_url = self.directions_url
        if self.fee_formatted is None:
            self.fee_formatted = format_minor_units(self.fee_minor, self.currency_code)
        return self
