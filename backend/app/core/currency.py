"""ISO 4217 minor-unit currency scaling and formatting helpers.

Prevents 100x / 10x multi-currency billing errors by driving scaling exclusively
from ISO 4217 minor-unit exponents (0, 2, 3) rather than hardcoding '/ 100'.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

ISO_4217_EXPONENTS: dict[str, int] = {
    # 0 minor units
    "JPY": 0,
    "KRW": 0,
    "VND": 0,
    "CLP": 0,
    # 2 minor units
    "INR": 2,
    "USD": 2,
    "GBP": 2,
    "EUR": 2,
    "AED": 2,
    "AUD": 2,
    "CAD": 2,
    "SGD": 2,
    # 3 minor units
    "KWD": 3,
    "BHD": 3,
    "OMR": 3,
    "JOD": 3,
    "TND": 3,
}

CURRENCY_SYMBOLS: dict[str, str] = {
    "INR": "₹",
    "USD": "$",
    "GBP": "£",
    "EUR": "€",
    "AED": "AED ",
    "AUD": "A$",
    "CAD": "CA$",
    "SGD": "S$",
    "JPY": "¥",
    "KRW": "₩",
    "VND": "₫",
    "CLP": "CLP ",
    "KWD": "KWD ",
    "BHD": "BHD ",
    "OMR": "OMR ",
    "JOD": "JOD ",
    "TND": "TND ",
}


def get_currency_exponent(currency_code: str | None) -> int:
    code = (currency_code or "INR").strip().upper()
    return ISO_4217_EXPONENTS.get(code, 2)


def get_currency_symbol(currency_code: str | None) -> str:
    code = (currency_code or "INR").strip().upper()
    return CURRENCY_SYMBOLS.get(code, f"{code} ")


def minor_to_decimal(amount_minor: int, currency_code: str | None = "INR") -> Decimal:
    exp = get_currency_exponent(currency_code)
    scale = Decimal(10) ** exp
    quant = Decimal(1) if exp == 0 else Decimal(10) ** (-exp)
    return (Decimal(int(amount_minor)) / scale).quantize(quant, rounding=ROUND_HALF_UP)


def format_minor_units(amount_minor: int, currency_code: str | None = "INR") -> str:
    """Formats integer minor currency units using ISO 4217 exponents (0, 2, or 3)."""
    code = (currency_code or "INR").strip().upper()
    exp = get_currency_exponent(code)
    symbol = get_currency_symbol(code)
    major = minor_to_decimal(amount_minor, code)
    if exp == 0:
        return f"{symbol}{major:,.0f}"
    return f"{symbol}{major:,.{exp}f}"
