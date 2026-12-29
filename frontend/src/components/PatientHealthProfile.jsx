import { useCallback, useEffect, useMemo, useState } from "react";
import { apiRequest } from "../services/api";
import { useToast } from "./ToastProvider";
import CareIcon from "./CareIcons";
import Modal from "./Modal";
import { InlineSpinner } from "./Loaders";

const API_BASE = (import.meta.env?.VITE_API_BASE_URL || "http://localhost:8000/api/v1").replace(/\/+$/, "");

const BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown"];
const CONDITION_SUGGESTIONS = [
  { value: "Hypertension", en: "Hypertension", hi: "उच्च रक्तचाप" },
  { value: "Type 2 diabetes", en: "Type 2 diabetes", hi: "मधुमेह (टाइप 2)" },
  { value: "Asthma", en: "Asthma", hi: "दमा (अस्थमा)" },
  { value: "Hypothyroidism", en: "Hypothyroidism", hi: "थायराइड" },
  { value: "Migraine", en: "Migraine", hi: "माइग्रेन" },
  { value: "Anemia", en: "Anemia", hi: "एनीमिया" },
];
const RELATIONS = [
  { value: "Spouse", en: "Spouse / Partner", hi: "जीवनसाथी" },
  { value: "Parent", en: "Parent", hi: "माता-पिता" },
  { value: "Sibling", en: "Sibling", hi: "भाई / बहन" },
  { value: "Adult child", en: "Adult child", hi: "पुत्र / पुत्री" },
  { value: "Friend", en: "Friend", hi: "मित्र" },
  { value: "Caregiver", en: "Caregiver", hi: "देखभालकर्ता" },
  { value: "Other", en: "Other", hi: "अन्य" },
];

const MISSING_FIELD_LABELS = {
  full_name: { en: "Full name", hi: "पूरा नाम" },
  age: { en: "Age", hi: "आयु" },
  gender: { en: "Gender", hi: "लिंग" },
  blood_group: { en: "Blood group", hi: "रक्त समूह" },
  height_cm: { en: "Height", hi: "लंबाई" },
  weight_kg: { en: "Weight", hi: "वज़न" },
  emergency_contact_name: { en: "Emergency contact name", hi: "आपातकालीन संपर्क नाम" },
  emergency_contact_phone: { en: "Emergency contact phone", hi: "आपातकालीन संपर्क फ़ोन" },
  preferred_language: { en: "Preferred language", hi: "पसंदीदा भाषा" },
  preferred_consultation_mode: { en: "Consultation mode", hi: "परामर्श प्रकार" },
};

function getInitials(name) {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "CV";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

function computeClientBmi(heightRaw, weightRaw) {
  const h = Number(heightRaw);
  const w = Number(weightRaw);
  if (!Number.isFinite(h) || !Number.isFinite(w) || h < 30 || h > 260 || w < 1 || w > 350) {
    return null;
  }
  const hm = h / 100;
  const bmi = Math.round((w / (hm * hm)) * 10) / 10;
  let category = "healthy_range";
  if (bmi < 18.5) category = "underweight";
  else if (bmi < 25) category = "healthy_range";
  else if (bmi < 30) category = "overweight";
  else category = "obesity_range";
  return { bmi, category };
}

function bmiLabel(category, hi) {
  switch (category) {
    case "underweight":
      return hi ? "कम वज़न संदर्भ" : "Underweight reference";
    case "healthy_range":
      return hi ? "स्वस्थ संदर्भ सीमा" : "Healthy reference range";
    case "overweight":
      return hi ? "अधिक वज़न संदर्भ" : "Overweight reference";
    case "obesity_range":
      return hi ? "उच्च BMI संदर्भ" : "Elevated BMI reference";
    default:
      return "";
  }
}

function genderLabel(gender, hi) {
  switch (gender) {
    case "female": return hi ? "महिला" : "Female";
    case "male": return hi ? "पुरुष" : "Male";
    case "other": return hi ? "अन्य" : "Other";
    default: return hi ? "उल्लेख नहीं" : "Not specified";
  }
}

function severityLabel(severity, hi) {
  const s = String(severity || "mild").toLowerCase();
  if (!hi) return s.replace("_", " ");
  if (s === "life_threatening") return "अति गंभीर";
  if (s === "severe") return "गंभीर";
  if (s === "moderate") return "मध्यम";
  return "हल्की";
}

function severityBadgeClass(severity) {
  const s = String(severity || "").toLowerCase();
  if (s === "life_threatening" || s === "severe") return "severe";
  if (s === "moderate") return "moderate";
  return "mild";
}

function formatShortDate(iso, hi) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleDateString(hi ? "hi-IN" : "en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  } catch {
    return String(iso);
  }
}

// Interactive tag/chip input for patient-reported chronic conditions and medications.
function ChipListInput({
  id,
  label,
  hint,
  items,
  onChange,
  placeholder,
  suggestions = [],
  hi = false,
  tone = "neutral",
}) {
  const [entry, setEntry] = useState("");
  const safeItems = Array.isArray(items) ? items : [];

  function addItem(raw) {
    const clean = String(raw || "").replace(/\s+/g, " ").trim();
    if (!clean) return;
    if (safeItems.some((item) => item.toLowerCase() === clean.toLowerCase())) {
      setEntry("");
      return;
    }
    if (safeItems.length >= 30) return;
    onChange([...safeItems, clean.slice(0, 80)]);
    setEntry("");
  }

  function removeItem(target) {
    onChange(safeItems.filter((item) => item !== target));
  }

  function onKeyDown(event) {
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault();
      addItem(entry);
    }
  }

  const remainingSuggestions = suggestions.filter((sug) => {
    const val = typeof sug === "string" ? sug : sug.value;
    return !safeItems.some((item) => item.toLowerCase() === val.toLowerCase());
  });

  return (
    <div className="cv-hp-chip-field">
      <div className="cv-hp-chip-label-row">
        <label htmlFor={id}>{label}</label>
        {hint && <span className={`cv-hp-origin-tag ${tone}`}>{hint}</span>}
      </div>

      <div className="cv-hp-chip-input-row">
        <input
          id={id}
          type="text"
          value={entry}
          maxLength={80}
          placeholder={placeholder}
          onChange={(e) => setEntry(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button
          type="button"
          className="cv-button cv-button-secondary cv-hp-chip-add-btn"
          onClick={() => addItem(entry)}
          disabled={!entry.trim()}
        >
          <CareIcon name="plus" size={14} />
          <span>{hi ? "जोड़ें" : "Add"}</span>
        </button>
      </div>

      {safeItems.length > 0 ? (
        <ul className="cv-hp-chip-list" aria-label={label}>
          {safeItems.map((item) => (
            <li key={item} className={`cv-hp-chip ${tone}`}>
              <span>{item}</span>
              <button
                type="button"
                className="cv-hp-chip-remove"
                aria-label={hi ? `${item} हटाएँ` : `Remove ${item}`}
                onClick={() => removeItem(item)}
              >
                <CareIcon name="x" size={12} />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="cv-hp-empty-inline">
          {hi ? "अभी कोई प्रविष्टि नहीं जोड़ी गई है।" : "None listed yet."}
        </p>
      )}

      {remainingSuggestions.length > 0 && (
        <div className="cv-hp-chip-suggestions" aria-label={hi ? "त्वरित सुझाव" : "Quick suggestions"}>
          {remainingSuggestions.slice(0, 5).map((sug) => {
            const val = typeof sug === "string" ? sug : sug.value;
            const labelText = typeof sug === "string" ? sug : (hi ? sug.hi : sug.en);
            return (
              <button
                key={val}
                type="button"
                className="cv-hp-suggestion-btn"
                onClick={() => addItem(val)}
              >
                + {labelText}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

// Complete, calm CareVoice Patient Health Profile dashboard synced live with Allergies & Vitals.
export default function PatientHealthProfile({
  profile,
  setProfile,
  patient,
  busy,
  onSave,
  onDelete,
  language = "en",
  token,
  user,
  onUserUpdated,
  onNavigate,
}) {
  const toast = useToast();
  const hi = language === "hi";

  const [allergies, setAllergies] = useState([]);
  const [latestVital, setLatestVital] = useState(null);
  const [recordsLoading, setRecordsLoading] = useState(true);
  const [recordsError, setRecordsError] = useState("");
  const [exportingPdf, setExportingPdf] = useState(false);

  // Notification SMS contact inline save
  const [notifPhone, setNotifPhone] = useState(user?.phone_number || "");
  const [notifBusy, setNotifBusy] = useState(false);

  // Inline quick-add allergy state (writes directly to existing /records/allergies)
  const [showAddAllergy, setShowAddAllergy] = useState(false);
  const [allergyBusy, setAllergyBusy] = useState(false);
  const [newAllergy, setNewAllergy] = useState({
    allergen_or_condition: "",
    category: "allergy",
    severity: "mild",
    reaction: "",
  });

  // Delete confirmation modal via ModalPortal
  const [deleteModalOpen, setDeleteModalOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    setNotifPhone(user?.phone_number || "");
  }, [user?.phone_number]);

  const loadLinkedRecords = useCallback(async () => {
    if (!token) {
      setRecordsLoading(false);
      return;
    }
    setRecordsLoading(true);
    setRecordsError("");
    try {
      const [algRes, vitRes] = await Promise.allSettled([
        apiRequest("/records/allergies", token),
        apiRequest("/records/vitals?limit=1", token),
      ]);
      if (algRes.status === "fulfilled" && Array.isArray(algRes.value)) {
        setAllergies(algRes.value);
      } else {
        setAllergies([]);
      }
      if (vitRes.status === "fulfilled" && Array.isArray(vitRes.value)) {
        setLatestVital(vitRes.value[0] || null);
      } else {
        setLatestVital(null);
      }
      if (algRes.status === "rejected" && vitRes.status === "rejected") {
        setRecordsError(hi ? "लाइव रिकॉर्ड अभी लोड नहीं हो सके।" : "Live records could not be loaded right now.");
      }
    } finally {
      setRecordsLoading(false);
    }
  }, [token, hi]);

  useEffect(() => {
    loadLinkedRecords();
  }, [loadLinkedRecords]);

  const update = (key, value) => setProfile((prev) => ({ ...prev, [key]: value }));

  const liveBmi = useMemo(() => {
    const client = computeClientBmi(profile.height_cm, profile.weight_kg);
    if (client) return client;
    if (patient?.bmi) return { bmi: patient.bmi, category: patient.bmi_category };
    return null;
  }, [profile.height_cm, profile.weight_kg, patient?.bmi, patient?.bmi_category]);

  const completeness = useMemo(() => {
    const checks = [
      ["full_name", Boolean(String(profile.full_name || "").trim())],
      ["age", profile.age !== "" && profile.age !== null && profile.age !== undefined],
      ["gender", Boolean(profile.gender)],
      ["blood_group", Boolean(profile.blood_group)],
      ["height_cm", profile.height_cm !== "" && Number(profile.height_cm) >= 30],
      ["weight_kg", profile.weight_kg !== "" && Number(profile.weight_kg) >= 1],
      ["emergency_contact_name", Boolean(String(profile.emergency_contact_name || "").trim())],
      ["emergency_contact_phone", Boolean(String(profile.emergency_contact_phone || "").trim())],
      ["preferred_language", Boolean(profile.preferred_language || "en")],
      ["preferred_consultation_mode", Boolean(profile.preferred_consultation_mode || "any")],
    ];
    const missing = checks.filter(([, ok]) => !ok).map(([key]) => key);
    const percent = Math.round(((checks.length - missing.length) / checks.length) * 100);
    return { percent, missing };
  }, [profile]);

  const activeAllergyList = allergies.filter((a) => a.category !== "chronic_condition");
  const syncedChronicConditions = allergies.filter((a) => a.category === "chronic_condition");

  async function saveNotificationPhone() {
    setNotifBusy(true);
    try {
      const cleaned = notifPhone.trim();
      if (cleaned && !/^\+[1-9][0-9]{7,14}$/.test(cleaned)) {
        toast(
          hi ? "कृपया + सहित सही अंतरराष्ट्रीय नंबर दर्ज करें (उदा. +919876543210)।" : "Use international E.164 format starting with + (e.g. +919876543210).",
          "warning",
          { language }
        );
        return;
      }
      const updated = await apiRequest("/auth/me", token, {
        method: "PATCH",
        body: JSON.stringify({ phone_number: cleaned || null }),
      });
      onUserUpdated?.(updated);
      toast(hi ? "SMS सूचना संपर्क अपडेट हो गया।" : "SMS notification contact updated.", "success", { language });
    } catch (reason) {
      toast(reason?.message || (hi ? "संपर्क नंबर सेव नहीं हुआ।" : "Contact number could not be saved."), "error", { language });
    } finally {
      setNotifBusy(false);
    }
  }

  async function handleQuickAddAllergy(event) {
    event.preventDefault();
    const name = newAllergy.allergen_or_condition.trim();
    if (!name) return;
    setAllergyBusy(true);
    try {
      const created = await apiRequest("/records/allergies", token, {
        method: "POST",
        body: JSON.stringify({
          allergen_or_condition: name,
          category: newAllergy.category,
          severity: newAllergy.severity,
          reaction: newAllergy.reaction.trim() || null,
        }),
      });
      setAllergies((prev) => [created, ...prev]);
      setNewAllergy({ allergen_or_condition: "", category: "allergy", severity: "mild", reaction: "" });
      setShowAddAllergy(false);
      toast(hi ? "एलर्जी स्वास्थ्य रिकॉर्ड में जोड़ी गई।" : "Allergy added to your Health Records.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "एलर्जी सेव नहीं हो सकी।" : "Could not save allergy."), "error", { language });
    } finally {
      setAllergyBusy(false);
    }
  }

  async function exportHealthPassportPdf() {
    if (!token || exportingPdf) return;
    setExportingPdf(true);
    try {
      const resp = await fetch(`${API_BASE}/records/summary/pdf`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
      const blob = await resp.blob();
      const objUrl = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = `carevoice-health-passport-${new Date().toISOString().slice(0, 10)}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(objUrl);
      toast(hi ? "हेल्थ पासपोर्ट PDF डाउनलोड हो गया।" : "Health Passport PDF exported.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "PDF डाउनलोड विफल रहा।" : "Health Passport PDF could not be exported."), "error", { language });
    } finally {
      setExportingPdf(false);
    }
  }

  async function confirmDeleteProfile() {
    setDeleting(true);
    try {
      await onDelete?.();
      setDeleteModalOpen(false);
    } finally {
      setDeleting(false);
    }
  }

  const displayName = profile.full_name || user?.full_name || (hi ? "रोगी खाता" : "Patient account");
  const displayEmail = profile.email || user?.email || "";

  return (
    <div className="cv-hp-root">
      <div className="cv-page-title">
        <div>
          <span className="eyebrow">{hi ? "व्यक्तिगत स्वास्थ्य प्रोफ़ाइल" : "PATIENT HEALTH PROFILE"}</span>
          <h1>{hi ? "स्वास्थ्य प्रोफ़ाइल" : "Health profile"}</h1>
          <p>
            {hi
              ? "अपनी मुख्य स्वास्थ्य जानकारी, आपातकालीन संपर्क, एलर्जी, वाइटल्स और देखभाल प्राथमिकताएँ एक जगह प्रबंधित करें।"
              : "Manage your demographics, emergency contact, live-synced allergies, vitals snapshot, and care preferences in one place."}
          </p>
        </div>
      </div>

      {/* Top Profile Summary Strip */}
      <section className="cv-card cv-hp-summary" aria-label={hi ? "प्रोफ़ाइल सारांश" : "Health profile summary"}>
        <div className="cv-hp-summary-main">
          <div className="cv-hp-avatar" aria-hidden="true">{getInitials(displayName)}</div>
          <div className="cv-hp-identity">
            <div className="cv-hp-name-row">
              <h2>{displayName}</h2>
              {profile.blood_group ? (
                <span className="cv-hp-pill cv-hp-pill-blood" title={hi ? "रक्त समूह" : "Blood group"}>
                  {profile.blood_group}
                </span>
              ) : (
                <span className="cv-hp-pill cv-hp-pill-muted">
                  {hi ? "रक्त समूह जोड़ें" : "Add blood group"}
                </span>
              )}
              {liveBmi ? (
                <span className="cv-hp-pill cv-hp-pill-bmi" title={hi ? "गैर-निदानात्मक BMI संदर्भ" : "Non-diagnostic BMI reference"}>
                  BMI {liveBmi.bmi} · {bmiLabel(liveBmi.category, hi)}
                </span>
              ) : null}
            </div>
            <p className="cv-hp-meta">
              <span className="cv-hp-meta-email">{displayEmail}</span>
              <span>
                {profile.age !== "" && profile.age !== null && profile.age !== undefined
                  ? (hi ? `${profile.age} वर्ष` : `${profile.age} yrs`)
                  : (hi ? "आयु दर्ज नहीं" : "Age not set")}
              </span>
              <span>{genderLabel(profile.gender, hi)}</span>
            </p>
          </div>
        </div>

        <div className="cv-hp-completeness">
          <div className="cv-hp-completeness-head">
            <span>{hi ? "प्रोफ़ाइल पूर्णता" : "Profile completeness"}</span>
            <strong>{completeness.percent}%</strong>
          </div>
          <div
            className="cv-hp-progress-track"
            role="progressbar"
            aria-valuenow={completeness.percent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={hi ? "स्वास्थ्य प्रोफ़ाइल पूर्णता" : "Health profile completeness"}
          >
            <div className="cv-hp-progress-fill" style={{ width: `${completeness.percent}%` }} />
          </div>
          {completeness.missing.length > 0 ? (
            <small className="cv-hp-missing-hint">
              {hi ? "अनुशंसित:" : "Recommended:"}{" "}
              {completeness.missing
                .slice(0, 3)
                .map((k) => (hi ? MISSING_FIELD_LABELS[k]?.hi : MISSING_FIELD_LABELS[k]?.en) || k)
                .join(", ")}
              {completeness.missing.length > 3 ? ` +${completeness.missing.length - 3}` : ""}
            </small>
          ) : (
            <small className="cv-hp-missing-hint is-complete">
              {hi ? "सभी मुख्य स्वास्थ्य विवरण पूरे हैं।" : "All core health profile fields are complete."}
            </small>
          )}
        </div>

        <div className="cv-hp-quick-actions">
          <button
            type="button"
            className="cv-button cv-button-secondary cv-hp-quick-btn"
            onClick={() => onNavigate?.("Health records")}
          >
            <CareIcon name="history" size={14} />
            <span>{hi ? "स्वास्थ्य रिकॉर्ड" : "Health records"}</span>
          </button>
          <button
            type="button"
            className="cv-button cv-button-secondary cv-hp-quick-btn"
            onClick={() => onNavigate?.("Privacy")}
          >
            <CareIcon name="lock" size={14} />
            <span>{hi ? "DPDP गोपनीयता" : "DPDP Privacy"}</span>
          </button>
          <button
            type="button"
            className="cv-button cv-button-primary cv-hp-quick-btn"
            onClick={exportHealthPassportPdf}
            disabled={exportingPdf}
          >
            {exportingPdf ? <InlineSpinner /> : <CareIcon name="file" size={14} />}
            <span>{hi ? "हेल्थ पासपोर्ट PDF" : "Export Health Passport PDF"}</span>
          </button>
        </div>
      </section>

      <form className="cv-hp-grid" onSubmit={onSave}>
        {/* CARD 1: Personal & Demographics */}
        <section className="cv-card cv-hp-card" aria-labelledby="hp-demographics-title">
          <div className="cv-hp-card-head">
            <span className="cv-hp-card-icon" aria-hidden="true"><CareIcon name="user" size={17} /></span>
            <div>
              <h2 id="hp-demographics-title">{hi ? "व्यक्तिगत व शारीरिक विवरण" : "Personal & demographics"}</h2>
              <p className="cv-subtle">{hi ? "आपके खाते से जुड़ी मूल पहचान व शारीरिक संदर्भ मान।" : "Core identity linked to your sign-in account and baseline measurements."}</p>
            </div>
          </div>

          <div className="cv-hp-fields-2">
            <label className="cv-hp-field">
              <span>{hi ? "पूरा नाम *" : "Full name *"}</span>
              <input
                required
                minLength={2}
                maxLength={120}
                autoComplete="name"
                value={profile.full_name}
                onChange={(e) => update("full_name", e.target.value)}
              />
            </label>

            <label className="cv-hp-field">
              <span className="cv-hp-label-with-tag">
                {hi ? "ईमेल पता" : "Email address"}
                <small className="cv-hp-inline-badge">{hi ? "लिंक्ड खाता" : "Linked account"}</small>
              </span>
              <input
                type="email"
                readOnly
                aria-readonly="true"
                className="cv-hp-readonly"
                value={displayEmail}
              />
            </label>
          </div>

          <div className="cv-hp-fields-3">
            <label className="cv-hp-field">
              <span>{hi ? "आयु *" : "Age *"}</span>
              <input
                type="number"
                required
                min="0"
                max="120"
                inputMode="numeric"
                value={profile.age}
                onChange={(e) => update("age", e.target.value)}
              />
            </label>

            <label className="cv-hp-field">
              <span>{hi ? "लिंग" : "Gender"}</span>
              <select value={profile.gender} onChange={(e) => update("gender", e.target.value)}>
                <option value="prefer_not_to_say">{hi ? "बताना नहीं चाहते" : "Prefer not to say"}</option>
                <option value="female">{hi ? "महिला" : "Female"}</option>
                <option value="male">{hi ? "पुरुष" : "Male"}</option>
                <option value="other">{hi ? "अन्य" : "Other"}</option>
              </select>
            </label>

            <label className="cv-hp-field">
              <span>{hi ? "रक्त समूह" : "Blood group"}</span>
              <select value={profile.blood_group || ""} onChange={(e) => update("blood_group", e.target.value)}>
                <option value="">{hi ? "चयनित नहीं" : "Not recorded"}</option>
                {BLOOD_GROUPS.map((bg) => (
                  <option key={bg} value={bg}>{bg}</option>
                ))}
              </select>
            </label>
          </div>

          <div className="cv-hp-fields-3">
            <label className="cv-hp-field">
              <span>{hi ? "लंबाई (सेमी)" : "Height (cm)"}</span>
              <input
                type="number"
                min="30"
                max="260"
                step="0.1"
                inputMode="decimal"
                placeholder="e.g. 168"
                value={profile.height_cm ?? ""}
                onChange={(e) => update("height_cm", e.target.value)}
              />
            </label>

            <label className="cv-hp-field">
              <span>{hi ? "वज़न (किग्रा)" : "Weight (kg)"}</span>
              <input
                type="number"
                min="1"
                max="350"
                step="0.1"
                inputMode="decimal"
                placeholder="e.g. 64"
                value={profile.weight_kg ?? ""}
                onChange={(e) => update("weight_kg", e.target.value)}
              />
            </label>

            <div className="cv-hp-bmi-box" aria-live="polite">
              <span className="cv-hp-bmi-label">{hi ? "BMI (स्वचालित)" : "BMI (auto)"}</span>
              {liveBmi ? (
                <>
                  <strong>{liveBmi.bmi} kg/m²</strong>
                  <small>{bmiLabel(liveBmi.category, hi)}</small>
                </>
              ) : (
                <small className="cv-hp-empty-inline">
                  {hi ? "लंबाई व वज़न भरें" : "Add height & weight"}
                </small>
              )}
            </div>
          </div>

          <label className="cv-hp-field">
            <span className="cv-hp-label-with-tag">
              {hi ? "ABHA स्वास्थ्य ID (वैकल्पिक)" : "ABHA Health ID (optional)"}
              <small className="cv-hp-inline-badge warn">{hi ? "सैंडबॉक्स / डेव" : "Sandbox only"}</small>
            </span>
            <input
              type="text"
              maxLength={32}
              placeholder="12-3456-7890-1234"
              value={profile.abha_id || ""}
              onChange={(e) => update("abha_id", e.target.value)}
            />
            <small className="cv-hp-field-help">
              {hi
                ? "यह केवल सिंथेटिक/डेव फ़ॉर्मेटिंग के लिए है। वास्तविक ABDM क्रेडेंशियल दर्ज न करें।"
                : "Optional 14-digit synthetic format for testing only. Do not link real ABDM credentials in development."}
            </small>
          </label>
        </section>

        {/* CARD 2: Emergency Contact & Notification Contact */}
        <section className="cv-card cv-hp-card" aria-labelledby="hp-emergency-title">
          <div className="cv-hp-card-head">
            <span className="cv-hp-card-icon accent-warn" aria-hidden="true"><CareIcon name="phone" size={17} /></span>
            <div>
              <h2 id="hp-emergency-title">{hi ? "आपातकालीन व सूचना संपर्क" : "Emergency & notification contact"}</h2>
              <p className="cv-subtle">{hi ? "आपातकाल में परिवार/संपर्क विवरण और वैकल्पिक SMS अलर्ट नंबर।" : "Trusted emergency contact and optional SMS alert number."}</p>
            </div>
          </div>

          <div className="cv-hp-fields-2">
            <label className="cv-hp-field">
              <span>{hi ? "आपातकालीन संपर्क नाम" : "Emergency contact name"}</span>
              <input
                type="text"
                maxLength={120}
                placeholder={hi ? "जैसे, कविता शर्मा" : "e.g. Kavita Sharma"}
                value={profile.emergency_contact_name || ""}
                onChange={(e) => update("emergency_contact_name", e.target.value)}
              />
            </label>

            <label className="cv-hp-field">
              <span>{hi ? "संबंध" : "Relationship"}</span>
              <select
                value={profile.emergency_contact_relation || ""}
                onChange={(e) => update("emergency_contact_relation", e.target.value)}
              >
                <option value="">{hi ? "चयन करें" : "Select relationship"}</option>
                {RELATIONS.map((rel) => (
                  <option key={rel.value} value={rel.value}>{hi ? rel.hi : rel.en}</option>
                ))}
              </select>
            </label>
          </div>

          <label className="cv-hp-field">
            <span>{hi ? "आपातकालीन फ़ोन नंबर (E.164)" : "Emergency contact phone (E.164)"}</span>
            <input
              type="tel"
              inputMode="tel"
              maxLength={24}
              pattern="^\+[1-9][0-9]{7,14}$"
              placeholder="+919876543210"
              value={profile.emergency_contact_phone || ""}
              onChange={(e) => update("emergency_contact_phone", e.target.value)}
            />
            <small className="cv-hp-field-help">
              {hi ? "अंतरराष्ट्रीय प्रारूप सहित + जोड़ें (उदा. +919876543210)।" : "Include leading + country code (e.g. +919876543210). Emergency calls: 112 / 108."}
            </small>
          </label>

          <hr className="cv-hp-divider" />

          <div className="cv-hp-notif-row">
            <label className="cv-hp-field">
              <span>{hi ? "SMS सूचना मोबाइल नंबर" : "SMS notification mobile number"}</span>
              <input
                type="tel"
                inputMode="tel"
                maxLength={24}
                placeholder="+919876543210"
                value={notifPhone}
                onChange={(e) => setNotifPhone(e.target.value)}
              />
              <small className="cv-hp-field-help">
                {hi ? "SMS वैकल्पिक है; अपॉइंटमेंट व रिमाइंडर अलर्ट के लिए आपके खाते में सेव होता है।" : "Optional SMS number saved directly to your sign-in account for appointment reminders."}
              </small>
            </label>
            <button
              type="button"
              className="cv-button cv-button-secondary cv-hp-notif-save"
              disabled={notifBusy}
              onClick={saveNotificationPhone}
            >
              {notifBusy && <InlineSpinner />}
              {notifBusy ? (hi ? "सेव हो रहा है…" : "Saving…") : (hi ? "नंबर सेव करें" : "Save SMS number")}
            </button>
          </div>
        </section>

        {/* CARD 3: Medical Snapshot (Live-Synced With /records/allergies & /records/vitals) */}
        <section className="cv-card cv-hp-card cv-hp-card-wide" aria-labelledby="hp-snapshot-title">
          <div className="cv-hp-card-head-split">
            <div className="cv-hp-card-head">
              <span className="cv-hp-card-icon" aria-hidden="true"><CareIcon name="stethoscope" size={17} /></span>
              <div>
                <h2 id="hp-snapshot-title">{hi ? "चिकित्सा सारांश (लाइव सिंक्ड)" : "Medical snapshot (live synced)"}</h2>
                <p className="cv-subtle">
                  {hi
                    ? "एलर्जी और नवीनतम वाइटल्स सीधे आपके स्वास्थ्य रिकॉर्ड से लिए जाते हैं (कोई दोहराव नहीं)।"
                    : "Allergies and latest vitals pull directly from your Health Records tables — zero duplicate storage."}
                </p>
              </div>
            </div>
            <button
              type="button"
              className="cv-text-button"
              onClick={() => onNavigate?.("Health records")}
            >
              {hi ? "स्वास्थ्य रिकॉर्ड में प्रबंधित करें →" : "Manage in Health Records →"}
            </button>
          </div>

          {recordsError && <p className="cv-subtle" role="status">{recordsError}</p>}

          <div className="cv-hp-snapshot-grid">
            {/* Sub-panel A: Live Active Allergies */}
            <div className="cv-hp-subpanel">
              <div className="cv-hp-subpanel-head">
                <div>
                  <h3>{hi ? "सक्रिय एलर्जी" : "Active allergies"}</h3>
                  <small>{hi ? "प्रिस्क्रिप्शन सुरक्षा जाँच से जुड़ी" : "Synced with /records/allergies"}</small>
                </div>
                <button
                  type="button"
                  className="cv-button cv-button-quiet cv-hp-mini-btn"
                  onClick={() => setShowAddAllergy((v) => !v)}
                >
                  <CareIcon name={showAddAllergy ? "x" : "plus"} size={13} />
                  <span>{showAddAllergy ? (hi ? "बंद करें" : "Cancel") : (hi ? "जोड़ें" : "Quick add")}</span>
                </button>
              </div>

              {showAddAllergy && (
                <div className="cv-hp-inline-add">
                  <div className="cv-hp-fields-2">
                    <label className="cv-hp-field">
                      <span>{hi ? "एलर्जेन / दवा" : "Allergen / trigger"}</span>
                      <input
                        type="text"
                        maxLength={240}
                        placeholder="e.g. Penicillin, Peanuts"
                        value={newAllergy.allergen_or_condition}
                        onChange={(e) => setNewAllergy({ ...newAllergy, allergen_or_condition: e.target.value })}
                      />
                    </label>
                    <label className="cv-hp-field">
                      <span>{hi ? "गंभीरता" : "Severity"}</span>
                      <select
                        value={newAllergy.severity}
                        onChange={(e) => setNewAllergy({ ...newAllergy, severity: e.target.value })}
                      >
                        <option value="mild">{hi ? "हल्की" : "Mild"}</option>
                        <option value="moderate">{hi ? "मध्यम" : "Moderate"}</option>
                        <option value="severe">{hi ? "गंभीर" : "Severe"}</option>
                        <option value="life_threatening">{hi ? "अति गंभीर" : "Life-threatening"}</option>
                      </select>
                    </label>
                  </div>
                  <div className="cv-hp-fields-2">
                    <label className="cv-hp-field">
                      <span>{hi ? "श्रेणी" : "Category"}</span>
                      <select
                        value={newAllergy.category}
                        onChange={(e) => setNewAllergy({ ...newAllergy, category: e.target.value })}
                      >
                        <option value="allergy">{hi ? "एलर्जी" : "Allergy"}</option>
                        <option value="medication_reaction">{hi ? "दवा प्रतिक्रिया" : "Medication reaction"}</option>
                      </select>
                    </label>
                    <label className="cv-hp-field">
                      <span>{hi ? "प्रतिक्रिया (वैकल्पिक)" : "Reaction (optional)"}</span>
                      <input
                        type="text"
                        maxLength={500}
                        placeholder="e.g. Rash, hives"
                        value={newAllergy.reaction}
                        onChange={(e) => setNewAllergy({ ...newAllergy, reaction: e.target.value })}
                      />
                    </label>
                  </div>
                  <button
                    type="button"
                    className="cv-button cv-button-primary cv-hp-mini-btn"
                    disabled={allergyBusy || !newAllergy.allergen_or_condition.trim()}
                    onClick={handleQuickAddAllergy}
                  >
                    {allergyBusy && <InlineSpinner />}
                    {hi ? "एलर्जी सेव करें" : "Save allergy"}
                  </button>
                </div>
              )}

              {recordsLoading ? (
                <p className="cv-hp-empty-inline">{hi ? "एलर्जी लोड हो रही हैं…" : "Loading allergies…"}</p>
              ) : activeAllergyList.length === 0 ? (
                <p className="cv-hp-empty-inline">
                  {hi
                    ? "कोई सक्रिय एलर्जी दर्ज नहीं है। (रिकॉर्ड न होना एलर्जी न होने की गारंटी नहीं है।)"
                    : "No active allergies recorded. (Absence of a record does not guarantee no allergy.)"}
                </p>
              ) : (
                <ul className="cv-hp-allergy-list">
                  {activeAllergyList.map((al) => (
                    <li key={al.id} className="cv-hp-allergy-item">
                      <div>
                        <strong>{al.allergen_or_condition}</strong>
                        {(al.reaction || al.reaction_details || al.notes) && (
                          <small>{al.reaction || al.reaction_details || al.notes}</small>
                        )}
                      </div>
                      <span className={`cv-hp-severity ${severityBadgeClass(al.severity)}`}>
                        {severityLabel(al.severity, hi)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Sub-panel B: Latest Vitals Snapshot */}
            <div className="cv-hp-subpanel">
              <div className="cv-hp-subpanel-head">
                <div>
                  <h3>{hi ? "नवीनतम वाइटल्स सारांश" : "Latest vitals snapshot"}</h3>
                  <small>
                    {latestVital
                      ? `${hi ? "दर्ज:" : "Recorded"} ${formatShortDate(latestVital.recorded_at, hi)}`
                      : (hi ? "स्वास्थ्य रिकॉर्ड से सिंक्ड" : "Read-only preview from /records/vitals")}
                  </small>
                </div>
                <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="cv-button cv-button-secondary cv-hp-mini-btn"
                    onClick={() => onNavigate?.("Health records", { tab: "vitals" })}
                  >
                    <CareIcon name="watch" size={13} />
                    <span>{hi ? "वियरेबल सिंक" : "Sync Wearable"}</span>
                  </button>
                  <button
                    type="button"
                    className="cv-button cv-button-secondary cv-hp-mini-btn"
                    onClick={() => onNavigate?.("Health records", { tab: "vitals" })}
                  >
                    <CareIcon name="activity" size={13} />
                    <span>{hi ? "वाइटल्स देखें / दर्ज करें" : "Log Vitals"}</span>
                  </button>
                </div>
              </div>

              {recordsLoading ? (
                <p className="cv-hp-empty-inline">{hi ? "वाइटल्स लोड हो रहे हैं…" : "Loading vitals…"}</p>
              ) : !latestVital ? (
                <p className="cv-hp-empty-inline">
                  {hi ? "अभी कोई वाइटल्स दर्ज नहीं हैं। स्वास्थ्य रिकॉर्ड से पहली रीडिंग जोड़ें।" : "No vitals logged yet. Open Health Records to log or review clinical vitals."}
                </p>
              ) : (
                <div className="cv-hp-vitals-grid">
                  <div className="cv-hp-vital-tile">
                    <span>{hi ? "रक्तचाप" : "Blood pressure"}</span>
                    <strong>
                      {latestVital.bp_systolic && latestVital.bp_diastolic
                        ? `${latestVital.bp_systolic}/${latestVital.bp_diastolic}`
                        : "—"}
                    </strong>
                    <small>mmHg</small>
                  </div>
                  <div className="cv-hp-vital-tile">
                    <span>{hi ? "हृदय गति" : "Heart rate"}</span>
                    <strong>{latestVital.heart_rate ?? "—"}</strong>
                    <small>bpm</small>
                  </div>
                  <div className="cv-hp-vital-tile">
                    <span>SpO₂</span>
                    <strong>{latestVital.spo2 != null ? `${latestVital.spo2}%` : "—"}</strong>
                    <small>{hi ? "ऑक्सीजन" : "oxygen sat"}</small>
                  </div>
                  <div className="cv-hp-vital-tile">
                    <span>{hi ? "ग्लूकोज़" : "Glucose"}</span>
                    <strong>{latestVital.blood_glucose ?? "—"}</strong>
                    <small>mg/dL</small>
                  </div>
                </div>
              )}
            </div>
          </div>

          <hr className="cv-hp-divider" />

          {/* Self-Reported Chronic Conditions & Current Medications */}
          <div className="cv-hp-snapshot-grid">
            <ChipListInput
              id="hp-chronic-conditions"
              label={hi ? "दीर्घकालिक स्थितियाँ" : "Chronic conditions"}
              hint={hi ? "स्व-रिपोर्टेड" : "Patient-reported"}
              items={profile.chronic_conditions || []}
              onChange={(next) => update("chronic_conditions", next)}
              placeholder={hi ? "जैसे, उच्च रक्तचाप (Enter दबाएँ)" : "e.g. Hypertension (press Enter)"}
              suggestions={CONDITION_SUGGESTIONS}
              hi={hi}
              tone="neutral"
            />

            <ChipListInput
              id="hp-current-meds"
              label={hi ? "वर्तमान दवाइयाँ" : "Current medications"}
              hint={hi ? "स्व-रिपोर्टेड · पर्चा नहीं" : "Self-reported only · Not an Rx"}
              items={profile.current_medications || []}
              onChange={(next) => update("current_medications", next)}
              placeholder={hi ? "जैसे, Metformin 500mg (Enter दबाएँ)" : "e.g. Vitamin D3 weekly (press Enter)"}
              hi={hi}
              tone="self-reported"
            />
          </div>

          {syncedChronicConditions.length > 0 && (
            <div className="cv-hp-synced-note">
              <CareIcon name="info" size={14} />
              <span>
                {hi ? "क्लिनिकल रिकॉर्ड में दर्ज स्थितियाँ:" : "From Health Records registry:"}{" "}
                <strong>{syncedChronicConditions.map((c) => c.allergen_or_condition).join(", ")}</strong>
              </span>
            </div>
          )}
        </section>

        {/* CARD 4: Care Preferences & Account Control */}
        <section className="cv-card cv-hp-card cv-hp-card-wide" aria-labelledby="hp-prefs-title">
          <div className="cv-hp-card-head">
            <span className="cv-hp-card-icon" aria-hidden="true"><CareIcon name="sliders" size={17} /></span>
            <div>
              <h2 id="hp-prefs-title">{hi ? "देखभाल प्राथमिकताएँ व गोपनीयता" : "Care preferences & privacy"}</h2>
              <p className="cv-subtle">{hi ? "अपॉइंटमेंट व सहायक संवाद के लिए आपकी पसंदीदा भाषा और परामर्श माध्यम।" : "Your preferred communication language and consultation mode."}</p>
            </div>
          </div>

          <div className="cv-hp-fields-2">
            <label className="cv-hp-field">
              <span>{hi ? "पसंदीदा भाषा" : "Preferred language"}</span>
              <select
                value={profile.preferred_language || "en"}
                onChange={(e) => update("preferred_language", e.target.value)}
              >
                <option value="en">English</option>
                <option value="hi">हिन्दी (Hindi)</option>
              </select>
            </label>

            <label className="cv-hp-field">
              <span>{hi ? "पसंदीदा परामर्श प्रकार" : "Preferred consultation mode"}</span>
              <select
                value={profile.preferred_consultation_mode || "any"}
                onChange={(e) => update("preferred_consultation_mode", e.target.value)}
              >
                <option value="any">{hi ? "कोई भी (व्यक्तिगत या ऑनलाइन)" : "Any (in-person or online)"}</option>
                <option value="in_person">{hi ? "व्यक्तिगत (क्लिनिक में)" : "In-person clinic visit"}</option>
                <option value="online">{hi ? "ऑनलाइन / टेलीकंसल्ट" : "Online / teleconsultation"}</option>
              </select>
            </label>
          </div>

          <div className="cv-hp-dpdp-strip">
            <CareIcon name="shield" size={18} />
            <div>
              <strong>{hi ? "आपकी जानकारी, आपकी पसंद (DPDP)" : "Your information, your choice (DPDP)"}</strong>
              <p>
                {hi
                  ? "केवल वही स्वास्थ्य जानकारी सहेजें जिसे आप अपने खाते में रखना चाहते हैं। यह एक विकास परिवेश है — वास्तविक रोगी जानकारी न डालें।"
                  : "Only save information you intend to keep in this portal account. Development environment — do not enter real patient information."}
              </p>
            </div>
            {onNavigate && (
              <div className="cv-hp-shortcut-group">
                <button
                  type="button"
                  className="cv-button cv-button-secondary cv-hp-mini-btn"
                  onClick={() => onNavigate("Security")}
                >
                  <CareIcon name="key" size={13} />
                  <span>{hi ? "सुरक्षा व पासकी" : "Security & Passkeys"}</span>
                </button>
              </div>
            )}
          </div>

          <div className="cv-hp-save-bar">
            <button className="cv-button cv-button-primary cv-hp-save-btn" type="submit" disabled={busy}>
              {busy ? <InlineSpinner /> : <CareIcon name="check" size={15} />}
              <span>
                {busy
                  ? (hi ? "सेव हो रहा है…" : "Saving…")
                  : patient
                    ? (hi ? "स्वास्थ्य प्रोफ़ाइल सेव करें" : "Save Health Profile")
                    : (hi ? "स्वास्थ्य प्रोफ़ाइल बनाएँ" : "Create Health Profile")}
              </span>
            </button>
          </div>
        </section>
      </form>

      {/* Danger Zone: Safely Separated */}
      {patient && (
        <section className="cv-card cv-hp-danger-zone" aria-labelledby="hp-danger-title">
          <div>
            <h2 id="hp-danger-title">{hi ? "प्रोफ़ाइल हटाएँ" : "Delete health profile"}</h2>
            <p className="cv-subtle">
              {hi
                ? "यह आपकी रोगी स्वास्थ्य प्रोफ़ाइल जानकारी को स्थायी रूप से हटा देगा। आपका साइन-इन खाता बना रहेगा।"
                : "Permanently deletes your patient health profile details (blood group, measurements, emergency contact, and self-reported lists). Your sign-in account stays active."}
            </p>
          </div>
          <button
            className="cv-button cv-button-danger"
            type="button"
            onClick={() => setDeleteModalOpen(true)}
          >
            <CareIcon name="trash" size={14} />
            <span>{hi ? "प्रोफ़ाइल हटाएँ" : "Delete profile"}</span>
          </button>
        </section>
      )}

      {/* Confirmation Modal via ModalPortal */}
      <Modal
        isOpen={deleteModalOpen}
        onClose={() => !deleting && setDeleteModalOpen(false)}
        title={hi ? "स्वास्थ्य प्रोफ़ाइल हटाने की पुष्टि करें" : "Confirm health profile deletion"}
        size="small"
        language={language}
        footer={
          <div className="cv-hp-modal-footer">
            <button
              type="button"
              className="cv-button cv-button-secondary"
              disabled={deleting}
              onClick={() => setDeleteModalOpen(false)}
            >
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="button"
              className="cv-button cv-button-danger"
              disabled={deleting}
              onClick={confirmDeleteProfile}
            >
              {deleting && <InlineSpinner />}
              {hi ? "हाँ, प्रोफ़ाइल हटाएँ" : "Yes, delete profile"}
            </button>
          </div>
        }
      >
        <p style={{ margin: 0, lineHeight: 1.6 }}>
          {hi
            ? "क्या आप निश्चित रूप से अपनी स्वास्थ्य प्रोफ़ाइल हटाना चाहते हैं? इस क्रिया को पूर्ववत नहीं किया जा सकता।"
            : "Are you sure you want to permanently delete your patient health profile? This action cannot be undone."}
        </p>
      </Modal>
    </div>
  );
}
