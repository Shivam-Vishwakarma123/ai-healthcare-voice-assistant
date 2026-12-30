"""Verified provider ranking with 5-factor specialty + Haversine/postal + next-slot immediacy scoring."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.country_registry import DEFAULT_COUNTRY_CODE, get_country_profile
from app.core.currency import format_minor_units
from app.models.providers import AppointmentSlotLock, Doctor, Hospital
from app.schemas.providers import DoctorHospitalGeoRead, DoctorRecommendation, ScheduleRead
from app.services.geolocation_service import (
    build_directions_urls,
    haversine_km,
    postal_match_level,
    postal_match_score,
    resolve_postal_centroid,
)

logger = logging.getLogger(__name__)

# Normalized 5-factor weights summing to 1.00
WEIGHT_SPECIALTY = 0.35
WEIGHT_PROXIMITY = 0.30
WEIGHT_IMMEDIACY = 0.15
WEIGHT_CONSULTATION = 0.10
WEIGHT_LANGUAGE = 0.10

_SPECIALTY_KEYWORDS = {
    "general medicine": ["fever", "bukhar", "cold", "cough", "khasi", "fatigue", "body pain", "weakness"],
    "cardiology": ["chest pain", "palpitations", "breathlessness", "pressure in chest", "cardiac", "heart", "blood pressure", "bp", "hypertension"],
    "pulmonology": ["cough", "khasi", "asthma", "wheezing", "shortness of breath", "breathing difficulty", "lungs"],
    "gastroenterology": ["stomach", "acidity", "digestion", "nausea", "vomiting", "ulti", "diarrhea", "dast", "pet dard", "gas", "abdominal"],
    "neurology": ["headache", "dizziness", "weakness", "numbness", "seizure", "stroke", "paralysis"],
    "gynaecology": ["pregnancy", "period", "bleeding", "pelvic pain", "menstrual", "pregnant", "gynec"],
    "obstetrics & gynecology": ["pregnancy", "period", "pelvic pain", "menstrual", "pregnant", "gynec"],
    "women's health": ["pregnancy", "period", "pelvic pain", "menstrual", "pregnant", "gynec", "women"],
    "orthopedics": ["joint", "knee", "back pain", "leg pain", "ankle", "bone", "fracture", "sprain"],
    "dermatology": ["rash", "skin", "itching", "khujli", "hair loss", "allergy", "hives"],
    "pediatrics": ["child", "infant", "baby", "newborn", "toddler", "baccha"],
    "psychiatry": ["anxiety", "stress", "tanav", "panic", "sleep", "neend", "insomnia", "depression", "mental health", "distress"],
    "ent": ["ear", "nose", "throat", "sinus", "hearing", "nasal"],
}


def _safe_lower(value: str | None) -> str:
    return (value or "").strip().lower()


def _next_open_slot_for_doctor(
    db: Session,
    doctor: Doctor,
    hospital_tz_name: str,
    *,
    preferred_mode: str | None = None,
) -> tuple[datetime | None, str | None]:
    """Finds the earliest unoccupied 30-minute slot within the next 7 days."""
    schedules = [s for s in (doctor.schedules or []) if s.is_active]
    if preferred_mode:
        mode_scheds = [s for s in schedules if s.consultation_type == preferred_mode]
        if mode_scheds:
            schedules = mode_scheds
    if not schedules:
        return None, None

    now_utc = datetime.now(timezone.utc)
    try:
        hosp_tz = ZoneInfo(hospital_tz_name or "Asia/Kolkata")
    except Exception:
        hosp_tz = ZoneInfo("Asia/Kolkata")
        hospital_tz_name = "Asia/Kolkata"

    occupied_buckets = {
        (s.replace(tzinfo=timezone.utc) if s.tzinfo is None else s.astimezone(timezone.utc))
        for s in db.scalars(
            select(AppointmentSlotLock.slot_start).where(
                AppointmentSlotLock.doctor_id == doctor.id,
                AppointmentSlotLock.slot_start >= now_utc,
                AppointmentSlotLock.slot_start <= now_utc + timedelta(days=7),
            )
        ).all()
    }

    earliest: datetime | None = None
    for day_offset in range(0, 8):
        for sched in schedules:
            try:
                sz = ZoneInfo(sched.timezone or hospital_tz_name)
            except Exception:
                sz = hosp_tz
            local_day = now_utc.astimezone(sz).date() + timedelta(days=day_offset)
            if local_day.weekday() != sched.day_of_week:
                continue
            cursor = datetime.combine(local_day, sched.starts_at, tzinfo=sz)
            end = datetime.combine(local_day, sched.ends_at, tzinfo=sz)
            while cursor + timedelta(minutes=30) <= end:
                utc_dt = cursor.astimezone(timezone.utc)
                if utc_dt > now_utc:
                    bucket = datetime.fromtimestamp(int(utc_dt.timestamp()) // 1800 * 1800, timezone.utc)
                    if bucket not in occupied_buckets:
                        if earliest is None or utc_dt < earliest:
                            earliest = utc_dt
                        break
                cursor += timedelta(minutes=30)
        if earliest is not None:
            break

    if earliest is None:
        return None, None
    local_dt = earliest.astimezone(hosp_tz)
    tz_label = "IST" if hospital_tz_name == "Asia/Kolkata" else local_dt.tzname() or hospital_tz_name
    return earliest, local_dt.strftime(f"%d %b, %I:%M %p {tz_label}")


def _immediacy_score(next_slot_utc: datetime | None) -> float:
    if next_slot_utc is None:
        return 0.0
    hours = (next_slot_utc - datetime.now(timezone.utc)).total_seconds() / 3600.0
    if hours <= 4:
        return 1.0
    if hours <= 24:
        return 0.75
    if hours <= 72:
        return 0.45
    return 0.20


def score_doctor_for_request(
    symptoms: str,
    specialty: str | None,
    city: str | None,
    language: str | None,
    consultation_type: str | None,
    doctor: Doctor,
    hospital: Hospital | None,
    *,
    country_code: str = DEFAULT_COUNTRY_CODE,
    postal_code: str | None = None,
    distance_km: float | None = None,
    radius_km: float = 25.0,
    next_slot_utc: datetime | None = None,
) -> tuple[float, list[str]]:
    """5-factor weighted score (35% specialty, 30% proximity, 15% immediacy, 10% mode, 10% language)."""
    text = _safe_lower(symptoms)
    wanted_specialties = {_safe_lower(specialty)} if specialty else set()
    for spec, keywords in _SPECIALTY_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            wanted_specialties.add(spec)

    doc_specs = {_safe_lower(item) for item in (doctor.specialties or [doctor.specialty])}
    doc_specs.add(_safe_lower(doctor.specialty))
    reasons: list[str] = []

    # 1. Specialty (35%)
    if wanted_specialties:
        spec_match = 1.0 if any(any(w in actual or actual in w for actual in doc_specs) for w in wanted_specialties) else 0.0
        if spec_match > 0:
            reasons.append(f"Specialty matches: {doctor.specialty}")
    else:
        spec_match = 0.7  # Neutral baseline when no specialty filter provided

    # 2. Proximity: max(exp(-distance / (radius * 0.8)), postal_match_score) (30%)
    p_score = postal_match_score(postal_code, hospital.postal_code if hospital else None, country_code) if postal_code else 0.0
    dist_score = math.exp(-distance_km / max(1.0, radius_km * 0.8)) if distance_km is not None else 0.0
    city_score = 0.5 if (city and hospital and _safe_lower(city) in _safe_lower(hospital.city)) else 0.0
    if distance_km is not None or postal_code or city:
        prox_match = max(dist_score, p_score, city_score)
        if distance_km is not None:
            reasons.append(f"~{distance_km:.1f} km away (straight-line)")
        elif p_score >= 1.0 and hospital and hospital.postal_code:
            reasons.append(f"Exact postal match ({hospital.postal_code})")
        elif p_score >= 0.65 and hospital and hospital.postal_code:
            reasons.append(f"Same sorting district ({hospital.postal_code})")
        elif city_score > 0 and hospital:
            reasons.append(f"Located in {hospital.city}")
    else:
        prox_match = 0.5

    # 3. Next open slot immediacy (15%)
    imm_match = _immediacy_score(next_slot_utc)

    # 4. Consultation mode (10%)
    modes = doctor.consultation_types or [doctor.consultation_mode]
    if consultation_type:
        mode_match = 1.0 if consultation_type in modes else 0.0
        if mode_match > 0:
            reasons.append(f"Offers {consultation_type.replace('_', ' ')} consultations")
    else:
        mode_match = 1.0 if "in_person" in modes or "online" in modes else 0.5

    # 5. Language match (10%)
    languages = doctor.language_list or [item.strip() for item in (doctor.languages or "").split(",") if item.strip()]
    if language:
        lang_match = 1.0 if any(_safe_lower(language) == _safe_lower(item) for item in languages) else 0.0
        if lang_match > 0:
            reasons.append(f"Supports {language}")
    else:
        lang_match = 0.7

    score = (
        WEIGHT_SPECIALTY * spec_match
        + WEIGHT_PROXIMITY * prox_match
        + WEIGHT_IMMEDIACY * imm_match
        + WEIGHT_CONSULTATION * mode_match
        + WEIGHT_LANGUAGE * lang_match
    )
    return round(min(1.0, max(0.0, score)), 4), reasons


def get_verified_doctor_recommendations(
    db: Session,
    *,
    symptoms: str,
    specialty: str | None = None,
    city: str | None = None,
    language: str | None = None,
    consultation_type: str | None = None,
    country_code: str = DEFAULT_COUNTRY_CODE,
    postal_code: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    radius_km: float = 25.0,
    emergency_only: bool = False,
    limit: int = 4,
) -> list[DoctorRecommendation]:
    """Retrieve verified, active doctors ranked by specialty, Haversine/postal proximity, and next open slot."""
    profile = get_country_profile(country_code)
    effective_radius = max(1.0, min(500.0, float(radius_km or 25.0)))

    origin_lat = lat
    origin_lng = lng
    resolved_from_centroid = False
    if (origin_lat is None or origin_lng is None) and postal_code:
        centroid = resolve_postal_centroid(db, profile.country_code, postal_code)
        if centroid is not None:
            origin_lat = centroid.latitude
            origin_lng = centroid.longitude
            resolved_from_centroid = True

    query = (
        select(Doctor, Hospital)
        .join(Hospital, Hospital.id == Doctor.hospital_id, isouter=True)
        .options(selectinload(Doctor.schedules))
        .where(
            Doctor.is_active.is_(True),
            Doctor.verification_status == "verified",
            or_(Doctor.hospital_id.is_(None), Hospital.verification_status == "verified"),
        )
    )
    if emergency_only:
        query = query.where(Hospital.is_emergency_capable.is_(True))

    rows = db.execute(query).all()
    candidates: list[DoctorRecommendation] = []

    for doctor, hospital in rows:
        dist_km: float | None = None
        if (
            origin_lat is not None
            and origin_lng is not None
            and hospital is not None
            and hospital.latitude is not None
            and hospital.longitude is not None
        ):
            dist_km = round(haversine_km(origin_lat, origin_lng, hospital.latitude, hospital.longitude), 2)

        hosp_tz = hospital.timezone if hospital and hospital.timezone else profile.default_timezone
        hosp_cc = hospital.country_code if hospital and hospital.country_code else profile.country_code
        hosp_curr = hospital.currency_code if hospital and hospital.currency_code else profile.currency_code

        next_slot_utc, next_slot_local = _next_open_slot_for_doctor(
            db, doctor, hosp_tz, preferred_mode=consultation_type
        )
        score, reasons = score_doctor_for_request(
            symptoms=symptoms,
            specialty=specialty,
            city=city,
            language=language,
            consultation_type=consultation_type,
            doctor=doctor,
            hospital=hospital,
            country_code=profile.country_code,
            postal_code=postal_code,
            distance_km=dist_km,
            radius_km=effective_radius,
            next_slot_utc=next_slot_utc,
        )
        if not reasons:
            reasons = [f"Verified {doctor.specialty} specialist", f"Experience: {doctor.experience_years} years"]

        p_level = (
            postal_match_level(postal_code, hospital.postal_code, profile.country_code)
            if (postal_code and hospital)
            else None
        )
        urls = build_directions_urls(
            dest_lat=hospital.latitude if hospital else None,
            dest_lng=hospital.longitude if hospital else None,
            dest_name=hospital.name if hospital else None,
            dest_address=hospital.address if hospital else None,
            dest_city=hospital.city if hospital else None,
            dest_state=hospital.state if hospital else None,
            dest_postal_code=hospital.postal_code if hospital else None,
            origin_lat=None if resolved_from_centroid else lat,
            origin_lng=None if resolved_from_centroid else lng,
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
        schedules_read = [
            ScheduleRead(
                id=sched.id,
                day_of_week=sched.day_of_week,
                starts_at=sched.starts_at,
                ends_at=sched.ends_at,
                timezone=sched.timezone,
                consultation_type=sched.consultation_type,
                is_active=sched.is_active,
            )
            for sched in (doctor.schedules or [])
            if sched.is_active
        ]
        candidates.append(
            DoctorRecommendation(
                doctor_id=doctor.id,
                doctor_name=doctor.full_name,
                specialty=doctor.specialty,
                hospital_id=hospital.id if hospital else None,
                hospital_name=hospital.name if hospital else None,
                address=hospital.address if hospital else None,
                city=hospital.city if hospital else None,
                state=hospital.state if hospital else None,
                latitude=hospital.latitude if hospital else None,
                longitude=hospital.longitude if hospital else None,
                score=score,
                match_reasons=reasons,
                fee_minor=doctor.fee_minor,
                currency_code=hosp_curr,
                fee_formatted=format_minor_units(doctor.fee_minor, hosp_curr),
                country_code=hosp_cc,
                postal_code=hospital.postal_code if hospital else None,
                pin_code=hospital.postal_code if hospital else None,
                timezone=hosp_tz,
                is_emergency_capable=bool(hospital.is_emergency_capable) if hospital else False,
                distance_km=dist_km,
                distance_note="Straight-line distance" if dist_km is not None else None,
                postal_match_level=p_level,
                next_available_slot_iso=next_slot_utc.isoformat() if next_slot_utc else None,
                next_available_slot_local=next_slot_local,
                available_slots=[],
                schedules=schedules_read,
                availability_note="Published recurring hours are not real-time appointment availability; select to confirm live slots.",
                hospital=hospital_geo,
                **urls,
            )
        )

    candidates.sort(
        key=lambda item: (
            -item.score,
            item.distance_km if item.distance_km is not None else 99999.0,
            item.doctor_name,
        )
    )
    return candidates[:limit]
