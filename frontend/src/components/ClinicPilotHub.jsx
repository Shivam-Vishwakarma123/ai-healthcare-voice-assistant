import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import { useToast } from "./ToastProvider";
import { InlineSpinner, SkeletonLoader } from "./Loaders";

const ROLLOUT_LABELS = {
  readiness: { en: "Phase 0 · Readiness", hi: "चरण 0 · तैयारी" },
  pilot_narrow: { en: "Phase 1 · Narrow Pilot", hi: "चरण 1 · सीमित पायलट" },
  expand: { en: "Phase 2 · Expand", hi: "चरण 2 · विस्तार" },
  scale: { en: "Phase 3 · Scale", hi: "चरण 3 · स्केल" },
};

const AI_MODE_LABELS = {
  shadow_review: { en: "Shadow Review", hi: "शैडो समीक्षा" },
  assisted: { en: "Assisted", hi: "सहायित" },
  autonomous_booking: { en: "Autonomous Booking", hi: "स्वचालित बुकिंग" },
};

const ALLOWED_ACTION_OPTIONS = [
  { key: "faq_lookup", en: "Clinic FAQ lookup", hi: "क्लिनिक FAQ खोज" },
  { key: "slot_discovery", en: "Live slot discovery", hi: "लाइव स्लॉट खोज" },
  { key: "appointment_booking", en: "Appointment booking", hi: "अपॉइंटमेंट बुकिंग" },
  { key: "reminder_dispatch", en: "Reminder dispatch", hi: "रिमाइंडर भेजना" },
  { key: "callback_intake", en: "Callback request intake", hi: "कॉलबैक अनुरोध दर्ज" },
  { key: "triage_routing", en: "Deterministic triage routing", hi: "नियम-आधारित ट्राइएज" },
];

const CHECKLIST_ITEMS = [
  { key: "workflow_map", en: "Workflow map finalized", hi: "वर्कफ़्लो मैप अंतिम रूप दिया गया" },
  { key: "baseline_captured", en: "Baseline calls/wait metrics captured", hi: "बेसलाइन कॉल/प्रतीक्षा मेट्रिक्स दर्ज" },
  { key: "data_cleanup", en: "OPD hours & doctor data cleaned", hi: "OPD समय व डॉक्टर डेटा साफ़ किया गया" },
  { key: "staff_training", en: "Front-desk staff trained", hi: "रिसेप्शन स्टाफ प्रशिक्षित" },
  { key: "champion_assigned", en: "Clinic champion assigned", hi: "क्लिनिक चैंपियन नियुक्त" },
  { key: "shadow_mode_tested", en: "Shadow-review mode tested", hi: "शैडो-रिव्यू मोड परीक्षित" },
  { key: "consent_notice_reviewed", en: "DPDP consent notice reviewed", hi: "DPDP सहमति नोटिस की समीक्षा" },
  { key: "rbac_verified", en: "Multi-tenant RBAC verified", hi: "RBAC अलगाव सत्यापित" },
];

const EMPTY_FAQ = {
  category: "timings",
  question_en: "",
  answer_en: "",
  question_hi: "",
  answer_hi: "",
  is_active: true,
  is_public: true,
};

export function ClinicModeBadge({ pilotMode, language = "en" }) {
  const hi = language === "hi";
  if (!pilotMode) return null;
  const phase = ROLLOUT_LABELS[pilotMode.rollout_phase]?.[hi ? "hi" : "en"] || pilotMode.rollout_phase;
  const mode = AI_MODE_LABELS[pilotMode.ai_operation_mode]?.[hi ? "hi" : "en"] || pilotMode.ai_operation_mode;
  return (
    <span className="cv-clinic-mode-badge" title={hi ? "क्लिनिक पायलट चरण व AI संचालन मोड" : "Clinic rollout phase and AI operation mode"}>
      <i aria-hidden="true" />
      {phase} · {mode}
    </span>
  );
}

export function EscalationQueuePanel({ token, user, language = "en" }) {
  const hi = language === "hi";
  const toast = useToast();
  const [items, setItems] = useState([]);
  const [statusFilter, setStatusFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState(null);
  const [noteDrafts, setNoteDrafts] = useState({});
  const [error, setError] = useState("");

  const loadEscalations = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({ limit: "50", offset: "0" });
      if (statusFilter !== "all") params.set("status", statusFilter);
      const res = await apiRequest(`/escalations?${params.toString()}`, token);
      setItems(Array.isArray(res?.items) ? res.items : []);
    } catch (err) {
      setError(err?.message || (hi ? "एस्केलेशन कतार लोड नहीं हो सकी।" : "Could not load escalation queue."));
    } finally {
      setLoading(false);
    }
  }, [token, statusFilter, hi]);

  useEffect(() => {
    loadEscalations();
  }, [loadEscalations]);

  const { refreshing, triggerRefresh } = useAutoRefresh(loadEscalations, 30000, Boolean(token));

  async function updateEscalation(item, nextStatus) {
    setBusyId(`${item.id}-${nextStatus}`);
    try {
      const note = (noteDrafts[item.id] ?? item.resolution_note ?? "").trim();
      await apiRequest(`/escalations/${item.id}`, token, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus, resolution_note: note || null }),
      });
      toast(hi ? `स्थिति '${nextStatus}' में अपडेट की गई।` : `Escalation marked as ${nextStatus.replace("_", " ")}.`, "success", { language });
      await loadEscalations();
    } catch (err) {
      toast(err?.message || (hi ? "अपडेट विफल रहा।" : "Could not update escalation."), "error", { language });
    } finally {
      setBusyId(null);
    }
  }

  const tabs = [
    { id: "all", en: "All", hi: "सभी" },
    { id: "open", en: "Open", hi: "खुले" },
    { id: "in_review", en: "In review", hi: "समीक्षा में" },
    { id: "resolved", en: "Resolved", hi: "हल किए गए" },
    { id: "abandoned", en: "Abandoned", hi: "अधूरे/बंद" },
    { id: "dismissed", en: "Dismissed", hi: "खारिज" },
  ];

  return (
    <section className="cv-card cv-escalation-panel" aria-label={hi ? "मानव सहायता व शैडो समीक्षा कतार" : "Human Escalations and Shadow Review Queue"}>
      <div className="cv-card-heading">
        <div>
          <span className="eyebrow">{hi ? "ह्यूमन-इन-द-लूप डेस्क" : "HUMAN-IN-THE-LOOP DESK"}</span>
          <h2>{hi ? "मानव सहायता व शैडो समीक्षा कतार" : "Human Escalations / Shadow Review"}</h2>
        </div>
        <button type="button" className="cv-button cv-button-quiet" onClick={() => triggerRefresh()} disabled={refreshing || loading}>
          {(refreshing || loading) && <InlineSpinner />}
          {hi ? "ताज़ा करें" : "Refresh"}
        </button>
      </div>

      <div className="cv-filter-bar" role="tablist" style={{ marginBottom: "12px" }}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={statusFilter === tab.id}
            className={`cv-filter-chip ${statusFilter === tab.id ? "active" : ""}`}
            onClick={() => setStatusFilter(tab.id)}
          >
            {hi ? tab.hi : tab.en}
          </button>
        ))}
      </div>

      {error && <div className="cv-error" role="alert">{error}</div>}
      {loading && <SkeletonLoader lines={3} label={hi ? "कतार लोड हो रही है…" : "Loading escalations…"} />}
      {!loading && !items.length && (
        <p className="cv-subtle">
          {hi ? "इस फ़िल्टर में कोई मानव सहायता या शैडो-समीक्षा अनुरोध नहीं है।" : "No escalation or shadow-review items match this filter."}
        </p>
      )}

      {!loading && items.length > 0 && (
        <div className="cv-escalation-list">
          {items.map((item) => (
            <article key={item.id} className="cv-escalation-item">
              <div className="cv-escalation-head">
                <div>
                  <strong>#{item.id} · {item.patient_name}</strong>
                  <div className="cv-subtle">
                    {item.source.replaceAll("_", " ")} · {item.reason.replaceAll("_", " ")}
                    {user?.role === "platform_admin" && item.hospital_name ? ` · ${item.hospital_name}` : ""}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                  <span className={`cv-badge ${item.urgency === "urgent" ? "cv-badge-urgent" : "cv-badge-routine"}`}>
                    {item.urgency}
                  </span>
                  <span className="cv-badge">{item.status.replace("_", " ")}</span>
                </div>
              </div>
              <p style={{ margin: "8px 0", fontSize: "0.9rem" }}>{item.summary}</p>
              <input
                type="text"
                className="cv-input"
                placeholder={hi ? "समाधान नोट लिखें (वैकल्पिक)…" : "Resolution note (optional)…"}
                value={noteDrafts[item.id] ?? item.resolution_note ?? ""}
                onChange={(e) => setNoteDrafts((prev) => ({ ...prev, [item.id]: e.target.value }))}
              />
              <div className="cv-inline-actions" style={{ marginTop: "8px" }}>
                {item.status !== "in_review" && (
                  <button
                    type="button"
                    className="cv-button cv-button-secondary"
                    disabled={busyId !== null}
                    onClick={() => updateEscalation(item, "in_review")}
                  >
                    {busyId === `${item.id}-in_review` && <InlineSpinner />}
                    {hi ? "समीक्षा में लें" : "Claim / In review"}
                  </button>
                )}
                {item.status !== "resolved" && (
                  <button
                    type="button"
                    className="cv-button cv-button-primary"
                    disabled={busyId !== null}
                    onClick={() => updateEscalation(item, "resolved")}
                  >
                    {busyId === `${item.id}-resolved` && <InlineSpinner />}
                    {hi ? "हल चिह्नित करें" : "Resolve"}
                  </button>
                )}
                {item.status !== "abandoned" && (
                  <button
                    type="button"
                    className="cv-button cv-button-quiet"
                    disabled={busyId !== null}
                    onClick={() => updateEscalation(item, "abandoned")}
                  >
                    {hi ? "अधूरा / कोई उत्तर नहीं" : "Mark abandoned"}
                  </button>
                )}
                {item.status !== "dismissed" && (
                  <button
                    type="button"
                    className="cv-button cv-button-quiet"
                    disabled={busyId !== null}
                    onClick={() => updateEscalation(item, "dismissed")}
                  >
                    {hi ? "खारिज करें" : "Dismiss"}
                  </button>
                )}
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}

export default function ClinicPilotHub({ token, user, hospitals = [], language = "en" }) {
  const hi = language === "hi";
  const toast = useToast();
  const isPlatformAdmin = user?.role === "platform_admin";
  const [selectedHospitalId, setSelectedHospitalId] = useState(
    user?.hospital_id ? String(user.hospital_id) : (hospitals[0]?.id ? String(hospitals[0].id) : "")
  );
  const [activeTab, setActiveTab] = useState("config"); // config | faqs | metrics | readiness
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [config, setConfig] = useState(null);
  const [faqs, setFaqs] = useState([]);
  const [faqDraft, setFaqDraft] = useState(EMPTY_FAQ);
  const [editingFaqId, setEditingFaqId] = useState(null);
  const [metrics, setMetrics] = useState(null);
  const [readiness, setReadiness] = useState(null);
  const [knowledgeStatus, setKnowledgeStatus] = useState(null);

  useEffect(() => {
    if (!selectedHospitalId && hospitals[0]?.id) {
      setSelectedHospitalId(String(hospitals[0].id));
    }
  }, [hospitals, selectedHospitalId]);

  const querySuffix = isPlatformAdmin && selectedHospitalId ? `?hospital_id=${encodeURIComponent(selectedHospitalId)}` : "";

  const loadTabData = useCallback(async () => {
    setLoading(true);
    try {
      const [cfgRes, faqRes, metRes, readRes, kbRes] = await Promise.allSettled([
        apiRequest(`/admin/pilot-config${querySuffix}`, token),
        apiRequest(`/admin/faqs${querySuffix}`, token),
        apiRequest(`/admin/pilot-metrics${querySuffix}`, token),
        apiRequest("/admin/readiness-status", token),
        apiRequest("/assistant/knowledge/status", token),
      ]);
      if (cfgRes.status === "fulfilled") setConfig(cfgRes.value);
      if (faqRes.status === "fulfilled") setFaqs(Array.isArray(faqRes.value) ? faqRes.value : []);
      if (metRes.status === "fulfilled") setMetrics(metRes.value);
      if (readRes.status === "fulfilled") setReadiness(readRes.value);
      if (kbRes.status === "fulfilled") setKnowledgeStatus(kbRes.value);
    } finally {
      setLoading(false);
    }
  }, [token, querySuffix]);

  useEffect(() => {
    loadTabData();
  }, [loadTabData]);

  async function savePilotConfig(event) {
    event.preventDefault();
    if (!config) return;
    setSaving(true);
    try {
      const payload = {
        hospital_id: isPlatformAdmin && selectedHospitalId ? Number(selectedHospitalId) : undefined,
        rollout_phase: config.rollout_phase,
        ai_operation_mode: config.ai_operation_mode,
        workflow_trigger_summary: config.workflow_trigger_summary || "",
        allowed_actions_json: config.allowed_actions_json || [],
        escalation_rules_text: config.escalation_rules_text || "",
        refund_policy_text: config.refund_policy_text || "",
        opd_hours_summary: config.opd_hours_summary || "",
        emergency_disclaimer_text: config.emergency_disclaimer_text || "",
        baseline_daily_calls: config.baseline_daily_calls === "" || config.baseline_daily_calls == null ? null : Number(config.baseline_daily_calls),
        baseline_avg_wait_minutes: config.baseline_avg_wait_minutes === "" || config.baseline_avg_wait_minutes == null ? null : Number(config.baseline_avg_wait_minutes),
        baseline_missed_bookings_per_day: config.baseline_missed_bookings_per_day === "" || config.baseline_missed_bookings_per_day == null ? null : Number(config.baseline_missed_bookings_per_day),
        baseline_daily_escalations: config.baseline_daily_escalations === "" || config.baseline_daily_escalations == null ? null : Number(config.baseline_daily_escalations),
        staff_champion_name: config.staff_champion_name || null,
        onboarding_checklist_json: config.onboarding_checklist_json || {},
      };
      const updated = await apiRequest("/admin/pilot-config", token, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      setConfig(updated);
      toast(hi ? "क्लिनिक पायलट कॉन्फ़िगरेशन सहेजा गया।" : "Clinic pilot configuration saved.", "success", { language });
      loadTabData();
    } catch (err) {
      toast(err?.message || (hi ? "कॉन्फ़िग सहेजा नहीं जा सका।" : "Could not save pilot config."), "error", { language });
    } finally {
      setSaving(false);
    }
  }

  async function saveFaq(event) {
    event.preventDefault();
    setSaving(true);
    try {
      if (editingFaqId) {
        await apiRequest(`/admin/faqs/${editingFaqId}`, token, {
          method: "PATCH",
          body: JSON.stringify(faqDraft),
        });
        toast(hi ? "FAQ अपडेट किया गया।" : "Clinic FAQ updated.", "success", { language });
      } else {
        await apiRequest("/admin/faqs", token, {
          method: "POST",
          body: JSON.stringify({
            ...faqDraft,
            hospital_id: isPlatformAdmin && selectedHospitalId ? Number(selectedHospitalId) : undefined,
          }),
        });
        toast(hi ? "नया FAQ जोड़ा गया।" : "Clinic FAQ published.", "success", { language });
      }
      setFaqDraft(EMPTY_FAQ);
      setEditingFaqId(null);
      await loadTabData();
    } catch (err) {
      toast(err?.message || (hi ? "FAQ सहेजा नहीं जा सका।" : "Could not save FAQ."), "error", { language });
    } finally {
      setSaving(false);
    }
  }

  async function deleteFaq(faqId) {
    if (!window.confirm(hi ? "क्या आप इस FAQ को हटाना चाहते हैं?" : "Delete this clinic FAQ?")) return;
    try {
      await apiRequest(`/admin/faqs/${faqId}`, token, { method: "DELETE" });
      toast(hi ? "FAQ हटाया गया।" : "Clinic FAQ removed.", "success", { language });
      await loadTabData();
    } catch (err) {
      toast(err?.message || "Could not delete FAQ.", "error", { language });
    }
  }

  function toggleAllowedAction(key) {
    setConfig((prev) => {
      const current = new Set(prev.allowed_actions_json || []);
      if (current.has(key)) current.delete(key);
      else current.add(key);
      return { ...prev, allowed_actions_json: [...current] };
    });
  }

  function toggleChecklist(key) {
    setConfig((prev) => ({
      ...prev,
      onboarding_checklist_json: {
        ...(prev.onboarding_checklist_json || {}),
        [key]: !prev.onboarding_checklist_json?.[key],
      },
    }));
  }

  const checklistCompleted = config
    ? CHECKLIST_ITEMS.filter((item) => Boolean(config.onboarding_checklist_json?.[item.key])).length
    : 0;

  return (
    <section className="cv-card cv-admin-section cv-pilot-hub">
      <div className="cv-card-heading">
        <div>
          <span className="eyebrow">{hi ? "क्लिनिक व्यवसाय व पायलट मॉड्यूल" : "CLINIC BUSINESS & PILOT HUB"}</span>
          <h2>{hi ? "पायलट कॉन्फ़िगरेशन, FAQ, मेट्रिक्स व गो-लाइव तैयारी" : "Pilot Controls, FAQs, Metrics & Go-Live Readiness"}</h2>
        </div>
        {isPlatformAdmin && hospitals.length > 0 && (
          <label className="cv-inline-select">
            <span className="cv-sr-only">{hi ? "अस्पताल चुनें" : "Select hospital"}</span>
            <select value={selectedHospitalId} onChange={(e) => setSelectedHospitalId(e.target.value)}>
              {hospitals.map((h) => (
                <option key={h.id} value={h.id}>{h.name} ({h.city})</option>
              ))}
            </select>
          </label>
        )}
      </div>

      <div className="cv-filter-bar" role="tablist" style={{ marginBottom: "16px" }}>
        {[
          { id: "config", en: "Workflow & Checklist", hi: "वर्कफ़्लो व चेकलिस्ट" },
          { id: "faqs", en: `Clinic FAQs (${faqs.length})`, hi: `क्लिनिक FAQ (${faqs.length})` },
          { id: "metrics", en: "Pilot Metrics", hi: "पायलट मेट्रिक्स" },
          { id: "readiness", en: "Go-Live Readiness", hi: "गो-लाइव तैयारी" },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.id}
            className={`cv-filter-chip ${activeTab === tab.id ? "active" : ""}`}
            onClick={() => setActiveTab(tab.id)}
          >
            {hi ? tab.hi : tab.en}
          </button>
        ))}
      </div>

      {loading && <SkeletonLoader lines={4} label={hi ? "पायलट डेटा लोड हो रहा है…" : "Loading clinic pilot hub…"} />}

      {!loading && activeTab === "config" && config && (
        <form className="cv-form" onSubmit={savePilotConfig}>
          <div className="cv-form-row">
            <label>
              {hi ? "रोलआउट चरण" : "Rollout phase"}
              <select value={config.rollout_phase} onChange={(e) => setConfig({ ...config, rollout_phase: e.target.value })}>
                <option value="readiness">{ROLLOUT_LABELS.readiness[hi ? "hi" : "en"]}</option>
                <option value="pilot_narrow">{ROLLOUT_LABELS.pilot_narrow[hi ? "hi" : "en"]}</option>
                <option value="expand">{ROLLOUT_LABELS.expand[hi ? "hi" : "en"]}</option>
                <option value="scale">{ROLLOUT_LABELS.scale[hi ? "hi" : "en"]}</option>
              </select>
            </label>
            <label>
              {hi ? "AI संचालन मोड" : "AI operation mode"}
              <select value={config.ai_operation_mode} onChange={(e) => setConfig({ ...config, ai_operation_mode: e.target.value })}>
                <option value="shadow_review">{AI_MODE_LABELS.shadow_review[hi ? "hi" : "en"]}</option>
                <option value="assisted">{AI_MODE_LABELS.assisted[hi ? "hi" : "en"]}</option>
                <option value="autonomous_booking">{AI_MODE_LABELS.autonomous_booking[hi ? "hi" : "en"]}</option>
              </select>
            </label>
          </div>

          <div className="cv-form-row">
            <label>
              {hi ? "OPD समय सारांश (सार्वजनिक)" : "OPD hours summary (public)"}
              <input value={config.opd_hours_summary || ""} onChange={(e) => setConfig({ ...config, opd_hours_summary: e.target.value })} placeholder="Mon–Sat, 9:00 AM – 6:00 PM IST" />
            </label>
            <label>
              {hi ? "क्लिनिक चैंपियन नाम" : "Staff champion name"}
              <input value={config.staff_champion_name || ""} onChange={(e) => setConfig({ ...config, staff_champion_name: e.target.value })} placeholder={hi ? "प्रमुख रिसेप्शन / एडमिन नाम" : "Lead reception / clinic coordinator"} />
            </label>
          </div>

          <label>
            {hi ? "रिफंड व रद्दीकरण नीति (सार्वजनिक)" : "Refund & cancellation policy (public)"}
            <textarea rows={2} value={config.refund_policy_text || ""} onChange={(e) => setConfig({ ...config, refund_policy_text: e.target.value })} />
          </label>
          <label>
            {hi ? "एस्केलेशन नियम" : "Escalation rules"}
            <textarea rows={2} value={config.escalation_rules_text || ""} onChange={(e) => setConfig({ ...config, escalation_rules_text: e.target.value })} />
          </label>

          <div className="cv-pilot-rules-grid">
            <div>
              <strong>{hi ? "अनुमत कार्य (Allowed)" : "Allowed actions"}</strong>
              <div className="cv-check-grid">
                {ALLOWED_ACTION_OPTIONS.map((opt) => (
                  <label key={opt.key} className="cv-checkbox-row">
                    <input
                      type="checkbox"
                      checked={(config.allowed_actions_json || []).includes(opt.key)}
                      onChange={() => toggleAllowedAction(opt.key)}
                    />
                    <span>{hi ? opt.hi : opt.en}</span>
                  </label>
                ))}
              </div>
            </div>
            <div>
              <strong>🔒 {hi ? "स्थायी रूप से निषिद्ध कार्य (लॉक्ड)" : "Locked forbidden actions (read-only)"}</strong>
              <ul className="cv-locked-list">
                {(config.locked_forbidden_actions || ["medical_diagnosis", "prescription_changes", "emergency_dismissal"]).map((item) => (
                  <li key={item}>{item.replaceAll("_", " ")}</li>
                ))}
              </ul>
              <small className="cv-subtle">
                {hi ? "क्लिनिकल सुरक्षा के कारण इन्हें अक्षम नहीं किया जा सकता।" : "Hard-locked server-side for patient safety."}
              </small>
            </div>
          </div>

          <div className="cv-checklist-box">
            <div className="cv-checklist-head">
              <strong>{hi ? "सप्ताह 1 ऑनबोर्डिंग चेकलिस्ट" : "Week 1 Onboarding Checklist"} ({checklistCompleted}/{CHECKLIST_ITEMS.length})</strong>
              <span className="cv-subtle">{Math.round((checklistCompleted / CHECKLIST_ITEMS.length) * 100)}%</span>
            </div>
            <div className="cv-progress-track">
              <div className="cv-progress-fill" style={{ width: `${Math.round((checklistCompleted / CHECKLIST_ITEMS.length) * 100)}%` }} />
            </div>
            <div className="cv-check-grid">
              {CHECKLIST_ITEMS.map((item) => (
                <label key={item.key} className="cv-checkbox-row">
                  <input
                    type="checkbox"
                    checked={Boolean(config.onboarding_checklist_json?.[item.key])}
                    onChange={() => toggleChecklist(item.key)}
                  />
                  <span>{hi ? item.hi : item.en}</span>
                </label>
              ))}
            </div>
          </div>

          <div className="cv-form-row">
            <label>
              {hi ? "बेसलाइन दैनिक कॉल" : "Baseline daily calls"}
              <input type="number" min="0" value={config.baseline_daily_calls ?? ""} onChange={(e) => setConfig({ ...config, baseline_daily_calls: e.target.value })} />
            </label>
            <label>
              {hi ? "बेसलाइन प्रतीक्षा (मिनट)" : "Baseline avg wait (min)"}
              <input type="number" min="0" value={config.baseline_avg_wait_minutes ?? ""} onChange={(e) => setConfig({ ...config, baseline_avg_wait_minutes: e.target.value })} />
            </label>
            <label>
              {hi ? "बेसलाइन छूटी बुकिंग/दिन" : "Baseline missed bookings/day"}
              <input type="number" min="0" value={config.baseline_missed_bookings_per_day ?? ""} onChange={(e) => setConfig({ ...config, baseline_missed_bookings_per_day: e.target.value })} />
            </label>
            <label>
              {hi ? "बेसलाइन दैनिक एस्केलेशन" : "Baseline daily escalations"}
              <input type="number" min="0" value={config.baseline_daily_escalations ?? ""} onChange={(e) => setConfig({ ...config, baseline_daily_escalations: e.target.value })} />
            </label>
          </div>

          <button type="submit" className="cv-button cv-button-primary" disabled={saving}>
            {saving && <InlineSpinner />}
            {hi ? "पायलट कॉन्फ़िगरेशन सहेजें" : "Save pilot configuration"}
          </button>
        </form>
      )}

      {!loading && activeTab === "faqs" && (
        <div>
          <p className="cv-subtle">
            {hi
              ? "क्लिनिक FAQ मेडिकल RAG कॉर्पस (WHO/NIH/MoHFW) से पूरी तरह अलग रखे जाते हैं। सार्वजनिक FAQ तुरंत लैंडिंग कार्ड 02 पर दिखते हैं।"
              : "Structured clinic FAQs stay cleanly separated from the WHO/NIH/MoHFW medical RAG corpus. Active public FAQs appear immediately on Landing Card 02."}
          </p>
          <form className="cv-form" onSubmit={saveFaq} style={{ marginBottom: "18px" }}>
            <div className="cv-form-row">
              <label>
                {hi ? "श्रेणी" : "Category"}
                <select value={faqDraft.category} onChange={(e) => setFaqDraft({ ...faqDraft, category: e.target.value })}>
                  <option value="timings">Timings</option>
                  <option value="fees">Fees</option>
                  <option value="insurance">Insurance</option>
                  <option value="cancellation">Cancellation / Refund</option>
                  <option value="general">General</option>
                </select>
              </label>
              <label className="cv-checkbox-row" style={{ alignSelf: "end" }}>
                <input type="checkbox" checked={faqDraft.is_public} onChange={(e) => setFaqDraft({ ...faqDraft, is_public: e.target.checked })} />
                <span>{hi ? "सार्वजनिक दिखाएँ" : "Public on landing"}</span>
              </label>
            </div>
            <div className="cv-form-row">
              <label>Question (EN) *<input required minLength={3} value={faqDraft.question_en} onChange={(e) => setFaqDraft({ ...faqDraft, question_en: e.target.value })} placeholder="What are your OPD timings?" /></label>
              <label>प्रश्न (HI)<input value={faqDraft.question_hi} onChange={(e) => setFaqDraft({ ...faqDraft, question_hi: e.target.value })} placeholder="OPD का समय क्या है?" /></label>
            </div>
            <div className="cv-form-row">
              <label>Answer (EN) *<textarea required minLength={3} rows={2} value={faqDraft.answer_en} onChange={(e) => setFaqDraft({ ...faqDraft, answer_en: e.target.value })} /></label>
              <label>उत्तर (HI)<textarea rows={2} value={faqDraft.answer_hi} onChange={(e) => setFaqDraft({ ...faqDraft, answer_hi: e.target.value })} /></label>
            </div>
            <div className="cv-inline-actions">
              <button type="submit" className="cv-button cv-button-primary" disabled={saving}>
                {saving && <InlineSpinner />}
                {editingFaqId ? (hi ? "FAQ अपडेट करें" : "Update FAQ") : (hi ? "FAQ जोड़ें" : "Add FAQ")}
              </button>
              {editingFaqId && (
                <button type="button" className="cv-button cv-button-quiet" onClick={() => { setEditingFaqId(null); setFaqDraft(EMPTY_FAQ); }}>
                  {hi ? "रद्द करें" : "Cancel edit"}
                </button>
              )}
            </div>
          </form>

          {faqs.length === 0 ? (
            <p className="cv-subtle">{hi ? "अभी कोई क्लिनिक FAQ नहीं जोड़ा गया है।" : "No clinic FAQs published yet."}</p>
          ) : (
            <div className="cv-public-dir-list">
              {faqs.map((faq) => (
                <article key={faq.id} className="cv-public-dir-card">
                  <div className="cv-public-dir-head">
                    <div>
                      <span className="cv-faq-cat">{faq.category}</span>{" "}
                      <strong>{hi && faq.question_hi ? faq.question_hi : faq.question_en}</strong>
                    </div>
                    <span className="cv-badge">{faq.is_public ? (hi ? "सार्वजनिक" : "Public") : (hi ? "आंतरिक" : "Internal")}</span>
                  </div>
                  <p style={{ margin: "6px 0" }}>{hi && faq.answer_hi ? faq.answer_hi : faq.answer_en}</p>
                  <div className="cv-inline-actions">
                    <button type="button" className="cv-button cv-button-quiet" onClick={() => { setEditingFaqId(faq.id); setFaqDraft({ category: faq.category, question_en: faq.question_en, answer_en: faq.answer_en, question_hi: faq.question_hi, answer_hi: faq.answer_hi, is_active: faq.is_active, is_public: faq.is_public }); }}>
                      {hi ? "संपादित करें" : "Edit"}
                    </button>
                    <button type="button" className="cv-button cv-button-quiet" onClick={() => deleteFaq(faq.id)}>
                      {hi ? "हटाएँ" : "Delete"}
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </div>
      )}

      {!loading && activeTab === "metrics" && metrics && (
        <div>
          <div className="cv-alert cv-alert-warning" style={{ marginBottom: "14px", fontSize: "0.86rem" }}>
            {hi ? "केवल सिंथेटिक डेटा पायलट: समाधान दर में अधूरे/बंद (abandoned) ड्रॉप-ऑफ़ को 'हल' में नहीं गिना जाता।" : metrics.synthetic_data_notice}
          </div>
          <div className="cv-pilot-kpi-grid">
            <div className="cv-kpi-tile"><small>{hi ? "ऑनबोर्डिंग प्रगति" : "Onboarding"}</small><strong>{metrics.onboarding_progress?.completed}/{metrics.onboarding_progress?.total}</strong><span>{metrics.onboarding_progress?.percent}%</span></div>
            <div className="cv-kpi-tile"><small>{hi ? "कुल बुकिंग" : "Total bookings"}</small><strong>{metrics.appointments?.total}</strong><span>{metrics.appointments?.confirmed} confirmed · {metrics.appointments?.cancelled} cancelled</span></div>
            <div className="cv-kpi-tile"><small>{hi ? "एस्केलेशन समाधान दर" : "Escalation resolution rate"}</small><strong>{metrics.escalations?.resolution_rate_percent != null ? `${metrics.escalations.resolution_rate_percent}%` : "—"}</strong><span>{metrics.escalations?.resolved} resolved / {metrics.escalations?.total} total ({metrics.escalations?.abandoned} abandoned)</span></div>
            <div className="cv-kpi-tile"><small>{hi ? "औसत समाधान समय" : "Avg resolution time"}</small><strong>{metrics.escalations?.avg_resolution_minutes != null ? `${metrics.escalations.avg_resolution_minutes}m` : "—"}</strong><span>{metrics.escalations?.open} open · {metrics.escalations?.in_review} in review</span></div>
            <div className="cv-kpi-tile"><small>{hi ? "बिलिंग चालान" : "Invoices"}</small><strong>{metrics.billing?.invoices_total}</strong><span>{metrics.billing?.invoices_paid} paid · {metrics.billing?.refunds_pending} refunds pending</span></div>
            <div className="cv-kpi-tile"><small>{hi ? "RAG ज्ञान आधार" : "RAG docs"}</small><strong>{metrics.knowledge_base?.active_documents}</strong><span>{metrics.knowledge_base?.total_chunks} chunks</span></div>
          </div>
          <div className="cv-public-dir-card" style={{ marginTop: "14px" }}>
            <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>{hi ? "बेसलाइन बनाम लाइव तुलना" : "Baseline vs. Live Snapshot"}</h3>
            <ul className="cv-faq-mini-list">
              <li><strong>{hi ? "बेसलाइन दैनिक कॉल:" : "Baseline daily calls:"}</strong> {metrics.baseline?.daily_calls ?? "—"}</li>
              <li><strong>{hi ? "बेसलाइन औसत प्रतीक्षा (मिनट):" : "Baseline avg wait (min):"}</strong> {metrics.baseline?.avg_wait_minutes ?? "—"}</li>
              <li><strong>{hi ? "बेसलाइन छूटी बुकिंग/दिन:" : "Baseline missed bookings/day:"}</strong> {metrics.baseline?.missed_bookings_per_day ?? "—"}</li>
              <li><strong>{hi ? "बेसलाइन दैनिक एस्केलेशन:" : "Baseline daily escalations:"}</strong> {metrics.baseline?.daily_escalations ?? "—"}</li>
            </ul>
          </div>
        </div>
      )}

      {!loading && activeTab === "readiness" && readiness && (
        <div>
          <p className="cv-subtle">{readiness.compliance_framing}</p>
          <div className="cv-readiness-grid">
            {[
              { label: "APP_ENV", val: readiness.app_env, ok: readiness.app_env === "production" },
              { label: "PAYMENT_MODE", val: readiness.payment_mode, ok: readiness.payment_mode === "live" },
              { label: "Razorpay keys configured", val: readiness.razorpay_keys_configured ? "Yes" : "No", ok: readiness.razorpay_keys_configured },
              { label: "Webhook secret configured", val: readiness.webhook_secret_configured ? "Yes" : "No", ok: readiness.webhook_secret_configured },
              { label: "Refund policy", val: readiness.appointment_refund_policy, ok: readiness.refund_policy_configured },
              { label: "RAG enabled", val: `${readiness.rag_enabled ? "Yes" : "No"} (${readiness.knowledge_docs_count} docs)`, ok: readiness.rag_enabled && readiness.knowledge_docs_count > 0 },
              { label: "AI provider", val: `${readiness.ai_provider} · ${readiness.ai_model}`, ok: readiness.ai_enabled },
              { label: "Embedding provider", val: readiness.embedding_provider, ok: true },
              { label: "Speech-to-text provider", val: readiness.speech_provider, ok: true },
              { label: "Strict HTTPS CORS", val: readiness.https_cors_strict ? "Yes" : "Dev HTTP origins present", ok: readiness.https_cors_strict },
              { label: "Verified directory", val: `${readiness.verified_hospitals_count} hospitals · ${readiness.verified_doctors_count} doctors`, ok: readiness.verified_hospitals_count > 0 && readiness.verified_doctors_count > 0 },
              { label: "SIP telephony", val: readiness.sip_telephony_phase, ok: false },
            ].map((row) => (
              <div key={row.label} className="cv-readiness-row">
                <span>{row.label}</span>
                <strong className={row.ok ? "cv-status-ok" : "cv-status-warn"}>{row.val}</strong>
              </div>
            ))}
          </div>
          {knowledgeStatus?.approved_hosts?.length > 0 && (
            <div style={{ marginTop: "14px" }}>
              <strong style={{ fontSize: "0.86rem" }}>{hi ? "स्वीकृत RAG स्रोत होस्ट:" : "Approved medical RAG source hosts:"}</strong>
              <div className="cv-chip-row" style={{ marginTop: "6px" }}>
                {knowledgeStatus.approved_hosts.map((host) => (
                  <span key={host} className="cv-symptom-tag">{host}</span>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
