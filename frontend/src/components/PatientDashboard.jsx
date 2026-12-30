import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiDownloadBlob, apiRequest } from "../services/api";
import { safeDownloadName } from "../services/roleAccess";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import { formatAppointmentDatePart, formatAppointmentDateTime } from "../services/appointments";
import {
  buildXAxisTicks,
  classifyLabBand,
  classifyVitalBand,
  computeNiceYScale,
  formatIstDateTime,
  formatIstDayMonth,
  formatTickValue,
  parseReferenceRange,
} from "../services/chartHelpers";
import { useToast } from "./ToastProvider";
import { InlineSpinner, PageLoader, TopProgressBar } from "./Loaders";
import ModalPortal from "./ModalPortal";
import { RefreshIcon } from "./NavIcons";
import CareIcon from "./CareIcons";
import "../patientDashboard.css";

// Formats ISO timestamp to localized DD MMM YYYY.
function formatDate(isoString) {
  if (!isoString) return "";
  try {
    return new Date(isoString).toLocaleDateString("en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  } catch {
    return isoString;
  }
}

// Formats ISO timestamp with time: DD MMM YYYY, HH:MM.
function formatDateTime(isoString) {
  if (!isoString) return "";
  try {
    return new Date(isoString).toLocaleString("en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return isoString;
  }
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

// Standardized clinical metric metadata and reference thresholds.
const METRIC_CONFIGS = {
  bp: {
    label: "Blood Pressure",
    unit: "mmHg",
    series: [
      { key: "bp_systolic", label: "Systolic", color: "var(--cv-accent, #047857)", normalMin: 90, normalMax: 120 },
      { key: "bp_diastolic", label: "Diastolic", color: "var(--cv-info, #0284c7)", normalMin: 60, normalMax: 80 },
    ],
    yMin: 50,
    yMax: 180,
    referenceText: "Standard resting target: < 120/80 mmHg (AHA/ACC Stage 1 threshold >= 130/80)",
  },
  hr: {
    label: "Heart Rate",
    unit: "bpm",
    series: [
      { key: "heart_rate", label: "Pulse Rate", color: "var(--cv-warning, #d97706)", normalMin: 60, normalMax: 100 },
    ],
    yMin: 40,
    yMax: 130,
    referenceText: "Normal resting heart rate: 60 – 100 bpm",
  },
  spo2: {
    label: "Oxygen Saturation (SpO2)",
    unit: "%",
    series: [
      { key: "spo2", label: "Oxygen Saturation", color: "var(--cv-info, #0284c7)", normalMin: 95, normalMax: 100 },
    ],
    yMin: 88,
    yMax: 100,
    referenceText: "Normal arterial oxygen saturation on room air: 95 – 100%",
  },
  glucose: {
    label: "Blood Glucose",
    unit: "mg/dL",
    series: [
      { key: "blood_glucose", label: "Glucose Level", color: "var(--cv-purple, #7c3aed)", normalMin: 70, normalMax: 99 },
    ],
    yMin: 60,
    yMax: 160,
    referenceText: "Normal fasting reference range: 70 – 99 mg/dL (Pre-diabetes: 100 – 125 mg/dL)",
  },
  weight: {
    label: "Body Weight",
    unit: "kg",
    series: [
      { key: "weight_kg", label: "Weight", color: "var(--cv-success, #047857)", normalMin: 50, normalMax: 85 },
    ],
    yMin: 50,
    yMax: 95,
    referenceText: "Measured body weight trajectory",
  },
};

export function PatientDashboard({ user, patient, token, onNavigate, language = "en" }) {
  const toast = useToast();
  const isHindi = language === "hi";

  // Data states
  const [overview, setOverview] = useState(null);
  const [vitalsList, setVitalsList] = useState([]);
  const [labTrends, setLabTrends] = useState({ trends: [] });
  const [insightsData, setInsightsData] = useState(null);
  const [appointments, setAppointments] = useState([]);
  const [timelineEvents, setTimelineEvents] = useState([]);
  const [prescriptions, setPrescriptions] = useState([]);
  const [notes, setNotes] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [allergies, setAllergies] = useState([]);
  const [reminders, setReminders] = useState([]);
  const [ackReminderId, setAckReminderId] = useState(null);

  // UI interaction states
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [downloadingId, setDownloadingId] = useState(null);

  // Vitals Chart state
  const [activeMetric, setActiveMetric] = useState("bp");
  const [chartTimeRange, setChartTimeRange] = useState("all"); // "30", "60", "all"
  const [showVitalsTable, setShowVitalsTable] = useState(false);
  const [hoveredVitalIndex, setHoveredVitalIndex] = useState(null);

  // Lab Trends Chart state
  const [activeAnalyteKey, setActiveAnalyteKey] = useState("fasting_glucose");
  const [showLabTable, setShowLabTable] = useState(false);
  const [hoveredLabIndex, setHoveredLabIndex] = useState(null);

  // Record details tab state
  const [activeRecordsTab, setActiveRecordsTab] = useState("medications");

  // Vitals logger modal state
  const [showLogModal, setShowLogModal] = useState(false);
  const [loggingBusy, setLoggingBusy] = useState(false);
  const [modalFeedback, setModalFeedback] = useState({ text: "", type: "" });
  const logModalRef = useRef(null);
  const logModalBodyRef = useRef(null);
  useEffect(() => {
    if (!showLogModal) return undefined;
    const previouslyFocused = document.activeElement;
    if (logModalBodyRef.current) logModalBodyRef.current.scrollTop = 0;
    logModalRef.current
      ?.querySelector("button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)")
      ?.focus?.({ preventScroll: true });
    function onKeyDown(event) {
      if (event.key === "Escape" && !loggingBusy) {
        setShowLogModal(false);
        return;
      }
      if (event.key === "Tab" && logModalRef.current) {
        const focusable = [
          ...logModalRef.current.querySelectorAll(
            "button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href], [tabindex]:not([tabindex='-1'])"
          ),
        ];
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
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      previouslyFocused?.focus?.({ preventScroll: true });
    };
  }, [showLogModal, loggingBusy]);
  const [vitalForm, setVitalForm] = useState({
    bp_systolic: "",
    bp_diastolic: "",
    heart_rate: "",
    spo2: "",
    blood_glucose: "",
    temperature_f: "",
    weight_kg: "",
    notes: "",
    source: "home_device",
  });

  const vitalsChartRef = useRef(null);
  const recordsSectionRef = useRef(null);

  // Load all dashboard records from live API endpoints.
  async function loadDashboardData(isRefresh = false) {
    if (!token) return;
    if (isRefresh) setRefreshing(true);
    else setLoading(true);
    setError("");

    try {
      const [
        overviewRes,
        vitalsRes,
        labTrendsRes,
        insightsRes,
        apptsRes,
        timelineRes,
        rxRes,
        notesRes,
        docsRes,
        allergiesRes,
        remindersRes,
      ] = await Promise.allSettled([
        apiRequest("/records/overview", token),
        apiRequest("/records/vitals", token),
        apiRequest("/records/labs/trends", token),
        apiRequest("/records/insights", token),
        apiRequest("/providers/appointments", token),
        apiRequest("/records/timeline", token),
        apiRequest("/records/prescriptions", token),
        apiRequest("/records/notes", token),
        apiRequest("/records/documents", token),
        apiRequest("/records/allergies", token),
        apiRequest("/patient/reminders", token),
      ]);

      if (overviewRes.status === "fulfilled") setOverview(overviewRes.value);
      if (vitalsRes.status === "fulfilled") setVitalsList(Array.isArray(vitalsRes.value) ? vitalsRes.value : []);
      if (labTrendsRes.status === "fulfilled") setLabTrends(labTrendsRes.value || { trends: [] });
      if (insightsRes.status === "fulfilled") setInsightsData(insightsRes.value);
      if (apptsRes.status === "fulfilled") setAppointments(Array.isArray(apptsRes.value) ? apptsRes.value : apptsRes.value?.items || []);
      if (timelineRes.status === "fulfilled") setTimelineEvents(timelineRes.value?.events || []);
      if (rxRes.status === "fulfilled") setPrescriptions(Array.isArray(rxRes.value) ? rxRes.value : []);
      if (notesRes.status === "fulfilled") setNotes(Array.isArray(notesRes.value) ? notesRes.value : []);
      if (docsRes.status === "fulfilled") setDocuments(Array.isArray(docsRes.value) ? docsRes.value : []);
      if (allergiesRes.status === "fulfilled") setAllergies(Array.isArray(allergiesRes.value) ? allergiesRes.value : []);
      if (remindersRes.status === "fulfilled") setReminders(Array.isArray(remindersRes.value) ? remindersRes.value : []);

      // If overview failed, show error banner + toast
      if (overviewRes.status === "rejected") {
        const msg = overviewRes.reason?.message || "Failed to load clinical overview.";
        setError(msg);
        toast(msg, "error", {
          language,
          action: { label: isHindi ? "पुनः प्रयास" : "Retry", onClick: () => loadDashboardData(true) },
        });
      }
    } catch (err) {
      const msg = err?.message || "Unable to synchronize health records.";
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }

  useEffect(() => {
    loadDashboardData();
  }, [token]);

  const autoRefreshFn = useCallback(() => loadDashboardData(true), [token]);
  const { lastUpdated } = useAutoRefresh(autoRefreshFn, 30000, Boolean(token));

  // Set default active lab analyte once lab trends are loaded.
  useEffect(() => {
    if (labTrends?.trends?.length > 0 && !activeAnalyteKey) {
      setActiveAnalyteKey(labTrends.trends[0].parameter_key);
    }
  }, [labTrends]);

  // Downloads authenticated binary PDF files (Health Summary Passport, Lab PDFs, Rx, Notes).
  async function downloadBinary(urlPath, filename, downloadKey) {
    setDownloadingId(downloadKey);
    try {
      const { blob, filename: serverName } = await apiDownloadBlob(urlPath, token);
      const objUrl = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = safeDownloadName(serverName, filename);
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(objUrl);
      toast(isHindi ? "PDF डाउनलोड हो गया।" : "PDF downloaded.", "success", { language });
    } catch (err) {
      toast(err?.message || (isHindi ? "फ़ाइल डाउनलोड नहीं हो सकी।" : "Could not download file."), "error", { language });
    } finally {
      setDownloadingId(null);
    }
  }

  // Submit new vital reading via POST /records/vitals.
  async function handleLogVitalSubmit(e) {
    e.preventDefault();
    setLoggingBusy(true);
    setModalFeedback({ text: "", type: "" });

    try {
      const payload = {
        source: vitalForm.source || "home_device",
        notes: vitalForm.notes ? vitalForm.notes.trim() : null,
      };

      if (vitalForm.bp_systolic) payload.bp_systolic = parseInt(vitalForm.bp_systolic, 10);
      if (vitalForm.bp_diastolic) payload.bp_diastolic = parseInt(vitalForm.bp_diastolic, 10);
      if (vitalForm.heart_rate) payload.heart_rate = parseInt(vitalForm.heart_rate, 10);
      if (vitalForm.spo2) payload.spo2 = parseInt(vitalForm.spo2, 10);
      if (vitalForm.blood_glucose) payload.blood_glucose = parseFloat(vitalForm.blood_glucose);
      if (vitalForm.temperature_f) payload.temperature_f = parseFloat(vitalForm.temperature_f);
      if (vitalForm.weight_kg) payload.weight_kg = parseFloat(vitalForm.weight_kg);

      const created = await apiRequest("/records/vitals", token, {
        method: "POST",
        body: JSON.stringify(payload),
      });

      // Update local state with the new observation
      setVitalsList((prev) => [created, ...prev]);
      if (overview) {
        setOverview((prev) => ({
          ...prev,
          total_counts: {
            ...prev.total_counts,
            vitals: (prev.total_counts?.vitals || 0) + 1,
            total_records: (prev.total_counts?.total_records || 0) + 1,
          },
          recent_vitals: [created, ...(prev.recent_vitals || [])].slice(0, 10),
        }));
      }

      const successMsg = isHindi ? "वाइटल्स रिकॉर्ड सफलतापूर्वक सेव हो गए।" : "Vitals observation successfully recorded.";
      setModalFeedback({
        text: successMsg,
        type: "success",
      });
      toast(successMsg, "success", { language });

      // Reset form and close modal after brief delay
      setTimeout(() => {
        setShowLogModal(false);
        setVitalForm({
          bp_systolic: "",
          bp_diastolic: "",
          heart_rate: "",
          spo2: "",
          blood_glucose: "",
          temperature_f: "",
          weight_kg: "",
          notes: "",
          source: "home_device",
        });
        setModalFeedback({ text: "", type: "" });
      }, 1000);
    } catch (err) {
      const errMsg = err?.message || "Failed to record observation. Please check value ranges.";
      setModalFeedback({
        text: errMsg,
        type: "error",
      });
      toast(errMsg, "error", { language });
    } finally {
      setLoggingBusy(false);
    }
  }

  // Filter vitals chronologically based on active date range.
  const filteredVitals = useMemo(() => {
    if (!vitalsList || vitalsList.length === 0) return [];
    const sorted = [...vitalsList].sort((a, b) => new Date(a.recorded_at) - new Date(b.recorded_at));
    if (chartTimeRange === "all") return sorted;
    const days = parseInt(chartTimeRange, 10);
    const cutoff = new Date();
    cutoff.setDate(cutoff.getDate() - days);
    const filtered = sorted.filter((v) => new Date(v.recorded_at) >= cutoff);
    return filtered.length > 0 ? filtered : sorted;
  }, [vitalsList, chartTimeRange]);

  // Compute stats for current active metric.
  const activeMetricStats = useMemo(() => {
    if (!filteredVitals.length) return { latest: "—", avg: "—", min: "—", max: "—" };
    const cfg = METRIC_CONFIGS[activeMetric];
    const key = cfg.series[0].key;

    if (activeMetric === "bp") {
      const last = filteredVitals[filteredVitals.length - 1];
      const sVals = filteredVitals.map((v) => v.bp_systolic).filter((n) => typeof n === "number");
      const dVals = filteredVitals.map((v) => v.bp_diastolic).filter((n) => typeof n === "number");
      const sAvg = sVals.length ? Math.round(sVals.reduce((a, b) => a + b, 0) / sVals.length) : "—";
      const dAvg = dVals.length ? Math.round(dVals.reduce((a, b) => a + b, 0) / dVals.length) : "—";
      return {
        latest: last.bp_systolic && last.bp_diastolic ? `${last.bp_systolic}/${last.bp_diastolic} mmHg` : "—",
        avg: sAvg !== "—" && dAvg !== "—" ? `${sAvg}/${dAvg} mmHg` : "—",
        min: sVals.length && dVals.length ? `${Math.min(...sVals)}/${Math.min(...dVals)}` : "—",
        max: sVals.length && dVals.length ? `${Math.max(...sVals)}/${Math.max(...dVals)}` : "—",
      };
    }

    const vals = filteredVitals.map((v) => v[key]).filter((n) => typeof n === "number");
    if (!vals.length) return { latest: "—", avg: "—", min: "—", max: "—" };
    const last = vals[vals.length - 1];
    const avg = (vals.reduce((a, b) => a + b, 0) / vals.length).toFixed(activeMetric === "glucose" ? 0 : 1);
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    return {
      latest: `${last} ${cfg.unit}`,
      avg: `${avg} ${cfg.unit}`,
      min: `${min} ${cfg.unit}`,
      max: `${max} ${cfg.unit}`,
    };
  }, [filteredVitals, activeMetric]);

  // Next upcoming appointment
  const nextAppointment = useMemo(() => {
    const upcoming = appointments
      .filter((a) => a.status === "scheduled" || a.status === "confirmed")
      .filter((a) => new Date(a.scheduled_for) >= new Date())
      .sort((a, b) => new Date(a.scheduled_for) - new Date(b.scheduled_for));
    return upcoming.length ? upcoming[0] : null;
  }, [appointments]);

  // Selected analyte trend object from labTrends
  const selectedLabTrend = useMemo(() => {
    if (!labTrends?.trends || labTrends.trends.length === 0) return null;
    return (
      labTrends.trends.find((t) => t.parameter_key === activeAnalyteKey) ||
      labTrends.trends[0]
    );
  }, [labTrends, activeAnalyteKey]);

  // Extracted total counts with safe fallbacks
  const counts = overview?.total_counts || {
    upcoming_appointments: appointments.filter((a) => a.status === "scheduled" || a.status === "confirmed").length,
    active_medications: prescriptions.reduce((acc, p) => acc + (p.items?.length || 0), 0),
    allergies: allergies.length,
    documents: documents.length,
    vitals: vitalsList.length,
    assessments: overview?.recent_assessments?.length || 0,
    total_records: timelineEvents.length || 0,
  };

  async function acknowledgeReminder(reminderId) {
    if (!reminderId || ackReminderId !== null) return;
    setAckReminderId(reminderId);
    try {
      const updated = await apiRequest(`/patient/reminders/${reminderId}/acknowledge`, token, { method: "POST" });
      setReminders((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      toast(isHindi ? "अनुस्मारक पूर्ण चिह्नित किया गया।" : "Care reminder marked done.", "success", { language });
    } catch (err) {
      toast(err?.message || (isHindi ? "अनुस्मारक अपडेट नहीं हो सका।" : "Could not acknowledge reminder."), "error", { language });
    } finally {
      setAckReminderId(null);
    }
  }

  const activeReminders = reminders.filter((r) => r.status === "pending" || r.status === "sent");
  const patientName = user?.full_name || patient?.full_name || "Aarav Demo";
  const firstName = patientName.split(" ")[0];

  return (
    <div className="cv-patient-dashboard" aria-label={isHindi ? "मरीज़ स्वास्थ्य डैशबोर्ड" : "Patient Health Dashboard"}>
      <TopProgressBar active={loading || refreshing} label={isHindi ? "स्वास्थ्य डैशबोर्ड लोड हो रहा है…" : "Refreshing health dashboard…"} />
      {loading ? (
        <PageLoader label={isHindi ? "स्वास्थ्य डैशबोर्ड लोड हो रहा है…" : "Loading your health dashboard…"} metricCount={8} rowCount={3} />
      ) : (
      <>
      {/* Follow-Up & Care Reminders Action Strip */}
      {activeReminders.length > 0 && (
        <section className="cv-card cv-reminders-strip" aria-label={isHindi ? "फ़ॉलो-अप व देखभाल अनुस्मारक" : "Follow-Up & Care Reminders"}>
          <div className="cv-reminders-strip-head">
            <div className="cv-reminders-title-group">
              <span className="cv-reminders-icon" aria-hidden="true">
                <CareIcon name="bell" size={16} />
              </span>
              <strong>{isHindi ? "फ़ॉलो-अप व देखभाल अनुस्मारक" : "Follow-Up & Care Reminders"}</strong>
              <span className="cv-badge cv-badge-info">{activeReminders.length}</span>
            </div>
            <button type="button" className="cv-button cv-button-quiet" onClick={() => onNavigate?.("Notifications")}>
              {isHindi ? "सभी देखें →" : "View all →"}
            </button>
          </div>
          <div className="cv-reminders-list">
            {activeReminders.slice(0, 3).map((rem) => (
              <article key={rem.id} className={`cv-reminder-row ${rem.is_overdue ? "is-overdue" : rem.is_due ? "is-due" : ""}`}>
                <div className="cv-reminder-copy">
                  <div className="cv-reminder-meta-row">
                    <span className={`cv-badge ${rem.is_overdue ? "cv-badge-danger" : rem.is_due ? "cv-badge-warning" : "cv-badge-neutral"}`}>
                      {rem.is_overdue ? (isHindi ? "अतिदेय" : "Overdue") : rem.is_due ? (isHindi ? "देय" : "Due now") : (isHindi ? "आगामी" : "Scheduled")}
                    </span>
                    <small className="cv-subtle">
                      {new Date(rem.scheduled_for).toLocaleString(isHindi ? "hi-IN" : "en-IN", { timeZone: "Asia/Kolkata" })} IST
                    </small>
                  </div>
                  <p>{isHindi ? rem.message_hi : rem.message_en}</p>
                </div>
                <button
                  type="button"
                  className="cv-button cv-button-primary cv-reminder-ack-btn"
                  disabled={ackReminderId === rem.id}
                  onClick={() => acknowledgeReminder(rem.id)}
                >
                  {ackReminderId === rem.id ? <InlineSpinner size={13} /> : <CareIcon name="check" size={14} />}
                  <span>{isHindi ? "पूर्ण चिह्नित करें" : "Mark Done / Acknowledge"}</span>
                </button>
              </article>
            ))}
          </div>
        </section>
      )}
      {/* Guided onboarding strip if no patient health profile exists yet */}
      {!patient && (
        <div
          className="cv-card cv-onboarding-banner"
          role="region"
          aria-label={isHindi ? "प्रारंभिक स्वास्थ्य प्रोफ़ाइल सेटअप" : "Complete your health profile"}
          style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px", padding: "0.625rem 0.875rem", marginBottom: 0, borderLeft: "4px solid var(--cv-accent)" }}
        >
          <div>
            <strong>{isHindi ? "1-चरण सेटअप: अपनी स्वास्थ्य प्रोफ़ाइल पूरी करें" : "1-Step Setup: Complete Your Health Profile"}</strong>
            <p className="cv-subtle" style={{ margin: "4px 0 0" }}>
              {isHindi
                ? "डॉक्टर को सुरक्षित संदर्भ देने के लिए अपनी आयु और लिंग जानकारी जोड़ें (अन्यथा बुकिंग व रिकॉर्ड अधूरे रह सकते हैं)।"
                : "Add your age and gender so clinicians have safe context during appointments and records."}
            </p>
          </div>
          <button type="button" className="cv-button cv-button-primary" onClick={() => onNavigate?.("Profile")}>
            {isHindi ? "प्रोफ़ाइल पूरी करें →" : "Complete profile →"}
          </button>
        </div>
      )}

      {/* ----------------------------------------------------------------------
         1. Welcome Section & Clinical Status Banner
         ---------------------------------------------------------------------- */}
      <section className="cv-welcome-card" aria-labelledby="welcome-patient-heading">
        <div className="cv-welcome-header">
          <div className="cv-welcome-title-group">
            <span className="eyebrow">{isHindi ? "व्यक्तिगत स्वास्थ्य पोर्टल" : "PATIENT HEALTH PORTAL"}</span>
            <h1 id="welcome-patient-heading">
              {isHindi ? `नमस्ते, ${firstName}` : `Welcome back, ${firstName}`}
            </h1>
            <div className="cv-patient-badges">
              <span className="cv-patient-badge">
                <CareIcon name="shield" size={13} />
                <span>CV-{user?.id ? String(user.id).padStart(6, "0") : "000003"}</span>
              </span>
              <span className="cv-patient-badge">
                <CareIcon name="user" size={13} />
                <span>
                  {patient
                    ? isHindi
                      ? `${patient.gender === "male" ? "पुरुष" : patient.gender === "female" ? "महिला" : "अन्य"}, ${patient.age} वर्ष`
                      : `${patient.gender}, ${patient.age}y`
                    : (isHindi ? "प्रोफ़ाइल अपूर्ण" : "Profile setup pending")}
                </span>
              </span>
              <span className="cv-patient-badge">
                <CareIcon name="history" size={13} />
                <span>{isHindi ? "अंतिम अपडेट" : "Last updated"} {new Intl.DateTimeFormat(isHindi ? "hi-IN" : "en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" }).format(lastUpdated)} IST</span>
              </span>
            </div>
          </div>

          <div className="cv-welcome-actions">
            <button
              type="button"
              className="cv-refresh-btn"
              onClick={() => loadDashboardData(true)}
              disabled={refreshing}
              aria-label={isHindi ? "डैशबोर्ड रीफ्रेश करें" : "Refresh dashboard data"}
            >
              <RefreshIcon spinning={refreshing} />
              <span>{refreshing ? (isHindi ? "रिफ्रेश हो रहा है…" : "Refreshing…") : (isHindi ? "ताज़ा करें" : "Refresh")}</span>
            </button>
            <button
              type="button"
              className="cv-button cv-button-primary"
              onClick={() =>
                downloadBinary(
                  "/records/summary/pdf",
                  `carevoice-health-passport-${user?.id || "patient"}.pdf`,
                  "passport"
                )
              }
              disabled={downloadingId === "passport"}
              title="Download official comprehensive PDF Health Passport with QR verification"
            >
              <span aria-hidden="true">{downloadingId === "passport" ? <InlineSpinner /> : <CareIcon name="download" size={15} />}</span>
              <span>{downloadingId === "passport" ? "Downloading…" : (isHindi ? "स्वास्थ्य पासपोर्ट PDF" : "Health Passport PDF")}</span>
            </button>
          </div>
        </div>

        {/* Non-blocking onboarding prompt when demographic Health Profile is missing */}
        {user?.role === "patient" && !patient && !loading && (
          <div className="cv-alert cv-alert-warning" role="region" aria-label={isHindi ? "प्रोफ़ाइल पूरा करें" : "Complete Health Profile"} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px" }}>
            <div>
              <strong>{isHindi ? "अपनी स्वास्थ्य प्रोफ़ाइल पूरी करें:" : "Complete your Health Profile:"}</strong>{" "}
              {isHindi
                ? "आयु और लिंग की जानकारी जोड़ने से डॉक्टरों और देखभाल टीम को बेहतर संदर्भ मिलता है।"
                : "Add your age and gender so clinicians and care coordinators have complete visit context."}
            </div>
            <button type="button" className="cv-button cv-button-secondary" onClick={() => onNavigate("Profile")}>
              {isHindi ? "प्रोफ़ाइल पूरी करें →" : "Complete profile →"}
            </button>
          </div>
        )}

        {/* Clinical Status Summary Banner */}
        <div
          className={`cv-status-banner ${counts.allergies > 0 ? "has-alert" : ""}`}
          role="region"
          aria-label="Clinical status alert summary"
        >
          <div className="cv-status-banner-icon" aria-hidden="true">
            <CareIcon name={counts.allergies > 0 ? "alert" : "stethoscope"} size={18} />
          </div>
          <div className="cv-status-banner-content">
            <span className="cv-status-banner-title">
              {isHindi ? "क्लिनिकल स्थिति सारांश" : "Clinical Status & Care Coordination"}
            </span>
            <p className="cv-status-banner-text">
              {isHindi
                ? (() => {
                    const parts = [];
                    parts.push(counts.allergies > 0 ? `${counts.allergies} सक्रिय एलर्जी दर्ज` : "कोई सक्रिय एलर्जी दर्ज नहीं");
                    if (counts.active_medications > 0) parts.push(`${counts.active_medications} सक्रिय दवाइयाँ निर्धारित`);
                    const latestVit = overview?.recent_vitals?.[0];
                    if (latestVit) {
                      const st = String(latestVit.status || "normal");
                      const stLabel = st === "critical_alert" ? "गंभीर चेतावनी" : st === "warning" || st === "caution" ? "सावधानी" : "सामान्य";
                      if (latestVit.bp_systolic && latestVit.bp_diastolic) {
                        parts.push(`नवीनतम वाइटल्स (${latestVit.bp_systolic}/${latestVit.bp_diastolic} mmHg): ${stLabel}`);
                      } else {
                        parts.push(`नवीनतम वाइटल्स स्थिति: ${stLabel}`);
                      }
                    }
                    parts.push(nextAppointment?.doctor_name ? `अगला परामर्श ${nextAppointment.doctor_name} के साथ निर्धारित है` : "कोई आगामी अपॉइंटमेंट निर्धारित नहीं है");
                    return `${parts.join("। ")}।`;
                  })()
                : (overview?.health_status_summary ||
                    `${counts.allergies} recorded allergy alerts. ${counts.active_medications} active medications prescribed. Vitals trajectory stable. Next visit with ${nextAppointment?.doctor_name || "Care Team"}.`)}
            </p>
          </div>
        </div>

        {/* Quick Action Navigation Bar */}
        <nav className="cv-quick-actions-bar" aria-label={isHindi ? "त्वरित कार्यवाहियां" : "Quick Actions"}>
          <button
            type="button"
            className="cv-action-pill"
            onClick={() => onNavigate("Symptom check")}
          >
            <span className="cv-action-pill-icon" aria-hidden="true"><CareIcon name="activity" size={16} /></span>
            <span>{isHindi ? "लक्षण जाँचें" : "Check Symptoms"}</span>
          </button>
          <button
            type="button"
            className="cv-action-pill"
            onClick={() => setShowLogModal(true)}
          >
            <span className="cv-action-pill-icon" aria-hidden="true"><CareIcon name="plus" size={16} /></span>
            <span>{isHindi ? "वाइटल्स दर्ज करें" : "Log Vitals"}</span>
          </button>
          <button
            type="button"
            className="cv-action-pill"
            onClick={() => onNavigate("Find care")}
          >
            <span className="cv-action-pill-icon" aria-hidden="true"><CareIcon name="calendar" size={16} /></span>
            <span>{isHindi ? "अपॉइंटमेंट बुक करें" : "Book Doctor"}</span>
          </button>
          <button
            type="button"
            className="cv-action-pill"
            onClick={() => onNavigate("Health records")}
          >
            <span className="cv-action-pill-icon" aria-hidden="true"><CareIcon name="folder" size={16} /></span>
            <span>{isHindi ? "सभी रिकॉर्ड्स" : "All Records"}</span>
          </button>
          <button
            type="button"
            className="cv-action-pill"
            onClick={() => onNavigate("Care clock")}
          >
            <span className="cv-action-pill-icon" aria-hidden="true"><CareIcon name="clock" size={16} /></span>
            <span>{isHindi ? "केयर क्लॉक" : "Care Clock"}</span>
          </button>
          <button
            type="button"
            className="cv-action-pill"
            onClick={() => onNavigate("Emergency card")}
          >
            <span className="cv-action-pill-icon" aria-hidden="true"><CareIcon name="heart-shield" size={16} /></span>
            <span>{isHindi ? "आपातकालीन कार्ड" : "ICE Card"}</span>
          </button>
          <button
            type="button"
            className="cv-action-pill"
            onClick={() => onNavigate("Assistant")}
          >
            <span className="cv-action-pill-icon" aria-hidden="true"><CareIcon name="mic" size={16} /></span>
            <span>{isHindi ? "AI वॉइस सहायक" : "Voice Assistant"}</span>
          </button>
        </nav>

        {/* Compact Next Visit Countdown & Due Reminders Strip */}
        <div className="cv-overview-clock-strip" role="region" aria-label={isHindi ? "अगली विज़िट व अनुस्मारक" : "Next visit countdown and due reminders"}>
          <div className="cv-overview-clock-info">
            <CareIcon name="clock" size={16} />
            {nextAppointment ? (
              <span>
                <strong>{isHindi ? "अगली विज़िट:" : "Next visit:"}</strong>{" "}
                {(() => {
                  const diffMs = new Date(nextAppointment.scheduled_for).getTime() - Date.now();
                  if (diffMs <= 0) return isHindi ? "शीघ्र ही" : "Starting soon";
                  const totalMin = Math.floor(diffMs / 60000);
                  const days = Math.floor(totalMin / 1440);
                  const hrs = Math.floor((totalMin % 1440) / 60);
                  const mins = totalMin % 60;
                  return days > 0 ? `${days}d ${hrs}h ${mins}m` : `${hrs}h ${mins}m`;
                })()}{" "}
                ({nextAppointment.doctor_name || (isHindi ? "चिकित्सक" : "Clinician")})
              </span>
            ) : (
              <span>{isHindi ? "कोई आगामी विज़िट निर्धारित नहीं।" : "No upcoming visit scheduled."}</span>
            )}
            <span className={`cv-badge ${reminders.filter((r) => r.status === "sent" || (r.status === "pending" && r.is_due)).length > 0 ? "cv-badge-warning" : "cv-badge-neutral"}`}>
              {reminders.filter((r) => r.status === "sent" || (r.status === "pending" && r.is_due)).length}{" "}
              {isHindi ? "देय अनुस्मारक" : "due reminder(s)"}
            </span>
          </div>
          <button
            type="button"
            className="cv-button cv-button-secondary"
            onClick={() => onNavigate("Care clock")}
          >
            <CareIcon name="watch" size={14} />
            <span>{isHindi ? "केयर क्लॉक व वियरेबल →" : "Care Clock & Wearables →"}</span>
          </button>
        </div>
      </section>

      {/* ----------------------------------------------------------------------
         2. 8 Accurate Clickable Summary Metric Cards
         ---------------------------------------------------------------------- */}
      <section aria-labelledby="summary-metrics-heading">
        <h2 id="summary-metrics-heading" className="sr-only">
          {isHindi ? "स्वास्थ्य सारांश मेट्रिक्स" : "Key Health Summary Metrics"}
        </h2>
        <div className="cv-metrics-grid-8">
          {/* Card 1: Upcoming Visits */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => onNavigate("Appointments")}
            aria-label={`Upcoming visits: ${counts.upcoming_appointments || 0}. Click to view appointment schedule.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true"><CareIcon name="calendar" size={16} /></span>
              <span className="cv-metric-badge success">{isHindi ? "शेड्यूल" : "Scheduled"}</span>
            </div>
            <strong className="cv-metric-number">{counts.upcoming_appointments ?? 0}</strong>
            <span className="cv-metric-title">{isHindi ? "आगामी अपॉइंटमेंट" : "Upcoming Visits"}</span>
            <div className="cv-metric-footer">
              <span>{nextAppointment ? formatDate(nextAppointment.scheduled_for) : (isHindi ? "कोई नहीं" : "None scheduled")}</span>
              <span className="cv-metric-arrow" aria-hidden="true">→</span>
            </div>
          </button>

          {/* Card 2: Active Medications */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => {
              setActiveRecordsTab("medications");
              recordsSectionRef.current?.scrollIntoView({ behavior: "smooth" });
            }}
            aria-label={`Active medications: ${counts.active_medications || 0}. Click to view prescriptions.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true">℞</span>
              <span className="cv-metric-badge neutral">{prescriptions.length} {isHindi ? "पर्चे" : "Rx"}</span>
            </div>
            <strong className="cv-metric-number">{counts.active_medications ?? 0}</strong>
            <span className="cv-metric-title">{isHindi ? "सक्रिय दवाइयाँ" : "Active Medications"}</span>
            <div className="cv-metric-footer">
              <span>{isHindi ? "सत्यापित खुराक" : "Across prescriptions"}</span>
              <span className="cv-metric-arrow" aria-hidden="true">→</span>
            </div>
          </button>

          {/* Card 3: Recorded Allergies */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => onNavigate("Health records")}
            aria-label={`Recorded allergies: ${counts.allergies || 0}. Click to inspect safety profile.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true"><CareIcon name="alert" size={16} /></span>
              <span className={`cv-metric-badge ${counts.allergies > 0 ? "alert" : "success"}`}>
                {counts.allergies > 0 ? (isHindi ? "अलर्ट" : "Active") : (isHindi ? "सुरक्षित" : "Clear")}
              </span>
            </div>
            <strong className="cv-metric-number">{counts.allergies ?? 0}</strong>
            <span className="cv-metric-title">{isHindi ? "दर्ज एलर्जी" : "Recorded Allergies"}</span>
            <div className="cv-metric-footer">
              <span>{allergies[0]?.allergen_or_condition ? allergies[0].allergen_or_condition.split(" ")[0] : (isHindi ? "कोई नहीं" : "No conflicts")}</span>
              <span className="cv-metric-arrow" aria-hidden="true">→</span>
            </div>
          </button>

          {/* Card 4: Lab Reports */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => {
              setActiveRecordsTab("labs");
              recordsSectionRef.current?.scrollIntoView({ behavior: "smooth" });
            }}
            aria-label={`Lab & diagnostic reports: ${counts.documents || 0}. Click to view laboratory panels.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true"><CareIcon name="flask" size={16} /></span>
              <span className="cv-metric-badge neutral">{isHindi ? "सत्यापित" : "Verified"}</span>
            </div>
            <strong className="cv-metric-number">{counts.documents ?? 0}</strong>
            <span className="cv-metric-title">{isHindi ? "लैब व जांच रिपोर्ट" : "Lab Reports"}</span>
            <div className="cv-metric-footer">
              <span>{isHindi ? "डिजिटल डायग्नोस्टिक्स" : "Pathology & Imaging"}</span>
              <span className="cv-metric-arrow" aria-hidden="true">→</span>
            </div>
          </button>

          {/* Card 5: Health Observations / Vitals */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => vitalsChartRef.current?.scrollIntoView({ behavior: "smooth" })}
            aria-label={`Health observations: ${counts.vitals || 0}. Click to open longitudinal vitals chart.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true"><CareIcon name="heart" size={16} /></span>
              <span className="cv-metric-badge success">{isHindi ? "ट्रैक किया" : "Tracked"}</span>
            </div>
            <strong className="cv-metric-number">{counts.vitals ?? 0}</strong>
            <span className="cv-metric-title">{isHindi ? "स्वास्थ्य अवलोकन" : "Health Observations"}</span>
            <div className="cv-metric-footer">
              <span>{activeMetricStats.latest}</span>
              <span className="cv-metric-arrow" aria-hidden="true">↓</span>
            </div>
          </button>

          {/* Card 6: AI Assessments */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => onNavigate("Health records")}
            aria-label={`AI assessments: ${counts.assessments || 0}. Click to view triage evaluations.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true"><CareIcon name="file" size={16} /></span>
              <span className="cv-metric-badge neutral">{isHindi ? "एआई ट्राइएज" : "Synthesized"}</span>
            </div>
            <strong className="cv-metric-number">{counts.assessments ?? 0}</strong>
            <span className="cv-metric-title">{isHindi ? "AI आकलन रिपोर्ट" : "AI Assessments"}</span>
            <div className="cv-metric-footer">
              <span>{isHindi ? "लक्षण इतिहास" : "Symptom evaluations"}</span>
              <span className="cv-metric-arrow" aria-hidden="true">→</span>
            </div>
          </button>

          {/* Card 7: Follow-up Tasks */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => {
              setActiveRecordsTab("notes");
              recordsSectionRef.current?.scrollIntoView({ behavior: "smooth" });
            }}
            aria-label={`Follow-up instructions: ${overview?.follow_up_tasks?.length || 0}. Click to view care plan tasks.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true"><CareIcon name="stethoscope" size={16} /></span>
              <span className="cv-metric-badge success">{isHindi ? "सक्रिय" : "Active"}</span>
            </div>
            <strong className="cv-metric-number">{overview?.follow_up_tasks?.length ?? (notes.length ? 3 : 0)}</strong>
            <span className="cv-metric-title">{isHindi ? "फॉलो-अप निर्देश" : "Follow-up Tasks"}</span>
            <div className="cv-metric-footer">
              <span>{isHindi ? "डॉक्टर की सलाह" : "Doctor care plan"}</span>
              <span className="cv-metric-arrow" aria-hidden="true">↓</span>
            </div>
          </button>

          {/* Card 8: Total Health Records */}
          <button
            type="button"
            className="cv-metric-btn"
            onClick={() => onNavigate("Health records")}
            aria-label={`Total health records: ${counts.total_records || 0}. Click to view longitudinal timeline.`}
          >
            <div className="cv-metric-top">
              <span className="cv-metric-icon-box" aria-hidden="true"><CareIcon name="history" size={16} /></span>
              <span className="cv-metric-badge neutral">{isHindi ? "ऑडिटेड" : "Audited"}</span>
            </div>
            <strong className="cv-metric-number">{counts.total_records ?? 0}</strong>
            <span className="cv-metric-title">{isHindi ? "कुल स्वास्थ्य रिकॉर्ड" : "Total Health Records"}</span>
            <div className="cv-metric-footer">
              <span>{isHindi ? "कालक्रम में सभी" : "Full medical ledger"}</span>
              <span className="cv-metric-arrow" aria-hidden="true">→</span>
            </div>
          </button>
        </div>
      </section>

      {/* ----------------------------------------------------------------------
         3. Interactive Health Chart A: Vitals Longitudinal Trend Chart
         Complies with dataviz guidelines: single axis, reference corridor, tooltips, table toggle
         ---------------------------------------------------------------------- */}
      <section ref={vitalsChartRef} className="cv-chart-card" aria-labelledby="vitals-chart-heading">
        <div className="cv-chart-header cv-chart-header-stacked">
          <div className="cv-chart-title-row">
            <div className="cv-chart-title-group">
              <span className="eyebrow">{isHindi ? "लॉन्गीट्यूडिनल वाइटल्स" : "LONGITUDINAL PHYSIOLOGICAL MONITORING"}</span>
              <h2 id="vitals-chart-heading">
                {isHindi ? "वाइटल साइन्स ट्रेंड विज़ुअलाइज़ेशन" : "Vital Signs Longitudinal Trends"}
              </h2>
              <p className="cv-chart-subtitle">
                {METRIC_CONFIGS[activeMetric].referenceText}
              </p>
            </div>
            {/* Accessible Table Toggle (clean right-aligned on desktop) */}
            <button
              type="button"
              className="cv-button cv-button-secondary cv-chart-table-btn"
              onClick={() => setShowVitalsTable((prev) => !prev)}
              aria-expanded={showVitalsTable}
              aria-controls="vitals-accessible-table-view"
            >
              <span>📊</span>
              <span>{showVitalsTable ? (isHindi ? "तालिका छुपाएँ" : "Hide Table") : (isHindi ? "डेटा तालिका" : "Data Table")}</span>
            </button>
          </div>

          <div className="cv-chart-toolbar">
            {/* Metric Selector Chips */}
            <div className="cv-chip-scroll-wrap">
              <div className="cv-chip-group cv-chip-group-scroll" role="tablist" aria-label="Select physiological metric">
                {Object.entries(METRIC_CONFIGS).map(([key, config]) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={activeMetric === key}
                    className={`cv-chip ${activeMetric === key ? "active" : ""}`}
                    onClick={() => {
                      setActiveMetric(key);
                      setHoveredVitalIndex(null);
                    }}
                  >
                    {config.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Time Range Filter */}
            <div className="cv-chip-group cv-chart-range-group" role="group" aria-label="Time range filter">
              {[
                { id: "30", label: isHindi ? "30 दिन" : "Last 30d" },
                { id: "60", label: isHindi ? "60 दिन" : "Last 60d" },
                { id: "all", label: isHindi ? "सभी" : "All" },
              ].map((r) => (
                <button
                  key={r.id}
                  type="button"
                  className={`cv-chip ${chartTimeRange === r.id ? "active" : ""}`}
                  onClick={() => {
                    setChartTimeRange(r.id);
                    setHoveredVitalIndex(null);
                  }}
                >
                  {r.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Statistical Summary Strip */}
        <div className="cv-chart-stat-strip" aria-label="Vitals summary metrics">
          <div className="cv-stat-item">
            <span className="cv-stat-label">{isHindi ? "नवीनतम मान" : "Latest Reading"}</span>
            <span className="cv-stat-val">{activeMetricStats.latest}</span>
          </div>
          <div className="cv-stat-item">
            <span className="cv-stat-label">{isHindi ? "औसत" : "Period Average"}</span>
            <span className="cv-stat-val">{activeMetricStats.avg}</span>
          </div>
          <div className="cv-stat-item">
            <span className="cv-stat-label">{isHindi ? "न्यूनतम" : "Minimum"}</span>
            <span className="cv-stat-val">{activeMetricStats.min}</span>
          </div>
          <div className="cv-stat-item">
            <span className="cv-stat-label">{isHindi ? "अधिकतम" : "Maximum"}</span>
            <span className="cv-stat-val">{activeMetricStats.max}</span>
          </div>
          <div className="cv-stat-item">
            <span className="cv-stat-label">{isHindi ? "कुल रिकॉर्ड्स" : "Readings Count"}</span>
            <span className="cv-stat-val">{filteredVitals.length}</span>
          </div>
        </div>

        {/* Compact Inline Legend */}
        {filteredVitals.length > 0 && (() => {
          const cfg = METRIC_CONFIGS[activeMetric];
          const targetDesc = activeMetric === "bp"
            ? (isHindi ? "सामान्य लक्ष्य (< 120/80 mmHg)" : "Normal target band (< 120/80 mmHg)")
            : `${isHindi ? "सामान्य सीमा" : "Normal target"} (${cfg.series[0].normalMin}–${cfg.series[0].normalMax} ${cfg.unit})`;
          return (
            <div className="cv-chart-legend" aria-label={isHindi ? "चार्ट संकेतक" : "Chart legend"}>
              {cfg.series.map((s) => (
                <span key={s.key} className="cv-legend-item">
                  <i className="cv-legend-dot" style={{ background: s.color }} aria-hidden="true" />
                  <span>{s.label} ({cfg.unit})</span>
                </span>
              ))}
              <span className="cv-legend-item cv-legend-target">
                <i className="cv-legend-dash" aria-hidden="true" />
                <span>{targetDesc}</span>
              </span>
            </div>
          );
        })()}

        {/* SVG Chart Visualization */}
        <div className="cv-svg-container" onMouseLeave={() => setHoveredVitalIndex(null)}>
          {filteredVitals.length > 0 ? (
            (() => {
              const cfg = METRIC_CONFIGS[activeMetric];
              const W = 760;
              const H = 268;
              const padLeft = 58;
              const padRight = 32;
              const padTop = 28;
              const padBottom = 38;
              const plotW = W - padLeft - padRight;
              const plotH = H - padTop - padBottom;

              const rawValues = [];
              for (const v of filteredVitals) {
                for (const s of cfg.series) {
                  if (typeof v[s.key] === "number") rawValues.push(v[s.key]);
                }
              }
              const { yMin, yMax, step, ticks: yTicks } = computeNiceYScale(rawValues, {
                preferredMin: cfg.yMin,
                preferredMax: cfg.yMax,
                floorZero: activeMetric !== "spo2",
                targetTicks: 5,
              });
              const yRange = yMax - yMin || 1;

              const getY = (val) => padTop + plotH - ((val - yMin) / yRange) * plotH;
              const getX = (idx, total) =>
                total <= 1 ? padLeft + plotW / 2 : padLeft + (idx / (total - 1)) * plotW;

              // Shaded normal reference corridor for series 0 (systolic for BP)
              const norm0 = cfg.series[0];
              const topY0 = getY(Math.min(yMax, norm0.normalMax));
              const botY0 = getY(Math.max(yMin, norm0.normalMin));
              const corridorH0 = Math.max(0, botY0 - topY0);

              // Smart IST X-axis ticks with time disambiguation on shared calendar days
              const xTicks = buildXAxisTicks(filteredVitals, (v) => v.recorded_at, 6);

              return (
                <>
                  <svg
                    className="cv-svg-chart"
                    viewBox={`0 0 ${W} ${H}`}
                    role="img"
                    aria-label={`Longitudinal trend line chart of ${cfg.label} in ${cfg.unit} showing ${filteredVitals.length} recorded measurements`}
                  >
                    <defs>
                      <linearGradient id="vitals-corridor-gradient" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="var(--cv-accent)" stopOpacity="0.16" />
                        <stop offset="100%" stopColor="var(--cv-accent)" stopOpacity="0.04" />
                      </linearGradient>
                    </defs>

                    {/* Y-Axis Unit Label */}
                    <text
                      x={padLeft - 10}
                      y={padTop - 12}
                      textAnchor="end"
                      fontSize="10.5"
                      fontWeight="700"
                      fill="var(--cv-text-muted)"
                    >
                      {cfg.unit}
                    </text>

                    {/* Reference Range Shaded Corridor */}
                    <rect
                      x={padLeft}
                      y={topY0}
                      width={plotW}
                      height={corridorH0}
                      fill="url(#vitals-corridor-gradient)"
                      rx="4"
                    />
                    <line
                      x1={padLeft}
                      y1={topY0}
                      x2={padLeft + plotW}
                      y2={topY0}
                      stroke="var(--cv-accent)"
                      strokeWidth="1"
                      strokeDasharray="4 4"
                      opacity="0.55"
                    />
                    <line
                      x1={padLeft}
                      y1={botY0}
                      x2={padLeft + plotW}
                      y2={botY0}
                      stroke="var(--cv-accent)"
                      strokeWidth="1"
                      strokeDasharray="4 4"
                      opacity="0.45"
                    />

                    {/* Y-Axis Gridlines & Clean Rounded Tick Labels */}
                    {yTicks.map((tickVal) => {
                      const yPos = getY(tickVal);
                      return (
                        <g key={tickVal}>
                          <line
                            x1={padLeft}
                            y1={yPos}
                            x2={padLeft + plotW}
                            y2={yPos}
                            stroke="currentColor"
                            strokeWidth="1"
                            opacity="0.09"
                          />
                          <text
                            x={padLeft - 10}
                            y={yPos + 4}
                            textAnchor="end"
                            fontSize="11"
                            fill="var(--cv-text-muted)"
                          >
                            {formatTickValue(tickVal, step)}
                          </text>
                        </g>
                      );
                    })}

                    {/* X-Axis Baseline */}
                    <line
                      x1={padLeft}
                      y1={padTop + plotH}
                      x2={padLeft + plotW}
                      y2={padTop + plotH}
                      stroke="currentColor"
                      strokeWidth="1"
                      opacity="0.25"
                    />

                    {/* Hover Guide Vertical Crosshair */}
                    {hoveredVitalIndex !== null && filteredVitals[hoveredVitalIndex] && (
                      <line
                        x1={getX(hoveredVitalIndex, filteredVitals.length)}
                        y1={padTop}
                        x2={getX(hoveredVitalIndex, filteredVitals.length)}
                        y2={padTop + plotH}
                        stroke="var(--cv-accent)"
                        strokeWidth="1.5"
                        strokeDasharray="3 3"
                        opacity="0.7"
                      />
                    )}

                    {/* Series Lines & Points with Glow Ring */}
                    {cfg.series.map((s) => {
                      const validPoints = filteredVitals
                        .map((v, i) => ({
                          x: getX(i, filteredVitals.length),
                          y: typeof v[s.key] === "number" ? getY(v[s.key]) : null,
                          val: v[s.key],
                          vital: v,
                          index: i,
                        }))
                        .filter((p) => p.y !== null);

                      if (validPoints.length === 0) return null;

                      const pathD = validPoints.reduce(
                        (acc, pt, i) => (i === 0 ? `M ${pt.x} ${pt.y}` : `${acc} L ${pt.x} ${pt.y}`),
                        ""
                      );

                      return (
                        <g key={s.key} className="cv-series-group">
                          <path
                            d={pathD}
                            fill="none"
                            stroke={s.color}
                            strokeWidth="2.5"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          />
                          {validPoints.map((pt) => {
                            const isHovered = hoveredVitalIndex === pt.index;
                            return (
                              <g key={pt.index}>
                                {isHovered && (
                                  <circle
                                    cx={pt.x}
                                    cy={pt.y}
                                    r="10"
                                    fill={s.color}
                                    opacity="0.22"
                                    pointerEvents="none"
                                  />
                                )}
                                <circle
                                  cx={pt.x}
                                  cy={pt.y}
                                  r={isHovered ? "5.5" : "4"}
                                  fill="var(--cv-surface)"
                                  stroke={s.color}
                                  strokeWidth={isHovered ? "2.75" : "2"}
                                  className="cv-chart-point"
                                  tabIndex={0}
                                  role="graphics-symbol"
                                  aria-label={`${s.label}: ${pt.val} ${cfg.unit} on ${formatIstDateTime(pt.vital.recorded_at)}`}
                                  onMouseEnter={() => setHoveredVitalIndex(pt.index)}
                                  onFocus={() => setHoveredVitalIndex(pt.index)}
                                />
                                {/* Generous transparent hover target */}
                                <circle
                                  cx={pt.x}
                                  cy={pt.y}
                                  r="13"
                                  fill="transparent"
                                  className="cv-chart-hit"
                                  onMouseEnter={() => setHoveredVitalIndex(pt.index)}
                                />
                              </g>
                            );
                          })}
                        </g>
                      );
                    })}

                    {/* Deduplicated IST X-Axis Date Labels */}
                    {xTicks.map((tick) => {
                      const isEdgeFirst = tick.index === 0 && xTicks.length > 1;
                      const isEdgeLast = tick.index === filteredVitals.length - 1 && xTicks.length > 1;
                      return (
                        <text
                          key={`${tick.index}-${tick.label}`}
                          x={getX(tick.index, filteredVitals.length)}
                          y={padTop + plotH + 22}
                          textAnchor={isEdgeFirst ? "start" : isEdgeLast ? "end" : "middle"}
                          fontSize="11"
                          fill="var(--cv-text-muted)"
                        >
                          {tick.label}
                        </text>
                      );
                    })}
                  </svg>

                  {/* Interactive Floating Hover Tooltip */}
                  {hoveredVitalIndex !== null && filteredVitals[hoveredVitalIndex] && (() => {
                    const v = filteredVitals[hoveredVitalIndex];
                    const xPx = getX(hoveredVitalIndex, filteredVitals.length);
                    const yRefVal = typeof v[cfg.series[0].key] === "number" ? v[cfg.series[0].key] : yMin;
                    const yPx = getY(yRefVal);
                    const xPct = (xPx / W) * 100;
                    const yPct = (yPx / H) * 100;
                    const flipBelow = yPct < 36;
                    const displayVal = activeMetric === "bp"
                      ? `${v.bp_systolic ?? "—"}/${v.bp_diastolic ?? "—"} mmHg`
                      : `${v[cfg.series[0].key]} ${cfg.unit}`;
                    const band = classifyVitalBand(activeMetric, v, isHindi);

                    return (
                      <div
                        className={`cv-chart-tooltip ${flipBelow ? "is-below" : ""}`}
                        style={{
                          left: `${Math.min(86, Math.max(14, xPct))}%`,
                          top: `${flipBelow ? Math.min(72, yPct + 12) : Math.max(22, yPct - 4)}%`,
                        }}
                        role="tooltip"
                      >
                        <div className="cv-chart-tooltip-date">{formatIstDateTime(v.recorded_at)}</div>
                        <div className="cv-chart-tooltip-value">{displayVal}</div>
                        <span className={`cv-chart-tooltip-status band-${band.key}`}>
                          {band.label}
                        </span>
                        <div className="cv-chart-tooltip-range">
                          {v.notes || (v.source === "home_device" ? (isHindi ? "होम मॉनिटर सिंक" : "Home Monitor Sync") : (isHindi ? "क्लिनिकल विज़िट" : "Clinical Encounter"))}
                        </div>
                      </div>
                    );
                  })()}
                </>
              );
            })()
          ) : (
            <div className="cv-empty" style={{ padding: "20px 16px" }}>
              <span aria-hidden="true">❤️</span>
              <h3>{isHindi ? "कोई अवलोकन डेटा नहीं" : "No Physiological Data Recorded"}</h3>
              <p>{isHindi ? "पहला वाइटल्स माप दर्ज करने के लिए नीचे बटन पर क्लिक करें।" : "Click 'Log Vitals' above to record your first vital sign observation."}</p>
              <button
                type="button"
                className="cv-button cv-button-primary"
                onClick={() => setShowLogModal(true)}
              >
                {isHindi ? "वाइटल्स दर्ज करें" : "Log Vitals Now"}
              </button>
            </div>
          )}
        </div>

        {/* Accessible Data Table Toggle */}
        {showVitalsTable && (
          <div id="vitals-accessible-table-view" className="cv-data-table-container">
            <table className="cv-accessible-table">
              <caption className="sr-only">Tabular view of recorded physiological measurements</caption>
              <thead>
                <tr>
                  <th scope="col">{isHindi ? "दिनांक व समय" : "Date & Time"}</th>
                  <th scope="col">{isHindi ? "माप" : "Measurement"}</th>
                  <th scope="col">{isHindi ? "स्थिति" : "Clinical Status"}</th>
                  <th scope="col">{isHindi ? "स्रोत / नोट्स" : "Source & Notes"}</th>
                </tr>
              </thead>
              <tbody>
                {filteredVitals.map((v) => {
                  const cfg = METRIC_CONFIGS[activeMetric];
                  const val =
                    activeMetric === "bp"
                      ? `${v.bp_systolic || "—"}/${v.bp_diastolic || "—"} mmHg`
                      : `${v[cfg.series[0].key]} ${cfg.unit}`;
                  return (
                    <tr key={v.id}>
                      <td>{formatDateTime(v.recorded_at)}</td>
                      <td><strong>{val}</strong></td>
                      <td>
                        <span className={`cv-metric-badge ${v.status === "abnormal" ? "alert" : "success"}`}>
                          {v.status?.toUpperCase() || "NORMAL"}
                        </span>
                      </td>
                      <td>{v.notes || v.source}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* ----------------------------------------------------------------------
         4. Interactive Health Chart B: Laboratory Trends Visualization
         Sourced from live /records/labs/trends with analyte selector and PDF link
         ---------------------------------------------------------------------- */}
      <section className="cv-chart-card" aria-labelledby="lab-trends-heading">
        <div className="cv-chart-header cv-chart-header-stacked">
          <div className="cv-chart-title-row">
            <div className="cv-chart-title-group">
              <span className="eyebrow">{isHindi ? "सत्यापित लैब बायोमार्कर्स" : "CLINICAL PATHOLOGY & BIOCHEMISTRY"}</span>
              <h2 id="lab-trends-heading">
                {isHindi ? "प्रयोगशाला परीक्षण रुझान" : "Laboratory Trend Trajectory"}
              </h2>
              <p className="cv-chart-subtitle">
                {selectedLabTrend
                  ? `${selectedLabTrend.label} (${selectedLabTrend.unit}) trajectory over ${selectedLabTrend.readings_count} verified laboratory reports`
                  : "Longitudinal biological markers tracked across diagnostic panels"}
              </p>
            </div>

            <button
              type="button"
              className="cv-button cv-button-secondary cv-chart-table-btn"
              onClick={() => setShowLabTable((prev) => !prev)}
              aria-expanded={showLabTable}
            >
              <span>🔬</span>
              <span>{showLabTable ? (isHindi ? "तालिका छुपाएँ" : "Hide Table") : (isHindi ? "डेटा तालिका" : "Data Table")}</span>
            </button>
          </div>

          <div className="cv-chart-toolbar">
            {/* Analyte Chips with clean horizontal scroll + subtle edge fade */}
            <div className="cv-chip-scroll-wrap">
              <div className="cv-chip-group cv-chip-group-scroll" role="tablist" aria-label="Select lab analyte">
                {(labTrends?.trends || []).map((trend) => (
                  <button
                    key={trend.parameter_key}
                    type="button"
                    role="tab"
                    aria-selected={activeAnalyteKey === trend.parameter_key}
                    className={`cv-chip ${activeAnalyteKey === trend.parameter_key ? "active" : ""}`}
                    onClick={() => {
                      setActiveAnalyteKey(trend.parameter_key);
                      setHoveredLabIndex(null);
                    }}
                  >
                    {trend.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>

        {selectedLabTrend ? (
          <div>
            {/* Analyte Summary Strip */}
            <div className="cv-chart-stat-strip">
              <div className="cv-stat-item">
                <span className="cv-stat-label">{isHindi ? "नवीनतम मान" : "Latest Value"}</span>
                <span className="cv-stat-val">
                  {selectedLabTrend.latest_value} {selectedLabTrend.unit}
                </span>
              </div>
              <div className="cv-stat-item">
                <span className="cv-stat-label">{isHindi ? "जैविक संदर्भ सीमा" : "Biological Target"}</span>
                <span className="cv-stat-val">{selectedLabTrend.reference_range}</span>
              </div>
              <div className="cv-stat-item">
                <span className="cv-stat-label">{isHindi ? "रुझान दिशा" : "Trajectory"}</span>
                <span className="cv-stat-val" style={{ color: selectedLabTrend.direction === "improving" ? "var(--cv-accent-text)" : "inherit" }}>
                  {selectedLabTrend.direction === "improving" ? "🟢 Improving" : "🔵 Stable"}
                </span>
              </div>
              <div className="cv-stat-item">
                <span className="cv-stat-label">{isHindi ? "रिपोर्ट संख्या" : "Report Points"}</span>
                <span className="cv-stat-val">{selectedLabTrend.readings_count}</span>
              </div>
            </div>

            {/* Compact Inline Legend */}
            <div className="cv-chart-legend" aria-label={isHindi ? "लैब चार्ट संकेतक" : "Laboratory chart legend"}>
              <span className="cv-legend-item">
                <i className="cv-legend-dot" style={{ background: "var(--cv-accent)" }} aria-hidden="true" />
                <span>{selectedLabTrend.label} ({selectedLabTrend.unit})</span>
              </span>
              {selectedLabTrend.reference_range && (
                <span className="cv-legend-item cv-legend-target">
                  <i className="cv-legend-dash" aria-hidden="true" />
                  <span>{isHindi ? "संदर्भ सीमा" : "Target range"}: {selectedLabTrend.reference_range}</span>
                </span>
              )}
            </div>

            {/* SVG Trajectory Chart for Selected Analyte */}
            <div className="cv-svg-container" onMouseLeave={() => setHoveredLabIndex(null)}>
              {(() => {
                const history = [...(selectedLabTrend.history || [])].sort(
                  (a, b) => new Date(a.date) - new Date(b.date)
                );
                if (history.length === 0) return null;

                const W = 760;
                const H = 248;
                const padLeft = 58;
                const padRight = 32;
                const padTop = 28;
                const padBottom = 38;
                const plotW = W - padLeft - padRight;
                const plotH = H - padTop - padBottom;

                const parsedRef = parseReferenceRange(selectedLabTrend.reference_range);
                const vals = history.map((h) => h.value).filter((n) => typeof n === "number");
                const { yMin, yMax, step, ticks: yTicks } = computeNiceYScale(vals, {
                  preferredMin: parsedRef?.min ?? null,
                  preferredMax: parsedRef?.max ?? null,
                  floorZero: true,
                  targetTicks: 5,
                });
                const yRange = yMax - yMin || 1;

                const getY = (val) => padTop + plotH - ((val - yMin) / yRange) * plotH;
                const getX = (idx, total) =>
                  total <= 1 ? padLeft + plotW / 2 : padLeft + (idx / (total - 1)) * plotW;

                const pathD = history.reduce(
                  (acc, pt, i) => (i === 0 ? `M ${getX(i, history.length)} ${getY(pt.value)}` : `${acc} L ${getX(i, history.length)} ${getY(pt.value)}`),
                  ""
                );

                const refTopY = parsedRef && parsedRef.max !== null ? getY(Math.min(yMax, parsedRef.max)) : null;
                const refBotY = parsedRef && parsedRef.min !== null ? getY(Math.max(yMin, parsedRef.min)) : null;
                const refBandH = refTopY !== null && refBotY !== null ? Math.max(0, refBotY - refTopY) : 0;

                const xTicks = buildXAxisTicks(history, (pt) => pt.date, 6);

                return (
                  <>
                    <svg
                      className="cv-svg-chart"
                      viewBox={`0 0 ${W} ${H}`}
                      role="img"
                      aria-label={`Historical trend trajectory of ${selectedLabTrend.label} in ${selectedLabTrend.unit}`}
                    >
                      <defs>
                        <linearGradient id="lab-target-gradient" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="var(--cv-accent)" stopOpacity="0.16" />
                          <stop offset="100%" stopColor="var(--cv-accent)" stopOpacity="0.04" />
                        </linearGradient>
                      </defs>

                      {/* Y-Axis Unit Label */}
                      <text
                        x={padLeft - 10}
                        y={padTop - 12}
                        textAnchor="end"
                        fontSize="10.5"
                        fontWeight="700"
                        fill="var(--cv-text-muted)"
                      >
                        {selectedLabTrend.unit}
                      </text>

                      {/* Target Biological Reference Corridor */}
                      {refTopY !== null && refBotY !== null && refBandH > 0 && (
                        <>
                          <rect
                            x={padLeft}
                            y={refTopY}
                            width={plotW}
                            height={refBandH}
                            fill="url(#lab-target-gradient)"
                            rx="4"
                          />
                          <line
                            x1={padLeft}
                            y1={refTopY}
                            x2={padLeft + plotW}
                            y2={refTopY}
                            stroke="var(--cv-accent)"
                            strokeWidth="1"
                            strokeDasharray="4 4"
                            opacity="0.55"
                          />
                          <line
                            x1={padLeft}
                            y1={refBotY}
                            x2={padLeft + plotW}
                            y2={refBotY}
                            stroke="var(--cv-accent)"
                            strokeWidth="1"
                            strokeDasharray="4 4"
                            opacity="0.45"
                          />
                          <text
                            x={padLeft + plotW - 6}
                            y={Math.max(padTop + 12, refTopY - 5)}
                            textAnchor="end"
                            fontSize="10"
                            fontWeight="700"
                            fill="var(--cv-accent-text)"
                            opacity="0.88"
                          >
                            {selectedLabTrend.reference_range}
                          </text>
                        </>
                      )}

                      {/* Clean Rounded Y-Axis Gridlines */}
                      {yTicks.map((tick) => {
                        const yPos = getY(tick);
                        return (
                          <g key={tick}>
                            <line
                              x1={padLeft}
                              y1={yPos}
                              x2={padLeft + plotW}
                              y2={yPos}
                              stroke="currentColor"
                              strokeWidth="1"
                              opacity="0.09"
                            />
                            <text
                              x={padLeft - 10}
                              y={yPos + 4}
                              textAnchor="end"
                              fontSize="11"
                              fill="var(--cv-text-muted)"
                            >
                              {formatTickValue(tick, step)}
                            </text>
                          </g>
                        );
                      })}

                      {/* X-Axis Baseline */}
                      <line
                        x1={padLeft}
                        y1={padTop + plotH}
                        x2={padLeft + plotW}
                        y2={padTop + plotH}
                        stroke="currentColor"
                        strokeWidth="1"
                        opacity="0.25"
                      />

                      {/* Vertical Crosshair Guide */}
                      {hoveredLabIndex !== null && history[hoveredLabIndex] && (
                        <line
                          x1={getX(hoveredLabIndex, history.length)}
                          y1={padTop}
                          x2={getX(hoveredLabIndex, history.length)}
                          y2={padTop + plotH}
                          stroke="var(--cv-accent)"
                          strokeWidth="1.5"
                          strokeDasharray="3 3"
                          opacity="0.7"
                        />
                      )}

                      {/* Trajectory Path Line */}
                      <path
                        d={pathD}
                        fill="none"
                        stroke="var(--cv-accent)"
                        strokeWidth="2.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />

                      {/* Interactive Points with Glow Ring */}
                      {history.map((pt, i) => {
                        const isHovered = hoveredLabIndex === i;
                        const cx = getX(i, history.length);
                        const cy = getY(pt.value);
                        return (
                          <g key={`${pt.date}-${i}`}>
                            {isHovered && (
                              <circle
                                cx={cx}
                                cy={cy}
                                r="10"
                                fill="var(--cv-accent)"
                                opacity="0.22"
                                pointerEvents="none"
                              />
                            )}
                            <circle
                              cx={cx}
                              cy={cy}
                              r={isHovered ? "5.5" : "4.5"}
                              fill="var(--cv-surface)"
                              stroke="var(--cv-accent)"
                              strokeWidth={isHovered ? "2.75" : "2"}
                              className="cv-chart-point"
                              tabIndex={0}
                              role="graphics-symbol"
                              aria-label={`${pt.label}: ${pt.value} ${pt.unit} on ${formatIstDayMonth(pt.date)}`}
                              onMouseEnter={() => setHoveredLabIndex(i)}
                              onFocus={() => setHoveredLabIndex(i)}
                            />
                            <circle
                              cx={cx}
                              cy={cy}
                              r="13"
                              fill="transparent"
                              className="cv-chart-hit"
                              onMouseEnter={() => setHoveredLabIndex(i)}
                            />
                          </g>
                        );
                      })}

                      {/* Deduplicated IST Date Axis */}
                      {xTicks.map((tick) => {
                        const isEdgeFirst = tick.index === 0 && xTicks.length > 1;
                        const isEdgeLast = tick.index === history.length - 1 && xTicks.length > 1;
                        return (
                          <text
                            key={`${tick.index}-${tick.label}`}
                            x={getX(tick.index, history.length)}
                            y={padTop + plotH + 22}
                            textAnchor={isEdgeFirst ? "start" : isEdgeLast ? "end" : "middle"}
                            fontSize="11"
                            fill="var(--cv-text-muted)"
                          >
                            {tick.label}
                          </text>
                        );
                      })}
                    </svg>

                    {/* Accurate Hover Tooltip */}
                    {hoveredLabIndex !== null && history[hoveredLabIndex] && (() => {
                      const pt = history[hoveredLabIndex];
                      const xPx = getX(hoveredLabIndex, history.length);
                      const yPx = getY(pt.value);
                      const xPct = (xPx / W) * 100;
                      const yPct = (yPx / H) * 100;
                      const flipBelow = yPct < 38;
                      const band = classifyLabBand(pt, selectedLabTrend, isHindi);
                      return (
                        <div
                          className={`cv-chart-tooltip ${flipBelow ? "is-below" : ""}`}
                          style={{
                            left: `${Math.min(86, Math.max(14, xPct))}%`,
                            top: `${flipBelow ? Math.min(72, yPct + 12) : Math.max(22, yPct - 4)}%`,
                          }}
                          role="tooltip"
                        >
                          <div className="cv-chart-tooltip-date">{formatIstDateTime(pt.date)}</div>
                          <div className="cv-chart-tooltip-value">
                            {pt.value} {pt.unit || selectedLabTrend.unit}
                          </div>
                          <span className={`cv-chart-tooltip-status band-${band.key}`}>
                            {band.label}
                          </span>
                          <div className="cv-chart-tooltip-range">{pt.document_title || selectedLabTrend.reference_range}</div>
                        </div>
                      );
                    })()}
                  </>
                );
              })()}
            </div>

            {/* Clinical Explanation & Source Document Link */}
            <div className="cv-lab-insight-box">
              <span style={{ fontSize: "20px" }}>🔬</span>
              <div className="cv-lab-insight-content">
                <div className="cv-lab-insight-title">
                  {selectedLabTrend.label} — {isHindi ? "क्लिनिकल व्याख्या" : "Clinical Interpretation & Target"}
                </div>
                <p className="cv-lab-insight-text">
                  {selectedLabTrend.patient_explanation} {selectedLabTrend.clinical_correlation}
                </p>
                {selectedLabTrend.history?.[0]?.document_id && (
                  <button
                    type="button"
                    className="cv-text-button"
                    style={{ marginTop: "8px", fontWeight: "700" }}
                    onClick={() =>
                      downloadBinary(
                        `/records/documents/${selectedLabTrend.history[0].document_id}/download`,
                        `diagnostic-report-${selectedLabTrend.history[0].document_id}.pdf`,
                        `doc-${selectedLabTrend.history[0].document_id}`
                      )
                    }
                  >
                    <span>📄</span>
                    <span>{isHindi ? "स्रोत लैब रिपोर्ट PDF डाउनलोड करें" : "Download Verified Laboratory Report PDF"} →</span>
                  </button>
                )}
              </div>
            </div>

            {/* Table view */}
            {showLabTable && (
              <div className="cv-data-table-container">
                <table className="cv-accessible-table">
                  <caption className="sr-only">Historical laboratory readings table</caption>
                  <thead>
                    <tr>
                      <th scope="col">{isHindi ? "दिनांक" : "Date"}</th>
                      <th scope="col">{isHindi ? "परीक्षण" : "Investigation"}</th>
                      <th scope="col">{isHindi ? "परिणाम" : "Observed Result"}</th>
                      <th scope="col">{isHindi ? "संदर्भ अंतराल" : "Reference Range"}</th>
                      <th scope="col">{isHindi ? "रिपोर्ट शीर्षक" : "Diagnostic Document"}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedLabTrend.history?.map((h, i) => (
                      <tr key={i}>
                        <td>{formatDate(h.date)}</td>
                        <td>{h.label}</td>
                        <td><strong>{h.value} {h.unit}</strong></td>
                        <td>{h.reference_range}</td>
                        <td>{h.document_title}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        ) : (
          <EmptyState
            icon="🔬"
            title={isHindi ? "कोई लैब डेटा उपलब्ध नहीं" : "No Laboratory Trends Yet"}
            description={isHindi ? "लैब रिपोर्ट अपलोड होने पर बायोमार्कर ट्रेंड्स यहाँ दिखाई देंगे।" : "Longitudinal trajectories will generate automatically as verified diagnostic panels are recorded."}
          />
        )}
      </section>

      {/* ----------------------------------------------------------------------
         5. Grounded AI-Powered Health Insights
         Sourced from live /records/insights with grounding citations and medical disclaimer
         ---------------------------------------------------------------------- */}
      <section className="cv-insights-card" aria-labelledby="ai-insights-heading">
        <div className="cv-chart-header" style={{ marginBottom: "12px" }}>
          <div>
            <span className="eyebrow">{isHindi ? "सत्यापित रिकॉर्ड्स पर आधारित" : "CLINICAL EVIDENCE SYNTHESIS"}</span>
            <h2 id="ai-insights-heading" style={{ margin: "4px 0" }}>
              {isHindi ? "AI स्वास्थ्य अंतर्दृष्टि व देखभाल योजना" : "AI-Synthesized Health Insights"}
            </h2>
          </div>
          <span className="cv-patient-badge">
            <span>🤖</span>
            <span>{isHindi ? "सत्यापित डेटा द्वारा संचालित" : "Grounded by Clinical Records"}</span>
          </span>
        </div>

        {/* Clear Medical Disclaimer */}
        <div className="cv-insights-disclaimer" role="note">
          <span aria-hidden="true">ℹ️</span>
          <span>
            {insightsData?.disclaimer ||
              "CareVoice AI insights are educational summaries synthesized from your authorized clinical records. They do not constitute a medical diagnosis or treatment plan."}
          </span>
        </div>

        {/* 3 Grounded Insight Cards */}
        <div className="cv-insights-grid">
          {(insightsData?.insights || [
            {
              id: "vitals",
              title: "Vital Signs Trajectory",
              summary: "Blood pressure has stabilized within normal thresholds (120/78 mmHg). Pulse rate is regular at 68 bpm.",
              badge: "Clinical Trend",
              grounding_sources: [{ type: "vital", label: "Vitals Log #7" }],
            },
            {
              id: "safety",
              title: "Medication & Allergy Safety Profile",
              summary: "Safety profile active for documented Penicillin allergy. Beta-lactam antibiotics are contraindicated.",
              badge: "Patient Safety",
              grounding_sources: [{ type: "allergy", label: "Allergy Alert: Penicillins" }],
            },
            {
              id: "continuity",
              title: "Care Continuity & Instructions",
              summary: "Follow DASH dietary protocol (<2g sodium/day). Next cardiology review scheduled.",
              badge: "Actionable Plan",
              grounding_sources: [{ type: "note", label: "Dr. Kabir Consultation Note" }],
            },
          ]).map((insight) => (
            <article key={insight.id} className="cv-insight-item">
              <div className="cv-insight-top">
                <span className="cv-insight-badge">{insight.badge || "Clinical Insight"}</span>
                <span style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>Grounded</span>
              </div>
              <h3 className="cv-insight-title">{insight.title}</h3>
              <p className="cv-insight-summary">{insight.summary}</p>
              {insight.grounding_sources?.length > 0 && (
                <div className="cv-insight-grounding">
                  <span>{isHindi ? "प्रमाण स्रोत:" : "Traceable Source:"}</span>
                  {insight.grounding_sources.map((src, idx) => (
                    <span key={idx} className="cv-grounding-tag">
                      <span>✓</span>
                      <span>{src.label}</span>
                    </span>
                  ))}
                </div>
              )}
            </article>
          ))}
        </div>

        {/* Suggested Questions for Next Clinical Visit */}
        {insightsData?.suggested_questions?.length > 0 && (
          <div className="cv-suggested-questions">
            <h4>{isHindi ? "अगली मुलाक़ात के लिए सुझाए गए प्रश्न:" : "Questions for your next clinician consultation:"}</h4>
            <div className="cv-questions-list">
              {insightsData.suggested_questions.map((q, idx) => (
                <button
                  key={idx}
                  type="button"
                  className="cv-question-btn"
                  onClick={() => onNavigate("Assistant")}
                  title="Ask CareVoice AI about this question"
                >
                  <span>💬 {q}</span>
                  <span style={{ color: "var(--cv-accent)" }}>→</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </section>

      {/* ----------------------------------------------------------------------
         6. Rich Health Record Sections (Tabbed Panels below charts)
         Tabs: Active Medications, Lab Reports, Clinical Notes, Activity Feed
         ---------------------------------------------------------------------- */}
      <section ref={recordsSectionRef} className="cv-records-tabs-container" aria-labelledby="health-records-heading">
        <div className="cv-welcome-header" style={{ marginBottom: "16px" }}>
          <div>
            <span className="eyebrow">{isHindi ? "क्लिनिकल रिकॉर्ड्स" : "VERIFIED HEALTH RECORDS"}</span>
            <h2 id="health-records-heading" style={{ margin: "4px 0" }}>
              {isHindi ? "विस्तृत स्वास्थ्य इतिहास व दस्तावेज़" : "Health Records & Diagnostic History"}
            </h2>
          </div>
          <button
            type="button"
            className="cv-text-button"
            onClick={() => onNavigate("Health records")}
            style={{ fontWeight: "700" }}
          >
            {isHindi ? "पूर्ण स्वास्थ्य रिकॉर्ड्स पोर्टल खोलें" : "Open Full Records Portal"} →
          </button>
        </div>

        {/* Tab Navigation */}
        <div className="cv-tab-nav" role="tablist" aria-label="Health records categories">
          {[
            { id: "medications", label: isHindi ? "सक्रिय दवाइयाँ (Rx)" : "Active Medications (Rx)", icon: "℞", count: counts.active_medications },
            { id: "labs", label: isHindi ? "लैब व डायग्नोस्टिक्स" : "Diagnostic Reports", icon: "🔬", count: documents.length },
            { id: "notes", label: isHindi ? "क्लिनिकल नोट्स" : "Doctor Notes", icon: "🩺", count: notes.length },
            { id: "timeline", label: isHindi ? "हालिया कालक्रम" : "Activity Timeline", icon: "⏱️", count: timelineEvents.length },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeRecordsTab === tab.id}
              className={`cv-tab-btn ${activeRecordsTab === tab.id ? "active" : ""}`}
              onClick={() => setActiveRecordsTab(tab.id)}
            >
              <span>{tab.icon}</span>
              <span>{tab.label}</span>
              {typeof tab.count === "number" && (
                <span className="cv-patient-badge" style={{ padding: "1px 6px" }}>{tab.count}</span>
              )}
            </button>
          ))}
        </div>

        {/* Tab Panel 1: Active Medications */}
        {activeRecordsTab === "medications" && (
          <div className="cv-record-cards-grid" role="tabpanel">
            {prescriptions.length > 0 ? (
              prescriptions.map((rx) => (
                <article key={rx.id} className="cv-record-card">
                  <div className="cv-record-card-header">
                    <div>
                      <h3 className="cv-record-card-title">{rx.diagnosis || "Clinical Prescription"}</h3>
                      <span style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>
                        {rx.prescription_number} • {formatDate(rx.created_at)}
                      </span>
                    </div>
                    <span className={`cv-metric-badge ${rx.is_ai_draft ? "neutral" : "success"}`}>
                      {rx.is_ai_draft ? "AI Draft" : "Signed"}
                    </span>
                  </div>

                  <div className="cv-record-card-body">
                    {rx.items?.map((it, idx) => (
                      <div key={idx} style={{ padding: "6px 0", borderBottom: idx < rx.items.length - 1 ? "1px solid var(--cv-border-soft)" : "none" }}>
                        <strong>{it.medication_name} {it.strength || ""}</strong>
                        <div style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>
                          {it.frequency} • {it.duration} ({it.dosage_form})
                        </div>
                        {it.instructions && (
                          <div style={{ fontSize: "11px", color: "var(--cv-text-body)", marginTop: "2px" }}>
                            {it.instructions}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>

                  {rx.allergy_warnings?.length > 0 && (
                    <div style={{ fontSize: "11px", color: "var(--cv-warning-text)", background: "var(--cv-warning-surface)", border: "1px solid var(--cv-warning-border)", padding: "6px 8px", borderRadius: "4px" }}>
                      ⚠️ {rx.allergy_warnings[0]}
                    </div>
                  )}

                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "auto", paddingTop: "8px" }}>
                    <span style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>
                      {rx.doctor_name ? `Dr. ${rx.doctor_name}` : "Attending Clinician"}
                    </span>
                    <button
                      type="button"
                      className="cv-text-button"
                      disabled={downloadingId === `rx-${rx.id}`}
                      onClick={() =>
                        downloadBinary(
                          `/records/prescriptions/${rx.id}/pdf`,
                          `prescription-${rx.prescription_number}.pdf`,
                          `rx-${rx.id}`
                        )
                      }
                    >
                      <span>📥</span>
                      <span>{downloadingId === `rx-${rx.id}` ? "…" : "Rx PDF"}</span>
                    </button>
                  </div>
                </article>
              ))
            ) : (
              <EmptyState icon="℞" title="No Prescriptions" description="No active prescriptions on file." />
            )}
          </div>
        )}

        {/* Tab Panel 2: Diagnostic & Lab Reports */}
        {activeRecordsTab === "labs" && (
          <div className="cv-record-cards-grid" role="tabpanel">
            {documents.length > 0 ? (
              documents.map((doc) => (
                <article key={doc.id} className="cv-record-card">
                  <div className="cv-record-card-header">
                    <div>
                      <h3 className="cv-record-card-title">{doc.title}</h3>
                      <span style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>
                        {doc.extracted_data?.category || doc.document_type} • {formatDate(doc.created_at)}
                      </span>
                    </div>
                    <span className="cv-metric-badge success">Verified</span>
                  </div>

                  {doc.extracted_data?.parameters?.length > 0 && (
                    <div className="cv-record-card-body" style={{ maxHeight: "110px", overflowY: "auto" }}>
                      {doc.extracted_data.parameters.slice(0, 4).map((p, idx) => (
                        <div key={idx} style={{ display: "flex", justifyContent: "space-between", fontSize: "11px", padding: "3px 0" }}>
                          <span style={{ color: "var(--cv-text-secondary)" }}>{p.name}</span>
                          <strong>{p.value}</strong>
                        </div>
                      ))}
                    </div>
                  )}

                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "auto", paddingTop: "8px" }}>
                    <span style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>
                      {doc.extracted_data?.signing_doctor || "Pathology Department"}
                    </span>
                    <button
                      type="button"
                      className="cv-button cv-button-secondary"
                      style={{ padding: "6px 12px", fontSize: "12px" }}
                      disabled={downloadingId === `doc-${doc.id}`}
                      onClick={() =>
                        downloadBinary(
                          `/records/documents/${doc.id}/download`,
                          `${doc.title.replace(/\s+/g, "_")}.pdf`,
                          `doc-${doc.id}`
                        )
                      }
                    >
                      <span>📥</span>
                      <span>{downloadingId === `doc-${doc.id}` ? "Downloading…" : "Download PDF"}</span>
                    </button>
                  </div>
                </article>
              ))
            ) : (
              <EmptyState icon="🔬" title="No Diagnostic Documents" description="No diagnostic documents currently uploaded." />
            )}
          </div>
        )}

        {/* Tab Panel 3: Clinical Notes */}
        {activeRecordsTab === "notes" && (
          <div className="cv-record-cards-grid" role="tabpanel">
            {notes.length > 0 ? (
              notes.map((note) => (
                <article key={note.id} className="cv-record-card">
                  <div className="cv-record-card-header">
                    <div>
                      <h3 className="cv-record-card-title">{note.chief_complaint || "Consultation Note"}</h3>
                      <span style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>
                        {note.note_type} • {formatDate(note.created_at)}
                      </span>
                    </div>
                    <span className={`cv-metric-badge ${note.is_ai_draft ? "neutral" : "success"}`}>
                      {note.is_ai_draft ? "AI Draft" : "Signed"}
                    </span>
                  </div>

                  <div className="cv-record-card-body">
                    {note.assessment && (
                      <p style={{ margin: "4px 0" }}>
                        <strong>Assessment:</strong> {note.assessment}
                      </p>
                    )}
                    {note.follow_up_instructions && (
                      <p style={{ margin: "4px 0", color: "var(--cv-accent)" }}>
                        <strong>Plan:</strong> {note.follow_up_instructions}
                      </p>
                    )}
                  </div>

                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "auto", paddingTop: "8px" }}>
                    <span style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>
                      {note.doctor_name ? `Dr. ${note.doctor_name}` : "Attending Doctor"}
                    </span>
                    <button
                      type="button"
                      className="cv-text-button"
                      disabled={downloadingId === `note-${note.id}`}
                      onClick={() =>
                        downloadBinary(
                          `/records/notes/${note.id}/pdf`,
                          `clinical-note-${note.id}.pdf`,
                          `note-${note.id}`
                        )
                      }
                    >
                      <span>📥</span>
                      <span>{downloadingId === `note-${note.id}` ? "…" : "Note PDF"}</span>
                    </button>
                  </div>
                </article>
              ))
            ) : (
              <EmptyState icon="🩺" title="No Doctor Notes" description="No consultation notes recorded yet." />
            )}
          </div>
        )}

        {/* Tab Panel 4: Activity Timeline */}
        {activeRecordsTab === "timeline" && (
          <div style={{ display: "flex", flexDirection: "column", gap: "10px" }} role="tabpanel">
            {timelineEvents.slice(0, 8).map((ev) => (
              <div
                key={ev.id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  padding: "10px 14px",
                  background: "var(--cv-surface-soft)",
                  borderRadius: "8px",
                  fontSize: "13px",
                  gap: "12px",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "10px", minWidth: 0 }}>
                  <span style={{ fontSize: "16px" }}>
                    {ev.event_type === "prescription" ? "℞" : ev.event_type === "document" ? "🔬" : ev.event_type === "appointment" ? "📅" : "❤️"}
                  </span>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: "700", color: "var(--cv-text-primary)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                      {ev.title}
                    </div>
                    <div style={{ fontSize: "11px", color: "var(--cv-text-muted)" }}>{ev.description}</div>
                  </div>
                </div>
                <div style={{ fontSize: "11px", color: "var(--cv-text-muted)", whiteSpace: "nowrap" }}>
                  {formatDate(ev.timestamp)}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* ----------------------------------------------------------------------
         7. Log Vitals Observation Modal Dialog
         ---------------------------------------------------------------------- */}
      {showLogModal && (
        <ModalPortal>
        <div
          className="cv-modal-backdrop"
          role="presentation"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget && !loggingBusy) setShowLogModal(false);
          }}
        >
          <div
            ref={logModalRef}
            className="cv-modal-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="log-vitals-modal-title"
          >
            <div className="cv-modal-header">
              <h3 id="log-vitals-modal-title">
                {isHindi ? "नया वाइटल्स माप दर्ज करें" : "Record Physiological Observation"}
              </h3>
              <button
                type="button"
                className="cv-modal-close-btn"
                onClick={() => setShowLogModal(false)}
                disabled={loggingBusy}
                aria-label="Close modal"
              >
                ✕
              </button>
            </div>

            <div ref={logModalBodyRef} className="cv-modal-dialog-body">
              <p style={{ margin: "0", fontSize: "12px", color: "var(--cv-text-muted)" }}>
                {isHindi
                  ? "अपने होम मॉनिटर या क्लिनिकल चेकअप से प्राप्त वाइटल रीडिंग्स दर्ज करें।"
                  : "Enter resting vital signs from your home health device or recent consultation. Measurements are validated against clinical biological reference ranges."}
              </p>

              {modalFeedback.text && (
                <div
                  style={{
                    padding: "8px 12px",
                    borderRadius: "6px",
                    fontSize: "12px",
                    background: modalFeedback.type === "success" ? "var(--cv-success-surface)" : "var(--cv-danger-surface)",
                    color: modalFeedback.type === "success" ? "var(--cv-success-text)" : "var(--cv-danger-text)",
                    border: `1px solid ${modalFeedback.type === "success" ? "var(--cv-success-border)" : "var(--cv-danger-border)"}`,
                  }}
                  role="status"
                >
                  {modalFeedback.text}
                </div>
              )}

              <form id="cv-log-vitals-form" onSubmit={handleLogVitalSubmit}>
                <div className="cv-modal-form-grid">
                <div className="cv-form-field">
                  <label htmlFor="input-bp-systolic">Systolic BP (mmHg)</label>
                  <input
                    id="input-bp-systolic"
                    type="number"
                    min="50"
                    max="280"
                    placeholder="e.g. 120"
                    value={vitalForm.bp_systolic}
                    onChange={(e) => setVitalForm({ ...vitalForm, bp_systolic: e.target.value })}
                  />
                </div>

                <div className="cv-form-field">
                  <label htmlFor="input-bp-diastolic">Diastolic BP (mmHg)</label>
                  <input
                    id="input-bp-diastolic"
                    type="number"
                    min="30"
                    max="180"
                    placeholder="e.g. 80"
                    value={vitalForm.bp_diastolic}
                    onChange={(e) => setVitalForm({ ...vitalForm, bp_diastolic: e.target.value })}
                  />
                </div>

                <div className="cv-form-field">
                  <label htmlFor="input-heart-rate">Heart Rate (bpm)</label>
                  <input
                    id="input-heart-rate"
                    type="number"
                    min="30"
                    max="240"
                    placeholder="e.g. 72"
                    value={vitalForm.heart_rate}
                    onChange={(e) => setVitalForm({ ...vitalForm, heart_rate: e.target.value })}
                  />
                </div>

                <div className="cv-form-field">
                  <label htmlFor="input-spo2">SpO2 (%)</label>
                  <input
                    id="input-spo2"
                    type="number"
                    min="50"
                    max="100"
                    placeholder="e.g. 99"
                    value={vitalForm.spo2}
                    onChange={(e) => setVitalForm({ ...vitalForm, spo2: e.target.value })}
                  />
                </div>

                <div className="cv-form-field">
                  <label htmlFor="input-glucose">Blood Glucose (mg/dL)</label>
                  <input
                    id="input-glucose"
                    type="number"
                    step="0.1"
                    min="20"
                    max="600"
                    placeholder="e.g. 94.0"
                    value={vitalForm.blood_glucose}
                    onChange={(e) => setVitalForm({ ...vitalForm, blood_glucose: e.target.value })}
                  />
                </div>

                <div className="cv-form-field">
                  <label htmlFor="input-temp">Temperature (°F)</label>
                  <input
                    id="input-temp"
                    type="number"
                    step="0.1"
                    min="90"
                    max="110"
                    placeholder="e.g. 98.6"
                    value={vitalForm.temperature_f}
                    onChange={(e) => setVitalForm({ ...vitalForm, temperature_f: e.target.value })}
                  />
                </div>

                <div className="cv-form-field">
                  <label htmlFor="input-weight">Weight (kg)</label>
                  <input
                    id="input-weight"
                    type="number"
                    step="0.1"
                    min="1"
                    max="300"
                    placeholder="e.g. 75.0"
                    value={vitalForm.weight_kg}
                    onChange={(e) => setVitalForm({ ...vitalForm, weight_kg: e.target.value })}
                  />
                </div>

                <div className="cv-form-field">
                  <label htmlFor="input-source">Source</label>
                  <select
                    id="input-source"
                    value={vitalForm.source}
                    onChange={(e) => setVitalForm({ ...vitalForm, source: e.target.value })}
                  >
                    <option value="home_device">Home Device (Smart Monitor)</option>
                    <option value="clinical_encounter">Clinical Encounter</option>
                    <option value="patient_manual">Manual Patient Entry</option>
                  </select>
                </div>

                <div className="cv-form-field full-width">
                  <label htmlFor="input-notes">Clinical Notes / Context</label>
                  <textarea
                    id="input-notes"
                    rows="2"
                    placeholder="e.g. Morning seated measurement before breakfast."
                    value={vitalForm.notes}
                    onChange={(e) => setVitalForm({ ...vitalForm, notes: e.target.value })}
                  />
                </div>
                </div>
              </form>
            </div>
            <div className="cv-modal-footer">
              <button
                type="button"
                className="cv-button cv-button-secondary"
                onClick={() => setShowLogModal(false)}
                disabled={loggingBusy}
              >
                {isHindi ? "रद्द करें" : "Cancel"}
              </button>
              <button
                type="submit"
                form="cv-log-vitals-form"
                className="cv-button cv-button-primary"
                disabled={loggingBusy}
              >
                {loggingBusy && <InlineSpinner />}
                {loggingBusy ? (isHindi ? "सेव हो रहा है…" : "Saving…") : (isHindi ? "वाइटल्स सेव करें" : "Save Vitals")}
              </button>
            </div>
          </div>
        </div>
        </ModalPortal>
      )}
      </>
      )}
    </div>
  );
}

export default PatientDashboard;
