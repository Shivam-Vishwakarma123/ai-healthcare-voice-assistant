// Zero-API-key Google Maps directions URL helper shared by CareDirectory,
// Appointments, PublicTriage, and ProviderDetailModal.

function safeExternalHttpUrl(raw) {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

export function formatHospitalPostal(entity) {
  return String(
    entity?.pin_code
    || entity?.postal_code
    || entity?.hospital?.pin_code
    || entity?.hospital?.postal_code
    || "",
  ).trim();
}

export function resolveDirectionsUrl(entity) {
  if (!entity || typeof entity !== "object") return null;

  const direct = safeExternalHttpUrl(
    entity.directions_url
    || entity.google_maps_directions_url
    || entity.hospital?.directions_url
    || entity.hospital?.google_maps_directions_url,
  );
  if (direct) return direct;

  const lat = entity.latitude ?? entity.hospital?.latitude;
  const lng = entity.longitude ?? entity.hospital?.longitude;
  if (lat != null && lng != null && Number.isFinite(Number(lat)) && Number.isFinite(Number(lng))) {
    return `https://www.google.com/maps/dir/?api=1&destination=${Number(lat).toFixed(6)},${Number(lng).toFixed(6)}`;
  }

  // Distinguish hospitals (have `name`) from doctors (have `full_name`/`doctor_name`).
  // Never build a bogus Google Maps link from an independent doctor's personal name.
  const hospitalName = entity.hospital_name || entity.hospital?.name || (!entity.full_name && !entity.doctor_name ? entity.name : "");
  const address = entity.address || entity.hospital?.address || "";
  const city = entity.city || entity.hospital?.city || "";
  const state = entity.state || entity.hospital?.state || "";
  const postal = formatHospitalPostal(entity);

  const parts = [];
  const seen = new Set();
  for (const raw of [hospitalName, address, city, state, postal]) {
    const cleaned = String(raw || "").trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      parts.push(cleaned);
    }
  }
  if (!parts.length) return null;
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(parts.join(", "))}`;
}
