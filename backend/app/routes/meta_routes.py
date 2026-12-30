"""Read-only country profile registry and non-PII postal centroid lookup routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.country_registry import (
    DEFAULT_COUNTRY_CODE,
    get_country_profile,
    get_enabled_country_codes,
    is_non_geographic_postal,
    list_country_profiles,
    validate_postal_code,
)
from app.core.database import get_db
from app.services.geolocation_service import resolve_postal_centroid

router = APIRouter(prefix="/meta", tags=["Country Registry & Geolocation Metadata"])


@router.get("/countries")
def get_countries(include_disabled: bool = Query(default=False)):
    """Returns non-secret country registry profiles for dynamic postal/phone/currency forms."""
    return {
        "default_country_code": DEFAULT_COUNTRY_CODE,
        "enabled_countries": list(get_enabled_country_codes()),
        "countries": list_country_profiles(include_disabled=include_disabled),
        "attribution": "Postal centroids powered by GeoNames (www.geonames.org, CC BY 4.0) where loaded.",
    }


@router.get("/postal-lookup")
def lookup_postal_centroid(
    postal_code: str = Query(..., min_length=1, max_length=20),
    country_code: str = Query(default=DEFAULT_COUNTRY_CODE, min_length=2, max_length=2),
    db: Session = Depends(get_db),
):
    """Resolves a postal/PIN code to its approximate centroid (non-PII reference data)."""
    profile = get_country_profile(country_code)
    if not validate_postal_code(postal_code, profile.country_code, allow_aps=True):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Enter a valid {profile.postal_label_en} for {profile.name}.",
        )
    if is_non_geographic_postal(postal_code, profile.country_code):
        return {
            "found": False,
            "country_code": profile.country_code,
            "postal_code": postal_code.strip().upper(),
            "non_geographic": True,
            "message": "Army Postal Service (90–99) PIN codes are non-geographic and cannot be mapped to a street coordinate.",
        }
    centroid = resolve_postal_centroid(db, profile.country_code, postal_code)
    if centroid is None:
        return {
            "found": False,
            "country_code": profile.country_code,
            "postal_code": postal_code.strip().upper(),
            "non_geographic": False,
        }
    return {
        "found": True,
        "country_code": centroid.country_code,
        "postal_code": centroid.postal_code,
        "place_name": centroid.place_name,
        "admin_area_1": centroid.admin_name1,
        "admin_area_2": centroid.admin_name2,
        "latitude": centroid.latitude,
        "longitude": centroid.longitude,
        "source": centroid.source,
        "attribution": "GeoNames (www.geonames.org, CC BY 4.0)",
    }
