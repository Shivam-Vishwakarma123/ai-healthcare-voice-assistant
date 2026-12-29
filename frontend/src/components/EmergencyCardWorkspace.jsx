import { useCallback, useEffect, useState } from "react";
import { apiDownloadBlob, apiRequest } from "../services/api";
import { safeDownloadName } from "../services/roleAccess";
import CareIcon from "./CareIcons";
import { InlineSpinner, SkeletonLoader, TopProgressBar } from "./Loaders";
import { useToast } from "./ToastProvider";

export const OFFLINE_EMERGENCY_CARD_KEY = "carevoice_offline_emergency_card";

function toSvgDataUri(svgMarkup) {
  if (!svgMarkup || typeof svgMarkup !== "string" || !svgMarkup.trim().startsWith("<svg")) {
    return "";
  }
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svgMarkup)}`;
}

function saveOfflineSummary(card) {
  try {
    const summary = {
      full_name: card.full_name,
      blood_group: card.blood_group || "N/A",
      age: card.age,
      emergency_contact_name: card.emergency_contact_name || "",
      emergency_contact_phone: card.emergency_contact_phone || "",
      allergies: (card.allergies || []).slice(0, 6).map((a) => `${a.allergen_or_condition} (${a.severity})`),
      updated_at: new Date().toISOString(),
    };
    window.localStorage.setItem(OFFLINE_EMERGENCY_CARD_KEY, JSON.stringify(summary));
    return true;
  } catch {
    return false;
  }
}

export default function EmergencyCardWorkspace({ token, language = "en", onNavigate }) {
  const hi = language === "hi";
  const toast = useToast();

  const [loading, setLoading] = useState(true);
  const [card, setCard] = useState(null);
  const [includeMedsInQr, setIncludeMedsInQr] = useState(false);
  const [offlineEnabled, setOfflineEnabled] = useState(() => {
    try {
      return Boolean(window.localStorage.getItem(OFFLINE_EMERGENCY_CARD_KEY));
    } catch {
      return false;
    }
  });
  const [downloadingPdf, setDownloadingPdf] = useState(false);

  const loadCard = useCallback(async (withMeds) => {
    if (!token) return;
    setLoading(true);
    try {
      const data = await apiRequest(`/patients/me/emergency-card?include_medications=${withMeds ? "true" : "false"}`, token);
      setCard(data);
      if (offlineEnabled && data) {
        saveOfflineSummary(data);
      }
    } catch (err) {
      toast(
        err?.message || (hi ? "आपातकालीन स्वास्थ्य कार्ड लोड नहीं हो सका।" : "Could not load Emergency Health Card."),
        "error",
        { language },
      );
    } finally {
      setLoading(false);
    }
  }, [token, offlineEnabled, hi, language, toast]);

  useEffect(() => {
    loadCard(includeMedsInQr);
  }, [includeMedsInQr, loadCard]);

  function handleOfflineToggle(checked) {
    setOfflineEnabled(checked);
    if (checked && card) {
      if (saveOfflineSummary(card)) {
        toast(hi ? "आपातकालीन सारांश ऑफ़लाइन उपयोग के लिए सहेजा गया।" : "Minimal Emergency Card summary cached for offline view.", "success", { language });
      }
    } else {
      try {
        window.localStorage.removeItem(OFFLINE_EMERGENCY_CARD_KEY);
      } catch {
        // ignore storage errors
      }
      toast(hi ? "ऑफ़लाइन आपातकालीन सारांश हटा दिया गया।" : "Offline Emergency Card cache cleared.", "info", { language });
    }
  }

  async function handleDownloadPdf() {
    if (!token || downloadingPdf) return;
    setDownloadingPdf(true);
    try {
      const { blob, filename } = await apiDownloadBlob(
        `/patients/me/emergency-card/pdf?include_medications=${includeMedsInQr ? "true" : "false"}`,
        token,
      );
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = safeDownloadName(filename, "carevoice-emergency-health-card.pdf");
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast(hi ? "पॉकेट PDF डाउनलोड हो गया।" : "Pocket Emergency Health Card PDF downloaded.", "success", { language });
    } catch (err) {
      toast(err?.message || (hi ? "PDF डाउनलोड विफल रहा।" : "Could not download Emergency Card PDF."), "error", { language });
    } finally {
      setDownloadingPdf(false);
    }
  }

  const qrUri = toSvgDataUri(card?.qr_svg);

  return (
    <div className="cv-ecard-workspace">
      <TopProgressBar active={loading || downloadingPdf} label={hi ? "आपातकालीन कार्ड तैयार हो रहा है…" : "Preparing Emergency Health Card…"} />

      <div className="cv-page-title">
        <div>
          <span className="eyebrow">{hi ? "आपातकालीन तैयारी" : "IN CASE OF EMERGENCY (ICE)"}</span>
          <h1>{hi ? "आपातकालीन स्वास्थ्य कार्ड" : "Emergency Health Card"}</h1>
          <p>
            {hi
              ? "केवल सुरक्षित, ऑप्ट-इन और चिकित्सक द्वारा E-Sign किए गए विवरण — कभी भी ड्राफ़्ट AI नोट्स नहीं।"
              : "Opt-in ICE summary with severe allergies, emergency contact, and clinician E-signed medications only — never AI drafts."}
          </p>
        </div>
        <div className="cv-card-actions">
          <button type="button" className="cv-button cv-button-secondary" onClick={() => onNavigate?.("Profile")}>
            <CareIcon name="pen" size={14} />
            <span>{hi ? "प्रोफ़ाइल अपडेट करें" : "Edit Profile"}</span>
          </button>
          <button type="button" className="cv-button cv-button-primary" disabled={downloadingPdf || loading} onClick={handleDownloadPdf}>
            {downloadingPdf ? <InlineSpinner size={14} /> : <CareIcon name="download" size={15} />}
            <span>{hi ? "पॉकेट PDF डाउनलोड करें" : "Download Pocket PDF"}</span>
          </button>
        </div>
      </div>

      {loading && !card ? (
        <SkeletonLoader lines={5} label={hi ? "आपातकालीन कार्ड लोड हो रहा है…" : "Loading Emergency Health Card…"} />
      ) : card ? (
        <div className="cv-ecard-layout">
          {/* Sleek Printable/Scannable ICE Card */}
          <article className="cv-ice-card" aria-label={hi ? "आपातकालीन ICE स्वास्थ्य कार्ड" : "Emergency ICE Health Card"}>
            <div className="cv-ice-card-banner">
              <div>
                <span className="cv-ice-kicker">
                  <CareIcon name="heart-shield" size={14} />
                  <span>{hi ? "CareVoice आपातकालीन स्वास्थ्य कार्ड" : "CAREVOICE EMERGENCY HEALTH CARD"}</span>
                </span>
                <h2>{card.full_name}</h2>
                <p>
                  {card.age != null ? `${hi ? "आयु" : "Age"} ${card.age}` : (hi ? "आयु अज्ञात" : "Age not set")}
                  {" · "}
                  {card.gender ? String(card.gender).replace(/_/g, " ") : "—"}
                  {card.abha_id ? ` · ABHA: ${card.abha_id}` : ""}
                </p>
              </div>
              <div className="cv-ice-blood-pill" aria-label={hi ? "रक्त समूह" : "Blood group"}>
                <small>{hi ? "रक्त" : "BLOOD"}</small>
                <strong>{card.blood_group || "N/A"}</strong>
              </div>
            </div>

            <div className="cv-ice-card-body">
              <div className="cv-ice-section">
                <h3>{hi ? "आपातकालीन संपर्क (ICE)" : "Emergency Contact (ICE)"}</h3>
                {card.emergency_contact_phone || card.emergency_contact_name ? (
                  <div className="cv-ice-contact-row">
                    <div>
                      <strong>{card.emergency_contact_name || (hi ? "संपर्क व्यक्ति" : "ICE Contact")}</strong>
                      {card.emergency_contact_relation && <small className="cv-subtle"> ({card.emergency_contact_relation})</small>}
                    </div>
                    {card.emergency_contact_phone && (
                      <a className="cv-button cv-button-secondary cv-ice-phone-btn" href={`tel:${card.emergency_contact_phone}`}>
                        <CareIcon name="phone" size={14} />
                        <span>{card.emergency_contact_phone}</span>
                      </a>
                    )}
                  </div>
                ) : (
                  <p className="cv-subtle" style={{ margin: 0 }}>
                    {hi ? "अभी कोई आपातकालीन संपर्क जोड़ा नहीं गया। स्वास्थ्य प्रोफ़ाइल में जोड़ें।" : "No ICE contact saved yet. Add one in your Health profile."}
                  </p>
                )}
              </div>

              <div className="cv-ice-section">
                <h3>{hi ? "गंभीर एलर्जी व चेतावनियाँ" : "Active Allergies & Alerts"}</h3>
                {card.allergies?.length > 0 ? (
                  <div className="cv-ice-pills">
                    {card.allergies.map((a) => (
                      <span
                        key={a.id}
                        className={`cv-badge ${
                          a.severity === "life_threatening" || a.severity === "severe"
                            ? "cv-badge-danger"
                            : a.severity === "moderate"
                              ? "cv-badge-warning"
                              : "cv-badge-neutral"
                        }`}
                      >
                        <CareIcon name="alert" size={12} />
                        <span>{a.allergen_or_condition} ({String(a.severity || "mild").replace(/_/g, " ")})</span>
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="cv-subtle" style={{ margin: 0 }}>
                    {hi ? "कोई सक्रिय एलर्जी दर्ज नहीं है।" : "No active allergies recorded."}
                  </p>
                )}
              </div>

              <div className="cv-ice-section">
                <h3>{hi ? "सक्रिय अंतिम (E-Signed) दवाइयाँ" : "Active Finalized Medications"}</h3>
                {card.finalized_medications?.length > 0 ? (
                  <ul className="cv-ice-meds-list">
                    {card.finalized_medications.map((m, idx) => (
                      <li key={`${m.medication_name}-${idx}`}>
                        <strong>{m.medication_name}</strong>
                        {m.strength ? ` ${m.strength}` : ""}
                        {m.frequency ? <small className="cv-subtle"> · {m.frequency}</small> : null}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="cv-subtle" style={{ margin: 0 }}>
                    {hi ? "कोई हस्ताक्षरित (अंतिम) प्रिस्क्रिप्शन उपलब्ध नहीं।" : "No finalized clinician prescriptions on file (AI drafts are always excluded)."}
                  </p>
                )}
              </div>

              <div className="cv-ice-sos-strip">
                {(card.helplines || []).map((h) => (
                  <a key={h.number} href={`tel:${h.number}`} className="cv-ice-sos-pill">
                    <strong>{h.number}</strong>
                    <small>{hi ? h.label_hi : h.label}</small>
                  </a>
                ))}
              </div>
            </div>
          </article>

          {/* Locally Generated Offline QR + Privacy Controls */}
          <aside className="cv-card cv-ecard-qr-panel" aria-label={hi ? "ऑफ़लाइन QR कोड व गोपनीयता" : "Offline QR code and privacy controls"}>
            <div className="cv-ecard-qr-head">
              <CareIcon name="qr" size={18} />
              <div>
                <h2>{hi ? "ऑफ़लाइन ICE QR कोड" : "Offline ICE QR Code"}</h2>
                <p className="cv-subtle">
                  {hi ? "सीधे सर्वर पर स्थानीय रूप से जनरेट — कोई बाहरी QR सेवा नहीं।" : "Generated locally — zero third-party QR services."}
                </p>
              </div>
            </div>

            {qrUri && (
              <div className="cv-ecard-qr-frame">
                <img
                  src={qrUri}
                  alt={hi ? "आपातकालीन स्वास्थ्य कार्ड QR कोड" : "Emergency Health Card QR code"}
                  width={184}
                  height={184}
                />
              </div>
            )}

            <div className="cv-ecard-toggles">
              <label className="cv-toggle-row">
                <input
                  type="checkbox"
                  checked={includeMedsInQr}
                  onChange={(e) => setIncludeMedsInQr(e.target.checked)}
                />
                <span>{hi ? "QR में अंतिम दवाइयों के नाम शामिल करें" : "Include finalized medication names in QR"}</span>
              </label>

              <label className="cv-toggle-row">
                <input
                  type="checkbox"
                  checked={offlineEnabled}
                  onChange={(e) => handleOfflineToggle(e.target.checked)}
                />
                <span>{hi ? "ऑफ़लाइन बैनर के लिए संक्षिप्त सारांश इस ब्राउज़र में सहेजें" : "Keep minimal summary on this device for offline access"}</span>
              </label>
            </div>

            <pre className="cv-ecard-qr-preview" aria-label={hi ? "QR टेक्स्ट सारांश" : "QR encoded text summary"}>
              {card.qr_payload_text}
            </pre>

            <button type="button" className="cv-button cv-button-primary" style={{ width: "100%" }} disabled={downloadingPdf} onClick={handleDownloadPdf}>
              {downloadingPdf ? <InlineSpinner size={14} /> : <CareIcon name="download" size={15} />}
              <span>{hi ? "पॉकेट PDF डाउनलोड करें" : "Download Pocket PDF"}</span>
            </button>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
