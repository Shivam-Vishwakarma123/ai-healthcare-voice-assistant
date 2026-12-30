import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone
from itertools import combinations
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import String, and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.auth.rate_limit import enforce_rate_limit
from app.auth.security import _as_utc, get_current_user, require_roles
from app.core.cache import (
    build_non_phi_cache_key,
    bump_namespace_version,
    cache_get_json,
    cache_set_json,
    get_namespace_version,
)
from app.core.config import settings
from app.core.country_registry import DEFAULT_COUNTRY_CODE, get_country_profile, normalize_postal_code
from app.core.currency import format_minor_units
from app.core.database import get_db
from app.models.clinical import MedicalReport
from app.models.conversation import AssistantConversation
from app.models.platform_geo_ops import PreVisitIntakePacket
from app.models.providers import (
    Appointment,
    AppointmentCommand,
    AppointmentEvent,
    AppointmentSlotLock,
    Doctor,
    DoctorQualification,
    DoctorSchedule,
    Hospital,
)
from app.models.clinic import ClinicPilotConfig, HospitalFAQ
from app.models.billing import Invoice, Payment
from app.models.user import User
from app.schemas.providers import (
    AppointmentCreate,
    AppointmentCancel,
    AppointmentEventRead,
    AppointmentRead,
    AppointmentReassign,
    AppointmentReject,
    AppointmentReschedule,
    AppointmentSlotRead,
    DoctorHospitalGeoRead,
    DoctorRead,
    DoctorRecommendation,
    DoctorCreate,
    DoctorPage,
    DoctorProfileUpdate,
    HospitalCreate,
    HospitalPage,
    HospitalProfileUpdate,
    HospitalRead,
    QualificationRead,
    RecommendationRequest,
    ScheduleInput,
    ScheduleRead,
    VerificationUpdate,
)
from app.services.audit_service import record_audit
from app.services.appointment_payment_eligibility import appointment_payment_block_reason
from app.services.notification_service import notify_user
from app.services.doctor_recommendation_service import get_verified_doctor_recommendations
from app.services.geolocation_service import (
    bounding_box,
    build_directions_urls,
    haversine_km,
    postal_match_level,
    postal_match_score,
    resolve_postal_centroid,
)
from app.services.live_events import publish_user_event
from app.services.outbox_service import drain_notification_outbox, enqueue_appointment_multi_channel
from app.services.reminder_service import create_post_visit_reminder_idempotent
from app.services.sla_service import (
    _get_sla_windows,
    create_guarded_refund_for_appointment,
    run_sla_timeout_sweep,
)

router = APIRouter(prefix="/providers", tags=["Providers"])
patient_user = require_roles("patient")
logger = logging.getLogger(__name__)

_SPECIALTY_KEYWORDS = {
    "general medicine": ["fever", "cold", "cough", "fatigue", "body pain"],
    "cardiology": ["chest pain", "palpitations", "breathlessness", "pressure"],
    "neurology": ["headache", "dizziness", "weakness", "numbness", "seizure"],
    "gynaecology": ["pregnancy", "period", "bleeding", "pelvic pain"],
    "orthopedics": ["joint", "knee", "back pain", "leg pain", "ankle"],
    "dermatology": ["rash", "skin", "itching", "hair loss"],
    "pediatrics": ["child", "infant", "fever", "vomiting"],
    "psychiatry": ["anxiety", "stress", "panic", "sleep", "depression"],
}

_CONSULTATION_TYPES = {"in_person", "online", "phone"}
_IST = ZoneInfo("Asia/Kolkata")


# Normalizes text strings by stripping leading/trailing whitespace and converting to lowercase.
def _safe_lower(value: str | None) -> str:
    return (value or "").strip().lower()


# Formats an internal doctor ORM model into a standardized client-facing doctor read schema.
def _doctor_read(
    doctor: Doctor,
    hospital: Hospital | None = None,
    *,
    distance_km: float | None = None,
    postal_match: str | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
) -> DoctorRead:
    legacy_languages = [item.strip() for item in (doctor.languages or "").split(",") if item.strip()]
    hosp_tz = hospital.timezone if hospital and hospital.timezone else "Asia/Kolkata"
    hosp_cc = hospital.country_code if hospital and hospital.country_code else DEFAULT_COUNTRY_CODE
    hosp_curr = hospital.currency_code if hospital and hospital.currency_code else "INR"
    urls = build_directions_urls(
        dest_lat=hospital.latitude if hospital else None,
        dest_lng=hospital.longitude if hospital else None,
        dest_name=hospital.name if hospital else None,
        dest_address=hospital.address if hospital else None,
        dest_city=hospital.city if hospital else None,
        dest_state=hospital.state if hospital else None,
        dest_postal_code=hospital.postal_code if hospital else None,
        origin_lat=origin_lat,
        origin_lng=origin_lng,
    )
    hospital_geo = (
        DoctorHospitalGeoRead(
            id=hospital.id,
            name=hospital.name,
            address=hospital.address,
            city=hospital.city,
            state=hospital.state,
            country_code=hosp_cc,
            postal_code=hospital.postal_code,
            pin_code=hospital.postal_code,
            latitude=hospital.latitude,
            longitude=hospital.longitude,
            is_emergency_capable=bool(hospital.is_emergency_capable),
            **urls,
        )
        if hospital is not None
        else None
    )
    return DoctorRead(
        id=doctor.id,
        hospital_id=doctor.hospital_id,
        full_name=doctor.full_name,
        specialty=doctor.specialty,
        specialties=doctor.specialties or [doctor.specialty],
        languages=doctor.language_list or legacy_languages,
        consultation_types=doctor.consultation_types or [doctor.consultation_mode],
        qualifications=doctor.qualifications,
        schedules=doctor.schedules,
        bio=doctor.bio,
        fee_minor=doctor.fee_minor,
        verified=doctor.verified,
        verification_status=doctor.verification_status,
        is_active=doctor.is_active,
        experience_years=doctor.experience_years,
        consultation_mode=doctor.consultation_mode,
        hospital_name=hospital.name if hospital else None,
        address=hospital.address if hospital else None,
        city=hospital.city if hospital else None,
        state=hospital.state if hospital else None,
        latitude=hospital.latitude if hospital else None,
        longitude=hospital.longitude if hospital else None,
        country_code=hosp_cc,
        postal_code=hospital.postal_code if hospital else None,
        pin_code=hospital.postal_code if hospital else None,
        timezone=hosp_tz,
        currency_code=hosp_curr,
        fee_formatted=format_minor_units(doctor.fee_minor, hosp_curr),
        is_emergency_capable=bool(hospital.is_emergency_capable) if hospital else False,
        distance_km=distance_km,
        distance_note="Straight-line distance" if distance_km is not None else None,
        postal_match_level=postal_match,
        hospital=hospital_geo,
        **urls,
    )


# Converts a hospital database model into a validated API response schema.
def _hospital_read(
    hospital: Hospital,
    *,
    distance_km: float | None = None,
    postal_match: str | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
) -> HospitalRead:
    base = HospitalRead.model_validate(hospital)
    urls = build_directions_urls(
        dest_lat=hospital.latitude,
        dest_lng=hospital.longitude,
        dest_name=hospital.name,
        dest_address=hospital.address,
        dest_city=hospital.city,
        dest_state=hospital.state,
        dest_postal_code=hospital.postal_code,
        origin_lat=origin_lat,
        origin_lng=origin_lng,
    )
    return base.model_copy(
        update={
            "pin_code": hospital.postal_code,
            "distance_km": distance_km,
            "distance_note": "Straight-line distance" if distance_km is not None else None,
            "postal_match_level": postal_match,
            **urls,
        }
    )


# Enforces role-based facility boundary checks for hospital administration and staff access.
def _hospital_access(user: User, hospital_id: int, db: Session, *, manage: bool = False) -> Hospital:
    hospital = db.get(Hospital, hospital_id)
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found.")
    if user.role == "platform_admin":
        return hospital
    if user.role not in ({"hospital_admin"} if manage else {"hospital_admin", "hospital_staff"}) or user.hospital_id != hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access this hospital.")
    return hospital


# Verifies that the caller has administrative or self-management permissions for a clinician record.
def _doctor_access(user: User, doctor_id: int, db: Session, *, manage: bool = False) -> Doctor:
    doctor = db.get(Doctor, doctor_id)
    if doctor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found.")
    allowed = (
        user.role == "platform_admin"
        or (user.role == "doctor" and user.doctor_id == doctor_id)
        or (user.role == "hospital_admin" and user.hospital_id == doctor.hospital_id)
    )
    if not allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot manage this clinician profile.")
    if manage and user.role == "hospital_staff":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Hospital staff cannot modify clinician profiles.")
    return doctor


# Detects overlapping active time intervals within a set of weekly schedule inputs.
def _schedule_conflicts(schedules: list[ScheduleInput]) -> bool:
    for left, right in combinations(schedules, 2):
        if (
            left.day_of_week == right.day_of_week
            and left.is_active
            and right.is_active
            and left.starts_at < right.ends_at
            and right.starts_at < left.ends_at
        ):
            return True
    return False


# Computes matching scores and explainability rationale comparing doctor attributes against patient criteria.
def _score_for_request(payload: RecommendationRequest, doctor: Doctor, hospital: Hospital | None) -> tuple[float, list[str]]:
    text = _safe_lower(payload.symptoms)
    wanted_specialties = {_safe_lower(payload.specialty)} if payload.specialty else set()
    for specialty, keywords in _SPECIALTY_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            wanted_specialties.add(specialty)
    specialties = {_safe_lower(item) for item in (doctor.specialties or [doctor.specialty])}
    specialties.add(_safe_lower(doctor.specialty))
    reasons: list[str] = []
    weighted_score = 0.0
    total_weight = 0.0
    if wanted_specialties:
        total_weight += settings.provider_match_specialty_weight
        if any(any(item in actual or actual in item for actual in specialties) for item in wanted_specialties):
            weighted_score += settings.provider_match_specialty_weight
            reasons.append(f"Specialty matches: {doctor.specialty}")
        else:
            reasons.append("Specialty does not match the requested criteria")
    if payload.city:
        total_weight += settings.provider_match_city_weight
        if hospital and _safe_lower(payload.city) in _safe_lower(hospital.city):
            weighted_score += settings.provider_match_city_weight
            reasons.append(f"Located in {hospital.city}")
        else:
            reasons.append(f"No matching hospital location for {payload.city}")
    if payload.language:
        total_weight += settings.provider_match_language_weight
        languages = doctor.language_list or [item.strip() for item in (doctor.languages or "").split(",")]
        if any(_safe_lower(payload.language) == _safe_lower(item) for item in languages):
            weighted_score += settings.provider_match_language_weight
            reasons.append(f"Supports {payload.language}")
        else:
            reasons.append(f"{payload.language} is not listed as a supported language")
    if payload.consultation_type:
        total_weight += settings.provider_match_consultation_weight
        modes = doctor.consultation_types or [doctor.consultation_mode]
        if payload.consultation_type in modes:
            weighted_score += settings.provider_match_consultation_weight
            reasons.append(f"Offers {payload.consultation_type.replace('_', ' ')} consultations")
        else:
            reasons.append(f"{payload.consultation_type.replace('_', ' ')} consultation is not listed")
    return (round(weighted_score / total_weight, 2) if total_weight else 0.0), reasons


# Queries verified healthcare facilities with text search and global postal/GPS Haversine filters (public read-only).
@router.get("/hospitals", response_model=HospitalPage)
def list_hospitals(
    search: str | None = Query(default=None, max_length=120),
    city: str | None = Query(default=None, max_length=80),
    state: str | None = Query(default=None, max_length=80),
    country_code: str = Query(default=DEFAULT_COUNTRY_CODE, min_length=2, max_length=2),
    postal_code: str | None = Query(default=None, max_length=20),
    pin_code: str | None = Query(default=None, max_length=20),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    radius_km: float = Query(default=25.0, ge=1.0, le=500.0),
    emergency_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    effective_postal = (postal_code or pin_code or "").strip() or None
    cc = country_code.strip().upper()
    query = select(Hospital).where(Hospital.verification_status == "verified", Hospital.is_active.is_(True))
    # Non-PHI public cache for default non-spatial directory queries
    use_hosp_cache = lat is None and lng is None and not effective_postal and not search
    hosp_cache_key = ""
    if use_hosp_cache:
        hosp_cache_key = build_non_phi_cache_key(
            namespace="providers",
            language=cc,
            intent_class="hospitals_list",
            policy_version=f"v2-{get_namespace_version('providers')}",
            query_text=f"{city or ''}|{state or ''}|{emergency_only}|{limit}|{offset}",
        )
        cached_page = cache_get_json(hosp_cache_key)
        if isinstance(cached_page, dict):
            return HospitalPage.model_validate(cached_page)
    if emergency_only:
        query = query.where(Hospital.is_emergency_capable.is_(True))
    if search:
        term = f"%{search.strip()}%"
        query = query.where(
            or_(
                Hospital.name.ilike(term),
                Hospital.departments.ilike(term),
                Hospital.city.ilike(term),
                Hospital.state.ilike(term),
                Hospital.description.ilike(term),
                Hospital.address.ilike(term),
                Hospital.postal_code.ilike(term),
            )
        )
    if city:
        query = query.where(Hospital.city.ilike(f"%{city.strip()}%"))
    if state:
        query = query.where(Hospital.state.ilike(f"%{state.strip()}%"))

    # Ephemeral origin GPS (never persisted!) or centroid fallback from postal_code
    origin_lat = lat
    origin_lng = lng
    from_centroid = False
    if (origin_lat is None or origin_lng is None) and effective_postal:
        centroid = resolve_postal_centroid(db, cc, effective_postal)
        if centroid is not None:
            origin_lat = centroid.latitude
            origin_lng = centroid.longitude
            from_centroid = True

    if origin_lat is not None or effective_postal:
        # Spatial/postal sorting in Python over verified slice (keeps bounding-box fast + zero PostGIS dependency)
        if origin_lat is not None and origin_lng is not None and lat is not None and lng is not None:
            min_lat, max_lat, min_lon, max_lon, crosses = bounding_box(origin_lat, origin_lng, radius_km)
            lon_clause = (
                or_(Hospital.longitude >= min_lon, Hospital.longitude <= max_lon)
                if crosses
                else (Hospital.longitude.between(min_lon, max_lon))
            )
            geo_rows = list(
                db.scalars(
                    query.where(
                        Hospital.country_code == cc,
                        Hospital.latitude.between(min_lat, max_lat),
                        lon_clause,
                    )
                ).all()
            )
            all_rows = geo_rows if geo_rows else list(db.scalars(query.order_by(Hospital.name.asc())).all())
        else:
            all_rows = list(db.scalars(query.order_by(Hospital.name.asc())).all())
        scored: list[tuple[tuple, HospitalRead]] = []
        for h in all_rows:
            dist_km = (
                round(haversine_km(origin_lat, origin_lng, h.latitude, h.longitude), 2)
                if origin_lat is not None and origin_lng is not None and h.latitude is not None and h.longitude is not None
                else None
            )
            p_score = postal_match_score(effective_postal, h.postal_code, cc) if effective_postal else 0.0
            p_level = postal_match_level(effective_postal, h.postal_code, cc) if effective_postal else None
            if lat is not None and lng is not None and dist_km is not None and dist_km > radius_km and p_score <= 0:
                continue
            item = _hospital_read(
                h,
                distance_km=dist_km,
                postal_match=p_level,
                origin_lat=None if from_centroid else lat,
                origin_lng=None if from_centroid else lng,
            )
            sort_key = (
                0 if dist_km is not None else (1 if p_score > 0 else 2),
                dist_km if dist_km is not None else 99999.0,
                -p_score,
                h.name,
            )
            scored.append((sort_key, item))
        scored.sort(key=lambda pair: pair[0])
        total = len(scored)
        page_items = [pair[1] for pair in scored[offset : offset + limit]]
        return HospitalPage(items=page_items, total=total, limit=limit, offset=offset)

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(Hospital.name.asc()).offset(offset).limit(limit)).all()
    page = HospitalPage(items=[_hospital_read(hospital) for hospital in rows], total=total, limit=limit, offset=offset)
    if use_hosp_cache and hosp_cache_key:
        cache_set_json(hosp_cache_key, page.model_dump(mode="json"), ttl_seconds=120)
    return page


# Retrieves verified hospital facility metadata, departments, and location details (public read-only).
@router.get("/hospitals/{hospital_id}", response_model=HospitalRead)
def get_hospital(hospital_id: int, db: Session = Depends(get_db)):
    hospital = db.scalar(
        select(Hospital).where(
            Hospital.id == hospital_id,
            Hospital.verification_status == "verified",
            Hospital.is_active.is_(True),
        )
    )
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified hospital not found.")
    return _hospital_read(hospital)


# Public read-only slice returning safe operational clinic info (OPD hours, refund policy, disclaimer, active FAQs).
@router.get("/hospitals/{hospital_id}/public-info")
def get_hospital_public_info(hospital_id: int, db: Session = Depends(get_db)):
    hospital = db.scalar(
        select(Hospital).where(
            Hospital.id == hospital_id,
            Hospital.verification_status == "verified",
            Hospital.is_active.is_(True),
        )
    )
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified hospital not found.")
    config = db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == hospital.id))
    faqs = db.scalars(
        select(HospitalFAQ)
        .where(
            HospitalFAQ.hospital_id == hospital.id,
            HospitalFAQ.is_active.is_(True),
            HospitalFAQ.is_public.is_(True),
        )
        .order_by(HospitalFAQ.category.asc(), HospitalFAQ.id.asc())
    ).all()
    default_refund_policy = (
        "No automatic refunds; contact clinic reception for cancellation review."
        if settings.appointment_refund_policy == "no_refunds"
        else "Cancellations are reviewed manually by the clinic billing desk before any refund is issued."
    )
    default_disclaimer = (
        "CareVoice is for health education, intake, and clinic navigation only — not a medical diagnosis or emergency service. Call 112 or 108 in an emergency."
    )
    return {
        "hospital_id": hospital.id,
        "hospital_name": hospital.name,
        "opd_hours_summary": config.opd_hours_summary if config else "",
        "refund_policy_text": (config.refund_policy_text if config and config.refund_policy_text else default_refund_policy),
        "emergency_disclaimer_text": (
            config.emergency_disclaimer_text if config and config.emergency_disclaimer_text else default_disclaimer
        ),
        "rollout_phase": config.rollout_phase if config else "readiness",
        "faqs": [
            {
                "id": item.id,
                "category": item.category,
                "question_en": item.question_en,
                "answer_en": item.answer_en,
                "question_hi": item.question_hi,
                "answer_hi": item.answer_hi,
            }
            for item in faqs
        ],
    }


# Public read-only list of active public clinic FAQs for a verified hospital.
@router.get("/hospitals/{hospital_id}/faqs")
def list_hospital_public_faqs(hospital_id: int, db: Session = Depends(get_db)):
    hospital = db.scalar(
        select(Hospital).where(
            Hospital.id == hospital_id,
            Hospital.verification_status == "verified",
            Hospital.is_active.is_(True),
        )
    )
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified hospital not found.")
    faqs = db.scalars(
        select(HospitalFAQ)
        .where(
            HospitalFAQ.hospital_id == hospital.id,
            HospitalFAQ.is_active.is_(True),
            HospitalFAQ.is_public.is_(True),
        )
        .order_by(HospitalFAQ.category.asc(), HospitalFAQ.id.asc())
    ).all()
    return [
        {
            "id": item.id,
            "hospital_id": item.hospital_id,
            "category": item.category,
            "question_en": item.question_en,
            "answer_en": item.answer_en,
            "question_hi": item.question_hi,
            "answer_hi": item.answer_hi,
        }
        for item in faqs
    ]


# Searches verified doctors by specialty, city, global postal/PIN, GPS Haversine, language, and mode (public read-only).
@router.get("/doctors", response_model=DoctorPage)
def list_doctors(
    search: str | None = Query(default=None, max_length=120),
    specialty: str | None = Query(default=None, max_length=120),
    city: str | None = Query(default=None, max_length=80),
    language: str | None = Query(default=None, max_length=80),
    consultation_type: str | None = Query(default=None, pattern="^(in_person|online|phone)$"),
    country_code: str = Query(default=DEFAULT_COUNTRY_CODE, min_length=2, max_length=2),
    postal_code: str | None = Query(default=None, max_length=20),
    pin_code: str | None = Query(default=None, max_length=20),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    radius_km: float = Query(default=25.0, ge=1.0, le=500.0),
    emergency_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    effective_postal = (postal_code or pin_code or "").strip() or None
    cc = country_code.strip().upper()
    use_doc_cache = lat is None and lng is None and not effective_postal and not search
    doc_cache_key = ""
    if use_doc_cache:
        doc_cache_key = build_non_phi_cache_key(
            namespace="providers",
            language=cc,
            intent_class="doctors_list",
            policy_version=f"v2-{get_namespace_version('providers')}",
            query_text=f"{specialty or ''}|{city or ''}|{language or ''}|{consultation_type or ''}|{emergency_only}|{limit}|{offset}",
        )
        cached_doc_page = cache_get_json(doc_cache_key)
        if isinstance(cached_doc_page, dict):
            return DoctorPage.model_validate(cached_doc_page)
    query = (
        select(Doctor, Hospital)
        .join(Hospital, Hospital.id == Doctor.hospital_id, isouter=True)
        .options(selectinload(Doctor.qualifications), selectinload(Doctor.schedules))
        .where(
            Doctor.is_active.is_(True),
            Doctor.verification_status == "verified",
            or_(Doctor.hospital_id.is_(None), and_(Hospital.verification_status == "verified", Hospital.is_active.is_(True))),
        )
    )
    if emergency_only:
        query = query.where(Hospital.is_emergency_capable.is_(True))
    if specialty:
        query = query.where(or_(Doctor.specialty.ilike(f"%{specialty.strip()}%"), Doctor.specialties.cast(String).ilike(f"%{specialty.strip()}%")))
    if city:
        query = query.where(Hospital.city.ilike(f"%{city.strip()}%"))
    if language:
        query = query.where(or_(Doctor.languages.ilike(f"%{language.strip()}%"), Doctor.language_list.cast(String).ilike(f"%{language.strip()}%")))
    if consultation_type:
        query = query.where(or_(Doctor.consultation_mode == consultation_type, Doctor.consultation_types.cast(String).ilike(f"%{consultation_type}%")))
    if search:
        term = f"%{search.strip()}%"
        query = query.where(
            or_(
                Doctor.full_name.ilike(term),
                Doctor.specialty.ilike(term),
                Doctor.languages.ilike(term),
                Doctor.specialties.cast(String).ilike(term),
                Doctor.language_list.cast(String).ilike(term),
                Doctor.consultation_types.cast(String).ilike(term),
                Doctor.bio.ilike(term),
                Hospital.name.ilike(term),
                Hospital.city.ilike(term),
                Hospital.state.ilike(term),
                Hospital.postal_code.ilike(term),
            )
        )

    origin_lat = lat
    origin_lng = lng
    from_centroid = False
    if (origin_lat is None or origin_lng is None) and effective_postal:
        centroid = resolve_postal_centroid(db, cc, effective_postal)
        if centroid is not None:
            origin_lat = centroid.latitude
            origin_lng = centroid.longitude
            from_centroid = True

    if origin_lat is not None or effective_postal:
        rows = db.execute(query.order_by(Doctor.specialty.asc(), Doctor.full_name.asc())).all()
        scored: list[tuple[tuple, DoctorRead]] = []
        for doctor, hospital in rows:
            dist_km = (
                round(haversine_km(origin_lat, origin_lng, hospital.latitude, hospital.longitude), 2)
                if origin_lat is not None and origin_lng is not None and hospital and hospital.latitude is not None and hospital.longitude is not None
                else None
            )
            p_score = postal_match_score(effective_postal, hospital.postal_code if hospital else None, cc) if effective_postal else 0.0
            p_level = postal_match_level(effective_postal, hospital.postal_code if hospital else None, cc) if effective_postal else None
            if lat is not None and lng is not None and dist_km is not None and dist_km > radius_km and p_score <= 0:
                continue
            item = _doctor_read(
                doctor,
                hospital,
                distance_km=dist_km,
                postal_match=p_level,
                origin_lat=None if from_centroid else lat,
                origin_lng=None if from_centroid else lng,
            )
            key = (
                0 if dist_km is not None else (1 if p_score > 0 else 2),
                dist_km if dist_km is not None else 99999.0,
                -p_score,
                doctor.full_name,
            )
            scored.append((key, item))
        scored.sort(key=lambda pair: pair[0])
        total = len(scored)
        return DoctorPage(items=[pair[1] for pair in scored[offset : offset + limit]], total=total, limit=limit, offset=offset)

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(Doctor.specialty.asc(), Doctor.full_name.asc()).offset(offset).limit(limit)).all()
    page = DoctorPage(items=[_doctor_read(doctor, hospital) for doctor, hospital in rows], total=total, limit=limit, offset=offset)
    if use_doc_cache and doc_cache_key:
        cache_set_json(doc_cache_key, page.model_dump(mode="json"), ttl_seconds=120)
    return page


# Retrieves verified doctor profile including credentials, active schedules, and consultation fees (public read-only).
@router.get("/doctors/{doctor_id}", response_model=DoctorRead)
def get_doctor(doctor_id: int, db: Session = Depends(get_db)):
    row = db.execute(
        select(Doctor, Hospital)
        .join(Hospital, Hospital.id == Doctor.hospital_id, isouter=True)
        .options(selectinload(Doctor.qualifications), selectinload(Doctor.schedules))
        .where(
            Doctor.id == doctor_id,
            Doctor.is_active.is_(True),
            Doctor.verification_status == "verified",
            or_(Doctor.hospital_id.is_(None), Hospital.verification_status == "verified"),
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified doctor not found.")
    return _doctor_read(*row)


# Matches patient symptoms, location (PIN/GPS Haversine), and language to ranked verified doctors (public read-only).
@router.post("/recommendations", response_model=list[DoctorRecommendation])
def doctor_recommendations(
    payload: RecommendationRequest,
    db: Session = Depends(get_db),
):
    return get_verified_doctor_recommendations(
        db,
        symptoms=payload.symptoms,
        specialty=payload.specialty,
        city=payload.city,
        language=payload.language,
        consultation_type=payload.consultation_type,
        country_code=payload.country_code,
        postal_code=payload.postal_code or payload.pin_code,
        lat=payload.lat,
        lng=payload.lng,
        radius_km=payload.radius_km,
        emergency_only=payload.emergency_only,
        limit=6,
    )


# Returns operational metrics, facility profile, or verification counts for care provider roles.
@router.get("/dashboard")
def provider_dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == "doctor":
        doctor = db.scalar(
            select(Doctor)
            .options(selectinload(Doctor.qualifications), selectinload(Doctor.schedules))
            .where(Doctor.id == user.doctor_id)
        )
        if doctor is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Linked doctor profile not found.")
        hospital = db.get(Hospital, doctor.hospital_id) if doctor.hospital_id else None
        pilot = (
            db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == doctor.hospital_id))
            if doctor.hospital_id
            else None
        )
        return {
            "role": "doctor",
            "doctor": _doctor_read(doctor, hospital),
            "pilot_mode": {
                "rollout_phase": pilot.rollout_phase if pilot else "readiness",
                "ai_operation_mode": pilot.ai_operation_mode if pilot else "shadow_review",
            },
        }
    if user.role in {"hospital_staff", "hospital_admin"}:
        hospital = _hospital_access(user, user.hospital_id, db)
        doctors = db.scalars(
            select(Doctor)
            .options(selectinload(Doctor.qualifications), selectinload(Doctor.schedules))
            .where(Doctor.hospital_id == hospital.id)
            .order_by(Doctor.full_name.asc())
        ).all()
        pilot = db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == hospital.id))
        return {
            "role": user.role,
            "hospital": _hospital_read(hospital),
            "doctors": [_doctor_read(doctor, hospital) for doctor in doctors],
            "doctor_count": len(doctors),
            "appointment_count": db.scalar(select(func.count()).select_from(Appointment).where(Appointment.hospital_id == hospital.id)) or 0,
            "pilot_mode": {
                "rollout_phase": pilot.rollout_phase if pilot else "readiness",
                "ai_operation_mode": pilot.ai_operation_mode if pilot else "shadow_review",
            },
        }
    if user.role == "platform_admin":
        return {
            "role": user.role,
            "hospital_count": db.scalar(select(func.count()).select_from(Hospital)) or 0,
            "doctor_count": db.scalar(select(func.count()).select_from(Doctor)) or 0,
            "pending_hospitals": db.scalar(select(func.count()).select_from(Hospital).where(Hospital.verification_status == "pending")) or 0,
            "pending_doctors": db.scalar(select(func.count()).select_from(Doctor).where(Doctor.verification_status == "pending")) or 0,
        }
    raise HTTPException(status.HTTP_403_FORBIDDEN, "This workspace is only available to care providers.")


# Registers a new healthcare facility in pending verification state for administrator review.
@router.post("/hospitals", response_model=HospitalRead, status_code=status.HTTP_201_CREATED)
def create_hospital(
    payload: HospitalCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("platform_admin")),
):
    data = payload.model_dump(exclude={"pin_code"})
    data["postal_code_normalized"] = normalize_postal_code(data.get("postal_code"), data.get("country_code"))
    if not data.get("locality"):
        data["locality"] = data.get("city")
    if not data.get("admin_area_1"):
        data["admin_area_1"] = data.get("state")
    hospital = Hospital(**data, verified=False, verification_status="pending")
    db.add(hospital)
    db.flush()
    record_audit(db, request, "hospital.create", actor=user, resource_type="hospital", resource_id=hospital.id)
    db.commit()
    bump_namespace_version("providers")
    db.refresh(hospital)
    return _hospital_read(hospital)


# Updates hospital profile attributes and triggers re-verification when modified by facility staff.
@router.patch("/hospitals/{hospital_id}", response_model=HospitalRead)
def update_hospital(
    hospital_id: int,
    payload: HospitalProfileUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("hospital_admin", "platform_admin")),
):
    hospital = _hospital_access(user, hospital_id, db, manage=True)
    updates = payload.model_dump(exclude_unset=True, exclude={"pin_code"})
    for field, value in updates.items():
        setattr(hospital, field, value)
    if "postal_code" in updates or "country_code" in updates:
        hospital.postal_code_normalized = normalize_postal_code(hospital.postal_code, hospital.country_code)
    if "city" in updates and "locality" not in updates:
        hospital.locality = hospital.city
    if "state" in updates and "admin_area_1" not in updates:
        hospital.admin_area_1 = hospital.state
    if user.role != "platform_admin" and updates:
        hospital.verification_status = "pending"
        hospital.verified = False
    record_audit(db, request, "hospital.update", actor=user, hospital_id=hospital.id, resource_type="hospital", resource_id=hospital.id)
    db.commit()
    bump_namespace_version("providers")
    db.refresh(hospital)
    return _hospital_read(hospital)


# Soft-deactivates a hospital (never hard-deletes FK-linked hospitals with clinical/billing history).
@router.delete("/hospitals/{hospital_id}")
def deactivate_hospital(
    hospital_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("platform_admin")),
):
    hospital = db.get(Hospital, hospital_id)
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found.")
    hospital.is_active = False
    record_audit(db, request, "hospital.deactivate", actor=user, hospital_id=hospital.id, resource_type="hospital", resource_id=hospital.id)
    db.commit()
    bump_namespace_version("providers")
    return {"id": hospital_id, "deleted": False, "is_active": False}


# Onboards a doctor to a hospital in pending verification status for administrator review.
@router.post("/hospitals/{hospital_id}/doctors", response_model=DoctorRead, status_code=status.HTTP_201_CREATED)
def create_doctor(
    hospital_id: int,
    payload: DoctorCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("hospital_admin", "platform_admin")),
):
    _hospital_access(user, hospital_id, db, manage=True)
    doctor = Doctor(
        hospital_id=hospital_id,
        full_name=payload.full_name.strip(),
        specialty=payload.specialty.strip(),
        specialties=[payload.specialty.strip()],
        languages="",
        fee_minor=payload.fee_minor,
        experience_years=payload.experience_years,
        bio=payload.bio.strip(),
        verified=False,
        verification_status="pending",
        is_active=True,
    )
    db.add(doctor)
    db.flush()
    record_audit(db, request, "doctor.create", actor=user, hospital_id=hospital_id, resource_type="doctor", resource_id=doctor.id)
    db.commit()
    bump_namespace_version("providers")
    db.refresh(doctor)
    return _doctor_read(doctor, db.get(Hospital, hospital_id))


# Updates doctor profile, qualifications, and consultation types, resetting verification for staff edits.
@router.patch("/doctors/{doctor_id}", response_model=DoctorRead)
def update_doctor(
    doctor_id: int,
    payload: DoctorProfileUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor", "hospital_admin", "platform_admin")),
):
    doctor = _doctor_access(user, doctor_id, db, manage=True)
    values = payload.model_dump(exclude_unset=True)
    changed_profile = bool(values)
    qualifications = values.pop("qualifications", None)
    languages = values.pop("languages", None)
    specialties = values.get("specialties")
    consultation_types = values.get("consultation_types")
    if "specialty" in values and not values["specialty"].strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Specialty must not be empty.")
    if consultation_types is not None and (not consultation_types or set(consultation_types) - _CONSULTATION_TYPES):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Select one or more supported consultation types.")
    if languages is not None and any(not language.strip() for language in languages):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Languages must not be empty.")
    if specialties is not None and (not specialties or any(not specialty.strip() for specialty in specialties)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Provide at least one non-empty specialty.")
    if specialties is not None:
        values["specialties"] = [specialty.strip() for specialty in specialties]
        values["specialty"] = values["specialties"][0]
    elif "specialty" in values:
        values["specialty"] = values["specialty"].strip()
        values["specialties"] = [values["specialty"]]
    for field, value in values.items():
        setattr(doctor, field, value)
    if consultation_types:
        doctor.consultation_mode = consultation_types[0]
    if languages is not None:
        doctor.language_list = [language.strip() for language in languages]
        doctor.languages = ", ".join(doctor.language_list)
    if qualifications is not None:
        doctor.qualifications.clear()
        doctor.qualifications.extend(
            DoctorQualification(**qualification, verification_status="pending")
            for qualification in qualifications
        )
    if user.role != "platform_admin" and changed_profile:
        doctor.verification_status = "pending"
        doctor.verified = False
    record_audit(db, request, "doctor.profile.update", actor=user, hospital_id=doctor.hospital_id, resource_type="doctor", resource_id=doctor.id)
    db.commit()
    bump_namespace_version("providers")
    db.refresh(doctor)
    return _doctor_read(doctor, db.get(Hospital, doctor.hospital_id))


# Soft-deactivates a doctor profile (FK-safe; removes immediately from discovery).
@router.delete("/doctors/{doctor_id}")
def deactivate_doctor(
    doctor_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("hospital_admin", "platform_admin")),
):
    doctor = _doctor_access(user, doctor_id, db, manage=True)
    doctor.is_active = False
    record_audit(db, request, "doctor.deactivate", actor=user, hospital_id=doctor.hospital_id, resource_type="doctor", resource_id=doctor.id)
    db.commit()
    bump_namespace_version("providers")
    return {"id": doctor_id, "deleted": False, "is_active": False}


# Deletes an unverified qualification; verified credentials are archived/immutable (409).
@router.delete("/qualifications/{qualification_id}")
def delete_doctor_qualification(
    qualification_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor", "hospital_admin", "platform_admin")),
):
    qual = db.get(DoctorQualification, qualification_id)
    if qual is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Qualification not found.")
    doctor = _doctor_access(user, qual.doctor_id, db, manage=True)
    if qual.verification_status == "verified":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Verified qualifications cannot be deleted directly. Contact platform admin to supersede.",
        )
    db.delete(qual)
    record_audit(db, request, "doctor.qualification.delete", actor=user, hospital_id=doctor.hospital_id, resource_type="doctor_qualification", resource_id=qualification_id)
    db.commit()
    bump_namespace_version("providers")
    return {"id": qualification_id, "deleted": True}


# Replaces doctor recurring weekly consultation availability after checking for schedule overlaps.
@router.put("/doctors/{doctor_id}/schedules", response_model=list[ScheduleRead])
def replace_doctor_schedules(
    doctor_id: int,
    schedules: list[ScheduleInput],
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor", "hospital_admin", "platform_admin")),
):
    doctor = _doctor_access(user, doctor_id, db, manage=True)
    if len(schedules) > 50:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "At most 50 recurring schedule entries are allowed.")
    if _schedule_conflicts(schedules):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Recurring schedule entries overlap.")
    doctor.schedules.clear()
    doctor.schedules.extend(DoctorSchedule(**entry.model_dump()) for entry in schedules)
    record_audit(db, request, "doctor.schedule.update", actor=user, hospital_id=doctor.hospital_id, resource_type="doctor", resource_id=doctor.id)
    db.commit()
    db.refresh(doctor)
    return doctor.schedules


# Approves, rejects, or requests changes on doctor credentials with email notification dispatch.
@router.patch("/doctors/{doctor_id}/verification", response_model=DoctorRead)
def update_doctor_verification(
    doctor_id: int,
    payload: VerificationUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("platform_admin")),
):
    doctor = db.get(Doctor, doctor_id)
    if doctor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found.")
    doctor.verification_status = payload.verification_status
    doctor.verified = payload.verification_status == "verified"
    record_audit(db, request, "doctor.verification.update", actor=user, hospital_id=doctor.hospital_id, resource_type="doctor", resource_id=doctor.id, details={"verification_status": payload.verification_status})
    db.commit()
    bump_namespace_version("providers")
    db.refresh(doctor)
    doctor_user = db.scalar(select(User).where(User.doctor_id == doctor.id, User.is_active.is_(True)))
    if doctor_user is not None:
        notify_user(
            db,
            doctor_user,
            "provider.verification.updated",
            hospital_id=doctor.hospital_id,
        )
    if doctor.hospital_id is not None:
        hospital_admins = db.scalars(
            select(User).where(User.hospital_id == doctor.hospital_id, User.role == "hospital_admin", User.is_active.is_(True))
        ).all()
        for admin_user in hospital_admins:
            notify_user(
                db,
                admin_user,
                "provider.verification.updated",
                hospital_id=doctor.hospital_id,
            )
    return _doctor_read(doctor, db.get(Hospital, doctor.hospital_id))


# Sets hospital verification status and notifies hospital administrators of the outcome.
@router.patch("/hospitals/{hospital_id}/verification", response_model=HospitalRead)
def update_hospital_verification(
    hospital_id: int,
    payload: VerificationUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("platform_admin")),
):
    hospital = db.get(Hospital, hospital_id)
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found.")
    hospital.verification_status = payload.verification_status
    hospital.verified = payload.verification_status == "verified"
    record_audit(db, request, "hospital.verification.update", actor=user, hospital_id=hospital.id, resource_type="hospital", resource_id=hospital.id, details={"verification_status": payload.verification_status})
    db.commit()
    bump_namespace_version("providers")
    db.refresh(hospital)
    hospital_admins = db.scalars(
        select(User).where(User.hospital_id == hospital.id, User.role == "hospital_admin", User.is_active.is_(True))
    ).all()
    for hospital_admin in hospital_admins:
        notify_user(
            db,
            hospital_admin,
            "hospital.verification.updated",
            hospital_id=hospital.id,
        )
    return _hospital_read(hospital)


# Updates credential verification status for a specific degree or fellowship qualification.
@router.patch("/qualifications/{qualification_id}/verification", response_model=QualificationRead)
def update_qualification_verification(
    qualification_id: int,
    payload: VerificationUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("platform_admin")),
):
    qualification = db.get(DoctorQualification, qualification_id)
    if qualification is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Qualification not found.")
    qualification.verification_status = payload.verification_status
    record_audit(
        db,
        request,
        "doctor.qualification.verification.update",
        actor=user,
        resource_type="doctor_qualification",
        resource_id=qualification.id,
        details={"verification_status": payload.verification_status},
    )
    db.commit()
    db.refresh(qualification)
    doctor_obj = db.get(Doctor, qualification.doctor_id)
    doctor_user = db.scalar(select(User).where(User.doctor_id == qualification.doctor_id, User.is_active.is_(True)))
    if doctor_user is not None:
        notify_user(
            db,
            doctor_user,
            "provider.verification.updated",
            hospital_id=doctor_obj.hospital_id if doctor_obj else None,
        )
    return qualification


# Lists unverified hospitals, doctors, and qualifications pending administrative review.
@router.get("/review-queue")
def provider_review_queue(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("platform_admin")),
):
    del user
    hospitals = db.scalars(
        select(Hospital).where(Hospital.verification_status == "pending").order_by(Hospital.name.asc())
    ).all()
    doctors = db.execute(
        select(Doctor, Hospital)
        .join(Hospital, Hospital.id == Doctor.hospital_id, isouter=True)
        .options(selectinload(Doctor.qualifications), selectinload(Doctor.schedules))
        .where(Doctor.verification_status == "pending")
        .order_by(Doctor.full_name.asc())
    ).all()
    qualifications = db.execute(
        select(
            DoctorQualification.id,
            DoctorQualification.doctor_id,
            DoctorQualification.degree,
            DoctorQualification.institution,
            Doctor.full_name.label("doctor_name"),
            Hospital.name.label("hospital_name"),
        )
        .join(Doctor, Doctor.id == DoctorQualification.doctor_id)
        .join(Hospital, Hospital.id == Doctor.hospital_id, isouter=True)
        .where(DoctorQualification.verification_status == "pending")
        .order_by(DoctorQualification.id.asc())
    ).all()
    return {
        "hospitals": [_hospital_read(hospital).model_dump() for hospital in hospitals],
        "doctors": [_doctor_read(doctor, hospital).model_dump() for doctor, hospital in doctors],
        "qualifications": [
            {
                "id": item.id,
                "doctor_id": item.doctor_id,
                "doctor_name": item.doctor_name,
                "hospital_name": item.hospital_name,
                "degree": item.degree,
                "institution": item.institution,
            }
            for item in qualifications
        ],
    }


APPOINTMENT_MINUTES = 30
SLOT_BUCKET_SECONDS = APPOINTMENT_MINUTES * 60


# Computes deterministic SHA-256 request payload hash for idempotency validation and duplicate detection.
def _request_fingerprint(operation: str, values: dict) -> str:
    data = json.dumps({"operation": operation, **values}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


# Dispatches SMS/email transactional notification to the patient for booking, rescheduling, or cancellation.
def _notify_appointment_patient(
    db: Session,
    appointment: Appointment,
    event_type: str,
    *,
    include_staff: bool = False,
) -> None:
    patient = db.get(User, appointment.patient_user_id)
    if patient is not None:
        notify_user(
            db,
            patient,
            event_type,
            hospital_id=appointment.hospital_id,
        )
    doctor_user = db.scalar(select(User).where(User.doctor_id == appointment.doctor_id, User.is_active.is_(True)))
    if doctor_user is not None and doctor_user.id != appointment.patient_user_id:
        notify_user(
            db,
            doctor_user,
            event_type,
            hospital_id=appointment.hospital_id,
        )
    if include_staff and appointment.hospital_id is not None:
        staff_users = db.scalars(
            select(User).where(
                User.hospital_id == appointment.hospital_id,
                User.role == "hospital_staff",
                User.is_active.is_(True),
            )
        ).all()
        for staff_user in staff_users:
            notify_user(
                db,
                staff_user,
                event_type,
                hospital_id=appointment.hospital_id,
            )


# Enforces idempotency replay semantics when identical command parameters and idempotency key are supplied.
def _same_command(db: Session, actor: User, key: str, operation: str, fingerprint: str) -> Appointment | None:
    command = db.scalar(
        select(AppointmentCommand).where(
            AppointmentCommand.actor_user_id == actor.id,
            AppointmentCommand.idempotency_key == key,
        )
    )
    if command is None:
        return None
    if command.operation != operation or command.request_fingerprint != fingerprint:
        raise HTTPException(status.HTTP_409_CONFLICT, "This idempotency key was already used for a different request.")
    appointment = db.get(Appointment, command.appointment_id)
    if appointment is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The appointment for this idempotency key no longer exists.")
    return appointment


# Verifies doctor credentials, facility verification status, and scheduling alignment prior to booking.
def _validate_booking_target(db: Session, doctor_id: int, scheduled_for: datetime, consultation_type: str) -> Doctor:
    doctor = db.scalar(
        select(Doctor)
        .options(selectinload(Doctor.schedules))
        .where(
            Doctor.id == doctor_id,
            Doctor.is_active.is_(True),
            Doctor.verification_status == "verified",
        )
    )
    if doctor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified active doctor not found.")
    if doctor.hospital_id:
        hospital = db.get(Hospital, doctor.hospital_id)
        if hospital is None or hospital.verification_status != "verified":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified hospital not found.")
    start = scheduled_for.astimezone(timezone.utc)
    if start <= datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Appointment time must be in the future.")
    supported_types = doctor.consultation_types or [doctor.consultation_mode]
    if consultation_type not in supported_types:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This consultation type is not offered by the doctor.")
    if not _fits_published_schedule(start, doctor, consultation_type):
        raise HTTPException(status.HTTP_409_CONFLICT, "This time is outside the doctor's published schedule.")
    return doctor


# Validates that a requested timestamp aligns with published doctor availability blocks and 30-minute slot boundaries.
def _fits_published_schedule(start: datetime, doctor: Doctor, consultation_type: str) -> bool:
    for schedule in doctor.schedules:
        if not schedule.is_active or schedule.consultation_type != consultation_type:
            continue
        local_start = start.astimezone(ZoneInfo(schedule.timezone))
        local_end = local_start + timedelta(minutes=APPOINTMENT_MINUTES)
        slot_offset = (
            local_start.hour * 60 + local_start.minute
            - (schedule.starts_at.hour * 60 + schedule.starts_at.minute)
        )
        if (
            local_start.date() == local_end.date()
            and local_start.weekday() == schedule.day_of_week
            and slot_offset >= 0
            and slot_offset % APPOINTMENT_MINUTES == 0
            and local_start.second == 0
            and local_start.microsecond == 0
            and schedule.starts_at <= local_start.time().replace(tzinfo=None)
            and local_end.time().replace(tzinfo=None) <= schedule.ends_at
        ):
            return True
    return False


# Hydrates appointment entity with doctor, facility, geo directions, SLA state, and linked invoice/payment status.
def _appointment_read(
    db: Session,
    appointment: Appointment,
    *,
    notification_summary: dict[str, str] | None = None,
) -> AppointmentRead:
    doctor = db.get(Doctor, appointment.doctor_id)
    hospital = db.get(Hospital, appointment.hospital_id) if appointment.hospital_id else None
    invoice = db.scalar(select(Invoice).where(Invoice.appointment_id == appointment.id))
    payment = db.scalar(
        select(Payment).where(Payment.invoice_id == invoice.id).order_by(Payment.created_at.desc(), Payment.id.desc()).limit(1)
    ) if invoice else None
    hosp_curr = hospital.currency_code if hospital and hospital.currency_code else "INR"
    hosp_tz = hospital.timezone if hospital and hospital.timezone else "Asia/Kolkata"
    fee_minor = doctor.fee_minor if doctor else 0
    urls = build_directions_urls(
        dest_lat=hospital.latitude if hospital else None,
        dest_lng=hospital.longitude if hospital else None,
        dest_name=hospital.name if hospital else None,
        dest_address=hospital.address if hospital else None,
        dest_city=hospital.city if hospital else None,
        dest_state=hospital.state if hospital else None,
        dest_postal_code=hospital.postal_code if hospital else None,
    )
    return AppointmentRead(
        id=appointment.id,
        patient_user_id=appointment.patient_user_id,
        doctor_id=appointment.doctor_id,
        hospital_id=appointment.hospital_id,
        scheduled_for=_as_utc(appointment.scheduled_for),
        duration_minutes=appointment.duration_minutes,
        consultation_type=appointment.consultation_type,
        status=appointment.status,
        notes=appointment.notes,
        created_at=_as_utc(appointment.created_at),
        doctor_name=doctor.full_name if doctor else None,
        hospital_name=hospital.name if hospital else None,
        specialty=doctor.specialty if doctor else None,
        fee_minor=fee_minor,
        currency_code=hosp_curr,
        fee_formatted=format_minor_units(fee_minor, hosp_curr),
        timezone=hosp_tz,
        invoice_id=invoice.id if invoice else None,
        invoice_status=invoice.status if invoice else None,
        payment_status=payment.status if payment else None,
        payment_transaction_id=(payment.provider_payment_id or payment.provider_order_id) if payment else None,
        payment_is_demo=payment.provider_order_id.startswith("demo_") if payment else False,
        can_start_payment=appointment_payment_block_reason(appointment, fee_minor) is None,
        payment_block_reason=appointment_payment_block_reason(appointment, fee_minor),
        acceptance_status=getattr(appointment, "acceptance_status", "not_required") or "not_required",
        acceptance_sla_deadline_at=_as_utc(appointment.acceptance_sla_deadline_at) if getattr(appointment, "acceptance_sla_deadline_at", None) else None,
        doctor_decided_at=_as_utc(appointment.doctor_decided_at) if getattr(appointment, "doctor_decided_at", None) else None,
        doctor_decision_reason=getattr(appointment, "doctor_decision_reason", None),
        pre_visit_conversation_id=getattr(appointment, "pre_visit_conversation_id", None),
        pre_visit_report_id=getattr(appointment, "pre_visit_report_id", None),
        notification_summary=notification_summary,
        **urls,
    )


# Enforces role-based row-level security ensuring patients, doctors, and staff only access permitted appointments.
def _appointment_access(db: Session, appointment_id: int, user: User, *, lock: bool = False) -> Appointment:
    query = select(Appointment).where(Appointment.id == appointment_id)
    if lock:
        query = query.with_for_update()
    appointment = db.scalar(query)
    if appointment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Appointment not found.")
    allowed = (
        (user.role == "patient" and appointment.patient_user_id == user.id)
        or (user.role == "doctor" and appointment.doctor_id == user.doctor_id)
        or (user.role in {"hospital_staff", "hospital_admin"} and appointment.hospital_id == user.hospital_id)
        or user.role == "platform_admin"
    )
    if not allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access this appointment.")
    return appointment


# Releases database slot reservation locks when an appointment is rescheduled or cancelled.
def _release_appointment_slots(db: Session, appointment: Appointment) -> None:
    db.execute(delete(AppointmentSlotLock).where(AppointmentSlotLock.appointment_id == appointment.id))


# Acquires exclusive 30-minute bucket slot locks in the database to prevent concurrent double-booking.
def _claim_appointment_slot(db: Session, appointment: Appointment, start: datetime) -> None:
    epoch_start = int(start.timestamp())
    epoch_end = epoch_start + appointment.duration_minutes * 60
    bucket_start = epoch_start // SLOT_BUCKET_SECONDS * SLOT_BUCKET_SECONDS
    while bucket_start < epoch_end:
        db.add(
            AppointmentSlotLock(
                appointment_id=appointment.id,
                doctor_id=appointment.doctor_id,
                slot_start=datetime.fromtimestamp(bucket_start, timezone.utc),
            )
        )
        bucket_start += SLOT_BUCKET_SECONDS


# Computes available 30-minute booking intervals for a doctor on a target day excluding occupied slot locks (public read-only).
@router.get("/doctors/{doctor_id}/available-slots", response_model=list[AppointmentSlotRead])
def list_available_slots(
    doctor_id: int,
    day: date = Query(...),
    consultation_type: str = Query(default="in_person", pattern="^(in_person|online|phone)$"),
    db: Session = Depends(get_db),
):
    doctor = db.scalar(
        select(Doctor)
        .options(selectinload(Doctor.schedules))
        .where(
            Doctor.id == doctor_id,
            Doctor.is_active.is_(True),
            Doctor.verification_status == "verified",
        )
    )
    if doctor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified active doctor not found.")
    hospital = db.get(Hospital, doctor.hospital_id) if doctor.hospital_id else None
    if doctor.hospital_id and (hospital is None or hospital.verification_status != "verified"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified hospital not found.")
    tz_name = hospital.timezone if hospital and hospital.timezone else "Asia/Kolkata"
    try:
        display_zone = ZoneInfo(tz_name)
    except Exception:
        display_zone = _IST
        tz_name = "Asia/Kolkata"
    starts: set[datetime] = set()
    for schedule in doctor.schedules:
        if not schedule.is_active or schedule.consultation_type != consultation_type:
            continue
        zone = ZoneInfo(schedule.timezone)
        for local_day in (day - timedelta(days=1), day, day + timedelta(days=1)):
            if local_day.weekday() != schedule.day_of_week:
                continue
            local_start = datetime.combine(local_day, schedule.starts_at, tzinfo=zone)
            local_end = datetime.combine(local_day, schedule.ends_at, tzinfo=zone)
            cursor = local_start
            while cursor + timedelta(minutes=APPOINTMENT_MINUTES) <= local_end:
                utc_start = cursor.astimezone(timezone.utc)
                if utc_start.astimezone(display_zone).date() == day and utc_start > datetime.now(timezone.utc):
                    starts.add(utc_start)
                cursor += timedelta(minutes=APPOINTMENT_MINUTES)
    if not starts:
        return []
    candidate_buckets = {
        datetime.fromtimestamp(int(start.timestamp()) // SLOT_BUCKET_SECONDS * SLOT_BUCKET_SECONDS, timezone.utc)
        for start in starts
    }
    occupied = {
        slot.replace(tzinfo=timezone.utc) if slot.tzinfo is None else slot.astimezone(timezone.utc)
        for slot in db.scalars(
            select(AppointmentSlotLock.slot_start).where(
                AppointmentSlotLock.doctor_id == doctor_id,
                AppointmentSlotLock.slot_start.in_(list(candidate_buckets)),
            )
        ).all()
    }
    return [
        AppointmentSlotRead(
            scheduled_for=start,
            local_date=start.astimezone(display_zone).date(),
            local_time=start.astimezone(display_zone).time().replace(tzinfo=None),
            timezone=tz_name,
            consultation_type=consultation_type,
        )
        for start in sorted(starts)
        if datetime.fromtimestamp(int(start.timestamp()) // SLOT_BUCKET_SECONDS * SLOT_BUCKET_SECONDS, timezone.utc) not in occupied
    ]


# Lists consultations filtered by user role (patient, doctor, facility staff, or platform admin).
@router.get("/appointments", response_model=list[AppointmentRead])
def list_appointments(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Cold-start-proof lazy SLA timeout sweep + outbox drain (safe on Render 15m sleep)
    try:
        run_sla_timeout_sweep(db, limit=15)
        drain_notification_outbox(db, limit=15)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Lazy SLA/outbox sweep skipped safely (%s)", type(exc).__name__)

    query = select(Appointment, Doctor, Hospital, Invoice).join(Doctor, Doctor.id == Appointment.doctor_id).join(Hospital, Hospital.id == Appointment.hospital_id, isouter=True).outerjoin(Invoice, Invoice.appointment_id == Appointment.id)
    if user.role == "patient":
        query = query.where(Appointment.patient_user_id == user.id)
    elif user.role == "doctor":
        query = query.where(Appointment.doctor_id == user.doctor_id)
    elif user.role in {"hospital_staff", "hospital_admin"}:
        query = query.where(Appointment.hospital_id == user.hospital_id)
    elif user.role != "platform_admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access appointments.")
    rows = db.execute(query.order_by(Appointment.scheduled_for.desc())).all()
    invoice_ids = [invoice.id for _, _, _, invoice in rows if invoice is not None]
    latest_payments: dict[int, Payment] = {}
    if invoice_ids:
        for payment in db.scalars(
            select(Payment).where(Payment.invoice_id.in_(invoice_ids)).order_by(Payment.created_at.desc(), Payment.id.desc())
        ).all():
            latest_payments.setdefault(payment.invoice_id, payment)
    record_audit(db, request, "appointment.list", actor=user, details={"count": len(rows)})
    db.commit()
    result_items: list[AppointmentRead] = []
    for appointment, doctor, hospital, invoice in rows:
        hosp_curr = hospital.currency_code if hospital and hospital.currency_code else "INR"
        hosp_tz = hospital.timezone if hospital and hospital.timezone else "Asia/Kolkata"
        urls = build_directions_urls(
            dest_lat=hospital.latitude if hospital else None,
            dest_lng=hospital.longitude if hospital else None,
            dest_name=hospital.name if hospital else None,
            dest_address=hospital.address if hospital else None,
            dest_city=hospital.city if hospital else None,
            dest_state=hospital.state if hospital else None,
            dest_postal_code=hospital.postal_code if hospital else None,
        )
        result_items.append(
            AppointmentRead(
                id=appointment.id,
                patient_user_id=appointment.patient_user_id,
                doctor_id=appointment.doctor_id,
                hospital_id=appointment.hospital_id,
                scheduled_for=_as_utc(appointment.scheduled_for),
                duration_minutes=appointment.duration_minutes,
                consultation_type=appointment.consultation_type,
                status=appointment.status,
                notes=appointment.notes,
                created_at=_as_utc(appointment.created_at),
                doctor_name=doctor.full_name,
                hospital_name=hospital.name if hospital else None,
                specialty=doctor.specialty,
                fee_minor=doctor.fee_minor,
                currency_code=hosp_curr,
                fee_formatted=format_minor_units(doctor.fee_minor, hosp_curr),
                timezone=hosp_tz,
                invoice_id=invoice.id if invoice else None,
                invoice_status=invoice.status if invoice else None,
                payment_status=latest_payments[invoice.id].status if invoice and invoice.id in latest_payments else None,
                payment_transaction_id=(latest_payments[invoice.id].provider_payment_id or latest_payments[invoice.id].provider_order_id) if invoice and invoice.id in latest_payments else None,
                payment_is_demo=latest_payments[invoice.id].provider_order_id.startswith("demo_") if invoice and invoice.id in latest_payments else False,
                can_start_payment=appointment_payment_block_reason(appointment, doctor.fee_minor) is None,
                payment_block_reason=appointment_payment_block_reason(appointment, doctor.fee_minor),
                acceptance_status=getattr(appointment, "acceptance_status", "not_required") or "not_required",
                acceptance_sla_deadline_at=_as_utc(appointment.acceptance_sla_deadline_at) if getattr(appointment, "acceptance_sla_deadline_at", None) else None,
                doctor_decided_at=_as_utc(appointment.doctor_decided_at) if getattr(appointment, "doctor_decided_at", None) else None,
                doctor_decision_reason=getattr(appointment, "doctor_decision_reason", None),
                pre_visit_conversation_id=getattr(appointment, "pre_visit_conversation_id", None),
                pre_visit_report_id=getattr(appointment, "pre_visit_report_id", None),
                **urls,
            )
        )
    return result_items


# Books a doctor appointment with distributed slot reservation locks and idempotency replay safety.
@router.post("/appointments", response_model=AppointmentRead, status_code=status.HTTP_201_CREATED)
def create_appointment(
    payload: AppointmentCreate,
    request: Request,
    response: Response,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=16, max_length=128, pattern="^[A-Za-z0-9._:-]+$"),
    db: Session = Depends(get_db),
    user: User = Depends(patient_user),
):
    enforce_rate_limit(
        request,
        f"user:{user.id}",
        limit=20,
        window_seconds=60,
        message="Too many appointment booking attempts. Please wait before trying again.",
    )
    start = payload.scheduled_for.astimezone(timezone.utc)
    fingerprint = _request_fingerprint(
        "book",
        {
            "doctor_id": payload.doctor_id,
            "scheduled_for": start.isoformat(),
            "consultation_type": payload.consultation_type,
            "notes": payload.notes.strip() if payload.notes else None,
        },
    )
    replay = _same_command(db, user, idempotency_key, "book", fingerprint)
    if replay:
        response.status_code = status.HTTP_200_OK
        return _appointment_read(db, replay)

    doctor = _validate_booking_target(db, payload.doctor_id, start, payload.consultation_type)
    # Validate optional linked AI conversation / assessment ownership (prevents cross-patient linking!)
    linked_conv_id: int | None = None
    linked_report_id: int | None = None
    if payload.conversation_id is not None:
        conv = db.get(AssistantConversation, payload.conversation_id)
        if conv is None or conv.user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Linked conversation not found.")
        linked_conv_id = conv.id
    if payload.assessment_report_id is not None:
        rep = db.get(MedicalReport, payload.assessment_report_id)
        if rep is None or rep.patient_user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Linked assessment report not found.")
        linked_report_id = rep.id

    appointment = Appointment(
        patient_user_id=user.id,
        doctor_id=doctor.id,
        hospital_id=doctor.hospital_id,
        scheduled_for=start,
        duration_minutes=APPOINTMENT_MINUTES,
        consultation_type=payload.consultation_type,
        notes=payload.notes.strip() if payload.notes else None,
        status="scheduled",
        pre_visit_conversation_id=linked_conv_id,
        pre_visit_report_id=linked_report_id,
    )
    db.add(appointment)
    try:
        db.flush()
        _claim_appointment_slot(db, appointment, start)
        if linked_conv_id or linked_report_id or payload.triage_urgency or payload.specialty_hint:
            db.add(
                PreVisitIntakePacket(
                    appointment_id=appointment.id,
                    patient_user_id=user.id,
                    hospital_id=doctor.hospital_id,
                    conversation_id=linked_conv_id,
                    assessment_report_id=linked_report_id,
                    triage_urgency=payload.triage_urgency,
                    specialty_hint=payload.specialty_hint or doctor.specialty,
                )
            )
        db.add(
            AppointmentCommand(
                actor_user_id=user.id,
                idempotency_key=idempotency_key,
                operation="book",
                request_fingerprint=fingerprint,
                appointment_id=appointment.id,
            )
        )
        db.add(
            AppointmentEvent(
                appointment_id=appointment.id,
                actor_user_id=user.id,
                event_type="booked",
                to_status="scheduled",
                scheduled_for=start,
            )
        )
        record_audit(db, request, "appointment.create", actor=user, hospital_id=appointment.hospital_id, resource_type="appointment", resource_id=appointment.id)
        db.commit()
        db.refresh(appointment)
        logger.info("Appointment booking completed.")
        _notify_appointment_patient(db, appointment, "appointment.booked", include_staff=True)
    except IntegrityError as exc:
        db.rollback()
        logger.warning("Appointment booking conflicted with an existing command or slot.")
        replay = _same_command(db, user, idempotency_key, "book", fingerprint)
        if replay:
            response.status_code = status.HTTP_200_OK
            return _appointment_read(db, replay)
        raise HTTPException(status.HTTP_409_CONFLICT, "That appointment time was just booked. Choose another available slot.") from exc
    return _appointment_read(db, appointment)


# Retrieves detailed consultation information subject to role-based access control.
@router.get("/appointments/{appointment_id}", response_model=AppointmentRead)
def get_appointment(
    appointment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    appointment = _appointment_access(db, appointment_id, user)
    return _appointment_read(db, appointment)


def _confirm_or_accept_appointment(
    appointment_id: int,
    request: Request,
    db: Session,
    user: User,
) -> AppointmentRead:
    appointment = _appointment_access(db, appointment_id, user, lock=True)
    if appointment.status in {"completed", "cancelled"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot confirm an appointment in the '{appointment.status}' state.")
    if appointment.status != "scheduled" and appointment.acceptance_status not in {"pending_acceptance", "sla_escalated"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot confirm an appointment in the '{appointment.status}' state.")
    if _as_utc(appointment.scheduled_for) <= datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_409_CONFLICT, "Past appointments cannot be confirmed.")
    now = datetime.now(timezone.utc)
    prev_status = appointment.status
    appointment.status = "confirmed"
    appointment.acceptance_status = "accepted"
    appointment.doctor_decided_at = now
    db.add(
        AppointmentEvent(
            appointment_id=appointment.id,
            actor_user_id=user.id,
            event_type="confirmed",
            from_status=prev_status,
            to_status="confirmed",
            scheduled_for=_as_utc(appointment.scheduled_for),
        )
    )
    patient = db.get(User, appointment.patient_user_id)
    notif_summary: dict[str, str] = {}
    if patient is not None:
        notif_summary = enqueue_appointment_multi_channel(
            db,
            appointment=appointment,
            recipient=patient,
            event_type="appointment.confirmed",
            channels=("in_app", "email", "sms"),
            idempotency_suffix=f"confirmed:{int(now.timestamp())}",
        )
    record_audit(db, request, "appointment.confirm", actor=user, hospital_id=appointment.hospital_id, resource_type="appointment", resource_id=appointment.id)
    db.commit()
    try:
        drain_notification_outbox(db, limit=15)
        db.commit()
        if patient is not None:
            # Refresh final delivery states for response toast
            from app.models.platform_geo_ops import NotificationOutbox
            recent_rows = db.scalars(
                select(NotificationOutbox).where(
                    NotificationOutbox.appointment_id == appointment.id,
                    NotificationOutbox.user_id == patient.id,
                    NotificationOutbox.event_type == "appointment.confirmed",
                ).order_by(NotificationOutbox.id.desc()).limit(3)
            ).all()
            notif_summary = {r.channel: r.status for r in recent_rows}
    except Exception as exc:
        db.rollback()
        logger.warning("Post-confirm outbox drain deferred (%s)", type(exc).__name__)
    db.refresh(appointment)
    logger.info("Appointment confirmation completed.")
    return _appointment_read(db, appointment, notification_summary=notif_summary or None)


# Confirms a scheduled/paid consultation appointment and notifies the patient via In-App + Email + SMS.
@router.post("/appointments/{appointment_id}/confirm", response_model=AppointmentRead)
def confirm_appointment(
    appointment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor", "hospital_staff", "hospital_admin", "platform_admin")),
):
    return _confirm_or_accept_appointment(appointment_id, request, db, user)


# Alias for doctor Acceptance Queue ("Accept & Notify Patient").
@router.post("/appointments/{appointment_id}/accept", response_model=AppointmentRead)
def accept_appointment(
    appointment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor")),
):
    return _confirm_or_accept_appointment(appointment_id, request, db, user)


# Doctor declines a paid/scheduled booking -> releases slot lock, initiates guarded refund, opens desk escalation, notifies patient.
@router.post("/appointments/{appointment_id}/reject", response_model=AppointmentRead)
def reject_appointment(
    appointment_id: int,
    payload: AppointmentReject,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor")),
):
    appointment = _appointment_access(db, appointment_id, user, lock=True)
    if appointment.status in {"completed", "cancelled"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot decline an appointment in the '{appointment.status}' state.")
    now = datetime.now(timezone.utc)
    prev_status = appointment.status
    appointment.status = "cancelled"
    appointment.acceptance_status = "rejected"
    appointment.doctor_decided_at = now
    appointment.doctor_decision_reason = payload.reason.strip()
    _release_appointment_slots(db, appointment)
    refund = create_guarded_refund_for_appointment(
        db,
        appointment=appointment,
        requested_by_user_id=user.id,
        reason=f"Doctor declined booking: {payload.reason.strip()}",
        idempotency_prefix="doctor-decline-refund",
    )
    if refund is not None:
        appointment.acceptance_status = "refund_initiated"

    from app.models.clinic import CareEscalation
    db.add(
        CareEscalation(
            hospital_id=appointment.hospital_id,
            patient_user_id=appointment.patient_user_id,
            appointment_id=appointment.id,
            source="booking",
            reason="doctor_declined_rebook",
            urgency="urgent",
            summary=f"Booking CV-{appointment.id} declined by doctor. Assist patient with rebooking."
            + (" Refund protection initiated." if refund is not None else ""),
            status="open",
        )
    )
    db.add(
        AppointmentEvent(
            appointment_id=appointment.id,
            actor_user_id=user.id,
            event_type="rejected",
            from_status=prev_status,
            to_status="cancelled",
            scheduled_for=_as_utc(appointment.scheduled_for),
            reason=payload.reason.strip(),
        )
    )
    patient = db.get(User, appointment.patient_user_id)
    notif_summary: dict[str, str] = {}
    if patient is not None:
        notif_summary = enqueue_appointment_multi_channel(
            db,
            appointment=appointment,
            recipient=patient,
            event_type="appointment.rejected",
            channels=("in_app", "email", "sms"),
            idempotency_suffix="rejected",
        )
    record_audit(
        db,
        request,
        "appointment.reject",
        actor=user,
        hospital_id=appointment.hospital_id,
        resource_type="appointment",
        resource_id=appointment.id,
        details={"refund_initiated": refund is not None},
    )
    db.commit()
    try:
        drain_notification_outbox(db, limit=15)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Post-reject outbox drain deferred (%s)", type(exc).__name__)
    db.refresh(appointment)
    return _appointment_read(db, appointment, notification_summary=notif_summary or None)


# Hospital staff/admin reassigns an SLA-escalated or pending paid booking to another verified same-hospital doctor.
@router.post("/appointments/{appointment_id}/reassign", response_model=AppointmentRead)
def reassign_appointment(
    appointment_id: int,
    payload: AppointmentReassign,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("hospital_staff", "hospital_admin", "platform_admin")),
):
    appointment = _appointment_access(db, appointment_id, user, lock=True)
    if appointment.status in {"completed", "cancelled"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot reassign an appointment in the '{appointment.status}' state.")
    new_doc = db.scalar(
        select(Doctor).where(
            Doctor.id == payload.new_doctor_id,
            Doctor.is_active.is_(True),
            Doctor.verification_status == "verified",
        )
    )
    if new_doc is None or (appointment.hospital_id is not None and new_doc.hospital_id != appointment.hospital_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified replacement doctor not found at this hospital.")

    now = datetime.now(timezone.utc)
    routine_m, _, _ = _get_sla_windows(db, appointment.hospital_id)
    prev_doc_id = appointment.doctor_id
    appointment.doctor_id = new_doc.id
    appointment.acceptance_status = "pending_acceptance"
    appointment.acceptance_sla_deadline_at = now + timedelta(minutes=routine_m)
    appointment.doctor_decision_reason = payload.reason.strip()
    _release_appointment_slots(db, appointment)
    _claim_appointment_slot(db, appointment, _as_utc(appointment.scheduled_for))

    db.add(
        AppointmentEvent(
            appointment_id=appointment.id,
            actor_user_id=user.id,
            event_type="reassigned",
            from_status=appointment.status,
            to_status=appointment.status,
            scheduled_for=_as_utc(appointment.scheduled_for),
            reason=f"Reassigned from doctor #{prev_doc_id} to #{new_doc.id}: {payload.reason.strip()}",
        )
    )
    new_doc_user = db.scalar(select(User).where(User.doctor_id == new_doc.id, User.is_active.is_(True)))
    if new_doc_user is not None:
        enqueue_appointment_multi_channel(
            db,
            appointment=appointment,
            recipient=new_doc_user,
            event_type="appointment.paid.doctor_alert",
            channels=("in_app", "email", "sms"),
            idempotency_suffix=f"reassigned:{int(now.timestamp())}:doc",
            sla_minutes=routine_m,
        )
    patient = db.get(User, appointment.patient_user_id)
    if patient is not None:
        enqueue_appointment_multi_channel(
            db,
            appointment=appointment,
            recipient=patient,
            event_type="appointment.rescheduled",
            channels=("in_app", "email", "sms"),
            idempotency_suffix=f"reassigned:{int(now.timestamp())}:pat",
        )
    record_audit(
        db,
        request,
        "appointment.reassign",
        actor=user,
        hospital_id=appointment.hospital_id,
        resource_type="appointment",
        resource_id=appointment.id,
        details={"previous_doctor_id": prev_doc_id, "new_doctor_id": new_doc.id},
    )
    db.commit()
    try:
        drain_notification_outbox(db, limit=15)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Post-reassign outbox drain deferred (%s)", type(exc).__name__)
    db.refresh(appointment)
    return _appointment_read(db, appointment)


# Marks an appointment as completed and creates ONE idempotent +24h bilingual post-visit reminder.
@router.post("/appointments/{appointment_id}/complete", response_model=AppointmentRead)
def complete_appointment(
    appointment_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor", "hospital_staff", "hospital_admin", "platform_admin")),
):
    appointment = _appointment_access(db, appointment_id, user, lock=True)
    if appointment.status == "completed":
        create_post_visit_reminder_idempotent(
            db,
            appointment_id=appointment.id,
            patient_user_id=appointment.patient_user_id,
            hospital_id=appointment.hospital_id,
        )
        db.commit()
        return _appointment_read(db, appointment)
    if appointment.status not in {"scheduled", "confirmed"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot complete an appointment in the '{appointment.status}' state.")
    previous_status = appointment.status
    appointment.status = "completed"
    db.add(
        AppointmentEvent(
            appointment_id=appointment.id,
            actor_user_id=user.id,
            event_type="completed",
            from_status=previous_status,
            to_status="completed",
            scheduled_for=_as_utc(appointment.scheduled_for),
        )
    )
    reminder, created = create_post_visit_reminder_idempotent(
        db,
        appointment_id=appointment.id,
        patient_user_id=appointment.patient_user_id,
        hospital_id=appointment.hospital_id,
    )
    record_audit(
        db,
        request,
        "appointment.complete",
        actor=user,
        hospital_id=appointment.hospital_id,
        resource_type="appointment",
        resource_id=appointment.id,
        details={"post_visit_reminder_id": reminder.id, "reminder_created": created},
    )
    db.commit()
    db.refresh(appointment)
    publish_user_event(
        appointment.patient_user_id,
        "appointment_updated",
        {"appointment_id": appointment.id, "status": "completed"},
    )
    if created:
        publish_user_event(
            appointment.patient_user_id,
            "reminder_due",
            {"reminder_id": reminder.id, "appointment_id": appointment.id},
        )
    return _appointment_read(db, appointment)


# Cancels an appointment, releases reserved slot locks, and cancels unpaid linked invoices.
@router.patch("/appointments/{appointment_id}/cancel", response_model=AppointmentRead)
def cancel_appointment(
    appointment_id: int,
    request: Request,
    payload: AppointmentCancel = Body(default=AppointmentCancel()),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    appointment = _appointment_access(db, appointment_id, user, lock=True)
    if appointment.status not in {"scheduled", "confirmed"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot cancel an appointment in the '{appointment.status}' state.")
    if _as_utc(appointment.scheduled_for) <= datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_409_CONFLICT, "Past appointments cannot be cancelled.")
    previous_status = appointment.status
    appointment.status = "cancelled"
    invoice = db.scalar(select(Invoice).where(Invoice.appointment_id == appointment.id).with_for_update())
    if invoice is not None and invoice.status == "unpaid":
        invoice.status = "cancelled"
        pending_payments = db.scalars(select(Payment).where(Payment.invoice_id == invoice.id, Payment.status == "created").with_for_update()).all()
        for payment in pending_payments:
            payment.status = "cancelled"
    _release_appointment_slots(db, appointment)
    db.add(
        AppointmentEvent(
            appointment_id=appointment.id,
            actor_user_id=user.id,
            event_type="cancelled",
            from_status=previous_status,
            to_status="cancelled",
            scheduled_for=_as_utc(appointment.scheduled_for),
            reason=payload.reason,
        )
    )
    record_audit(db, request, "appointment.cancel", actor=user, hospital_id=appointment.hospital_id, resource_type="appointment", resource_id=appointment.id)
    db.commit()
    db.refresh(appointment)
    _notify_appointment_patient(db, appointment, "appointment.cancelled")
    return _appointment_read(db, appointment)


# Reschedules an existing consultation to a new valid slot with atomic lock re-assignment and event recording.
@router.patch("/appointments/{appointment_id}/reschedule", response_model=AppointmentRead)
def reschedule_appointment(
    appointment_id: int,
    payload: AppointmentReschedule,
    request: Request,
    response: Response,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=16, max_length=128, pattern="^[A-Za-z0-9._:-]+$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    new_start = payload.scheduled_for.astimezone(timezone.utc)
    fingerprint = _request_fingerprint(
        "reschedule",
        {
            "appointment_id": appointment_id,
            "scheduled_for": new_start.isoformat(),
            "consultation_type": payload.consultation_type,
            "reason": payload.reason,
        },
    )
    appointment = _appointment_access(db, appointment_id, user, lock=True)
    replay = _same_command(db, user, idempotency_key, "reschedule", fingerprint)
    if replay:
        response.status_code = status.HTTP_200_OK
        return _appointment_read(db, replay)
    if appointment.status not in {"scheduled", "confirmed"}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot reschedule an appointment in the '{appointment.status}' state.")
    if _as_utc(appointment.scheduled_for) <= datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_409_CONFLICT, "Past appointments cannot be rescheduled.")
    if new_start == _as_utc(appointment.scheduled_for):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose a different appointment time.")
    doctor = _validate_booking_target(db, appointment.doctor_id, new_start, payload.consultation_type)
    previous_start = _as_utc(appointment.scheduled_for)
    previous_status = appointment.status
    appointment.scheduled_for = new_start
    appointment.consultation_type = payload.consultation_type
    appointment.status = "scheduled"
    _release_appointment_slots(db, appointment)
    try:
        _claim_appointment_slot(db, appointment, new_start)
        db.add(
            AppointmentCommand(
                actor_user_id=user.id,
                idempotency_key=idempotency_key,
                operation="reschedule",
                request_fingerprint=fingerprint,
                appointment_id=appointment.id,
            )
        )
        db.add(
            AppointmentEvent(
                appointment_id=appointment.id,
                actor_user_id=user.id,
                event_type="rescheduled",
                from_status=previous_status,
                to_status="scheduled",
                previous_scheduled_for=previous_start,
                scheduled_for=new_start,
                reason=payload.reason,
            )
        )
        patient = db.get(User, appointment.patient_user_id)
        if patient is not None:
            enqueue_appointment_multi_channel(
                db,
                appointment=appointment,
                recipient=patient,
                event_type="appointment.rescheduled",
                channels=("in_app", "email", "sms"),
                idempotency_suffix=f"resched:{int(datetime.now(timezone.utc).timestamp())}",
            )
        record_audit(db, request, "appointment.reschedule", actor=user, hospital_id=appointment.hospital_id, resource_type="appointment", resource_id=appointment.id)
        db.commit()
        try:
            drain_notification_outbox(db, limit=15)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("Post-reschedule outbox drain deferred (%s)", type(exc).__name__)
        db.refresh(appointment)
    except IntegrityError as exc:
        db.rollback()
        replay = _same_command(db, user, idempotency_key, "reschedule", fingerprint)
        if replay:
            response.status_code = status.HTTP_200_OK
            return _appointment_read(db, replay)
        raise HTTPException(status.HTTP_409_CONFLICT, "That appointment time was just booked. Choose another available slot.") from exc
    return _appointment_read(db, appointment)


# Returns chronological lifecycle audit event logs for a specific consultation appointment.
@router.get("/appointments/{appointment_id}/history", response_model=list[AppointmentEventRead])
def appointment_history(
    appointment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    appointment = _appointment_access(db, appointment_id, user)
    events = db.scalars(
        select(AppointmentEvent)
        .where(AppointmentEvent.appointment_id == appointment.id)
        .order_by(AppointmentEvent.created_at.asc(), AppointmentEvent.id.asc())
    ).all()
    return [
        AppointmentEventRead(
            id=event.id,
            appointment_id=event.appointment_id,
            actor_user_id=event.actor_user_id,
            event_type=event.event_type,
            from_status=event.from_status,
            to_status=event.to_status,
            previous_scheduled_for=_as_utc(event.previous_scheduled_for) if event.previous_scheduled_for else None,
            scheduled_for=_as_utc(event.scheduled_for) if event.scheduled_for else None,
            reason=event.reason,
            created_at=_as_utc(event.created_at),
        )
        for event in events
    ]
