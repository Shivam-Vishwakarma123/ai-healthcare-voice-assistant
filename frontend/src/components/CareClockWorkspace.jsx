import { useCallback, useEffect, useMemo, useState } from "react";
import { apiRequest } from "../services/api";
import CareIcon from "./CareIcons";
import Modal from "./Modal";
import WearableVitalsSyncCard, { sourceBadgeMeta } from "./WearableVitalsSyncCard";
import { InlineSpinner, SkeletonLoader, TopProgressBar } from "./Loaders";
import { useToast } from "./ToastProvider";

function formatISTDateTime(value, hi = false) {
  if (!value) return "—";
  try {
    return `${new Intl.DateTimeFormat(hi ? "hi-IN" : "en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "Asia/Kolkata",
    }).format(new Date(value))} IST`;
  } catch {
    return String(value);
  }
}

function formatCountdown(targetIso, nowMs) {
  const diffMs = new Date(targetIso).getTime() - nowMs;
  if (!Number.isFinite(diffMs) || diffMs <= 0) {
    return { overdue: true, days: 0, hours: 0, minutes: 0, seconds: 0, compact: "0m" };
  }
  const totalSec = Math.floor(diffMs / 1000);
  const days = Math.floor(totalSec / 86400);
  const hours = Math.floor((totalSec % 86400) / 3600);
  const minutes = Math.floor((totalSec % 3600) / 60);
  const seconds = totalSec % 60;
  const compact = days > 0 ? `${days}d ${hours}h ${minutes}m` : `${hours}h ${minutes}m ${seconds}s`;
  return { overdue: false, days, hours, minutes, seconds, compact };
}

function defaultReminderDatetimeLocal() {
  const d = new Date(Date.now() + 2 * 60 * 60 * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export default function CareClockWorkspace({ token, language = "en", onNavigate, onPrepAssistant }) {
  const hi = language === "hi";
  const toast = useToast();

  const [nowMs, setNowMs] = useState(() => Date.now());
  const [loading, setLoading] = useState(true);
  const [appointments, setAppointments] = useState([]);
  const [reminders, setReminders] = useState([]);
  const [overview, setOverview] = useState(null);
  const [vitals, setVitals] = useState([]);

  const [ackId, setAckId] = useState(null);
  const [escalatingVitalId, setEscalatingVitalId] = useState(null);
  const [reminderFilter, setReminderFilter] = useState("all");

  // Add self-reminder modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [savingReminder, setSavingReminder] = useState(false);
  const [remForm, setRemForm] = useState(() => ({
    reminder_type: "medication_adherence",
    scheduled_for: defaultReminderDatetimeLocal(),
    channel: "in_app",
    message_en: "",
    message_hi: "",
  }));
  const [remError, setRemError] = useState("");

  // Live 1-second IST ticking clock
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const loadData = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const [apptsRes, remRes, ovRes, vitRes] = await Promise.allSettled([
        apiRequest("/providers/appointments", token),
        apiRequest("/patient/reminders", token),
        apiRequest("/records/overview", token),
        apiRequest("/records/vitals", token),
      ]);
      if (apptsRes.status === "fulfilled") {
        const list = Array.isArray(apptsRes.value) ? apptsRes.value : apptsRes.value?.items || [];
        setAppointments(list);
      }
      if (remRes.status === "fulfilled") {
        setReminders(Array.isArray(remRes.value) ? remRes.value : []);
      }
      if (ovRes.status === "fulfilled") {
        setOverview(ovRes.value || null);
      }
      if (vitRes.status === "fulfilled") {
        setVitals(Array.isArray(vitRes.value) ? vitRes.value : []);
      }
    } catch (err) {
      toast(err?.message || (hi ? "केयर क्लॉक डेटा लोड नहीं हो सका।" : "Could not load Care Clock data."), "error", { language });
    } finally {
      setLoading(false);
    }
  }, [token, hi, language, toast]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Real-time SSE refresh hook
  useEffect(() => {
    const onLiveEvent = (event) => {
      const kind = event?.detail?.event;
      if (kind === "reminder_due" || kind === "vitals_anomaly" || kind === "appointment_updated") {
        loadData();
      }
    };
    window.addEventListener("carevoice:live-event", onLiveEvent);
    return () => window.removeEventListener("carevoice:live-event", onLiveEvent);
  }, [loadData]);

  const istClock = useMemo(() => {
    const nowDate = new Date(nowMs);
    return {
      time: new Intl.DateTimeFormat("en-IN", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: true,
        timeZone: "Asia/Kolkata",
      }).format(nowDate),
      date: new Intl.DateTimeFormat(hi ? "hi-IN" : "en-IN", {
        weekday: "long",
        day: "numeric",
        month: "long",
        year: "numeric",
        timeZone: "Asia/Kolkata",
      }).format(nowDate),
    };
  }, [nowMs, hi]);

  const nextAppointment = useMemo(() => {
    const future = appointments
      .filter((a) => (a.status === "scheduled" || a.status === "confirmed") && new Date(a.scheduled_for).getTime() > nowMs)
      .sort((a, b) => new Date(a.scheduled_for).getTime() - new Date(b.scheduled_for).getTime());
    return future[0] || null;
  }, [appointments, nowMs]);

  const countdown = useMemo(
    () => (nextAppointment ? formatCountdown(nextAppointment.scheduled_for, nowMs) : null),
    [nextAppointment, nowMs],
  );

  const dueCount = useMemo(
    () => reminders.filter((r) => r.status === "sent" || (r.status === "pending" && r.is_due)).length,
    [reminders],
  );

  const visibleReminders = useMemo(() => {
    if (reminderFilter === "due") {
      return reminders.filter((r) => r.status === "sent" || (r.status === "pending" && r.is_due));
    }
    if (reminderFilter === "upcoming") {
      return reminders.filter((r) => r.status === "pending" && !r.is_due);
    }
    if (reminderFilter === "done") {
      return reminders.filter((r) => r.status === "acknowledged");
    }
    return reminders;
  }, [reminders, reminderFilter]);

  const flaggedVitals = useMemo(
    () => vitals.filter((v) => v.anomaly_flagged === true),
    [vitals],
  );

  async function handleAcknowledge(reminderId) {
    setAckId(reminderId);
    try {
      const updated = await apiRequest(`/patient/reminders/${reminderId}/acknowledge`, token, { method: "POST" });
      setReminders((prev) => prev.map((r) => (r.id === reminderId ? updated : r)));
      toast(hi ? "अनुस्मारक पूर्ण चिह्नित किया गया।" : "Reminder marked done.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "अनुस्मारक अपडेट नहीं हो सका।" : "Could not acknowledge reminder."), "error", { language });
    } finally {
      setAckId(null);
    }
  }

  async function handleCreateReminder(event) {
    event.preventDefault();
    setRemError("");
    if (!remForm.message_en.trim() || remForm.message_en.trim().length < 3) {
      setRemError(hi ? "कम से कम 3 अक्षरों का अनुस्मारक संदेश दर्ज करें।" : "Enter a reminder message of at least 3 characters.");
      return;
    }
    if (!remForm.scheduled_for) {
      setRemError(hi ? "कृपया समय चुनें।" : "Please choose a reminder date and time.");
      return;
    }
    setSavingReminder(true);
    try {
      const isoDate = new Date(remForm.scheduled_for).toISOString();
      const created = await apiRequest("/patient/reminders", token, {
        method: "POST",
        body: JSON.stringify({
          reminder_type: remForm.reminder_type,
          scheduled_for: isoDate,
          channel: remForm.channel,
          message_en: remForm.message_en.trim(),
          ...(remForm.message_hi.trim() ? { message_hi: remForm.message_hi.trim() } : {}),
        }),
      });
      setReminders((prev) => [created, ...prev]);
      setModalOpen(false);
      setRemForm({
        reminder_type: "medication_adherence",
        scheduled_for: defaultReminderDatetimeLocal(),
        channel: "in_app",
        message_en: "",
        message_hi: "",
      });
      toast(hi ? "व्यक्तिगत अनुस्मारक जोड़ा गया।" : "Self-reminder added to your Care Clock.", "success", { language });
    } catch (err) {
      setRemError(err?.message || (hi ? "अनुस्मारक सहेजा नहीं जा सका।" : "Could not save reminder."));
    } finally {
      setSavingReminder(false);
    }
  }

  async function handleEscalateAnomaly(vital) {
    setEscalatingVitalId(vital.id);
    try {
      const linkedAppt = nextAppointment || overview?.past_appointments?.[0] || null;
      await apiRequest("/escalations", token, {
        method: "POST",
        body: JSON.stringify({
          ...(linkedAppt?.id ? { appointment_id: linkedAppt.id } : {}),
          source: "wearable_vitals",
          reason: "vitals_anomaly",
          urgency: "urgent",
          summary: `Wearable vitals anomaly (${vital.source}): ${vital.anomaly_reason || "Threshold alert"}. Requesting clinic callback review.`.slice(0, 950),
        }),
      });
      toast(hi ? "क्लिनिक स्टाफ को सूचित कर दिया गया।" : "Clinic staff notified for callback review.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "सूचना भेजी नहीं जा सकी।" : "Could not notify clinic staff."), "error", { language });
    } finally {
      setEscalatingVitalId(null);
    }
  }

  function handlePrepClick() {
    const context = nextAppointment
      ? `Help me prepare a short symptom checklist and questions for my upcoming visit (${nextAppointment.doctor_name || "doctor"}, ${formatISTDateTime(nextAppointment.scheduled_for, false)}).`
      : "Help me prepare questions and a symptom checklist before my next doctor visit.";
    if (onPrepAssistant) {
      onPrepAssistant(context);
    } else {
      onNavigate?.("Assistant");
    }
  }

  return (
    <div className="cv-careclock-workspace">
      <TopProgressBar active={loading || savingReminder} label={hi ? "केयर क्लॉक अपडेट हो रहा है…" : "Updating Care Clock…"} />

      <div className="cv-page-title">
        <div>
          <span className="eyebrow">{hi ? "रीयल-टाइम देखभाल" : "REAL-TIME CARE RHYTHM"}</span>
          <h1>{hi ? "केयर क्लॉक व वियरेबल" : "Care Clock & Wearables"}</h1>
          <p>
            {hi
              ? "लाइव IST घड़ी, अगली विज़िट का काउंटडाउन, फ़ॉलो-अप अनुस्मारक और स्मार्टवॉच वाइटल सिंक एक जगह।"
              : "Live IST clock, next visit countdown, post-visit & personal reminders, and idempotent smartwatch vitals sync."}
          </p>
        </div>
        <div className="cv-card-actions">
          <button type="button" className="cv-button cv-button-secondary" onClick={loadData} disabled={loading}>
            <CareIcon name="refresh" size={15} />
            <span>{hi ? "रीफ़्रेश" : "Refresh"}</span>
          </button>
          <button type="button" className="cv-button cv-button-primary" onClick={() => { setRemError(""); setModalOpen(true); }}>
            <CareIcon name="plus" size={15} />
            <span>{hi ? "अनुस्मारक जोड़ें" : "Add Self-Reminder"}</span>
          </button>
        </div>
      </div>

      {/* HERO: Live IST Clock & Next Visit Countdown */}
      <section className="cv-clock-hero" aria-label={hi ? "लाइव IST केयर क्लॉक" : "Live IST Care Clock"}>
        <div className="cv-clock-time-block">
          <span className="cv-clock-tz-pill">
            <CareIcon name="clock" size={13} />
            <span>Asia/Kolkata (IST)</span>
          </span>
          <div className="cv-clock-digits" aria-live="off">{istClock.time}</div>
          <div className="cv-clock-date">{istClock.date}</div>
        </div>

        <div className="cv-clock-countdown-block">
          {nextAppointment && countdown ? (
            <>
              <span className="cv-clock-next-label">
                {hi ? "अगला निर्धारित अपॉइंटमेंट" : "NEXT SCHEDULED VISIT"}
              </span>
              <div className="cv-clock-countdown-grid" role="timer" aria-label={`Countdown: ${countdown.compact}`}>
                <div><strong>{String(countdown.days).padStart(2, "0")}</strong><small>{hi ? "दिन" : "DAYS"}</small></div>
                <div><strong>{String(countdown.hours).padStart(2, "0")}</strong><small>{hi ? "घंटे" : "HRS"}</small></div>
                <div><strong>{String(countdown.minutes).padStart(2, "0")}</strong><small>{hi ? "मिनट" : "MIN"}</small></div>
                <div><strong>{String(countdown.seconds).padStart(2, "0")}</strong><small>{hi ? "सेकंड" : "SEC"}</small></div>
              </div>
              <p className="cv-clock-appt-meta">
                <strong>{nextAppointment.doctor_name || (hi ? "निर्धारित चिकित्सक" : "Assigned Doctor")}</strong>
                {" · "}
                {formatISTDateTime(nextAppointment.scheduled_for, hi)}
              </p>
              <div className="cv-card-actions">
                <button type="button" className="cv-button cv-button-primary" onClick={handlePrepClick}>
                  <CareIcon name="sparkles" size={15} />
                  <span>{hi ? "सहायक में तैयारी करें" : "Prep in Assistant"}</span>
                </button>
                <button type="button" className="cv-button cv-button-secondary" onClick={() => onNavigate?.("Appointments")}>
                  <CareIcon name="calendar" size={15} />
                  <span>{hi ? "अपॉइंटमेंट देखें" : "View Appointments"}</span>
                </button>
              </div>
            </>
          ) : (
            <>
              <span className="cv-clock-next-label">{hi ? "आगामी विज़िट" : "UPCOMING VISIT"}</span>
              <h2 className="cv-clock-empty-title">
                {hi ? "कोई आगामी अपॉइंटमेंट निर्धारित नहीं" : "No upcoming visit scheduled"}
              </h2>
              <p className="cv-subtle">
                {hi
                  ? "अपने क्लिनिक से लाइव 30-मिनट IST स्लॉट बुक करें या CareVoice सहायक से तैयारी करें।"
                  : "Book a live 30-minute IST slot with a verified doctor or prepare questions in the assistant."}
              </p>
              <div className="cv-card-actions">
                <button type="button" className="cv-button cv-button-primary" onClick={() => onNavigate?.("Find care")}>
                  <CareIcon name="search" size={15} />
                  <span>{hi ? "देखभाल खोजें" : "Find care"}</span>
                </button>
                <button type="button" className="cv-button cv-button-secondary" onClick={handlePrepClick}>
                  <CareIcon name="sparkles" size={15} />
                  <span>{hi ? "सहायक में तैयारी करें" : "Prep in Assistant"}</span>
                </button>
              </div>
            </>
          )}
        </div>
      </section>

      <div className="cv-careclock-grid">
        {/* Reminders Timeline */}
        <section className="cv-card cv-careclock-panel" aria-labelledby="clock-reminders-heading">
          <div className="cv-careclock-panel-head">
            <div>
              <h2 id="clock-reminders-heading">{hi ? "देखभाल व दवा अनुस्मारक" : "Care & Medication Reminders"}</h2>
              <p className="cv-subtle">
                {dueCount > 0
                  ? (hi ? `${dueCount} अनुस्मारक आपकी समीक्षा के लिए तैयार हैं।` : `${dueCount} reminder${dueCount === 1 ? "" : "s"} due for review.`)
                  : (hi ? "विज़िट के बाद +24 घंटे के चेक-इन और व्यक्तिगत अनुस्मारक।" : "Automated +24h post-visit check-ins and personal non-prescriptive reminders.")}
              </p>
            </div>
            <div className="cv-chip-row" role="tablist" aria-label={hi ? "अनुस्मारक फ़िल्टर" : "Filter reminders"}>
              {[
                { id: "all", label: hi ? "सभी" : "All" },
                { id: "due", label: hi ? `देय (${dueCount})` : `Due (${dueCount})` },
                { id: "upcoming", label: hi ? "आगामी" : "Upcoming" },
                { id: "done", label: hi ? "पूर्ण" : "Done" },
              ].map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={reminderFilter === tab.id}
                  className={`cv-filter-chip ${reminderFilter === tab.id ? "active" : ""}`}
                  onClick={() => setReminderFilter(tab.id)}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {loading ? (
            <SkeletonLoader lines={4} label={hi ? "अनुस्मारक लोड हो रहे हैं…" : "Loading reminders…"} compact />
          ) : visibleReminders.length === 0 ? (
            <div className="cv-security-empty">
              <CareIcon name="bell" size={18} />
              <p>
                {hi
                  ? "इस दृश्य में कोई अनुस्मारक नहीं है। पानी पीने, BP जाँच या दवा के समय के लिए स्वयं अनुस्मारक जोड़ें।"
                  : "No reminders in this filter. Add a personal reminder for hydration, BP checks, or pill timing."}
              </p>
            </div>
          ) : (
            <div className="cv-reminders-list">
              {visibleReminders.map((rem) => {
                const isDone = rem.status === "acknowledged";
                const badgeClass = isDone ? "cv-badge-success" : rem.is_overdue ? "cv-badge-danger" : rem.is_due ? "cv-badge-warning" : "cv-badge-info";
                const statusLabel = isDone
                  ? (hi ? "पूर्ण" : "Done")
                  : rem.is_overdue
                    ? (hi ? "अतिदेय" : "Overdue")
                    : rem.is_due
                      ? (hi ? "देय" : "Due now")
                      : (hi ? "आगामी" : "Scheduled");
                return (
                  <article key={rem.id} className={`cv-reminder-row ${rem.is_overdue ? "is-overdue" : rem.is_due ? "is-due" : ""}`}>
                    <div className="cv-reminder-meta">
                      <span className={`cv-badge ${badgeClass}`}>{statusLabel}</span>
                      <span className="cv-badge cv-badge-neutral">
                        {rem.reminder_type === "post_visit_checkin"
                          ? (hi ? "विज़िट के बाद" : "Post-visit")
                          : rem.reminder_type === "upcoming_appointment"
                            ? (hi ? "अपॉइंटमेंट" : "Visit")
                            : (hi ? "व्यक्तिगत / दवा" : "Personal / Adherence")}
                      </span>
                      <small className="cv-subtle">{formatISTDateTime(rem.scheduled_for, hi)}</small>
                    </div>
                    <p className="cv-reminder-msg">{hi ? rem.message_hi : rem.message_en}</p>
                    {!isDone && (
                      <div className="cv-reminder-actions">
                        <button
                          type="button"
                          className="cv-button cv-button-secondary"
                          disabled={ackId === rem.id}
                          onClick={() => handleAcknowledge(rem.id)}
                        >
                          {ackId === rem.id ? <InlineSpinner size={13} /> : <CareIcon name="check" size={14} />}
                          <span>{hi ? "पूर्ण चिह्नित करें" : "Mark Done"}</span>
                        </button>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>

        {/* Wearable Sync & Anomaly Alerts */}
        <div className="cv-careclock-side">
          <WearableVitalsSyncCard
            token={token}
            language={language}
            overview={overview}
            onSynced={loadData}
          />

          {flaggedVitals.length > 0 && (
            <section className="cv-card cv-careclock-panel" aria-labelledby="clock-anomalies-heading">
              <div className="cv-careclock-panel-head">
                <h2 id="clock-anomalies-heading">
                  <CareIcon name="alert" size={16} />{" "}
                  {hi ? "फ़्लैग किए गए वाइटल अलर्ट" : "Flagged Vital Alerts"}
                </h2>
                <span className="cv-badge cv-badge-danger">{flaggedVitals.length}</span>
              </div>
              <div className="cv-anomaly-list">
                {flaggedVitals.slice(0, 5).map((v) => (
                  <article key={v.id} className="cv-anomaly-item">
                    <div>
                      <div className="cv-reminder-meta">
                        <span className={`cv-badge ${sourceBadgeMeta(v.source, hi).cls}`}>
                          {sourceBadgeMeta(v.source, hi).label}
                        </span>
                        <small className="cv-subtle">{formatISTDateTime(v.recorded_at, hi)}</small>
                      </div>
                      <p className="cv-anomaly-reason">{v.anomaly_reason || (hi ? "सुरक्षा सीमा अलर्ट" : "Threshold alert")}</p>
                    </div>
                    <button
                      type="button"
                      className="cv-button cv-button-secondary"
                      disabled={escalatingVitalId === v.id}
                      onClick={() => handleEscalateAnomaly(v)}
                    >
                      {escalatingVitalId === v.id ? <InlineSpinner size={13} /> : <CareIcon name="headset" size={14} />}
                      <span>{hi ? "स्टाफ को सूचित करें" : "Notify Clinic Staff"}</span>
                    </button>
                  </article>
                ))}
              </div>
            </section>
          )}

          <section className="cv-card cv-careclock-panel" aria-labelledby="clock-recent-vitals-heading">
            <div className="cv-careclock-panel-head">
              <h2 id="clock-recent-vitals-heading">{hi ? "हालिया सिंक किए गए वाइटल्स" : "Recent Synced Vitals"}</h2>
              <button type="button" className="cv-button cv-button-quiet" onClick={() => onNavigate?.("Health records", { tab: "vitals" })}>
                <span>{hi ? "सभी देखें →" : "Full history →"}</span>
              </button>
            </div>
            {vitals.length === 0 ? (
              <p className="cv-subtle" style={{ margin: 0 }}>
                {hi ? "अभी कोई वियरेबल रीडिंग सिंक नहीं हुई है। ऊपर 'सिमुलेट' बटन आज़माएँ।" : "No wearable readings synced yet. Try 'Simulate Wearable Sync' above."}
              </p>
            ) : (
              <div className="cv-vitals-compact-list">
                {vitals.slice(0, 6).map((v) => {
                  const badge = sourceBadgeMeta(v.source, hi);
                  return (
                    <div key={v.id} className={`cv-vitals-compact-row ${v.anomaly_flagged ? "is-flagged" : ""}`}>
                      <div className="cv-vitals-compact-main">
                        <span className={`cv-badge ${badge.cls}`}>{badge.label}</span>
                        <span>
                          {v.spo2 != null ? `SpO2 ${v.spo2}% ` : ""}
                          {v.heart_rate != null ? `· HR ${v.heart_rate} ` : ""}
                          {v.bp_systolic != null ? `· BP ${v.bp_systolic}/${v.bp_diastolic ?? "—"} ` : ""}
                          {v.blood_glucose != null ? `· Glu ${v.blood_glucose}` : ""}
                        </span>
                      </div>
                      <small className="cv-subtle">{formatISTDateTime(v.recorded_at, hi)}</small>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      </div>

      {/* ModalPortal: Add Personal Self-Reminder */}
      <Modal
        isOpen={modalOpen}
        onClose={() => { if (!savingReminder) setModalOpen(false); }}
        title={hi ? "व्यक्तिगत देखभाल अनुस्मारक जोड़ें" : "Add Personal Self-Reminder"}
        size="small"
        language={language}
        footer={
          <div className="cv-card-actions">
            <button type="button" className="cv-button cv-button-secondary" disabled={savingReminder} onClick={() => setModalOpen(false)}>
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button type="submit" form="cv-self-reminder-form" className="cv-button cv-button-primary" disabled={savingReminder}>
              {savingReminder && <InlineSpinner size={13} />}
              <span>{hi ? "अनुस्मारक सहेजें" : "Save Reminder"}</span>
            </button>
          </div>
        }
      >
        <form id="cv-self-reminder-form" className="cv-security-form" onSubmit={handleCreateReminder}>
          <p className="cv-subtle" style={{ margin: 0 }}>
            {hi
              ? "पानी, BP जाँच या डॉक्टर द्वारा निर्धारित दवा के समय के लिए गैर-चिकित्सकीय व्यक्तिगत अनुस्मारक।"
              : "Non-prescriptive personal reminder for hydration, BP checks, or clinician-prescribed medication times."}
          </p>
          <label className="cv-security-field">
            <span>{hi ? "श्रेणी" : "Type"}</span>
            <select
              className="cv-input"
              value={remForm.reminder_type}
              onChange={(e) => setRemForm((prev) => ({ ...prev, reminder_type: e.target.value }))}
            >
              <option value="medication_adherence">{hi ? "दवा / दैनिक स्वास्थ्य दिनचर्या" : "Medication / Daily Routine"}</option>
              <option value="post_visit_checkin">{hi ? "फ़ॉलो-अप चेक-इन" : "Follow-up Check-In"}</option>
              <option value="upcoming_appointment">{hi ? "आगामी अपॉइंटमेंट तैयारी" : "Upcoming Visit Prep"}</option>
            </select>
          </label>
          <label className="cv-security-field">
            <span>{hi ? "तिथि व समय" : "Date & time"}</span>
            <input
              type="datetime-local"
              className="cv-input"
              required
              value={remForm.scheduled_for}
              onChange={(e) => setRemForm((prev) => ({ ...prev, scheduled_for: e.target.value }))}
            />
          </label>
          <label className="cv-security-field">
            <span>{hi ? "संदेश (अंग्रेज़ी)" : "Reminder message"}</span>
            <input
              type="text"
              className="cv-input"
              maxLength={600}
              required
              placeholder={hi ? "जैसे, शाम को BP जाँचें व पानी पिएँ" : "e.g., Check evening BP and drink water"}
              value={remForm.message_en}
              onChange={(e) => setRemForm((prev) => ({ ...prev, message_en: e.target.value }))}
            />
          </label>
          <label className="cv-security-field">
            <span>{hi ? "संदेश (हिंदी — वैकल्पिक)" : "Hindi message (optional)"}</span>
            <input
              type="text"
              className="cv-input"
              maxLength={600}
              placeholder="शाम को BP जाँचें और पानी पिएँ"
              value={remForm.message_hi}
              onChange={(e) => setRemForm((prev) => ({ ...prev, message_hi: e.target.value }))}
            />
          </label>
          {remError && (
            <div className="cv-alert cv-alert-danger" role="alert">
              <CareIcon name="alert" size={15} />
              <span>{remError}</span>
            </div>
          )}
        </form>
      </Modal>
    </div>
  );
}
