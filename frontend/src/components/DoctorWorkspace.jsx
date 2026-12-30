import { useCallback, useEffect, useRef, useState } from "react";
import { apiDownloadBlob, apiRequest } from "../services/api";
import { safeDownloadName } from "../services/roleAccess";
import { getUrgencyBadgeConfig } from "../services/assistantHelpers";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import { EmptyState, ScreenTitle } from "./PortalScreens";
import { AmbientScribe } from "./AmbientScribe";
import DoctorPreVisitBriefPanel from "./DoctorPreVisitBriefPanel";
import Modal from "./Modal";
import CareIcon from "./CareIcons";
import { useToast } from "./ToastProvider";
import { InlineSpinner, PageLoader, SkeletonLoader, TopProgressBar } from "./Loaders";

function detectLiveDrugAllergyConflicts(items, allergies) {
  if (!items?.length || !allergies?.length) return [];
  const classAliases = {
    penicillin: ["penicillin", "amoxicillin", "ampicillin", "augmentin", "piperacillin"],
    nsaid: ["nsaid", "ibuprofen", "aspirin", "diclofenac", "naproxen", "ketorolac"],
    sulfa: ["sulfa", "sulfamethoxazole", "cotrimoxazole", "bactrim", "sulfasalazine"],
    cephalosporin: ["cephalosporin", "cefixime", "ceftriaxone", "cefuroxime", "cephalexin"],
  };
  const conflicts = [];
  for (const item of items) {
    const med = (item.medication_name || "").trim().toLowerCase();
    if (!med) continue;
    for (const allergy of allergies) {
      const allergen = (allergy.allergen_or_condition || "").trim().toLowerCase();
      if (!allergen) continue;
      let matched = med.includes(allergen) || allergen.includes(med);
      if (!matched) {
        for (const terms of Object.values(classAliases)) {
          if (terms.some((t) => allergen.includes(t)) && terms.some((t) => med.includes(t))) {
            matched = true;
            break;
          }
        }
      }
      if (matched) {
        conflicts.push(`${item.medication_name} ↔ ${allergy.allergen_or_condition} (${allergy.severity})`);
      }
    }
  }
  return Array.from(new Set(conflicts));
}

// Clinician workstation managing assigned patients, ambient encounters, clinical notes, prescriptions, and protocol evaluations.
export function DoctorWorkspace({ token, user, language = "en", onNavigate }) {
  const toast = useToast();
  const isHindi = language === "hi";
  const [activeTab, setActiveTab] = useState("overview");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [workspace, setWorkspace] = useState(null);

  // Selected patient for clinical workflow
  const [selectedPatientId, setSelectedPatientId] = useState(null);
  const [patientOverview, setPatientOverview] = useState(null);
  const [overviewLoading, setOverviewLoading] = useState(false);

  // Prescription Safety Validation State
  const [rxValidation, setRxValidation] = useState(null);
  const [validatingRx, setValidatingRx] = useState(false);

  // Protocol Monitor Vitals State
  const [vitalsData, setVitalsData] = useState({
    spo2: "96",
    heart_rate: "78",
    systolic_bp: "120",
    diastolic_bp: "80",
    blood_glucose: "95",
    temperature: "98.6",
    hematocrit: "42",
    hematocrit_baseline: "40",
    platelet_count: "220000",
    platelet_count_baseline: "250000",
    dengue_diagnosed: false,
    headache_present: false,
    headache_onset_minutes: "30",
    headache_snoop_criteria: [],
    dehydration_signs: [],
    dehydration_present: false,
  });
  const [evaluatingVitals, setEvaluatingVitals] = useState(false);
  const [vitalsEvalResult, setVitalsEvalResult] = useState(null);

  // Clinical Note Form State
  const [noteForm, setNoteForm] = useState({
    patient_user_id: "",
    appointment_id: "",
    chief_complaint: "",
    history_of_present_illness: "",
    examination_findings: "",
    assessment: "",
    plan: "",
    follow_up_instructions: "",
    is_ai_draft: false,
  });
  const [clinicianShorthand, setClinicianShorthand] = useState("");
  const [noteDraftMeta, setNoteDraftMeta] = useState(null);
  const [dictatingSoap, setDictatingSoap] = useState(false);
  const [savingNote, setSavingNote] = useState(false);

  // Prescription Form State
  const [rxForm, setRxForm] = useState({
    patient_user_id: "",
    appointment_id: "",
    diagnosis: "",
    notes: "",
    allergy_warnings: [],
    items: [
      {
        medication_name: "",
        strength: "",
        dosage_form: "tablet",
        route: "oral",
        frequency: "1-0-1",
        duration: "5 days",
        quantity: "10 tablets",
        instructions: "Take after meals",
      },
    ],
  });
  const [savingRx, setSavingRx] = useState(false);
  const [activeAllergies, setActiveAllergies] = useState([]);
  const [patientReports, setPatientReports] = useState([]);
  const [patientDocuments, setPatientDocuments] = useState([]);
  const [reviewingId, setReviewingId] = useState(null);
  const [signConfirmTarget, setSignConfirmTarget] = useState(null);
  const [lastSignedRx, setLastSignedRx] = useState(null);
  const [overdueReminders, setOverdueReminders] = useState({ overdue_count: 0, items: [] });
  const [followupTarget, setFollowupTarget] = useState(null);
  const [sendingFollowup, setSendingFollowup] = useState(false);
  const [completingApptId, setCompletingApptId] = useState(null);

  const loadWorkspace = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError("");
    try {
      const [data, overdueRes] = await Promise.all([
        apiRequest("/records/doctor/workspace", token),
        apiRequest("/providers/reminders/overdue", token).catch(() => ({ overdue_count: 0, items: [] })),
      ]);
      setWorkspace(data);
      setOverdueReminders(overdueRes || { overdue_count: 0, items: [] });
      const firstPid = selectedPatientId || data?.assigned_patients?.[0]?.patient_user_id;
      if (firstPid && !selectedPatientId) {
        setSelectedPatientId(firstPid);
        setNoteForm((prev) => ({ ...prev, patient_user_id: firstPid }));
        setRxForm((prev) => ({ ...prev, patient_user_id: firstPid }));
        loadPatientDetails(firstPid);
      }
    } catch (err) {
      setError(err.message || "Failed to load doctor workspace.");
    } finally {
      setLoading(false);
    }
  }, [token, selectedPatientId]);

  async function handleCompleteAppointment(apptId) {
    if (!apptId || completingApptId !== null) return;
    setCompletingApptId(apptId);
    try {
      await apiRequest(`/providers/appointments/${apptId}/complete`, token, { method: "POST" });
      toast(isHindi ? "अपॉइंटमेंट पूर्ण हुआ और +24h फ़ॉलो-अप अनुस्मारक निर्धारित किया गया।" : "Visit marked completed; +24h bilingual follow-up reminder scheduled.", "success", { language });
      await loadWorkspace();
    } catch (err) {
      toast(err?.message || (isHindi ? "अपॉइंटमेंट पूर्ण नहीं हो सका।" : "Could not complete appointment."), "error", { language });
    } finally {
      setCompletingApptId(null);
    }
  }

  async function confirmSendFollowup() {
    if (!followupTarget || sendingFollowup) return;
    const apptId = followupTarget.id || followupTarget.appointment_id;
    setSendingFollowup(true);
    try {
      await apiRequest(`/providers/appointments/${apptId}/reminders`, token, {
        method: "POST",
        body: JSON.stringify({ reminder_type: "post_visit_checkin", channel: "in_app" }),
      });
      toast(isHindi ? "फ़ॉलो-अप चेक-इन रोगी को भेज दिया गया।" : "Post-visit follow-up check-in sent to patient.", "success", { language });
      setFollowupTarget(null);
      await loadWorkspace();
    } catch (err) {
      toast(err?.message || (isHindi ? "फ़ॉलो-अप भेजा नहीं जा सका।" : "Could not send follow-up check-in."), "error", { language });
    } finally {
      setSendingFollowup(false);
    }
  }

  useEffect(() => {
    loadWorkspace();
  }, [token]);

  useAutoRefresh(loadWorkspace, 30000, Boolean(token));

  const loadWorkspaceRef = useRef(loadWorkspace);
  useEffect(() => {
    loadWorkspaceRef.current = loadWorkspace;
  }, [loadWorkspace]);

  useEffect(() => {
    const onLiveEvent = (event) => {
      const kind = event?.detail?.event;
      if (kind === "appointment_updated" || kind === "vitals_anomaly" || kind === "notification_created") {
        loadWorkspaceRef.current?.();
      }
    };
    window.addEventListener("carevoice:live-event", onLiveEvent);
    return () => window.removeEventListener("carevoice:live-event", onLiveEvent);
  }, []);

  // Fetches comprehensive longitudinal record overview, allergies, and assessment reports for a selected patient.
  async function loadPatientDetails(patientId) {
    setSelectedPatientId(patientId);
    setOverviewLoading(true);
    try {
      const [overviewData, allergyData, reportsData, docsData] = await Promise.all([
        apiRequest(`/records/overview?patient_user_id=${patientId}`, token),
        apiRequest(`/records/allergies?patient_user_id=${patientId}`, token).catch(() => []),
        apiRequest(`/records/reports?patient_user_id=${patientId}`, token).catch(() => []),
        apiRequest(`/records/documents?patient_user_id=${patientId}`, token).catch(() => []),
      ]);
      setPatientOverview(overviewData);
      setActiveAllergies(allergyData || []);
      setPatientReports(Array.isArray(reportsData) ? reportsData : []);
      setPatientDocuments(Array.isArray(docsData) ? docsData : []);
      setNoteForm((prev) => ({ ...prev, patient_user_id: patientId }));
      setRxForm((prev) => ({ ...prev, patient_user_id: patientId }));
    } catch (err) {
      toast(`Could not load patient details: ${err.message}`, "error", { language });
    } finally {
      setOverviewLoading(false);
    }
  }

  // Requests AI synthesis of a preliminary SOAP clinical encounter note for clinician review.
  async function handleAIDraftNote() {
    if (!selectedPatientId) {
      toast("Please select a patient first.", "warning", { language });
      return;
    }
    setSavingNote(true);
    try {
      const draft = await apiRequest("/records/notes/ai-draft", token, {
        method: "POST",
        body: JSON.stringify({
          patient_user_id: Number(selectedPatientId),
          appointment_id: noteForm.appointment_id ? Number(noteForm.appointment_id) : null,
          symptoms_context: noteForm.chief_complaint || "Patient clinical evaluation",
          clinician_notes: clinicianShorthand.trim() || null,
        }),
      });
      setNoteForm({
        patient_user_id: selectedPatientId,
        appointment_id: noteForm.appointment_id,
        chief_complaint: draft.chief_complaint || "",
        history_of_present_illness: draft.history_of_present_illness || "",
        examination_findings: draft.examination_findings || "",
        assessment: draft.assessment || "",
        plan: draft.plan || "",
        follow_up_instructions: draft.follow_up_instructions || "",
        is_ai_draft: true,
      });
      setNoteDraftMeta({
        allergies: draft.allergies_considered || [],
        vitals: draft.vitals_included || [],
        previsitSource: draft.previsit_source || null,
      });
      const msg = "✨ AI SOAP draft generated (allergy-, vitals-, and pre-visit-aware). Kept as draft until you sign.";
      setNotice(msg);
      toast(msg, "info", { language });
    } catch (err) {
      toast(`AI Draft failed: ${err.message}`, "error", { language });
    } finally {
      setSavingNote(false);
    }
  }

  // Persists clinical encounter note as editable draft or signs and seals it permanently.
  async function handleSaveNote(finalize = false) {
    if (!selectedPatientId) return;
    setSavingNote(true);
    setNotice("");
    try {
      const created = await apiRequest("/records/notes", token, {
        method: "POST",
        body: JSON.stringify({
          patient_user_id: Number(selectedPatientId),
          appointment_id: noteForm.appointment_id ? Number(noteForm.appointment_id) : null,
          note_type: "consultation_note",
          chief_complaint: noteForm.chief_complaint,
          history_of_present_illness: noteForm.history_of_present_illness,
          examination_findings: noteForm.examination_findings,
          assessment: noteForm.assessment,
          plan: noteForm.plan,
          follow_up_instructions: noteForm.follow_up_instructions,
          is_ai_draft: noteForm.is_ai_draft,
        }),
      });

      if (finalize) {
        await apiRequest(`/records/notes/${created.id}/finalize`, token, { method: "POST" });
        const msg = "✅ Clinical note finalized and electronically signed.";
        setNotice(msg);
        toast(msg, "success", { language });
      } else {
        const msg = "💾 Clinical note saved as draft.";
        setNotice(msg);
        toast(msg, "success", { language });
      }
      loadPatientDetails(selectedPatientId);
    } catch (err) {
      toast(`Failed to save note: ${err.message}`, "error", { language });
    } finally {
      setSavingNote(false);
    }
  }

  // Generates draft prescription recommendations with automated allergy cross-reactivity checks.
  async function handleAIDraftPrescription() {
    if (!selectedPatientId) {
      toast("Please select a patient first.", "warning", { language });
      return;
    }
    setSavingRx(true);
    try {
      const draft = await apiRequest("/records/prescriptions/ai-draft", token, {
        method: "POST",
        body: JSON.stringify({
          patient_user_id: Number(selectedPatientId),
          diagnosis_hint: rxForm.diagnosis || "Symptomatic relief",
        }),
      });
      setRxForm((prev) => ({
        ...prev,
        diagnosis: draft.diagnosis || prev.diagnosis,
        notes: draft.notes || prev.notes,
        allergy_warnings: draft.allergy_warnings || [],
        items: draft.items || prev.items,
      }));
      if (draft.allergy_warnings?.length > 0) {
        toast(`⚠️ ALLERGY WARNING: ${draft.allergy_warnings.join(" · ")}`, "warning", { language });
      } else {
        toast("✨ AI prescription draft generated. Review medicine doses and allergy warnings.", "info", { language });
      }
      setNotice("✨ AI prescription draft generated. Review medicine doses and allergy warnings.");
    } catch (err) {
      toast(`AI Draft failed: ${err.message}`, "error", { language });
    } finally {
      setSavingRx(false);
    }
  }

  // Appends a new blank medication line item to the prescription builder table.
  function handleAddMedicineItem() {
    setRxForm((prev) => ({
      ...prev,
      items: [
        ...prev.items,
        {
          medication_name: "",
          strength: "",
          dosage_form: "tablet",
          route: "oral",
          frequency: "1-0-1",
          duration: "5 days",
          quantity: "10 tablets",
          instructions: "Take after meals",
        },
      ],
    }));
  }

  // Removes a medication line item at specified index from prescription builder.
  function handleRemoveMedicineItem(index) {
    setRxForm((prev) => ({
      ...prev,
      items: prev.items.filter((_, i) => i !== index),
    }));
  }

  // Updates an individual medication field value (dosage, frequency, duration) in draft prescription.
  function handleMedicineChange(index, field, value) {
    setRxForm((prev) => {
      const newItems = [...prev.items];
      newItems[index] = { ...newItems[index], [field]: value };
      return { ...prev, items: newItems };
    });
  }

  // Validates proposed medications against patient allergies, contraindications, and drug interactions.
  async function handleValidatePrescription() {
    if (!selectedPatientId) {
      toast("Please select a patient first.", "warning", { language });
      return;
    }
    const medNames = rxForm.items.map((it) => it.medication_name.trim()).filter(Boolean);
    if (medNames.length === 0) {
      toast("Please enter at least one medication name.", "warning", { language });
      return;
    }
    setValidatingRx(true);
    setRxValidation(null);
    try {
      const res = await apiRequest("/records/prescriptions/validate", token, {
        method: "POST",
        body: JSON.stringify({
          patient_user_id: Number(selectedPatientId),
          medications: medNames,
          conditions: activeAllergies.map((a) => a.allergen_or_condition),
          vitals: {},
        }),
      });
      setRxValidation(res);
      if (res.hard_blocks?.length > 0) {
        toast(`🚨 HARD CONTRAINDICATION DETECTED: ${res.hard_blocks.join(" · ")}`, "error", { language });
      } else {
        toast("Safety validation completed.", "success", { language });
      }
    } catch (err) {
      toast(`Safety validation failed: ${err.message}`, "error", { language });
    } finally {
      setValidatingRx(false);
    }
  }

  // Evaluates patient vital signs against evidence-based clinical protocols (NEWS2, Dengue, SNOOP).
  async function handleEvaluateVitals() {
    setEvaluatingVitals(true);
    setVitalsEvalResult(null);
    try {
      const payload = {
        spo2: vitalsData.spo2 ? parseFloat(vitalsData.spo2) : null,
        heart_rate: vitalsData.heart_rate ? parseInt(vitalsData.heart_rate, 10) : null,
        systolic_bp: vitalsData.systolic_bp ? parseInt(vitalsData.systolic_bp, 10) : null,
        diastolic_bp: vitalsData.diastolic_bp ? parseInt(vitalsData.diastolic_bp, 10) : null,
        blood_glucose: vitalsData.blood_glucose ? parseFloat(vitalsData.blood_glucose) : null,
        temperature: vitalsData.temperature ? parseFloat(vitalsData.temperature) : null,
        hematocrit: vitalsData.hematocrit ? parseFloat(vitalsData.hematocrit) : null,
        hematocrit_baseline: vitalsData.hematocrit_baseline ? parseFloat(vitalsData.hematocrit_baseline) : null,
        platelet_count: vitalsData.platelet_count ? parseInt(vitalsData.platelet_count, 10) : null,
        platelet_count_baseline: vitalsData.platelet_count_baseline ? parseInt(vitalsData.platelet_count_baseline, 10) : null,
        dengue_diagnosed: vitalsData.dengue_diagnosed,
        headache_present: vitalsData.headache_present,
        headache_onset_minutes: vitalsData.headache_onset_minutes ? parseFloat(vitalsData.headache_onset_minutes) : null,
        headache_snoop_criteria: vitalsData.headache_snoop_criteria,
        dehydration_signs: vitalsData.dehydration_signs,
        dehydration_present: vitalsData.dehydration_present,
      };
      const res = await apiRequest("/records/vitals/evaluate", token, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setVitalsEvalResult(res);
    } catch (err) {
      toast(`Protocol evaluation failed: ${err.message}`, "error", { language });
    } finally {
      setEvaluatingVitals(false);
    }
  }

  // Saves prescription as draft or signs and finalizes it with registered medical practitioner credentials.
  async function handleSavePrescription(finalize = false) {
    if (!selectedPatientId) return;
    setSavingRx(true);
    setNotice("");
    try {
      const validItems = rxForm.items.filter((it) => it.medication_name.trim());
      if (validItems.length === 0) {
        toast("Please add at least one medication.", "warning", { language });
        setSavingRx(false);
        return;
      }
      const created = await apiRequest("/records/prescriptions", token, {
        method: "POST",
        body: JSON.stringify({
          patient_user_id: Number(selectedPatientId),
          appointment_id: rxForm.appointment_id ? Number(rxForm.appointment_id) : null,
          diagnosis: rxForm.diagnosis,
          notes: rxForm.notes,
          items: validItems,
        }),
      });

      if (finalize) {
        await apiRequest(`/records/prescriptions/${created.id}/finalize`, token, { method: "POST" });
        setLastSignedRx({ id: created.id, prescription_number: created.prescription_number });
        const msg = `✅ Prescription ${created.prescription_number} finalized and signed.`;
        setNotice(msg);
        toast(msg, "success", { language });
      } else {
        const msg = `💾 Prescription draft ${created.prescription_number} saved.`;
        setNotice(msg);
        toast(msg, "success", { language });
      }
      loadPatientDetails(selectedPatientId);
    } catch (err) {
      toast(`Failed to save prescription: ${err.message}`, "error", { language });
    } finally {
      setSavingRx(false);
    }
  }

  // Marks an AI-generated assessment report as reviewed (or generates one from conversation then reviews).
  async function handleReviewReport(reportId, fallbackAssessment = null) {
    const busyKey = reportId || `conv-${fallbackAssessment?.id}`;
    setReviewingId(busyKey);
    try {
      let targetReportId = reportId;
      if (!targetReportId && fallbackAssessment) {
        const existingReports = await apiRequest(`/records/reports?patient_user_id=${fallbackAssessment.patient_user_id}`, token).catch(() => []);
        const match = (existingReports || []).find((r) => r.conversation_id === fallbackAssessment.id);
        if (match?.report_id) {
          targetReportId = match.report_id;
        } else {
          const generated = await apiRequest("/records/reports/generate", token, {
            method: "POST",
            body: JSON.stringify({
              patient_user_id: Number(fallbackAssessment.patient_user_id),
              conversation_id: Number(fallbackAssessment.id),
              report_type: "symptom_assessment",
            }),
          });
          targetReportId = generated.report_id;
        }
      }
      if (!targetReportId) throw new Error("Assessment report ID unavailable.");
      await apiRequest(`/records/reports/${targetReportId}/review`, token, { method: "POST" });
      const msg = isHindi ? "✅ AI आकलन डॉक्टर द्वारा समीक्षित चिह्नित किया गया।" : "✅ AI Assessment marked as reviewed by attending doctor.";
      setNotice(msg);
      toast(msg, "success", { language });
      if (selectedPatientId) loadPatientDetails(selectedPatientId);
      loadWorkspace();
    } catch (err) {
      toast(`Review failed: ${err.message}`, "error", { language });
    } finally {
      setReviewingId(null);
    }
  }

  // Streams authenticated binary documents (prescriptions, clinical notes, summaries) to client browser.
  async function downloadBinary(urlPath, filename) {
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
      toast(isHindi ? "दस्तावेज़ डाउनलोड हो गया।" : "Document downloaded.", "success", { language });
    } catch (err) {
      toast(isHindi ? `डाउनलोड विफल: ${err.message}` : `Download failed: ${err.message}`, "error", { language });
    }
  }

  return (
    <div className="doctor-workspace-container">
      <TopProgressBar active={loading || overviewLoading || savingNote || savingRx || validatingRx || evaluatingVitals} label={isHindi ? "डॉक्टर कार्यक्षेत्र लोड हो रहा है…" : "Updating clinician workspace…"} />
      <ScreenTitle
        eyebrow={isHindi ? "अधिकृत क्लिनिकल कार्यक्षेत्र" : "AUTHORIZED CLINICAL WORKSPACE"}
        title={isHindi ? "डॉक्टर कार्यक्षेत्र" : "Doctor Clinical Workspace"}
        description={
          workspace
            ? `${workspace.doctor_name} • ${workspace.specialty} • ${workspace.hospital_name || "CareVoice Network"}`
            : "Authorized encounter documentation, AI triage assessment review, and clinical prescribing."
        }
      />

      {error && <div className="cv-alert cv-alert-danger">{error}</div>}
      {notice && <div className="cv-alert cv-alert-success">{notice}</div>}

      {activeAllergies.length > 0 && (
        <div className="cv-sticky-allergy-banner" role="alert">
          <CareIcon name="shield" size={16} />
          <div>
            <strong>{isHindi ? "सक्रिय एलर्जी चेतावनी:" : "ACTIVE ALLERGY ALERT:"}</strong>{" "}
            {activeAllergies.map((a) => `${a.allergen_or_condition} (${a.severity})`).join(" · ")}
          </div>
        </div>
      )}

      {/* Navigation Sub-Tabs */}
      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem", borderBottom: "1px solid var(--border-color)", paddingBottom: "0.5rem", marginBottom: "0.875rem" }}>
        {[
          { id: "overview", label: isHindi ? "सिंहावलोकन" : "Clinician Overview", icon: "chart" },
          { id: "patients", label: isHindi ? "सौंपे गए मरीज" : "Assigned Patients", icon: "users", count: workspace?.assigned_patients?.length },
          { id: "scribe", label: isHindi ? "एम्बिएंट स्क्राइब" : "Ambient Scribe", icon: "mic" },
          { id: "notes", label: isHindi ? "क्लिनिकल नोट्स" : "Clinical Notes", icon: "pen" },
          { id: "protocols", label: isHindi ? "प्रोटोकॉल मॉनिटर" : "Protocol Monitor", icon: "zap" },
          { id: "prescribe", label: isHindi ? "पर्चा लेखक (Rx)" : "Prescription Builder", icon: "pill" },
          { id: "inbox", label: isHindi ? "AI आकलन इनबॉक्स" : "AI Assessment Inbox", icon: "inbox", count: workspace?.recent_ai_assessments?.length },
          { id: "history", label: isHindi ? "मरीज इतिहास" : "Patient Longitudinal History", icon: "clipboard" },
        ].map((tab) => (
          <button
            key={tab.id}
            className={`cv-btn ${activeTab === tab.id ? "cv-btn-primary" : "cv-btn-ghost"}`}
            style={{ display: "inline-flex", alignItems: "center", gap: "5px", borderRadius: "999px", fontSize: "0.78rem", padding: "0.32rem 0.65rem", whiteSpace: "nowrap", flexShrink: 0 }}
            onClick={() => setActiveTab(tab.id)}
          >
            <CareIcon name={tab.icon} size={14} />
            <span>{tab.label}{tab.count !== undefined ? ` (${tab.count})` : ""}</span>
          </button>
        ))}
      </div>

      {loading ? (
        <PageLoader label={isHindi ? "डॉक्टर कार्यक्षेत्र लोड हो रहा है…" : "Loading clinician workspace…"} metricCount={4} rowCount={3} />
      ) : (
        <>
          {/* TAB 0: CLINICIAN OVERVIEW DASHBOARD */}
          {activeTab === "overview" && (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
              {/* Executive Clinical Workload KPIs */}
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 180px), 1fr))", gap: "0.75rem" }}>
                <div className="cv-card" style={{ padding: "0.875rem 1rem", marginBottom: 0, borderLeft: "4px solid var(--cv-accent)" }}>
                  <div style={{ fontSize: "0.8rem", color: "var(--cv-text-muted)", textTransform: "uppercase", fontWeight: "700" }}>
                    {isHindi ? "आज के अपॉइंटमेंट" : "Today's Consultations"}
                  </div>
                  <div style={{ fontSize: "1.65rem", fontWeight: "800", color: "var(--cv-text-primary)", margin: "0.2rem 0" }}>
                    {workspace?.today_appointments?.length || 0}
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--cv-text-muted)" }}>
                    {isHindi ? "शेड्यूल किए गए मरीज" : "Scheduled on consultation roster"}
                  </div>
                </div>

                <div className="cv-card" style={{ padding: "0.875rem 1rem", marginBottom: 0, borderLeft: "4px solid var(--cv-success)" }}>
                  <div style={{ fontSize: "0.8rem", color: "var(--cv-text-muted)", textTransform: "uppercase", fontWeight: "700" }}>
                    {isHindi ? "सौंपे गए मरीज" : "Assigned Patients"}
                  </div>
                  <div style={{ fontSize: "1.65rem", fontWeight: "800", color: "var(--cv-text-primary)", margin: "0.2rem 0" }}>
                    {workspace?.assigned_patients?.length || 0}
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--cv-text-muted)" }}>
                    {isHindi ? "सक्रिय क्लिनिकल रिकॉर्ड" : "Active longitudinal patient records"}
                  </div>
                </div>

                <div className="cv-card" style={{ padding: "0.875rem 1rem", marginBottom: 0, borderLeft: "4px solid var(--cv-warning)" }}>
                  <div style={{ fontSize: "0.8rem", color: "var(--cv-text-muted)", textTransform: "uppercase", fontWeight: "700" }}>
                    {isHindi ? "AI आकलन इनबॉक्स" : "AI Triage Inbound"}
                  </div>
                  <div style={{ fontSize: "1.65rem", fontWeight: "800", color: "var(--cv-text-primary)", margin: "0.2rem 0" }}>
                    {workspace?.recent_ai_assessments?.length || 0}
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--cv-text-muted)" }}>
                    {isHindi ? "समीक्षा की प्रतीक्षा में" : "Pending clinician review & sign-off"}
                  </div>
                </div>

                <div className="cv-card" style={{ padding: "0.875rem 1rem", marginBottom: 0, borderLeft: "4px solid var(--cv-danger)" }}>
                  <div style={{ fontSize: "0.8rem", color: "var(--cv-text-muted)", textTransform: "uppercase", fontWeight: "700" }}>
                    {isHindi ? "एलर्जी / जोखिम अलर्ट" : "Allergy / High-Risk"}
                  </div>
                  <div style={{ fontSize: "1.65rem", fontWeight: "800", color: "var(--cv-text-primary)", margin: "0.2rem 0" }}>
                    {workspace?.assigned_patients?.filter((p) => p.active_allergies_count > 0).length || 0}
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--cv-text-muted)" }}>
                    {isHindi ? "सावधानी की आवश्यकता" : "Patients with documented allergies"}
                  </div>
                </div>
              </div>

              {/* Paid-Booking Acceptance Queue + Cross-Hospital Longitudinal Pre-Visit Brief */}
              <DoctorPreVisitBriefPanel
                token={token}
                patientUserId={selectedPatientId}
                language={language}
                onAppointmentsChanged={loadWorkspace}
              />

              {/* Today's Consultation Schedule & Intake Queue */}
              <div className="cv-card" style={{ padding: "1rem 1.125rem", marginBottom: 0 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.75rem", flexWrap: "wrap", gap: "0.75rem" }}>
                  <div style={{ flex: "1 1 320px", minWidth: 0 }}>
                    <h3 style={{ margin: 0, fontSize: "1.2rem", display: "inline-flex", alignItems: "center", gap: "8px" }}>
                      <CareIcon name="calendar" size={18} />
                      <span>{isHindi ? "आज की परामर्श अनुसूची" : "Today's Consultation Schedule & Intake Queue"}</span>
                    </h3>
                    <p style={{ margin: "0.3rem 0 0 0", fontSize: "0.88rem", color: "var(--cv-text-muted)" }}>
                      {isHindi
                        ? "वास्तविक समय परामर्श कतार — एम्बिएंट स्क्राइब, क्लिनिकल नोट्स, और पर्चा लेखन 1-क्लिक में शुरू करें।"
                        : "Actionable consultation roster with direct 1-click clinical tools for documentation, ambient scribe, and prescribing."}
                    </p>
                  </div>
                  <button
                    type="button"
                    className="cv-btn cv-btn-sm cv-btn-primary"
                    onClick={() => setActiveTab("scribe")}
                  >
                    <CareIcon name="mic" size={14} /> {isHindi ? "एम्बिएंट स्क्राइब खोलें" : "Launch Ambient Scribe"}
                  </button>
                </div>

                {!workspace?.today_appointments || workspace.today_appointments.length === 0 ? (
                  <div style={{ padding: "2rem 1rem", textAlign: "center", background: "var(--cv-surface-soft)", borderRadius: "10px", border: "1px dashed var(--cv-border-soft)" }}>
                    <div style={{ marginBottom: "0.5rem", color: "var(--cv-text-muted)", display: "flex", justifyContent: "center" }}><CareIcon name="clipboard" size={28} /></div>
                    <h4 style={{ margin: "0 0 0.4rem 0" }}>{isHindi ? "आज कोई अपॉइंटमेंट निर्धारित नहीं है" : "No Consultations Scheduled for Today"}</h4>
                    <p style={{ fontSize: "0.88rem", color: "var(--cv-text-muted)", margin: "0 0 1rem 0" }}>
                      {isHindi
                        ? `आपके पास ${workspace?.assigned_patients?.length || 0} सौंपे गए मरीज हैं। आप नीचे दी गई सूची से किसी भी मरीज के रिकॉर्ड देख सकते हैं या एम्बिएंट स्क्राइब शुरू कर सकते हैं।`
                        : `You have ${workspace?.assigned_patients?.length || 0} assigned patients on record. Select an assigned patient below to review longitudinal history, author encounter notes, or formulate prescriptions.`}
                    </p>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "0.6rem", justifyContent: "center" }}>
                      <button type="button" className="cv-btn cv-btn-sm cv-btn-secondary" onClick={() => setActiveTab("patients")}>
                        <CareIcon name="users" size={14} /> {isHindi ? "सौंपे गए मरीज देखें" : "View Assigned Patients"}
                      </button>
                      <button type="button" className="cv-btn cv-btn-sm cv-btn-outline" onClick={() => setActiveTab("protocols")}>
                        <CareIcon name="zap" size={14} /> {isHindi ? "प्रोटोकॉल मॉनिटर" : "Clinical Protocol Monitor"}
                      </button>
                    </div>
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
                    {workspace.today_appointments.map((appt) => {
                      const apptId = appt.id || appt.appointment_id;
                      const patientSummary = (workspace.assigned_patients || []).find((p) => p.patient_user_id === appt.patient_user_id);
                      return (
                      <div
                        key={apptId}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          padding: "0.75rem 0.9rem",
                          borderRadius: "8px",
                          border: "1px solid var(--cv-border-soft)",
                          background: "var(--cv-surface)",
                          flexWrap: "wrap",
                          gap: "1rem",
                        }}
                      >
                        <div style={{ display: "flex", alignItems: "center", gap: "1rem" }}>
                          <div style={{ textAlign: "center", minWidth: "70px", padding: "0.4rem 0.6rem", background: "var(--cv-accent-soft)", borderRadius: "6px" }}>
                            <div style={{ fontSize: "1.1rem", fontWeight: "800", color: "var(--cv-accent-strong)" }}>
                              {appt.appointment_time || appt.scheduled_for
                                ? new Intl.DateTimeFormat(isHindi ? "hi-IN" : "en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" }).format(new Date(appt.appointment_time || appt.scheduled_for))
                                : (isHindi ? "आज" : "TODAY")}
                            </div>
                            <small style={{ fontSize: "0.7rem", color: "var(--cv-accent-strong)", fontWeight: "600", textTransform: "uppercase" }}>
                              {appt.is_virtual ? (isHindi ? "ऑनलाइन" : "Virtual") : (isHindi ? "क्लिनिक" : "Clinic")}
                            </small>
                          </div>
                          <div>
                            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                              <h4 style={{ margin: 0, fontSize: "1.05rem" }}>{appt.patient_name}</h4>
                              <span style={{ fontSize: "0.78rem", color: "var(--cv-text-muted)" }}>
                                ({isHindi ? `रोगी #${appt.patient_user_id}` : `Patient #${appt.patient_user_id}`})
                              </span>
                              <span className={`cv-badge ${appt.status === "confirmed" ? "cv-badge-signed-pill" : "cv-badge-routine"}`}>
                                {appt.status}
                              </span>
                              {patientSummary?.flagged_vitals_count > 0 && (
                                <span className="cv-badge cv-badge-danger">
                                  <CareIcon name="alert" size={12} />{" "}
                                  {isHindi ? "फ़्लैग्ड वियरेबल वाइटल्स" : "Flagged Wearable Vitals"} ({patientSummary.flagged_vitals_count})
                                </span>
                              )}
                            </div>
                            <div style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)", marginTop: "0.2rem" }}>
                              <b>{isHindi ? "मुख्य शिकायत:" : "Chief Complaint:"}</b> {appt.reason || (isHindi ? "सामान्य चिकित्सा परामर्श" : "General Medical Consultation")}
                              {appt.notes && <span> • <i>{isHindi ? "नोट्स:" : "Notes:"} {appt.notes}</i></span>}
                            </div>
                          </div>
                        </div>

                        {/* 1-Click Action Bar */}
                        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                          <button
                            className="cv-btn cv-btn-xs cv-btn-primary"
                            onClick={() => {
                              setSelectedPatientId(appt.patient_user_id);
                              setNoteForm((prev) => ({
                                ...prev,
                                patient_user_id: appt.patient_user_id,
                                appointment_id: apptId,
                                chief_complaint: appt.reason || prev.chief_complaint,
                              }));
                              setRxForm((prev) => ({
                                ...prev,
                                patient_user_id: appt.patient_user_id,
                                appointment_id: apptId,
                              }));
                              setActiveTab("scribe");
                            }}
                            title="Start ambient consultation scribe for this patient visit"
                          >
                            <CareIcon name="mic" size={13} /> Ambient Scribe
                          </button>

                          <button
                            className="cv-btn cv-btn-xs cv-btn-secondary"
                            onClick={() => {
                              loadPatientDetails(appt.patient_user_id);
                              setNoteForm((prev) => ({
                                ...prev,
                                patient_user_id: appt.patient_user_id,
                                appointment_id: apptId,
                                chief_complaint: appt.reason || prev.chief_complaint,
                              }));
                              setActiveTab("notes");
                            }}
                            title="Author SOAP consultation note"
                          >
                            <CareIcon name="pen" size={13} /> SOAP Note
                          </button>

                          <button
                            className="cv-btn cv-btn-xs cv-btn-outline"
                            onClick={() => {
                              loadPatientDetails(appt.patient_user_id);
                              setRxForm((prev) => ({
                                ...prev,
                                patient_user_id: appt.patient_user_id,
                                appointment_id: apptId,
                              }));
                              setActiveTab("prescribe");
                            }}
                            title="Formulate and sign prescription"
                          >
                            ℞ Prescribe
                          </button>

                          {["scheduled", "confirmed"].includes(appt.status) && (
                            <button
                              type="button"
                              className="cv-btn cv-btn-xs cv-btn-secondary"
                              disabled={completingApptId === apptId}
                              onClick={() => handleCompleteAppointment(apptId)}
                            >
                              {completingApptId === apptId ? <InlineSpinner size={12} /> : <CareIcon name="check" size={13} />}
                              <span>{isHindi ? "पूर्ण चिह्नित करें" : "Mark Completed"}</span>
                            </button>
                          )}

                          {appt.status === "completed" && (
                            <button
                              type="button"
                              className="cv-btn cv-btn-xs cv-btn-outline"
                              onClick={() => setFollowupTarget(appt)}
                            >
                              <CareIcon name="bell" size={13} />
                              <span>{isHindi ? "फ़ॉलो-अप चेक-इन भेजें" : "Send Follow-Up Check-In"}</span>
                            </button>
                          )}

                          <button
                            className="cv-btn cv-btn-xs cv-btn-ghost"
                            onClick={() => {
                              loadPatientDetails(appt.patient_user_id);
                              setActiveTab("history");
                            }}
                            title="View longitudinal clinical history"
                          >
                            <CareIcon name="clipboard" size={13} /> History
                          </button>
                        </div>
                      </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Recent Pre-Consultation AI Triage Assessments Preview */}
              {workspace?.recent_ai_assessments?.length > 0 && (
                <div className="cv-card" style={{ padding: "1.5rem" }}>
                  <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "0.6rem", marginBottom: "1rem" }}>
                    <h3 style={{ margin: 0, fontSize: "1.15rem", display: "inline-flex", alignItems: "center", gap: "8px" }}>
                      <CareIcon name="inbox" size={18} />
                      <span>{isHindi ? "हालिया AI आकलन (समीक्षा हेतु)" : "Pending Pre-Consultation AI Triage Intake"}</span>
                    </h3>
                    <button type="button" className="cv-btn cv-btn-xs cv-btn-outline" onClick={() => setActiveTab("inbox")}>
                      {isHindi ? "सभी देखें" : "View All Inbox"} ({workspace.recent_ai_assessments.length}) →
                    </button>
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 300px), 1fr))", gap: "1rem" }}>
                    {workspace.recent_ai_assessments.slice(0, 3).map((a) => {
                      const badge = getUrgencyBadgeConfig(a.urgency_level);
                      return (
                        <div
                          key={a.id}
                          style={{
                            padding: "1rem",
                            borderRadius: "8px",
                            border: "1px solid var(--cv-border-soft)",
                            background: "var(--cv-surface)",
                            display: "flex",
                            flexDirection: "column",
                            justifyContent: "space-between",
                          }}
                        >
                          <div>
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "6px" }}>
                              <span style={{ fontSize: "0.8rem", color: "var(--cv-text-muted)" }}>
                                {isHindi ? "रोगी:" : "Patient:"} <b>{a.patient_name}</b>
                              </span>
                              <span className={`cv-badge ${badge.className}`} style={{ fontSize: "0.75rem", padding: "2px 8px" }}>
                                {badge.icon} {badge.label}
                              </span>
                            </div>
                            <h4 style={{ margin: "0.4rem 0 0.3rem 0", fontSize: "0.98rem" }}>{a.title}</h4>
                            <p style={{ margin: "0 0 0.8rem 0", fontSize: "0.85rem", color: "var(--cv-text-muted)", display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
                              {a.summary}
                            </p>
                          </div>
                          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderTop: "1px solid var(--cv-border-soft)", paddingTop: "0.6rem" }}>
                            <span style={{ fontSize: "0.75rem", color: "var(--cv-text-muted)" }}>
                              {new Intl.DateTimeFormat(isHindi ? "hi-IN" : "en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" }).format(new Date(a.created_at))}
                            </span>
                            <button
                              type="button"
                              className="cv-btn cv-btn-xs cv-btn-primary"
                              onClick={() => {
                                loadPatientDetails(a.patient_user_id);
                                setNoteForm((prev) => ({
                                  ...prev,
                                  patient_user_id: a.patient_user_id,
                                  chief_complaint: a.title,
                                  history_of_present_illness: `Patient pre-consultation AI triage intake: ${a.summary}`,
                                }));
                                setActiveTab("notes");
                              }}
                            >
                              <CareIcon name="pen" size={13} /> {isHindi ? "नोट बनाएँ" : "Create Note"}
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* TAB 1: ASSIGNED PATIENTS */}
          {activeTab === "patients" && (
            <div>
              {overdueReminders.overdue_count > 0 && (
                <div style={{ marginBottom: "0.75rem" }}>
                  <span className="cv-badge cv-badge-danger">
                    <CareIcon name="alert" size={12} />{" "}
                    {isHindi ? `अतिदेय फ़ॉलो-अप: ${overdueReminders.overdue_count}` : `Overdue Follow-Ups: ${overdueReminders.overdue_count}`}
                  </span>
                </div>
              )}
              {workspace?.assigned_patients?.length === 0 ? (
                <EmptyState
                  icon="👥"
                  title="No Assigned Patients"
                  description="Patients with scheduled or past appointments with you will appear in your authorized workspace."
                />
              ) : (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 300px), 1fr))", gap: "1rem" }}>
                  {workspace?.assigned_patients?.map((p) => (
                    <div key={p.patient_user_id} className="cv-card" style={{ padding: "1.2rem", borderTop: "4px solid var(--cv-accent)" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
                        <div>
                          <h4 style={{ margin: "0 0 0.2rem 0", fontSize: "1.1rem" }}>{p.patient_name}</h4>
                          <span style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>{p.email}</span>
                        </div>
                        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: "0.35rem" }}>
                          {p.flagged_vitals_count > 0 && (
                            <span className="cv-badge cv-badge-danger" title="Patient has flagged wearable vitals in the past 30 days">
                              <CareIcon name="alert" size={12} />{" "}
                              {isHindi ? "फ़्लैग्ड वियरेबल वाइटल्स" : "Flagged Wearable Vitals"} ({p.flagged_vitals_count})
                            </span>
                          )}
                          {p.active_allergies_count > 0 && (
                            <span className="cv-badge cv-badge-urgent" title="Patient has recorded allergies">
                              <CareIcon name="alert" size={12} /> {p.active_allergies_count} {isHindi ? "एलर्जी" : "Allergies"}
                            </span>
                          )}
                        </div>
                      </div>

                      <div style={{ margin: "0.8rem 0", fontSize: "0.85rem", display: "grid", gap: "0.3rem" }}>
                        <div>
                          <b>Next Appointment:</b>{" "}
                          {p.next_appointment ? new Date(p.next_appointment).toLocaleDateString() : "None scheduled"}
                        </div>
                        <div>
                          <b>AI Triage Assessments:</b> {p.pending_ai_assessments_count}
                        </div>
                        <div>
                          <b>Total Prescriptions:</b> {p.total_prescriptions_count}
                        </div>
                      </div>

                      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginTop: "1rem" }}>
                        <button
                          className="cv-btn cv-btn-xs cv-btn-primary"
                          onClick={() => {
                            loadPatientDetails(p.patient_user_id);
                            setActiveTab("notes");
                          }}
                        >
                          <CareIcon name="pen" size={13} /> Write Note
                        </button>
                        <button
                          className="cv-btn cv-btn-xs cv-btn-secondary"
                          onClick={() => {
                            loadPatientDetails(p.patient_user_id);
                            setActiveTab("prescribe");
                          }}
                        >
                          ℞ Prescribe
                        </button>
                        <button
                          className="cv-btn cv-btn-xs cv-btn-outline"
                          onClick={() => {
                            loadPatientDetails(p.patient_user_id);
                            setActiveTab("history");
                          }}
                        >
                          <CareIcon name="clipboard" size={13} /> History
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 2: AMBIENT CLINICAL SCRIBE */}
          {activeTab === "scribe" && (
            <div>
              <AmbientScribe
                token={token}
                user={user}
                language={language}
                assignedPatients={workspace?.assigned_patients || []}
                onNoteFinalized={() => {
                  if (selectedPatientId) loadPatientDetails(selectedPatientId);
                }}
              />
            </div>
          )}

          {/* TAB 3: CLINICAL NOTES */}
          {activeTab === "notes" && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 290px), 1fr))", gap: "1.5rem", alignItems: "start" }}>
              {/* Left Column: Patient selector and recent notes */}
              <div>
                <h4 style={{ margin: "0 0 0.8rem 0" }}>1. Select Patient</h4>
                <select
                  className="cv-select"
                  style={{ width: "100%", marginBottom: "1rem" }}
                  value={selectedPatientId || ""}
                  onChange={(e) => loadPatientDetails(Number(e.target.value))}
                >
                  <option value="">-- Choose Assigned Patient --</option>
                  {workspace?.assigned_patients?.map((p) => (
                    <option key={p.patient_user_id} value={p.patient_user_id}>
                      {p.patient_name} ({p.email})
                    </option>
                  ))}
                </select>

                {overviewLoading && <SkeletonLoader lines={3} label="Loading patient records…" compact />}

                {patientOverview && (
                  <div className="cv-card" style={{ padding: "1rem", fontSize: "0.88rem" }}>
                    <b>Patient:</b> {patientOverview.full_name} ({patientOverview.gender || "N/A"}, Age: {patientOverview.age || "N/A"})
                    {patientOverview.allergies?.length > 0 && (
                      <div style={{ marginTop: "0.4rem", color: "var(--cv-danger-text)" }}>
                        <b>⚠️ Allergies:</b> {patientOverview.allergies.map((a) => a.allergen_or_condition).join(", ")}
                      </div>
                    )}
                    <h5 style={{ margin: "0.8rem 0 0.4rem 0" }}>Recent Clinical Notes ({patientOverview.recent_notes?.length || 0}):</h5>
                    {patientOverview.recent_notes?.map((n) => (
                      <div key={n.id} style={{ padding: "0.4rem 0", borderBottom: "1px solid var(--cv-border-soft)" }}>
                        <span style={{ fontSize: "0.75rem", color: "var(--cv-text-muted)" }}>{new Date(n.created_at).toLocaleDateString()}</span>
                        <div><b>{n.chief_complaint}</b> ({n.status})</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Right Column: Note Editor Form */}
              <div className="cv-card" style={{ padding: "1rem" }}>
                <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", marginBottom: "0.75rem" }}>
                  <h3 style={{ margin: 0, fontSize: "1.15rem" }}>Author Encounter Note</h3>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
                    <button
                      type="button"
                      className="cv-btn cv-btn-sm cv-btn-secondary"
                      onClick={() => setActiveTab("scribe")}
                      style={{ fontSize: "0.85rem" }}
                    >
                      <CareIcon name="mic" size={14} /> Open Ambient Scribe
                    </button>
                    <button
                      type="button"
                      className="cv-btn cv-btn-sm cv-btn-outline"
                      onClick={handleAIDraftNote}
                      disabled={savingNote || !selectedPatientId}
                    >
                      <CareIcon name="sparkles" size={14} /> AI Draft Note from Context
                    </button>
                  </div>
                </div>

                {noteForm.is_ai_draft && (
                  <div className="cv-alert cv-alert-warning" style={{ fontSize: "0.85rem", marginBottom: "1rem" }}>
                    <span className="cv-badge cv-badge-draft-pill" style={{ marginRight: "0.5rem" }}>
                      {isHindi ? "AI ड्राफ़्ट — चिकित्सक समीक्षा आवश्यक" : "AI Draft — Clinician Review Required"}
                    </span>
                    {isHindi ? "हस्ताक्षर करने से पहले सभी क्लिनिकल विवरण सत्यापित करें।" : "Review and verify all clinical observations before electronically signing."}
                    {noteDraftMeta && (
                      <div style={{ marginTop: "6px", fontSize: "0.8rem" }}>
                        {noteDraftMeta.previsitSource ? `Pre-visit: ${noteDraftMeta.previsitSource} · ` : ""}
                        Vitals: {noteDraftMeta.vitals?.length ? noteDraftMeta.vitals.join(", ") : "None on file"} ·{" "}
                        Allergies checked: {noteDraftMeta.allergies?.length ? noteDraftMeta.allergies.join(", ") : "None recorded"}
                      </div>
                    )}
                  </div>
                )}

                <div className="cv-clinician-dictation-box" style={{ marginBottom: "1rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", flexWrap: "wrap", marginBottom: "6px" }}>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold", margin: 0 }}>
                      <span style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}><CareIcon name="mic" size={14} /> {isHindi ? "डॉक्टर वॉइस डिक्टेशन / संक्षिप्त नोट्स" : "Voice Dictation / Shorthand Findings (feeds AI SOAP Draft)"}</span>
                    </label>
                    <button
                      type="button"
                      className="cv-btn cv-btn-sm cv-btn-secondary"
                      onClick={() => {
                        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
                        if (!SR) {
                          toast("Browser voice dictation is unavailable; please type shorthand findings.", "warning", { language });
                          return;
                        }
                        if (dictatingSoap) return;
                        const rec = new SR();
                        rec.lang = isHindi ? "hi-IN" : "en-IN";
                        rec.interimResults = false;
                        rec.onresult = (ev) => {
                          const txt = ev.results?.[0]?.[0]?.transcript || "";
                          if (txt) setClinicianShorthand((prev) => (prev ? `${prev} ${txt}` : txt));
                        };
                        rec.onend = () => setDictatingSoap(false);
                        rec.onerror = () => setDictatingSoap(false);
                        setDictatingSoap(true);
                        try {
                          rec.start();
                        } catch {
                          setDictatingSoap(false);
                        }
                      }}
                    >
                      {dictatingSoap ? "Listening…" : (isHindi ? "बोलकर लिखें" : "Dictate Findings")}
                    </button>
                  </div>
                  <textarea
                    className="cv-input"
                    rows={2}
                    placeholder={isHindi ? "उदा. BP 126/82, SpO2 98%, गले में हल्की सूजन, कोई सांस की तकलीफ नहीं…" : "e.g., BP 126/82, SpO2 98%, mild throat erythema, clear chest bilaterally…"}
                    value={clinicianShorthand}
                    onChange={(e) => setClinicianShorthand(e.target.value)}
                  />
                </div>

                <div style={{ display: "grid", gap: "0.8rem" }}>
                  <div>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>Chief Complaint *</label>
                    <input
                      className="cv-input"
                      type="text"
                      placeholder="e.g., Persistent productive cough, 3 days"
                      value={noteForm.chief_complaint}
                      onChange={(e) => setNoteForm({ ...noteForm, chief_complaint: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>History of Present Illness (HPI)</label>
                    <textarea
                      className="cv-input"
                      rows={3}
                      placeholder="Onset, duration, severity, fever, relieving/aggravating factors..."
                      value={noteForm.history_of_present_illness}
                      onChange={(e) => setNoteForm({ ...noteForm, history_of_present_illness: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>Physical Examination Findings</label>
                    <textarea
                      className="cv-input"
                      rows={2}
                      placeholder="Vitals: BP, Pulse, Temp, Chest auscultation, throat examination..."
                      value={noteForm.examination_findings}
                      onChange={(e) => setNoteForm({ ...noteForm, examination_findings: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>Clinical Assessment / Impression *</label>
                    <input
                      className="cv-input"
                      type="text"
                      placeholder="e.g., Acute Upper Respiratory Tract Infection (URTI)"
                      value={noteForm.assessment}
                      onChange={(e) => setNoteForm({ ...noteForm, assessment: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>Management Plan</label>
                    <textarea
                      className="cv-input"
                      rows={2}
                      placeholder="Therapeutic plan, investigations ordered, lifestyle advice..."
                      value={noteForm.plan}
                      onChange={(e) => setNoteForm({ ...noteForm, plan: e.target.value })}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>Follow-up Instructions & Red Flags</label>
                    <input
                      className="cv-input"
                      type="text"
                      placeholder="e.g., Return in 3 days; seek immediate care if breathing difficulty occurs."
                      value={noteForm.follow_up_instructions}
                      onChange={(e) => setNoteForm({ ...noteForm, follow_up_instructions: e.target.value })}
                    />
                  </div>
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.8rem", marginTop: "1.2rem" }}>
                  <button
                    className="cv-btn cv-btn-secondary"
                    onClick={() => handleSaveNote(false)}
                    disabled={savingNote || !noteForm.chief_complaint}
                  >
                    💾 Save as Draft
                  </button>
                  <button
                    className="cv-btn cv-btn-primary"
                    onClick={() => setSignConfirmTarget({ type: "note" })}
                    disabled={savingNote || !noteForm.chief_complaint}
                  >
                    {savingNote && <InlineSpinner />}
                    <CareIcon name="pen" size={14} /> Finalize & Electronically Sign Note
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* TAB: PROTOCOL MONITOR */}
          {activeTab === "protocols" && (
            <div className="cv-card" style={{ padding: "1.5rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1.2rem", flexWrap: "wrap", gap: "10px" }}>
                <div>
                  <h3 style={{ margin: 0, fontSize: "1.2rem", display: "inline-flex", alignItems: "center", gap: "8px" }}><CareIcon name="zap" size={18} /> Clinical Protocol Monitor & Safety Boundaries</h3>
                  <p style={{ margin: "4px 0 0", fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
                    Automated clinical triage rule validation against WHO COVID-19 Awake Proning Guidelines, Dengue Plasma Leakage, Hypoglycemia Rule of 15, SNOOP Headache, and WHO ORS.
                  </p>
                </div>
              </div>

              {/* Protocol Evaluator Form */}
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 200px), 1fr))", gap: "1rem" }}>
                <div>
                  <label className="cv-label">SpO2 (%)</label>
                  <input
                    type="number"
                    className="cv-input"
                    placeholder="e.g. 92"
                    value={vitalsData.spo2}
                    onChange={(e) => setVitalsData({ ...vitalsData, spo2: e.target.value })}
                  />
                  <small style={{ color: "var(--cv-text-muted)" }}>WHO Proning Cutoff &lt; 94%</small>
                </div>

                <div>
                  <label className="cv-label">Heart Rate (BPM)</label>
                  <input
                    type="number"
                    className="cv-input"
                    placeholder="e.g. 84"
                    value={vitalsData.heart_rate}
                    onChange={(e) => setVitalsData({ ...vitalsData, heart_rate: e.target.value })}
                  />
                </div>

                <div>
                  <label className="cv-label">Blood Glucose (mg/dL)</label>
                  <input
                    type="number"
                    className="cv-input"
                    placeholder="e.g. 62"
                    value={vitalsData.blood_glucose}
                    onChange={(e) => setVitalsData({ ...vitalsData, blood_glucose: e.target.value })}
                  />
                  <small style={{ color: "var(--cv-text-muted)" }}>Hypoglycemia &lt; 70 (Rule of 15)</small>
                </div>

                <div>
                  <label className="cv-label">Systolic / Diastolic BP (mmHg)</label>
                  <div style={{ display: "flex", gap: "6px" }}>
                    <input
                      type="number"
                      className="cv-input"
                      placeholder="Sys"
                      value={vitalsData.systolic_bp}
                      onChange={(e) => setVitalsData({ ...vitalsData, systolic_bp: e.target.value })}
                    />
                    <input
                      type="number"
                      className="cv-input"
                      placeholder="Dia"
                      value={vitalsData.diastolic_bp}
                      onChange={(e) => setVitalsData({ ...vitalsData, diastolic_bp: e.target.value })}
                    />
                  </div>
                </div>

                <div>
                  <label className="cv-label">Hematocrit (Current / Baseline %)</label>
                  <div style={{ display: "flex", gap: "6px" }}>
                    <input
                      type="number"
                      className="cv-input"
                      placeholder="Current"
                      value={vitalsData.hematocrit}
                      onChange={(e) => setVitalsData({ ...vitalsData, hematocrit: e.target.value })}
                    />
                    <input
                      type="number"
                      className="cv-input"
                      placeholder="Baseline"
                      value={vitalsData.hematocrit_baseline}
                      onChange={(e) => setVitalsData({ ...vitalsData, hematocrit_baseline: e.target.value })}
                    />
                  </div>
                  <small style={{ color: "var(--cv-text-muted)" }}>Dengue plasma leakage rise &ge; 5%</small>
                </div>

                <div>
                  <label className="cv-label">Platelet Count (Current / Baseline)</label>
                  <div style={{ display: "flex", gap: "6px" }}>
                    <input
                      type="number"
                      className="cv-input"
                      placeholder="Current"
                      value={vitalsData.platelet_count}
                      onChange={(e) => setVitalsData({ ...vitalsData, platelet_count: e.target.value })}
                    />
                    <input
                      type="number"
                      className="cv-input"
                      placeholder="Baseline"
                      value={vitalsData.platelet_count_baseline}
                      onChange={(e) => setVitalsData({ ...vitalsData, platelet_count_baseline: e.target.value })}
                    />
                  </div>
                  <small style={{ color: "var(--cv-text-muted)" }}>Dengue drop &ge; 50%</small>
                </div>
              </div>

              {/* Checkboxes for clinical red-flags */}
              <div style={{ display: "flex", gap: "1.5rem", flexWrap: "wrap", marginTop: "1rem" }}>
                <label className="cv-checkbox-row">
                  <input
                    type="checkbox"
                    checked={vitalsData.dengue_diagnosed}
                    onChange={(e) => setVitalsData({ ...vitalsData, dengue_diagnosed: e.target.checked })}
                  />
                  <span>Dengue Diagnosed / Suspected</span>
                </label>

                <label className="cv-checkbox-row">
                  <input
                    type="checkbox"
                    checked={vitalsData.headache_present}
                    onChange={(e) => setVitalsData({ ...vitalsData, headache_present: e.target.checked })}
                  />
                  <span>Headache Present (Thunderclap &lt; 1 min peak)</span>
                </label>

                <label className="cv-checkbox-row">
                  <input
                    type="checkbox"
                    checked={vitalsData.dehydration_present}
                    onChange={(e) => setVitalsData({ ...vitalsData, dehydration_present: e.target.checked })}
                  />
                  <span>Dehydration Signs (Lethargy, skin tenting)</span>
                </label>
              </div>

              <div style={{ marginTop: "1.2rem", display: "flex", gap: "10px" }}>
                <button
                  type="button"
                  className="cv-btn cv-btn-primary"
                  onClick={handleEvaluateVitals}
                  disabled={evaluatingVitals}
                >
                  {evaluatingVitals ? "Evaluating..." : "Run Vitals Protocol Evaluation"}
                </button>
              </div>

              {/* Protocol Evaluation Results Display */}
              {vitalsEvalResult && (
                <div style={{ marginTop: "1.5rem" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "10px", marginBottom: "1rem" }}>
                    <span className={`cv-badge ${vitalsEvalResult.critical_alert ? "cv-badge-urgent" : "cv-badge-routine"}`}>
                      {vitalsEvalResult.critical_alert ? "🚨 Critical Protocol Alert" : "✓ Vitals Within Normal Boundaries"}
                    </span>
                    <span style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
                      Evaluated: {new Date(vitalsEvalResult.evaluated_at).toLocaleTimeString()}
                    </span>
                  </div>

                  {vitalsEvalResult.alerts?.length === 0 ? (
                    <div className="cv-alert cv-alert-success">
                      All clinical metrics are within safe protocol parameters. No emergency escalation required.
                    </div>
                  ) : (
                    <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
                      {vitalsEvalResult.alerts.map((al, idx) => (
                        <div
                          key={idx}
                          className={`cv-alert ${al.severity === "critical" ? "cv-alert-danger" : "cv-alert-warning"}`}
                          style={{ display: "block" }}
                        >
                          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                            <strong>{al.protocol}</strong>
                            <span className="cv-badge cv-badge-urgent">{al.severity.toUpperCase()}</span>
                          </div>
                          <div style={{ marginTop: "4px", fontSize: "0.9rem" }}>{al.alert_text}</div>
                          <div style={{ marginTop: "8px", padding: "8px 12px", background: "var(--cv-surface)", borderRadius: "6px" }}>
                            <strong>Mandated Action:</strong> {al.clinical_action}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* TAB 4: PRESCRIPTION BUILDER */}
          {activeTab === "prescribe" && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 290px), 1fr))", gap: "1.5rem", alignItems: "start" }}>
              {/* Left Column: Patient selector & Allergy Warning */}
              <div>
                <h4 style={{ margin: "0 0 0.8rem 0" }}>1. Select Patient</h4>
                <select
                  className="cv-select"
                  style={{ width: "100%", marginBottom: "1rem" }}
                  value={selectedPatientId || ""}
                  onChange={(e) => loadPatientDetails(Number(e.target.value))}
                >
                  <option value="">-- Choose Assigned Patient --</option>
                  {workspace?.assigned_patients?.map((p) => (
                    <option key={p.patient_user_id} value={p.patient_user_id}>
                      {p.patient_name} ({p.email})
                    </option>
                  ))}
                </select>

                {activeAllergies.length > 0 && (
                  <div className="cv-alert cv-alert-danger" style={{ marginBottom: "1rem" }}>
                    <b>⚠️ ACTIVE PATIENT ALLERGIES:</b>
                    <ul style={{ margin: "0.4rem 0 0 1.2rem", padding: 0 }}>
                      {activeAllergies.map((a) => (
                        <li key={a.id}>
                          <b>{a.allergen_or_condition}</b> ({a.severity}) {a.reaction ? `- ${a.reaction}` : ""}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {patientOverview?.recent_prescriptions?.length > 0 && (
                  <div className="cv-card" style={{ padding: "1rem" }}>
                    <h5 style={{ margin: "0 0 0.6rem 0" }}>Prior Prescriptions:</h5>
                    {patientOverview.recent_prescriptions.map((p) => (
                      <div key={p.id} style={{ fontSize: "0.85rem", marginBottom: "0.6rem", borderBottom: "1px solid var(--cv-border-soft)", paddingBottom: "0.4rem" }}>
                        <div><b>{p.prescription_number}</b> ({p.status})</div>
                        <div style={{ color: "var(--cv-text-muted)" }}>{p.diagnosis || "No diagnosis"}</div>
                        <button
                          className="cv-btn cv-btn-xs cv-btn-outline cv-btn-download"
                          style={{ marginTop: "0.3rem" }}
                          onClick={() => downloadBinary(`/records/prescriptions/${p.id}/pdf`, `rx-${p.prescription_number}.pdf`)}
                        >
                          📄 Download PDF
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Right Column: Rx Builder */}
              <div className="cv-card" style={{ padding: "1rem" }}>
                <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", marginBottom: "0.75rem" }}>
                  <h3 style={{ margin: 0, fontSize: "1.15rem" }}>Prescription Authoring (Rx)</h3>
                  <button
                    type="button"
                    className="cv-btn cv-btn-sm cv-btn-outline"
                    onClick={handleAIDraftPrescription}
                    disabled={savingRx || !selectedPatientId}
                  >
                    ✨ AI Draft with Allergy Check
                  </button>
                </div>

                <div style={{ display: "grid", gap: "0.8rem", marginBottom: "1rem" }}>
                  <div>
                    <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>Clinical Diagnosis / Indication *</label>
                    <input
                      className="cv-input"
                      type="text"
                      placeholder="e.g., Acute Bronchitis, Hypertension"
                      value={rxForm.diagnosis}
                      onChange={(e) => setRxForm({ ...rxForm, diagnosis: e.target.value })}
                    />
                  </div>
                </div>

                {rxForm.allergy_warnings?.length > 0 && (
                  <div className="cv-alert cv-alert-danger" style={{ marginBottom: "1rem" }}>
                    <b>🚨 ALLERGY CONFLICT WARNING:</b>
                    <ul style={{ margin: "0.4rem 0 0 1.2rem", padding: 0 }}>
                      {rxForm.allergy_warnings.map((w, idx) => (
                        <li key={idx}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Medicine Items */}
                <h4 style={{ margin: "1rem 0 0.5rem 0" }}>Medication Items:</h4>
                <div style={{ display: "grid", gap: "0.8rem" }}>
                  {rxForm.items.map((item, idx) => (
                    <div key={idx} style={{ padding: "0.8rem", background: "var(--bg-card)", border: "1px solid var(--border-color)", borderRadius: "8px" }}>
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 140px), 1fr))", gap: "0.5rem", marginBottom: "0.5rem" }}>
                        <div>
                          <label style={{ fontSize: "0.75rem" }}>Medicine Name *</label>
                          <input
                            className="cv-input"
                            placeholder="e.g., Paracetamol, Amoxicillin"
                            value={item.medication_name}
                            onChange={(e) => handleMedicineChange(idx, "medication_name", e.target.value)}
                          />
                        </div>
                        <div>
                          <label style={{ fontSize: "0.75rem" }}>Strength</label>
                          <input
                            className="cv-input"
                            placeholder="500 mg"
                            value={item.strength}
                            onChange={(e) => handleMedicineChange(idx, "strength", e.target.value)}
                          />
                        </div>
                        <div>
                          <label style={{ fontSize: "0.75rem" }}>Form</label>
                          <select
                            className="cv-select"
                            value={item.dosage_form}
                            onChange={(e) => handleMedicineChange(idx, "dosage_form", e.target.value)}
                          >
                            <option value="tablet">Tablet</option>
                            <option value="capsule">Capsule</option>
                            <option value="syrup">Syrup</option>
                            <option value="drops">Drops</option>
                            <option value="inhaler">Inhaler</option>
                            <option value="ointment">Ointment</option>
                          </select>
                        </div>
                        <div>
                          <label style={{ fontSize: "0.75rem" }}>Frequency</label>
                          <input
                            className="cv-input"
                            placeholder="1-0-1"
                            value={item.frequency}
                            onChange={(e) => handleMedicineChange(idx, "frequency", e.target.value)}
                          />
                          <div className="cv-preset-chips" role="group" aria-label={isHindi ? "खुराक आवृत्ति विकल्प" : "Dosage frequency presets"}>
                            {["1-0-1", "1-1-1", "0-0-1", "SOS"].map((preset) => (
                              <button
                                key={preset}
                                type="button"
                                className={`cv-preset-chip ${item.frequency === preset ? "active" : ""}`}
                                onClick={() => handleMedicineChange(idx, "frequency", preset)}
                              >
                                {preset}
                              </button>
                            ))}
                          </div>
                        </div>
                      </div>

                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 140px), 1fr))", gap: "0.5rem", alignItems: "flex-end" }}>
                        <div>
                          <label style={{ fontSize: "0.75rem" }}>Duration</label>
                          <input
                            className="cv-input"
                            placeholder="5 days"
                            value={item.duration}
                            onChange={(e) => handleMedicineChange(idx, "duration", e.target.value)}
                          />
                        </div>
                        <div>
                          <label style={{ fontSize: "0.75rem" }}>Quantity</label>
                          <input
                            className="cv-input"
                            placeholder="10 tabs"
                            value={item.quantity}
                            onChange={(e) => handleMedicineChange(idx, "quantity", e.target.value)}
                          />
                        </div>
                        <div>
                          <label style={{ fontSize: "0.75rem" }}>Patient Instructions</label>
                          <input
                            className="cv-input"
                            placeholder="After food with warm water"
                            value={item.instructions}
                            onChange={(e) => handleMedicineChange(idx, "instructions", e.target.value)}
                          />
                        </div>
                        {rxForm.items.length > 1 && (
                          <button
                            type="button"
                            className="cv-btn cv-btn-xs cv-btn-danger"
                            onClick={() => handleRemoveMedicineItem(idx)}
                          >
                            ✕ Remove
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>

                <button
                  type="button"
                  className="cv-btn cv-btn-xs cv-btn-outline"
                  style={{ marginTop: "0.8rem" }}
                  onClick={handleAddMedicineItem}
                >
                  + Add Medication
                </button>

                <div style={{ marginTop: "1rem" }}>
                  <label style={{ fontSize: "0.85rem", fontWeight: "bold" }}>General Advice & Clinical Notes</label>
                  <textarea
                    className="cv-input"
                    rows={2}
                    placeholder="Adequate hydration, warm fluids, review in 3 days..."
                    value={rxForm.notes}
                    onChange={(e) => setRxForm({ ...rxForm, notes: e.target.value })}
                  />
                </div>

                {/* Pre-Flight Prescription Safety Validation */}
                <div style={{ marginTop: "1.2rem", padding: "14px", background: "var(--cv-surface-soft)", borderRadius: "8px", border: "1px solid var(--cv-border)" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "8px", flexWrap: "wrap", gap: "8px" }}>
                    <span className="cv-inline-icon-label" style={{ fontSize: "0.9rem", fontWeight: "700" }}><CareIcon name="shield" size={15} /> Safety & Allergy Contraindication Check</span>
                    <button
                      type="button"
                      className="cv-btn cv-btn-xs cv-btn-secondary"
                      onClick={handleValidatePrescription}
                      disabled={validatingRx}
                    >
                      {validatingRx ? "Checking..." : "Verify Safety & Cross-Reactivity"}
                    </button>
                  </div>

                  {rxValidation && (
                    <div style={{ marginTop: "8px" }}>
                      {rxValidation.hard_blocks?.length > 0 && (
                        <div className="cv-alert cv-alert-danger" style={{ marginBottom: "8px" }}>
                          <strong className="cv-inline-icon-label"><CareIcon name="shield" size={14} /> HARD CONTRAINDICATION BLOCK:</strong>
                          <ul style={{ margin: "4px 0", paddingLeft: "20px" }}>
                            {rxValidation.hard_blocks.map((b, i) => <li key={i}>{b}</li>)}
                          </ul>
                        </div>
                      )}
                      {rxValidation.warnings?.length > 0 && (
                        <div className="cv-alert cv-alert-warning" style={{ marginBottom: "8px" }}>
                          <strong className="cv-inline-icon-label"><CareIcon name="alert" size={14} /> Cross-Reactivity & Interaction Warnings:</strong>
                          <ul style={{ margin: "4px 0", paddingLeft: "20px" }}>
                            {rxValidation.warnings.map((w, i) => <li key={i}>{w}</li>)}
                          </ul>
                        </div>
                      )}
                      {rxValidation.duplicate_classes?.length > 0 && (
                        <div className="cv-alert cv-alert-warning" style={{ marginBottom: "8px" }}>
                          <strong className="cv-inline-icon-label"><CareIcon name="alert" size={14} /> Duplicate Medication Classes:</strong>
                          <ul style={{ margin: "4px 0", paddingLeft: "20px" }}>
                            {rxValidation.duplicate_classes.map((d, i) => <li key={i}>{d}</li>)}
                          </ul>
                        </div>
                      )}
                      {rxValidation.is_safe && (
                        <div className="cv-badge cv-badge-routine cv-inline-icon-label" style={{ padding: "6px 12px" }}>
                          <CareIcon name="check" size={14} /> All medications cleared against recorded patient allergies and clinical safety rules.
                        </div>
                      )}
                    </div>
                  )}
                </div>

                {(() => {
                  const liveConflicts = detectLiveDrugAllergyConflicts(rxForm.items, activeAllergies);
                  if (!liveConflicts.length) return null;
                  return (
                    <div className="cv-alert cv-alert-danger" style={{ marginTop: "0.9rem" }} role="alert">
                      <strong className="cv-inline-icon-label"><CareIcon name="shield" size={14} /> {isHindi ? "दवा-एलर्जी टकराव चेतावनी:" : "LIVE DRUG–ALLERGY CONFLICT DETECTED:"}</strong>
                      <ul style={{ margin: "4px 0 0", paddingLeft: "20px" }}>
                        {liveConflicts.map((msg) => <li key={msg}>{msg}</li>)}
                      </ul>
                    </div>
                  );
                })()}

                {lastSignedRx && (
                  <div className="cv-alert cv-alert-success" style={{ marginTop: "0.9rem", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
                    <span className="cv-inline-icon-label"><CareIcon name="check" size={15} /> {isHindi ? `पर्चा ${lastSignedRx.prescription_number} हस्ताक्षरित हो गया है।` : `Signed Rx ${lastSignedRx.prescription_number} is finalized.`}</span>
                    <button
                      type="button"
                      className="cv-btn cv-btn-xs cv-btn-primary cv-btn-download"
                      onClick={() => downloadBinary(`/records/prescriptions/${lastSignedRx.id}/pdf`, `rx-${lastSignedRx.prescription_number}.pdf`)}
                    >
                      <CareIcon name="file" size={14} /> {isHindi ? "हस्ताक्षरित Rx PDF डाउनलोड करें" : "Download Signed Rx PDF"}
                    </button>
                  </div>
                )}

                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.8rem", marginTop: "1.2rem" }}>
                  <button
                    className="cv-btn cv-btn-secondary"
                    onClick={() => handleSavePrescription(false)}
                    disabled={savingRx || !selectedPatientId}
                  >
                    {savingRx && <InlineSpinner />}
                    <CareIcon name="save" size={14} /> Save Draft
                  </button>
                  <button
                    className="cv-btn cv-btn-primary"
                    onClick={() => setSignConfirmTarget({ type: "rx" })}
                    disabled={savingRx || !selectedPatientId}
                  >
                    {savingRx && <InlineSpinner />}
                    <CareIcon name="pen" size={14} /> Finalize & Sign Prescription (Rx)
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* TAB 4: AI ASSESSMENT INBOX */}
          {activeTab === "inbox" && (
            <div>
              {workspace?.recent_ai_assessments?.length === 0 ? (
                <EmptyState
                  icon="📥"
                  title="No AI Triage Assessments"
                  description="Pre-consultation AI triage sessions and symptom assessments from your assigned patients will appear here."
                />
              ) : (
                <div style={{ display: "grid", gap: "1rem" }}>
                  {workspace?.recent_ai_assessments?.map((a) => {
                    const badge = getUrgencyBadgeConfig(a.urgency_level);
                    return (
                      <div key={a.id} className="cv-card" style={{ padding: "1.2rem" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: "0.5rem" }}>
                          <div>
                            <span style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
                              Patient: <b>{a.patient_name}</b> • {new Date(a.created_at).toLocaleDateString()}
                            </span>
                            <h3 style={{ margin: "0.2rem 0", fontSize: "1.1rem" }}>{a.title}</h3>
                          </div>
                          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", alignItems: "center" }}>
                            <span className={`cv-badge ${badge.className}`}>{badge.icon} {badge.label}</span>
                            <button
                              className="cv-btn cv-btn-xs cv-btn-secondary"
                              disabled={reviewingId === `conv-${a.id}`}
                              onClick={() => handleReviewReport(null, a)}
                            >
                              {reviewingId === `conv-${a.id}` && <InlineSpinner />}
                              ✓ {isHindi ? "समीक्षित चिह्नित करें" : "Mark Reviewed"}
                            </button>
                            <button
                              className="cv-btn cv-btn-xs cv-btn-primary"
                              onClick={() => {
                                loadPatientDetails(a.patient_user_id);
                                setNoteForm((prev) => ({
                                  ...prev,
                                  patient_user_id: a.patient_user_id,
                                  chief_complaint: a.title,
                                  history_of_present_illness: `Patient pre-triage: ${a.summary}`,
                                }));
                                setActiveTab("notes");
                              }}
                            >
                              ✍️ Create Note from Assessment
                            </button>
                          </div>
                        </div>
                        <p style={{ margin: "0.6rem 0", fontSize: "0.92rem" }}>
                          <b>Patient Summary:</b> {a.summary || "No summary recorded."}
                        </p>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* TAB 5: PATIENT LONGITUDINAL HISTORY */}
          {activeTab === "history" && (
            <div>
              <div style={{ marginBottom: "1rem" }}>
                <label style={{ fontSize: "0.85rem", fontWeight: "bold", display: "block", marginBottom: "0.3rem" }}>
                  Select Assigned Patient:
                </label>
                <select
                  className="cv-select"
                  style={{ maxWidth: "400px" }}
                  value={selectedPatientId || ""}
                  onChange={(e) => loadPatientDetails(Number(e.target.value))}
                >
                  <option value="">-- Choose Assigned Patient --</option>
                  {workspace?.assigned_patients?.map((p) => (
                    <option key={p.patient_user_id} value={p.patient_user_id}>
                      {p.patient_name} ({p.email})
                    </option>
                  ))}
                </select>
              </div>

              {overviewLoading ? (
                <SkeletonLoader lines={4} label="Loading patient longitudinal records…" />
              ) : patientOverview ? (
                <div style={{ display: "grid", gap: "1rem" }}>
                  <div className="cv-card" style={{ padding: "1.2rem" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: "10px" }}>
                      <div>
                        <h3 style={{ margin: "0 0 8px 0" }}>Patient Profile Overview</h3>
                        <div><b>Name:</b> {patientOverview.full_name}</div>
                        <div><b>Email:</b> {patientOverview.email}</div>
                        <div><b>Gender:</b> {patientOverview.gender || "Not recorded"} | <b>Age:</b> {patientOverview.age ?? "Profile pending"}</div>
                      </div>
                      <button
                        className="cv-btn cv-btn-sm cv-btn-secondary cv-btn-download"
                        onClick={() => downloadBinary(`/records/summary/pdf?patient_user_id=${selectedPatientId}`, `health-summary-patient-${selectedPatientId}.pdf`)}
                        title="Download comprehensive longitudinal clinical summary PDF"
                      >
                        📄 Download Health Summary PDF
                      </button>
                    </div>
                    {patientOverview.allergies?.length > 0 && (
                      <div style={{ marginTop: "0.5rem", color: "var(--cv-danger-text)" }}>
                        <b>⚠️ Allergies:</b> {patientOverview.allergies.map((a) => `${a.allergen_or_condition} (${a.severity})`).join("; ")}
                      </div>
                    )}
                  </div>

                  <div className="cv-card" style={{ padding: "1.2rem" }}>
                    <h3>Uploaded Diagnostic Documents ({patientDocuments.length})</h3>
                    {patientDocuments.length ? patientDocuments.map((doc) => (
                      <div key={doc.id} style={{ padding: "0.5rem 0", borderBottom: "1px solid var(--border-color)", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
                        <div>
                          <b>{doc.title}</b> ({doc.document_type}) · {doc.mime_type} · {new Date(doc.created_at).toLocaleDateString()}
                        </div>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "6px" }}>
                          <button
                            type="button"
                            className="cv-btn cv-btn-xs cv-btn-outline cv-btn-download"
                            onClick={() => downloadBinary(`/records/documents/${doc.id}/download`, doc.original_filename || `document-${doc.id}.pdf`)}
                          >
                            📥 Download Document
                          </button>
                          <button
                            type="button"
                            className="cv-btn cv-btn-xs cv-btn-ghost cv-btn-download"
                            onClick={() => downloadBinary(`/records/documents/${doc.id}/summary/pdf`, `diagnostic-summary-${doc.id}.pdf`)}
                          >
                            📄 Summary PDF
                          </button>
                        </div>
                      </div>
                    )) : <p className="cv-subtle">{isHindi ? "मरीज ने अभी कोई दस्तावेज़ अपलोड नहीं किया है।" : "No uploaded diagnostic documents for this patient yet."}</p>}
                  </div>

                  <div className="cv-card" style={{ padding: "1.2rem" }}>
                    <h3>AI Triage & Submitted Assessment Reports ({patientReports.length})</h3>
                    {patientReports.length ? patientReports.map((rep) => (
                      <div key={rep.report_id || rep.id} style={{ padding: "0.5rem 0", borderBottom: "1px solid var(--border-color)", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
                        <div>
                          <b>{rep.title}</b> ({rep.status}) · {rep.urgency_level}
                        </div>
                        {rep.status !== "reviewed" ? (
                          <button
                            type="button"
                            className="cv-btn cv-btn-xs cv-btn-primary"
                            disabled={reviewingId === rep.report_id}
                            onClick={() => handleReviewReport(rep.report_id)}
                          >
                            {reviewingId === rep.report_id && <InlineSpinner />}
                            ✓ {isHindi ? "समीक्षित चिह्नित करें" : "Mark Reviewed"}
                          </button>
                        ) : (
                          <span className="cv-badge cv-badge-signed-pill">✓ {isHindi ? "समीक्षित" : "Reviewed"}</span>
                        )}
                      </div>
                    )) : <p className="cv-subtle">{isHindi ? "कोई औपचारिक आकलन रिपोर्ट नहीं है।" : "No formal assessment reports recorded for this patient yet."}</p>}
                  </div>

                  <div className="cv-card" style={{ padding: "1.2rem" }}>
                    <h3>Prescription History ({patientOverview.recent_prescriptions?.length || 0})</h3>
                    {patientOverview.recent_prescriptions?.map((rx) => (
                      <div key={rx.id} style={{ padding: "0.5rem 0", borderBottom: "1px solid var(--border-color)", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
                        <div>
                          <b>{rx.prescription_number}</b> ({rx.status}) — Diagnosis: {rx.diagnosis || "Clinical evaluation"}
                        </div>
                        <button
                          className="cv-btn cv-btn-xs cv-btn-outline cv-btn-download"
                          onClick={() => downloadBinary(`/records/prescriptions/${rx.id}/pdf`, `rx-${rx.prescription_number}.pdf`)}
                        >
                          📥 Download PDF
                        </button>
                      </div>
                    ))}
                  </div>

                  <div className="cv-card" style={{ padding: "1.2rem" }}>
                    <h3>Clinical Consultation Notes ({patientOverview.recent_notes?.length || 0})</h3>
                    {patientOverview.recent_notes?.map((n) => (
                      <div key={n.id} style={{ padding: "0.5rem 0", borderBottom: "1px solid var(--border-color)" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
                          <div>
                            <b>{n.chief_complaint}</b> ({n.status}) • {new Date(n.created_at).toLocaleDateString()}
                          </div>
                          <div style={{ display: "flex", gap: "6px" }}>
                            <button
                              className="cv-btn cv-btn-xs cv-btn-outline cv-btn-download"
                              onClick={() => downloadBinary(`/records/notes/${n.id}/pdf`, `clinical-note-${n.id}.pdf`)}
                            >
                              📥 Note PDF
                            </button>
                            <button
                              className="cv-btn cv-btn-xs cv-btn-ghost cv-btn-download"
                              onClick={() => downloadBinary(`/records/followup/${n.id}/pdf`, `followup-plan-${n.id}.pdf`)}
                            >
                              📋 Follow-up Plan PDF
                            </button>
                          </div>
                        </div>
                        <p style={{ margin: "0.2rem 0", fontSize: "0.88rem" }}>{n.assessment}</p>
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <EmptyState
                  icon="📋"
                  title="Select a Patient"
                  description="Pick an assigned patient from the dropdown above to inspect their longitudinal medical records."
                />
              )}
            </div>
          )}
        </>
      )}

      <Modal
        isOpen={Boolean(signConfirmTarget)}
        onClose={() => { if (!savingNote && !savingRx) setSignConfirmTarget(null); }}
        title={
          signConfirmTarget?.type === "note"
            ? (isHindi ? "क्लिनिकल नोट इलेक्ट्रॉनिक हस्ताक्षर पुष्टि" : "Confirm Electronic Signature — Clinical Note")
            : (isHindi ? "प्रिस्क्रिप्शन (Rx) हस्ताक्षर पुष्टि" : "Confirm Electronic Signature — Prescription (Rx)")
        }
        size="small"
        language={language}
      >
        <div className="cv-form">
          <div className="cv-alert cv-alert-warning" role="note">
            {isHindi
              ? "अंतिम रूप देने के बाद यह रिकॉर्ड लॉक हो जाएगा और रोगी के स्वास्थ्य रिकॉर्ड में दिखाई देगा। कृपया सुनिश्चित करें कि आपने सभी खुराक और एलर्जी चेतावनियों की समीक्षा की है।"
              : "Signing permanently locks this record and releases it to the patient's Health Records. Confirm you have verified all findings, doses, and allergy alerts."}
          </div>
          <div className="cv-card-actions">
            <button
              type="button"
              className="cv-button cv-button-quiet"
              disabled={savingNote || savingRx}
              onClick={() => setSignConfirmTarget(null)}
            >
              {isHindi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="button"
              className="cv-button cv-button-primary"
              disabled={savingNote || savingRx}
              onClick={async () => {
                const target = signConfirmTarget?.type;
                setSignConfirmTarget(null);
                if (target === "note") await handleSaveNote(true);
                else if (target === "rx") await handleSavePrescription(true);
              }}
            >
              {(savingNote || savingRx) && <InlineSpinner />}
              {isHindi ? "हस्ताक्षर करें और अंतिम रूप दें" : "Confirm & Electronically Sign"}
            </button>
          </div>
        </div>
      </Modal>
      <Modal
        isOpen={Boolean(followupTarget)}
        onClose={() => { if (!sendingFollowup) setFollowupTarget(null); }}
        title={isHindi ? "फ़ॉलो-अप चेक-इन भेजें" : "Send Follow-Up Check-In"}
        size="small"
        language={language}
      >
        <div className="cv-form">
          <p className="cv-subtle">
            {isHindi
              ? `अपॉइंटमेंट #${followupTarget?.id || followupTarget?.appointment_id} के लिए रोगी को सुरक्षित द्विभाषी फ़ॉलो-अप चेक-इन भेजें।`
              : `Send a safe, non-prescriptive bilingual post-visit check-in for Appointment #${followupTarget?.id || followupTarget?.appointment_id}.`}
          </p>
          <div className="cv-card-actions">
            <button type="button" className="cv-button cv-button-quiet" disabled={sendingFollowup} onClick={() => setFollowupTarget(null)}>
              {isHindi ? "रद्द करें" : "Cancel"}
            </button>
            <button type="button" className="cv-button cv-button-primary" disabled={sendingFollowup} onClick={confirmSendFollowup}>
              {sendingFollowup && <InlineSpinner size={13} />}
              <span>{isHindi ? "चेक-इन भेजें" : "Send Check-In"}</span>
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
