import { useState } from "react";
import { apiRequest } from "../services/api";
import { useToast } from "./ToastProvider";
import Modal from "./Modal";
import CareIcon from "./CareIcons";
import LocationSearchBar from "./LocationSearchBar";
import { formatMinorUnits } from "../utils/currency";
import { formatDoctorName } from "../utils/formatters";
import { resolveDirectionsUrl } from "../utils/directions";
import { InlineSpinner, ThinkingIndicator } from "./Loaders";

// Accessible detailed summary modal displaying deterministic triage guidance, red flags, and next steps.
export function SymptomGuidanceModal({ isOpen, onClose, result, symptoms, language = "en", onAskAssistant, onExploreSpecialty }) {
  const hi = language === "hi";
  if (!result) return null;
  const isEmergency = result.urgency === "emergency";
  const isUrgent = result.urgency === "urgent";

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={
        isEmergency
          ? (hi ? "आपातकालीन सुरक्षा मार्गदर्शन" : "Emergency Safety Guidance")
          : isUrgent
          ? (hi ? "तत्काल चिकित्सकीय मार्गदर्शन" : "Urgent Care Guidance")
          : (hi ? "नियम-आधारित सुरक्षा सारांश" : "Deterministic Safety Summary")
      }
      size="medium"
      language={language}
    >
      <div className="cv-guidance-modal-body">
        <div className={`cv-guidance-banner ${isEmergency ? "emergency" : isUrgent ? "urgent" : "routine"}`} role={isEmergency ? "alert" : "status"}>
          <strong>
            {isEmergency
              ? (hi ? "🚨 तत्काल आपातकालीन सहायता लें" : "🚨 Seek Immediate Emergency Care")
              : isUrgent
              ? (hi ? "⚠️ शीघ्र चिकित्सक से संपर्क करें" : "⚠️ Arrange Prompt Clinician Review")
              : (hi ? "ℹ️ सामान्य देखभाल मार्गदर्शन" : "ℹ️ Routine Care Orientation")}
          </strong>
          <p>{result.summary}</p>
        </div>

        <p className="cv-triage-guidance">{result.guidance}</p>

        {isEmergency && (
          <div className="cv-emergency-banner-grid" aria-label={hi ? "आपातकालीन हेल्पलाइन" : "Emergency helplines"}>
            <a href="tel:112" className="cv-emergency-card-link">
              <strong>112</strong>
              <span>{hi ? "राष्ट्रीय आपातकाल" : "National Emergency"}</span>
            </a>
            <a href="tel:108" className="cv-emergency-card-link">
              <strong>108</strong>
              <span>{hi ? "एम्बुलेंस सेवा" : "Ambulance Service"}</span>
            </a>
            <a href="tel:14416" className="cv-emergency-card-link">
              <strong>14416</strong>
              <span>{hi ? "टेली-मानस 24x7" : "Tele-MANAS 24x7"}</span>
            </a>
          </div>
        )}

        {result.possible_explanations?.length > 0 && (
          <section className="cv-modal-section">
            <h3>{hi ? "संभावित संदर्भ (निदान नहीं)" : "Possible context (not a diagnosis)"}</h3>
            <ul className="cv-modal-list">
              {result.possible_explanations.map((item, idx) => <li key={idx}>{item}</li>)}
            </ul>
          </section>
        )}

        {result.recommended_next_steps?.length > 0 && (
          <section className="cv-modal-section">
            <h3>{hi ? "अनुशंसित अगले कदम" : "Recommended next steps"}</h3>
            <ul className="cv-modal-list">
              {result.recommended_next_steps.map((step, idx) => <li key={idx}>{step}</li>)}
            </ul>
          </section>
        )}

        <p className="cv-modal-meta">
          {result.disclaimer || (hi ? "यह नियम-आधारित जाँच निदान नहीं है।" : "Deterministic rule-based screening only — not a medical diagnosis.")}
        </p>

        <div className="cv-triage-handoff-row">
          {onAskAssistant && !isEmergency && (
            <button
              type="button"
              className="cv-button cv-button-primary"
              onClick={() => { onClose(); onAskAssistant({ symptoms, result }); }}
            >
              {hi ? "CareVoice AI सहायक से पूछें →" : "Ask CareVoice AI Assistant →"}
            </button>
          )}
          {onExploreSpecialty && !isEmergency && (
            <button
              type="button"
              className="cv-button cv-button-secondary"
              onClick={() => { onClose(); onExploreSpecialty(result.specialty_hint || ""); }}
            >
              {hi
                ? `${result.specialty_hint || "सत्यापित"} डॉक्टर खोजें →`
                : `Find Verified ${result.specialty_hint ? `${result.specialty_hint} ` : ""}Doctor →`}
            </button>
          )}
          <button type="button" className="cv-button cv-button-quiet" onClick={onClose}>
            {hi ? "बंद करें" : "Close"}
          </button>
        </div>
      </div>
    </Modal>
  );
}

// Public unauthenticated triage widget running deterministic red-flag evaluations on patient symptom input.
export default function PublicTriage({ language = "en", onNavigate, onExploreSpecialty, onAskAssistant, onBookDoctor, authenticated = false }) {
  const toast = useToast();
  const [symptoms, setSymptoms] = useState("");
  const [locationFilter, setLocationFilter] = useState({ country_code: "IN", postal_code: "", lat: null, lng: null, radius_km: 25 });
  const [ageBand, setAgeBand] = useState("adult");
  const [pregnancy, setPregnancy] = useState(false);
  const [chronicCondition, setChronicCondition] = useState(false);
  const [result, setResult] = useState(null);
  const [guidanceModalOpen, setGuidanceModalOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const hi = language === "hi";

  const sampleChips = hi
    ? [
        { label: "सीने में दर्द", text: "सीने में तेज दर्द और सांस लेने में दिक्कत" },
        { label: "Hinglish: saans phool rahi hai", text: "seene mein dard aur saans phool rahi hai" },
        { label: "हल्का बुखार", text: "2 din se halka bukhar aur khansi hai" },
      ]
    : [
        { label: "Chest pain (red flag)", text: "Severe chest pain and shortness of breath" },
        { label: "Hinglish red flag", text: "seene mein dard aur saans lene mein takleef" },
        { label: "Routine fever", text: "Mild fever and dry cough since 2 days" },
      ];

  // Evaluates symptom text against clinical emergency triage rules without requiring an authenticated account.
  async function checkSymptoms(event) {
    event?.preventDefault();
    if (busy || symptoms.trim().length < 2) return;
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const triage = await apiRequest("/assistant/triage", "", {
        method: "POST",
        body: JSON.stringify({
          text: symptoms.trim(),
          age_band: ageBand,
          pregnancy,
          chronic_condition: chronicCondition,
          country_code: locationFilter.country_code || "IN",
          ...(locationFilter.postal_code?.trim() ? { postal_code: locationFilter.postal_code.trim() } : {}),
          ...(locationFilter.lat != null && locationFilter.lng != null ? { lat: locationFilter.lat, lng: locationFilter.lng } : {}),
          radius_km: Number(locationFilter.radius_km) || 25,
        }),
      });
      setResult(triage);
    } catch (requestError) {
      const msg = requestError.message || (hi ? "लक्षण मूल्यांकन विफल रहा।" : "Symptom check could not be completed.");
      setError(msg);
      toast(msg, "error", { language });
    } finally {
      setBusy(false);
    }
  }

  // Appends clinical clarifying question prompt to active symptoms input field for follow-up evaluation.
  function handleQuestionClick(questionText) {
    setSymptoms((prev) => (prev ? `${prev} ${questionText}` : questionText));
  }

  return (
    <section className="public-triage" aria-labelledby="public-triage-title">
      <span className="eyebrow">
        {authenticated
          ? (hi ? "शून्य LLM · नियम-आधारित सुरक्षा जाँच" : "ZERO-LLM · DETERMINISTIC SAFETY CHECK")
          : (hi ? "खाते की आवश्यकता नहीं" : "NO ACCOUNT REQUIRED")}
      </span>
      <h2 id="public-triage-title">{hi ? "तत्काल लक्षण जाँचें" : "Check urgent symptoms"}</h2>
      <p className="cv-triage-intro">
        {hi
          ? "तत्काल, नियम-आधारित सुरक्षा मार्गदर्शन के लिए लक्षण हिंदी या अंग्रेज़ी में बताएँ।"
          : "Describe symptoms in English, Hindi, or Hinglish for immediate, rule-based safety guidance."}
      </p>
      <form onSubmit={checkSymptoms} className="cv-triage-form">
        <LocationSearchBar value={locationFilter} onChange={setLocationFilter} language={language} compact />
        <label htmlFor="public-triage-symptoms" className="cv-triage-label">
          {hi ? "क्या हो रहा है?" : "What symptoms are you experiencing?"}
          <span className="cv-triage-hint">{hi ? "अपनी भाषा में सहजता से लिखें" : "Describe in your own words"}</span>
        </label>
        <div className="cv-chip-row" style={{ marginBottom: "8px" }}>
          {sampleChips.map((chip) => (
            <button
              key={chip.label}
              type="button"
              className="cv-filter-chip"
              onClick={() => setSymptoms(chip.text)}
            >
              {chip.label}
            </button>
          ))}
        </div>
        <textarea
          id="public-triage-symptoms"
          className="cv-triage-input"
          value={symptoms}
          onChange={(event) => setSymptoms(event.target.value)}
          placeholder={
            hi
              ? "उदाहरण: सीने में भारीपन, चक्कर आना या साँस लेने में दिक्कत…"
              : "For example: chest pressure, sudden dizziness, difficulty breathing…"
          }
          minLength={2}
          maxLength={4000}
          rows={4}
          required
        />
        <div className="cv-triage-modifiers">
          <label className="cv-triage-mod-field">
            <span>{hi ? "आयु वर्ग" : "Age band"}</span>
            <select value={ageBand} onChange={(e) => setAgeBand(e.target.value)}>
              <option value="adult">{hi ? "वयस्क" : "Adult"}</option>
              <option value="child">{hi ? "बच्चा" : "Child"}</option>
              <option value="infant">{hi ? "शिशु" : "Infant"}</option>
              <option value="elderly">{hi ? "वरिष्ठ" : "Elderly"}</option>
            </select>
          </label>
          <div className="cv-triage-mod-checks" role="group" aria-label={hi ? "अतिरिक्त स्वास्थ्य कारक" : "Additional health modifiers"}>
            <label className="cv-triage-mod-check">
              <input type="checkbox" checked={pregnancy} onChange={(e) => setPregnancy(e.target.checked)} />
              <span>{hi ? "गर्भावस्था" : "Pregnancy"}</span>
            </label>
            <label className="cv-triage-mod-check">
              <input type="checkbox" checked={chronicCondition} onChange={(e) => setChronicCondition(e.target.checked)} />
              <span>{hi ? "पुरानी बीमारी" : "Chronic condition"}</span>
            </label>
          </div>
        </div>
        <button
          className="cv-button cv-button-primary cv-full cv-triage-submit"
          type="submit"
          disabled={busy || symptoms.trim().length < 2}
        >
          {busy && <InlineSpinner />}
          {busy
            ? hi
              ? "जाँच हो रही है…"
              : "Evaluating safety…"
            : hi
            ? "सुरक्षा मार्गदर्शन पाएँ →"
            : "Get safety guidance →"}
        </button>
      </form>
      {busy && (
        <ThinkingIndicator
          variant="dots"
          stage={hi ? "लक्षणों और आपातकालीन संकेतों की जाँच हो रही है…" : "Screening symptoms for urgent red flags…"}
          subtext={hi ? "नियम-आधारित सुरक्षा मार्गदर्शन" : "Deterministic clinical safety evaluation"}
        />
      )}
      {error && (
        <div className="notice error cv-triage-error" role="alert">
          {error}
        </div>
      )}
      {result && (
        <div
          className={`triage-result ${
            result.urgency === "emergency"
              ? "emergency"
              : result.urgency === "urgent"
              ? "urgent"
              : "routine"
          }`}
          role={result.urgency === "emergency" ? "alert" : "status"}
        >
          <div className="cv-triage-result-header" style={{ flexWrap: "wrap", gap: "8px", alignItems: "center" }}>
            <span
              style={{ flexShrink: 0, whiteSpace: "nowrap" }}
              className={`cv-urgency-badge ${
                result.urgency === "emergency"
                  ? "emergency"
                  : result.urgency === "urgent"
                  ? "urgent"
                  : "routine"
              }`}
            >
              <CareIcon name={result.urgency === "emergency" ? "alert" : result.urgency === "urgent" ? "alert" : "info"} size={13} />{" "}
              {result.urgency === "emergency"
                ? (hi ? "आपातकालीन" : "Emergency")
                : result.urgency === "urgent"
                ? (hi ? "अतिशीघ्र" : "Urgent")
                : (hi ? "सामान्य" : "Routine")}
            </span>
            <strong>
              {result.urgency === "emergency"
                ? hi
                  ? "तत्काल आपातकालीन सहायता लें"
                  : "Seek emergency care immediately"
                : hi
                ? "सुरक्षा मूल्यांकन परिणाम"
                : `${result.urgency.toUpperCase()} Clinical Guidance`}
            </strong>
          </div>

          {result.emergency_warning && (
            <div className="notice error" role="alert">
              <strong>{result.emergency_warning}</strong>
            </div>
          )}

          <p className="cv-triage-summary">{result.summary}</p>
          <p className="cv-triage-guidance">{result.guidance}</p>

          {result.reported_symptoms?.length > 0 && (
            <div>
              <small className="cv-modal-meta">
                {hi ? "पहचाने गए लक्षण:" : "Identified symptoms:"}
              </small>
              <div className="cv-symptom-tag-list">
                {result.reported_symptoms.map((symptom, idx) => (
                  <span key={`${symptom}-${idx}`} className="cv-symptom-tag">
                    {symptom}
                  </span>
                ))}
              </div>
            </div>
          )}

          {result.urgency === "emergency" && (
            <>
              <div className="cv-emergency-banner-grid" aria-label={hi ? "तत्काल आपातकालीन नंबर" : "Immediate emergency helplines"}>
                {(result.emergency_numbers?.length ? result.emergency_numbers : ["112", "108", "14416"]).map((num, idx) => (
                  <a key={`${num}-${idx}`} href={`tel:${String(num).replace(/\D/g, "")}`} className="cv-emergency-card-link">
                    <strong>{num}</strong>
                    <span>{hi ? "आपातकालीन हेल्पलाइन" : "Emergency Helpline"}</span>
                  </a>
                ))}
              </div>
              {result.nearest_emergency_hospitals?.length > 0 && (
                <div style={{ marginTop: "0.75rem", display: "grid", gap: "0.45rem" }}>
                  <div style={{ fontWeight: 700, fontSize: "0.85rem" }}>
                    {hi ? "निकटतम सत्यापित आपातकालीन अस्पताल:" : "Nearest Verified Emergency Hospitals:"}
                  </div>
                  {result.nearest_emergency_hospitals.map((h) => (
                    <div key={h.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", padding: "0.5rem 0.65rem", borderRadius: "8px", border: "1px solid var(--cv-border)", background: "var(--cv-surface)" }}>
                      <div style={{ fontSize: "0.82rem" }}>
                        <strong>{h.name}</strong> — {h.city}{h.distance_km != null ? ` (~${h.distance_km} km straight-line)` : ""}
                      </div>
                      {(() => {
                        const hDir = resolveDirectionsUrl(h);
                        return hDir ? (
                          <a href={hDir} target="_blank" rel="noopener noreferrer" className="cv-button cv-button-secondary cv-card-action-btn" style={{ fontSize: "0.76rem", padding: "0 0.65rem" }}>
                            <CareIcon name="navigation" size={13} />
                            <span>{hi ? "दिशा-निर्देश" : "Directions"}</span>
                          </a>
                        ) : null;
                      })()}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {result.emergency_numbers?.length > 0 && result.urgency !== "emergency" && (
            <div className="cv-triage-emergency-callout">
              <b>{hi ? "आपातकालीन नंबर पर तुरंत कॉल करें:" : "Call emergency helpline now:"}</b>
              <div className="cv-emergency-pills">
                {result.emergency_numbers.map((number, index) => (
                  <a
                    key={`${number}-${index}`}
                    href={`tel:${String(number).replace(/\D/g, "")}`}
                    className="cv-emergency-pill"
                  >
                    <CareIcon name="phone" size={14} /> {number}
                  </a>
                ))}
              </div>
            </div>
          )}

          {result.possible_explanations?.length > 0 && (
            <div className="cv-followup-container">
              <div className="cv-followup-title">
                {hi ? "संभावित संदर्भ (निदान नहीं):" : "Possible context (educational only):"}
              </div>
              <ul className="cv-doctor-card-reasons">
                {result.possible_explanations.map((exp, idx) => (
                  <li key={idx}>{exp}</li>
                ))}
              </ul>
            </div>
          )}

          {result.recommended_next_steps?.length > 0 && (
            <div className="cv-followup-container">
              <div className="cv-followup-title">
                {hi ? "अनुशंसित अगले कदम:" : "Recommended next steps:"}
              </div>
              <ul className="cv-doctor-card-reasons">
                {result.recommended_next_steps.map((step, idx) => (
                  <li key={idx}>{step}</li>
                ))}
              </ul>
            </div>
          )}

          {result.follow_up_questions?.length > 0 && (
            <div className="cv-followup-container">
              <div className="cv-followup-title">
                {hi ? "अधिक जानकारी के लिए क्लिक करें:" : "Clarify details (click to add):"}
              </div>
              <div className="cv-followup-chips">
                {result.follow_up_questions.map((q, idx) => (
                  <button
                    key={idx}
                    type="button"
                    className="cv-followup-chip"
                    onClick={() => handleQuestionClick(q)}
                  >
                    + {q}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="cv-triage-handoff-row">
            <button
              type="button"
              className="cv-button cv-button-quiet"
              onClick={() => setGuidanceModalOpen(true)}
            >
              {hi ? "विस्तृत सुरक्षा सारांश देखें" : "Open safety summary"}
            </button>
            {onAskAssistant && result.urgency !== "emergency" && (
              <button
                type="button"
                className="cv-button cv-button-primary"
                onClick={() => onAskAssistant({ symptoms: symptoms.trim(), result })}
              >
                {hi ? "CareVoice AI सहायक से पूछें →" : "Ask CareVoice AI Assistant →"}
              </button>
            )}
            {(onExploreSpecialty || onNavigate) && result.urgency !== "emergency" && (
              <button
                type="button"
                className="cv-button cv-button-secondary"
                onClick={() => (onExploreSpecialty ? onExploreSpecialty(result.specialty_hint || "") : onNavigate?.("Find care"))}
              >
                {hi
                  ? `${result.specialty_hint ? `${result.specialty_hint} के ` : ""}सत्यापित डॉक्टर खोजें →`
                  : `Find Verified ${result.specialty_hint ? `${result.specialty_hint} ` : ""}Doctor →`}
              </button>
            )}
          </div>

          {result.recommended_doctors?.length > 0 && (
            <div className="cv-doctor-recommendations">
              <div className="cv-doctor-recommendations-title">
                <CareIcon name="stethoscope" size={15} />
                <span>
                  {hi ? "उपलब्ध सत्यापित विशेषज्ञ:" : "Verified Clinicians in Directory:"}
                </span>
              </div>
              <div className="cv-doctor-grid">
                {result.recommended_doctors.map((doc) => (
                  <div key={doc.doctor_id} className="cv-doctor-card">
                    <div className="cv-doctor-card-header">
                      <h4 className="cv-doctor-card-name">{formatDoctorName(doc.doctor_name)}</h4>
                      <div className="cv-doctor-card-specialty">{doc.specialty}</div>
                      {doc.hospital_name && (
                        <div className="cv-doctor-card-hospital">
                          <CareIcon name="building" size={12} />
                          <span>{doc.hospital_name}</span>
                        </div>
                      )}
                    </div>
                    {doc.match_reasons?.length > 0 && (
                      <ul className="cv-doctor-card-reasons">
                        {doc.match_reasons.slice(0, 2).map((reason, idx) => (
                          <li key={idx}>{reason}</li>
                        ))}
                      </ul>
                    )}
                    <div className="cv-doctor-card-footer">
                      <span className="cv-doctor-card-fee">
                        {doc.fee_formatted || formatMinorUnits(doc.fee_minor, doc.currency_code || "INR")}
                        {doc.distance_km != null ? ` · ~${doc.distance_km} km` : ""}
                      </span>
                      <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                        {(() => {
                          const docDir = resolveDirectionsUrl(doc);
                          return docDir ? (
                            <a href={docDir} target="_blank" rel="noopener noreferrer" className="cv-button cv-button-quiet cv-card-action-btn" style={{ fontSize: "0.76rem", padding: "0 0.6rem" }}>
                              <CareIcon name="navigation" size={13} />
                              <span>{hi ? "दिशा-निर्देश" : "Directions"}</span>
                            </a>
                          ) : null;
                        })()}
                        {(onBookDoctor || onNavigate) && (
                          <button
                            type="button"
                            className="cv-doctor-book-btn"
                            onClick={() => {
                              const handoff = {
                                ...doc,
                                doctorId: doc.doctor_id,
                                hospitalId: doc.hospital_id,
                                slotIso: doc.next_available_slot_iso || doc.available_slots?.[0] || "",
                                triageUrgency: result?.urgency || "routine",
                                specialtyHint: result?.specialty_hint || doc.specialty,
                              };
                              try {
                                window.sessionStorage.setItem("carevoice_pending_booking", JSON.stringify(handoff));
                              } catch { /* ignore */ }
                              if (onBookDoctor) onBookDoctor(handoff);
                              else onNavigate("Find care");
                            }}
                          >
                            {hi ? "निकटतम डॉक्टर बुक करें →" : "Book Nearest →"}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
      <SymptomGuidanceModal
        isOpen={guidanceModalOpen}
        onClose={() => setGuidanceModalOpen(false)}
        result={result}
        symptoms={symptoms.trim()}
        language={language}
        onAskAssistant={onAskAssistant}
        onExploreSpecialty={onExploreSpecialty}
      />
      <p className="triage-disclaimer">
        {result?.disclaimer ||
          (hi
            ? "यह सीमित जाँच आपातकाल को खारिज नहीं कर सकती और निदान नहीं है। खतरा हो तो अभी 112 या 108 पर कॉल करें।"
            : "This limited check cannot rule out an emergency and is not a diagnosis. If you may be in danger, call 112 or 108 now.")}
      </p>
    </section>
  );
}
