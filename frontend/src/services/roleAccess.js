/**
 * Authoritative 5-role workspace view map and safe URL helpers.
 * Mirrors backend RBAC boundaries so unauthorized component trees never render.
 */

export const ROLE_DEFAULT_PAGE = Object.freeze({
  patient: "Overview",
  doctor: "Doctor workspace",
  hospital_staff: "Provider dashboard",
  hospital_admin: "Administration",
  platform_admin: "Administration",
});

export const ALLOWED_PAGES_BY_ROLE = Object.freeze({
  patient: Object.freeze([
    "Overview",
    "Find care",
    "Appointments",
    "Health records",
    "Care clock",
    "Emergency card",
    "Symptom check",
    "Assistant",
    "Profile",
    "Privacy",
    "Security",
    "Notifications",
    "Billing",
  ]),
  doctor: Object.freeze([
    "Provider dashboard",
    "Doctor workspace",
    "Appointments",
    "Security",
    "Notifications",
  ]),
  hospital_staff: Object.freeze([
    "Provider dashboard",
    "Appointments",
    "Billing",
    "Find care",
    "Security",
    "Notifications",
  ]),
  hospital_admin: Object.freeze([
    "Provider dashboard",
    "Administration",
    "Appointments",
    "Billing",
    "Security",
    "Notifications",
  ]),
  platform_admin: Object.freeze([
    "Provider dashboard",
    "Administration",
    "Billing",
    "Security",
    "Notifications",
  ]),
});

export const NAVIGATION_CATALOG = Object.freeze([
  { id: "Overview", icon: "⌂", en: "Overview", hi: "अवलोकन" },
  { id: "Doctor workspace", icon: "🩺", en: "Doctor workspace", hi: "डॉक्टर कार्यक्षेत्र" },
  { id: "Administration", icon: "⚙", en: "Administration", hi: "प्रशासन" },
  { id: "Provider dashboard", icon: "▦", en: "Provider dashboard", hi: "प्रदाता डैशबोर्ड" },
  { id: "Find care", icon: "♙", en: "Find care", hi: "देखभाल खोजें" },
  { id: "Appointments", icon: "▦", en: "Appointments", hi: "अपॉइंटमेंट" },
  { id: "Health records", icon: "📁", en: "Health records", hi: "स्वास्थ्य रिकॉर्ड" },
  { id: "Care clock", icon: "clock", en: "Care Clock & Wearables", hi: "केयर क्लॉक व वियरेबल" },
  { id: "Emergency card", icon: "shield", en: "Emergency Health Card", hi: "आपातकालीन स्वास्थ्य कार्ड" },
  { id: "Symptom check", icon: "✳", en: "Symptom check", hi: "लक्षण जाँच" },
  { id: "Assistant", icon: "◉", en: "CareVoice assistant", hi: "CareVoice सहायक" },
  { id: "Profile", icon: "♡", en: "Health profile", hi: "स्वास्थ्य प्रोफ़ाइल" },
  { id: "Privacy", icon: "🛡️", en: "DPDP Privacy", hi: "DPDP गोपनीयता" },
  { id: "Security", icon: "key", en: "Security & Passkeys", hi: "सुरक्षा व पासकी" },
  { id: "Notifications", icon: "♧", en: "Notifications", hi: "सूचनाएँ" },
  { id: "Billing", icon: "₹", en: "Billing", hi: "बिलिंग" },
]);

export function getDefaultPageForRole(role) {
  return ROLE_DEFAULT_PAGE[role] || "Overview";
}

export function isPageAllowedForRole(role, page) {
  const allowed = ALLOWED_PAGES_BY_ROLE[role];
  return Array.isArray(allowed) && allowed.includes(page);
}

export function getSafePageForRole(role, page) {
  if (isPageAllowedForRole(role, page)) return page;
  return getDefaultPageForRole(role);
}

export function getNavigationForRole(role) {
  const allowed = ALLOWED_PAGES_BY_ROLE[role];
  if (!Array.isArray(allowed)) return [];
  const byId = new Map(NAVIGATION_CATALOG.map((item) => [item.id, item]));
  return allowed.map((id) => byId.get(id)).filter(Boolean);
}

const PRESERVED_AUTH_PATHS = new Set(["/reset-password", "/setup/administrator"]);

/**
 * Strips stale marketing hashes (such as #clinics, #care, #safety) while preserving
 * auth recovery/bootstrap routes and query strings.
 */
export function buildCleanWorkspaceUrl(pathname = "/", search = "", hash = "") {
  const safePath = typeof pathname === "string" && pathname.startsWith("/") ? pathname : "/";
  const safeSearch = typeof search === "string" ? search : "";
  if (PRESERVED_AUTH_PATHS.has(safePath)) {
    return `${safePath}${safeSearch}`;
  }
  return hash ? `${safePath}${safeSearch}` : `${safePath}${safeSearch}`;
}

export function clearStaleUrlHash(win = typeof window !== "undefined" ? window : null) {
  if (!win?.location || !win?.history?.replaceState) return;
  const { pathname, search, hash } = win.location;
  if (!hash) return;
  const nextUrl = buildCleanWorkspaceUrl(pathname, search, hash);
  win.history.replaceState({}, "", nextUrl);
}

/**
 * Allows only explicit http/https URLs for external anchors to prevent javascript:/data: XSS.
 */
export function safeHttpUrl(value) {
  const raw = String(value || "").trim();
  if (!raw) return null;
  try {
    const parsed = new URL(raw);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Extracts a safe basename-only download filename without control characters or path separators.
 */
export function safeDownloadName(rawName, fallback = "download.pdf") {
  const cleaned = String(rawName || "")
    .replace(/[\r\n\0/\\"]/g, "_")
    .trim();
  return cleaned || fallback;
}
