import { useState, useEffect } from "react";
import { apiRequest, apiDownloadBlob } from "../services/api";
import { ScreenTitle } from "./PortalScreens";
import { useToast } from "./ToastProvider";
import { InlineSpinner, TopProgressBar } from "./Loaders";
import CareIcon from "./CareIcons";
import ModalPortal from "./ModalPortal";

// Manages DPDP Act 2023 consent directives, 48-hour PIN-protected share links, FHIR exports, and data erasure.
export function DPDPPrivacyCenter({ token, user, language = "en", onNavigate }) {
  const toast = useToast();
  const isHindi = language === "hi";

  // Consent Directive State
  const [consentToStore, setConsentToStore] = useState(() => {
    try {
      return localStorage.getItem("carevoice_history_consent") === "true";
    } catch {
      return false;
    }
  });
  const [consentToShare, setConsentToShare] = useState(true);
  const [consentResearch, setConsentResearch] = useState(false);
  const [savingConsent, setSavingConsent] = useState(false);
  const [consentNotice, setConsentNotice] = useState("");

  // DPDP 48-Hour Scheduled Erasure State
  const [erasureScheduled, setErasureScheduled] = useState(false);
  const [erasureNotice, setErasureNotice] = useState("");
  const [processingErasure, setProcessingErasure] = useState(false);

  // 48-Hour PIN-Protected Share Link State
  const [sharePin, setSharePin] = useState("");
  const [generatedShare, setGeneratedShare] = useState(null);
  const [generatingShare, setGeneratingShare] = useState(false);
  const [shareError, setShareError] = useState("");
  const [copiedLink, setCopiedLink] = useState(false);

  // Share Receiver Verification Tester State
  const [verifyToken, setVerifyToken] = useState("");
  const [verifyPin, setVerifyPin] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [sharedSummaryResult, setSharedSummaryResult] = useState(null);
  const [verifyError, setVerifyError] = useState("");

  // Patient Care Guide State
  const [guideApptId, setGuideApptId] = useState("");
  const [guideLanguage, setGuideLanguage] = useState("en");
  const [patientGuide, setPatientGuide] = useState(null);
  const [loadingGuide, setLoadingGuide] = useState(false);
  const [guideError, setGuideError] = useState("");

  // Consent Ledger State (backend /privacy/consents/me)
  const [ledgerPolicyVersion, setLedgerPolicyVersion] = useState("2026-12-v1");
  const [ledgerHistory, setLedgerHistory] = useState([]);
  const [ledgerLatest, setLedgerLatest] = useState({});
  const [ledgerLoading, setLedgerLoading] = useState(false);
  const [voiceRecordingConsent, setVoiceRecordingConsent] = useState(false);
  const [billingCommsConsent, setBillingCommsConsent] = useState(false);
  const [clinicHandoffConsent, setClinicHandoffConsent] = useState(false);
  const [crossHospitalConsent, setCrossHospitalConsent] = useState(false);
  const [aiChatDoctorConsent, setAiChatDoctorConsent] = useState(false);
  const [smsEmailAlertsConsent, setSmsEmailAlertsConsent] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewData, setPreviewData] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // FHIR Export State
  const [exportingFHIR, setExportingFHIR] = useState(false);

  async function loadConsentLedger() {
    if (!token) return;
    setLedgerLoading(true);
    try {
      const data = await apiRequest("/privacy/consents/me", token);
      if (data?.policy_version) setLedgerPolicyVersion(data.policy_version);
      const latest = data?.latest || {};
      setLedgerLatest(latest);
      setLedgerHistory(Array.isArray(data?.history) ? data.history : []);
      if (latest.ai_chat_storage) setConsentToStore(Boolean(latest.ai_chat_storage.granted));
      if (latest.voice_recording) setVoiceRecordingConsent(Boolean(latest.voice_recording.granted));
      if (latest.billing_comms) setBillingCommsConsent(Boolean(latest.billing_comms.granted));
      if (latest.clinic_handoff) setClinicHandoffConsent(Boolean(latest.clinic_handoff.granted));
      if (latest.cross_hospital_history_sharing) setCrossHospitalConsent(Boolean(latest.cross_hospital_history_sharing.granted));
      if (latest.ai_chat_doctor_sharing) setAiChatDoctorConsent(Boolean(latest.ai_chat_doctor_sharing.granted));
      if (latest.transactional_sms_email_alerts) setSmsEmailAlertsConsent(Boolean(latest.transactional_sms_email_alerts.granted));
    } catch {
      // Non-fatal fallback to local defaults
    } finally {
      setLedgerLoading(false);
    }
  }

  useEffect(() => {
    loadConsentLedger();
  }, [token]);

  async function toggleStandaloneConsent(purpose, nextGranted) {
    try {
      await apiRequest("/privacy/consents", token, {
        method: "POST",
        body: JSON.stringify({
          purpose,
          granted: nextGranted,
          policy_version: ledgerPolicyVersion,
          channel: "web_portal",
        }),
      });
      if (purpose === "cross_hospital_history_sharing") setCrossHospitalConsent(nextGranted);
      if (purpose === "ai_chat_doctor_sharing") setAiChatDoctorConsent(nextGranted);
      if (purpose === "transactional_sms_email_alerts") setSmsEmailAlertsConsent(nextGranted);
      await loadConsentLedger();
      toast(
        nextGranted
          ? (isHindi ? "सहमति प्रदान की गई।" : "Consent granted and logged in DPDP ledger.")
          : (isHindi ? "सहमति तुरंत वापस ली गई और कैश साफ़ किया गया।" : "Consent withdrawn immediately; doctor brief caches invalidated."),
        nextGranted ? "success" : "warning",
        { language },
      );
    } catch (err) {
      toast(err?.message || "Could not update consent.", "error", { language });
    }
  }

  async function openDoctorPreview() {
    setPreviewOpen(true);
    setPreviewLoading(true);
    try {
      const data = await apiRequest("/privacy/doctor-preview", token);
      setPreviewData(data);
    } catch (err) {
      toast(err?.message || "Could not load preview.", "error", { language });
    } finally {
      setPreviewLoading(false);
    }
  }

  // Updates DPDP Act consent directives for data retention, clinical provider sharing, and research.
  async function handleSaveConsent() {
    setSavingConsent(true);
    setConsentNotice("");
    try {
      localStorage.setItem("carevoice_history_consent", String(consentToStore));
      const res = await apiRequest("/records/privacy/consent", token, {
        method: "POST",
        body: JSON.stringify({
          consent_to_store: consentToStore,
          consent_to_share_with_doctors: consentToShare,
          consent_anonymized_research: consentResearch,
        }),
      });
      await Promise.allSettled([
        apiRequest("/privacy/consents", token, { method: "POST", body: JSON.stringify({ purpose: "ai_chat_storage", granted: consentToStore, policy_version: ledgerPolicyVersion, channel: "web_portal" }) }),
        apiRequest("/privacy/consents", token, { method: "POST", body: JSON.stringify({ purpose: "voice_recording", granted: voiceRecordingConsent, policy_version: ledgerPolicyVersion, channel: "web_portal" }) }),
        apiRequest("/privacy/consents", token, { method: "POST", body: JSON.stringify({ purpose: "billing_comms", granted: billingCommsConsent, policy_version: ledgerPolicyVersion, channel: "web_portal" }) }),
        apiRequest("/privacy/consents", token, { method: "POST", body: JSON.stringify({ purpose: "clinic_handoff", granted: clinicHandoffConsent, policy_version: ledgerPolicyVersion, channel: "web_portal" }) }),
      ]);
      await loadConsentLedger();
      const msg = res.message || (isHindi ? "सहमति निर्देश सफलतापूर्वक सहेजे गए।" : "Consent directives updated in your immutable consent ledger.");
      setConsentNotice(msg);
      toast(msg, "success", { language });
    } catch (err) {
      const msg = isHindi ? "सहमति सहेजने में त्रुटि।" : `Failed to update consent: ${err.message}`;
      setConsentNotice(msg);
      toast(msg, "error", { language });
    } finally {
      setSavingConsent(false);
    }
  }

  // Schedules deletion of conversation transcripts subject to DPDP 48-hour cooling-off safety period.
  async function handleRequestErasure() {
    if (!window.confirm(
      isHindi
        ? "क्या आप निश्चित रूप से अपनी सभी AI परामर्श वार्तालापों को मिटाने का अनुरोध करना चाहते हैं? 48 घंटे की सुरक्षा अवधि के बाद यह स्थायी रूप से हट जाएगा।"
        : "Are you sure you want to schedule erasure of all consultation conversations? Under DPDP Act 2023, a 48-hour cooling-off safety period applies before permanent deletion."
    )) {
      return;
    }

    setProcessingErasure(true);
    setErasureNotice("");
    try {
      const res = await apiRequest("/assistant/conversations", token, {
        method: "DELETE",
      });
      setErasureScheduled(true);
      const msg = res.message || (isHindi
        ? "DPDP अधिनियम 2023 के तहत सभी परामर्श वार्तालापों को 48 घंटे की सुरक्षा अवधि के बाद मिटाने के लिए निर्धारित किया गया है।"
        : "All consultation conversations scheduled for permanent erasure under DPDP Act 2023 with a 48-hour cooling-off safety period.");
      setErasureNotice(msg);
      toast(msg, "warning", { language });
    } catch (err) {
      const msg = isHindi ? `मिटाने का अनुरोध विफल: ${err.message}` : `Erasure request failed: ${err.message}`;
      setErasureNotice(msg);
      toast(msg, "error", { language });
    } finally {
      setProcessingErasure(false);
    }
  }

  // Generates a 48-hour time-limited, PIN-authenticated public share link for patient medical records.
  async function handleGenerateShareLink() {
    if (!sharePin || sharePin.length < 4 || sharePin.length > 8) {
      setShareError(isHindi ? "पिन 4 से 8 अंकों का होना चाहिए।" : "PIN must be between 4 and 8 digits.");
      return;
    }

    setGeneratingShare(true);
    setShareError("");
    setCopiedLink(false);
    try {
      const patientId = user?.patient_id || user?.id;
      const res = await apiRequest("/records/share-link", token, {
        method: "POST",
        body: JSON.stringify({
          patient_user_id: Number(patientId),
          pin: sharePin,
          expires_hours: 48,
        }),
      });
      setGeneratedShare(res);
      setVerifyToken(res.share_token);
      setVerifyPin(sharePin);
      toast(isHindi ? "48-घंटे का सुरक्षित शेयर लिंक तैयार है।" : "48-hour PIN-protected share link created.", "success", { language });
    } catch (err) {
      const msg = err.message || (isHindi ? "शेयर लिंक नहीं बनाया जा सका।" : "Could not generate share link.");
      setShareError(msg);
      toast(msg, "error", { language });
    } finally {
      setGeneratingShare(false);
    }
  }

  // Copies the generated record sharing URL to client system clipboard.
  function handleCopyShareLink() {
    if (!generatedShare) return;
    const url = `${window.location.origin}/records/shared/${generatedShare.share_token}`;
    navigator.clipboard.writeText(url).then(() => {
      setCopiedLink(true);
      setTimeout(() => setCopiedLink(false), 3000);
    });
  }

  // Simulates external clinician record verification using share token and PIN.
  async function handleVerifyShare() {
    if (!verifyToken || !verifyPin) {
      setVerifyError(isHindi ? "टोकन और पिन दोनों आवश्यक हैं।" : "Both share token and numeric PIN are required.");
      return;
    }

    setVerifying(true);
    setVerifyError("");
    setSharedSummaryResult(null);
    try {
      const res = await apiRequest(
        `/records/shared/${encodeURIComponent(verifyToken)}?pin=${encodeURIComponent(verifyPin)}`,
        "" // Public endpoint, no auth bearer required
      );
      setSharedSummaryResult(res);
    } catch (err) {
      setVerifyError(err.message || (isHindi ? "पिन अमान्य है, टोकन की अवधि समाप्त हो गई है या पहुँच अस्वीकृत है।" : "Invalid PIN, expired token, or access denied."));
    } finally {
      setVerifying(false);
    }
  }

  // Fetches bilingual (English/Hindi) post-consultation care and follow-up guidance.
  async function handleFetchPatientGuide() {
    if (!guideApptId) {
      setGuideError(isHindi ? "कृपया अपॉइंटमेंट आईडी दर्ज करें।" : "Please enter an appointment ID.");
      return;
    }

    setLoadingGuide(true);
    setGuideError("");
    setPatientGuide(null);
    try {
      const guide = await apiRequest(
        `/records/encounters/${guideApptId}/patient-guide?lang=${guideLanguage}`,
        token
      );
      setPatientGuide(guide);
    } catch (err) {
      setGuideError(err.message || (isHindi ? "मरीज गाइड लोड नहीं हुई। सुनिश्चित करें कि डॉक्टर ने मुलाक़ात को अंतिम रूप दिया है।" : "Failed to load patient guide. Ensure encounter is finalized by doctor."));
    } finally {
      setLoadingGuide(false);
    }
  }

  // Downloads authenticated HL7 FHIR R4 medical record collection bundle in JSON format.
  async function handleExportFHIR() {
    setExportingFHIR(true);
    try {
      const patientId = user?.patient_id || user?.id;
      const { blob } = await apiDownloadBlob("/records/fhir/export", token);
      const objUrl = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = `carevoice-fhir-r4-${patientId}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(objUrl);
      toast(isHindi ? "HL7 FHIR R4 बंडल डाउनलोड हुआ।" : "HL7 FHIR R4 bundle exported.", "success", { language });
    } catch (err) {
      toast(err?.message || (isHindi ? "FHIR निर्यात विफल रहा।" : "FHIR export failed."), "error", { language });
    } finally {
      setExportingFHIR(false);
    }
  }

  return (
    <div className="cv-privacy-center">
      <TopProgressBar active={savingConsent || processingErasure || generatingShare || verifying || loadingGuide || exportingFHIR} label={isHindi ? "गोपनीयता अनुरोध संसाधित हो रहा है…" : "Processing privacy action…"} />
      <ScreenTitle
        eyebrow={isHindi ? "डिजिटल व्यक्तिगत डेटा संरक्षण अधिनियम (डीपीडीपी अधिनियम 2023)" : "DIGITAL PERSONAL DATA PROTECTION (DPDP ACT 2023)"}
        title={isHindi ? "DPDP गोपनीयता व सहमति केंद्र" : "DPDP Privacy & Consent Center"}
        description={
          isHindi
            ? "डिजिटल व्यक्तिगत डेटा संरक्षण अधिनियम, 2023 के तहत अपने स्वास्थ्य डेटा की सहमति, 48-घंटे की कूलिंग-ऑफ इरेज़र, पिन-सुरक्षित शेयर लिंक और FHIR डेटा निर्यात प्रबंधित करें।"
            : "Manage granular consent directives, request 48-hour cooling-off erasure, generate PIN-protected record links, and export standard HL7 FHIR R4 records."
        }
      />

      <div className="cv-privacy-grid">
        {/* SECTION 1: Patient Data Consent Management */}
        <div className="cv-card cv-privacy-card">
          <div className="cv-card-header">
            <span style={{ fontSize: "20px" }}>📝</span>
            <h3 style={{ margin: 0, fontSize: "1.1rem" }}>
              {isHindi ? "स्वास्थ्य डेटा सहमति निर्देश" : "Granular Consent Directives"}
            </h3>
          </div>
          <p style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
            {isHindi
              ? "आप अपनी सहमति कभी भी वापस ले सकते हैं या बदल सकते हैं। प्रत्येक परिवर्तन ऑडिट लॉग में दर्ज होता है।"
              : "Control how CareVoice processes your clinical dialogue and records. Revocable at any time under DPDP Act Section 6."}
          </p>

          <div style={{ display: "flex", flexDirection: "column", gap: "12px", margin: "16px 0" }}>
            <label className="cv-checkbox-row">
              <input
                type="checkbox"
                checked={consentToStore}
                onChange={(e) => setConsentToStore(e.target.checked)}
              />
              <div>
                <strong>{isHindi ? "परामर्श इतिहास व ऑडियो रिकॉर्ड सहेजें" : "Store consultation transcripts & audio"}</strong>
                <small style={{ display: "block", color: "var(--cv-text-muted)" }}>
                  {isHindi
                    ? "भविष्य के परामर्शों के लिए संदर्भ उपलब्ध कराता है।"
                    : "Maintains longitudinal consultation history for clinician review."}
                </small>
              </div>
            </label>

            <label className="cv-checkbox-row">
              <input
                type="checkbox"
                checked={consentToShare}
                onChange={(e) => setConsentToShare(e.target.checked)}
              />
              <div>
                <strong>{isHindi ? "नेटवर्क के सत्यापित डॉक्टरों के साथ साझा करें" : "Share with verified CareVoice doctors"}</strong>
                <small style={{ display: "block", color: "var(--cv-text-muted)" }}>
                  {isHindi
                    ? "अपॉइंटमेंट के दौरान डॉक्टरों को आपका पूर्व इतिहास देखने की अनुमति।"
                    : "Grants authorized clinicians access during scheduled appointments."}
                </small>
              </div>
            </label>

            <label className="cv-checkbox-row">
              <input
                type="checkbox"
                checked={voiceRecordingConsent}
                onChange={(e) => setVoiceRecordingConsent(e.target.checked)}
              />
              <div>
                <strong>{isHindi ? "वॉइस ऑडियो रिकॉर्डिंग सहमति (वैकल्पिक)" : "Voice audio processing (optional)"}</strong>
                <small style={{ display: "block", color: "var(--cv-text-muted)" }}>
                  {isHindi
                    ? "बोलकर पूछे गए प्रश्नों के ट्रांसक्रिप्शन हेतु सहमति (स्वचालित रूप से बंद)।"
                    : "Opt-in consent for server-side voice transcription. Off by default."}
                </small>
              </div>
            </label>

            <label className="cv-checkbox-row">
              <input
                type="checkbox"
                checked={billingCommsConsent}
                onChange={(e) => setBillingCommsConsent(e.target.checked)}
              />
              <div>
                <strong>{isHindi ? "बिलिंग व अपॉइंटमेंट सूचनाएँ" : "Billing & appointment reminders"}</strong>
                <small style={{ display: "block", color: "var(--cv-text-muted)" }}>
                  {isHindi
                    ? "गैर-चिकित्सीय अपॉइंटमेंट व रसीद अलर्ट भेजने की अनुमति।"
                    : "Allows non-diagnostic appointment, invoice, and receipt alerts."}
                </small>
              </div>
            </label>

            <label className="cv-checkbox-row">
              <input
                type="checkbox"
                checked={clinicHandoffConsent}
                onChange={(e) => setClinicHandoffConsent(e.target.checked)}
              />
              <div>
                <strong>{isHindi ? "रिसेप्शन डेस्क कॉलबैक हैंडऑफ़" : "Clinic staff callback handoff"}</strong>
                <small style={{ display: "block", color: "var(--cv-text-muted)" }}>
                  {isHindi
                    ? "मानव सहायता अनुरोध पर आपका संक्षिप्त गैर-निदानात्मक सारांश क्लिनिक स्टाफ को दिखाने की अनुमति।"
                    : "Shares your brief non-diagnostic summary when you request a human callback."}
                </small>
              </div>
            </label>

            <label className="cv-checkbox-row">
              <input
                type="checkbox"
                checked={consentResearch}
                onChange={(e) => setConsentResearch(e.target.checked)}
              />
              <div>
                <strong>{isHindi ? "अनाम अनुसंधान व सार्वजनिक स्वास्थ्य डेटा" : "Anonymized public health research"}</strong>
                <small style={{ display: "block", color: "var(--cv-text-muted)" }}>
                  {isHindi
                    ? "महामारी व स्वास्थ्य अनुसंधान के लिए पूरी तरह अनाम डेटा।"
                    : "Contribute de-identified aggregate metrics to public health studies."}
                </small>
              </div>
            </label>
          </div>

          {/* Standalone Unbundled DPDP Rules 2025 Sharing Consents (Instant 1-Click Withdrawal) */}
          <div style={{ margin: "14px 0", padding: "12px", borderRadius: "10px", border: "1px solid var(--cv-border)", background: "var(--cv-surface-soft)", display: "grid", gap: "10px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
              <strong style={{ fontSize: "0.9rem" }}>
                {isHindi ? "DPDP नियम 2025: पृथक साझाकरण सहमतियाँ" : "DPDP Rules 2025: Standalone Purpose-Specific Sharing"}
              </strong>
              <button type="button" className="cv-btn cv-btn-secondary" style={{ fontSize: "0.78rem", padding: "0.3rem 0.65rem" }} onClick={openDoctorPreview}>
                {isHindi ? "देखें मेरा डॉक्टर क्या देख सकता है" : "Preview What My Doctor Sees"}
              </button>
            </div>
            {[
              {
                purpose: "cross_hospital_history_sharing",
                checked: crossHospitalConsent,
                en: "Share cross-hospital visits, finalized Rx, labs, allergies & vitals with my booked doctor",
                hi: "मेरे बुक डॉक्टर के साथ अन्य अस्पतालों की विज़िट, हस्ताक्षरित दवाएं, लैब, एलर्जी व वाइटल्स साझा करें",
              },
              {
                purpose: "ai_chat_doctor_sharing",
                checked: aiChatDoctorConsent,
                en: "Share full CareVoice AI conversation transcript & pre-visit brief with my booked doctor",
                hi: "मेरे बुक डॉक्टर के साथ पूर्ण CareVoice AI चैट ट्रांसक्रिप्ट व प्री-विज़िट सारांश साझा करें",
              },
              {
                purpose: "transactional_sms_email_alerts",
                checked: smsEmailAlertsConsent,
                en: "Receive Zero-PHI appointment confirmations via Email & SIM SMS",
                hi: "ईमेल और SIM SMS द्वारा जीरो-PHI अपॉइंटमेंट पुष्टि प्राप्त करें",
              },
            ].map((item) => (
              <div key={item.purpose} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
                <label style={{ display: "flex", alignItems: "center", gap: "8px", flex: "1 1 240px", fontSize: "0.84rem" }}>
                  <input
                    type="checkbox"
                    checked={item.checked}
                    onChange={(e) => toggleStandaloneConsent(item.purpose, e.target.checked)}
                  />
                  <span>{isHindi ? item.hi : item.en}</span>
                </label>
                {item.checked && (
                  <button
                    type="button"
                    className="cv-btn cv-btn-danger"
                    style={{ fontSize: "0.74rem", padding: "0.2rem 0.55rem" }}
                    onClick={() => toggleStandaloneConsent(item.purpose, false)}
                  >
                    {isHindi ? "तुरंत वापस लें" : "Withdraw"}
                  </button>
                )}
              </div>
            ))}
          </div>

          {previewOpen && (
            <ModalPortal>
              <div className="cv-dialog-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setPreviewOpen(false); }}>
                <section className="cv-dialog" role="dialog" aria-modal="true" aria-label={isHindi ? "मेरा बुक डॉक्टर क्या देख सकता है" : "Doctor Visibility Preview"}>
                  <div className="cv-dialog-header">
                    <h3 style={{ margin: 0 }}>{isHindi ? "मेरा बुक डॉक्टर क्या देख सकता है" : "Preview What My Booked Doctor Sees"}</h3>
                    <button className="cv-dialog-close" type="button" aria-label="Close" onClick={() => setPreviewOpen(false)}>×</button>
                  </div>
                  <div className="cv-dialog-body">
                    {previewLoading && <p style={{ fontSize: "0.85rem" }}>{isHindi ? "लोड हो रहा है…" : "Loading preview…"}</p>}
                    {!previewLoading && previewData?.sections && (
                      <div style={{ display: "grid", gap: "0.6rem" }}>
                        {previewData.sections.map((sec) => (
                          <div key={sec.key} style={{ padding: "0.6rem", borderRadius: "8px", border: "1px solid var(--cv-border)", fontSize: "0.84rem" }}>
                            <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 600 }}>
                              <span>{isHindi ? sec.label_hi : sec.label_en}</span>
                              <span style={{ color: sec.visible ? "var(--cv-accent, #0f766e)" : "#b91c1c" }}>
                                {sec.visible ? (isHindi ? "साझा" : "Visible") : (isHindi ? "छिपा" : "Hidden")}
                              </span>
                            </div>
                            <div style={{ fontSize: "0.78rem", color: "var(--cv-text-muted)", marginTop: "0.2rem" }}>{sec.reason}</div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                  <div className="cv-dialog-footer">
                    <button type="button" className="cv-button cv-button-primary" onClick={() => setPreviewOpen(false)}>
                      {isHindi ? "बंद करें" : "Close"}
                    </button>
                  </div>
                </section>
              </div>
            </ModalPortal>
          )}

          {consentNotice && (
            <div className="cv-alert cv-alert-success" style={{ margin: "10px 0", fontSize: "0.85rem" }}>
              {consentNotice}
            </div>
          )}

          <button
            type="button"
            className="cv-btn cv-btn-primary"
            onClick={handleSaveConsent}
            disabled={savingConsent}
            style={{ width: "100%", justifyContent: "center" }}
          >
            {savingConsent ? (isHindi ? "सहेजा जा रहा है…" : "Saving…") : (isHindi ? "सहमति निर्देश अपडेट करें" : "Update Consent Directives")}
          </button>
        </div>

        {/* SECTION 2: 48-Hour Cooling-Off Scheduled Erasure */}
        <div className="cv-card cv-privacy-card">
          <div className="cv-card-header">
            <span style={{ fontSize: "20px" }}>⏳</span>
            <h3 style={{ margin: 0, fontSize: "1.1rem" }}>
              {isHindi ? "48-घंटे कूलिंग-ऑफ डेटा इरेज़र" : "48-Hour Cooling-Off Erasure"}
            </h3>
          </div>
          <p style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
            {isHindi
              ? "डेटा मिटाने का अनुरोध करने पर 48 घंटे की सुरक्षा अवधि मिलती है ताकि गलती से हुआ अनुरोध रद्द किया जा सके।"
              : "Right to Erasure with clinical safety buffer. A 48-hour cooling-off window allows cancellation before permanent purge."}
          </p>

          {erasureScheduled ? (
            <div className="cv-alert cv-alert-warning" style={{ margin: "16px 0" }}>
              <div style={{ fontWeight: "700" }}>{isHindi ? "⏳ DPDP अधिनियम के तहत डेटा मिटाना निर्धारित" : "⏳ Erasure Scheduled Under DPDP Act"}</div>
              <p style={{ margin: "4px 0 0", fontSize: "0.85rem" }}>
                {erasureNotice || (isHindi ? "आपका परामर्श डेटा स्थायी रूप से मिटाने के लिए कतार में है। 48 घंटे की सुरक्षा अवधि सक्रिय है।" : "Your consultation data is queued for permanent deletion. Safety cooling-off period active for 48 hours.")}
              </p>
            </div>
          ) : (
            <div style={{ margin: "16px 0", padding: "12px", background: "var(--cv-surface-soft)", borderRadius: "8px" }}>
              <div style={{ fontSize: "0.85rem", color: "var(--cv-text-secondary)" }}>
                {isHindi ? "स्थिति:" : "Status:"} <strong>{isHindi ? "मिटाने का कोई अनुरोध लंबित नहीं है" : "No pending erasure requests"}</strong>
              </div>
              <small style={{ color: "var(--cv-text-muted)", display: "block", marginTop: "4px" }}>
                {isHindi ? "अंतिम रूप दिए गए क्लिनिकल नोट और हस्ताक्षरित पर्चे चिकित्सा रिकॉर्ड अनुपालन नियमों के अनुसार सुरक्षित रखे जाते हैं।" : "Finalized clinical notes and signed prescriptions are retained under medical records compliance regulations."}
              </small>
            </div>
          )}

          <button
            type="button"
            className="cv-btn cv-btn-danger"
            onClick={handleRequestErasure}
            disabled={processingErasure}
            style={{ width: "100%", justifyContent: "center" }}
          >
            {processingErasure ? (isHindi ? "अनुरोध दर्ज हो रहा है…" : "Scheduling…") : (isHindi ? "परामर्श इतिहास मिटाने का अनुरोध करें" : "Request Consultation History Erasure")}
          </button>
        </div>
      </div>

      {/* SECTION 3: 48-Hour PIN-Protected Secure Share Link */}
      <div className="cv-card cv-privacy-card" style={{ marginTop: "0.875rem" }}>
        <div className="cv-card-header">
          <span style={{ fontSize: "20px" }}>🔗</span>
          <h3 style={{ margin: 0, fontSize: "1.1rem" }}>
            {isHindi ? "48-घंटे पिन-सुरक्षित रिकॉर्ड शेयर लिंक" : "48-Hour PIN-Protected Share Link"}
          </h3>
        </div>
        <p style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
          {isHindi
            ? "दूसरे डॉक्टर या आपातकालीन कर्मी को अपना स्वास्थ्य सारांश दिखाने के लिए एक अस्थायी 48-घंटे का लिंक बनाएं, जो आपके द्वारा तय किए गए 4-8 अंकों के पिन से सुरक्षित रहेगा।"
            : "Generate a cryptographically secured temporary link for external physicians or second opinions. Protected with a numeric PIN and auto-expires in 48 hours."}
        </p>

        <div style={{ display: "flex", gap: "12px", alignItems: "flex-end", flexWrap: "wrap", margin: "16px 0" }}>
          <div style={{ flex: "1 1 160px", minWidth: "min(100%, 160px)" }}>
            <label className="cv-label">{isHindi ? "4-8 अंकों का पिन *" : "Numeric PIN (4-8 digits) *"}</label>
            <input
              type="text"
              maxLength={8}
              className="cv-input"
              value={sharePin}
              onChange={(e) => setSharePin(e.target.value.replace(/\D/g, ""))}
              placeholder={isHindi ? "उदाहरण: 5839" : "e.g. 5839"}
            />
          </div>

          <button
            type="button"
            className="cv-btn cv-btn-primary"
            onClick={handleGenerateShareLink}
            disabled={generatingShare}
          >
            {generatingShare ? (isHindi ? "बनाया जा रहा है…" : "Generating…") : (isHindi ? "🔒 सुरक्षित शेयर लिंक बनाएं" : "🔒 Generate Secure Share Link")}
          </button>
        </div>

        {shareError && <div className="cv-alert cv-alert-danger" style={{ marginBottom: "12px" }}>{shareError}</div>}

        {generatedShare && (
          <div className="cv-share-result-box" style={{ padding: "14px", background: "var(--cv-surface-tint)", borderRadius: "8px", border: "1px solid var(--cv-accent-soft)" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
              <div>
                <strong>{isHindi ? "शेयर टोकन:" : "Share Token:"}</strong> <code style={{ fontSize: "0.9rem" }}>{generatedShare.share_token}</code>
                <span className="cv-badge cv-badge-routine" style={{ marginLeft: "8px" }}>{isHindi ? "48 घंटे तक मान्य" : "Valid for 48 Hours"}</span>
              </div>
              <button type="button" className="cv-btn cv-btn-secondary" onClick={handleCopyShareLink}>
                {copiedLink ? (isHindi ? "✓ लिंक कॉपी हुआ!" : "✓ Copied Link!") : (isHindi ? "📋 शेयर लिंक कॉपी करें" : "📋 Copy Share Link")}
              </button>
            </div>
            <div style={{ marginTop: "8px", fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
              {isHindi ? <>यह लिंक साझा करें और प्राप्तकर्ता को अपना पिन (<code>{sharePin}</code>) बताएं। पिन दर्ज किए बिना प्राप्तकर्ता रिकॉर्ड नहीं देख सकता।</> : <>Share this link and inform the recipient of your PIN (<code>{sharePin}</code>). The recipient cannot view records without entering this PIN.</>}
            </div>
          </div>
        )}

        {/* Receiver Verification Simulator */}
        <div style={{ marginTop: "20px", borderTop: "1px dashed var(--cv-border)", paddingTop: "16px" }}>
          <h4 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>
            🔍 {isHindi ? "प्राप्तकर्ता पिन सत्यापन सिम्युलेटर:" : "Receiver PIN Verification Tester:"}
          </h4>
          <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
            <input
              type="text"
              className="cv-input"
              style={{ flex: "2 1 200px", minWidth: "min(100%, 200px)" }}
            placeholder={isHindi ? "शेयर टोकन यहाँ चिपकाएँ" : "Paste Share Token"}
              value={verifyToken}
              onChange={(e) => setVerifyToken(e.target.value)}
            />
            <input
              type="password"
              className="cv-input"
              style={{ flex: "1 1 100px", minWidth: "min(100%, 100px)" }}
              placeholder={isHindi ? "पिन दर्ज करें" : "Enter PIN"}
              value={verifyPin}
              onChange={(e) => setVerifyPin(e.target.value)}
            />
            <button
              type="button"
              className="cv-btn cv-btn-secondary"
              onClick={handleVerifyShare}
              disabled={verifying}
            >
              {verifying ? (isHindi ? "जाँच हो रही है…" : "Verifying…") : (isHindi ? "डिक्रिप्ट करके रिकॉर्ड देखें" : "Decrypt & View Record")}
            </button>
          </div>

          {verifyError && <div className="cv-alert cv-alert-danger" style={{ marginTop: "10px" }}>{verifyError}</div>}

          {sharedSummaryResult && (
            <div className="cv-shared-record-preview" style={{ marginTop: "14px", padding: "14px", background: "var(--cv-surface-soft)", borderRadius: "8px" }}>
              <h4 style={{ margin: "0 0 6px" }}>✓ {isHindi ? "डिक्रिप्ट किया गया क्लिनिकल सारांश:" : "Decrypted Patient Clinical Summary:"} {sharedSummaryResult.patient_name}</h4>
              <p style={{ margin: 0, fontSize: "0.85rem" }}>
                <strong>{isHindi ? "सारांश:" : "Overview:"}</strong> {isHindi ? "आयु" : "Age"} {sharedSummaryResult.age || "N/A"}, {sharedSummaryResult.gender || "N/A"} •
                {isHindi ? "सक्रिय एलर्जी:" : "Active Allergies:"} {sharedSummaryResult.active_allergies?.length || 0} •
                {isHindi ? "पर्चे:" : "Prescriptions:"} {sharedSummaryResult.recent_prescriptions?.length || 0}
              </p>
            </div>
          )}
        </div>
      </div>

      {/* SECTION 4: Multilingual Patient Care Guide (English & Hindi) */}
      <div className="cv-card cv-privacy-card" style={{ marginTop: "0.875rem" }}>
        <div className="cv-card-header">
          <span style={{ fontSize: "20px" }}>📖</span>
          <h3 style={{ margin: 0, fontSize: "1.1rem" }}>
            {isHindi ? "बहुभाषी मरीज देखभाल गाइड (क्लिनिकल प्राथमिकता)" : "Multilingual Patient Care Guide (Clinical Primacy)"}
          </h3>
        </div>
        <p style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
          {isHindi
            ? "क्लिनिकल प्राथमिकता सिद्धांत: केवल डॉक्टर द्वारा हस्ताक्षरित व अंतिम रूप दिए गए क्लिनिकल नोट्स और पर्चे ही मरीज गाइड में संकलित होते हैं।"
            : "Enforces Clinical Primacy: Only doctor-verified and signed clinical records are compiled into patient guides. AI drafts are strictly excluded."}
        </p>

        <div style={{ display: "flex", gap: "12px", alignItems: "flex-end", flexWrap: "wrap", margin: "16px 0" }}>
          <div>
            <label className="cv-label">{isHindi ? "अपॉइंटमेंट आईडी *" : "Encounter / Appointment ID *"}</label>
            <input
              type="number"
              className="cv-input"
              placeholder={isHindi ? "उदाहरण: 100" : "e.g. 100"}
              value={guideApptId}
              onChange={(e) => setGuideApptId(e.target.value)}
            />
          </div>

          <div>
            <label className="cv-label">{isHindi ? "भाषा" : "Language"}</label>
            <select
              className="cv-input"
              value={guideLanguage}
              onChange={(e) => setGuideLanguage(e.target.value)}
            >
              <option value="en">{isHindi ? "अंग्रेज़ी (चिकित्सा गाइड)" : "English (Medical Guide)"}</option>
              <option value="hi">हिन्दी (Hindi Patient Guide)</option>
            </select>
          </div>

          <button
            type="button"
            className="cv-btn cv-btn-primary"
            onClick={handleFetchPatientGuide}
            disabled={loadingGuide}
          >
            {loadingGuide ? (isHindi ? "तैयार हो रही है…" : "Generating…") : (isHindi ? "गाइड तैयार करें" : "Generate Patient Guide")}
          </button>
        </div>

        {guideError && <div className="cv-alert cv-alert-danger" style={{ marginBottom: "12px" }}>{guideError}</div>}

        {patientGuide && (
          <div className="cv-guide-card" style={{ padding: "16px", background: "var(--cv-surface-soft)", borderRadius: "8px", marginTop: "12px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
              <h3 style={{ margin: 0 }}>{patientGuide.title}</h3>
              <span className="cv-badge cv-badge-routine">{patientGuide.language === "hi" ? "हिन्दी" : "English"}</span>
            </div>
            <p style={{ margin: "8px 0" }}>{patientGuide.overview}</p>

            {patientGuide.medications?.length > 0 && (
              <div style={{ margin: "12px 0" }}>
                <h4 style={{ margin: "0 0 6px" }}>💊 {guideLanguage === "hi" ? "दवाइयां:" : "Medications:"}</h4>
                {patientGuide.medications.map((m, idx) => (
                  <div key={idx} style={{ padding: "6px 10px", background: "var(--cv-surface)", borderRadius: "6px", marginBottom: "4px" }}>
                    <strong>{m.medication}</strong> {m.strength && `(${m.strength})`} — {m.frequency} ({m.duration})
                    <div style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>{m.instructions}</div>
                  </div>
                ))}
              </div>
            )}

            {patientGuide.follow_up_instructions && (
              <div style={{ margin: "12px 0" }}>
                <h4 style={{ margin: "0 0 4px" }}>📋 {isHindi ? "आगे की देखभाल:" : "Follow-Up:"}</h4>
                <p style={{ margin: 0 }}>{patientGuide.follow_up_instructions}</p>
              </div>
            )}

            {patientGuide.red_flag_warnings?.length > 0 && (
              <div className="cv-alert cv-alert-warning" style={{ margin: "12px 0" }}>
                <strong>⚠️ {isHindi ? "गंभीर चेतावनी और आपातकालीन संपर्क:" : "Red-Flags & Emergency Contacts:"}</strong>
                <ul style={{ margin: "4px 0", paddingLeft: "20px" }}>
                  {patientGuide.red_flag_warnings.map((w, i) => <li key={i}>{w}</li>)}
                </ul>
              </div>
            )}

            <div style={{ marginTop: "12px", display: "flex", justifyContent: "flex-end" }}>
              <button type="button" className="cv-btn cv-btn-secondary" onClick={() => window.print()}>
                🖨️ {isHindi ? "मरीज गाइड प्रिंट करें" : "Print Patient Guide"}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* SECTION 5: Standardized Data Portability (HL7 FHIR R4) */}
      <div className="cv-card cv-privacy-card" style={{ marginTop: "0.875rem" }}>
        <div className="cv-card-header">
          <span style={{ fontSize: "20px" }}>📦</span>
          <h3 style={{ margin: 0, fontSize: "1.1rem" }}>
            {isHindi ? "मानकीकृत स्वास्थ्य डेटा पोर्टेबिलिटी (HL7 FHIR R4)" : "Standardized Health Data Portability (HL7 FHIR R4)"}
          </h3>
        </div>
        <p style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
          {isHindi
            ? "अपना पूरा स्वास्थ्य रिकॉर्ड अंतर्राष्ट्रीय HL7 FHIR R4 मानक JSON प्रारूप में डाउनलोड करें। किसी भी अन्य स्वास्थ्य प्रणाली या डॉक्टर को प्रदान करने के लिए उपयुक्त।"
            : "Export your complete medical record in HL7 FHIR Release 4 JSON specification, compatible with EHR systems and National Digital Health Mission (ABDM)."}
        </p>

        <div style={{ marginTop: "16px", display: "flex", gap: "10px", flexWrap: "wrap" }}>
          <button
            type="button"
            className="cv-btn cv-btn-secondary"
            onClick={handleExportFHIR}
            disabled={exportingFHIR}
          >
            {exportingFHIR ? <InlineSpinner size={14} /> : <CareIcon name="download" size={14} />}
            <span>{exportingFHIR ? (isHindi ? "निर्यात हो रहा है…" : "Exporting…") : (isHindi ? "HL7 FHIR R4 JSON बंडल निर्यात करें" : "Export HL7 FHIR R4 JSON Bundle")}</span>
          </button>
          {onNavigate && (
            <button
              type="button"
              className="cv-btn cv-btn-outline"
              onClick={() => onNavigate("Security")}
            >
              <CareIcon name="key" size={14} />
              <span>{isHindi ? "सुरक्षा व पासकी खोलें" : "Manage Security & Passkeys"}</span>
            </button>
          )}
        </div>
      </div>

      {/* SECTION 6: Immutable Digital Consent Ledger (Readiness Controls) */}
      <div className="cv-card cv-privacy-card" style={{ marginTop: "0.875rem" }}>
        <div className="cv-card-header">
          <span style={{ fontSize: "20px" }}>📜</span>
          <h3 style={{ margin: 0, fontSize: "1.1rem" }}>
            {isHindi ? "अपरिवर्तनीय सहमति लेज़र (DPDP तैयारी नियंत्रण)" : "Immutable Consent Ledger (Readiness Controls)"}
          </h3>
        </div>
        <p style={{ fontSize: "0.85rem", color: "var(--cv-text-muted)" }}>
          {isHindi
            ? `सक्रिय नीति संस्करण: ${ledgerPolicyVersion} — ये तैयारी नियंत्रण हैं (कानूनी DPDP प्रमाणन नहीं)। प्रत्येक अनुमति व वापसी टाइमस्टैम्प के साथ दर्ज रहती है।`
            : `Active policy version: ${ledgerPolicyVersion} — readiness controls only (not claimed as DPDP certification). Every grant or withdrawal is appended immutably.`}
        </p>
        {ledgerLoading ? (
          <p className="cv-subtle"><InlineSpinner /> {isHindi ? "लेज़र लोड हो रहा है…" : "Loading consent history…"}</p>
        ) : ledgerHistory.length === 0 ? (
          <p className="cv-subtle">{isHindi ? "अभी कोई सहमति रिकॉर्ड दर्ज नहीं है। ऊपर निर्देश सहेजें।" : "No consent ledger entries recorded yet. Save your preferences above to create an entry."}</p>
        ) : (
          <div className="cv-admin-table-wrap" style={{ marginTop: "10px" }}>
            <table className="cv-admin-table">
              <thead>
                <tr>
                  <th>{isHindi ? "समय" : "Time"}</th>
                  <th>{isHindi ? "उद्देश्य" : "Purpose"}</th>
                  <th>{isHindi ? "स्थिति" : "Decision"}</th>
                  <th>{isHindi ? "संस्करण" : "Policy"}</th>
                  <th>{isHindi ? "माध्यम" : "Channel"}</th>
                </tr>
              </thead>
              <tbody>
                {ledgerHistory.slice(0, 20).map((row) => (
                  <tr key={row.id}>
                    <td>{new Date(row.created_at).toLocaleString()}</td>
                    <td>{row.purpose.replaceAll("_", " ")}</td>
                    <td>{row.granted ? (isHindi ? "✓ स्वीकृत" : "✓ Granted") : (isHindi ? "✗ वापस लिया" : "✗ Withdrawn")}</td>
                    <td>{row.policy_version}</td>
                    <td>{row.channel}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
