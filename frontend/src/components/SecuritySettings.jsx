import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import {
  getWebAuthnEnvironmentIssue,
  serializeRegistrationCredential,
  toPublicKeyCreationOptions,
} from "../services/webauthn";
import CareIcon from "./CareIcons";
import Modal from "./Modal";
import { InlineSpinner, SkeletonLoader, TopProgressBar } from "./Loaders";
import { useToast } from "./ToastProvider";

function formatIST(value, hi = false) {
  if (!value) return hi ? "अभी उपयोग नहीं हुआ" : "Never used";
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

const EVENT_LABELS_HI = {
  "auth.passkey.registered": "पासकी पंजीकृत की गई",
  "auth.passkey.revoked": "पासकी रद्द की गई",
  "auth.passkey.login": "पासकी से साइन इन हुआ",
  "auth.passkey.clone_suspected": "संदिग्ध पासकी काउंटर अस्वीकार किया गया",
  "auth.passkey.register_reauth_failed": "पासकी सेटअप पासवर्ड सत्यापन विफल",
  "auth.session.revoked": "डिवाइस सत्र रद्द किया गया",
  "auth.sessions.revoked_others": "अन्य डिवाइस सत्र रद्द किए गए",
  "auth.totp.enabled": "ऑथेंटिकेटर 2FA सक्षम किया गया",
  "auth.totp.disabled": "ऑथेंटिकेटर 2FA बंद किया गया",
  "auth.totp.setup_reauth_failed": "2FA सेटअप पासवर्ड सत्यापन विफल",
  "auth.totp.backup_code_used": "2FA रिकवरी कोड का उपयोग हुआ",
};

function eventIconName(action) {
  if (action.includes("clone_suspected") || action.includes("failed")) return "alert";
  if (action.includes("passkey.registered") || action.includes("passkey.login")) return "key";
  if (action.includes("passkey.revoked")) return "trash";
  if (action.includes("totp")) return "smartphone";
  return "shield-check";
}

function eventToneClass(action) {
  if (action.includes("clone_suspected") || action.includes("failed")) return "danger";
  if (action.includes("revoked") || action.includes("totp.disabled")) return "warning";
  return "success";
}

function toSvgDataUri(svgMarkup) {
  if (!svgMarkup || typeof svgMarkup !== "string" || !svgMarkup.trim().startsWith("<svg")) {
    return "";
  }
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svgMarkup)}`;
}

function buildLocalhostSwitchUrl(rpHost = "localhost") {
  if (typeof window === "undefined") return `http://${rpHost}:3000/`;
  const { protocol, port, pathname, search, hash } = window.location;
  const targetPort = port ? `:${port}` : "";
  return `${protocol}//${rpHost}${targetPort}${pathname || "/"}${search || ""}${hash || ""}`;
}

// Shared Security & Passkeys workspace accessible to all 5 authenticated roles.
export default function SecuritySettings({ token, user, language = "en" }) {
  const hi = language === "hi";
  const toast = useToast();

  const [loading, setLoading] = useState(true);
  const [passkeys, setPasskeys] = useState([]);
  const [recentEvents, setRecentEvents] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [rpInfo, setRpInfo] = useState({ rp_id: "localhost", rp_name: "CareVoice Health", allowed_origins: [] });

  const [deviceLabel, setDeviceLabel] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [registering, setRegistering] = useState(false);
  const [formError, setFormError] = useState("");

  const [revokePasskeyTarget, setRevokePasskeyTarget] = useState(null);
  const [revokingPasskey, setRevokingPasskey] = useState(false);

  const [revokingSessionId, setRevokingSessionId] = useState(null);
  const [confirmRevokeOthersOpen, setConfirmRevokeOthersOpen] = useState(false);
  const [revokingOthers, setRevokingOthers] = useState(false);

  // Authenticator App 2FA (TOTP) state
  const [totpStatus, setTotpStatus] = useState({ enabled: false, verified_at: null, backup_codes_remaining: 0, pending_setup: false });
  const [totpPassword, setTotpPassword] = useState("");
  const [totpSetupData, setTotpSetupData] = useState(null);
  const [totpVerifyCode, setTotpVerifyCode] = useState("");
  const [totpBusy, setTotpBusy] = useState(false);
  const [totpError, setTotpError] = useState("");
  const [oneTimeBackupCodes, setOneTimeBackupCodes] = useState([]);
  const [backupCopied, setBackupCopied] = useState(false);
  const [secretCopied, setSecretCopied] = useState(false);
  const [disableModalOpen, setDisableModalOpen] = useState(false);
  const [disablePassword, setDisablePassword] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [disableError, setDisableError] = useState("");

  const envStatus = getWebAuthnEnvironmentIssue(rpInfo.rp_id);
  const otherSessionsCount = sessions.filter((item) => !item.is_current).length;
  const isLoopbackIp = typeof window !== "undefined" && window.location?.hostname === "127.0.0.1";
  const localhostTargetHost = rpInfo.rp_id && rpInfo.rp_id !== "127.0.0.1" ? rpInfo.rp_id : "localhost";
  const localhostSwitchUrl = buildLocalhostSwitchUrl(localhostTargetHost);
  const localhostSwitchDisplay = (() => {
    const port = typeof window !== "undefined" && window.location?.port ? `:${window.location.port}` : ":3000";
    return `http://${localhostTargetHost}${port}`;
  })();

  const loadSecurityData = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const [passkeyData, sessionRows, totpData] = await Promise.all([
        apiRequest("/auth/passkeys", token),
        apiRequest("/auth/sessions", token),
        apiRequest("/auth/2fa/status", token).catch(() => ({
          enabled: false,
          verified_at: null,
          backup_codes_remaining: 0,
          pending_setup: false,
        })),
      ]);
      setPasskeys(Array.isArray(passkeyData?.passkeys) ? passkeyData.passkeys : []);
      setRecentEvents(Array.isArray(passkeyData?.recent_events) ? passkeyData.recent_events : []);
      setRpInfo({
        rp_id: passkeyData?.rp_id || "localhost",
        rp_name: passkeyData?.rp_name || "CareVoice Health",
        allowed_origins: Array.isArray(passkeyData?.allowed_origins) ? passkeyData.allowed_origins : [],
      });
      setSessions(Array.isArray(sessionRows) ? sessionRows : []);
      setTotpStatus(totpData || { enabled: false, verified_at: null, backup_codes_remaining: 0, pending_setup: false });
    } catch (err) {
      toast(
        err?.message || (hi ? "सुरक्षा विवरण लोड नहीं हो सके।" : "Could not load security settings."),
        "error",
        { language },
      );
    } finally {
      setLoading(false);
    }
  }, [token, hi, language, toast]);

  useEffect(() => {
    loadSecurityData();
  }, [loadSecurityData]);

  async function handleRegisterPasskey(event) {
    event.preventDefault();
    setFormError("");
    if (!envStatus.supported) {
      setFormError(
        envStatus.reason === "raw_ip"
          ? (hi
              ? `ब्राउज़र सुरक्षा के कारण पासकी 127.0.0.1 जैसे कच्चे IP पर काम नहीं करती। कृपया http://${envStatus.expectedHost}:3000 या HTTPS पर खोलें।`
              : `Browsers block WebAuthn passkeys on raw IP addresses. Open this portal on http://${envStatus.expectedHost}:3000 or HTTPS to register a passkey.`)
          : (hi
              ? "इस ब्राउज़र या असुरक्षित संदर्भ में पासकी उपलब्ध नहीं है।"
              : "Passkeys are unavailable in this browser or non-secure context."),
      );
      return;
    }
    if (!currentPassword) {
      setFormError(hi ? "पासकी जोड़ने से पहले अपना वर्तमान पासवर्ड दर्ज करें।" : "Enter your current password to verify your identity first.");
      return;
    }

    setRegistering(true);
    try {
      const label = deviceLabel.trim() || (hi ? "मेरा पासकी डिवाइस" : "My passkey device");
      const challengePayload = await apiRequest("/auth/passkeys/register/options", token, {
        method: "POST",
        body: JSON.stringify({ current_password: currentPassword, device_label: label }),
      });
      const publicKey = toPublicKeyCreationOptions(challengePayload.options);
      const credential = await navigator.credentials.create({ publicKey });
      if (!credential) {
        throw new Error(hi ? "पासकी निर्माण रद्द कर दिया गया।" : "Passkey creation was cancelled.");
      }
      await apiRequest("/auth/passkeys/register/verify", token, {
        method: "POST",
        body: JSON.stringify({
          credential: serializeRegistrationCredential(credential),
          device_label: challengePayload.device_label || label,
          challenge: challengePayload.challenge,
        }),
      });
      setCurrentPassword("");
      setDeviceLabel("");
      toast(hi ? "पासकी सफलतापूर्वक जोड़ी गई।" : "Passkey registered on your account.", "success", { language });
      await loadSecurityData();
    } catch (err) {
      if (err?.name === "NotAllowedError") {
        setFormError(hi ? "ब्राउज़र या डिवाइस ने पासकी अनुरोध रद्द कर दिया।" : "Passkey prompt was cancelled or timed out.");
      } else {
        setFormError(err?.message || (hi ? "पासकी पंजीकृत नहीं हो सकी।" : "Could not register passkey."));
      }
    } finally {
      setRegistering(false);
    }
  }

  async function confirmRevokePasskey() {
    if (!revokePasskeyTarget) return;
    setRevokingPasskey(true);
    try {
      await apiRequest(`/auth/passkeys/${revokePasskeyTarget.id}`, token, { method: "DELETE" });
      toast(hi ? "पासकी रद्द कर दी गई।" : "Passkey revoked.", "success", { language });
      setRevokePasskeyTarget(null);
      await loadSecurityData();
    } catch (err) {
      toast(err?.message || (hi ? "पासकी रद्द नहीं हो सकी।" : "Could not revoke passkey."), "error", { language });
    } finally {
      setRevokingPasskey(false);
    }
  }

  async function handleRevokeSession(sessionId) {
    setRevokingSessionId(sessionId);
    try {
      await apiRequest(`/auth/sessions/${encodeURIComponent(sessionId)}`, token, { method: "DELETE" });
      toast(hi ? "डिवाइस सत्र रद्द कर दिया गया।" : "Device session revoked.", "success", { language });
      await loadSecurityData();
    } catch (err) {
      toast(err?.message || (hi ? "सत्र रद्द नहीं हो सका।" : "Could not revoke session."), "error", { language });
    } finally {
      setRevokingSessionId(null);
    }
  }

  async function handleRevokeOtherSessions() {
    setRevokingOthers(true);
    try {
      const result = await apiRequest("/auth/sessions/revoke-others", token, { method: "POST" });
      const count = Number(result?.revoked_count || 0);
      toast(
        hi
          ? `${count} अन्य डिवाइस सत्र साइन आउट कर दिए गए।`
          : `Signed out ${count} other active ${count === 1 ? "session" : "sessions"}.`,
        "success",
        { language },
      );
      setConfirmRevokeOthersOpen(false);
      await loadSecurityData();
    } catch (err) {
      toast(err?.message || (hi ? "अन्य सत्र साइन आउट नहीं हो सके।" : "Could not revoke other sessions."), "error", { language });
    } finally {
      setRevokingOthers(false);
    }
  }

  async function handleStartTotpSetup(event) {
    event.preventDefault();
    setTotpError("");
    if (!totpPassword) {
      setTotpError(hi ? "सेटअप शुरू करने के लिए अपना वर्तमान पासवर्ड दर्ज करें।" : "Enter your current password to start 2FA setup.");
      return;
    }
    setTotpBusy(true);
    try {
      const setup = await apiRequest("/auth/2fa/setup", token, {
        method: "POST",
        body: JSON.stringify({ current_password: totpPassword }),
      });
      setTotpSetupData(setup);
      setTotpPassword("");
      setTotpVerifyCode("");
      setOneTimeBackupCodes([]);
      toast(hi ? "QR कोड स्कैन करें और 6-अंकों का कोड दर्ज करें।" : "Scan the QR code with your authenticator app, then enter the 6-digit code.", "info", { language });
    } catch (err) {
      setTotpError(err?.message || (hi ? "2FA सेटअप शुरू नहीं हो सका।" : "Could not start Authenticator 2FA setup."));
    } finally {
      setTotpBusy(false);
    }
  }

  async function handleVerifyEnableTotp(event) {
    event.preventDefault();
    setTotpError("");
    const cleanCode = totpVerifyCode.replace(/\D/g, "");
    if (cleanCode.length !== 6) {
      setTotpError(hi ? "कृपया 6-अंकों का वैध ऑथेंटिकेटर कोड दर्ज करें।" : "Enter a valid 6-digit code from your authenticator app.");
      return;
    }
    setTotpBusy(true);
    try {
      const result = await apiRequest("/auth/2fa/verify-enable", token, {
        method: "POST",
        body: JSON.stringify({ code: cleanCode }),
      });
      setTotpSetupData(null);
      setTotpVerifyCode("");
      setOneTimeBackupCodes(Array.isArray(result?.backup_codes) ? result.backup_codes : []);
      setBackupCopied(false);
      toast(hi ? "ऑथेंटिकेटर 2FA सफलतापूर्वक सक्षम हुआ।" : "Authenticator 2FA enabled. Save your 8 recovery codes now.", "success", { language });
      await loadSecurityData();
    } catch (err) {
      setTotpError(err?.message || (hi ? "कोड सत्यापित नहीं हो सका।" : "Could not verify authenticator code."));
    } finally {
      setTotpBusy(false);
    }
  }

  async function handleDisableTotp(event) {
    event.preventDefault();
    setDisableError("");
    if (!disablePassword || !disableCode.trim()) {
      setDisableError(hi ? "वर्तमान पासवर्ड और 6-अंकों का कोड या रिकवरी कोड आवश्यक है।" : "Enter both your current password and a 6-digit TOTP or recovery code.");
      return;
    }
    setTotpBusy(true);
    try {
      await apiRequest("/auth/2fa/disable", token, {
        method: "POST",
        body: JSON.stringify({ current_password: disablePassword, code: disableCode.trim() }),
      });
      setDisableModalOpen(false);
      setDisablePassword("");
      setDisableCode("");
      setOneTimeBackupCodes([]);
      toast(hi ? "ऑथेंटिकेटर 2FA बंद कर दिया गया।" : "Authenticator 2FA disabled.", "success", { language });
      await loadSecurityData();
    } catch (err) {
      setDisableError(err?.message || (hi ? "2FA बंद नहीं किया जा सका।" : "Could not disable Authenticator 2FA."));
    } finally {
      setTotpBusy(false);
    }
  }

  async function copyText(text, onDone) {
    try {
      await navigator.clipboard.writeText(text);
      onDone(true);
      window.setTimeout(() => onDone(false), 2000);
    } catch {
      toast(hi ? "क्लिपबोर्ड में कॉपी नहीं हो सका।" : "Could not copy to clipboard.", "error", { language });
    }
  }

  const envNoticeText =
    envStatus.reason === "raw_ip"
      ? (hi
          ? `नोट: ब्राउज़र सुरक्षा नीति 127.0.0.1 जैसे कच्चे IP पर WebAuthn पासकी रोकती है। पासकी पंजीकरण और परीक्षण के लिए http://${envStatus.expectedHost}:3000 या HTTPS का उपयोग करें।`
          : `Browser security blocks WebAuthn passkeys on raw IP addresses (like 127.0.0.1). Open CareVoice on http://${envStatus.expectedHost}:3000 (or HTTPS) to add or use passkeys.`)
      : envStatus.reason === "insecure_context"
        ? (hi
            ? "पासकी के लिए HTTPS या localhost जैसा सुरक्षित संदर्भ आवश्यक है।"
            : "Passkeys require a secure context (HTTPS or localhost).")
        : envStatus.reason === "unsupported_browser"
          ? (hi
              ? "यह ब्राउज़र WebAuthn पासकी का समर्थन नहीं करता। आप पासवर्ड व सत्र प्रबंधन जारी रख सकते हैं।"
              : "This browser does not support WebAuthn passkeys. Password login and session governance remain active.")
          : null;

  return (
    <div className="cv-security-workspace">
      <TopProgressBar active={loading || registering || revokingPasskey || revokingOthers || totpBusy} label={hi ? "सुरक्षा विवरण लोड हो रहा है…" : "Updating security controls…"} />

      <div className="cv-page-title">
        <div>
          <span className="eyebrow">{hi ? "खाता सुरक्षा" : "ACCOUNT SECURITY"}</span>
          <h1>{hi ? "सुरक्षा व पासकी" : "Security & Passkeys"}</h1>
          <p>
            {hi
              ? "अपनी बायोमेट्रिक पासकी, सक्रिय डिवाइस सत्र और सुरक्षा गतिविधि प्रबंधित करें। यह कार्यक्षेत्र सभी भूमिकाओं के लिए उपलब्ध है।"
              : "Manage biometric passkeys, active signed-in devices, and recent non-PHI security activity for your account."}
          </p>
        </div>
        <button
          type="button"
          className="cv-button cv-button-secondary"
          onClick={loadSecurityData}
          disabled={loading}
        >
          <CareIcon name="refresh" size={15} />
          <span>{hi ? "रीफ़्रेश करें" : "Refresh"}</span>
        </button>
      </div>

      <div className="cv-security-grid">
        {/* CARD 1: Passkeys & Biometric Login */}
        <section className="cv-card cv-security-card" aria-labelledby="sec-passkeys-heading">
          <div className="cv-security-card-head">
            <span className="cv-security-icon-tile" aria-hidden="true">
              <CareIcon name="key" size={18} />
            </span>
            <div>
              <h2 id="sec-passkeys-heading">{hi ? "पासकी और बायोमेट्रिक साइन-इन" : "Passkeys & Biometric Login"}</h2>
              <p className="cv-subtle">
                {hi
                  ? "डिवाइस बायोमेट्रिक्स या हार्डवेयर कुंजी के साथ तेज़ और फ़िशिंग-सुरक्षित साइन-इन।"
                  : "Phishing-resistant sign-in using your device fingerprint, face unlock, or hardware security key."}
              </p>
            </div>
          </div>

          {envNoticeText && (
            <div className="cv-alert cv-alert-warning cv-security-env-banner" role="note">
              <div className="cv-security-env-copy">
                <CareIcon name="alert" size={16} />
                <span>{envNoticeText}</span>
              </div>
              {isLoopbackIp && (
                <a
                  href={localhostSwitchUrl}
                  className="cv-button cv-button-primary cv-security-switch-btn"
                >
                  <span>{hi ? `${localhostSwitchDisplay} पर जाएँ →` : `Switch to ${localhostSwitchDisplay} →`}</span>
                </a>
              )}
            </div>
          )}

          <form className="cv-security-form" onSubmit={handleRegisterPasskey} autoComplete="off">
            <div className="cv-security-form-grid">
              <label className="cv-security-field">
                <span>{hi ? "डिवाइस का नाम" : "Device label"}</span>
                <input
                  type="text"
                  name="passkey_device_label"
                  autoComplete="off"
                  data-lpignore="true"
                  data-form-type="other"
                  aria-autocomplete="none"
                  className="cv-input"
                  maxLength={120}
                  value={deviceLabel}
                  onChange={(e) => setDeviceLabel(e.target.value)}
                  placeholder={hi ? "जैसे, मेरा Ubuntu लैपटॉप / Pixel फ़ोन" : "e.g., My Ubuntu Laptop / Pixel Phone"}
                />
              </label>

              <label className="cv-security-field">
                <span>{hi ? "वर्तमान पासवर्ड (पुष्टि आवश्यक)" : "Current password (step-up verification)"}</span>
                <input
                  type="password"
                  name="passkey_current_password"
                  autoComplete="current-password"
                  className="cv-input"
                  required
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder={hi ? "अपना वर्तमान पासवर्ड दर्ज करें" : "Re-enter your password"}
                />
              </label>
            </div>

            {formError && (
              <div className="cv-alert cv-alert-danger" role="alert">
                <CareIcon name="alert" size={16} />
                <span>{formError}</span>
              </div>
            )}

            <div className="cv-security-form-actions">
              <span className="cv-subtle cv-security-rp-note">
                {hi ? "RP डोमेन:" : "RP Domain:"} <code>{rpInfo.rp_id}</code> · {user?.email}
              </span>
              <button
                type="submit"
                className="cv-button cv-button-primary"
                disabled={registering || !envStatus.supported}
              >
                {registering ? <InlineSpinner /> : <CareIcon name="plus" size={15} />}
                <span>{registering ? (hi ? "पासकी बन रही है…" : "Creating passkey…") : (hi ? "पासकी जोड़ें" : "Add Passkey")}</span>
              </button>
            </div>
          </form>

          <div className="cv-security-sublist">
            <h3>{hi ? "पंजीकृत पासकी" : "Registered passkeys"}</h3>
            {loading ? (
              <SkeletonLoader lines={3} label={hi ? "पासकी लोड हो रही हैं…" : "Loading passkeys…"} compact />
            ) : passkeys.length === 0 ? (
              <div className="cv-security-empty">
                <CareIcon name="key" size={18} />
                <p>{hi ? "अभी कोई पासकी पंजीकृत नहीं है। ऊपर अपना पासवर्ड सत्यापित करके एक जोड़ें।" : "No passkeys registered yet. Verify your password above to add your first device."}</p>
              </div>
            ) : (
              <ul className="cv-security-list">
                {passkeys.map((pk) => {
                  const isActive = pk.status === "active";
                  return (
                    <li key={pk.id} className={`cv-security-row ${isActive ? "" : "is-revoked"}`}>
                      <div className="cv-security-row-main">
                        <span className="cv-security-row-icon" aria-hidden="true">
                          <CareIcon name="key" size={15} />
                        </span>
                        <div className="cv-security-row-copy">
                          <div className="cv-security-row-title">
                            <strong>{pk.device_label}</strong>
                            <span className={`cv-badge ${isActive ? "cv-badge-success" : "cv-badge-neutral"}`}>
                              {isActive ? (hi ? "सक्रिय" : "Active") : (hi ? "रद्द" : "Revoked")}
                            </span>
                          </div>
                          <small>
                            {pk.user_agent_summary || (hi ? "वेब ब्राउज़र" : "Web browser")}
                            {" · "}
                            {hi ? "जोड़ी गई:" : "Added:"} {formatIST(pk.created_at, hi)}
                          </small>
                          <small>
                            {hi ? "अंतिम उपयोग:" : "Last used:"} {formatIST(pk.last_used_at, hi)}
                          </small>
                        </div>
                      </div>
                      {isActive && (
                        <button
                          type="button"
                          className="cv-button cv-button-danger cv-security-row-btn"
                          onClick={() => setRevokePasskeyTarget(pk)}
                        >
                          <CareIcon name="trash" size={14} />
                          <span>{hi ? "रद्द करें" : "Revoke"}</span>
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </section>

        {/* CARD 2: Authenticator App 2FA (TOTP + Backup Codes — Works on ANY Device/IP) */}
        <section className="cv-card cv-security-card" aria-labelledby="sec-totp-heading">
          <div className="cv-security-card-head cv-security-card-head-split">
            <div className="cv-security-head-left">
              <span className="cv-security-icon-tile" aria-hidden="true">
                <CareIcon name="smartphone" size={18} />
              </span>
              <div>
                <h2 id="sec-totp-heading">{hi ? "ऑथेंटिकेटर ऐप 2FA (TOTP)" : "Authenticator App 2FA (TOTP)"}</h2>
                <p className="cv-subtle">
                  {hi
                    ? "किसी भी डिवाइस या IP पर काम करता है — Google Authenticator, Authy, या 1Password के साथ।"
                    : "Works on any device or IP — compatible with Google Authenticator, Authy, Bitwarden, or 1Password."}
                </p>
              </div>
            </div>
            <span className={`cv-badge ${totpStatus.enabled ? "cv-badge-success" : "cv-badge-neutral"}`}>
              {totpStatus.enabled ? (hi ? "सक्रिय" : "Enabled") : (hi ? "बंद" : "Not enabled")}
            </span>
          </div>

          {oneTimeBackupCodes.length > 0 && (
            <div className="cv-alert cv-alert-warning cv-totp-backup-box" role="status">
              <div className="cv-totp-backup-head">
                <strong>
                  <CareIcon name="shield-check" size={15} />{" "}
                  {hi ? "अपने 8 एकल-उपयोग रिकवरी कोड अभी सुरक्षित करें (केवल एक बार दिखेंगे)" : "Save your 8 one-time recovery codes now (shown once)"}
                </strong>
                <button
                  type="button"
                  className="cv-button cv-button-secondary"
                  onClick={() => copyText(oneTimeBackupCodes.join("\n"), setBackupCopied)}
                >
                  <CareIcon name={backupCopied ? "check" : "copy"} size={14} />
                  <span>{backupCopied ? (hi ? "कॉपी हो गया" : "Copied") : (hi ? "कोड कॉपी करें" : "Copy codes")}</span>
                </button>
              </div>
              <div className="cv-totp-backup-grid">
                {oneTimeBackupCodes.map((code) => (
                  <code key={code}>{code}</code>
                ))}
              </div>
            </div>
          )}

          {totpStatus.enabled ? (
            <div className="cv-totp-enabled-box">
              <div className="cv-totp-meta">
                <div>
                  <strong>{hi ? "दो-कारक सुरक्षा चालू है" : "Two-factor protection is active"}</strong>
                  <small className="cv-subtle">
                    {hi ? "सत्यापित:" : "Verified:"} {formatIST(totpStatus.verified_at, hi)} ·{" "}
                    {hi
                      ? `${totpStatus.backup_codes_remaining} रिकवरी कोड शेष`
                      : `${totpStatus.backup_codes_remaining} recovery code${totpStatus.backup_codes_remaining === 1 ? "" : "s"} remaining`}
                  </small>
                </div>
                <button
                  type="button"
                  className="cv-button cv-button-danger"
                  onClick={() => { setDisableError(""); setDisableModalOpen(true); }}
                >
                  <CareIcon name="x" size={14} />
                  <span>{hi ? "2FA बंद करें" : "Disable 2FA"}</span>
                </button>
              </div>
            </div>
          ) : totpSetupData ? (
            <form className="cv-totp-setup-panel" onSubmit={handleVerifyEnableTotp}>
              <div className="cv-totp-qr-row">
                <div className="cv-totp-qr-frame">
                  <img
                    src={toSvgDataUri(totpSetupData.qr_svg)}
                    alt={hi ? "ऑथेंटिकेटर ऐप QR कोड" : "Authenticator app setup QR code"}
                    width={156}
                    height={156}
                  />
                </div>
                <div className="cv-totp-instructions">
                  <strong>{hi ? "चरण 1: QR कोड स्कैन करें" : "Step 1: Scan QR code"}</strong>
                  <p className="cv-subtle">
                    {hi
                      ? "अपना ऑथेंटिकेटर ऐप खोलें और इस स्थानीय रूप से जनरेट QR कोड को स्कैन करें या नीचे दी गई कुंजी दर्ज करें।"
                      : "Open your authenticator app and scan this locally generated QR code, or enter the setup key manually:"}
                  </p>
                  <div className="cv-totp-secret-row">
                    <code>{totpSetupData.secret_base32}</code>
                    <button
                      type="button"
                      className="cv-button cv-button-quiet"
                      onClick={() => copyText(totpSetupData.secret_base32, setSecretCopied)}
                    >
                      <CareIcon name={secretCopied ? "check" : "copy"} size={14} />
                      <span>{secretCopied ? (hi ? "कॉपी हुआ" : "Copied") : (hi ? "कॉपी" : "Copy")}</span>
                    </button>
                  </div>
                </div>
              </div>

              <label className="cv-security-field">
                <span>{hi ? "चरण 2: 6-अंकों का कोड दर्ज करें" : "Step 2: Enter 6-digit verification code"}</span>
                <input
                  type="text"
                  name="totp_verify_code"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  className="cv-input cv-totp-code-input"
                  value={totpVerifyCode}
                  onChange={(e) => setTotpVerifyCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                  placeholder="123456"
                  required
                />
              </label>

              {totpError && (
                <div className="cv-alert cv-alert-danger" role="alert">
                  <CareIcon name="alert" size={16} />
                  <span>{totpError}</span>
                </div>
              )}

              <div className="cv-card-actions">
                <button
                  type="button"
                  className="cv-button cv-button-secondary"
                  disabled={totpBusy}
                  onClick={() => { setTotpSetupData(null); setTotpError(""); setTotpVerifyCode(""); }}
                >
                  {hi ? "रद्द करें" : "Cancel"}
                </button>
                <button
                  type="submit"
                  className="cv-button cv-button-primary"
                  disabled={totpBusy || totpVerifyCode.length !== 6}
                >
                  {totpBusy ? <InlineSpinner size={14} /> : <CareIcon name="shield-check" size={15} />}
                  <span>{hi ? "सत्यापित करें व 2FA चालू करें" : "Verify & Enable 2FA"}</span>
                </button>
              </div>
            </form>
          ) : (
            <form className="cv-security-form" onSubmit={handleStartTotpSetup} autoComplete="off">
              <label className="cv-security-field">
                <span>{hi ? "2FA सेटअप शुरू करने के लिए वर्तमान पासवर्ड दर्ज करें" : "Current password to start 2FA setup"}</span>
                <input
                  type="password"
                  name="totp_setup_password"
                  autoComplete="current-password"
                  className="cv-input"
                  required
                  value={totpPassword}
                  onChange={(e) => setTotpPassword(e.target.value)}
                  placeholder={hi ? "अपना वर्तमान पासवर्ड दर्ज करें" : "Re-enter your password"}
                />
              </label>
              {totpError && (
                <div className="cv-alert cv-alert-danger" role="alert">
                  <CareIcon name="alert" size={16} />
                  <span>{totpError}</span>
                </div>
              )}
              <div className="cv-security-form-actions">
                <span className="cv-subtle">
                  {hi ? "8 एकल-उपयोग रिकवरी कोड शामिल हैं।" : "Includes 8 single-use backup recovery codes."}
                </span>
                <button type="submit" className="cv-button cv-button-primary" disabled={totpBusy}>
                  {totpBusy ? <InlineSpinner size={14} /> : <CareIcon name="qr" size={15} />}
                  <span>{hi ? "ऑथेंटिकेटर 2FA सेटअप करें" : "Set up Authenticator 2FA"}</span>
                </button>
              </div>
            </form>
          )}
        </section>

        {/* CARD 3: Active Sessions & Devices */}
        <section className="cv-card cv-security-card cv-security-card-wide" aria-labelledby="sec-sessions-heading">
          <div className="cv-security-card-head cv-security-card-head-split">
            <div className="cv-security-head-left">
              <span className="cv-security-icon-tile" aria-hidden="true">
                <CareIcon name="monitor" size={18} />
              </span>
              <div>
                <h2 id="sec-sessions-heading">{hi ? "सक्रिय सत्र और डिवाइस" : "Active Sessions & Devices"}</h2>
                <p className="cv-subtle">
                  {hi
                    ? "आपके खाते से वर्तमान में साइन-इन किए गए सभी डिवाइस देखें और अज्ञात सत्र तुरंत बंद करें।"
                    : "Inspect active sessions linked to your account and revoke access on any device immediately."}
                </p>
              </div>
            </div>
            <button
              type="button"
              className="cv-button cv-button-secondary cv-security-signout-others-btn"
              onClick={() => setConfirmRevokeOthersOpen(true)}
              disabled={loading || otherSessionsCount === 0}
            >
              <CareIcon name="logout" size={14} />
              <span>{hi ? "अन्य सभी डिवाइस साइन आउट करें" : "Sign out all other devices"}</span>
            </button>
          </div>

          {loading ? (
            <SkeletonLoader lines={3} label={hi ? "सत्र लोड हो रहे हैं…" : "Loading sessions…"} compact />
          ) : sessions.length === 0 ? (
            <div className="cv-security-empty">
              <CareIcon name="monitor" size={18} />
              <p>{hi ? "कोई सक्रिय सत्र नहीं मिला।" : "No active sessions found."}</p>
            </div>
          ) : (
            <ul className="cv-security-list">
              {sessions.map((session) => (
                <li key={session.id} className={`cv-security-row ${session.is_current ? "is-current" : ""}`}>
                  <div className="cv-security-row-main">
                    <span className="cv-security-row-icon" aria-hidden="true">
                      <CareIcon name="monitor" size={15} />
                    </span>
                    <div className="cv-security-row-copy">
                      <div className="cv-security-row-title">
                        <strong>{session.user_agent_summary || (hi ? "ब्राउज़र / API सत्र" : "Browser / API Session")}</strong>
                        {session.is_current && (
                          <span className="cv-badge cv-badge-info">
                            {hi ? "वर्तमान डिवाइस" : "Current device"}
                          </span>
                        )}
                      </div>
                      <small>
                        {hi ? "शुरू हुआ:" : "Started:"} {formatIST(session.created_at, hi)}
                      </small>
                      <small>
                        {hi ? "समाप्ति:" : "Expires:"} {formatIST(session.expires_at, hi)}
                      </small>
                    </div>
                  </div>
                  {!session.is_current && (
                    <button
                      type="button"
                      className="cv-button cv-button-danger cv-security-row-btn"
                      disabled={revokingSessionId === session.id}
                      onClick={() => handleRevokeSession(session.id)}
                    >
                      {revokingSessionId === session.id ? <InlineSpinner size={13} /> : <CareIcon name="x" size={14} />}
                      <span>{hi ? "सत्र हटाएँ" : "Revoke"}</span>
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* CARD 3: Recent Security Activity (Non-PHI) */}
        <section className="cv-card cv-security-card cv-security-card-wide" aria-labelledby="sec-activity-heading">
          <div className="cv-security-card-head">
            <span className="cv-security-icon-tile" aria-hidden="true">
              <CareIcon name="shield-check" size={18} />
            </span>
            <div>
              <h2 id="sec-activity-heading">{hi ? "हालिया सुरक्षा गतिविधि" : "Recent Security Activity"}</h2>
              <p className="cv-subtle">
                {hi
                  ? "पासकी पंजीकरण, रद्द करने और सत्र सुरक्षा घटनाओं की गैर-PHI समयरेखा।"
                  : "Non-PHI audit timeline of passkey registrations, revocations, counter checks, and session actions."}
              </p>
            </div>
          </div>

          {loading ? (
            <SkeletonLoader lines={3} label={hi ? "सुरक्षा गतिविधि लोड हो रही है…" : "Loading activity…"} compact />
          ) : recentEvents.length === 0 ? (
            <div className="cv-security-empty">
              <CareIcon name="shield-check" size={18} />
              <p>{hi ? "अभी कोई पासकी या सत्र सुरक्षा घटना दर्ज नहीं हुई है।" : "No passkey or session revocation events recorded yet."}</p>
            </div>
          ) : (
            <ul className="cv-security-timeline">
              {recentEvents.map((ev) => (
                <li key={ev.id} className="cv-security-timeline-item">
                  <span className={`cv-security-timeline-dot ${eventToneClass(ev.action)}`} aria-hidden="true">
                    <CareIcon name={eventIconName(ev.action)} size={13} />
                  </span>
                  <div className="cv-security-timeline-body">
                    <div className="cv-security-timeline-title">
                      <strong>{hi ? (EVENT_LABELS_HI[ev.action] || ev.label) : ev.label}</strong>
                      <time dateTime={ev.created_at}>{formatIST(ev.created_at, hi)}</time>
                    </div>
                    {(ev.device_label || typeof ev.revoked_count === "number") && (
                      <small className="cv-subtle">
                        {ev.device_label ? `${hi ? "डिवाइस:" : "Device:"} ${ev.device_label}` : ""}
                        {typeof ev.revoked_count === "number"
                          ? (hi ? `${ev.revoked_count} सत्र रद्द किए गए` : `${ev.revoked_count} session${ev.revoked_count === 1 ? "" : "s"} revoked`)
                          : ""}
                      </small>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* ModalPortal Confirmation: Revoke Passkey */}
      <Modal
        isOpen={Boolean(revokePasskeyTarget)}
        onClose={() => { if (!revokingPasskey) setRevokePasskeyTarget(null); }}
        title={hi ? "पासकी रद्द करने की पुष्टि करें" : "Revoke passkey"}
        size="small"
        language={language}
        footer={
          <div className="cv-card-actions">
            <button
              type="button"
              className="cv-button cv-button-secondary"
              disabled={revokingPasskey}
              onClick={() => setRevokePasskeyTarget(null)}
            >
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="button"
              className="cv-button cv-button-danger"
              disabled={revokingPasskey}
              onClick={confirmRevokePasskey}
            >
              {revokingPasskey && <InlineSpinner size={13} />}
              <span>{hi ? "हाँ, पासकी रद्द करें" : "Yes, revoke passkey"}</span>
            </button>
          </div>
        }
      >
        <p style={{ margin: 0, lineHeight: 1.6 }}>
          {hi
            ? `क्या आप "${revokePasskeyTarget?.device_label || ""}" पासकी को हटाना चाहते हैं? आप अभी भी अपने पासवर्ड से साइन इन कर सकते हैं।`
            : `Remove the passkey "${revokePasskeyTarget?.device_label || ""}"? Your account password remains active so you will not be locked out.`}
        </p>
      </Modal>

      {/* ModalPortal Confirmation: Disable TOTP 2FA */}
      <Modal
        isOpen={disableModalOpen}
        onClose={() => { if (!totpBusy) setDisableModalOpen(false); }}
        title={hi ? "ऑथेंटिकेटर 2FA बंद करें" : "Disable Authenticator 2FA"}
        size="small"
        language={language}
        footer={
          <div className="cv-card-actions">
            <button
              type="button"
              className="cv-button cv-button-secondary"
              disabled={totpBusy}
              onClick={() => setDisableModalOpen(false)}
            >
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="submit"
              form="cv-disable-totp-form"
              className="cv-button cv-button-danger"
              disabled={totpBusy}
            >
              {totpBusy && <InlineSpinner size={13} />}
              <span>{hi ? "2FA बंद करें" : "Disable 2FA"}</span>
            </button>
          </div>
        }
      >
        <form id="cv-disable-totp-form" className="cv-security-form" onSubmit={handleDisableTotp}>
          <p style={{ margin: 0, lineHeight: 1.55 }}>
            {hi
              ? "ऑथेंटिकेटर 2FA बंद करने के लिए अपना वर्तमान पासवर्ड और 6-अंकों का कोड या एक रिकवरी कोड दर्ज करें।"
              : "Enter your current password and either a 6-digit authenticator code or one of your saved recovery codes."}
          </p>
          <label className="cv-security-field">
            <span>{hi ? "वर्तमान पासवर्ड" : "Current password"}</span>
            <input
              type="password"
              autoComplete="current-password"
              className="cv-input"
              required
              value={disablePassword}
              onChange={(e) => setDisablePassword(e.target.value)}
            />
          </label>
          <label className="cv-security-field">
            <span>{hi ? "6-अंकों का कोड या रिकवरी कोड" : "6-digit code or recovery code"}</span>
            <input
              type="text"
              autoComplete="one-time-code"
              className="cv-input"
              required
              value={disableCode}
              onChange={(e) => setDisableCode(e.target.value)}
              placeholder="123456 or ABCD-EFGH"
            />
          </label>
          {disableError && (
            <div className="cv-alert cv-alert-danger" role="alert">
              <CareIcon name="alert" size={15} />
              <span>{disableError}</span>
            </div>
          )}
        </form>
      </Modal>

      {/* ModalPortal Confirmation: Sign out all other devices */}
      <Modal
        isOpen={confirmRevokeOthersOpen}
        onClose={() => { if (!revokingOthers) setConfirmRevokeOthersOpen(false); }}
        title={hi ? "अन्य सभी डिवाइस साइन आउट करें" : "Sign out all other devices"}
        size="small"
        language={language}
        footer={
          <div className="cv-card-actions">
            <button
              type="button"
              className="cv-button cv-button-secondary"
              disabled={revokingOthers}
              onClick={() => setConfirmRevokeOthersOpen(false)}
            >
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="button"
              className="cv-button cv-button-danger"
              disabled={revokingOthers}
              onClick={handleRevokeOtherSessions}
            >
              {revokingOthers && <InlineSpinner size={13} />}
              <span>{hi ? "सभी अन्य सत्र बंद करें" : "Sign out others"}</span>
            </button>
          </div>
        }
      >
        <p style={{ margin: 0, lineHeight: 1.6 }}>
          {hi
            ? `यह ${otherSessionsCount} अन्य सक्रिय सत्रों को तुरंत समाप्त कर देगा। आपका वर्तमान डिवाइस साइन-इन रहेगा।`
            : `This will immediately revoke ${otherSessionsCount} other active ${otherSessionsCount === 1 ? "session" : "sessions"}. This current device will remain signed in.`}
        </p>
      </Modal>
    </div>
  );
}
