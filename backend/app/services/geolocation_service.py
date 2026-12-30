"""Zero-PostGIS spatial discovery, Haversine ranking, postal matching, and directions URL builders.

Compatible with postgres:16-alpine and Neon PostgreSQL without custom GIS extensions.
Attribution: starter and GeoNames centroid imports credit www.geonames.org (CC BY 4.0).
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.country_registry import (
    DEFAULT_COUNTRY_CODE,
    get_country_profile,
    is_non_geographic_postal,
    normalize_postal_code,
)
from app.models.platform_geo_ops import PostalCentroid
from app.models.providers import Hospital

EARTH_RADIUS_KM = 6371.0088
OBLATENESS_MARGIN = 1.005  # +0.5% margin for WGS-84 vs spherical approximation


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle straight-line distance in kilometers."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    sin_half_phi = math.sin(d_phi / 2.0)
    sin_half_lambda = math.sin(d_lambda / 2.0)
    a = sin_half_phi * sin_half_phi + math.cos(phi1) * math.cos(phi2) * sin_half_lambda * sin_half_lambda
    a = min(1.0, max(0.0, a))
    return 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def bounding_box(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float, bool]:
    """Computes (min_lat, max_lat, min_lon, max_lon, crosses_antimeridian) with +0.5% margin."""
    effective_km = max(0.1, float(radius_km)) * OBLATENESS_MARGIN
    lat_delta = math.degrees(effective_km / EARTH_RADIUS_KM)
    min_lat = max(-90.0, lat - lat_delta)
    max_lat = min(90.0, lat + lat_delta)

    # Near poles longitude spans full globe
    cos_lat = math.cos(math.radians(lat))
    if abs(lat) + lat_delta >= 89.5 or cos_lat < 1e-4:
        return min_lat, max_lat, -180.0, 180.0, False

    lon_delta = math.degrees(effective_km / (EARTH_RADIUS_KM * cos_lat))
    if lon_delta >= 180.0:
        return min_lat, max_lat, -180.0, 180.0, False

    min_lon = lon - lon_delta
    max_lon = lon + lon_delta
    crosses_antimeridian = False
    if min_lon < -180.0:
        min_lon += 360.0
        crosses_antimeridian = True
    if max_lon > 180.0:
        max_lon -= 360.0
        crosses_antimeridian = True
    return min_lat, max_lat, min_lon, max_lon, crosses_antimeridian


def postal_match_score(
    query_postal: str | None,
    hospital_postal: str | None,
    country_code: str | None = DEFAULT_COUNTRY_CODE,
) -> float:
    """Country-aware postal/PIN proximity fallback score in [0.0, 1.0].

    India rules:
    - Exact 6-digit PIN match = 1.0
    - Army Postal Service (APS) PINs starting with '9' are non-geographic -> 0.0 unless exact!
    - 3-digit sorting district match = 0.65
    - 2-digit postal circle match = 0.30
    UK rules:
    - Exact = 1.0, outward code = 0.70, 2-char area = 0.35
    Generic international rules:
    - Exact = 1.0, 3-char prefix = 0.65
    """
    profile = get_country_profile(country_code)
    q_norm = normalize_postal_code(query_postal, profile.country_code)
    h_norm = normalize_postal_code(hospital_postal, profile.country_code)
    if not q_norm or not h_norm:
        return 0.0
    if q_norm == h_norm:
        return 1.0

    # Reject geographic prefix matching for non-geographic prefixes (e.g., India APS 90-99)
    if is_non_geographic_postal(q_norm, profile.country_code) or is_non_geographic_postal(h_norm, profile.country_code):
        return 0.0

    if profile.country_code == "IN":
        if len(q_norm) >= 3 and len(h_norm) >= 3 and q_norm[:3] == h_norm[:3]:
            return 0.65
        if len(q_norm) >= 2 and len(h_norm) >= 2 and q_norm[:2] == h_norm[:2]:
            return 0.30
        return 0.0

    if profile.country_code == "GB":
        # Normalized UK postcode has 3-char inward code at the end (e.g., SW1A1AA -> outward SW1A)
        q_outward = q_norm[:-3] if len(q_norm) >= 5 else q_norm
        h_outward = h_norm[:-3] if len(h_norm) >= 5 else h_norm
        if q_outward and h_outward and q_outward == h_outward:
            return 0.70
        if len(q_norm) >= 2 and len(h_norm) >= 2 and q_norm[:2] == h_norm[:2]:
            return 0.35
        return 0.0

    if len(q_norm) >= 3 and len(h_norm) >= 3 and q_norm[:3] == h_norm[:3]:
        return 0.65
    return 0.0


def postal_match_level(
    query_postal: str | None,
    hospital_postal: str | None,
    country_code: str | None = DEFAULT_COUNTRY_CODE,
) -> str | None:
    score = postal_match_score(query_postal, hospital_postal, country_code)
    if score >= 1.0:
        return "exact_postal"
    if score >= 0.70:
        return "outward_area"
    if score >= 0.65:
        return "same_district"
    if score >= 0.30:
        return "same_circle"
    return None


def resolve_postal_centroid(
    db: Session,
    country_code: str | None,
    postal_code: str | None,
) -> PostalCentroid | None:
    """Resolves exact centroid first, falling back to same sorting district prefix if available."""
    profile = get_country_profile(country_code)
    norm = normalize_postal_code(postal_code, profile.country_code)
    if not norm:
        return None
    exact = db.scalar(
        select(PostalCentroid)
        .where(
            PostalCentroid.country_code == profile.country_code,
            PostalCentroid.postal_code_normalized == norm,
        )
        .limit(1)
    )
    if exact is not None:
        return exact
    if is_non_geographic_postal(norm, profile.country_code):
        return None
    if len(norm) >= 3:
        prefix_hit = db.scalar(
            select(PostalCentroid)
            .where(
                PostalCentroid.country_code == profile.country_code,
                PostalCentroid.postal_code_normalized.startswith(norm[:3]),
            )
            .order_by(PostalCentroid.postal_code_normalized.asc())
            .limit(1)
        )
        return prefix_hit
    return None


def build_directions_urls(
    *,
    dest_lat: float | None,
    dest_lng: float | None,
    dest_name: str | None = None,
    dest_address: str | None = None,
    dest_city: str | None = None,
    dest_state: str | None = None,
    dest_postal_code: str | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
) -> dict[str, str | None]:
    """Builds zero-API-key Google Maps (always with api=1) and OpenStreetMap directions URLs.

    Returns None values when neither coordinates nor hospital/address location fields exist
    (for example, an independent clinician with no clinic address).
    """
    if dest_lat is not None and dest_lng is not None:
        gmaps_url = (
            f"https://www.google.com/maps/dir/?api=1"
            f"&destination={dest_lat:.6f},{dest_lng:.6f}"
        )
        if origin_lat is not None and origin_lng is not None:
            osm_url = (
                "https://www.openstreetmap.org/directions?engine=fossgis_osrm_car"
                f"&route={origin_lat:.6f}%2C{origin_lng:.6f}%3B{dest_lat:.6f}%2C{dest_lng:.6f}"
            )
        else:
            osm_url = f"https://www.openstreetmap.org/?mlat={dest_lat:.6f}&mlon={dest_lng:.6f}#map=16/{dest_lat:.6f}/{dest_lng:.6f}"
        return {
            "directions_url": gmaps_url,
            "google_maps_directions_url": gmaps_url,
            "osm_directions_url": osm_url,
        }

    parts: list[str] = []
    seen: set[str] = set()
    for raw in (dest_name, dest_address, dest_city, dest_state, dest_postal_code):
        cleaned = (raw or "").strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            parts.append(cleaned)

    if not parts:
        return {
            "directions_url": None,
            "google_maps_directions_url": None,
            "osm_directions_url": None,
        }

    encoded = quote_plus(", ".join(parts))
    gmaps_url = f"https://www.google.com/maps/search/?api=1&query={encoded}"
    osm_url = f"https://www.openstreetmap.org/search?query={encoded}"
    return {
        "directions_url": gmaps_url,
        "google_maps_directions_url": gmaps_url,
        "osm_directions_url": osm_url,
    }


def search_nearest_verified_hospitals(
    db: Session,
    *,
    country_code: str | None = DEFAULT_COUNTRY_CODE,
    postal_code: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    radius_km: float = 25.0,
    emergency_only: bool = False,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Two-phase composite B-tree bounding-box pre-filter + Haversine ranking (verified hospitals only)."""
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

    base_filter = [
        Hospital.verification_status == "verified",
        Hospital.country_code == profile.country_code,
    ]
    if emergency_only:
        base_filter.append(Hospital.is_emergency_capable.is_(True))

    candidates: list[Hospital] = []
    if origin_lat is not None and origin_lng is not None:
        min_lat, max_lat, min_lon, max_lon, crosses = bounding_box(origin_lat, origin_lng, effective_radius)
        lon_clause = (
            or_(Hospital.longitude >= min_lon, Hospital.longitude <= max_lon)
            if crosses
            else and_(Hospital.longitude >= min_lon, Hospital.longitude <= max_lon)
        )
        geo_query = (
            select(Hospital)
            .where(
                *base_filter,
                Hospital.latitude.is_not(None),
                Hospital.longitude.is_not(None),
                Hospital.latitude.between(min_lat, max_lat),
                lon_clause,
            )
            .limit(max(50, limit * 5))
        )
        candidates = list(db.scalars(geo_query).all())

    # If bounding box yielded fewer than limit (or no coords), also gather verified postal-matching hospitals
    if len(candidates) < limit:
        seen_ids = {h.id for h in candidates}
        fallback_rows = db.scalars(
            select(Hospital).where(*base_filter).order_by(Hospital.name.asc()).limit(100)
        ).all()
        for h in fallback_rows:
            if h.id not in seen_ids:
                candidates.append(h)

    ranked: list[dict[str, Any]] = []
    for h in candidates:
        dist_km: float | None = None
        if origin_lat is not None and origin_lng is not None and h.latitude is not None and h.longitude is not None:
            dist_km = round(haversine_km(origin_lat, origin_lng, h.latitude, h.longitude), 2)
        p_score = postal_match_score(postal_code, h.postal_code, profile.country_code) if postal_code else 0.0
        p_level = postal_match_level(postal_code, h.postal_code, profile.country_code) if postal_code else None
        if emergency_only and origin_lat is not None and dist_km is not None and dist_km > effective_radius and len(ranked) >= limit:
            continue
        urls = build_directions_urls(
            dest_lat=h.latitude,
            dest_lng=h.longitude,
            dest_name=h.name,
            dest_address=h.address,
            dest_city=h.city,
            dest_state=h.state,
            dest_postal_code=h.postal_code,
            origin_lat=None if resolved_from_centroid else lat,
            origin_lng=None if resolved_from_centroid else lng,
        )
        ranked.append(
            {
                "id": h.id,
                "name": h.name,
                "city": h.city,
                "state": h.state,
                "address": h.address,
                "phone": h.phone,
                "country_code": h.country_code,
                "postal_code": h.postal_code,
                "pin_code": h.postal_code,
                "digital_address_code": h.digital_address_code,
                "latitude": h.latitude,
                "longitude": h.longitude,
                "timezone": h.timezone,
                "currency_code": h.currency_code,
                "is_emergency_capable": bool(h.is_emergency_capable),
                "distance_km": dist_km,
                "distance_note": "Straight-line distance" if dist_km is not None else None,
                "postal_match_score": p_score,
                "postal_match_level": p_level,
                **urls,
            }
        )

    ranked.sort(
        key=lambda item: (
            0 if item["distance_km"] is not None else 1,
            item["distance_km"] if item["distance_km"] is not None else 99999.0,
            -item["postal_match_score"],
            item["name"],
        )
    )
    return ranked[:limit]


def load_postal_centroids_file(db: Session, file_path: Path, *, country_code: str | None = None) -> dict[str, int]:
    """Idempotently imports GeoNames 12-column TSV exports (CC BY 4.0) or standard/GODL-India CSV files."""
    if not file_path.is_file():
        raise FileNotFoundError(f"Postal centroid file not found: {file_path}")

    inserted = 0
    updated = 0
    skipped = 0

    suffix = file_path.suffix.lower()
    raw_text = file_path.read_text(encoding="utf-8-sig")
    first_line = raw_text.splitlines()[0] if raw_text.splitlines() else ""
    is_tsv = suffix in {".txt", ".tsv"} or ("\t" in first_line and "," not in first_line)

    rows_to_upsert: list[dict[str, Any]] = []
    if is_tsv:
        reader = csv.reader(raw_text.splitlines(), delimiter="\t")
        for cols in reader:
            if len(cols) < 11:
                skipped += 1
                continue
            cc = (cols[0] or country_code or DEFAULT_COUNTRY_CODE).strip().upper()[:2]
            if country_code and cc != country_code.strip().upper():
                continue
            pcode = (cols[1] or "").strip()
            place = (cols[2] or "").strip()[:180]
            admin1 = (cols[3] or "").strip()[:100]
            admin2 = (cols[5] or "").strip()[:100]
            try:
                lat_val = float(cols[9])
                lng_val = float(cols[10])
            except ValueError:
                skipped += 1
                continue
            acc = int(cols[11]) if len(cols) > 11 and cols[11].strip().isdigit() else None
            norm = normalize_postal_code(pcode, cc)
            if not norm:
                skipped += 1
                continue
            rows_to_upsert.append(
                {
                    "country_code": cc,
                    "postal_code": pcode[:20],
                    "postal_code_normalized": norm[:20],
                    "place_name": place or norm,
                    "admin_name1": admin1,
                    "admin_name2": admin2,
                    "latitude": lat_val,
                    "longitude": lng_val,
                    "accuracy": acc,
                    "source": "geonames_cc_by_4",
                }
            )
    else:
        reader = csv.DictReader(raw_text.splitlines())
        for row in reader:
            cc = (row.get("country_code") or country_code or DEFAULT_COUNTRY_CODE).strip().upper()[:2]
            if country_code and cc != country_code.strip().upper():
                continue
            pcode = (row.get("postal_code") or row.get("pincode") or row.get("pin_code") or "").strip()
            place = (row.get("place_name") or row.get("officename") or row.get("city") or "").strip()[:180]
            admin1 = (row.get("admin_name1") or row.get("statename") or row.get("state") or "").strip()[:100]
            admin2 = (row.get("admin_name2") or row.get("district") or "").strip()[:100]
            lat_raw = row.get("latitude") or row.get("lat")
            lng_raw = row.get("longitude") or row.get("lng") or row.get("lon")
            if not lat_raw or not lng_raw:
                skipped += 1
                continue
            try:
                lat_val = float(lat_raw)
                lng_val = float(lng_raw)
            except ValueError:
                skipped += 1
                continue
            acc_raw = (row.get("accuracy") or "").strip()
            acc = int(acc_raw) if acc_raw.isdigit() else None
            norm = normalize_postal_code(pcode, cc)
            if not norm:
                skipped += 1
                continue
            rows_to_upsert.append(
                {
                    "country_code": cc,
                    "postal_code": pcode[:20],
                    "postal_code_normalized": norm[:20],
                    "place_name": place or norm,
                    "admin_name1": admin1,
                    "admin_name2": admin2,
                    "latitude": lat_val,
                    "longitude": lng_val,
                    "accuracy": acc,
                    "source": (row.get("source") or "geonames_cc_by_4").strip()[:40],
                }
            )

    for data in rows_to_upsert:
        existing = db.scalar(
            select(PostalCentroid).where(
                PostalCentroid.country_code == data["country_code"],
                PostalCentroid.postal_code_normalized == data["postal_code_normalized"],
                PostalCentroid.place_name == data["place_name"],
            )
        )
        if existing is None:
            db.add(PostalCentroid(**data))
            inserted += 1
        else:
            existing.latitude = data["latitude"]
            existing.longitude = data["longitude"]
            existing.admin_name1 = data["admin_name1"]
            existing.admin_name2 = data["admin_name2"]
            existing.accuracy = data["accuracy"]
            existing.source = data["source"]
            updated += 1
    db.flush()
    return {"inserted": inserted, "updated": updated, "skipped": skipped, "total_processed": len(rows_to_upsert)}
