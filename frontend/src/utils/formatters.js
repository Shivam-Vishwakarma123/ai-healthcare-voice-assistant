/**
 * Canonical CareVoice formatting, hydration, and IST date/time helpers.
 * Eliminates duplicate "Dr. Dr." prefixes and partial-edit form wiping across all 5 roles.
 */

export function stripDoctorPrefix(name = "") {
  const cleaned = String(name || "").trim().replace(/\s+/g, " ");
  if (!cleaned) return "";
  return cleaned.replace(/^(?:(?:dr\.?|डॉ\.?)\s+)+/i, "").trim();
}

export function formatDoctorName(name, { hi = false, fallback = "Clinician" } = {}) {
  const raw = String(name || "").trim();
  if (!raw) return hi ? `डॉ. ${fallback}` : `Dr. ${fallback}`;
  const bare = stripDoctorPrefix(raw);
  if (!bare) return raw;
  return hi ? `डॉ. ${bare}` : `Dr. ${bare}`;
}

/**
 * Hydrates an edit form strictly from existing server record fields (null -> "")
 * so opening Edit never clears untouched attributes.
 */
export function hydrateFormState(record, schemaKeys, defaults = {}) {
  const out = { ...defaults };
  for (const key of schemaKeys) {
    const val = record?.[key];
    if (val === null || val === undefined) {
      out[key] = defaults[key] !== undefined ? defaults[key] : "";
    } else if (Array.isArray(val)) {
      out[key] = [...val];
    } else {
      out[key] = val;
    }
  }
  return out;
}

/** Formats a UTC ISO timestamp to Asia/Kolkata YYYY-MM-DD for <input type="date"> */
export function toISTDateInput(isoString) {
  if (!isoString) return "";
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return "";
  const ist = new Date(d.getTime() + 5.5 * 60 * 60 * 1000);
  return ist.toISOString().slice(0, 10);
}

/** Formats a UTC ISO timestamp to Asia/Kolkata HH:mm for <input type="time"> */
export function toISTTimeInput(isoString) {
  if (!isoString) return "";
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return "";
  const ist = new Date(d.getTime() + 5.5 * 60 * 60 * 1000);
  return ist.toISOString().slice(11, 16);
}
