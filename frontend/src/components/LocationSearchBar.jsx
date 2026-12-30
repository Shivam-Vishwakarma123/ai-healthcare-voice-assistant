import { useEffect, useState } from "react";
import { apiRequest } from "../services/api";

// Reusable country-aware PIN/Postal Code + ephemeral Browser GPS + Radius bar.
// Never persists raw patient GPS coordinates; only keeps (lat, lng) in memory for the current search.
export default function LocationSearchBar({
  value,
  onChange,
  language = "en",
  compact = false,
}) {
  const hi = language === "hi";
  const [countries, setCountries] = useState([]);
  const [gpsStatus, setGpsStatus] = useState("");
  const [gpsBusy, setGpsBusy] = useState(false);

  useEffect(() => {
    let active = true;
    apiRequest("/meta/countries", "")
      .then((res) => {
        if (active && Array.isArray(res?.countries)) setCountries(res.countries);
      })
      .catch(() => {
        // Silent fallback to India defaults
      });
    return () => { active = false; };
  }, []);

  const currentCode = (value?.country_code || "IN").toUpperCase();
  const profile = countries.find((c) => c.country_code === currentCode) || {
    country_code: "IN",
    name: "India",
    postal_label_en: "PIN Code",
    postal_label_hi: "पिन कोड",
    postal_required: true,
    numeric_postal_only: true,
    postal_placeholder: "e.g. 490001",
  };

  function handleUseLocation() {
    if (!navigator?.geolocation) {
      setGpsStatus(hi ? "ब्राउज़र लोकेशन उपलब्ध नहीं है।" : "Browser location is unavailable on this device.");
      return;
    }
    setGpsBusy(true);
    setGpsStatus("");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGpsBusy(false);
        const lat = Number(pos.coords.latitude.toFixed(5));
        const lng = Number(pos.coords.longitude.toFixed(5));
        onChange({ ...value, lat, lng });
        setGpsStatus(hi ? "वर्तमान स्थान जोड़ा गया (सहेजा नहीं जाएगा)।" : "Location added for this search only (not saved).");
      },
      () => {
        setGpsBusy(false);
        setGpsStatus(hi ? "स्थान अनुमति नहीं मिली — पिन कोड दर्ज करें।" : "Location permission denied — enter a PIN/postal code.");
      },
      { timeout: 8000, maximumAge: 60000 },
    );
  }

  function clearGps() {
    onChange({ ...value, lat: null, lng: null });
    setGpsStatus("");
  }

  return (
    <div
      className="cv-location-bar"
      style={{
        display: "flex",
        flexWrap: "wrap",
        gap: compact ? "0.5rem" : "0.65rem",
        alignItems: "flex-end",
        padding: compact ? "0.65rem" : "0.85rem",
        borderRadius: "12px",
        border: "1px solid var(--cv-border)",
        background: "var(--cv-surface-soft)",
        color: "var(--cv-text-primary)",
        marginBottom: "0.85rem",
      }}
    >
      {countries.length > 1 && (
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", minWidth: "110px" }}>
          <span style={{ fontSize: "0.75rem", fontWeight: 600, color: "var(--cv-text-muted)" }}>
            {hi ? "देश" : "Country"}
          </span>
          <select
            value={currentCode}
            onChange={(e) => onChange({ ...value, country_code: e.target.value, postal_code: "", lat: null, lng: null })}
            style={{ padding: "0.45rem 0.6rem", borderRadius: "8px", border: "1px solid var(--cv-border-control)", background: "var(--cv-surface)", color: "var(--cv-text-primary)" }}
          >
            {countries.map((c) => (
              <option key={c.country_code} value={c.country_code}>
                {hi ? c.name_hi : c.name}
              </option>
            ))}
          </select>
        </label>
      )}

      {profile.postal_required !== false && (
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", flex: "1 1 150px", maxWidth: "220px" }}>
          <span style={{ fontSize: "0.75rem", fontWeight: 600, color: "var(--cv-text-muted)" }}>
            {hi ? profile.postal_label_hi : profile.postal_label_en}
          </span>
          <input
            type="text"
            inputMode={profile.numeric_postal_only ? "numeric" : "text"}
            value={value?.postal_code || ""}
            maxLength={20}
            placeholder={profile.postal_placeholder || (hi ? "जैसे 490001" : "e.g. 490001")}
            onChange={(e) => onChange({ ...value, postal_code: e.target.value })}
            aria-label={hi ? profile.postal_label_hi : profile.postal_label_en}
            style={{ padding: "0.45rem 0.65rem", borderRadius: "8px", border: "1px solid var(--cv-border-control)", background: "var(--cv-surface)", color: "var(--cv-text-primary)" }}
          />
        </label>
      )}

      <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", minWidth: "110px" }}>
        <span style={{ fontSize: "0.75rem", fontWeight: 600, color: "var(--cv-text-muted)" }}>
          {hi ? "दूरी (किमी)" : "Radius"}
        </span>
        <select
          value={String(value?.radius_km || 25)}
          onChange={(e) => onChange({ ...value, radius_km: Number(e.target.value) })}
          aria-label={hi ? "दूरी सीमा" : "Search radius"}
          style={{ padding: "0.45rem 0.6rem", borderRadius: "8px", border: "1px solid var(--cv-border-control)", background: "var(--cv-surface)", color: "var(--cv-text-primary)" }}
        >
          <option value="5">5 km</option>
          <option value="10">10 km</option>
          <option value="25">25 km</option>
          <option value="50">50 km</option>
          <option value="500">{hi ? "कोई भी" : "Any"}</option>
        </select>
      </label>

      <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap", alignItems: "center" }}>
        <button
          type="button"
          className="cv-button cv-button-secondary"
          onClick={handleUseLocation}
          disabled={gpsBusy}
          style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", padding: "0.45rem 0.75rem", fontSize: "0.82rem" }}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <circle cx="12" cy="12" r="3" />
            <path d="M12 2v3M12 19v3M2 12h3M19 12h3" />
            <circle cx="12" cy="12" r="7" />
          </svg>
          {gpsBusy ? (hi ? "खोजा जा रहा…" : "Locating…") : (hi ? "मेरा स्थान उपयोग करें" : "Use My Location")}
        </button>
        {value?.lat != null && value?.lng != null && (
          <button
            type="button"
            className="cv-button cv-button-quiet"
            onClick={clearGps}
            style={{ fontSize: "0.78rem", padding: "0.35rem 0.6rem" }}
          >
            {hi ? "GPS हटाएं" : "Clear GPS"}
          </button>
        )}
      </div>

      {gpsStatus && (
        <div style={{ width: "100%", fontSize: "0.75rem", color: "var(--cv-text-muted)" }} role="status">
          {gpsStatus}
        </div>
      )}
    </div>
  );
}
