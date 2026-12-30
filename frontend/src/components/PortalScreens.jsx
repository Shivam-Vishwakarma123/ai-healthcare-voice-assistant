import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import PublicTriage from "./PublicTriage";
import Modal from "./Modal";
import ModalPortal from "./ModalPortal";
import ProviderDetailModal from "./ProviderDetailModal";
import AppointmentHistoryModal from "./AppointmentHistoryModal";
import AppointmentRescheduleModal from "./AppointmentRescheduleModal";
import AppointmentReceiptModal from "./AppointmentReceiptModal";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import { useAnimatedNumber } from "../hooks/useAnimatedNumber";
import { AlertIcon, PhoneIcon, RefreshIcon, SparklesIcon } from "./NavIcons";
import { CareIcon } from "./CareIcons";
import { apiDownloadBlob, apiRequest, formatMoney } from "../services/api";
import { formatDoctorName } from "../utils/formatters";
import { formatHospitalPostal, resolveDirectionsUrl } from "../utils/directions";
import { safeDownloadName, safeHttpUrl } from "../services/roleAccess";
import { createIdempotencyKey, formatAppointmentDatePart, formatAppointmentDateTime, getISTDate } from "../services/appointments";
import { getAppointmentPaymentAction, getAppointmentPaymentState } from "../services/appointmentPayments";
import NotificationContactForm from "./NotificationContactForm";
import LocationSearchBar from "./LocationSearchBar";
import HospitalGeoEditor from "./HospitalGeoEditor";
import { useToast } from "./ToastProvider";
import {
  InlineSpinner,
  PageLoader,
  SkeletonDirectoryGrid,
  SkeletonLoader,
  SkeletonRowList,
  TopProgressBar,
} from "./Loaders";

const ClinicModeBadge = lazy(() =>
  import("./ClinicPilotHub").then((mod) => ({ default: mod.ClinicModeBadge })),
);
const EscalationQueuePanel = lazy(() =>
  import("./ClinicPilotHub").then((mod) => ({ default: mod.EscalationQueuePanel })),
);
const ClinicPilotHub = lazy(() => import("./ClinicPilotHub"));
const PatientDashboard = lazy(() =>
  import("./PatientDashboard").then((mod) => ({ default: mod.PatientDashboard })),
);
const PatientHealthProfile = lazy(() => import("./PatientHealthProfile"));

function formatSyncLabel(date, hi) {
  if (!date) return "";
  const formatted = new Intl.DateTimeFormat(hi ? "hi-IN" : "en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Kolkata",
  }).format(date);
  return hi ? `अंतिम अपडेट: ${formatted} IST` : `Last updated ${formatted} IST`;
}

// Standardized portal page header rendering eyebrow category, primary heading, description, and action button.
export function ScreenTitle({ eyebrow = "CAREVOICE PORTAL", title, description, action }) {
  return (
    <div className="cv-page-title">
      <div>
        <span className="eyebrow">{eyebrow}</span>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {action}
    </div>
  );
}

// Visual placeholder rendered when a query or list returns zero records with actionable CTA.
export function EmptyState({ icon = "◇", title, description, action }) {
  return (
    <div className="cv-empty">
      <span aria-hidden="true">{icon}</span>
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  );
}

// Accessible loading placeholder with shimmer skeleton.
function LoadingState({ label = "Loading…" }) {
  return (
    <div className="cv-loading" role="status" style={{ display: "block", minHeight: "auto" }}>
      <SkeletonLoader lines={3} label={label} />
    </div>
  );
}

function localizeMatchReason(reason, language) {
  if (language !== "hi") return reason;
  if (reason.startsWith("Specialty matches: ")) return `विशेषज्ञता मेल खाती है: ${reason.slice("Specialty matches: ".length)}`;
  if (reason === "Specialty does not match the requested criteria") return "विशेषज्ञता अनुरोधित मानदंड से मेल नहीं खाती";
  if (reason.startsWith("Located in ")) return `स्थान: ${reason.slice("Located in ".length)}`;
  if (reason.startsWith("No matching hospital location for ")) return `अस्पताल का स्थान ${reason.slice("No matching hospital location for ".length)} से मेल नहीं खाता`;
  if (reason.startsWith("Supports ")) return `समर्थित भाषा: ${reason.slice("Supports ".length)}`;
  if (reason.endsWith(" is not listed as a supported language")) return `${reason.slice(0, -" is not listed as a supported language".length)} समर्थित भाषाओं में सूचीबद्ध नहीं है`;
  const consultation = reason.match(/^(Offers |)(in person|online|phone)( consultations?| consultation is not listed)$/);
  if (consultation) {
    const label = consultation[2] === "in person" ? "व्यक्तिगत" : consultation[2] === "online" ? "ऑनलाइन" : "फ़ोन पर";
    return consultation[1] ? `${label} परामर्श उपलब्ध है` : `${label} परामर्श सूचीबद्ध नहीं है`;
  }
  return reason;
}

// Expandable inline drawer displaying clinician or hospital profile details, verified degrees, and hours.
function ProviderInlineDetails({ type, detail, loading, error, onRetry, language }) {
  const hi = language === "hi";
  if (loading) return <LoadingState label={hi ? "विवरण लोड हो रहे हैं…" : "Loading details…"} />;
  if (error) {
    return (
      <div className="cv-provider-inline-error" role="alert">
        <p>{error}</p>
        <button className="cv-button cv-button-quiet" type="button" onClick={onRetry}>{hi ? "फिर कोशिश करें" : "Retry"}</button>
      </div>
    );
  }
  if (!detail) return <p className="cv-subtle">{hi ? "विवरण उपलब्ध नहीं हैं।" : "Details are not available."}</p>;

  if (type === "doctors") {
    const qualifications = detail.qualifications || [];
    const schedules = (detail.schedules || []).filter((item) => item.is_active);
    return (
      <div className="cv-provider-inline-content">
        <p>{detail.bio || detail.specialty}</p>
        <dl>
          <div><dt>{hi ? "विशेषताएँ" : "Specialties"}</dt><dd>{(detail.specialties || [detail.specialty]).join(", ")}</dd></div>
          <div><dt>{hi ? "अनुभव" : "Experience"}</dt><dd>{hi ? `${detail.experience_years} वर्ष` : `${detail.experience_years} years`}</dd></div>
          <div><dt>{hi ? "परामर्श शुल्क" : "Consultation fee"}</dt><dd>{formatMoney(detail.fee_minor)}</dd></div>
          <div><dt>{hi ? "भाषाएँ" : "Languages"}</dt><dd>{(detail.languages || []).join(", ") || "—"}</dd></div>
          <div><dt>{hi ? "परामर्श प्रकार" : "Consultation types"}</dt><dd>{(detail.consultation_types || []).map((item) => item.replaceAll("_", " ")).join(", ") || "—"}</dd></div>
        </dl>
        <h4>{hi ? "योग्यताएँ" : "Qualifications"}</h4>
        {qualifications.length ? <ul>{qualifications.map((item) => <li key={item.id}>{item.degree} · {item.institution} · {item.verification_status}</li>)}</ul> : <p className="cv-subtle">{hi ? "कोई प्रकाशित योग्यता नहीं है।" : "No qualifications have been published."}</p>}
        <h4>{hi ? "उपलब्धता" : "Availability"}</h4>
        {schedules.length ? <ul>{schedules.map((item) => <li key={item.id}>{["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][item.day_of_week]} · {item.starts_at.slice(0, 5)}–{item.ends_at.slice(0, 5)} ({item.timezone}) · {item.consultation_type.replaceAll("_", " ")}</li>)}</ul> : <p className="cv-subtle">{hi ? "कोई समय-सारणी प्रकाशित नहीं है।" : "No availability has been published."}</p>}
      </div>
    );
  }

  return (
    <div className="cv-provider-inline-content">
      <p>{detail.description || (hi ? "विवरण उपलब्ध नहीं हैं।" : "No additional description has been provided.")}</p>
      <dl>
        <div><dt>{hi ? "पता" : "Address"}</dt><dd>{detail.address || "—"}</dd></div>
        <div><dt>{hi ? "फ़ोन" : "Phone"}</dt><dd>{detail.phone ? <a href={`tel:${detail.phone}`}>{detail.phone}</a> : "—"}</dd></div>
        <div><dt>{hi ? "वेबसाइट" : "Website"}</dt><dd>{safeHttpUrl(detail.website) ? <a href={safeHttpUrl(detail.website)} target="_blank" rel="noopener noreferrer">{detail.website}</a> : "—"}</dd></div>
        <div><dt>{hi ? "विभाग" : "Departments"}</dt><dd>{detail.departments || "—"}</dd></div>
      </dl>
    </div>
  );
}

// Queries backend availability engine and renders selectable IST appointment time slot buckets.
function AppointmentSlotPicker({ token, doctorId, consultationType, value, onChange, language }) {
  const [day, setDay] = useState(() => getISTDate(1));
  const [slots, setSlots] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const hi = language === "hi";

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    apiRequest(`/providers/doctors/${doctorId}/available-slots?${new URLSearchParams({ day, consultation_type: consultationType })}`, token)
      .then((results) => {
        if (active) setSlots(results);
      })
      .catch((reason) => {
        if (active) {
          setSlots([]);
          setError(reason?.message || (hi ? "समय उपलब्ध नहीं हो सके।" : "Available times could not be loaded."));
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [doctorId, day, consultationType, token]);

  return (
    <>
      <label>{hi ? "तारीख (IST)" : "Date (IST)"}<input required type="date" min={getISTDate()} value={day} onChange={(event) => { setDay(event.target.value); onChange(""); }} /></label>
      <div className="cv-slot-picker-group">
        <span className="cv-field-label">{hi ? "उपलब्ध समय (IST)" : "Available time slots (IST)"}</span>
        <input type="hidden" required value={value} readOnly />
        {loading && <div className="cv-slot-grid" aria-busy="true">{Array.from({ length: 6 }).map((_, i) => <span key={i} className="cv-skeleton cv-slot-skeleton" aria-hidden="true" />)}</div>}
        {!loading && !error && slots.length > 0 && (
          <div className="cv-slot-grid" role="group" aria-label={hi ? "उपलब्ध अपॉइंटमेंट स्लॉट" : "Available appointment slots"}>
            {slots.map((slot) => {
              const selected = value === slot.scheduled_for;
              const timeLabel = new Intl.DateTimeFormat(hi ? "hi-IN" : "en-IN", {
                hour: "2-digit",
                minute: "2-digit",
                hour12: true,
                timeZone: "Asia/Kolkata",
              }).format(new Date(slot.scheduled_for));
              return (
                <button
                  key={slot.scheduled_for}
                  type="button"
                  aria-pressed={selected}
                  className={`cv-slot-pill ${selected ? "active" : ""}`}
                  onClick={() => onChange(slot.scheduled_for)}
                >
                  {timeLabel}
                </button>
              );
            })}
          </div>
        )}
      </div>
      {loading && <p className="cv-subtle" role="status">{hi ? "प्रकाशित समय-सारणी से उपलब्धता जाँची जा रही है…" : "Checking the clinician’s published availability…"}</p>}
      {!loading && !error && slots.length === 0 && <p className="cv-subtle">{hi ? "इस तारीख को कोई समय उपलब्ध नहीं है। दूसरी तारीख चुनें।" : "No slots are available on this date. Choose another date."}</p>}
      {error && <p className="cv-error" role="alert">{error}</p>}
    </>
  );
}

// In-place alert banner displaying data retrieval failures with optional retry trigger.
function InlineError({ message, onRetry }) {
  if (!message) return null;
  return (
    <div className="cv-error" role="alert">
      <div><strong>We couldn’t load this information.</strong><p>{message}</p></div>
      {onRetry && <button className="cv-button cv-button-quiet" onClick={onRetry}>Try again</button>}
    </div>
  );
}

// Deterministic Emergency & Safety Pre-Screening page (zero LLM/hallucination) with 1-click AI & directory handoffs.
export function TriagePage({ language = "en", onNavigate, onAskAssistant, onExploreSpecialty, onBookDoctor }) {
  const hi = language === "hi";
  return (
    <>
      <ScreenTitle
        eyebrow={hi ? "नियम-आधारित सुरक्षा जाँच" : "DETERMINISTIC SAFETY PRE-SCREENING"}
        title={hi ? "आप कैसा महसूस कर रहे हैं?" : "How are you feeling?"}
        description={hi
          ? "तत्काल, नियम-आधारित आपातकालीन जाँच (बिना LLM)। परिणाम से सीधे CareVoice AI सहायक या सत्यापित डॉक्टर पर जाएँ।"
          : "Immediate, rule-based emergency & safety pre-screening (zero LLM). Hand off in one click to CareVoice AI Assistant or a verified doctor."}
      />
      <div className="cv-triage-layout">
        <PublicTriage
          authenticated
          language={language}
          onNavigate={onNavigate}
          onAskAssistant={onAskAssistant}
          onExploreSpecialty={onExploreSpecialty}
          onBookDoctor={onBookDoctor}
        />
        <aside className="cv-triage-aside" aria-label={hi ? "आपातकालीन सहायता एवं अगला कदम" : "Emergency help and next steps"}>
          <section className="cv-card cv-emergency-card" aria-labelledby="cv-triage-emergency-title">
            <div className="cv-emergency-card-head">
              <span className="cv-emergency-icon-badge" aria-hidden="true"><AlertIcon size={20} /></span>
              <div>
                <h2 id="cv-triage-emergency-title">{hi ? "आपातकालीन सहायता चाहिए?" : "Need emergency help?"}</h2>
                <p>{hi ? "यदि तत्काल खतरा हो सकता है तो ऑनलाइन जवाब की प्रतीक्षा न करें।" : "Do not wait for an online response if you may be in immediate danger."}</p>
              </div>
            </div>
            <div className="cv-emergency-hotline-list">
              <a className="cv-emergency-hotline" href="tel:112">
                <PhoneIcon size={15} />
                <span>{hi ? "112 पर कॉल करें (राष्ट्रीय)" : "Call 112 (National)"}</span>
              </a>
              <a className="cv-emergency-hotline" href="tel:108">
                <PhoneIcon size={15} />
                <span>{hi ? "एम्बुलेंस 108" : "Ambulance 108"}</span>
              </a>
              <a className="cv-helpline-mental" href="tel:14416">
                <PhoneIcon size={15} />
                <span>{hi ? "टेली-मानस 14416 (24×7)" : "Tele-MANAS 14416 (24×7)"}</span>
              </a>
            </div>
          </section>

          <section className="cv-card cv-assistant-handoff-card" aria-labelledby="cv-triage-next-title">
            <div className="cv-assistant-handoff-head">
              <span className="cv-assistant-icon-badge" aria-hidden="true"><SparklesIcon size={18} /></span>
              <h2 id="cv-triage-next-title">{hi ? "आपातकालीन लक्षण नहीं हैं?" : "No urgent red flags?"}</h2>
            </div>
            <p>
              {hi
                ? "गैर-आपातकालीन स्वास्थ्य शिक्षा, स्रोत उद्धरण और डॉक्टर मिलान के लिए समर्पित CareVoice AI सहायक खोलें।"
                : "Open the dedicated CareVoice AI Assistant for cited health education, voice chat, and doctor matching."}
            </p>
            <button
              type="button"
              className="cv-button cv-button-primary cv-full cv-cta-btn"
              onClick={() => onNavigate?.("Assistant")}
            >
              <span>{hi ? "CareVoice सहायक खोलें" : "Open CareVoice Assistant"}</span>
              <span className="cv-cta-arrow" aria-hidden="true">→</span>
            </button>
          </section>

          <p className="cv-triage-disclaimer-muted">
            {hi ? "यह जाँच आपातकाल को खारिज नहीं कर सकती। देखभाल के लिए योग्य चिकित्सक से संपर्क करें।" : "This safety checker cannot rule out an emergency. Contact a qualified clinician for care."}
          </p>
        </aside>
      </div>
    </>
  );
}

// Real-time activity notifications feed tracking appointments, billing receipts, and contact channels.
export function NotificationsPage({ token, user, onUserUpdated, onUnreadChange, language = "en" }) {
  const toast = useToast();
  const [notifications, setNotifications] = useState([]);
  const [reminders, setReminders] = useState([]);
  const [ackReminderId, setAckReminderId] = useState(null);
  const [unreadCount, setUnreadCount] = useState(0);
  const [filter, setFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState("");
  const hi = language === "hi";
  const isPatient = user?.role === "patient";

  const loadNotifications = useCallback(async () => {
    if (!token) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      if (filter === "reminders" && isPatient) {
        const remRows = await apiRequest("/patient/reminders", token);
        setReminders(Array.isArray(remRows) ? remRows : []);
        return;
      }
      const params = new URLSearchParams({ limit: "50", offset: "0" });
      if (filter === "unread") {
        params.set("unread_only", "true");
      } else if (filter !== "all") {
        params.set("category", filter);
      }
      const response = await apiRequest(`/notifications/me?${params.toString()}`, token);
      const items = Array.isArray(response?.items) ? response.items : [];
      const nextUnread = typeof response?.unread_count === "number"
        ? response.unread_count
        : items.filter((n) => !n.is_read).length;
      setNotifications(items);
      setUnreadCount(nextUnread);
      onUnreadChange?.(nextUnread);
      if (isPatient) {
        apiRequest("/patient/reminders", token)
          .then((rows) => setReminders(Array.isArray(rows) ? rows : []))
          .catch(() => {});
      }
    } catch (err) {
      const msg = err?.message || (hi ? "सूचनाएँ लोड नहीं हो सकीं।" : "Could not load notifications.");
      setError(msg);
      toast(msg, "error", { language, action: { label: hi ? "पुनः प्रयास" : "Retry", onClick: loadNotifications } });
    } finally {
      setLoading(false);
    }
  }, [token, filter, hi, language, onUnreadChange, toast]);

  useEffect(() => {
    loadNotifications();
  }, [loadNotifications]);

  const { lastUpdated, refreshing, triggerRefresh } = useAutoRefresh(loadNotifications, 30000, Boolean(token));

  useEffect(() => {
    const onLiveEvent = (event) => {
      const kind = event?.detail?.event;
      if (kind === "notification_created" || kind === "reminder_due" || kind === "vitals_anomaly") {
        loadNotifications();
      }
    };
    window.addEventListener("carevoice:live-event", onLiveEvent);
    return () => window.removeEventListener("carevoice:live-event", onLiveEvent);
  }, [loadNotifications]);

  async function markAsRead(notificationId) {
    setBusyId(`read-${notificationId}`);
    try {
      const updated = await apiRequest(`/notifications/${notificationId}/read`, token, { method: "PATCH" });
      setNotifications((current) => {
        const next = current.map((item) => (item.id === notificationId ? updated : item));
        return filter === "unread" ? next.filter((item) => !item.is_read) : next;
      });
      setUnreadCount((prev) => {
        const nextVal = Math.max(0, prev - 1);
        onUnreadChange?.(nextVal);
        return nextVal;
      });
    } catch (err) {
      toast(err?.message || (hi ? "अद्यतन विफल रहा।" : "Could not mark notification as read."), "error", { language });
    } finally {
      setBusyId(null);
    }
  }

  async function markAllRead() {
    if (unreadCount === 0) return;
    setBusyId("read-all");
    try {
      await apiRequest("/notifications/read-all", token, { method: "POST" });
      setNotifications((current) => {
        if (filter === "unread") return [];
        const nowIso = new Date().toISOString();
        return current.map((item) => ({ ...item, is_read: true, read_at: item.read_at || nowIso }));
      });
      setUnreadCount(0);
      onUnreadChange?.(0);
      toast(hi ? "सभी सूचनाएँ पठित चिह्नित की गईं।" : "All notifications marked as read.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "सूचनाएँ अपडेट नहीं हो सकीं।" : "Could not mark all notifications as read."), "error", { language });
    } finally {
      setBusyId(null);
    }
  }

  async function acknowledgeReminder(reminderId) {
    if (!reminderId || ackReminderId !== null) return;
    setAckReminderId(reminderId);
    try {
      const updated = await apiRequest(`/patient/reminders/${reminderId}/acknowledge`, token, { method: "POST" });
      setReminders((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      toast(hi ? "अनुस्मारक पूर्ण चिह्नित किया गया।" : "Care reminder acknowledged.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "अनुस्मारक अपडेट नहीं हो सका।" : "Could not acknowledge reminder."), "error", { language });
    } finally {
      setAckReminderId(null);
    }
  }

  const filterChips = [
    { id: "all", label: hi ? "सभी" : "All" },
    { id: "unread", label: hi ? `अपाठित (${unreadCount})` : `Unread (${unreadCount})` },
    ...(isPatient ? [{ id: "reminders", label: hi ? `अनुस्मारक (${reminders.filter((r) => r.status === "sent" || r.status === "pending").length})` : `Reminders (${reminders.filter((r) => r.status === "sent" || r.status === "pending").length})` }] : []),
    { id: "appointments", label: hi ? "अपॉइंटमेंट" : "Appointments" },
    { id: "billing", label: hi ? "बिलिंग" : "Billing" },
    { id: "clinical", label: hi ? "क्लिनिकल" : "Clinical" },
    { id: "escalation", label: hi ? "एस्केलेशन" : "Escalations" },
  ];

  return (
    <>
      <TopProgressBar active={loading || refreshing || busyId !== null} label={hi ? "सूचनाएँ लोड हो रही हैं…" : "Refreshing notifications…"} />
      <ScreenTitle
        title={hi ? "सूचनाएँ" : "Notifications"}
        description={hi ? "आपकी देखभाल, अपॉइंटमेंट और बिलिंग से जुड़े वास्तविक समय के अपडेट।" : "Real-time updates, reminders, and activity receipts for your care."}
        action={
          <div className="cv-utility-toolbar">
            <span className="cv-sync-meta">{formatSyncLabel(lastUpdated, hi)}</span>
            {unreadCount > 0 && (
              <button
                type="button"
                className="cv-button cv-button-quiet"
                onClick={markAllRead}
                disabled={busyId === "read-all" || loading}
              >
                {busyId === "read-all" && <InlineSpinner />}
                {hi ? "सभी पठित करें" : "Mark all read"}
              </button>
            )}
            <button
              type="button"
              className="cv-refresh-btn"
              onClick={() => triggerRefresh()}
              disabled={loading || refreshing}
            >
              <RefreshIcon spinning={loading || refreshing} />
              <span>{loading || refreshing ? (hi ? "लोड हो रहा है…" : "Refreshing…") : (hi ? "ताज़ा करें" : "Refresh")}</span>
            </button>
          </div>
        }
      />

      <section className="cv-card">
        <div className="cv-card-heading">
          <div>
            <h2>{hi ? "सूचना इनबॉक्स" : "Notification inbox"}</h2>
          </div>
          <span className="cv-count">{unreadCount > 0 ? `${unreadCount} ${hi ? "अपाठित" : "unread"}` : notifications.length}</span>
        </div>

        <div className="cv-filter-bar" role="tablist" aria-label={hi ? "सूचना फ़िल्टर" : "Notification filters"}>
          {filterChips.map((chip) => (
            <button
              key={chip.id}
              type="button"
              role="tab"
              aria-selected={filter === chip.id}
              className={`cv-filter-chip ${filter === chip.id ? "active" : ""}`}
              onClick={() => setFilter(chip.id)}
            >
              {chip.label}
            </button>
          ))}
        </div>

        {filter === "reminders" && isPatient ? (
          loading ? (
            <SkeletonRowList count={3} />
          ) : reminders.length === 0 ? (
            <EmptyState
              icon="✓"
              title={hi ? "कोई देखभाल अनुस्मारक नहीं" : "No care reminders yet"}
              description={hi ? "विज़िट पूर्ण होने या डॉक्टर के हस्ताक्षर के बाद +24 घंटे के फ़ॉलो-अप अनुस्मारक यहाँ दिखाई देंगे।" : "Automated +24h post-visit follow-up reminders appear here after completed visits or finalized clinician notes."}
            />
          ) : (
            <div className="cv-reminders-list">
              {reminders.map((rem) => (
                <article key={rem.id} className={`cv-reminder-row ${rem.is_overdue ? "is-overdue" : rem.is_due ? "is-due" : ""}`}>
                  <div className="cv-reminder-copy">
                    <div className="cv-reminder-meta-row">
                      <span className={`cv-badge ${rem.status === "acknowledged" ? "cv-badge-success" : rem.is_overdue ? "cv-badge-danger" : rem.is_due ? "cv-badge-warning" : "cv-badge-info"}`}>
                        {rem.status === "acknowledged"
                          ? (hi ? "पूर्ण" : "Acknowledged")
                          : rem.is_overdue
                            ? (hi ? "अतिदेय" : "Overdue")
                            : rem.is_due
                              ? (hi ? "देय" : "Due")
                              : rem.status}
                      </span>
                      <small className="cv-sync-meta">
                        {new Date(rem.scheduled_for).toLocaleString(hi ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata" })} IST
                      </small>
                    </div>
                    <p>{hi ? rem.message_hi : rem.message_en}</p>
                  </div>
                  {rem.status !== "acknowledged" && (
                    <button
                      type="button"
                      className="cv-button cv-button-primary cv-reminder-ack-btn"
                      disabled={ackReminderId === rem.id}
                      onClick={() => acknowledgeReminder(rem.id)}
                    >
                      {ackReminderId === rem.id && <InlineSpinner size={13} />}
                      <span>{hi ? "पूर्ण चिह्नित करें" : "Acknowledge"}</span>
                    </button>
                  )}
                </article>
              ))}
            </div>
          )
        ) : loading ? (
          <SkeletonRowList count={3} />
        ) : error ? (
          <div className="cv-provider-inline-error" role="alert">
            <p>{error}</p>
            <button className="cv-button cv-button-quiet" type="button" onClick={loadNotifications}>
              {hi ? "फिर कोशिश करें" : "Retry"}
            </button>
          </div>
        ) : notifications.length === 0 ? (
          <EmptyState
            icon="♧"
            title={filter === "unread" ? (hi ? "कोई अपाठित सूचना नहीं है" : "You're all caught up") : (hi ? "कोई नई सूचना नहीं है" : "No notifications yet")}
            description={hi ? "जब आपके खाते में अपॉइंटमेंट, बिलिंग या क्लिनिकल अपडेट होंगे, तो यहाँ दिखाई देंगे।" : "Updates for appointments, billing, and signed clinical records will appear here."}
          />
        ) : (
          <div className="cv-notification-list">
            {notifications.map((item) => (
              <article key={item.id} className={`cv-notification-row ${!item.is_read ? "unread" : ""}`}>
                <div className="cv-notification-copy">
                  <div className="cv-notification-title-row">
                    <b>{hi ? item.title_hi : item.title}</b>
                    {!item.is_read && <span className="cv-status cv-status-scheduled">{hi ? "नया" : "Unread"}</span>}
                  </div>
                  <p>{hi ? item.message_hi : item.message}</p>
                  <small className="cv-sync-meta">
                    {new Date(item.created_at).toLocaleString(hi ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata" })} IST
                  </small>
                </div>
                <div className="cv-notification-meta-actions">
                  <span className="cv-status cv-notification-channel" style={{ textTransform: "uppercase" }}>
                    {item.channel}
                  </span>
                  <span className={`cv-status cv-notification-status ${item.status === "failed" ? "cv-status-cancelled" : ""}`}>
                    {item.status}
                  </span>
                  {!item.is_read && (
                    <button
                      type="button"
                      className="cv-button cv-button-quiet"
                      disabled={busyId === `read-${item.id}`}
                      onClick={() => markAsRead(item.id)}
                    >
                      {busyId === `read-${item.id}` && <InlineSpinner />}
                      {hi ? "पठित करें" : "Mark as read"}
                    </button>
                  )}
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <NotificationContactForm
        token={token}
        user={user}
        onUpdated={onUserUpdated}
        language={language}
      />
    </>
  );
}

// Patient and clinical staff home dashboard displaying high-level metrics, upcoming visits, and shortcuts.
export function DashboardPage({ user, patient, token, onNavigate, language = "en" }) {
  const staffView = ["staff", "admin"].includes(user?.role);
  if (!staffView) {
    return (
      <Suspense fallback={<PageLoader label={language === "hi" ? "डैशबोर्ड लोड हो रहा है…" : "Loading dashboard…"} metricCount={4} rowCount={3} />}>
        <PatientDashboard
          user={user}
          patient={patient}
          token={token}
          onNavigate={onNavigate}
          language={language}
        />
      </Suspense>
    );
  }

  const [data, setData] = useState({ appointments: [], doctors: [], hospitals: [] });
  const [loading, setLoading] = useState(true);
  const [errors, setErrors] = useState({});
  const hi = language === "hi";

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    const endpoints = [
      ["appointments", "/providers/appointments"],
      ["doctors", "/providers/doctors"],
      ["hospitals", "/providers/hospitals"],
    ];
    const results = await Promise.allSettled(endpoints.map(([, path]) => apiRequest(path, token)));
    const nextData = {};
    const nextErrors = {};
    results.forEach((result, index) => {
      const [key] = endpoints[index];
      if (result.status === "fulfilled") nextData[key] = Array.isArray(result.value) ? result.value : (result.value?.items || []);
      else {
        nextData[key] = [];
        nextErrors[key] = result.reason?.message || "Please try again.";
      }
    });
    setData((current) => ({ ...current, ...nextData }));
    setErrors(nextErrors);
    setLoading(false);
  }, [token]);

  useEffect(() => { loadDashboard(); }, [loadDashboard]);
  const { lastUpdated, refreshing, triggerRefresh } = useAutoRefresh(loadDashboard, 30000, Boolean(token));

  useEffect(() => {
    const onLiveEvent = (event) => {
      const kind = event?.detail?.event;
      if (kind === "appointment_updated" || kind === "notification_created" || kind === "reminder_due") {
        loadDashboard();
      }
    };
    window.addEventListener("carevoice:live-event", onLiveEvent);
    return () => window.removeEventListener("carevoice:live-event", onLiveEvent);
  }, [loadDashboard]);

  const upcoming = useMemo(
    () => data.appointments.filter((appointment) => appointment.status === "scheduled" && new Date(appointment.scheduled_for) >= new Date())
      .sort((a, b) => new Date(a.scheduled_for) - new Date(b.scheduled_for)),
    [data.appointments],
  );
  const firstName = user?.full_name?.trim().split(/\s+/)[0] || (hi ? "दोस्त" : "there");

  return (
    <>
      <TopProgressBar active={loading || refreshing} label={hi ? "डैशबोर्ड लोड हो रहा है…" : "Loading dashboard…"} />
      <ScreenTitle
        eyebrow={staffView ? (hi ? "क्लिनिक कार्यक्षेत्र" : "CARE TEAM WORKSPACE") : (hi ? "आपका स्वास्थ्य" : "YOUR HEALTH")}
        title={staffView ? (hi ? "देखभाल संचालन" : "Care operations") : (hi ? "आपका स्वास्थ्य, एक नज़र में" : "Your health, in focus")}
        description={staffView
          ? (hi ? "अपने क्लिनिक की उपलब्ध सेवाएँ और अपॉइंटमेंट देखें।" : "A live snapshot of appointments and care-directory availability.")
          : (hi ? `${firstName}, आपके केयर पोर्टल में आपका स्वागत है।` : `Welcome back, ${firstName}. Your care, organized in one place.`)}
        action={
          <div className="cv-utility-toolbar">
            <span className="cv-sync-meta">{formatSyncLabel(lastUpdated, hi)}</span>
            <button className="cv-refresh-btn" type="button" onClick={() => triggerRefresh()} disabled={loading || refreshing}>
              <RefreshIcon spinning={loading || refreshing} />
              <span>{hi ? "ताज़ा करें" : "Refresh"}</span>
            </button>
            <button className="cv-button cv-button-primary cv-cta-btn" onClick={() => onNavigate("Symptom check")}><span>{hi ? "लक्षण जाँचें" : "Check symptoms"}</span> <span className="cv-cta-arrow" aria-hidden="true">→</span></button>
          </div>
        }
      />
      {loading ? <PageLoader label={hi ? "आपका डैशबोर्ड लोड हो रहा है…" : "Loading your dashboard…"} metricCount={4} rowCount={3} /> : (
        <>
          <div className="cv-metrics" aria-label={staffView ? "Care operations summary" : "Patient overview"}>
            {staffView ? (
              <>
                <MetricCard icon="▦" label={hi ? "कुल अपॉइंटमेंट" : "Appointments"} value={errors.appointments ? "—" : data.appointments.length} note={hi ? "लाइव अपॉइंटमेंट API" : "From the live appointments API"} />
                <MetricCard icon="♙" label={hi ? "डॉक्टर" : "Doctors"} value={errors.doctors ? "—" : data.doctors.length} note={hi ? "उपलब्ध डॉक्टर" : "Available directory profiles"} />
                <MetricCard icon="⌂" label={hi ? "अस्पताल" : "Hospitals"} value={errors.hospitals ? "—" : data.hospitals.length} note={hi ? "केयर डायरेक्टरी" : "In the care directory"} />
                <MetricCard icon="✓" label={hi ? "आगामी अपॉइंटमेंट" : "Upcoming visits"} value={errors.appointments ? "—" : upcoming.length} note={hi ? "शेड्यूल किए गए" : "Currently scheduled"} />
              </>
            ) : (
              <>
                <MetricCard icon="♡" label={hi ? "स्वास्थ्य प्रोफ़ाइल" : "Health profile"} value={patient ? (hi ? "पूरी" : "Ready") : (hi ? "सेटअप करें" : "Set up")} note={patient ? (hi ? "आपकी प्रोफ़ाइल सेव है" : "Your profile is saved") : (hi ? "व्यक्तिगत जानकारी जोड़ें" : "Add your patient details")} />
                <MetricCard icon="▦" label={hi ? "आगामी अपॉइंटमेंट" : "Upcoming visits"} value={errors.appointments ? "—" : upcoming.length} note={errors.appointments ? (hi ? "अभी उपलब्ध नहीं" : "Temporarily unavailable") : (hi ? "शेड्यूल किए गए" : "From your appointment list")} />
                <MetricCard icon="♙" label={hi ? "डॉक्टर" : "Care directory"} value={errors.doctors ? "—" : data.doctors.length} note={hi ? "डायरेक्टरी प्रोफ़ाइल" : "Doctor profiles"} />
                <MetricCard icon="⌂" label={hi ? "अस्पताल" : "Hospitals"} value={errors.hospitals ? "—" : data.hospitals.length} note={hi ? "उपलब्ध स्थान" : "Care locations"} />
              </>
            )}
          </div>
          <div className="cv-columns">
            <section className="cv-card">
              <div className="cv-card-heading">
                <div><span className="eyebrow">{hi ? "आपकी देखभाल" : "YOUR CARE"}</span><h2>{hi ? "अगली मुलाक़ात" : "Upcoming appointments"}</h2></div>
                <button className="cv-text-button" onClick={() => onNavigate("Appointments")}>{hi ? "सभी देखें" : "View all"} →</button>
              </div>
              {errors.appointments ? <InlineError message={errors.appointments} onRetry={loadDashboard} /> :
                upcoming.length ? <div className="cv-appointment-list">{upcoming.slice(0, 3).map((appointment) => <AppointmentSummary key={appointment.id} appointment={appointment} />)}</div> :
                  <EmptyState icon="▦" title={hi ? "अभी कोई आगामी अपॉइंटमेंट नहीं" : "No upcoming appointments"} description={hi ? "डॉक्टर खोजें और अपॉइंटमेंट बुक करें।" : "Explore the care directory to find a doctor and book a visit."} action={<button className="cv-button cv-button-secondary" onClick={() => onNavigate("Find care")}>{hi ? "देखभाल खोजें" : "Explore care"}</button>} />}
            </section>
            <section className="cv-card cv-shortcuts">
              <span className="eyebrow">{hi ? "त्वरित पहुँच" : "QUICK ACCESS"}</span>
              <h2>{hi ? "आज आपको किस मदद की ज़रूरत है?" : "How can we help today?"}</h2>
              <QuickLink icon="✳" title={hi ? "लक्षण जाँचें" : "Symptom check"} detail={hi ? "नियम-आधारित सुरक्षा मार्गदर्शन" : "Rule-based safety guidance"} onClick={() => onNavigate("Symptom check")} />
              <QuickLink icon="📁" title={hi ? "स्वास्थ्य रिकॉर्ड" : "Health records"} detail={hi ? "इतिहास, पर्चे, रिपोर्ट व FHIR" : "History, prescriptions, reports & FHIR"} onClick={() => onNavigate("Health records")} />
              <QuickLink icon="◉" title={hi ? "CareVoice से बात करें" : "Talk to CareVoice"} detail={hi ? "सामान्य स्वास्थ्य जानकारी" : "General health information"} onClick={() => onNavigate("Assistant")} />
              <QuickLink icon="♙" title={hi ? "डॉक्टर खोजें" : "Find a doctor"} detail={hi ? "डॉक्टर और अस्पताल ब्राउज़ करें" : "Browse doctors and hospitals"} onClick={() => onNavigate("Find care")} />
            </section>
          </div>
          {Object.keys(errors).length > 0 && <p className="cv-subtle">{hi ? "कुछ डैशबोर्ड जानकारी अभी उपलब्ध नहीं है।" : "Some dashboard information is temporarily unavailable."}</p>}
        </>
      )}
    </>
  );
}

// Healthcare provider management console for editing biography, publishing schedules, and managing qualifications.
export function ProviderDashboardPage({ user, token, onUserUpdated, onQueueUpdated, language = "en", onNavigate }) {
  const toast = useToast();
  const hi = language === "hi";
  const [dashboard, setDashboard] = useState(null);
  const [reviewQueue, setReviewQueue] = useState({ hospitals: [], doctors: [], qualifications: [] });
  const [reviewTab, setReviewTab] = useState("hospitals");
  const [appointments, setAppointments] = useState([]);
  const [invoices, setInvoices] = useState([]);
  const [receptionFilter, setReceptionFilter] = useState("all");
  const [receptionSearch, setReceptionSearch] = useState("");
  const [clinicianSearch, setClinicianSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [doctorForm, setDoctorForm] = useState({ bio: "", specialties: "", languages: "", consultation_types: "" });
  const [scheduleForm, setScheduleForm] = useState({ starts_at: "09:00", ends_at: "12:00", timezone: "Asia/Kolkata", consultation_type: "in_person" });
  const [selectedScheduleDays, setSelectedScheduleDays] = useState([1]);
  const [scheduleValidationError, setScheduleValidationError] = useState("");
  const [qualificationForm, setQualificationForm] = useState({ degree: "", institution: "", completion_year: "" });
  const [hospitalForm, setHospitalForm] = useState({ name: "", city: "", state: "", address: "", phone: "", description: "" });
  const [newDoctor, setNewDoctor] = useState({ full_name: "", specialty: "", fee: "0", experience_years: "0", bio: "" });
  const [createdDoctorPrompt, setCreatedDoctorPrompt] = useState(null);
  const [doctorAccountForm, setDoctorAccountForm] = useState({ email: "", password: "", password_confirmation: "" });
  const [newHospital, setNewHospital] = useState({ name: "", city: "", state: "", address: "", phone: "", website: "", departments: "General Medicine", description: "" });
  const [rescheduleTarget, setRescheduleTarget] = useState(null);
  const [rescheduleTime, setRescheduleTime] = useState("");
  const [rescheduleType, setRescheduleType] = useState("in_person");
  const [rescheduleReason, setRescheduleReason] = useState("");
  const [rescheduleBusy, setRescheduleBusy] = useState(false);
  const rescheduleCommandRef = useRef(null);
  const [cancelTarget, setCancelTarget] = useState(null);
  const [cancelReason, setCancelReason] = useState("");
  const [invoiceTarget, setInvoiceTarget] = useState(null);
  const [overdueReminders, setOverdueReminders] = useState({ overdue_count: 0, items: [] });
  const [faqOpsSummary, setFaqOpsSummary] = useState(null);
  const [followupTarget, setFollowupTarget] = useState(null);
  const [followupSending, setFollowupSending] = useState(false);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const result = await apiRequest("/providers/dashboard", token);
      setDashboard(result);
      if (result.doctor) {
        setDoctorForm({
          bio: result.doctor.bio || "",
          specialties: (result.doctor.specialties || []).join(", "),
          languages: (result.doctor.languages || []).join(", "),
          consultation_types: (result.doctor.consultation_types || []).join(", "),
        });
      }
      if (result.hospital) {
        setHospitalForm({
          name: result.hospital.name,
          city: result.hospital.city,
          state: result.hospital.state,
          address: result.hospital.address || "",
          phone: result.hospital.phone || "",
          description: result.hospital.description || "",
        });
      }
      if (user?.role === "hospital_staff" || user?.role === "hospital_admin") {
        const calls = [
          apiRequest("/providers/appointments", token),
          apiRequest("/billing/invoices", token),
          apiRequest("/providers/reminders/overdue", token),
        ];
        if (user?.role === "hospital_admin") {
          calls.push(apiRequest("/admin/analytics/faq-gaps", token));
        }
        const [apptsRes, invsRes, overdueRes, faqOpsRes] = await Promise.allSettled(calls);
        if (apptsRes.status === "fulfilled") setAppointments(Array.isArray(apptsRes.value) ? apptsRes.value : []);
        if (invsRes.status === "fulfilled") setInvoices(Array.isArray(invsRes.value) ? invsRes.value : []);
        if (overdueRes.status === "fulfilled") setOverdueReminders(overdueRes.value || { overdue_count: 0, items: [] });
        if (faqOpsRes?.status === "fulfilled") setFaqOpsSummary(faqOpsRes.value || null);
      }
      if (user?.role === "platform_admin") {
        const queue = await apiRequest("/providers/review-queue", token);
        setReviewQueue(queue || { hospitals: [], doctors: [], qualifications: [] });
        onQueueUpdated?.();
      }
    } catch (reason) {
      setError(reason?.message || "The provider workspace could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [token, user?.role, onQueueUpdated]);

  useEffect(() => { loadDashboard(); }, [loadDashboard]);
  const { lastUpdated, refreshing, triggerRefresh } = useAutoRefresh(loadDashboard, 30000, Boolean(token));

  useEffect(() => {
    const onLiveEvent = (event) => {
      const kind = event?.detail?.event;
      if (kind === "appointment_updated" || kind === "notification_created" || kind === "reminder_due") {
        loadDashboard();
      }
    };
    window.addEventListener("carevoice:live-event", onLiveEvent);
    return () => window.removeEventListener("carevoice:live-event", onLiveEvent);
  }, [loadDashboard]);

  async function confirmAppointment(appointmentId) {
    await perform(
      () => apiRequest(`/providers/appointments/${appointmentId}/confirm`, token, { method: "POST" }),
      hi ? "मरीज का चेक-इन पूरा हुआ और आगमन की पुष्टि की गई।" : "Patient arrival confirmed. Check-in completed.",
    );
  }

  async function submitCancelStaffAppointment(event) {
    event.preventDefault();
    if (!cancelTarget) return;
    const reason = cancelReason.trim() || "Cancelled by hospital front desk";
    const id = cancelTarget.id;
    await perform(
      () => apiRequest(`/providers/appointments/${id}/cancel`, token, { method: "PATCH", body: JSON.stringify({ reason }) }),
      hi ? "अपॉइंटमेंट रद्द कर दिया गया।" : "Appointment cancelled.",
    );
    setCancelTarget(null);
    setCancelReason("");
  }

  async function submitRescheduleStaffAppointment(event, appointment) {
    event.preventDefault();
    if (!rescheduleTime || rescheduleBusy) return;
    setRescheduleBusy(true);
    try {
      const command = {
        scheduled_for: rescheduleTime,
        consultation_type: rescheduleType,
        reason: rescheduleReason.trim() || null,
      };
      const fingerprint = JSON.stringify({ appointment_id: appointment.id, ...command });
      if (rescheduleCommandRef.current?.fingerprint !== fingerprint) {
        rescheduleCommandRef.current = { fingerprint, key: createIdempotencyKey() };
      }
      await apiRequest(`/providers/appointments/${appointment.id}/reschedule`, token, {
        method: "PATCH",
        headers: { "Idempotency-Key": rescheduleCommandRef.current.key },
        body: JSON.stringify(command),
      });
      rescheduleCommandRef.current = null;
      setRescheduleTarget(null);
      setRescheduleTime("");
      setRescheduleReason("");
      toast(hi ? "अपॉइंटमेंट का समय बदला गया।" : "Appointment rescheduled.", "success", { language });
      await loadDashboard();
    } catch (reason) {
      toast(reason?.message || (hi ? "समय बदला नहीं जा सका।" : "Could not reschedule appointment."), "error", { language });
    } finally {
      setRescheduleBusy(false);
    }
  }

  async function submitStaffInvoice(event) {
    event.preventDefault();
    if (!invoiceTarget) return;
    const appointment = invoiceTarget;
    await perform(
      () => apiRequest("/billing/invoices", token, {
        method: "POST",
        body: JSON.stringify({
          patient_user_id: appointment.patient_user_id,
          appointment_id: appointment.id,
          description: `Consultation fee for ${formatDoctorName(appointment.doctor_name, { fallback: "Doctor" })} (${appointment.specialty || "Clinic"})`,
          amount_minor: appointment.fee_minor,
        }),
      }),
      hi ? "डेस्क इनवॉइस जारी किया गया।" : "Front-desk invoice generated successfully.",
    );
    setInvoiceTarget(null);
  }

  async function downloadInvoicePdf(invoiceId, invoiceNumber) {
    try {
      const { blob, filename } = await apiDownloadBlob(`/billing/invoices/${invoiceId}/pdf`, token);
      const objUrl = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = safeDownloadName(filename, `invoice-${invoiceNumber}.pdf`);
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(objUrl);
      toast(hi ? "इनवॉइस PDF डाउनलोड हुआ।" : "Invoice PDF downloaded.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "इनवॉइस डाउनलोड नहीं हो सका।" : "Invoice download failed."), "error", { language });
    }
  }

  async function perform(action, successMessage) {
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const result = await action();
      const msg = typeof successMessage === "function" ? successMessage(result) : successMessage;
      toast(msg, "success", { language });
      await loadDashboard();
    } catch (reason) {
      const msg = reason?.message || (hi ? "बदलाव सेव नहीं हो सका।" : "The change could not be saved.");
      toast(msg, "error", { language });
    } finally {
      setSaving(false);
    }
  }

  async function saveDoctor(event) {
    event.preventDefault();
    if (!dashboard?.doctor) return;
    await perform(
      () => apiRequest(`/providers/doctors/${dashboard.doctor.id}`, token, {
        method: "PATCH",
        body: JSON.stringify({
          bio: doctorForm.bio,
          specialties: doctorForm.specialties.split(",").map((item) => item.trim()).filter(Boolean),
          languages: doctorForm.languages.split(",").map((item) => item.trim()).filter(Boolean),
          consultation_types: doctorForm.consultation_types.split(",").map((item) => item.trim()).filter(Boolean),
        }),
      }),
      hi ? "प्रोफ़ाइल सेव हो गई।" : "Clinician profile saved.",
    );
  }

  function validateScheduleSelection(days, startsAt, endsAt) {
    if (!days.length) {
      return hi ? "कृपया कम से कम एक सप्ताह का दिन चुनें।" : "Select at least one weekday pill.";
    }
    if (!startsAt || !endsAt || startsAt >= endsAt) {
      return hi ? "समाप्ति समय प्रारंभ समय के बाद होना चाहिए।" : "End time must be strictly after start time.";
    }
    const dayNames = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
    const existing = dashboard?.doctor?.schedules || [];
    for (const dayIdx of days) {
      for (const entry of existing) {
        if (!entry.is_active || entry.day_of_week !== dayIdx) continue;
        const eStart = entry.starts_at.slice(0, 5);
        const eEnd = entry.ends_at.slice(0, 5);
        if (startsAt < eEnd && endsAt > eStart) {
          return hi
            ? `${dayNames[dayIdx]} (${eStart}–${eEnd}) की समय-सारणी से टकराव है।`
            : `Overlaps with existing ${dayNames[dayIdx]} block (${eStart}–${eEnd}).`;
        }
      }
    }
    return "";
  }

  function toggleScheduleDay(dayIdx) {
    const next = selectedScheduleDays.includes(dayIdx)
      ? selectedScheduleDays.filter((d) => d !== dayIdx)
      : [...selectedScheduleDays, dayIdx].sort((a, b) => a - b);
    setSelectedScheduleDays(next);
    setScheduleValidationError(validateScheduleSelection(next, scheduleForm.starts_at, scheduleForm.ends_at));
  }

  async function saveSchedule(event) {
    event.preventDefault();
    if (!dashboard?.doctor) return;
    const validationMsg = validateScheduleSelection(selectedScheduleDays, scheduleForm.starts_at, scheduleForm.ends_at);
    if (validationMsg) {
      setScheduleValidationError(validationMsg);
      toast(validationMsg, "warning", { language });
      return;
    }
    setScheduleValidationError("");
    const current = dashboard.doctor.schedules.map(({ day_of_week, starts_at, ends_at, timezone, consultation_type, is_active }) => ({
      day_of_week, starts_at, ends_at, timezone, consultation_type, is_active,
    }));
    for (const day_of_week of selectedScheduleDays) {
      current.push({ ...scheduleForm, day_of_week, is_active: true });
    }
    await perform(
      () => apiRequest(`/providers/doctors/${dashboard.doctor.id}/schedules`, token, { method: "PUT", body: JSON.stringify(current) }),
      hi ? "समय-सारणी सेव हो गई।" : "Recurring schedule saved.",
    );
  }

  async function removeSchedule(scheduleId) {
    if (!dashboard?.doctor) return;
    const current = dashboard.doctor.schedules
      .filter((item) => item.id !== scheduleId)
      .map(({ day_of_week, starts_at, ends_at, timezone, consultation_type, is_active }) => ({
        day_of_week, starts_at, ends_at, timezone, consultation_type, is_active,
      }));
    await perform(
      () => apiRequest(`/providers/doctors/${dashboard.doctor.id}/schedules`, token, { method: "PUT", body: JSON.stringify(current) }),
      hi ? "समय-सारणी अपडेट हुई।" : "Recurring schedule updated.",
    );
  }

  async function addQualification(event) {
    event.preventDefault();
    if (!dashboard?.doctor) return;
    const current = dashboard.doctor.qualifications.map(({ degree, institution, completion_year }) => ({
      degree, institution, completion_year,
    }));
    current.push({
      degree: qualificationForm.degree,
      institution: qualificationForm.institution,
      completion_year: qualificationForm.completion_year ? Number(qualificationForm.completion_year) : null,
    });
    await perform(
      () => apiRequest(`/providers/doctors/${dashboard.doctor.id}`, token, {
        method: "PATCH",
        body: JSON.stringify({ qualifications: current }),
      }),
      hi ? "योग्यता समीक्षा के लिए सेव हुई।" : "Qualification saved and sent for verification.",
    );
    setQualificationForm({ degree: "", institution: "", completion_year: "" });
  }

  async function saveHospital(event) {
    event.preventDefault();
    if (!dashboard?.hospital) return;
    await perform(
      () => apiRequest(`/providers/hospitals/${dashboard.hospital.id}`, token, { method: "PATCH", body: JSON.stringify(hospitalForm) }),
      hi ? "अस्पताल प्रोफ़ाइल सेव हो गई।" : "Hospital profile saved.",
    );
  }

  async function addDoctor(event) {
    event.preventDefault();
    if (!dashboard?.hospital) return;
    await perform(
      async () => {
        const created = await apiRequest(`/providers/hospitals/${dashboard.hospital.id}/doctors`, token, {
          method: "POST",
          body: JSON.stringify({
            full_name: newDoctor.full_name,
            specialty: newDoctor.specialty,
            fee_minor: Math.round(Number(newDoctor.fee) * 100),
            experience_years: Number(newDoctor.experience_years),
            bio: newDoctor.bio,
          }),
        });
        setCreatedDoctorPrompt({ id: created.id, full_name: created.full_name, specialty: created.specialty });
        return created;
      },
      (doctor) => hi
        ? `डॉक्टर प्रोफ़ाइल #${doctor.id} समीक्षा के लिए भेजी गई। अब आप लॉगिन खाता बना सकते हैं।`
        : `Clinician profile #${doctor.id} created! You can now create their portal login account.`,
    );
    setNewDoctor({ full_name: "", specialty: "", fee: "0", experience_years: "0", bio: "" });
  }

  async function createDoctorLoginAccount(event) {
    event.preventDefault();
    if (!createdDoctorPrompt || !dashboard?.hospital) return;
    if (doctorAccountForm.password !== doctorAccountForm.password_confirmation) {
      toast(hi ? "पासवर्ड मेल नहीं खाते।" : "Passwords do not match.", "error", { language });
      return;
    }
    await perform(
      () => apiRequest("/admin/accounts", token, {
        method: "POST",
        body: JSON.stringify({
          full_name: createdDoctorPrompt.full_name,
          email: doctorAccountForm.email.trim(),
          role: "doctor",
          hospital_id: dashboard.hospital.id,
          doctor_id: createdDoctorPrompt.id,
          password: doctorAccountForm.password,
          password_confirmation: doctorAccountForm.password_confirmation,
        }),
      }),
      (acct) => hi
        ? `डॉक्टर खाता #${acct.id} (${acct.email}) सफलतापूर्वक बनाया गया।`
        : `Doctor login account #${acct.id} created for ${createdDoctorPrompt.full_name}.`,
    );
    setCreatedDoctorPrompt(null);
    setDoctorAccountForm({ email: "", password: "", password_confirmation: "" });
  }

  async function review(type, id, nextStatus = "verified") {
    await perform(
      () => apiRequest(`/providers/${type}/${id}/verification`, token, {
        method: "PATCH",
        body: JSON.stringify({ verification_status: nextStatus }),
      }),
      nextStatus === "verified"
        ? (hi ? "प्रोफ़ाइल सत्यापित की गई।" : "Item marked as verified.")
        : (hi ? "प्रोफ़ाइल अस्वीकार की गई।" : "Item marked as rejected."),
    );
  }

  async function addHospital(event) {
    event.preventDefault();
    await perform(
      () => apiRequest("/providers/hospitals", token, {
        method: "POST",
        body: JSON.stringify(newHospital),
      }),
      (hospital) => hi
        ? `अस्पताल प्रोफ़ाइल #${hospital.id} समीक्षा के लिए भेजी गई।`
        : `Hospital profile #${hospital.id} created with ${hospital.verification_status} status.`,
    );
    setNewHospital({ name: "", city: "", state: "", address: "", phone: "", website: "", departments: "General Medicine", description: "" });
  }

  return (
    <>
      <TopProgressBar active={loading || refreshing || saving || rescheduleBusy} label={hi ? "प्रदाता कार्यक्षेत्र लोड हो रहा है…" : "Updating provider workspace…"} />
      <ScreenTitle
        eyebrow={hi ? "प्रदाता कार्यक्षेत्र" : "PROVIDER WORKSPACE"}
        title={user?.role === "doctor" ? (hi ? "डॉक्टर डैशबोर्ड" : "Clinician dashboard") : user?.role?.startsWith("hospital_") ? (hi ? "अस्पताल डैशबोर्ड" : "Hospital dashboard") : (hi ? "प्लेटफ़ॉर्म सत्यापन कार्यक्षेत्र" : "Platform verification workbench")}
        description={hi ? "प्रोफ़ाइल, समय-सारणी और सत्यापन की स्थिति सुरक्षित रूप से प्रबंधित करें।" : "Manage persistent provider profiles, published schedules, and verification using role-scoped APIs."}
        action={
          <div className="cv-utility-toolbar">
            <span className="cv-sync-meta">{formatSyncLabel(lastUpdated, hi)}</span>
            <button type="button" className="cv-refresh-btn" onClick={() => triggerRefresh()} disabled={loading || refreshing}>
              <RefreshIcon spinning={loading || refreshing} />
              <span>{hi ? "ताज़ा करें" : "Refresh"}</span>
            </button>
          </div>
        }
      />
      {error && <InlineError message={error} onRetry={loadDashboard} />}
      {notice && <div className="cv-success" role="status">{notice}</div>}
      {["doctor", "hospital_staff"].includes(user?.role) && <NotificationContactForm token={token} user={user} onUpdated={onUserUpdated} language={language} />}
      {loading ? <PageLoader label={hi ? "कार्यक्षेत्र लोड हो रहा है…" : "Loading workspace…"} metricCount={4} rowCount={3} /> : !dashboard ? <EmptyState title="Workspace unavailable" description="No dashboard data was returned." /> : (
        <div className="cv-provider-dashboard">
          {dashboard.pilot_mode && (
            <div style={{ marginBottom: "12px" }}>
              <Suspense fallback={null}>
                <ClinicModeBadge pilotMode={dashboard.pilot_mode} language={language} />
              </Suspense>
            </div>
          )}
          {dashboard.role === "doctor" && dashboard.doctor && (
            <>
              <div className="cv-metrics"><MetricCard icon="✓" label={hi ? "सत्यापन" : "Verification"} value={dashboard.doctor.verification_status} note={hi ? "मंच प्रशासक सत्यापन करते हैं।" : "Only platform administrators can verify a profile."} /></div>
              <form className="cv-card cv-form" onSubmit={saveDoctor}>
                <h2>{hi ? "चिकित्सक प्रोफ़ाइल" : "Clinician profile"}</h2>
                <label>{hi ? "परिचय" : "Biography"}<textarea rows={4} maxLength={2000} value={doctorForm.bio} onChange={(event) => setDoctorForm({ ...doctorForm, bio: event.target.value })} /></label>
                <label>{hi ? "विशेषज्ञताएँ (कॉमा से अलग)" : "Specialties (comma separated)"}<input value={doctorForm.specialties} onChange={(event) => setDoctorForm({ ...doctorForm, specialties: event.target.value })} /></label>
                <label>{hi ? "भाषाएँ (कॉमा से अलग)" : "Languages (comma separated)"}<input value={doctorForm.languages} onChange={(event) => setDoctorForm({ ...doctorForm, languages: event.target.value })} /></label>
                <label>{hi ? "परामर्श प्रकार: in_person, online, phone" : "Consultation types: in_person, online, phone"}<input value={doctorForm.consultation_types} onChange={(event) => setDoctorForm({ ...doctorForm, consultation_types: event.target.value })} /></label>
                <button className="cv-button cv-button-primary" disabled={saving}>{hi ? "प्रोफ़ाइल सेव करें" : "Save profile"}</button>
              </form>
              <form className="cv-card cv-form" onSubmit={saveSchedule}>
                <h2>{hi ? "इंटरएक्टिव साप्ताहिक समय-सारणी बिल्डर" : "Interactive weekly schedule builder"}</h2>
                <div className="cv-schedule-days-group">
                  <span className="cv-field-label">{hi ? "सप्ताह के दिन चुनें" : "Select weekdays"}</span>
                  <div className="cv-day-pills" role="group" aria-label={hi ? "सप्ताह के दिन" : "Weekdays"}>
                    {(hi
                      ? ["सोम", "मंगल", "बुध", "गुरु", "शुक्र", "शनि", "रवि"]
                      : ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
                    ).map((dayLabel, index) => {
                      const activeDay = selectedScheduleDays.includes(index);
                      return (
                        <button
                          key={dayLabel}
                          type="button"
                          aria-pressed={activeDay}
                          className={`cv-day-pill ${activeDay ? "active" : ""}`}
                          onClick={() => toggleScheduleDay(index)}
                        >
                          {dayLabel}
                        </button>
                      );
                    })}
                  </div>
                </div>
                <div className="cv-form-row">
                  <label>{hi ? "शुरू" : "Start"}<input type="time" value={scheduleForm.starts_at} onChange={(event) => {
                    const nextStart = event.target.value;
                    setScheduleForm({ ...scheduleForm, starts_at: nextStart });
                    setScheduleValidationError(validateScheduleSelection(selectedScheduleDays, nextStart, scheduleForm.ends_at));
                  }} /></label>
                  <label>{hi ? "समाप्त" : "End"}<input type="time" value={scheduleForm.ends_at} onChange={(event) => {
                    const nextEnd = event.target.value;
                    setScheduleForm({ ...scheduleForm, ends_at: nextEnd });
                    setScheduleValidationError(validateScheduleSelection(selectedScheduleDays, scheduleForm.starts_at, nextEnd));
                  }} /></label>
                </div>
                <label>{hi ? "परामर्श प्रकार" : "Consultation type"}<select value={scheduleForm.consultation_type} onChange={(event) => setScheduleForm({ ...scheduleForm, consultation_type: event.target.value })}><option value="in_person">{hi ? "व्यक्तिगत" : "In person"}</option><option value="online">{hi ? "ऑनलाइन" : "Online"}</option><option value="phone">{hi ? "फ़ोन पर" : "Phone"}</option></select></label>
                {scheduleValidationError && <InlineError message={scheduleValidationError} />}
                <button className="cv-button cv-button-primary" disabled={saving || Boolean(scheduleValidationError)}>{saving && <InlineSpinner />}{hi ? "चयनित दिन जोड़ें" : `Save block (${selectedScheduleDays.length} day${selectedScheduleDays.length === 1 ? "" : "s"})`}</button>
                <p className="cv-subtle">{hi ? "यह साप्ताहिक समय है; टकराव की जाँच अपने आप होती है।" : "Client-side overlap detection checks against existing published blocks before saving."}</p>
              </form>
              <section className="cv-card">
                <h2>{hi ? "प्रकाशित समय-सारणी" : "Published weekly schedule"}</h2>
                {dashboard.doctor.schedules.length ? dashboard.doctor.schedules.map((schedule) => <div className="cv-review-row" key={schedule.id}><span>{["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][schedule.day_of_week]} · {schedule.starts_at.slice(0, 5)}–{schedule.ends_at.slice(0, 5)} ({schedule.timezone}) · {schedule.consultation_type.replaceAll("_", " ")}</span><button className="cv-button cv-button-quiet" type="button" disabled={saving} onClick={() => removeSchedule(schedule.id)}>{hi ? "हटाएँ" : "Remove"}</button></div>) : <p className="cv-subtle">{hi ? "अभी कोई समय-सारणी प्रकाशित नहीं है।" : "No recurring hours are published yet."}</p>}
              </section>
              <section className="cv-card">
                <h2>{hi ? "योग्यताएँ" : "Qualifications"}</h2>
                {dashboard.doctor.qualifications.length ? dashboard.doctor.qualifications.map((qualification) => <p key={qualification.id}>{qualification.degree} · {qualification.institution} · {qualification.verification_status}</p>) : <p className="cv-subtle">{hi ? "योग्यताएँ अभी दर्ज नहीं हैं।" : "No qualifications are recorded on this profile."}</p>}
                <form className="cv-form" onSubmit={addQualification}>
                  <label>{hi ? "डिग्री" : "Degree"}<input required value={qualificationForm.degree} onChange={(event) => setQualificationForm({ ...qualificationForm, degree: event.target.value })} /></label>
                  <label>{hi ? "संस्थान" : "Institution"}<input required value={qualificationForm.institution} onChange={(event) => setQualificationForm({ ...qualificationForm, institution: event.target.value })} /></label>
                  <label>{hi ? "समाप्ति वर्ष" : "Completion year"}<input type="number" min="1950" max="2100" value={qualificationForm.completion_year} onChange={(event) => setQualificationForm({ ...qualificationForm, completion_year: event.target.value })} /></label>
                  <button className="cv-button cv-button-secondary" disabled={saving}>{hi ? "योग्यता जोड़ें" : "Add qualification"}</button>
                </form>
              </section>
            </>
          )}
          {dashboard.hospital && (
            <>
              {user?.role === "hospital_staff" ? (
                <>
                  <Suspense fallback={<SkeletonLoader lines={2} label={hi ? "एस्केलेशन कतार लोड हो रही है…" : "Loading escalations…"} />}>
                    <EscalationQueuePanel token={token} user={user} language={language} />
                  </Suspense>
                  {/* Hospital Staff Front-Desk Reception & Clinic Operations Command Center */}
                  <div className="cv-metrics" aria-label="Hospital front desk metrics">
                    <MetricCard
                      icon="▦"
                      label={hi ? "कुल अपॉइंटमेंट" : "Total Appointments"}
                      value={appointments.length || dashboard.appointment_count}
                      note={hi ? "इस अस्पताल में" : "Scoped to this hospital"}
                    />
                    <MetricCard
                      icon="⏳"
                      label={hi ? "आगमन प्रतीक्षित" : "Pending Check-In"}
                      value={appointments.filter((a) => a.status === "scheduled").length}
                      note={hi ? "चेक-इन की प्रतीक्षा में" : "Awaiting patient arrival"}
                    />
                    <MetricCard
                      icon="✓"
                      label={hi ? "चेक-इन पूर्ण" : "Checked-In Arrived"}
                      value={appointments.filter((a) => a.status === "confirmed").length}
                      note={hi ? "आगमन की पुष्टि की गई" : "Confirmed & ready for doctor"}
                    />
                    <MetricCard
                      icon="♙"
                      label={hi ? "ड्यूटी पर डॉक्टर" : "Clinicians On-Duty"}
                      value={dashboard.doctor_count}
                      note={hi ? "सक्रिय डॉक्टर प्रोफ़ाइल" : "Assigned hospital clinicians"}
                    />
                    <MetricCard
                      icon="₹"
                      label={hi ? "अस्पताल इनवॉइस" : "Facility Invoices"}
                      value={invoices.length}
                      note={hi ? "बिलिंग डेस्क रिकॉर्ड" : "Desk billing records"}
                    />
                    <MetricCard
                      icon="!"
                      label={hi ? "अतिदेय चेक-इन" : "Overdue Follow-Ups"}
                      value={overdueReminders.overdue_count || 0}
                      note={hi ? ">48 घंटे से अपुष्ट" : ">48h unacknowledged"}
                    />
                  </div>

                  {/* Front-Desk Patient Reception & Check-In Queue */}
                  <section className="cv-card" style={{ marginTop: "1.5rem" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "1rem", marginBottom: "1rem" }}>
                      <div>
                        <h2 style={{ margin: 0, fontSize: "1.25rem" }}>
                          🛎️ {hi ? "मरीज रिसेप्शन एवं चेक-इन कतार" : "Front-Desk Reception & Patient Check-In Queue"}
                        </h2>
                        <p style={{ margin: "0.2rem 0 0 0", fontSize: "0.88rem", color: "var(--cv-text-muted)" }}>
                          {hi
                            ? "आगमन की पुष्टि करें, चेक-इन दर्ज करें, और बिलिंग डेस्क इनवॉइस जारी करें।"
                            : "Confirm patient arrival, mark check-ins, and initiate front-desk billing handoffs."}
                        </p>
                      </div>

                      {/* Filter Chips */}
                      <div className="cv-filter-bar" role="tablist" aria-label={hi ? "रिसेप्शन फ़िल्टर" : "Reception queue filters"}>
                        {[
                          { id: "all", label: hi ? "सभी" : "All Visits", count: appointments.length },
                          { id: "today", label: hi ? "आज" : "Today", count: appointments.filter((a) => a.scheduled_for && getISTDate(0) === new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date(a.scheduled_for))).length },
                          { id: "upcoming", label: hi ? "आगामी" : "Upcoming", count: appointments.filter((a) => a.status !== "cancelled" && a.scheduled_for && new Date(a.scheduled_for) >= new Date()).length },
                          { id: "scheduled", label: hi ? "पुष्टि प्रतीक्षित" : "Needs Confirmation", count: appointments.filter((a) => a.status === "scheduled").length },
                          { id: "unpaid", label: hi ? "भुगतान बाकी" : "Unpaid", count: appointments.filter((a) => a.status !== "cancelled" && a.fee_minor > 0 && (!a.invoice_id || a.invoice_status !== "paid")).length },
                          { id: "cancelled", label: hi ? "रद्द" : "Cancelled", count: appointments.filter((a) => a.status === "cancelled").length },
                        ].map((flt) => (
                          <button
                            key={flt.id}
                            type="button"
                            role="tab"
                            aria-selected={receptionFilter === flt.id}
                            className={`cv-filter-chip ${receptionFilter === flt.id ? "active" : ""}`}
                            onClick={() => setReceptionFilter(flt.id)}
                          >
                            {flt.label} ({flt.count})
                          </button>
                        ))}
                      </div>
                    </div>

                    {/* SLA Timeout Escalation & Reassign Queue (hospital_staff) */}
                    {appointments.some((a) => a.acceptance_status === "sla_escalated" && a.status !== "cancelled" && a.status !== "completed") && (
                      <div style={{ marginBottom: "1rem", padding: "0.85rem", borderRadius: "10px", border: "1px solid #d97706", background: "rgba(217,119,6,0.08)", display: "grid", gap: "0.6rem" }}>
                        <strong style={{ fontSize: "0.9rem" }}>
                          {hi ? "SLA समयसीमा से बाहर भुगतान बुकिंग (पुनः सौंपें)" : "SLA Timeout Escalations — Paid Bookings Needing Reassignment"}
                        </strong>
                        {appointments
                          .filter((a) => a.acceptance_status === "sla_escalated" && a.status !== "cancelled" && a.status !== "completed")
                          .map((escAppt) => {
                            const candidates = (dashboard.doctors || []).filter(
                              (d) => d.id !== escAppt.doctor_id && d.verification_status === "verified" && d.is_active,
                            );
                            return (
                              <div key={escAppt.id} style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                                <span style={{ fontSize: "0.84rem" }}>
                                  CV-{escAppt.id} · {escAppt.doctor_name} ({escAppt.specialty}) · {new Date(escAppt.scheduled_for).toLocaleString(hi ? "hi-IN" : "en-IN")}
                                </span>
                                {candidates.length > 0 && (
                                  <button
                                    type="button"
                                    className="cv-button cv-button-secondary"
                                    onClick={() => perform(
                                      () => apiRequest(`/providers/appointments/${escAppt.id}/reassign`, token, {
                                        method: "POST",
                                        body: JSON.stringify({ new_doctor_id: candidates[0].id, reason: "Reassigned by clinic desk after SLA timeout." }),
                                      }),
                                      hi ? `डॉ. ${candidates[0].full_name} को सौंपा गया।` : `Reassigned to ${candidates[0].full_name}.`,
                                    )}
                                  >
                                    {hi ? `${candidates[0].full_name} को सौंपें` : `Reassign → ${candidates[0].full_name}`}
                                  </button>
                                )}
                              </div>
                            );
                          })}
                      </div>
                    )}

                    {/* Search Bar */}
                    <div style={{ marginBottom: "1rem" }}>
                      <input
                        type="text"
                        className="cv-input"
                        placeholder={hi ? "मरीज, डॉक्टर या अपॉइंटमेंट ID से खोजें…" : "Search by patient name, doctor, or appointment ID…"}
                        value={receptionSearch}
                        onChange={(e) => setReceptionSearch(e.target.value)}
                        style={{ maxWidth: "450px" }}
                      />
                    </div>

                    {/* Reception Appointment Rows */}
                    {(() => {
                      const todayIst = getISTDate(0);
                      const nowDt = new Date();
                      const filtered = appointments
                        .filter((a) => {
                          if (receptionFilter === "today") {
                            if (!a.scheduled_for) return false;
                            const apptIst = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date(a.scheduled_for));
                            if (apptIst !== todayIst) return false;
                          } else if (receptionFilter === "upcoming") {
                            if (a.status === "cancelled" || !a.scheduled_for || new Date(a.scheduled_for) < nowDt) return false;
                          } else if (receptionFilter === "unpaid") {
                            if (a.status === "cancelled" || !(a.fee_minor > 0) || (a.invoice_id && a.invoice_status === "paid")) return false;
                          } else if (receptionFilter !== "all" && a.status !== receptionFilter) {
                            return false;
                          }
                          if (!receptionSearch.trim()) return true;
                          const q = receptionSearch.toLowerCase();
                          return (
                            String(a.id).includes(q) ||
                            String(a.patient_user_id).includes(q) ||
                            (a.doctor_name || "").toLowerCase().includes(q) ||
                            (a.specialty || "").toLowerCase().includes(q)
                          );
                        });

                      if (filtered.length === 0) {
                        return (
                          <div style={{ padding: "2rem", textAlign: "center", color: "var(--cv-text-muted)" }}>
                            <p style={{ margin: 0 }}>
                              {hi ? "इस फ़िल्टर के तहत कोई अपॉइंटमेंट नहीं मिला।" : "No appointments found matching current filter."}
                            </p>
                          </div>
                        );
                      }

                      return (
                        <div style={{ display: "flex", flexDirection: "column", gap: "0.8rem" }}>
                          {filtered.map((appt) => {
                            const isScheduled = appt.status === "scheduled";
                            const isConfirmed = appt.status === "confirmed";
                            const isCancelled = appt.status === "cancelled";
                            return (
                              <div
                                key={appt.id}
                                style={{
                                  display: "flex",
                                  justifyContent: "space-between",
                                  alignItems: "center",
                                  padding: "1rem 1.2rem",
                                  borderRadius: "8px",
                                  border: "1px solid var(--cv-border-soft)",
                                  background: "var(--cv-surface)",
                                  flexWrap: "wrap",
                                  gap: "0.8rem",
                                }}
                              >
                                <div>
                                  <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
                                    <span style={{ fontWeight: "700", fontSize: "1rem" }}>
                                      {hi ? `विज़िट #${appt.id}` : `Visit #${appt.id}`}
                                    </span>
                                    <span style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
                                      {appt.scheduled_for ? formatAppointmentDateTime(appt.scheduled_for, language) : (hi ? "तिथि तय नहीं" : "Date TBD")}
                                    </span>
                                    <span className={`cv-badge ${isConfirmed ? "cv-badge-signed-pill" : isScheduled ? "cv-badge-draft-pill" : "cv-badge-routine"}`}>
                                      {appt.status.toUpperCase()}
                                    </span>
                                    <span className="cv-status" style={{ fontSize: "0.75rem", textTransform: "capitalize" }}>
                                      {appt.consultation_type?.replace("_", " ")}
                                    </span>
                                  </div>

                                  <div style={{ marginTop: "0.3rem", fontSize: "0.88rem" }}>
                                    <span><b>{hi ? "रोगी:" : "Patient:"}</b> {hi ? `रोगी #${appt.patient_user_id}` : `Patient #${appt.patient_user_id}`}</span>
                                    <span style={{ margin: "0 0.5rem", color: "var(--cv-border-soft)" }}>|</span>
                                    <span><b>{hi ? "डॉक्टर:" : "Doctor:"}</b> {appt.doctor_name ? formatDoctorName(appt.doctor_name) : (hi ? "नियुक्त डॉक्टर" : "Assigned Doctor")} ({appt.specialty || (hi ? "क्लिनिक" : "Clinic")})</span>
                                    <span style={{ margin: "0 0.5rem", color: "var(--cv-border-soft)" }}>|</span>
                                    <span><b>{hi ? "शुल्क:" : "Fee:"}</b> {formatMoney(appt.fee_minor || 0)}</span>
                                  </div>

                                  {appt.invoice_id && (
                                    <div style={{ marginTop: "0.2rem", fontSize: "0.8rem", color: "var(--cv-success-text)" }}>
                                      {hi ? `इनवॉइस जारी (#${appt.invoice_id} • स्थिति: ${appt.invoice_status || "issued"})` : `Invoiced (Invoice #${appt.invoice_id} • Status: ${appt.invoice_status || "issued"})`}
                                    </div>
                                  )}
                                </div>

                                {/* Desk Actions */}
                                <div className="cv-card-actions" style={{ marginTop: 0 }}>
                                  {isScheduled && (
                                    <button
                                      type="button"
                                      className="cv-button cv-button-primary"
                                      onClick={() => confirmAppointment(appt.id)}
                                      disabled={saving}
                                      title="Mark patient arrived and confirm check-in"
                                    >
                                      ✓ {hi ? "पुष्टि करें" : "Confirm"}
                                    </button>
                                  )}

                                  {["scheduled", "confirmed"].includes(appt.status) && appt.scheduled_for && new Date(appt.scheduled_for) >= new Date() && (
                                    <button
                                      type="button"
                                      className="cv-button cv-button-quiet"
                                      onClick={() => {
                                        setRescheduleTarget(appt);
                                        setRescheduleTime("");
                                        setRescheduleType(appt.consultation_type || "in_person");
                                        setRescheduleReason("");
                                      }}
                                      disabled={rescheduleBusy || saving}
                                    >
                                      {hi ? "समय बदलें" : "Reschedule"}
                                    </button>
                                  )}

                                  {!appt.invoice_id && appt.fee_minor > 0 && !isCancelled && (
                                    <button
                                      type="button"
                                      className="cv-button cv-button-secondary"
                                      onClick={() => setInvoiceTarget(appt)}
                                      disabled={saving}
                                      title="Generate hospital invoice for this visit"
                                    >
                                      ₹ {hi ? "इनवॉइस जारी करें" : "Issue Invoice"}
                                    </button>
                                  )}

                                  {appt.invoice_id && (
                                    <button
                                      type="button"
                                      className="cv-button cv-button-quiet"
                                      onClick={() => downloadInvoicePdf(appt.invoice_id, appt.invoice_id)}
                                      title="Download binary PDF invoice"
                                    >
                                      📥 {hi ? "इनवॉइस PDF" : "Invoice PDF"}
                                    </button>
                                  )}

                                  {!isCancelled && appt.status !== "completed" && (
                                    <button
                                      type="button"
                                      className="cv-button cv-button-secondary"
                                      onClick={async () => {
                                        try {
                                          await apiRequest(`/providers/appointments/${appt.id}/complete`, token, { method: "POST" });
                                          toast(hi ? "विज़िट पूर्ण हुई; +24h अनुस्मारक निर्धारित।" : "Visit completed; +24h reminder scheduled.", "success", { language });
                                          await loadDashboard();
                                        } catch (err) {
                                          toast(err?.message || (hi ? "विज़िट पूर्ण नहीं हो सकी।" : "Could not complete visit."), "error", { language });
                                        }
                                      }}
                                      disabled={saving}
                                    >
                                      {hi ? "पूर्ण करें" : "Complete"}
                                    </button>
                                  )}

                                  {appt.status === "completed" && (
                                    <button
                                      type="button"
                                      className="cv-button cv-button-secondary"
                                      onClick={() => setFollowupTarget(appt)}
                                      disabled={saving}
                                    >
                                      {hi ? "फ़ॉलो-अप चेक-इन भेजें" : "Send Follow-Up Check-In"}
                                    </button>
                                  )}

                                  {!isCancelled && (
                                    <button
                                      type="button"
                                      className="cv-button cv-button-quiet"
                                      onClick={() => { setCancelTarget(appt); setCancelReason(""); }}
                                      disabled={saving}
                                    >
                                      ✕ {hi ? "रद्द करें" : "Cancel"}
                                    </button>
                                  )}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      );
                    })()}
                  </section>

                  {/* Facility Invoices & Billing Desk Ledger */}
                  {invoices.length > 0 && (
                    <section className="cv-card" style={{ marginTop: "1.5rem" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px", marginBottom: "1rem" }}>
                        <div>
                          <h2 style={{ margin: 0, fontSize: "1.2rem" }}>
                            ₹ {hi ? "अस्पताल बिलिंग लेज़र" : "Hospital Facility Invoices Ledger"}
                          </h2>
                          <p style={{ margin: "0.2rem 0 0 0", fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
                            {hi ? "अस्पताल से जारी किए गए इनवॉइस और भुगतान स्थिति" : "Official hospital issued bills and verification records"}
                          </p>
                        </div>
                        <span style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
                          Total: {invoices.length} invoices
                        </span>
                      </div>

                      <div style={{ display: "flex", flexDirection: "column", gap: "0.6rem" }}>
                        {invoices.slice(0, 5).map((inv) => (
                          <div
                            key={inv.id}
                            style={{
                              display: "flex",
                              justifyContent: "space-between",
                              alignItems: "center",
                              padding: "0.8rem 1rem",
                              borderRadius: "6px",
                              border: "1px solid var(--cv-border-soft)",
                              background: "var(--cv-surface-soft)",
                              flexWrap: "wrap",
                              gap: "0.5rem",
                            }}
                          >
                            <div>
                              <b>{inv.invoice_number}</b> — {inv.description}
                              <div style={{ fontSize: "0.8rem", color: "var(--cv-text-muted)", marginTop: "2px" }}>
                                Created: {new Date(inv.created_at).toLocaleDateString()} • Amount: {formatMoney(inv.amount_minor)} • Status: <span style={{ textTransform: "uppercase", fontWeight: "700" }}>{inv.status}</span>
                              </div>
                            </div>
                            <button
                              type="button"
                              className="cv-btn cv-btn-xs cv-btn-outline"
                              onClick={() => downloadInvoicePdf(inv.id, inv.invoice_number)}
                            >
                              📥 Download PDF
                            </button>
                          </div>
                        ))}
                      </div>
                    </section>
                  )}

                  {/* Clinicians at this hospital */}
                  <section className="cv-card" style={{ marginTop: "1.5rem" }}>
                    <h2>{hi ? "इस अस्पताल के डॉक्टर" : "Clinicians On-Duty at this Hospital"}</h2>
                    {dashboard.doctors?.length ? dashboard.doctors.map((doctor) => (
                      <div className="cv-review-row" key={doctor.id}>
                        <span>
                          <strong>{formatDoctorName(doctor.full_name)}</strong><br />
                          {doctor.specialties.join(", ")} · Status: {doctor.verification_status} · Fee: {formatMoney(doctor.fee_minor || 0)} · {doctor.schedules.length} {hi ? "समय-सारणी" : "schedule entries"}
                        </span>
                      </div>
                    )) : (
                      <p className="cv-subtle">{hi ? "अभी डॉक्टर प्रोफ़ाइल नहीं हैं।" : "No clinician profiles are assigned to this hospital."}</p>
                    )}
                  </section>
                </>
              ) : (
                <>
                  {/* Hospital Administrator Management View */}
                  <div className="cv-metrics">
                    <MetricCard icon="♙" label={hi ? "डॉक्टर" : "Doctors"} value={dashboard.doctor_count} note={hi ? "इस अस्पताल में" : "Assigned to this hospital"} />
                    <MetricCard icon="▦" label={hi ? "अपॉइंटमेंट" : "Appointments"} value={dashboard.appointment_count} note={hi ? "इस अस्पताल में" : "Scoped to this hospital"} />
                  </div>
                  {user?.role === "hospital_admin" && (
                    <>
                      {faqOpsSummary && (
                        <section className="cv-card cv-admin-jump-card" aria-label={hi ? "क्लिनिक इंटेलिजेंस व FAQ संचालन सारांश" : "Clinic Intelligence and FAQ Ops summary"}>
                          <div className="cv-admin-jump-copy">
                            <span className="eyebrow">{hi ? "एस्केलेशन QA व FAQ संचालन" : "ESCALATION QA & FAQ OPS"}</span>
                            <h2>{hi ? "क्लिनिक इंटेलिजेंस व FAQ संचालन" : "Clinic Intelligence & FAQ Ops"}</h2>
                            <p className="cv-subtle" style={{ margin: "4px 0 0" }}>
                              {hi
                                ? `${faqOpsSummary.open_gaps_count ?? 0} खुले FAQ अंतराल · समाधान दर ${faqOpsSummary.resolution_rate_percent != null ? `${faqOpsSummary.resolution_rate_percent}%` : "—"} (अधूरे/abandoned बाहर: ${faqOpsSummary.abandoned_count ?? 0}) · औसत प्रतीक्षा ${faqOpsSummary.average_handoff_wait_minutes != null ? `${faqOpsSummary.average_handoff_wait_minutes}m` : "—"}`
                                : `${faqOpsSummary.open_gaps_count ?? 0} open FAQ gaps · Resolution rate ${faqOpsSummary.resolution_rate_percent != null ? `${faqOpsSummary.resolution_rate_percent}%` : "—"} (excludes ${faqOpsSummary.abandoned_count ?? 0} abandoned) · Avg wait ${faqOpsSummary.average_handoff_wait_minutes != null ? `${faqOpsSummary.average_handoff_wait_minutes}m` : "—"}`}
                            </p>
                          </div>
                          <button
                            type="button"
                            className="cv-button cv-button-secondary"
                            onClick={() => onNavigate?.("Administration")}
                          >
                            {hi ? "प्रशासन में खोलें" : "Open in Administration"}
                          </button>
                        </section>
                      )}
                      <form className="cv-card cv-form" onSubmit={saveHospital}>
                        <h2>{hi ? "अस्पताल प्रोफ़ाइल" : "Hospital profile"}</h2>
                        {Object.entries(hospitalForm).map(([field, value]) => (
                          <label key={field}>
                            {field.replaceAll("_", " ")}
                            <input value={value} onChange={(event) => setHospitalForm({ ...hospitalForm, [field]: event.target.value })} />
                          </label>
                        ))}
                        <button className="cv-button cv-button-primary" disabled={saving}>
                          {hi ? "बदलाव सेव करें" : "Save hospital details"}
                        </button>
                      </form>
                      <HospitalGeoEditor
                        hospital={dashboard.hospital}
                        token={token}
                        language={language}
                        onUpdated={() => loadDashboard()}
                      />
                      <form className="cv-card cv-form" onSubmit={addDoctor}>
                        <h2>{hi ? "डॉक्टर प्रोफ़ाइल जोड़ें" : "Step 1: Add a clinician profile"}</h2>
                        <label>{hi ? "पूरा नाम" : "Full name"}<input required minLength={2} value={newDoctor.full_name} onChange={(event) => setNewDoctor({ ...newDoctor, full_name: event.target.value })} /></label>
                        <label>{hi ? "विशेषज्ञता" : "Specialty"}<input required value={newDoctor.specialty} onChange={(event) => setNewDoctor({ ...newDoctor, specialty: event.target.value })} /></label>
                        <div className="cv-form-row">
                          <label>{hi ? "अनुभव (वर्ष)" : "Experience (years)"}<input type="number" min="0" max="80" value={newDoctor.experience_years} onChange={(event) => setNewDoctor({ ...newDoctor, experience_years: event.target.value })} /></label>
                          <label>{hi ? "परामर्श शुल्क (₹)" : "Consultation fee (₹)"}<input type="number" min="0" max="100000" step="0.01" value={newDoctor.fee} onChange={(event) => setNewDoctor({ ...newDoctor, fee: event.target.value })} /></label>
                        </div>
                        <label>{hi ? "परिचय" : "Biography"}<textarea rows={3} maxLength={2000} value={newDoctor.bio} onChange={(event) => setNewDoctor({ ...newDoctor, bio: event.target.value })} /></label>
                        <button className="cv-button cv-button-secondary" disabled={saving}>{saving && <InlineSpinner />}{hi ? "समीक्षा हेतु भेजें" : "Create pending profile"}</button>
                      </form>
                      {createdDoctorPrompt && (
                        <form className="cv-card cv-form cv-guided-step-card" onSubmit={createDoctorLoginAccount}>
                          <div className="cv-card-heading">
                            <div>
                              <span className="eyebrow">{hi ? "चरण 2 · वैकल्पिक" : "STEP 2 · PORTAL LOGIN"}</span>
                              <h2>{hi ? `${createdDoctorPrompt.full_name} के लिए लॉगिन खाता बनाएँ` : `Create Login Account for ${createdDoctorPrompt.full_name}`}</h2>
                            </div>
                            <button type="button" className="cv-button cv-button-quiet" onClick={() => setCreatedDoctorPrompt(null)}>
                              {hi ? "बाद में" : "Skip"}
                            </button>
                          </div>
                          <p className="cv-subtle">
                            {hi
                              ? `प्रोफ़ाइल #${createdDoctorPrompt.id} (${createdDoctorPrompt.specialty}) अस्पताल #${dashboard.hospital.id} से जुड़ी है।`
                              : `Doctor profile #${createdDoctorPrompt.id} (${createdDoctorPrompt.specialty}) is linked to your hospital (#${dashboard.hospital.id}).`}
                          </p>
                          <div className="cv-alert cv-alert-warning" role="status" style={{ fontSize: "0.85rem" }}>
                            {hi
                              ? "प्लेटफ़ॉर्म एडमिन सत्यापन लंबित — सत्यापित होने तक देखभाल खोजें (Find Care) से छिपा रहेगा।"
                              : "Pending Platform Admin Verification — hidden from Find Care until verified."}
                          </div>
                          <label>{hi ? "ईमेल" : "Doctor Login Email"}<input required type="email" value={doctorAccountForm.email} onChange={(e) => setDoctorAccountForm({ ...doctorAccountForm, email: e.target.value })} /></label>
                          <div className="cv-form-row">
                            <label>{hi ? "पासवर्ड (12+ अक्षर)" : "Temporary Password (12+ chars)"}<input required type="password" minLength={12} value={doctorAccountForm.password} onChange={(e) => setDoctorAccountForm({ ...doctorAccountForm, password: e.target.value })} /></label>
                            <label>{hi ? "पासवर्ड पुष्टि" : "Confirm Password"}<input required type="password" minLength={12} value={doctorAccountForm.password_confirmation} onChange={(e) => setDoctorAccountForm({ ...doctorAccountForm, password_confirmation: e.target.value })} /></label>
                          </div>
                          <button type="submit" className="cv-button cv-button-primary" disabled={saving}>
                            {saving && <InlineSpinner />}
                            {hi ? "डॉक्टर लॉगिन खाता बनाएँ" : "Create Login Account for This Doctor"}
                          </button>
                        </form>
                      )}
                    </>
                  )}
                  <section className="cv-card">
                    <div className="cv-card-heading">
                      <h2>{hi ? "इस अस्पताल के डॉक्टर" : "Clinicians at this hospital"}</h2>
                      <input
                        type="text"
                        className="cv-input"
                        style={{ maxWidth: "240px" }}
                        placeholder={hi ? "नाम या विशेषज्ञता खोजें…" : "Filter clinicians…"}
                        value={clinicianSearch}
                        onChange={(e) => setClinicianSearch(e.target.value)}
                      />
                    </div>
                    {(() => {
                      const list = (dashboard.doctors || []).filter((doc) => {
                        if (!clinicianSearch.trim()) return true;
                        const q = clinicianSearch.toLowerCase();
                        return doc.full_name.toLowerCase().includes(q) || (doc.specialty || "").toLowerCase().includes(q);
                      });
                      return list.length ? list.map((doctor) => (
                        <div className="cv-review-row" key={doctor.id}>
                          <span>
                            <strong>{doctor.full_name}</strong><br />
                            {doctor.specialties.join(", ")} · {doctor.verification_status === "verified" ? (hi ? "सत्यापित" : "Verified") : (hi ? "प्लेटफ़ॉर्म एडमिन सत्यापन लंबित — सत्यापित होने तक Find Care से छिपा रहेगा" : "Pending Platform Admin Verification — hidden from Find Care until verified")} · {doctor.schedules.length} {hi ? "समय-सारणी" : "schedule entries"}
                          </span>
                        </div>
                      )) : <p className="cv-subtle">{hi ? "अभी डॉक्टर प्रोफ़ाइल नहीं हैं।" : "No matching clinician profiles assigned to this hospital."}</p>;
                    })()}
                  </section>
                  {user?.role === "hospital_admin" && (
                    <Suspense fallback={<SkeletonLoader lines={4} label={hi ? "क्लिनिक पायलट हब लोड हो रहा है…" : "Loading clinic pilot hub…"} />}>
                      <ClinicPilotHub
                        token={token}
                        user={user}
                        hospitals={[dashboard.hospital]}
                        language={language}
                      />
                    </Suspense>
                  )}
                </>
              )}
            </>
          )}

          {user?.role === "platform_admin" && (
            <>
              <div className="cv-metrics" aria-label={hi ? "सत्यापन कतार सारांश" : "Verification queue summary"}>
                <MetricCard icon="⌂" label={hi ? "लंबित अस्पताल" : "Pending Hospitals"} value={reviewQueue.hospitals?.length || 0} note={hi ? "समीक्षा प्रतीक्षित" : "Awaiting verification"} />
                <MetricCard icon="♙" label={hi ? "लंबित डॉक्टर" : "Pending Doctors"} value={reviewQueue.doctors?.length || 0} note={hi ? "समीक्षा प्रतीक्षित" : "Clinician review queue"} />
                <MetricCard icon="✓" label={hi ? "लंबित योग्यताएँ" : "Pending Qualifications"} value={reviewQueue.qualifications?.length || 0} note={hi ? "डिग्री सत्यापन" : "Credential verification"} />
              </div>

              <section className="cv-card">
                <div className="cv-card-heading">
                  <div>
                    <span className="eyebrow">{hi ? "प्लेटफ़ॉर्म समीक्षा कतार" : "VERIFICATION REVIEW WORKBENCH"}</span>
                    <h2>{hi ? "प्रदाता एवं योग्यता अनुमोदन" : "Pending Verifications"}</h2>
                  </div>
                </div>
                <div className="cv-filter-bar" role="tablist" aria-label={hi ? "समीक्षा श्रेणियाँ" : "Review queue tabs"}>
                  {[
                    { id: "hospitals", label: hi ? `अस्पताल (${reviewQueue.hospitals?.length || 0})` : `Hospitals (${reviewQueue.hospitals?.length || 0})` },
                    { id: "doctors", label: hi ? `डॉक्टर (${reviewQueue.doctors?.length || 0})` : `Doctors (${reviewQueue.doctors?.length || 0})` },
                    { id: "qualifications", label: hi ? `योग्यताएँ (${reviewQueue.qualifications?.length || 0})` : `Qualifications (${reviewQueue.qualifications?.length || 0})` },
                  ].map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={reviewTab === tab.id}
                      className={`cv-filter-chip ${reviewTab === tab.id ? "active" : ""}`}
                      onClick={() => setReviewTab(tab.id)}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>

                {reviewTab === "hospitals" && (
                  reviewQueue.hospitals?.length ? (
                    <div className="cv-notification-list">
                      {reviewQueue.hospitals.map((hospital) => (
                        <article key={hospital.id} className="cv-review-row cv-review-card-row">
                          <div className="cv-review-main">
                            <strong>{hospital.name}</strong>
                            <p className="cv-subtle">{hospital.city}, {hospital.state} · {hospital.departments}</p>
                            <details className="cv-review-details">
                              <summary>{hi ? "अस्पताल विवरण देखें" : "Inspect details"}</summary>
                              <p>{hospital.description || (hi ? "कोई विवरण नहीं।" : "No additional description.")}</p>
                              <small>{hi ? "पता" : "Address"}: {hospital.address || "—"} · {hi ? "फ़ोन" : "Phone"}: {hospital.phone || "—"}</small>
                            </details>
                          </div>
                          <div className="cv-card-actions" style={{ marginTop: 0 }}>
                            <button type="button" className="cv-button cv-button-primary" disabled={saving} onClick={() => review("hospitals", hospital.id, "verified")}>
                              ✓ {hi ? "सत्यापित करें" : "Verify"}
                            </button>
                            <button type="button" className="cv-button cv-button-quiet" disabled={saving} onClick={() => review("hospitals", hospital.id, "rejected")}>
                              ✕ {hi ? "अस्वीकार करें" : "Reject"}
                            </button>
                          </div>
                        </article>
                      ))}
                    </div>
                  ) : <EmptyState icon="⌂" title={hi ? "कोई लंबित अस्पताल नहीं" : "No pending hospitals"} description={hi ? "सभी पंजीकृत अस्पताल समीक्षित हैं।" : "All submitted hospitals have been reviewed."} />
                )}

                {reviewTab === "doctors" && (
                  reviewQueue.doctors?.length ? (
                    <div className="cv-notification-list">
                      {reviewQueue.doctors.map((doctor) => (
                        <article key={doctor.id} className="cv-review-row cv-review-card-row">
                          <div className="cv-review-main">
                            <strong>{doctor.full_name}</strong>
                            <p className="cv-subtle">{doctor.specialty} · {doctor.hospital_name || (hi ? "अस्पताल संलग्न नहीं" : "Independent")} · {formatMoney(doctor.fee_minor)}</p>
                            <details className="cv-review-details">
                              <summary>{hi ? "प्रोफ़ाइल विवरण देखें" : "Inspect profile"}</summary>
                              <p>{doctor.bio || (hi ? "परिचय उपलब्ध नहीं।" : "No biography provided.")}</p>
                              <small>{hi ? "अनुभव" : "Experience"}: {doctor.experience_years} yrs · {hi ? "भाषाएँ" : "Languages"}: {(doctor.languages || []).join(", ") || "—"}</small>
                            </details>
                          </div>
                          <div className="cv-card-actions" style={{ marginTop: 0 }}>
                            <button type="button" className="cv-button cv-button-primary" disabled={saving} onClick={() => review("doctors", doctor.id, "verified")}>
                              ✓ {hi ? "सत्यापित करें" : "Verify"}
                            </button>
                            <button type="button" className="cv-button cv-button-quiet" disabled={saving} onClick={() => review("doctors", doctor.id, "rejected")}>
                              ✕ {hi ? "अस्वीकार करें" : "Reject"}
                            </button>
                          </div>
                        </article>
                      ))}
                    </div>
                  ) : <EmptyState icon="♙" title={hi ? "कोई लंबित डॉक्टर नहीं" : "No pending doctors"} description={hi ? "सभी डॉक्टर प्रोफ़ाइल समीक्षित हैं।" : "All submitted clinician profiles have been reviewed."} />
                )}

                {reviewTab === "qualifications" && (
                  reviewQueue.qualifications?.length ? (
                    <div className="cv-notification-list">
                      {reviewQueue.qualifications.map((qual) => (
                        <article key={qual.id} className="cv-review-row cv-review-card-row">
                          <div className="cv-review-main">
                            <strong>{qual.degree}</strong>
                            <p className="cv-subtle">{qual.institution} · {qual.doctor_name || `Doctor #${qual.doctor_id}`}{qual.hospital_name ? ` (${qual.hospital_name})` : ""}</p>
                          </div>
                          <div className="cv-card-actions" style={{ marginTop: 0 }}>
                            <button type="button" className="cv-button cv-button-primary" disabled={saving} onClick={() => review("qualifications", qual.id, "verified")}>
                              ✓ {hi ? "सत्यापित करें" : "Verify"}
                            </button>
                            <button type="button" className="cv-button cv-button-quiet" disabled={saving} onClick={() => review("qualifications", qual.id, "rejected")}>
                              ✕ {hi ? "अस्वीकार करें" : "Reject"}
                            </button>
                          </div>
                        </article>
                      ))}
                    </div>
                  ) : <EmptyState icon="✓" title={hi ? "कोई लंबित योग्यता नहीं" : "No pending qualifications"} description={hi ? "सभी योग्यता अनुरोध समीक्षित हैं।" : "All submitted clinician credentials have been reviewed."} />
                )}
              </section>

              <form className="cv-card cv-form" onSubmit={addHospital}>
                <h2>{hi ? "नया अस्पताल पंजीकृत करें" : "Register a new hospital"}</h2>
                <div className="cv-form-row">
                  <label>{hi ? "अस्पताल का नाम" : "Hospital name"}<input required value={newHospital.name} onChange={(e) => setNewHospital({ ...newHospital, name: e.target.value })} /></label>
                  <label>{hi ? "शहर" : "City"}<input required value={newHospital.city} onChange={(e) => setNewHospital({ ...newHospital, city: e.target.value })} /></label>
                </div>
                <div className="cv-form-row">
                  <label>{hi ? "राज्य" : "State"}<input required value={newHospital.state} onChange={(e) => setNewHospital({ ...newHospital, state: e.target.value })} /></label>
                  <label>{hi ? "विभाग" : "Departments"}<input value={newHospital.departments} onChange={(e) => setNewHospital({ ...newHospital, departments: e.target.value })} /></label>
                </div>
                <button className="cv-button cv-button-secondary" disabled={saving}>{saving && <InlineSpinner />}{hi ? "अस्पताल जोड़ें" : "Create hospital record"}</button>
              </form>
            </>
          )}
        </div>
      )}

      <AppointmentRescheduleModal
        isOpen={Boolean(rescheduleTarget)}
        onClose={() => { setRescheduleTarget(null); setRescheduleTime(""); setRescheduleReason(""); }}
        appointment={rescheduleTarget}
        token={token}
        rescheduleType={rescheduleType}
        setRescheduleType={setRescheduleType}
        rescheduleTime={rescheduleTime}
        setRescheduleTime={setRescheduleTime}
        rescheduleReason={rescheduleReason}
        setRescheduleReason={setRescheduleReason}
        rescheduleBusy={rescheduleBusy}
        onSubmit={submitRescheduleStaffAppointment}
        SlotPickerComponent={AppointmentSlotPicker}
        language={language}
      />

      <Modal
        isOpen={Boolean(followupTarget)}
        onClose={() => { if (!followupSending) setFollowupTarget(null); }}
        title={hi ? "फ़ॉलो-अप चेक-इन भेजें" : "Send Follow-Up Check-In"}
        size="small"
        language={language}
      >
        <div className="cv-form">
          <p className="cv-subtle">
            {hi
              ? `अपॉइंटमेंट #${followupTarget?.id} के लिए सुरक्षित द्विभाषी फ़ॉलो-अप अनुस्मारक भेजें।`
              : `Send a safe, non-prescriptive bilingual follow-up check-in for Appointment #${followupTarget?.id}.`}
          </p>
          <div className="cv-card-actions">
            <button type="button" className="cv-button cv-button-quiet" disabled={followupSending} onClick={() => setFollowupTarget(null)}>
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="button"
              className="cv-button cv-button-primary"
              disabled={followupSending}
              onClick={async () => {
                setFollowupSending(true);
                try {
                  await apiRequest(`/providers/appointments/${followupTarget.id}/reminders`, token, {
                    method: "POST",
                    body: JSON.stringify({ reminder_type: "post_visit_checkin", channel: "in_app" }),
                  });
                  toast(hi ? "फ़ॉलो-अप चेक-इन भेजा गया।" : "Follow-up check-in sent.", "success", { language });
                  setFollowupTarget(null);
                  await loadDashboard();
                } catch (err) {
                  toast(err?.message || (hi ? "चेक-इन नहीं भेजा जा सका।" : "Could not send check-in."), "error", { language });
                } finally {
                  setFollowupSending(false);
                }
              }}
            >
              {followupSending && <InlineSpinner size={13} />}
              <span>{hi ? "भेजें" : "Send Check-In"}</span>
            </button>
          </div>
        </div>
      </Modal>
      <Modal
        isOpen={Boolean(cancelTarget)}
        onClose={() => { if (!saving) { setCancelTarget(null); setCancelReason(""); } }}
        title={hi ? "अपॉइंटमेंट रद्द करें" : "Cancel appointment"}
        size="small"
        language={language}
      >
        <form className="cv-form" onSubmit={submitCancelStaffAppointment}>
          <p className="cv-subtle">
            {hi
              ? `अपॉइंटमेंट #${cancelTarget?.id} (${cancelTarget?.doctor_name || "Doctor"}) रद्द किया जा रहा है।`
              : `Cancelling Visit #${cancelTarget?.id} with ${formatDoctorName(cancelTarget?.doctor_name, { fallback: "Assigned Doctor" })}.`}
          </p>
          <label>
            {hi ? "रद्द करने का कारण (वैकल्पिक)" : "Cancellation reason (optional)"}
            <input
              type="text"
              maxLength={300}
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
              placeholder={hi ? "उदा., मरीज ने समय बदलने का अनुरोध किया" : "e.g., Patient requested cancellation"}
            />
          </label>
          <div className="cv-card-actions">
            <button type="button" className="cv-button cv-button-quiet" disabled={saving} onClick={() => setCancelTarget(null)}>
              {hi ? "वापस जाएँ" : "Keep visit"}
            </button>
            <button type="submit" className="cv-button cv-button-primary" disabled={saving}>
              {saving && <InlineSpinner />}
              {hi ? "रद्द करने की पुष्टि करें" : "Confirm cancel"}
            </button>
          </div>
        </form>
      </Modal>

      <Modal
        isOpen={Boolean(invoiceTarget)}
        onClose={() => { if (!saving) setInvoiceTarget(null); }}
        title={hi ? "डेस्क इनवॉइस जारी करें" : "Issue Front-Desk Invoice"}
        size="small"
        language={language}
      >
        <form className="cv-form" onSubmit={submitStaffInvoice}>
          <p className="cv-subtle">
            {hi
              ? `मरीज #${invoiceTarget?.patient_user_id} · अपॉइंटमेंट #${invoiceTarget?.id}`
              : `Patient #${invoiceTarget?.patient_user_id} · Visit #${invoiceTarget?.id}`}
          </p>
          <div className="cv-dialog-summary-box">
            <div><span>{hi ? "चिकित्सक" : "Clinician"}</span><strong>{formatDoctorName(invoiceTarget?.doctor_name, { fallback: "Doctor" })}</strong></div>
            <div><span>{hi ? "विशेषज्ञता" : "Specialty"}</span><strong>{invoiceTarget?.specialty || "Clinic"}</strong></div>
            <div><span>{hi ? "आधिकारिक परामर्श शुल्क" : "Authoritative Fee"}</span><strong>{formatMoney(invoiceTarget?.fee_minor || 0)}</strong></div>
          </div>
          <div className="cv-card-actions">
            <button type="button" className="cv-button cv-button-quiet" disabled={saving} onClick={() => setInvoiceTarget(null)}>
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button type="submit" className="cv-button cv-button-primary" disabled={saving}>
              {saving && <InlineSpinner />}
              {hi ? "इनवॉइस जारी करें" : "Confirm & Issue Invoice"}
            </button>
          </div>
        </form>
      </Modal>
    </>
  );
}

// Searchable directory of verified doctors and hospitals with AI matching and slot booking workflows.
export function CareDirectoryPage({
  token,
  onNavigate,
  onAppointmentBooked,
  language = "en",
  canBook = true,
  patient = null,
  preselectedDoctor = null,
  onPreselectedHandled,
  specialtyPrefill = "",
  onSpecialtyPrefillHandled,
}) {
  const toast = useToast();
  const [doctors, setDoctors] = useState([]);
  const [hospitals, setHospitals] = useState([]);
  const [loading, setLoading] = useState(true);
  const [directoryError, setDirectoryError] = useState("");
  const [bookingError, setBookingError] = useState("");
  const [activeModalProfile, setActiveModalProfile] = useState(null); // { type: "doctors" | "hospitals", id: string | number }
  const [query, setQuery] = useState("");
  const [locationFilter, setLocationFilter] = useState({ country_code: "IN", postal_code: "", lat: null, lng: null, radius_km: 25 });
  const [handoffContext, setHandoffContext] = useState(null);
  const [selectedDoctor, setSelectedDoctor] = useState(null);
  const [scheduledFor, setScheduledFor] = useState("");
  const bookingCommandRef = useRef(null);
  const [consultationType, setConsultationType] = useState("in_person");
  const [notes, setNotes] = useState("");
  const [doctorOffset, setDoctorOffset] = useState(0);
  const [hospitalOffset, setHospitalOffset] = useState(0);
  const [directoryTotals, setDirectoryTotals] = useState({ doctors: 0, hospitals: 0 });
  const [recommendationInput, setRecommendationInput] = useState({ symptoms: "", specialty: "", city: "", language: "", consultation_type: "" });
  const [recommendations, setRecommendations] = useState([]);
  const [recommendationBusy, setRecommendationBusy] = useState(false);
  const [recommendationError, setRecommendationError] = useState("");
  const [recommendationsLoaded, setRecommendationsLoaded] = useState(false);
  const pageSize = 12;
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const bookDialogRef = useRef(null);
  const bookBodyRef = useRef(null);
  const bookingTriggerRef = useRef(null);
  const savingRef = useRef(saving);
  const profileDetailsRef = useRef({});
  const profileRequestsRef = useRef(new Map());
  const hi = language === "hi";

  useEffect(() => { savingRef.current = saving; }, [saving]);

  async function loadDirectory(signal) {
    setLoading(true);
    setDirectoryError("");
    try {
      const createParams = (offset) => {
        const params = new URLSearchParams({ limit: String(pageSize), offset: String(offset) });
        if (query.trim()) params.set("search", query.trim());
        if (locationFilter.country_code) params.set("country_code", locationFilter.country_code);
        if (locationFilter.postal_code?.trim()) params.set("postal_code", locationFilter.postal_code.trim());
        if (locationFilter.lat != null && locationFilter.lng != null) {
          params.set("lat", String(locationFilter.lat));
          params.set("lng", String(locationFilter.lng));
          params.set("radius_km", String(locationFilter.radius_km || 25));
        }
        return params;
      };
      const [doctorPage, hospitalPage] = await Promise.all([
        apiRequest(`/providers/doctors?${createParams(doctorOffset)}`, token, { signal }),
        apiRequest(`/providers/hospitals?${createParams(hospitalOffset)}`, token, { signal }),
      ]);
      if (signal?.aborted) return;
      setDoctors(doctorPage.items);
      setHospitals(hospitalPage.items);
      setDirectoryTotals({ doctors: doctorPage.total, hospitals: hospitalPage.total });
    } catch (reason) {
      if (signal?.aborted) return;
      setDirectoryError(reason?.message || "Please try again.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }
  useEffect(() => {
    if (!specialtyPrefill) return;
    setQuery(specialtyPrefill);
    setRecommendationInput((prev) => ({ ...prev, specialty: specialtyPrefill }));
    setDoctorOffset(0);
    setHospitalOffset(0);
    onSpecialtyPrefillHandled?.();
  }, [specialtyPrefill, onSpecialtyPrefillHandled]);

  useEffect(() => {
    const controller = new AbortController();
    loadDirectory(controller.signal);
    return () => controller.abort();
  }, [token, query, doctorOffset, hospitalOffset, locationFilter.country_code, locationFilter.postal_code, locationFilter.lat, locationFilter.lng, locationFilter.radius_km]);

  useEffect(() => {
    if (!preselectedDoctor || !canBook) return undefined;
    const docId = preselectedDoctor.doctor_id || preselectedDoctor.id;
    let active = true;
    (async () => {
      try {
        const full = docId ? await apiRequest(`/providers/doctors/${docId}`, token) : preselectedDoctor;
        if (!active) return;
        setSelectedDoctor(full);
        setScheduledFor(preselectedDoctor.slotIso || "");
        setConsultationType(preselectedDoctor.consultationType || full?.consultation_types?.[0] || "in_person");
        setHandoffContext({
          conversation_id: preselectedDoctor.conversationId || preselectedDoctor.conversation_id || null,
          assessment_report_id: preselectedDoctor.assessmentReportId || preselectedDoctor.assessment_report_id || null,
          triage_urgency: preselectedDoctor.triageUrgency || preselectedDoctor.triage_urgency || null,
          specialty_hint: preselectedDoctor.specialtyHint || preselectedDoctor.specialty_hint || full?.specialty || null,
        });
        setBookingError("");
        setNotice("");
      } catch {
        if (!active) return;
        setSelectedDoctor({
          id: docId,
          full_name: preselectedDoctor.doctor_name || preselectedDoctor.full_name,
          specialty: preselectedDoctor.specialty || "",
          hospital_name: preselectedDoctor.hospital_name || "",
          fee_minor: preselectedDoctor.fee_minor || 0,
          consultation_types: preselectedDoctor.consultation_types || ["in_person"],
          schedules: preselectedDoctor.schedules || [],
        });
        setScheduledFor(preselectedDoctor.slotIso || "");
        setConsultationType(preselectedDoctor.consultationType || "in_person");
      } finally {
        if (active) onPreselectedHandled?.();
      }
    })();
    return () => { active = false; };
  }, [preselectedDoctor, canBook, token, onPreselectedHandled]);
  useEffect(() => {
    if (!selectedDoctor) return undefined;
    if (bookBodyRef.current) bookBodyRef.current.scrollTop = 0;
    bookDialogRef.current?.querySelector("button, input, select, textarea")?.focus?.({ preventScroll: true });
    function closeOnEscape(event) {
      if (event.key === "Escape" && !savingRef.current) setSelectedDoctor(null);
      if (event.key === "Tab" && bookDialogRef.current) {
        const focusable = [...bookDialogRef.current.querySelectorAll("button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href], [tabindex]:not([tabindex='-1'])")];
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus?.({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus?.({ preventScroll: true });
        }
      }
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      window.removeEventListener("keydown", closeOnEscape);
      bookingTriggerRef.current?.focus?.({ preventScroll: true });
    };
  }, [selectedDoctor]);

  async function loadProviderProfile(type, profileId) {
    const key = `${type}:${profileId}`;
    if (profileDetailsRef.current[key]) return profileDetailsRef.current[key];
    if (profileRequestsRef.current.has(key)) return profileRequestsRef.current.get(key);
    setProfileLoadingKey(key);
    setProfileErrors((current) => ({ ...current, [key]: "" }));
    const request = apiRequest(`/providers/${type}/${profileId}`, token)
      .then((fullProfile) => {
        profileDetailsRef.current[key] = fullProfile;
        setProfileDetails((current) => ({ ...current, [key]: fullProfile }));
        return fullProfile;
      })
      .catch((reason) => {
        const message = reason?.message || (hi ? "विवरण लोड नहीं हो सके।" : "Details could not be loaded.");
        setProfileErrors((current) => ({ ...current, [key]: message }));
        return null;
      })
      .finally(() => {
        profileRequestsRef.current.delete(key);
        setProfileLoadingKey((current) => current === key ? null : current);
      });
    profileRequestsRef.current.set(key, request);
    return await request;
  }

  async function showProfile(type, profile) {
    const key = `${type}:${profile.id}`;
    if (expandedProfileKey === key) {
      setExpandedProfileKey(null);
      return;
    }
    setExpandedProfileKey(key);
    await loadProviderProfile(type, profile.id);
  }

  function renderProfileDetails(type, profileId) {
    const key = `${type}:${profileId}`;
    const expanded = expandedProfileKey === key;
    return (
      <div className="cv-provider-inline-details" id={`provider-details-${type}-${profileId}`} aria-live="polite" hidden={!expanded}>
        {expanded && <ProviderInlineDetails
            type={type}
            detail={profileDetails[key]}
            loading={profileLoadingKey === key}
            error={profileErrors[key]}
            onRetry={() => loadProviderProfile(type, profileId)}
            language={language}
          />}
      </div>
    );
  }

  async function getRecommendations(event) {
    event?.preventDefault?.();
    setRecommendationBusy(true);
    setRecommendationError("");
    setRecommendations([]);
    setRecommendationsLoaded(false);
    try {
      const payload = Object.fromEntries(
        Object.entries(recommendationInput).map(([key, value]) => [
          key,
          value.trim() || (key === "symptoms" ? "" : null),
        ]),
      );
      setRecommendations(await apiRequest("/providers/recommendations", token, {
        method: "POST",
        body: JSON.stringify(payload),
      }));
      setRecommendationsLoaded(true);
    } catch (reason) {
      setRecommendationError(reason?.message || "Recommendations could not be loaded.");
    } finally {
      setRecommendationBusy(false);
    }
  }

  async function bookVisit(event) {
    event.preventDefault();
    if (!selectedDoctor || !scheduledFor || saving) return;
    setSaving(true);
    setBookingError("");
    setNotice("");
    try {
      const booking = {
        doctor_id: selectedDoctor.id,
        scheduled_for: scheduledFor,
        consultation_type: consultationType,
        notes: notes.trim() || null,
        ...(handoffContext?.conversation_id ? { conversation_id: Number(handoffContext.conversation_id) } : {}),
        ...(handoffContext?.assessment_report_id ? { assessment_report_id: Number(handoffContext.assessment_report_id) } : {}),
        ...(handoffContext?.triage_urgency ? { triage_urgency: handoffContext.triage_urgency } : {}),
        ...(handoffContext?.specialty_hint ? { specialty_hint: handoffContext.specialty_hint } : {}),
      };
      const fingerprint = JSON.stringify(booking);
      if (bookingCommandRef.current?.fingerprint !== fingerprint) {
        bookingCommandRef.current = { fingerprint, key: createIdempotencyKey() };
      }
      const createdAppointment = await apiRequest("/providers/appointments", token, {
        method: "POST",
        headers: { "Idempotency-Key": bookingCommandRef.current.key },
        body: JSON.stringify(booking),
      });
      if (!createdAppointment?.id || createdAppointment.status !== "scheduled") {
        throw new Error(hi ? "सर्वर ने बुकिंग की पुष्टि नहीं की।" : "The server did not confirm the appointment booking.");
      }
      setNotice(hi ? "अपॉइंटमेंट बुक हो गया है।" : "Your appointment was booked successfully.");
      toast(hi ? "अपॉइंटमेंट सफलतापूर्वक बुक हो गया।" : "Appointment booked successfully.", "success", { language });
      setSelectedDoctor(null);
      setScheduledFor("");
      setNotes("");
      bookingCommandRef.current = null;
      if (onAppointmentBooked) onAppointmentBooked(createdAppointment);
      else onNavigate("Appointments");
    } catch (reason) {
      const msg = reason?.message || (hi ? "अपॉइंटमेंट बुक नहीं हो पाया।" : "The appointment could not be booked.");
      setBookingError(msg);
      toast(msg, "error", { language });
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <TopProgressBar active={loading || recommendationBusy || saving} label={hi ? "केयर डायरेक्टरी लोड हो रही है…" : "Loading care directory…"} />
      <ScreenTitle title={hi ? "देखभाल खोजें" : "Find care"} description={hi ? "डॉक्टर और अस्पतालों की लाइव डायरेक्टरी ब्राउज़ करें।" : "Browse the live doctor and hospital directory. Bookings are sent to the clinic API."} />
      {canBook && !patient && (
        <div className="cv-alert cv-alert-warning" role="region" aria-label={hi ? "स्वास्थ्य प्रोफ़ाइल अनुस्मारक" : "Health Profile reminder"} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px", marginBottom: "14px" }}>
          <span>
            <strong>{hi ? "वैकल्पिक सुझाव:" : "Optional tip:"}</strong>{" "}
            {hi ? "अपनी आयु और लिंग प्रोफ़ाइल पूरी करने के लिए स्वास्थ्य प्रोफ़ाइल जोड़ें — आप फिर भी तुरंत बुक कर सकते हैं।" : "Complete your Health Profile so clinicians see your age & demographics — you can still book right away."}
          </span>
          <button type="button" className="cv-button cv-button-secondary" onClick={() => onNavigate?.("Profile")}>
            {hi ? "प्रोफ़ाइल पूरी करें →" : "Complete profile →"}
          </button>
        </div>
      )}
      {directoryError && <InlineError message={directoryError} onRetry={() => loadDirectory()} />}
      {bookingError && !selectedDoctor && <InlineError message={bookingError} />}
      {notice && <div className="cv-success" role="status">{notice}</div>}
      <LocationSearchBar
        value={locationFilter}
        onChange={(next) => { setLocationFilter(next); setDoctorOffset(0); setHospitalOffset(0); }}
        language={language}
      />
      <label className="cv-search">
        <span aria-hidden="true">⌕</span>
        <span className="cv-sr-only">{hi ? "नाम, विशेषज्ञता या शहर से खोजें" : "Search by name, specialty, or location"}</span>
        <input value={query} onChange={(event) => { setQuery(event.target.value); setDoctorOffset(0); setHospitalOffset(0); }} placeholder={hi ? "डॉक्टर, विशेषज्ञता या शहर खोजें…" : "Search doctors, specialties, hospitals, or cities…"} />
        {query && <button type="button" onClick={() => setQuery("")} aria-label={hi ? "खोज साफ़ करें" : "Clear search"}>×</button>}
      </label>
      <form className="cv-card cv-form cv-recommendation-form" onSubmit={getRecommendations}>
        <div><span className="eyebrow">{hi ? "पारदर्शी मिलान" : "EXPLAINABLE MATCHING"}</span><h2>{hi ? "देखभाल विकल्प खोजें" : "Explore matching care options"}</h2></div>
        <label>{hi ? "लक्षण या विशेषज्ञता" : "Symptoms or specialty"}<textarea rows={2} maxLength={1000} value={recommendationInput.symptoms} onChange={(event) => setRecommendationInput({ ...recommendationInput, symptoms: event.target.value })} placeholder={hi ? "उदाहरण: सीने में दर्द" : "For example: chest pain"} /></label>
        <div className="cv-form-row">
          <label>{hi ? "शहर" : "City"}<input value={recommendationInput.city} onChange={(event) => setRecommendationInput({ ...recommendationInput, city: event.target.value })} /></label>
          <label>{hi ? "भाषा" : "Language"}<input value={recommendationInput.language} onChange={(event) => setRecommendationInput({ ...recommendationInput, language: event.target.value })} placeholder="Hindi, English…" /></label>
        </div>
        <div className="cv-form-row">
          <label>{hi ? "विशेषज्ञता" : "Specialty"}<input value={recommendationInput.specialty} onChange={(event) => setRecommendationInput({ ...recommendationInput, specialty: event.target.value })} /></label>
          <label>{hi ? "परामर्श प्रकार" : "Consultation type"}<select value={recommendationInput.consultation_type} onChange={(event) => setRecommendationInput({ ...recommendationInput, consultation_type: event.target.value })}><option value="">{hi ? "कोई भी" : "Any"}</option><option value="in_person">{hi ? "व्यक्तिगत" : "In person"}</option><option value="online">{hi ? "ऑनलाइन" : "Online"}</option><option value="phone">{hi ? "फ़ोन पर" : "Phone"}</option></select></label>
        </div>
        <button className="cv-button cv-button-secondary" disabled={recommendationBusy}>{recommendationBusy && <InlineSpinner />}{recommendationBusy ? (hi ? "खोज रहे हैं…" : "Finding matches…") : (hi ? "मिलान देखें" : "Show matches")}</button>
        <p className="cv-subtle">{hi ? "मिलान केवल सत्यापित प्रोफ़ाइल के प्रकाशित मानदंडों पर आधारित हैं। यह निदान या डॉक्टर की गुणवत्ता रेटिंग नहीं है।" : "Matches use only verified profiles and the criteria you provide. They are not a diagnosis or provider-quality ratings."}</p>
      </form>
      {recommendationError && <InlineError message={recommendationError} onRetry={() => getRecommendations()} />}
      {recommendationsLoaded && recommendations.length === 0 && <EmptyState title={hi ? "कोई मेल नहीं मिला" : "No matching providers"} description={hi ? "प्रकाशित सत्यापित प्रोफ़ाइल आपके दिए मानदंडों से मेल नहीं खातीं। मानदंड बदलकर फिर प्रयास करें।" : "No verified published profiles match those criteria. Adjust the filters and try again."} />}
      {recommendations.length > 0 && <section className="cv-section" aria-label={hi ? "मेल खाते प्रदाता" : "Matching providers"}>
        <div className="cv-section-heading"><h2>{hi ? "मेल खाते विकल्प" : "Matching options"}</h2><span className="cv-count">{recommendations.length}</span></div>
        <div className="cv-doctor-grid">{recommendations.map((item, idx) => {
          const itemDirectionsUrl = resolveDirectionsUrl(item);
          const itemPin = formatHospitalPostal(item);
          return <article className="cv-doctor-card cv-stagger-item" style={{ "--stagger-index": Math.min(idx, 6) }} key={item.doctor_id}>
          <h3>{item.doctor_name}</h3><p className="cv-specialty">{item.specialty}</p><p className="cv-location">{item.hospital_name ? `${item.hospital_name}${item.city ? ` · ${item.city}` : ""}${itemPin ? ` · ${itemPin}` : ""}` : (hi ? "स्वतंत्र प्रदाता" : "Independent provider")}</p>
          <p><strong>{hi ? "मानदंड मिलान" : "Criteria match"}: {Math.round(item.score * 100)}%</strong></p>
          <ul>{item.match_reasons.map((reason) => <li key={reason}>{localizeMatchReason(reason, language)}</li>)}</ul>
          <p className="cv-subtle">{item.availability_note}</p>
          <div className="cv-card-actions-hospital">
            <button
              className={`cv-button cv-button-quiet cv-card-action-btn${itemDirectionsUrl ? "" : " cv-card-action-span"}`}
              type="button"
              onClick={() => setActiveModalProfile({ type: "doctors", id: item.doctor_id })}
            ><CareIcon name="user" size={14} /><span>{hi ? "प्रोफ़ाइल देखें" : "View profile"}</span></button>
            {itemDirectionsUrl && (
              <a
                className="cv-button cv-button-quiet cv-card-action-btn"
                href={itemDirectionsUrl}
                target="_blank"
                rel="noopener noreferrer"
              ><CareIcon name="navigation" size={14} /><span>{hi ? "दिशा-निर्देश" : "Directions"}</span></a>
            )}
          </div>
        </article>;
        })}</div>
      </section>}
      {loading ? <div className="cv-section"><SkeletonDirectoryGrid count={4} /></div> : (
        <>
          {directoryError ? null : <section className="cv-section">
            <div className="cv-section-heading"><div><span className="eyebrow">{hi ? "चिकित्सक" : "CLINICIANS"}</span><h2>{hi ? "डॉक्टर" : "Doctors"}</h2></div><span className="cv-count">{directoryTotals.doctors}</span></div>
            {doctors.length ? <div className="cv-doctor-grid">{doctors.map((doctor, idx) => {
              const docDirectionsUrl = resolveDirectionsUrl(doctor);
              const docPin = formatHospitalPostal(doctor);
              const docLocation = doctor.hospital_name
                ? `${doctor.hospital_name}${doctor.city ? ` · ${doctor.city}` : ""}${docPin ? ` · ${docPin}` : ""}`
                : (hi ? "स्वतंत्र प्रदाता" : "Independent provider");
              return (
              <article className="cv-doctor-card cv-stagger-item" style={{ "--stagger-index": Math.min(idx, 6) }} key={doctor.id}>
                <div className="cv-doctor-avatar" aria-hidden="true">{doctor.full_name?.trim().charAt(0)?.toUpperCase() || "D"}</div>
                <div className="cv-doctor-name"><h3>{doctor.full_name}</h3><span className={`cv-verification ${doctor.verified ? "" : "unverified"}`}>{doctor.verified ? (hi ? "सत्यापित" : "Verified") : (hi ? "असत्यापित" : "Not verified")}</span></div>
                <p className="cv-specialty">{(doctor.specialties || [doctor.specialty]).join(" · ")}</p>
                <p className="cv-location">{docLocation}</p>
                <div className="cv-doctor-meta">
                  <span>{doctor.languages?.join(", ") || (hi ? "भाषाएँ सूचीबद्ध नहीं" : "Languages not listed")}</span>
                  <strong>{doctor.fee_formatted || formatMoney(doctor.fee_minor, doctor.currency_code || "INR")}</strong>
                </div>
                {(doctor.distance_km != null || doctor.postal_match_level) && (
                  <p className="cv-subtle" style={{ margin: "2px 0", fontSize: "0.78rem" }}>
                    {doctor.distance_km != null ? `~${doctor.distance_km} km (straight-line)` : `Postal match: ${docPin}`}
                  </p>
                )}
                <p className="cv-subtle">{doctor.consultation_types?.map((item) => item.replaceAll("_", " ")).join(" · ")}</p>
                <div className="cv-card-actions-doctor">
                  <button
                    className={`cv-button cv-button-quiet cv-card-action-btn${docDirectionsUrl ? "" : " cv-card-action-span"}`}
                    type="button"
                    onClick={() => setActiveModalProfile({ type: "doctors", id: doctor.id })}
                  ><CareIcon name="user" size={14} /><span>{hi ? "प्रोफ़ाइल देखें" : "View profile"}</span></button>
                  {docDirectionsUrl && (
                    <a
                      className="cv-button cv-button-quiet cv-card-action-btn"
                      href={docDirectionsUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                    ><CareIcon name="navigation" size={14} /><span>{hi ? "दिशा-निर्देश" : "Directions"}</span></a>
                  )}
                  {canBook && <button ref={bookingTriggerRef} className="cv-button cv-button-primary cv-card-action-btn cv-card-action-primary" disabled={!doctor.is_active || !doctor.schedules?.some((item) => item.is_active)} onClick={() => { bookingTriggerRef.current = document.activeElement; setSelectedDoctor(doctor); setScheduledFor(""); setConsultationType(doctor.consultation_types?.[0] || "in_person"); setBookingError(""); setNotice(""); }}>
                    <CareIcon name="calendar" size={14} />
                    <span>{!doctor.is_active ? (hi ? "अनुपलब्ध" : "Unavailable") : !doctor.schedules?.some((item) => item.is_active) ? (hi ? "समय-सारणी नहीं" : "No schedule") : (hi ? "बुक करें" : "Book visit")}</span>
                  </button>}
                </div>
              </article>
              );
            })}</div> : <EmptyState title={hi ? "कोई डॉक्टर नहीं मिला" : "No doctors found"} description={hi ? "दूसरा नाम या विशेषज्ञता खोजें।" : "No verified providers match this search."} />}
          </section>}
          {directoryError ? null : <section className="cv-section">
            <div className="cv-section-heading"><div><span className="eyebrow">{hi ? "देखभाल केंद्र" : "CARE LOCATIONS"}</span><h2>{hi ? "अस्पताल" : "Hospitals"}</h2></div><span className="cv-count">{directoryTotals.hospitals}</span></div>
            {hospitals.length ? <div className="cv-hospital-grid">{hospitals.map((hospital) => {
              const hospDirectionsUrl = resolveDirectionsUrl(hospital);
              const hospPin = formatHospitalPostal(hospital);
              return (
              <article className="cv-hospital-card" key={hospital.id}>
                <span className="cv-hospital-icon" aria-hidden="true">⌂</span>
                <div className="cv-hospital-card-body"><div className="cv-doctor-name"><h3>{hospital.name}</h3><span className={`cv-verification ${hospital.verified ? "" : "unverified"}`}>{hospital.verified ? (hi ? "सत्यापित" : "Verified") : (hi ? "असत्यापित" : "Not verified")}</span></div>
                  <p className="cv-location">
                    {hospital.city}, {hospital.state}{hospPin ? ` · ${hospPin}` : ""}
                    {hospital.distance_km != null ? ` · ~${hospital.distance_km} km` : ""}
                  </p>
                  <p className="cv-specialty">{hospital.departments}</p>
                  {hospital.description && <p className="cv-subtle">{hospital.description}</p>}
                  <div className="cv-card-actions-hospital">
                    {hospDirectionsUrl && (
                      <a
                        className="cv-button cv-button-quiet cv-card-action-btn"
                        href={hospDirectionsUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                      ><CareIcon name="navigation" size={14} /><span>{hi ? "दिशा-निर्देश" : "Directions"}</span></a>
                    )}
                    <button
                      className={`cv-button cv-button-quiet cv-card-action-btn${hospDirectionsUrl ? "" : " cv-card-action-span"}`}
                      type="button"
                      onClick={() => setActiveModalProfile({ type: "hospitals", id: hospital.id })}
                    ><CareIcon name="building" size={14} /><span>{hi ? "अस्पताल विवरण" : "View hospital"}</span></button>
                  </div>
                </div>
              </article>
              );
            })}</div> : <EmptyState title={hi ? "अभी कोई अस्पताल सूचीबद्ध नहीं" : "No hospitals listed"} description={hi ? "क्लिनिक ने अभी कोई अस्पताल रिकॉर्ड उपलब्ध नहीं कराया है।" : "The clinic has not provided any hospital records yet."} />}
          </section>}
          {!directoryError && directoryTotals.doctors > pageSize && <nav className="cv-directory-pagination" aria-label={hi ? "डॉक्टर डायरेक्टरी पृष्ठ" : "Doctor directory pages"}>
            <button className="cv-button cv-button-quiet" disabled={doctorOffset === 0} onClick={() => setDoctorOffset(Math.max(0, doctorOffset - pageSize))}>{hi ? "पिछला डॉक्टर" : "Previous doctors"}</button>
            <span>{hi ? "डॉक्टर पृष्ठ" : "Doctor page"} {Math.floor(doctorOffset / pageSize) + 1}</span>
            <button className="cv-button cv-button-quiet" disabled={doctorOffset + pageSize >= directoryTotals.doctors} onClick={() => setDoctorOffset(doctorOffset + pageSize)}>{hi ? "अगले डॉक्टर" : "Next doctors"}</button>
          </nav>}
          {!directoryError && directoryTotals.hospitals > pageSize && <nav className="cv-directory-pagination" aria-label={hi ? "अस्पताल डायरेक्टरी पृष्ठ" : "Hospital directory pages"}>
            <button className="cv-button cv-button-quiet" disabled={hospitalOffset === 0} onClick={() => setHospitalOffset(Math.max(0, hospitalOffset - pageSize))}>{hi ? "पिछले अस्पताल" : "Previous hospitals"}</button>
            <span>{hi ? "अस्पताल पृष्ठ" : "Hospital page"} {Math.floor(hospitalOffset / pageSize) + 1}</span>
            <button className="cv-button cv-button-quiet" disabled={hospitalOffset + pageSize >= directoryTotals.hospitals} onClick={() => setHospitalOffset(hospitalOffset + pageSize)}>{hi ? "अगले अस्पताल" : "Next hospitals"}</button>
          </nav>}
        </>
      )}
      {selectedDoctor && (
        <ModalPortal>
          <div className="cv-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !saving) setSelectedDoctor(null); }}>
            <section ref={bookDialogRef} className="cv-dialog" role="dialog" aria-modal="true" aria-labelledby="cv-book-title" aria-describedby="cv-book-description">
              <div className="cv-dialog-header">
                <div>
                  <span className="eyebrow">{hi ? "अपॉइंटमेंट" : "APPOINTMENT"}</span>
                  <h2 id="cv-book-title">{hi ? "अपॉइंटमेंट बुक करें" : "Book a visit"}</h2>
                  <p id="cv-book-description" className="cv-subtle" style={{ margin: 0 }}>{selectedDoctor.full_name} · {selectedDoctor.specialty}</p>
                </div>
                <button className="cv-dialog-close" type="button" aria-label={hi ? "बंद करें" : "Close"} disabled={saving} onClick={() => setSelectedDoctor(null)}>×</button>
              </div>
              <div ref={bookBodyRef} className="cv-dialog-body">
                <p className="cv-subtle" style={{ marginTop: 0 }}>{selectedDoctor.hospital_name || (hi ? "स्वतंत्र प्रदाता" : "Independent provider")} · {hi ? "परामर्श शुल्क" : "Consultation fee"}: <strong>{formatMoney(selectedDoctor.fee_minor)}</strong>. {hi ? "अभी अग्रिम भुगतान आवश्यक नहीं है; क्लिनिक बाद में इनवॉइस जारी कर सकता है।" : "No advance payment is required for booking; the clinic may issue an invoice afterward."}</p>
                {selectedDoctor.schedules?.length ? <div className="cv-subtle">{selectedDoctor.schedules.filter((item) => item.is_active).map((item) => <p key={item.id}>{["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][item.day_of_week]} · {item.starts_at.slice(0, 5)}–{item.ends_at.slice(0, 5)} ({item.timezone})</p>)}</div> : <p className="cv-subtle">{hi ? "डॉक्टर की समय-सारणी उपलब्ध नहीं है।" : "No published schedule is available."}</p>}
                {bookingError && <InlineError message={bookingError} />}
                <form id="cv-book-visit-form" className="cv-form" onSubmit={bookVisit}>
                  <label>{hi ? "परामर्श का प्रकार" : "Consultation type"}<select value={consultationType} onChange={(event) => { setConsultationType(event.target.value); setScheduledFor(""); }}>{(selectedDoctor.consultation_types || ["in_person"]).map((type) => <option key={type} value={type}>{type.replaceAll("_", " ")}</option>)}</select></label>
                  <AppointmentSlotPicker token={token} doctorId={selectedDoctor.id} consultationType={consultationType} value={scheduledFor} onChange={setScheduledFor} language={language} />
                  <label>{hi ? "नोट (वैकल्पिक)" : "Note (optional)"}<textarea rows={3} maxLength={500} value={notes} onChange={(event) => setNotes(event.target.value)} placeholder={hi ? "क्लिनिक के लिए संदेश" : "A short note for the clinic"} /></label>
                  <p className="cv-subtle">{hi ? "समय भारतीय मानक समय (IST) में दिखाए गए हैं।" : "Times are shown in Indian Standard Time (IST). Your booking is confirmed only after the clinic API succeeds."}</p>
                </form>
              </div>
              <div className="cv-dialog-footer">
                <button className="cv-button cv-button-secondary" type="button" disabled={saving} onClick={() => setSelectedDoctor(null)}>{hi ? "रद्द करें" : "Cancel"}</button>
                <button className="cv-button cv-button-primary" type="submit" form="cv-book-visit-form" disabled={saving || !scheduledFor} style={{ flex: "1 1 auto" }}>{saving && <InlineSpinner />}{saving ? (hi ? "भेजा जा रहा है…" : "Submitting…") : (hi ? "अपॉइंटमेंट की पुष्टि करें" : "Confirm appointment")}</button>
              </div>
            </section>
          </div>
        </ModalPortal>
      )}
      <ProviderDetailModal
        isOpen={Boolean(activeModalProfile)}
        onClose={() => setActiveModalProfile(null)}
        type={activeModalProfile?.type}
        profileId={activeModalProfile?.id}
        token={token}
        language={language}
      />
    </>
  );
}

// Appointment lifecycle view managing visit scheduling, rescheduling, cancellations, slips, and payment flows.
export function AppointmentsPage({ token, language = "en", user, patient, recentAppointment, onNavigate }) {
  const toast = useToast();
  const [appointments, setAppointments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [cancellingId, setCancellingId] = useState(null);
  const [confirmingId, setConfirmingId] = useState(null);
  const [completingId, setCompletingId] = useState(null);
  const [followupTarget, setFollowupTarget] = useState(null);
  const [followupSending, setFollowupSending] = useState(false);
  const [selectedRescheduleAppointment, setSelectedRescheduleAppointment] = useState(null);
  const [rescheduleTime, setRescheduleTime] = useState("");
  const [rescheduleType, setRescheduleType] = useState("in_person");
  const [rescheduleReason, setRescheduleReason] = useState("");
  const [rescheduleBusy, setRescheduleBusy] = useState(false);
  const [selectedHistoryAppointment, setSelectedHistoryAppointment] = useState(null);
  const [historyById, setHistoryById] = useState({});
  const [historyLoadingId, setHistoryLoadingId] = useState(null);
  const [paymentStartId, setPaymentStartId] = useState(null);
  const [selectedReceiptAppointment, setSelectedReceiptAppointment] = useState(null);
  const rescheduleCommandRef = useRef(null);
  const hi = language === "hi";

  const loadAppointments = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setAppointments(await apiRequest("/providers/appointments", token));
    } catch (reason) {
      setError(reason?.message || "Please try again.");
    } finally {
      setLoading(false);
    }
  }, [token]);
  async function startAppointmentPayment(appointment) {
    if (paymentStartId !== null) return;
    setPaymentStartId(appointment.id);
    setError("");
    try {
      let invoiceId = appointment.invoice_id;
      if (!invoiceId) {
        const invoice = await apiRequest(`/billing/appointments/${appointment.id}/invoice`, token, { method: "POST" });
        invoiceId = invoice.id;
      }
      onNavigate?.("Billing", { invoiceId, action: appointment.invoice_status === "paid" ? "receipt" : "pay" });
    } catch (reason) {
      const msg = reason?.message || (hi ? "भुगतान इनवॉइस नहीं बनाया जा सका।" : "The consultation invoice could not be prepared.");
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setPaymentStartId(null);
    }
  }
  useEffect(() => { loadAppointments(); }, [loadAppointments]);
  const { lastUpdated, refreshing, triggerRefresh } = useAutoRefresh(loadAppointments, 30000, Boolean(token));
  useEffect(() => {
    if (!recentAppointment) return;
    setAppointments((current) => [
      recentAppointment,
      ...current.filter((item) => item.id !== recentAppointment.id),
    ]);
  }, [recentAppointment]);

  async function cancelAppointment(appointment) {
    if (!window.confirm(hi ? "क्या आप यह अपॉइंटमेंट रद्द करना चाहते हैं? भुगतान अपने आप वापस नहीं होगा; भुगतान किए गए अपॉइंटमेंट के रिफंड की समीक्षा क्लिनिक एडमिन करेगा।" : "Cancel this appointment? Cancellation does not automatically refund a payment. A clinic administrator must review any refund for a paid appointment.")) return;
    setCancellingId(appointment.id);
    setError("");
    try {
      const updated = await apiRequest(`/providers/appointments/${appointment.id}/cancel`, token, { method: "PATCH" });
      setAppointments((current) => current.map((item) => item.id === updated.id ? updated : item));
      toast(hi ? "अपॉइंटमेंट रद्द कर दिया गया।" : "Appointment cancelled.", "info", { language });
    } catch (reason) {
      const msg = reason?.message || (hi ? "अपॉइंटमेंट रद्द नहीं हो पाया।" : "The appointment could not be cancelled.");
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setCancellingId(null);
    }
  }

  async function confirmAppointment(appointment) {
    setConfirmingId(appointment.id);
    setError("");
    try {
      const updated = await apiRequest(`/providers/appointments/${appointment.id}/confirm`, token, { method: "POST" });
      setAppointments((current) => current.map((item) => item.id === updated.id ? updated : item));
      toast(hi ? "अपॉइंटमेंट की पुष्टि हो गई।" : "Appointment confirmed.", "success", { language });
      await loadAppointmentHistory(updated);
    } catch (reason) {
      const msg = reason?.message || (hi ? "अपॉइंटमेंट की पुष्टि नहीं हो सकी।" : "The appointment could not be confirmed.");
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setConfirmingId(null);
    }
  }

  async function completeAppointment(appointment) {
    setCompletingId(appointment.id);
    setError("");
    try {
      const updated = await apiRequest(`/providers/appointments/${appointment.id}/complete`, token, { method: "POST" });
      setAppointments((current) => current.map((item) => item.id === updated.id ? updated : item));
      toast(hi ? "विज़िट पूर्ण हुई और +24h अनुस्मारक निर्धारित।" : "Visit marked completed; +24h follow-up reminder scheduled.", "success", { language });
    } catch (reason) {
      const msg = reason?.message || (hi ? "अपॉइंटमेंट पूर्ण नहीं हो सका।" : "Could not complete appointment.");
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setCompletingId(null);
    }
  }

  async function downloadAppointmentSlip(appointmentId) {
    try {
      const { blob, filename } = await apiDownloadBlob(`/records/appointments/${appointmentId}/confirmation/pdf`, token);
      const objUrl = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = safeDownloadName(filename, `appointment-confirmation-${appointmentId}.pdf`);
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(objUrl);
      toast(hi ? "अपॉइंटमेंट स्लिप डाउनलोड हुई।" : "Appointment slip PDF downloaded.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "स्लिप डाउनलोड नहीं हो सकी।" : "Could not download appointment slip."), "error", { language });
    }
  }

  async function loadAppointmentHistory(appointment) {
    setSelectedHistoryAppointment(appointment);
    setHistoryLoadingId(appointment.id);
    setError("");
    try {
      const events = await apiRequest(`/providers/appointments/${appointment.id}/history`, token);
      setHistoryById((current) => ({ ...current, [appointment.id]: events }));
    } catch (reason) {
      const msg = reason?.message || (hi ? "इतिहास लोड नहीं हो सका।" : "Appointment history could not be loaded.");
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setHistoryLoadingId(null);
    }
  }

  async function rescheduleAppointment(event, appointment) {
    event.preventDefault();
    if (!rescheduleTime || rescheduleBusy) return;
    setRescheduleBusy(true);
    setError("");
    try {
      const command = {
        scheduled_for: rescheduleTime,
        consultation_type: rescheduleType,
        reason: rescheduleReason.trim() || null,
      };
      const fingerprint = JSON.stringify({ appointment_id: appointment.id, ...command });
      if (rescheduleCommandRef.current?.fingerprint !== fingerprint) {
        rescheduleCommandRef.current = { fingerprint, key: createIdempotencyKey() };
      }
      const updated = await apiRequest(`/providers/appointments/${appointment.id}/reschedule`, token, {
        method: "PATCH",
        headers: { "Idempotency-Key": rescheduleCommandRef.current.key },
        body: JSON.stringify(command),
      });
      setAppointments((current) => current.map((item) => item.id === updated.id ? updated : item));
      rescheduleCommandRef.current = null;
      setSelectedRescheduleAppointment(null);
      setRescheduleTime("");
      setRescheduleReason("");
      toast(hi ? "अपॉइंटमेंट का समय सफलतापूर्वक बदला गया।" : "Appointment rescheduled.", "success", { language });
    } catch (reason) {
      const msg = reason?.message || (hi ? "अपॉइंटमेंट का समय नहीं बदल सका।" : "The appointment could not be rescheduled.");
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setRescheduleBusy(false);
    }
  }

  const sorted = [...appointments].sort((a, b) => new Date(a.scheduled_for) - new Date(b.scheduled_for));
  const upcoming = sorted.filter((item) => item.status !== "cancelled" && new Date(item.scheduled_for) >= new Date());
  const history = sorted.filter((item) => item.status === "cancelled" || new Date(item.scheduled_for) < new Date());
  const canConfirm = ["doctor", "hospital_staff", "hospital_admin", "platform_admin"].includes(user?.role);
  const statusLabel = (status) => {
    if (!hi) return status;
    return ({
      scheduled: "निर्धारित",
      confirmed: "पुष्ट",
      completed: "पूर्ण",
      cancelled: "रद्द",
      no_show: "अनुपस्थित",
    })[status] || status;
  };

  function listItems(rows, emptyTitle, emptyDescription) {
    return rows.length ? <div className="cv-appointment-list">{rows.map((appointment, idx) => {
      const paymentState = getAppointmentPaymentState(appointment);
      const paymentAction = getAppointmentPaymentAction(paymentState);
      return (
      <article className="cv-appointment-row cv-stagger-item" style={{ "--stagger-index": Math.min(idx, 6) }} key={appointment.id}>
        <span className="cv-date-chip"><b>{formatAppointmentDatePart(appointment.scheduled_for, "day", hi ? "hi-IN" : "en-IN")}</b><small>{formatAppointmentDatePart(appointment.scheduled_for, "month", hi ? "hi-IN" : "en-IN")}</small></span>
        <div className="cv-appointment-details">
          <h3>{appointment.doctor_name || (hi ? "चिकित्सक" : "Clinician")}</h3>
          <p>{appointment.specialty || (hi ? "विशेषज्ञता सूचीबद्ध नहीं" : "Specialty not listed")} · {appointment.hospital_name || (hi ? "अस्पताल सूचीबद्ध नहीं" : "Location not listed")}</p>
          <time dateTime={appointment.scheduled_for}>{formatAppointmentDateTime(appointment.scheduled_for, hi ? "hi-IN" : "en-IN")} IST</time>
          {(() => {
            const isCancelled = appointment.status === "cancelled";
            const isCompleted = appointment.status === "completed";
            const isConfirmed = appointment.status === "confirmed" || isCompleted;
            const isPaid = paymentState === "paid";
            const steps = isCancelled
              ? [
                  { key: "scheduled", label: hi ? "निर्धारित" : "Scheduled", state: "done" },
                  { key: "cancelled", label: hi ? "रद्द" : "Cancelled", state: "cancelled" },
                ]
              : [
                  { key: "scheduled", label: hi ? "निर्धारित" : "Scheduled", state: "done" },
                  { key: "confirmed", label: hi ? "पुष्ट" : "Confirmed", state: isConfirmed ? "done" : "current" },
                  { key: "paid", label: hi ? "भुगतान" : "Paid", state: isPaid ? "done" : isConfirmed ? "current" : "pending" },
                  { key: "completed", label: hi ? "पूर्ण" : "Completed", state: isCompleted ? "done" : isPaid ? "current" : "pending" },
                ];
            return (
              <ol className="cv-lifecycle-stepper" aria-label={hi ? "अपॉइंटमेंट प्रगति" : "Appointment lifecycle progress"}>
                {steps.map((step) => (
                  <li key={step.key} className={`cv-step ${step.state}`}>
                    <span className="cv-step-dot" aria-hidden="true">{step.state === "done" ? "✓" : step.state === "cancelled" ? "✕" : "•"}</span>
                    <span>{step.label}</span>
                  </li>
                ))}
              </ol>
            );
          })()}
        </div>
        <span className={`cv-status cv-status-${appointment.status}`}>{statusLabel(appointment.status)}</span>
        {appointment.acceptance_status && appointment.acceptance_status !== "not_required" && (
          <span className="cv-status" style={{ fontSize: "0.72rem", marginLeft: "0.25rem" }}>
            {appointment.acceptance_status === "pending_acceptance"
              ? (hi ? "डॉक्टर की स्वीकृति प्रतीक्षित" : "Awaiting Doctor Acceptance")
              : appointment.acceptance_status === "sla_escalated"
              ? (hi ? "क्लिनिक डेस्क समीक्षा में" : "Escalated to Clinic Desk")
              : appointment.acceptance_status === "refund_initiated"
              ? (hi ? "रिफंड शुरू" : "Refund Initiated")
              : appointment.acceptance_status === "accepted"
              ? (hi ? "डॉक्टर द्वारा स्वीकृत" : "Doctor Accepted")
              : appointment.acceptance_status}
          </span>
        )}
        {user?.role === "patient" && <div className="cv-appointment-payment" aria-label={hi ? "भुगतान स्थिति" : "Payment status"}>
          <span className="cv-appointment-fee">{hi ? "परामर्श शुल्क" : "Consultation fee"}: {appointment.fee_formatted || formatMoney(appointment.fee_minor, appointment.currency_code || "INR")}</span>
          {paymentState === "paid" ? <span className="cv-status cv-status-paid">{appointment.payment_is_demo ? (hi ? "डेमो भुगतान · वास्तविक भुगतान नहीं" : "DEMO paid · not a real payment") : (hi ? "भुगतान हुआ" : "Paid")}</span> : ["refunded", "partially_refunded"].includes(paymentState) ? <span className="cv-status">{paymentState === "refunded" ? (hi ? "रिफंड हुआ" : "Refunded") : (hi ? "आंशिक रिफंड" : "Partially refunded")}</span> : paymentState === "invoice_cancelled" ? <span className="cv-subtle">{hi ? "इनवॉइस रद्द" : "Invoice cancelled"}</span> : paymentAction ? <><span className="cv-subtle">{paymentState === "pending" ? (hi ? "भुगतान लंबित" : "Payment pending") : paymentState === "failed" ? (hi ? "भुगतान विफल" : "Payment failed") : paymentState === "cancelled" ? (hi ? "भुगतान रद्द" : "Payment cancelled") : (hi ? "भुगतान बाकी" : "Payment due")}</span><button className={`cv-button ${paymentAction === "pay" ? "cv-button-primary" : "cv-button-quiet"}`} type="button" disabled={paymentAction === "check_status" ? loading : paymentStartId !== null} onClick={() => paymentAction === "check_status" ? loadAppointments() : startAppointmentPayment(appointment)}>{paymentAction === "check_status" ? (loading ? (hi ? "जाँच रहे हैं…" : "Checking…") : (hi ? "भुगतान स्थिति जाँचें" : "Check payment status")) : paymentStartId === appointment.id ? (hi ? "तैयार हो रहा है…" : "Preparing…") : paymentAction === "retry" ? (hi ? "फिर भुगतान करें" : "Retry payment") : (hi ? "अभी भुगतान करें" : "Pay now")}</button></> : <span className="cv-subtle">{paymentState === "not_due" ? (appointment.payment_block_reason === "past" ? (hi ? "बीते हुए अपॉइंटमेंट के लिए भुगतान उपलब्ध नहीं है" : "Payment unavailable for a past appointment") : appointment.payment_block_reason === "cancelled" ? (hi ? "रद्द अपॉइंटमेंट के लिए भुगतान उपलब्ध नहीं है" : "Payment unavailable for a cancelled appointment") : (hi ? "इस अपॉइंटमेंट के लिए नया भुगतान उपलब्ध नहीं है" : "New payment is unavailable for this appointment")) : (hi ? "क्लिनिक का इनवॉइस अभी जारी नहीं हुआ" : "Clinic invoice not issued yet")}</span>}
        </div>}
        <div className="cv-appointment-actions">
          {(() => {
            const apptDirectionsUrl = resolveDirectionsUrl(appointment);
            return apptDirectionsUrl ? (
              <a className="cv-button cv-button-quiet cv-card-action-btn" href={apptDirectionsUrl} target="_blank" rel="noopener noreferrer">
                <CareIcon name="navigation" size={14} /><span>{hi ? "दिशा-निर्देश" : "Directions"}</span>
              </a>
            ) : null;
          })()}
          <button className="cv-button cv-button-quiet cv-button-download" type="button" onClick={() => downloadAppointmentSlip(appointment.id)} title="Download appointment confirmation slip PDF">
            📄 {hi ? "स्लिप (PDF)" : "Slip (PDF)"}
          </button>
          {user?.role === "patient" && ["paid", "refunded", "partially_refunded"].includes(paymentState) && <button className="cv-button cv-button-quiet" type="button" onClick={() => setSelectedReceiptAppointment(appointment)}>{paymentState === "paid" ? (hi ? "रसीद देखें" : "View receipt") : (hi ? "विवरण देखें" : "View details")}</button>}
          {appointment.status === "scheduled" && canConfirm && <button className="cv-button cv-button-quiet" disabled={confirmingId === appointment.id} onClick={() => confirmAppointment(appointment)}>{confirmingId === appointment.id && <InlineSpinner />}{confirmingId === appointment.id ? (hi ? "पुष्टि हो रही है…" : "Confirming…") : (hi ? "पुष्टि करें" : "Confirm")}</button>}
          {["scheduled", "confirmed"].includes(appointment.status) && canConfirm && <button className="cv-button cv-button-secondary" disabled={completingId === appointment.id} onClick={() => completeAppointment(appointment)}>{completingId === appointment.id && <InlineSpinner />}{hi ? "पूर्ण करें" : "Complete"}</button>}
          {appointment.status === "completed" && canConfirm && <button className="cv-button cv-button-secondary" type="button" onClick={() => setFollowupTarget(appointment)}>{hi ? "फ़ॉलो-अप चेक-इन भेजें" : "Send Follow-Up Check-In"}</button>}
          {["scheduled", "confirmed"].includes(appointment.status) && new Date(appointment.scheduled_for) >= new Date() && <button className="cv-button cv-button-quiet" disabled={rescheduleBusy} onClick={() => { setSelectedRescheduleAppointment(appointment); setRescheduleTime(""); setRescheduleType(appointment.consultation_type); setError(""); }}>{hi ? "समय बदलें" : "Reschedule"}</button>}
          {["scheduled", "confirmed"].includes(appointment.status) && new Date(appointment.scheduled_for) >= new Date() && <button className="cv-button cv-button-quiet" disabled={cancellingId === appointment.id} onClick={() => cancelAppointment(appointment)}>{cancellingId === appointment.id && <InlineSpinner />}{cancellingId === appointment.id ? (hi ? "रद्द हो रहा है…" : "Cancelling…") : (hi ? "रद्द करें" : "Cancel")}</button>}
          <button className="cv-button cv-button-quiet" disabled={historyLoadingId === appointment.id} onClick={() => loadAppointmentHistory(appointment)}>{historyLoadingId === appointment.id && <InlineSpinner />}{historyLoadingId === appointment.id ? (hi ? "इतिहास…" : "Loading history…") : (hi ? "इतिहास" : "History")}</button>
        </div>
      </article>
    );
    })}</div> : <EmptyState icon="▦" title={emptyTitle} description={emptyDescription} />;
  }

  return (
    <>
      <TopProgressBar active={loading || refreshing || Boolean(paymentStartId || confirmingId || cancellingId || rescheduleBusy)} label={hi ? "अपॉइंटमेंट लोड हो रहे हैं…" : "Updating appointments…"} />
      <ScreenTitle
        title={hi ? "अपॉइंटमेंट" : "Appointments"}
        description={hi ? "IST में मुलाक़ातें देखें, बदलें और उनका इतिहास जाँचें।" : "View, manage, and review appointments. All appointment times are shown in IST."}
        action={
          <div className="cv-utility-toolbar">
            <span className="cv-sync-meta">{formatSyncLabel(lastUpdated, hi)}</span>
            <button className="cv-refresh-btn" type="button" onClick={() => triggerRefresh()} disabled={loading || refreshing}>
              <RefreshIcon spinning={loading || refreshing} />
              <span>{hi ? "स्थिति रीफ़्रेश करें" : "Refresh status"}</span>
            </button>
          </div>
        }
      />
      {error && <InlineError message={error} onRetry={loadAppointments} />}
      {loading ? <div className="cv-card"><SkeletonRowList count={3} /></div> : error && appointments.length === 0 ? null : (
        <>
          <section className="cv-card"><div className="cv-card-heading"><div><span className="eyebrow">{hi ? "आगे की योजना" : "PLAN AHEAD"}</span><h2>{hi ? "आगामी मुलाक़ातें" : "Upcoming visits"}</h2></div><span className="cv-count">{upcoming.length}</span></div>{listItems(upcoming, hi ? "कोई आगामी अपॉइंटमेंट नहीं" : "No upcoming appointments", hi ? "केयर डायरेक्टरी से डॉक्टर खोजें और बुक करें।" : "Find a clinician in the care directory and book a visit.")}</section>
          <section className="cv-card"><div className="cv-card-heading"><div><span className="eyebrow">{hi ? "पिछली मुलाक़ातें" : "PAST CARE"}</span><h2>{hi ? "अपॉइंटमेंट इतिहास" : "Appointment history"}</h2></div><span className="cv-count">{history.length}</span></div>{listItems(history, hi ? "अभी कोई इतिहास नहीं" : "No appointment history", hi ? "आपके पुराने या रद्द अपॉइंटमेंट यहाँ दिखेंगे।" : "Past and cancelled appointments will appear here.")}</section>
        </>
      )}
      <AppointmentHistoryModal
        isOpen={Boolean(selectedHistoryAppointment)}
        onClose={() => setSelectedHistoryAppointment(null)}
        appointment={selectedHistoryAppointment}
        history={selectedHistoryAppointment ? (historyById[selectedHistoryAppointment.id] || []) : []}
        loading={Boolean(selectedHistoryAppointment && historyLoadingId === selectedHistoryAppointment.id)}
        language={language}
      />
      <AppointmentRescheduleModal
        isOpen={Boolean(selectedRescheduleAppointment)}
        onClose={() => {
          setSelectedRescheduleAppointment(null);
          setRescheduleTime("");
          setRescheduleReason("");
        }}
        appointment={selectedRescheduleAppointment}
        token={token}
        rescheduleType={rescheduleType}
        setRescheduleType={setRescheduleType}
        rescheduleTime={rescheduleTime}
        setRescheduleTime={setRescheduleTime}
        rescheduleReason={rescheduleReason}
        setRescheduleReason={setRescheduleReason}
        rescheduleBusy={rescheduleBusy}
        onSubmit={rescheduleAppointment}
        SlotPickerComponent={AppointmentSlotPicker}
        language={language}
      />
      <AppointmentReceiptModal
        isOpen={Boolean(selectedReceiptAppointment)}
        onClose={() => setSelectedReceiptAppointment(null)}
        appointment={selectedReceiptAppointment}
        token={token}
        language={language}
        user={user}
        patient={patient}
      />
      <Modal
        isOpen={Boolean(followupTarget)}
        onClose={() => { if (!followupSending) setFollowupTarget(null); }}
        title={hi ? "फ़ॉलो-अप चेक-इन भेजें" : "Send Follow-Up Check-In"}
        size="small"
        language={language}
      >
        <div className="cv-form">
          <p className="cv-subtle">
            {hi
              ? `अपॉइंटमेंट #${followupTarget?.id} के लिए रोगी को सुरक्षित द्विभाषी फ़ॉलो-अप चेक-इन भेजें।`
              : `Send a safe, non-prescriptive bilingual post-visit check-in for Appointment #${followupTarget?.id}.`}
          </p>
          <div className="cv-card-actions">
            <button type="button" className="cv-button cv-button-quiet" disabled={followupSending} onClick={() => setFollowupTarget(null)}>
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="button"
              className="cv-button cv-button-primary"
              disabled={followupSending}
              onClick={async () => {
                setFollowupSending(true);
                try {
                  await apiRequest(`/providers/appointments/${followupTarget.id}/reminders`, token, {
                    method: "POST",
                    body: JSON.stringify({ reminder_type: "post_visit_checkin", channel: "in_app" }),
                  });
                  toast(hi ? "फ़ॉलो-अप चेक-इन भेजा गया।" : "Follow-up check-in sent.", "success", { language });
                  setFollowupTarget(null);
                } catch (err) {
                  toast(err?.message || (hi ? "चेक-इन नहीं भेजा जा सका।" : "Could not send check-in."), "error", { language });
                } finally {
                  setFollowupSending(false);
                }
              }}
            >
              {followupSending && <InlineSpinner size={13} />}
              <span>{hi ? "भेजें" : "Send Check-In"}</span>
            </button>
          </div>
        </div>
      </Modal>
    </>
  );
}

// Patient demographic & health profile dashboard wrapper (kept exported as ProfilePage for compatibility).
export function ProfilePage({ profile, setProfile, patient, busy, onSave, onDelete, language = "en", token, user, onUserUpdated, onNavigate }) {
  return (
    <Suspense fallback={<PageLoader label={language === "hi" ? "स्वास्थ्य प्रोफ़ाइल लोड हो रही है…" : "Loading health profile…"} metricCount={3} rowCount={3} />}>
      <PatientHealthProfile
        profile={profile}
        setProfile={setProfile}
        patient={patient}
        busy={busy}
        onSave={onSave}
        onDelete={onDelete}
        language={language}
        token={token}
        user={user}
        onUserUpdated={onUserUpdated}
        onNavigate={onNavigate}
      />
    </Suspense>
  );
}

// Fallback placeholder screen for features or routes currently under development or unconfigured.
export function UnavailablePage({ title, description }) {
  return <><ScreenTitle title={title} description={description} /><section className="cv-card"><EmptyState icon="⧖" title="Not available in this version" description="This area is not connected to a backend service yet. No records or notifications are being simulated." /></section></>;
}

// Compact dashboard KPI widget displaying an icon, label, primary numerical value, and note.
function MetricCard({ icon, label, value, note }) {
  const isNum = typeof value === "number" && Number.isFinite(value);
  const animated = useAnimatedNumber(isNum ? value : 0, 480);
  return <article className="cv-metric cv-stagger-item"><span className="cv-icon-tile" aria-hidden="true">{icon}</span><span className="cv-metric-label">{label}</span><strong>{isNum ? Math.round(animated) : value}</strong><small>{note}</small></article>;
}

// Card snippet summarizing an upcoming appointment's date, doctor, specialty, and status.
function AppointmentSummary({ appointment }) {
  return <article className="cv-upcoming-item">
    <span className="cv-date-chip"><b>{formatAppointmentDatePart(appointment.scheduled_for, "day")}</b><small>{formatAppointmentDatePart(appointment.scheduled_for, "month")}</small></span>
    <div><h3>{appointment.doctor_name || "Clinician"}</h3><p>{appointment.specialty || "Specialty not listed"}</p><time dateTime={appointment.scheduled_for}>{formatAppointmentDateTime(appointment.scheduled_for)} IST</time></div>
    <span className={`cv-status cv-status-${appointment.status}`}>{appointment.status}</span>
  </article>;
}

// Actionable navigation tile linking directly to key portal workflows and clinical tools.
function QuickLink({ icon, title, detail, onClick }) {
  return <button className="cv-quick-link" onClick={onClick}><span aria-hidden="true">{icon}</span><span><strong>{title}</strong><small>{detail}</small></span><b aria-hidden="true">→</b></button>;
}
