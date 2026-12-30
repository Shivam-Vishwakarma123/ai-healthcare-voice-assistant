import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import { useToast } from "./ToastProvider";
import { InlineSpinner, SkeletonLoader } from "./Loaders";
import { CareIcon } from "./CareIcons";
import Modal from "./Modal";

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
  { key: "refill_request_routing", en: "Refill-request routing", hi: "रिफिल अनुरोध रूटिंग" },
  { key: "followup_check", en: "Post-visit follow-up check", hi: "फ़ॉलो-अप जाँच" },
];

const WORKFLOW_MODULE_OPTIONS = [
  { key: "symptom_intake_and_guidance", en: "Symptom intake & RAG", hi: "लक्षण जानकारी व RAG" },
  { key: "appointment_scheduling_assist", en: "Live doctor & slot booking", hi: "लाइव डॉक्टर व स्लॉट" },
  { key: "clinic_faq_and_policy", en: "Clinic FAQs & policies", hi: "क्लिनिक FAQ व नीतियाँ" },
  { key: "medication_refill_request", en: "Refill-request handoff", hi: "दवा रिफिल हैंडऑफ़" },
  { key: "post_visit_followup", en: "Post-visit follow-up", hi: "फ़ॉलो-अप जाँच" },
  { key: "human_escalation", en: "Warm staff escalation", hi: "स्टाफ एस्केलेशन" },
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
                <button
                  type="button"
                  className="cv-button cv-button-quiet"
                  disabled={busyId !== null}
                  onClick={async () => {
                    setBusyId(`${item.id}-remind`);
                    try {
                      await apiRequest(`/escalations/${item.id}/send-followup-reminder`, token, { method: "POST" });
                      toast(hi ? "गैर-PHI फ़ॉलो-अप अनुस्मारक भेजा गया।" : "Non-PHI follow-up reminder sent to patient.", "success", { language });
                    } catch (err) {
                      toast(err?.message || (hi ? "अनुस्मारक भेजा नहीं जा सका।" : "Could not send reminder."), "error", { language });
                    } finally {
                      setBusyId(null);
                    }
                  }}
                >
                  {busyId === `${item.id}-remind` && <InlineSpinner />}
                  <CareIcon name="bell" size={14} /> {hi ? "फ़ॉलो-अप रिमाइंडर" : "Send follow-up reminder"}
                </button>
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
  const [activeTab, setActiveTab] = useState("config"); // config | intel_faq | simulator | readiness
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [simBusy, setSimBusy] = useState(false);
  const [simResult, setSimResult] = useState(null);
  const [simLang, setSimLang] = useState(language === "hi" ? "hi" : "en");
  const [config, setConfig] = useState(null);
  const [faqs, setFaqs] = useState([]);
  const [faqDraft, setFaqDraft] = useState(EMPTY_FAQ);
  const [editingFaqId, setEditingFaqId] = useState(null);
  const [metrics, setMetrics] = useState(null);
  const [faqGaps, setFaqGaps] = useState(null);
  const [draftModalOpen, setDraftModalOpen] = useState(false);
  const [faqDraftPreview, setFaqDraftPreview] = useState(null);
  const [generatingTopicKey, setGeneratingTopicKey] = useState(null);
  const [publishingDraft, setPublishingDraft] = useState(false);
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
      const [cfgRes, faqRes, metRes, gapRes, readRes, kbRes] = await Promise.allSettled([
        apiRequest(`/admin/pilot-config${querySuffix}`, token),
        apiRequest(`/admin/faqs${querySuffix}`, token),
        apiRequest(`/admin/pilot-metrics${querySuffix}`, token),
        apiRequest(`/admin/analytics/faq-gaps${querySuffix}`, token),
        apiRequest("/admin/readiness-status", token),
        apiRequest("/assistant/knowledge/status", token),
      ]);
      if (cfgRes.status === "fulfilled") setConfig(cfgRes.value);
      if (faqRes.status === "fulfilled") setFaqs(Array.isArray(faqRes.value) ? faqRes.value : []);
      if (metRes.status === "fulfilled") setMetrics(metRes.value);
      if (gapRes.status === "fulfilled") setFaqGaps(gapRes.value);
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
        agent_greeting_en: config.agent_greeting_en || "",
        agent_greeting_hi: config.agent_greeting_hi || "",
        default_language: config.default_language || "en",
        enabled_workflows_json: config.enabled_workflows_json || WORKFLOW_MODULE_OPTIONS.map((w) => w.key),
        saas_plan_tier: config.saas_plan_tier || "pilot_free",
        monthly_ai_session_quota: Number(config.monthly_ai_session_quota || 500),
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

  async function generateFaqDraftFromCluster(cluster) {
    if (!cluster) return;
    setGeneratingTopicKey(cluster.topic_key);
    try {
      const draft = await apiRequest("/admin/analytics/faq-gaps/draft", token, {
        method: "POST",
        body: JSON.stringify({
          topic_key: cluster.topic_key,
          category: cluster.category,
          sample_questions: (cluster.sample_questions || []).slice(0, 3),
          hospital_id: isPlatformAdmin && selectedHospitalId ? Number(selectedHospitalId) : undefined,
        }),
      });
      setFaqDraftPreview({
        topic_key: draft.topic_key || cluster.topic_key,
        category: draft.category || cluster.category || "general",
        question_en: draft.question_en || "",
        question_hi: draft.question_hi || "",
        answer_en: draft.answer_en || "",
        answer_hi: draft.answer_hi || "",
        is_public: true,
        is_active: true,
        generated_by: draft.generated_by || "deterministic_fallback",
      });
      setDraftModalOpen(true);
    } catch (err) {
      toast(err?.message || (hi ? "द्विभाषी FAQ ड्राफ़्ट तैयार नहीं हो सका।" : "Could not generate bilingual FAQ draft."), "error", { language });
    } finally {
      setGeneratingTopicKey(null);
    }
  }

  async function publishDraftFaq(event) {
    event.preventDefault();
    if (!faqDraftPreview) return;
    setPublishingDraft(true);
    try {
      await apiRequest("/admin/faqs", token, {
        method: "POST",
        body: JSON.stringify({
          hospital_id: isPlatformAdmin && selectedHospitalId ? Number(selectedHospitalId) : undefined,
          category: faqDraftPreview.category || "general",
          question_en: faqDraftPreview.question_en.trim(),
          question_hi: faqDraftPreview.question_hi.trim(),
          answer_en: faqDraftPreview.answer_en.trim(),
          answer_hi: faqDraftPreview.answer_hi.trim(),
          is_public: Boolean(faqDraftPreview.is_public),
          is_active: Boolean(faqDraftPreview.is_active),
        }),
      });
      toast(hi ? "समीक्षित द्विभाषी FAQ प्रकाशित किया गया।" : "Reviewed bilingual FAQ published to clinic FAQs.", "success", { language });
      setDraftModalOpen(false);
      setFaqDraftPreview(null);
      await loadTabData();
    } catch (err) {
      toast(err?.message || (hi ? "FAQ प्रकाशित नहीं हो सका।" : "Could not publish FAQ draft."), "error", { language });
    } finally {
      setPublishingDraft(false);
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

  function toggleWorkflowModule(key) {
    setConfig((prev) => {
      const current = new Set(prev.enabled_workflows_json || WORKFLOW_MODULE_OPTIONS.map((w) => w.key));
      if (current.has(key) && current.size > 1) current.delete(key);
      else current.add(key);
      return { ...prev, enabled_workflows_json: [...current] };
    });
  }

  async function runSimulator() {
    setSimBusy(true);
    try {
      const res = await apiRequest("/admin/voice-simulator/run", token, {
        method: "POST",
        body: JSON.stringify({
          hospital_id: isPlatformAdmin && selectedHospitalId ? Number(selectedHospitalId) : undefined,
          language: simLang,
        }),
      });
      setSimResult(res);
      toast(
        hi
          ? `सिमुलेशन पूर्ण: ${res.passed}/${res.total} परिदृश्य सफल।`
          : `Simulation complete: ${res.passed}/${res.total} scenarios passed.`,
        res.failed === 0 ? "success" : "warning",
        { language },
      );
      loadTabData();
    } catch (err) {
      toast(err?.message || (hi ? "सिमुलेशन विफल रहा।" : "Could not run voice simulator."), "error", { language });
    } finally {
      setSimBusy(false);
    }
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
          { id: "config", en: "Voice Studio & Checklist", hi: "वॉइस स्टूडियो व चेकलिस्ट" },
          {
            id: "intel_faq",
            en: faqGaps?.open_gaps_count
              ? `Clinic Intelligence & FAQ Ops (${faqGaps.open_gaps_count} gaps)`
              : `Clinic Intelligence & FAQ Ops (${faqs.length})`,
            hi: faqGaps?.open_gaps_count
              ? `क्लिनिक इंटेलिजेंस व FAQ संचालन (${faqGaps.open_gaps_count} अंतराल)`
              : `क्लिनिक इंटेलिजेंस व FAQ संचालन (${faqs.length})`,
          },
          { id: "simulator", en: "Voice Simulator", hi: "वॉइस सिम्युलेटर" },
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

          <div className="cv-voice-studio-box">
            <h3 style={{ margin: "0 0 8px", fontSize: "0.98rem" }}>
              🎙️ {hi ? "पर-क्लिनिक SaaS वॉइस एजेंट स्टूडियो" : "Per-Clinic SaaS Voice Agent Studio"}
            </h3>
            <p className="cv-subtle" style={{ marginTop: 0 }}>
              {hi
                ? "यह सेटिंग केवल इस अस्पताल के वॉइस सहायक को नियंत्रित करती है। रोगी बिलिंग Razorpay टेस्ट मोड में अलग रहती है।"
                : "Scoped strictly to this hospital's voice agent. Patient appointment billing remains isolated in Razorpay Test Mode."}
            </p>
            <div className="cv-form-row">
              <label>
                {hi ? "अभिवादन संदेश (EN)" : "Agent greeting (EN)"}
                <textarea rows={2} value={config.agent_greeting_en || ""} onChange={(e) => setConfig({ ...config, agent_greeting_en: e.target.value })} placeholder="Welcome to our clinic via CareVoice…" />
              </label>
              <label>
                {hi ? "अभिवादन संदेश (HI)" : "Agent greeting (HI)"}
                <textarea rows={2} value={config.agent_greeting_hi || ""} onChange={(e) => setConfig({ ...config, agent_greeting_hi: e.target.value })} placeholder="CareVoice के माध्यम से आपका स्वागत है…" />
              </label>
            </div>
            <div className="cv-form-row">
              <label>
                {hi ? "डिफ़ॉल्ट भाषा" : "Default language"}
                <select value={config.default_language || "en"} onChange={(e) => setConfig({ ...config, default_language: e.target.value })}>
                  <option value="en">English (en)</option>
                  <option value="hi">हिन्दी / Hinglish (hi)</option>
                </select>
              </label>
              <label>
                {hi ? "SaaS प्लान टियर (पायलट)" : "SaaS plan tier (clinic)"}
                <select value={config.saas_plan_tier || "pilot_free"} onChange={(e) => setConfig({ ...config, saas_plan_tier: e.target.value })}>
                  <option value="pilot_free">Pilot Free (Synthetic)</option>
                  <option value="clinic_starter">Clinic Starter</option>
                  <option value="clinic_growth">Clinic Growth</option>
                  <option value="enterprise_custom">Enterprise Custom</option>
                </select>
              </label>
              <label>
                {hi ? "मासिक AI सत्र कोटा" : "Monthly AI session quota"}
                <input type="number" min="50" max="500000" value={config.monthly_ai_session_quota ?? 500} onChange={(e) => setConfig({ ...config, monthly_ai_session_quota: e.target.value })} />
              </label>
            </div>
            <div style={{ marginTop: "8px" }}>
              <strong style={{ fontSize: "0.88rem" }}>{hi ? "सक्रिय वॉइस वर्कफ़्लो मॉड्यूल" : "Enabled voice workflow modules"}</strong>
              <div className="cv-check-grid">
                {WORKFLOW_MODULE_OPTIONS.map((wf) => (
                  <label key={wf.key} className="cv-checkbox-row">
                    <input
                      type="checkbox"
                      checked={(config.enabled_workflows_json || WORKFLOW_MODULE_OPTIONS.map((w) => w.key)).includes(wf.key)}
                      onChange={() => toggleWorkflowModule(wf.key)}
                    />
                    <span>{hi ? wf.hi : wf.en}</span>
                  </label>
                ))}
              </div>
            </div>
          </div>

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

      {!loading && activeTab === "intel_faq" && (
        <div className="cv-intel-stack">
          {/* Authoritative Escalation QA KPI Strip (consolidated, zero conflicting numbers) */}
          <div className="cv-pilot-kpi-grid cv-faq-ops-kpis" role="region" aria-label={hi ? "एस्केलेशन गुणवत्ता व FAQ संचालन KPI" : "Escalation QA and FAQ Ops KPIs"}>
            <div className="cv-kpi-tile">
              <small>{hi ? "औसत हैंडऑफ़ प्रतीक्षा" : "Avg Handoff Wait Time"}</small>
              <strong>
                {faqGaps?.average_handoff_wait_minutes != null
                  ? `${faqGaps.average_handoff_wait_minutes}m`
                  : metrics?.escalations?.avg_resolution_minutes != null
                    ? `${metrics.escalations.avg_resolution_minutes}m`
                    : "—"}
              </strong>
              <span>
                {faqGaps?.escalations_breakdown
                  ? `${faqGaps.escalations_breakdown.open} ${hi ? "खुले" : "open"} · ${faqGaps.escalations_breakdown.in_review} ${hi ? "समीक्षा में" : "in review"}`
                  : (hi ? "सक्रिय कतार" : "Active queue")}
              </span>
            </div>
            <div className="cv-kpi-tile">
              <small>{hi ? "एस्केलेशन समाधान दर" : "Resolution Rate"}</small>
              <strong>
                {faqGaps?.resolution_rate_percent != null
                  ? `${faqGaps.resolution_rate_percent}%`
                  : metrics?.escalations?.resolution_rate_percent != null
                    ? `${metrics.escalations.resolution_rate_percent}%`
                    : "—"}
              </strong>
              <span>
                {hi
                  ? `अधूरे (abandoned: ${faqGaps?.abandoned_count ?? metrics?.escalations?.abandoned ?? 0}) बाहर रखे गए`
                  : `Excludes abandoned (${faqGaps?.abandoned_count ?? metrics?.escalations?.abandoned ?? 0})`}
              </span>
            </div>
            <div className="cv-kpi-tile">
              <small>{hi ? "संदर्भ पूर्णता स्कोर" : "Context Completeness"}</small>
              <strong>
                {faqGaps?.context_completeness_score_percent != null
                  ? `${faqGaps.context_completeness_score_percent}%`
                  : "—"}
              </strong>
              <span>
                {hi
                  ? `${faqGaps?.total_escalations ?? metrics?.escalations?.total ?? 0} कुल एस्केलेशन`
                  : `${faqGaps?.total_escalations ?? metrics?.escalations?.total ?? 0} total escalations`}
              </span>
            </div>
            <div className="cv-kpi-tile">
              <small>{hi ? "खुले FAQ अंतराल" : "Open FAQ Gaps"}</small>
              <strong>{faqGaps?.open_gaps_count ?? 0}</strong>
              <span>
                {hi
                  ? `${faqGaps?.active_faqs_count ?? faqs.length} सक्रिय FAQ`
                  : `${faqGaps?.active_faqs_count ?? faqs.length} active FAQs`}
              </span>
            </div>
          </div>

          {/* Auto-FAQ Gap Detector */}
          <section className="cv-intel-section" aria-label={hi ? "दोहराए जाने वाले अनुत्तरित विषय" : "Recurring Unanswered Topics"}>
            <div className="cv-intel-head">
              <div>
                <h3 style={{ margin: 0, fontSize: "1rem" }}>
                  {hi ? "ऑटो-FAQ अंतराल पहचानकर्ता (गैर-PHI)" : "Auto-FAQ Gap Detector (PII-Scrubbed Topics)"}
                </h3>
                <p className="cv-subtle" style={{ margin: "4px 0 0" }}>
                  {hi
                    ? "ड्राफ़्ट कभी स्वतः प्रकाशित नहीं होते — प्रकाशित करने से पहले आप दोनों भाषाओं (EN + HI) की समीक्षा व संपादन करेंगे।"
                    : (faqGaps?.privacy_note || "Topic samples are deterministically scrubbed of PII/PHI; cluster counts below 5 are marked suppressed for privacy.")}
                </p>
              </div>
            </div>

            {!faqGaps?.clusters?.length ? (
              <p className="cv-subtle">
                {hi
                  ? "अभी पर्याप्त एस्केलेशन या अनुत्तरित प्रश्न नहीं मिले हैं।"
                  : "No recurring unanswered topics or escalation gaps detected yet."}
              </p>
            ) : (
              <div className="cv-gap-list">
                {faqGaps.clusters.map((cluster) => (
                  <article key={cluster.topic_key} className={`cv-gap-card ${cluster.covered_by_faq ? "covered" : "open-gap"}`}>
                    <div className="cv-gap-card-head">
                      <div style={{ minWidth: 0 }}>
                        <div className="cv-gap-badges">
                          <span className="cv-faq-cat">{cluster.category}</span>
                          <span className={`cv-badge ${cluster.covered_by_faq ? "cv-badge-routine" : "cv-badge-urgent"}`}>
                            {cluster.covered_by_faq
                              ? (hi ? "FAQ उपलब्ध" : "Covered")
                              : (hi ? "FAQ अंतराल" : "Gap Open")}
                          </span>
                          <span className="cv-badge" title={cluster.count_suppressed ? (hi ? "गोपनीयता हेतु <5 दमन" : "Privacy suppressed (<5)") : ""}>
                            {cluster.count_display} {hi ? "संकेत" : "signals"}
                          </span>
                        </div>
                        <strong className="cv-gap-title">{hi ? cluster.title_hi : cluster.title_en}</strong>
                      </div>
                      <button
                        type="button"
                        className="cv-button cv-button-secondary cv-gap-draft-btn"
                        disabled={generatingTopicKey !== null}
                        onClick={() => generateFaqDraftFromCluster(cluster)}
                      >
                        {generatingTopicKey === cluster.topic_key ? <InlineSpinner /> : <CareIcon name="clipboard" size={14} />}
                        <span>{hi ? "द्विभाषी FAQ ड्राफ़्ट बनाएँ" : "Generate Bilingual FAQ Draft"}</span>
                      </button>
                    </div>
                    {cluster.sample_questions?.length > 0 && (
                      <ul className="cv-gap-samples">
                        {cluster.sample_questions.map((sample, idx) => (
                          <li key={idx}>{sample}</li>
                        ))}
                      </ul>
                    )}
                  </article>
                ))}
              </div>
            )}
          </section>

          {/* Operational & AI Telemetry Snapshot (unified — no separate metrics tab) */}
          {metrics && (
            <section className="cv-intel-section" aria-label={hi ? "AI टेलीमेट्री व संचालन मेट्रिक्स" : "AI Telemetry & Operational Metrics"}>
              <div className="cv-alert cv-alert-warning" style={{ marginBottom: "14px", fontSize: "0.86rem" }}>
                {hi ? "केवल सिंथेटिक डेटा पायलट: समाधान दर में अधूरे/बंद (abandoned) ड्रॉप-ऑफ़ को 'हल' में नहीं गिना जाता।" : metrics.synthetic_data_notice}
              </div>
              <div className="cv-pilot-kpi-grid">
                <div className="cv-kpi-tile"><small>{hi ? "ऑनबोर्डिंग प्रगति" : "Onboarding"}</small><strong>{metrics.onboarding_progress?.completed}/{metrics.onboarding_progress?.total}</strong><span>{metrics.onboarding_progress?.percent}%</span></div>
                <div className="cv-kpi-tile"><small>{hi ? "कुल बुकिंग" : "Total bookings"}</small><strong>{metrics.appointments?.total}</strong><span>{metrics.appointments?.confirmed} confirmed · {metrics.appointments?.cancelled} cancelled</span></div>
                <div className="cv-kpi-tile"><small>{hi ? "बिलिंग चालान" : "Invoices"}</small><strong>{metrics.billing?.invoices_total}</strong><span>{metrics.billing?.invoices_paid} paid · {metrics.billing?.refunds_pending} refunds pending</span></div>
                <div className="cv-kpi-tile"><small>{hi ? "RAG ज्ञान आधार" : "RAG docs"}</small><strong>{metrics.knowledge_base?.active_documents}</strong><span>{metrics.knowledge_base?.total_chunks} chunks</span></div>
              </div>
              <div className="cv-public-dir-card" style={{ marginTop: "14px" }}>
                <h3 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>
                  {hi ? "AI वॉइस सत्र उपयोग, कोटा व विलंबता (गैर-PHI)" : "AI Voice Session Usage, Quota & Measured Latency (Zero-PHI)"}
                </h3>
                {metrics.ai_usage ? (
                  <>
                    <div className="cv-progress-track" style={{ marginBottom: "8px" }}>
                      <div className="cv-progress-fill" style={{ width: `${Math.min(100, metrics.ai_usage.quota_used_percent || 0)}%` }} />
                    </div>
                    <div className="cv-pilot-kpi-grid">
                      <div className="cv-kpi-tile"><small>{hi ? "मासिक उपयोग" : "Monthly sessions"}</small><strong>{metrics.ai_usage.sessions_this_month}/{metrics.ai_usage.monthly_quota}</strong><span>{metrics.ai_usage.saas_plan_tier} ({metrics.ai_usage.quota_used_percent}%)</span></div>
                      <div className="cv-kpi-tile"><small>{hi ? "औसत ट्राइएज समय" : "Avg triage latency"}</small><strong>{metrics.ai_usage.avg_triage_latency_ms != null ? `${metrics.ai_usage.avg_triage_latency_ms}ms` : "—"}</strong><span>{hi ? "नियम-आधारित गेट" : "Deterministic gate"}</span></div>
                      <div className="cv-kpi-tile"><small>{hi ? "औसत कुल विलंबता" : "Avg total latency"}</small><strong>{metrics.ai_usage.avg_total_latency_ms != null ? `${metrics.ai_usage.avg_total_latency_ms}ms` : "—"}</strong><span>LLM: {metrics.ai_usage.avg_llm_latency_ms != null ? `${metrics.ai_usage.avg_llm_latency_ms}ms` : "—"}</span></div>
                      <div className="cv-kpi-tile"><small>{hi ? "आपातकालीन गेट ट्रिगर" : "Emergency gate triggers"}</small><strong>{metrics.ai_usage.emergency_gate_triggers}</strong><span>{metrics.ai_usage.simulation_runs_this_month} sim runs</span></div>
                    </div>
                    <p className="cv-subtle" style={{ marginTop: "8px" }}>{metrics.ai_usage.telemetry_note}</p>
                  </>
                ) : (
                  <p className="cv-subtle">{hi ? "अभी कोई AI टेलीमेट्री उपलब्ध नहीं है।" : "No AI telemetry recorded yet."}</p>
                )}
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
            </section>
          )}

          {/* Published Clinic FAQs CRUD */}
          <section className="cv-intel-section" aria-label={hi ? "प्रकाशित क्लिनिक FAQ" : "Published Clinic FAQs"}>
            <h3 style={{ margin: "0 0 6px", fontSize: "1rem" }}>
              {hi ? `प्रकाशित क्लिनिक FAQ (${faqs.length})` : `Published Clinic FAQs (${faqs.length})`}
            </h3>
            <p className="cv-subtle" style={{ marginTop: 0 }}>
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
                    <option value="billing">Billing</option>
                    <option value="insurance">Insurance</option>
                    <option value="cancellation">Cancellation / Refund</option>
                    <option value="policy">Policy</option>
                    <option value="appointments">Appointments</option>
                    <option value="pharmacy">Pharmacy / Refills</option>
                    <option value="contact">Location / Contact</option>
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
          </section>
        </div>
      )}

      {!loading && activeTab === "simulator" && (
        <div>
          <p className="cv-subtle">
            {hi
              ? "लाइव सुरक्षा गेट, लाइव स्लॉट खोज, क्लिनिक FAQ, रिफिल इनकार और एस्केलेशन सारांश पर सुरक्षित सिंथेटिक परिदृश्य चलाएँ। कोई रोगी डेटा नहीं बदला जाता।"
              : "Run safe synthetic test scenarios against the live backend triage, RAG, slot-lookup, FAQ, refill-refusal, and warm-handoff pipeline. Zero patient rows are modified."}
          </p>
          <div className="cv-inline-actions" style={{ marginBottom: "14px" }}>
            <select className="cv-select" style={{ maxWidth: "160px" }} value={simLang} onChange={(e) => setSimLang(e.target.value)}>
              <option value="en">English (en)</option>
              <option value="hi">हिन्दी / Hinglish (hi)</option>
            </select>
            <button type="button" className="cv-button cv-button-primary" disabled={simBusy} onClick={runSimulator}>
              {simBusy && <InlineSpinner />}
              ▶ {hi ? "सिमुलेशन चलाएँ" : "Run 8 Safety & Workflow Scenarios"}
            </button>
          </div>
          {simResult && (
            <div>
              <div className={`cv-alert ${simResult.failed === 0 ? "cv-alert-success" : "cv-alert-warning"}`} style={{ marginBottom: "12px" }}>
                <strong>{simResult.passed}/{simResult.total} {hi ? "परिदृश्य सफल" : "scenarios passed"}</strong> · {simResult.synthetic_only_notice}
              </div>
              <div className="cv-simulator-grid">
                {simResult.results.map((r) => (
                  <article key={r.id} className={`cv-sim-card ${r.passed ? "pass" : "fail"}`}>
                    <div className="cv-public-dir-head">
                      <strong>{r.passed ? "✓" : "✕"} {r.title}</strong>
                      <span className={`cv-badge ${r.passed ? "cv-badge-routine" : "cv-badge-urgent"}`}>{r.latency_ms}ms</span>
                    </div>
                    <div className="cv-subtle" style={{ marginTop: "4px" }}>
                      Intent: <code>{r.actual_intent}</code> · Mode: <code>{r.engine_mode}</code> · Urgency: {r.urgency}
                    </div>
                    <div className="cv-subtle" style={{ marginTop: "2px" }}>
                      Citations: {r.citations_count} · Doctors: {r.doctors_found} · Open slots: {r.open_slots_found} · FAQs: {r.faqs_found}
                    </div>
                  </article>
                ))}
              </div>
            </div>
          )}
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

      {/* Centered Review & Publish Modal for Auto-FAQ Bilingual Draft (NEVER auto-published) */}
      <Modal
        isOpen={draftModalOpen && Boolean(faqDraftPreview)}
        onClose={() => { if (!publishingDraft) setDraftModalOpen(false); }}
        title={hi ? "द्विभाषी FAQ ड्राफ़्ट की समीक्षा व प्रकाशन" : "Review & Publish Bilingual FAQ Draft"}
        size="large"
        language={language}
      >
        {faqDraftPreview && (
          <form className="cv-form" onSubmit={publishDraftFaq}>
            <div className="cv-alert cv-alert-warning" style={{ marginBottom: "10px", fontSize: "0.85rem" }}>
              {hi
                ? `स्थिति: केवल ड्राफ़्ट (${faqDraftPreview.generated_by === "llm" ? "AI सहायक" : "निर्धारित टेम्पलेट"})। नीचे "प्रकाशित करें" पर क्लिक करने तक यह सार्वजनिक नहीं होगा।`
                : `Status: Draft only (${faqDraftPreview.generated_by === "llm" ? "LLM drafted" : "deterministic template"}). Nothing is published to hospital_faqs until you explicitly confirm below.`}
            </div>
            <div className="cv-form-row">
              <label>
                {hi ? "श्रेणी" : "Category"}
                <select
                  value={faqDraftPreview.category}
                  onChange={(e) => setFaqDraftPreview({ ...faqDraftPreview, category: e.target.value })}
                >
                  <option value="timings">Timings</option>
                  <option value="fees">Fees</option>
                  <option value="billing">Billing</option>
                  <option value="insurance">Insurance</option>
                  <option value="cancellation">Cancellation / Refund</option>
                  <option value="policy">Policy</option>
                  <option value="appointments">Appointments</option>
                  <option value="pharmacy">Pharmacy / Refills</option>
                  <option value="contact">Location / Contact</option>
                  <option value="general">General</option>
                </select>
              </label>
              <label className="cv-checkbox-row" style={{ alignSelf: "end" }}>
                <input
                  type="checkbox"
                  checked={Boolean(faqDraftPreview.is_public)}
                  onChange={(e) => setFaqDraftPreview({ ...faqDraftPreview, is_public: e.target.checked })}
                />
                <span>{hi ? "सार्वजनिक लैंडिंग पर दिखाएँ" : "Public on landing directory"}</span>
              </label>
            </div>
            <div className="cv-form-row">
              <label>
                Question (EN) *
                <input
                  required
                  minLength={3}
                  maxLength={300}
                  value={faqDraftPreview.question_en}
                  onChange={(e) => setFaqDraftPreview({ ...faqDraftPreview, question_en: e.target.value })}
                />
              </label>
              <label>
                प्रश्न (HI) *
                <input
                  required
                  minLength={3}
                  maxLength={300}
                  value={faqDraftPreview.question_hi}
                  onChange={(e) => setFaqDraftPreview({ ...faqDraftPreview, question_hi: e.target.value })}
                />
              </label>
            </div>
            <div className="cv-form-row">
              <label>
                Answer (EN) *
                <textarea
                  required
                  minLength={3}
                  maxLength={1500}
                  rows={4}
                  value={faqDraftPreview.answer_en}
                  onChange={(e) => setFaqDraftPreview({ ...faqDraftPreview, answer_en: e.target.value })}
                />
              </label>
              <label>
                उत्तर (HI) *
                <textarea
                  required
                  minLength={3}
                  maxLength={1500}
                  rows={4}
                  value={faqDraftPreview.answer_hi}
                  onChange={(e) => setFaqDraftPreview({ ...faqDraftPreview, answer_hi: e.target.value })}
                />
              </label>
            </div>
            <div className="cv-inline-actions" style={{ justifyContent: "flex-end", marginTop: "8px" }}>
              <button
                type="button"
                className="cv-button cv-button-quiet"
                disabled={publishingDraft}
                onClick={() => setDraftModalOpen(false)}
              >
                {hi ? "रद्द करें" : "Cancel"}
              </button>
              <button type="submit" className="cv-button cv-button-primary" disabled={publishingDraft}>
                {publishingDraft && <InlineSpinner />}
                {hi ? "क्लिनिक FAQ में प्रकाशित करें" : "Publish to Clinic FAQs"}
              </button>
            </div>
          </form>
        )}
      </Modal>
    </section>
  );
}
