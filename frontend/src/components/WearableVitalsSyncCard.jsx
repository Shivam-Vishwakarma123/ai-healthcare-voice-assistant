import { useRef, useState } from "react";
import { apiRequest } from "../services/api";
import CareIcon from "./CareIcons";
import { InlineSpinner } from "./Loaders";
import { useToast } from "./ToastProvider";

function parseUploadedVitalsJson(raw) {
  if (!raw || typeof raw !== "object") {
    throw new Error("Invalid JSON format. Upload a CareVoice, Apple Health, or Health Connect JSON export.");
  }
  if (Array.isArray(raw.readings) || Array.isArray(raw.apple_health_samples) || Array.isArray(raw.health_connect_samples)) {
    return {
      readings: Array.isArray(raw.readings) ? raw.readings.slice(0, 50) : [],
      apple_health_samples: Array.isArray(raw.apple_health_samples) ? raw.apple_health_samples.slice(0, 50) : [],
      health_connect_samples: Array.isArray(raw.health_connect_samples) ? raw.health_connect_samples.slice(0, 50) : [],
    };
  }
  if (Array.isArray(raw)) {
    const first = raw[0] || {};
    if (first.recordType) return { health_connect_samples: raw.slice(0, 50) };
    if (first.type && first.startDate) return { apple_health_samples: raw.slice(0, 50) };
    return { readings: raw.slice(0, 50) };
  }
  if (Array.isArray(raw.samples)) {
    const first = raw.samples[0] || {};
    if (first.recordType) return { health_connect_samples: raw.samples.slice(0, 50) };
    if (first.type && first.startDate) return { apple_health_samples: raw.samples.slice(0, 50) };
    return { readings: raw.samples.slice(0, 50) };
  }
  throw new Error("Unrecognized vitals JSON structure.");
}

export function sourceBadgeMeta(source, hi = false) {
  switch (String(source || "manual").toLowerCase()) {
    case "apple_health":
      return { label: hi ? "Apple Health" : "Apple Health", cls: "cv-badge-info" };
    case "google_health_connect":
      return { label: hi ? "Health Connect" : "Health Connect", cls: "cv-badge-routine" };
    case "wearable_api":
      return { label: hi ? "वियरेबल" : "Wearable", cls: "cv-badge-info" };
    case "clinical_encounter":
      return { label: hi ? "क्लिनिक" : "Clinic", cls: "cv-badge-neutral" };
    default:
      return { label: hi ? "मैनुअल" : "Manual", cls: "cv-badge-neutral" };
  }
}

// Connected Devices & Wearable Sync card inside Health Records -> Vitals tab.
export default function WearableVitalsSyncCard({ token, language = "en", overview, onSynced }) {
  const hi = language === "hi";
  const toast = useToast();
  const fileRef = useRef(null);

  const [syncing, setSyncing] = useState(false);
  const [escalating, setEscalating] = useState(false);
  const [escalated, setEscalated] = useState(false);
  const [syncResult, setSyncResult] = useState(null);
  const [syncError, setSyncError] = useState("");

  async function runSync(payload) {
    if (!token || syncing) return;
    setSyncing(true);
    setSyncError("");
    setEscalated(false);
    try {
      const result = await apiRequest("/records/vitals/sync", token, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setSyncResult(result);
      const summaryMsg = hi
        ? `सिंक पूरा: ${result.inserted_count} नए मान जोड़े गए, ${result.skipped_duplicates_count} डुप्लिकेट छोड़े गए।`
        : `Sync complete: ${result.inserted_count} inserted, ${result.skipped_duplicates_count} duplicate${result.skipped_duplicates_count === 1 ? "" : "s"} skipped.`;
      toast(
        result.anomalies?.length
          ? `${summaryMsg} (${result.anomalies.length} ${hi ? "चेतावनी" : "flagged"})`
          : summaryMsg,
        result.anomalies?.length ? "warning" : "success",
        { language },
      );
      await onSynced?.();
    } catch (err) {
      const msg = err?.message || (hi ? "वियरेबल सिंक विफल रहा।" : "Wearable vitals sync failed.");
      setSyncError(msg);
      toast(msg, "error", { language });
    } finally {
      setSyncing(false);
    }
  }

  async function handleFileChange(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    event.target.value = "";
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const payload = parseUploadedVitalsJson(parsed);
      await runSync(payload);
    } catch (err) {
      setSyncError(err?.message || (hi ? "अमान्य JSON फ़ाइल।" : "Could not parse uploaded JSON file."));
    }
  }

  function simulateSync(kind) {
    const dayKey = new Date().toISOString().slice(0, 13); // hourly deterministic ID demonstrates idempotent dedup
    if (kind === "anomaly") {
      runSync({
        readings: [
          {
            recorded_at: `${dayKey}:05:00Z`,
            spo2: 89,
            heart_rate: 138,
            systolic_bp: 184,
            diastolic_bp: 112,
            blood_glucose: 312,
            source: "apple_health",
            device_name: "Demo Watch Series 9",
            external_reading_id: `demo-anomaly-${dayKey}`,
            notes: "Simulated wearable anomaly test reading (synthetic demo).",
          },
        ],
      });
    } else {
      runSync({
        readings: [
          {
            recorded_at: `${dayKey}:00:00Z`,
            spo2: 98,
            heart_rate: 72,
            systolic_bp: 118,
            diastolic_bp: 76,
            blood_glucose: 96,
            source: "google_health_connect",
            device_name: "Demo Health Band",
            external_reading_id: `demo-normal-${dayKey}`,
            notes: "Simulated routine wearable sync (synthetic demo).",
          },
        ],
      });
    }
  }

  async function handleNotifyClinicStaff() {
    if (!token || escalating || escalated) return;
    setEscalating(true);
    try {
      const linkedAppt = overview?.upcoming_appointments?.[0] || overview?.past_appointments?.[0] || null;
      const topAnomaly = syncResult?.anomalies?.[0];
      const summary = topAnomaly
        ? `Wearable vitals threshold alert (${topAnomaly.source}): ${topAnomaly.reason}. Requesting prompt clinic callback review.`
        : "Flagged wearable vital reading detected. Requesting prompt clinic callback review.";
      await apiRequest("/escalations", token, {
        method: "POST",
        body: JSON.stringify({
          ...(linkedAppt?.id ? { appointment_id: linkedAppt.id } : {}),
          source: "wearable_vitals",
          reason: "vitals_anomaly",
          urgency: "urgent",
          summary: summary.slice(0, 950),
        }),
      });
      setEscalated(true);
      toast(
        hi
          ? "क्लिनिक स्टाफ को कॉलबैक समीक्षा के लिए सूचित कर दिया गया है।"
          : "Clinic staff notified for prompt callback review.",
        "success",
        { language },
      );
    } catch (err) {
      toast(
        err?.message || (hi ? "क्लिनिक स्टाफ को सूचित नहीं किया जा सका।" : "Could not notify clinic staff."),
        "error",
        { language },
      );
    } finally {
      setEscalating(false);
    }
  }

  const recentFlagged = (overview?.recent_vitals || []).filter((v) => v.anomaly_flagged === true);
  const showBanner = Boolean(syncResult?.anomalies?.length);

  return (
    <section className="record-card cv-wearable-card" aria-labelledby="wearable-sync-heading">
      <div className="cv-wearable-head">
        <div className="cv-wearable-head-left">
          <span className="cv-wearable-icon" aria-hidden="true">
            <CareIcon name="watch" size={18} />
          </span>
          <div>
            <h4 id="wearable-sync-heading">
              {hi ? "कनेक्टेड डिवाइस व वियरेबल सिंक" : "Connected Devices & Wearable Sync"}
            </h4>
            <p className="cv-subtle">
              {hi
                ? "Apple Health या Google Health Connect JSON निर्यात अपलोड करें। डुप्लिकेट रीडिंग स्वतः छोड़ दी जाती हैं।"
                : "Upload Apple Health or Google Health Connect JSON exports (1–50 readings). Duplicate readings are skipped idempotently."}
            </p>
          </div>
        </div>
        {recentFlagged.length > 0 && (
          <span className="cv-badge cv-badge-danger">
            <CareIcon name="alert" size={12} />
            <span>{recentFlagged.length} {hi ? "फ़्लैग किए गए मान" : "Flagged"}</span>
          </span>
        )}
      </div>

      <div className="cv-wearable-actions">
        <input
          ref={fileRef}
          type="file"
          accept=".json,application/json"
          className="cv-sr-only"
          aria-label={hi ? "वियरेबल JSON फ़ाइल अपलोड करें" : "Upload wearable vitals JSON file"}
          onChange={handleFileChange}
        />
        <button
          type="button"
          className="cv-button cv-button-primary"
          disabled={syncing}
          onClick={() => fileRef.current?.click()}
        >
          {syncing ? <InlineSpinner size={14} /> : <CareIcon name="upload" size={14} />}
          <span>{hi ? "JSON निर्यात अपलोड करें" : "Upload JSON Export"}</span>
        </button>

        <button
          type="button"
          className="cv-button cv-button-secondary"
          disabled={syncing}
          onClick={() => simulateSync("normal")}
        >
          <CareIcon name="watch" size={14} />
          <span>{hi ? "सिमुलेट वियरेबल सिंक (सामान्य)" : "Simulate Wearable Sync"}</span>
        </button>

        <button
          type="button"
          className="cv-button cv-button-danger"
          disabled={syncing}
          onClick={() => simulateSync("anomaly")}
        >
          <CareIcon name="alert" size={14} />
          <span>{hi ? "चेतावनी परीक्षण (डेमो)" : "Simulate Anomaly Test"}</span>
        </button>
      </div>

      {syncError && (
        <div className="cv-alert cv-alert-danger" role="alert">
          <CareIcon name="alert" size={16} />
          <span>{syncError}</span>
        </div>
      )}

      {syncResult && !showBanner && (
        <div className="cv-alert cv-alert-success" role="status">
          <CareIcon name="check" size={16} />
          <span>
            {hi
              ? `सिंक सफल: ${syncResult.inserted_count} जोड़े गए · ${syncResult.skipped_duplicates_count} डुप्लिकेट छोड़े गए · कोई असामान्य मान नहीं मिला।`
              : `Sync complete: ${syncResult.inserted_count} inserted · ${syncResult.skipped_duplicates_count} duplicate${syncResult.skipped_duplicates_count === 1 ? "" : "s"} skipped · no threshold alerts detected.`}
          </span>
        </div>
      )}

      {showBanner && (
        <div className="cv-alert cv-alert-danger cv-wearable-anomaly-banner" role="alert">
          <div className="cv-wearable-anomaly-copy">
            <strong>
              <CareIcon name="alert" size={15} />{" "}
              {hi ? "महत्वपूर्ण वियरेबल वाइटल चेतावनी (आपातकाल: 112 / 108)" : "Urgent Wearable Vital Alert (Emergency: 112 / 108)"}
            </strong>
            <p>{hi ? syncResult.urgent_guidance_banner_hi : syncResult.urgent_guidance_banner}</p>
            <ul>
              {syncResult.anomalies.map((a) => (
                <li key={a.vital_id}>
                  <b>{sourceBadgeMeta(a.source, hi).label}:</b> {a.reason}
                </li>
              ))}
            </ul>
          </div>
          <div className="cv-wearable-anomaly-cta">
            <a className="cv-button cv-button-danger" href="tel:112">
              <CareIcon name="phone" size={14} />
              <span>{hi ? "112 कॉल करें" : "Call 112"}</span>
            </a>
            <button
              type="button"
              className="cv-button cv-button-secondary"
              disabled={escalating || escalated}
              onClick={handleNotifyClinicStaff}
            >
              {escalating ? <InlineSpinner size={13} /> : <CareIcon name={escalated ? "check" : "headset"} size={14} />}
              <span>
                {escalated
                  ? (hi ? "क्लिनिक स्टाफ को सूचित किया गया" : "Clinic Staff Notified")
                  : (hi ? "क्लिनिक स्टाफ को सूचित करें" : "Notify Clinic Staff")}
              </span>
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
