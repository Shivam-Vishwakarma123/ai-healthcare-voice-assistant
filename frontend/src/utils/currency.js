// ISO 4217 minor-unit exponent scaling (prevents 100x / 10x multi-currency billing errors).
export const ISO_4217_EXPONENTS = {
  JPY: 0,
  KRW: 0,
  VND: 0,
  CLP: 0,
  INR: 2,
  USD: 2,
  GBP: 2,
  EUR: 2,
  AED: 2,
  AUD: 2,
  CAD: 2,
  SGD: 2,
  KWD: 3,
  BHD: 3,
  OMR: 3,
  JOD: 3,
  TND: 3,
};

export function getCurrencyExponent(currencyCode = "INR") {
  const code = String(currencyCode || "INR").trim().toUpperCase();
  return Object.prototype.hasOwnProperty.call(ISO_4217_EXPONENTS, code)
    ? ISO_4217_EXPONENTS[code]
    : 2;
}

export function formatMinorUnits(amountMinor, currencyCode = "INR", locale = undefined) {
  const code = String(currencyCode || "INR").trim().toUpperCase();
  const exp = getCurrencyExponent(code);
  const scale = Math.pow(10, exp);
  const major = (Number(amountMinor) || 0) / scale;
  const resolvedLocale = locale || (code === "INR" ? "en-IN" : "en-US");
  try {
    return new Intl.NumberFormat(resolvedLocale, {
      style: "currency",
      currency: code,
      minimumFractionDigits: exp,
      maximumFractionDigits: exp,
    }).format(major);
  } catch {
    return `${code} ${major.toFixed(exp)}`;
  }
}
