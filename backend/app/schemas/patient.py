import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.email_validation import normalize_email
from app.core.validators import strip_full_name as normalize_full_name

Gender = Literal["female", "male", "other", "prefer_not_to_say"]
BloodGroup = Literal["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown"]
PreferredLanguage = Literal["en", "hi"]
ConsultationMode = Literal["any", "in_person", "online"]

_E164_PHONE_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
_ABHA_DIGITS_RE = re.compile(r"^\d{14}$")


def _normalize_optional_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise ValueError(f"Must be at most {max_len} characters.")
    return cleaned


def _normalize_optional_phone(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[\s\-()]+", "", value.strip())
    if not cleaned:
        return None
    if not _E164_PHONE_RE.match(cleaned):
        raise ValueError("Phone number must use international E.164 format (e.g. +919876543210).")
    return cleaned


def _normalize_optional_abha(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    digits = re.sub(r"[\s\-]+", "", cleaned)
    if not _ABHA_DIGITS_RE.match(digits):
        raise ValueError("ABHA ID must contain 14 digits (e.g. 12-3456-7890-1234).")
    return f"{digits[:2]}-{digits[2:6]}-{digits[6:10]}-{digits[10:14]}"


def _normalize_string_list(values: list[str] | None, *, max_items: int = 30, max_item_len: int = 80) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if raw is None:
            continue
        cleaned = re.sub(r"\s+", " ", str(raw)).strip()
        if not cleaned:
            continue
        if len(cleaned) > max_item_len:
            raise ValueError(f"Each entry must be at most {max_item_len} characters.")
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) > max_items:
            raise ValueError(f"At most {max_items} entries are allowed.")
    return result


def compute_bmi_info(height_cm: float | None, weight_kg: float | None) -> tuple[float | None, str | None]:
    if not height_cm or not weight_kg or height_cm <= 0 or weight_kg <= 0:
        return None, None
    height_m = height_cm / 100.0
    bmi = round(weight_kg / (height_m * height_m), 1)
    if bmi < 18.5:
        category = "underweight"
    elif bmi < 25.0:
        category = "healthy_range"
    elif bmi < 30.0:
        category = "overweight"
    else:
        category = "obesity_range"
    return bmi, category


def compute_profile_completeness(
    *,
    full_name: str | None,
    age: int | None,
    gender: str | None,
    blood_group: str | None,
    height_cm: float | None,
    weight_kg: float | None,
    emergency_contact_name: str | None,
    emergency_contact_phone: str | None,
    preferred_language: str | None,
    preferred_consultation_mode: str | None,
) -> tuple[int, list[str]]:
    checks = [
        ("full_name", bool(full_name and full_name.strip())),
        ("age", age is not None),
        ("gender", bool(gender)),
        ("blood_group", bool(blood_group)),
        ("height_cm", height_cm is not None and height_cm > 0),
        ("weight_kg", weight_kg is not None and weight_kg > 0),
        ("emergency_contact_name", bool(emergency_contact_name and emergency_contact_name.strip())),
        ("emergency_contact_phone", bool(emergency_contact_phone and emergency_contact_phone.strip())),
        ("preferred_language", bool(preferred_language)),
        ("preferred_consultation_mode", bool(preferred_consultation_mode)),
    ]
    missing = [key for key, present in checks if not present]
    filled = len(checks) - len(missing)
    percent = int(round((filled / len(checks)) * 100))
    return percent, missing


class _PatientHealthFieldsMixin(BaseModel):
    blood_group: BloodGroup | None = None
    height_cm: float | None = Field(default=None, ge=30, le=260)
    weight_kg: float | None = Field(default=None, ge=1, le=350)
    emergency_contact_name: str | None = Field(default=None, max_length=120)
    emergency_contact_relation: str | None = Field(default=None, max_length=60)
    emergency_contact_phone: str | None = Field(default=None, max_length=24)
    chronic_conditions: list[str] | None = None
    current_medications: list[str] | None = None
    preferred_language: PreferredLanguage | None = None
    preferred_consultation_mode: ConsultationMode | None = None
    abha_id: str | None = Field(default=None, max_length=32)

    @field_validator("blood_group", mode="before")
    @classmethod
    def normalize_blood_group(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("emergency_contact_name")
    @classmethod
    def normalize_emergency_name(cls, value: str | None) -> str | None:
        return _normalize_optional_text(value, max_len=120)

    @field_validator("emergency_contact_relation")
    @classmethod
    def normalize_emergency_relation(cls, value: str | None) -> str | None:
        return _normalize_optional_text(value, max_len=60)

    @field_validator("emergency_contact_phone")
    @classmethod
    def normalize_emergency_phone(cls, value: str | None) -> str | None:
        return _normalize_optional_phone(value)

    @field_validator("abha_id")
    @classmethod
    def normalize_abha(cls, value: str | None) -> str | None:
        return _normalize_optional_abha(value)

    @field_validator("chronic_conditions")
    @classmethod
    def normalize_conditions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_string_list(value)

    @field_validator("current_medications")
    @classmethod
    def normalize_medications(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_string_list(value)


class PatientCreate(_PatientHealthFieldsMixin):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=120)
    email: str
    age: int = Field(ge=0, le=120)
    gender: Gender
    chronic_conditions: list[str] = Field(default_factory=list)
    current_medications: list[str] = Field(default_factory=list)
    preferred_language: PreferredLanguage = "en"
    preferred_consultation_mode: ConsultationMode = "any"

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str) -> str:
        return normalize_full_name(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_email(value)


class PatientUpdate(_PatientHealthFieldsMixin):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    email: str | None = None
    age: int | None = Field(default=None, ge=0, le=120)
    gender: Gender | None = None

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_full_name(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_email(value)


class PatientRead(BaseModel):
    id: int
    full_name: str
    email: str
    age: int
    gender: Gender
    blood_group: str | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    bmi: float | None = None
    bmi_category: str | None = None
    emergency_contact_name: str | None = None
    emergency_contact_relation: str | None = None
    emergency_contact_phone: str | None = None
    chronic_conditions: list[str] = Field(default_factory=list)
    current_medications: list[str] = Field(default_factory=list)
    preferred_language: str = "en"
    preferred_consultation_mode: str = "any"
    abha_id: str | None = None
    profile_completeness_percent: int = 0
    missing_recommended_fields: list[str] = Field(default_factory=list)
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def populate_computed_fields(self):
        bmi, bmi_category = compute_bmi_info(self.height_cm, self.weight_kg)
        self.bmi = bmi
        self.bmi_category = bmi_category
        completeness, missing = compute_profile_completeness(
            full_name=self.full_name,
            age=self.age,
            gender=self.gender,
            blood_group=self.blood_group,
            height_cm=self.height_cm,
            weight_kg=self.weight_kg,
            emergency_contact_name=self.emergency_contact_name,
            emergency_contact_phone=self.emergency_contact_phone,
            preferred_language=self.preferred_language,
            preferred_consultation_mode=self.preferred_consultation_mode,
        )
        self.profile_completeness_percent = completeness
        self.missing_recommended_fields = missing
        return self


class PatientNotificationRead(BaseModel):
    id: int
    event_type: str
    category: str = "general"
    channel: str
    status: str
    is_read: bool = False
    read_at: datetime | None = None
    created_at: datetime
    title: str
    title_hi: str
    message: str
    message_hi: str
    model_config = ConfigDict(from_attributes=True)


class PatientNotificationPage(BaseModel):
    items: list[PatientNotificationRead]
    total: int
    unread_count: int = 0
    limit: int
    offset: int

