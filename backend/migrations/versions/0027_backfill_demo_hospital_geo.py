"""Idempotently backfill India PIN codes and coordinates on existing seeded demo hospitals.

Revision ID: 0027_backfill_demo_hospital_geo
Revises: 0026_perf_soft_delete
Create Date: 2026-12-30 23:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0027_backfill_demo_hospital_geo"
down_revision: Union[str, None] = "0026_perf_soft_delete"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BACKFILL_SOURCE = "migration_0027_backfill"

_DEMO_HOSPITAL_GEO = (
    {
        "name": "DEMO - Bluebird Community Clinic",
        "country_code": "IN",
        "postal_code": "462001",
        "admin_area_1": "Madhya Pradesh",
        "admin_area_2": "Bhopal",
        "locality": "Bhopal",
        "latitude": 23.2599,
        "longitude": 77.4126,
    },
    {
        "name": "DEMO - Cedar Valley Care Hospital",
        "country_code": "IN",
        "postal_code": "302001",
        "admin_area_1": "Rajasthan",
        "admin_area_2": "Jaipur",
        "locality": "Jaipur",
        "latitude": 26.9124,
        "longitude": 75.7873,
    },
    {
        "name": "DEMO - Maple Grove Health Centre",
        "country_code": "IN",
        "postal_code": "682001",
        "admin_area_1": "Kerala",
        "admin_area_2": "Ernakulam",
        "locality": "Kochi",
        "latitude": 9.9312,
        "longitude": 76.2673,
    },
)


def upgrade() -> None:
    bind = op.get_bind()
    stmt = sa.text(
        """
        UPDATE hospitals
        SET
            country_code = COALESCE(NULLIF(country_code, ''), :country_code),
            postal_code = COALESCE(NULLIF(postal_code, ''), :postal_code),
            postal_code_normalized = COALESCE(NULLIF(postal_code_normalized, ''), :postal_code),
            admin_area_1 = COALESCE(NULLIF(admin_area_1, ''), :admin_area_1),
            admin_area_2 = COALESCE(NULLIF(admin_area_2, ''), :admin_area_2),
            locality = COALESCE(NULLIF(locality, ''), :locality),
            latitude = COALESCE(latitude, :latitude),
            longitude = COALESCE(longitude, :longitude),
            geocode_precision = COALESCE(NULLIF(geocode_precision, ''), 'postal_centroid'),
            geocode_source = COALESCE(NULLIF(geocode_source, ''), :geocode_source)
        WHERE name = :name
          AND (
              country_code IS NULL OR country_code = ''
              OR postal_code IS NULL OR postal_code = ''
              OR postal_code_normalized IS NULL OR postal_code_normalized = ''
              OR latitude IS NULL
              OR longitude IS NULL
          )
        """
    )
    for row in _DEMO_HOSPITAL_GEO:
        bind.execute(stmt, {**row, "geocode_source": _BACKFILL_SOURCE})


def downgrade() -> None:
    bind = op.get_bind()
    names = [row["name"] for row in _DEMO_HOSPITAL_GEO]
    stmt = sa.text(
        """
        UPDATE hospitals
        SET
            postal_code = NULL,
            postal_code_normalized = NULL,
            latitude = NULL,
            longitude = NULL,
            geocode_precision = NULL,
            geocode_source = NULL
        WHERE name = :name
          AND geocode_source = :geocode_source
        """
    )
    for name in names:
        bind.execute(stmt, {"name": name, "geocode_source": _BACKFILL_SOURCE})
