import { useState } from "react";
import { apiRequest } from "../services/api";
import { useToast } from "./ToastProvider";

// Hospital Admin Geolocation, Global Postal/PIN, DIGIPIN, Timezone, Currency & Emergency Capability Editor.
export default function HospitalGeoEditor({ hospital, token, language = "en", onUpdated }) {
  const hi = language === "hi";
  const toast = useToast();
  const [form, setForm] = useState({
    country_code: hospital?.country_code || "IN",
    postal_code: hospital?.postal_code || "",
    digital_address_code: hospital?.digital_address_code || "",
    latitude: hospital?.latitude != null ? String(hospital.latitude) : "",
    longitude: hospital?.longitude != null ? String(hospital.longitude) : "",
    timezone: hospital?.timezone || "Asia/Kolkata",
    currency_code: hospital?.currency_code || "INR",
    is_emergency_capable: Boolean(hospital?.is_emergency_capable),
  });
  const [saving, setSaving] = useState(false);
  const [filling, setFilling] = useState(false);

  async function fillFromCentroid() {
    if (!form.postal_code.trim()) return;
    setFilling(true);
    try {
      const res = await apiRequest(
        `/meta/postal-lookup?country_code=${encodeURIComponent(form.country_code)}&postal_code=${encodeURIComponent(form.postal_code.trim())}`,
        token,
      );
      if (res?.found) {
        setForm((prev) => ({
          ...prev,
          latitude: String(res.latitude),
          longitude: String(res.longitude),
        }));
        toast(hi ? "पोस्टल सेंट्रोइड से निर्देशांक भरे गए।" : `Filled coordinates from centroid (${res.place_name}).`, "success", { language });
      } else {
        toast(res?.message || (hi ? "सेंट्रोइड नहीं मिला।" : "No postal centroid loaded for that code."), "warning", { language });
      }
    } catch (err) {
      toast(err?.message || "Lookup failed.", "error", { language });
    } finally {
      setFilling(false);
    }
  }

  async function handleSave(e) {
    e.preventDefault();
    if (!hospital?.id) return;
    setSaving(true);
    try {
      const updated = await apiRequest(`/providers/hospitals/${hospital.id}`, token, {
        method: "PATCH",
        body: JSON.stringify({
          country_code: form.country_code.trim().toUpperCase(),
          postal_code: form.postal_code.trim() || null,
          digital_address_code: form.digital_address_code.trim() || null,
          latitude: form.latitude !== "" ? Number(form.latitude) : null,
          longitude: form.longitude !== "" ? Number(form.longitude) : null,
          geocode_source: form.latitude !== "" && form.longitude !== "" ? "manual" : null,
          timezone: form.timezone.trim(),
          currency_code: form.currency_code.trim().toUpperCase(),
          is_emergency_capable: form.is_emergency_capable,
        }),
      });
      toast(hi ? "अस्पताल स्थान विवरण सहेजा गया।" : "Hospital geolocation settings saved.", "success", { language });
      onUpdated?.(updated);
    } catch (err) {
      toast(err?.message || "Could not save geolocation settings.", "error", { language });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSave} className="cv-card" style={{ display: "grid", gap: "0.75rem", marginTop: "1rem" }}>
      <h3 style={{ margin: 0 }}>{hi ? "अस्पताल जियोलोकेशन व पिन कोड सेटिंग्स" : "Hospital Geolocation, PIN / Postal & Timezone"}</h3>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: "0.65rem" }}>
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.8rem" }}>
          <span>Country</span>
          <select value={form.country_code} onChange={(e) => setForm({ ...form, country_code: e.target.value })}>
            <option value="IN">India (IN)</option>
            <option value="US">United States (US)</option>
            <option value="GB">United Kingdom (GB)</option>
            <option value="AE">UAE (AE)</option>
            <option value="DE">Germany (DE)</option>
            <option value="AU">Australia (AU)</option>
          </select>
        </label>
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.8rem" }}>
          <span>{form.country_code === "IN" ? "PIN Code" : "Postal Code"}</span>
          <input type="text" value={form.postal_code} onChange={(e) => setForm({ ...form, postal_code: e.target.value })} placeholder="490001" />
        </label>
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.8rem" }}>
          <span>{form.country_code === "IN" ? "DIGIPIN (Optional)" : "Digital Address Code"}</span>
          <input type="text" value={form.digital_address_code} onChange={(e) => setForm({ ...form, digital_address_code: e.target.value })} placeholder="10-char grid code" />
        </label>
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.8rem" }}>
          <span>Latitude</span>
          <input type="number" step="any" value={form.latitude} onChange={(e) => setForm({ ...form, latitude: e.target.value })} />
        </label>
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.8rem" }}>
          <span>Longitude</span>
          <input type="number" step="any" value={form.longitude} onChange={(e) => setForm({ ...form, longitude: e.target.value })} />
        </label>
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.8rem" }}>
          <span>IANA Timezone</span>
          <input type="text" value={form.timezone} onChange={(e) => setForm({ ...form, timezone: e.target.value })} placeholder="Asia/Kolkata" />
        </label>
        <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.8rem" }}>
          <span>Currency (ISO 4217)</span>
          <input type="text" maxLength={3} value={form.currency_code} onChange={(e) => setForm({ ...form, currency_code: e.target.value.toUpperCase() })} />
        </label>
      </div>
      <label style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontSize: "0.85rem" }}>
        <input
          type="checkbox"
          checked={form.is_emergency_capable}
          onChange={(e) => setForm({ ...form, is_emergency_capable: e.target.checked })}
        />
        <span>{hi ? "आपातकालीन सेवा उपलब्ध (24x7 इमरजेंसी)" : "24x7 Emergency-Capable Facility"}</span>
      </label>
      <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
        <button type="button" className="cv-btn cv-btn-secondary" disabled={filling} onClick={fillFromCentroid}>
          {filling ? "Looking up…" : (hi ? "पोस्टल सेंट्रोइड से निर्देशांक भरें" : "Auto-Fill from Postal Centroid")}
        </button>
        <button type="submit" className="cv-btn cv-btn-primary" disabled={saving}>
          {saving ? "Saving…" : (hi ? "स्थान सहेजें" : "Save Geolocation")}
        </button>
      </div>
    </form>
  );
}
