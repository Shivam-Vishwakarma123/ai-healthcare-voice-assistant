"""Pluggable Country Profile Registry decoupling country policy from clinical logic.

India ('IN') is active by default. Future markets ('US', 'GB', 'AE', 'DE', 'AU') plug in
via ENABLED_COUNTRIES and operator-verified config without schema rewrites.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

DEFAULT_COUNTRY_CODE = "IN"

_E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")


@dataclass(frozen=True)
class CountryProfile:
    country_code: str
    name: str
    name_hi: str
    postal_label_en: str
    postal_label_hi: str
    postal_required: bool
    postal_regex: str | None
    numeric_postal_only: bool
    postal_placeholder: str
    non_geographic_postal_prefixes: tuple[str, ...] = ()
    supports_digital_address: bool = False
    digital_address_label: str | None = None
    default_timezone: str = "Asia/Kolkata"
    currency_code: str = "INR"
    currency_exponent: int = 2
    currency_symbol: str = "₹"
    phone_calling_code: str = "+91"
    emergency_numbers: dict[str, str] = field(default_factory=dict)
    sms_compliance_mode: str = "trai_dlt"
    default_sms_provider: str = "msg91"
    privacy_regime: str = "india_dpdp_2025"
    audit_retention_days: int = 365
    default_payment_provider: str = "razorpay"
    supported_locales: tuple[str, ...] = ("en-IN", "hi-IN")
    pii_patterns: tuple[tuple[str, str], ...] = ()

    def to_public_dict(self, *, enabled: bool) -> dict[str, Any]:
        return {
            "country_code": self.country_code,
            "name": self.name,
            "name_hi": self.name_hi,
            "enabled": enabled,
            "postal_label_en": self.postal_label_en,
            "postal_label_hi": self.postal_label_hi,
            "postal_required": self.postal_required,
            "postal_regex": self.postal_regex,
            "numeric_postal_only": self.numeric_postal_only,
            "postal_placeholder": self.postal_placeholder,
            "supports_digital_address": self.supports_digital_address,
            "digital_address_label": self.digital_address_label,
            "default_timezone": self.default_timezone,
            "currency_code": self.currency_code,
            "currency_exponent": self.currency_exponent,
            "currency_symbol": self.currency_symbol,
            "phone_calling_code": self.phone_calling_code,
            "emergency_numbers": dict(self.emergency_numbers),
            "sms_compliance_mode": self.sms_compliance_mode,
            "privacy_regime": self.privacy_regime,
            "audit_retention_days": self.audit_retention_days,
            "supported_locales": list(self.supported_locales),
        }


COUNTRY_PROFILES: dict[str, CountryProfile] = {
    "IN": CountryProfile(
        country_code="IN",
        name="India",
        name_hi="भारत",
        postal_label_en="PIN Code",
        postal_label_hi="पिन कोड",
        postal_required=True,
        postal_regex=r"^[1-8][0-9]{5}$",
        numeric_postal_only=True,
        postal_placeholder="e.g. 490001",
        non_geographic_postal_prefixes=("9",),  # Army Postal Service (90–99)
        supports_digital_address=True,
        digital_address_label="DIGIPIN",
        default_timezone="Asia/Kolkata",
        currency_code="INR",
        currency_exponent=2,
        currency_symbol="₹",
        phone_calling_code="+91",
        emergency_numbers={
            "unified": "112",
            "ambulance": "108",
            "mental_health": "14416",
            "mental_health_label": "Tele-MANAS 14416",
            "secondary_mental_health": "1800-599-0019",
        },
        sms_compliance_mode="trai_dlt",
        default_sms_provider="msg91",
        privacy_regime="india_dpdp_2025",
        audit_retention_days=365,
        default_payment_provider="razorpay",
        supported_locales=("en-IN", "hi-IN"),
        pii_patterns=(
            (r"\b(?:\d{4}[\s-]\d{4}[\s-]\d{4}|\d{12})\b", "[REDACTED_AADHAAR]"),
            (r"\b\d{2}-\d{4}-\d{4}-\d{4}\b", "[REDACTED_ABHA]"),
            (r"\b[A-Z]{5}\d{4}[A-Z]\b", "[REDACTED_PAN]"),
            (r"(?<!\w)(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\w)", "[REDACTED_PHONE]"),
        ),
    ),
    "US": CountryProfile(
        country_code="US",
        name="United States",
        name_hi="संयुक्त राज्य अमेरिका",
        postal_label_en="ZIP Code",
        postal_label_hi="ज़िप कोड",
        postal_required=True,
        postal_regex=r"^[0-9]{5}(?:-[0-9]{4})?$",
        numeric_postal_only=False,
        postal_placeholder="e.g. 02138",
        supports_digital_address=False,
        default_timezone="America/New_York",
        currency_code="USD",
        currency_exponent=2,
        currency_symbol="$",
        phone_calling_code="+1",
        emergency_numbers={
            "unified": "911",
            "mental_health": "988",
            "mental_health_label": "988 Lifeline",
        },
        sms_compliance_mode="a2p_10dlc",
        default_sms_provider="twilio",
        privacy_regime="us_hipaa",
        audit_retention_days=2190,  # 6 years per 45 CFR 164.530(j)
        default_payment_provider="stripe_slot",
        supported_locales=("en-US",),
        pii_patterns=(
            (r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED_SSN]"),
            (r"(?<!\w)(?:\+1[\s-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)", "[REDACTED_PHONE]"),
        ),
    ),
    "GB": CountryProfile(
        country_code="GB",
        name="United Kingdom",
        name_hi="यूनाइटेड किंगडम",
        postal_label_en="Postcode",
        postal_label_hi="पोस्टकोड",
        postal_required=True,
        postal_regex=r"^[A-Z]{1,2}[0-9][A-Z0-9]?\s?[0-9][A-Z]{2}$",
        numeric_postal_only=False,
        postal_placeholder="e.g. SW1A 1AA",
        supports_digital_address=False,
        default_timezone="Europe/London",
        currency_code="GBP",
        currency_exponent=2,
        currency_symbol="£",
        phone_calling_code="+44",
        emergency_numbers={
            "unified": "999",
            "non_emergency_config_slot": "operator_verified_required",
        },
        sms_compliance_mode="uk_ofcom_kyc",
        default_sms_provider="twilio",
        privacy_regime="uk_gdpr",
        audit_retention_days=2190,
        default_payment_provider="stripe_slot",
        supported_locales=("en-GB",),
        pii_patterns=(
            (r"\b\d{3}[\s-]?\d{3}[\s-]?\d{4}\b", "[REDACTED_NHS_NO]"),
            (r"(?<!\w)\+44[\s-]?\d{9,10}\b", "[REDACTED_PHONE]"),
        ),
    ),
    "AE": CountryProfile(
        country_code="AE",
        name="United Arab Emirates",
        name_hi="संयुक्त अरब अमीरात",
        postal_label_en="Postal Code (Optional)",
        postal_label_hi="पोस्टल कोड (वैकल्पिक)",
        postal_required=False,  # UAE has no postal code system
        postal_regex=None,
        numeric_postal_only=False,
        postal_placeholder="Not required in UAE",
        supports_digital_address=True,
        digital_address_label="Makani Number",
        default_timezone="Asia/Dubai",
        currency_code="AED",
        currency_exponent=2,
        currency_symbol="AED ",
        phone_calling_code="+971",
        emergency_numbers={
            "unified": "999",
            "ambulance_config_slot": "operator_verified_required",
        },
        sms_compliance_mode="uae_tdra",
        default_sms_provider="twilio",
        privacy_regime="uae_pdpl",
        audit_retention_days=1095,
        default_payment_provider="stripe_slot",
        supported_locales=("en-AE", "ar-AE"),
        pii_patterns=(
            (r"\b784-\d{4}-\d{7}-\d\b", "[REDACTED_EMIRATES_ID]"),
            (r"(?<!\w)\+971[\s-]?\d{8,9}\b", "[REDACTED_PHONE]"),
        ),
    ),
    "DE": CountryProfile(
        country_code="DE",
        name="Germany (EU)",
        name_hi="जर्मनी (EU)",
        postal_label_en="Postleitzahl (PLZ)",
        postal_label_hi="पोस्टल कोड (PLZ)",
        postal_required=True,
        postal_regex=r"^[0-9]{5}$",
        numeric_postal_only=True,
        postal_placeholder="e.g. 01067",
        supports_digital_address=False,
        default_timezone="Europe/Berlin",
        currency_code="EUR",
        currency_exponent=2,
        currency_symbol="€",
        phone_calling_code="+49",
        emergency_numbers={
            "unified": "112",
        },
        sms_compliance_mode="eu_operator",
        default_sms_provider="twilio",
        privacy_regime="eu_gdpr",
        audit_retention_days=1095,
        default_payment_provider="stripe_slot",
        supported_locales=("de-DE", "en-GB"),
        pii_patterns=(
            (r"(?<!\w)\+49[\s-]?\d{6,13}\b", "[REDACTED_PHONE]"),
        ),
    ),
    "AU": CountryProfile(
        country_code="AU",
        name="Australia",
        name_hi="ऑस्ट्रेलिया",
        postal_label_en="Postcode",
        postal_label_hi="पोस्टकोड",
        postal_required=True,
        postal_regex=r"^[0-9]{4}$",
        numeric_postal_only=True,
        postal_placeholder="e.g. 2000",
        supports_digital_address=False,
        default_timezone="Australia/Sydney",
        currency_code="AUD",
        currency_exponent=2,
        currency_symbol="A$",
        phone_calling_code="+61",
        emergency_numbers={
            "unified": "000",
            "mobile_fallback": "112",
        },
        sms_compliance_mode="au_acma",
        default_sms_provider="twilio",
        privacy_regime="au_privacy",
        audit_retention_days=2555,
        default_payment_provider="stripe_slot",
        supported_locales=("en-AU",),
        pii_patterns=(
            (r"(?<!\w)\+61[\s-]?\d{9}\b", "[REDACTED_PHONE]"),
        ),
    ),
}


def get_enabled_country_codes() -> tuple[str, ...]:
    from app.core.config import settings

    raw = getattr(settings, "enabled_countries", "IN") or "IN"
    codes = [c.strip().upper() for c in raw.split(",") if c.strip()]
    valid = tuple(dict.fromkeys(c for c in codes if c in COUNTRY_PROFILES))
    return valid or (DEFAULT_COUNTRY_CODE,)


def get_country_profile(country_code: str | None = None) -> CountryProfile:
    if not country_code:
        from app.core.config import settings

        code = (getattr(settings, "default_country_code", DEFAULT_COUNTRY_CODE) or DEFAULT_COUNTRY_CODE).strip().upper()
    else:
        code = country_code.strip().upper()
    return COUNTRY_PROFILES.get(code, COUNTRY_PROFILES[DEFAULT_COUNTRY_CODE])


def list_country_profiles(*, include_disabled: bool = False) -> list[dict[str, Any]]:
    enabled_set = set(get_enabled_country_codes())
    items: list[dict[str, Any]] = []
    for code, profile in COUNTRY_PROFILES.items():
        is_enabled = code in enabled_set
        if not include_disabled and not is_enabled:
            continue
        items.append(profile.to_public_dict(enabled=is_enabled))
    return items


def normalize_postal_code(postal_code: str | None, country_code: str | None = None) -> str | None:
    """Preserves leading zeros and normalizes spacing/casing for exact and prefix lookup."""
    if postal_code is None:
        return None
    raw = str(postal_code).strip().upper()
    if not raw:
        return None
    # Strip internal spaces and hyphens for normalized index matching; preserve all characters/leading zeros.
    return re.sub(r"[\s-]+", "", raw)


def validate_postal_code(postal_code: str | None, country_code: str | None = None, *, allow_aps: bool = True) -> bool:
    """Validates a postal/PIN code against the active CountryProfile.

    For India, standard geographic PINs match ^[1-8][0-9]{5}$ while Army Postal Service
    (APS) PINs 90xxxx-99xxxx are accepted as non-geographic only when allow_aps=True.
    """
    profile = get_country_profile(country_code)
    cleaned = (postal_code or "").strip().upper()
    if not cleaned:
        return not profile.postal_required
    if not profile.postal_regex:
        return len(cleaned) <= 20
    if re.match(profile.postal_regex, cleaned):
        return True
    if (
        allow_aps
        and profile.country_code == "IN"
        and re.match(r"^9[0-9]{5}$", cleaned)
    ):
        return True
    return False


def is_non_geographic_postal(postal_code: str | None, country_code: str | None = None) -> bool:
    profile = get_country_profile(country_code)
    norm = normalize_postal_code(postal_code, profile.country_code)
    if not norm:
        return False
    return any(norm.startswith(prefix) for prefix in profile.non_geographic_postal_prefixes)


def format_emergency_numbers_for_country(country_code: str | None = None, *, category: str = "emergency") -> list[str]:
    profile = get_country_profile(country_code)
    nums = profile.emergency_numbers
    if category == "mental_health":
        ordered: list[str] = []
        mh = nums.get("mental_health_label") or nums.get("mental_health")
        if mh:
            ordered.append(mh)
        if nums.get("unified"):
            ordered.append(nums["unified"])
        if nums.get("ambulance"):
            ordered.append(nums["ambulance"])
        return ordered or ["112"]
    ordered = []
    for key in ("unified", "ambulance", "mobile_fallback"):
        val = nums.get(key)
        if val and "operator_verified" not in val and val not in ordered:
            ordered.append(val)
    return ordered or ["112"]


def scrub_country_pii(text: str, country_code: str | None = None) -> str:
    """Redacts country-specific direct identifiers before cloud LLM or log serialization."""
    profile = get_country_profile(country_code)
    cleaned = text or ""
    cleaned = re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "[REDACTED_EMAIL]", cleaned)
    for pattern, replacement in profile.pii_patterns:
        cleaned = re.sub(pattern, replacement, cleaned)
    # Catch residual Indian 12-digit IDs and international E.164 phones regardless of country
    if profile.country_code != "IN":
        cleaned = re.sub(r"\b(?:\d{4}[\s-]\d{4}[\s-]\d{4}|\d{12})\b", "[REDACTED_ID]", cleaned)
    cleaned = re.sub(r"\+\d{1,3}[\s-]?\d{6,14}\b", "[REDACTED_PHONE]", cleaned)
    return cleaned


def is_valid_e164(phone: str | None) -> bool:
    if not phone:
        return False
    return bool(_E164_RE.match(phone.strip()))


def normalize_e164_phone(phone: str | None, country_code: str | None = None) -> str | None:
    if phone is None:
        return None
    raw = re.sub(r"[\s()-]+", "", str(phone).strip())
    if not raw:
        return None
    if raw.startswith("+"):
        return raw if _E164_RE.match(raw) else None
    profile = get_country_profile(country_code)
    digits = re.sub(r"\D", "", raw)
    if profile.country_code == "IN" and len(digits) == 10 and digits[0] in "6789":
        candidate = f"+91{digits}"
        return candidate if _E164_RE.match(candidate) else None
    candidate = f"{profile.phone_calling_code}{digits}"
    return candidate if _E164_RE.match(candidate) else None
