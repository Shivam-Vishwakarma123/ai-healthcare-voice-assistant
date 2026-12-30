import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { InlineSpinner, PageLoader, SkeletonLoader, TopProgressBar } from "./components/Loaders";
import { AlertIcon, BellIcon, NavIcon, SignOutIcon } from "./components/NavIcons";
import CareIcon from "./components/CareIcons";
import {
  AppointmentsPage,
  CareDirectoryPage,
  DashboardPage,
  NotificationsPage,
  ProfilePage,
  ProviderDashboardPage,
  ScreenTitle,
  TriagePage,
} from "./components/PortalScreens";
import PublicTriage from "./components/PublicTriage";
import { useToast } from "./components/ToastProvider";
import { useAutoRefresh } from "./hooks/useAutoRefresh";
import { useLiveEvents } from "./hooks/useLiveEvents";
import { apiRequest, readCachedUser } from "./services/api";
import {
  clearStaleUrlHash,
  getDefaultPageForRole,
  getNavigationForRole,
  getSafePageForRole,
  isPageAllowedForRole,
} from "./services/roleAccess";

function readAndClearPendingBooking() {
  try {
    const raw = window.sessionStorage.getItem("carevoice_pending_booking");
    if (!raw) return null;
    window.sessionStorage.removeItem("carevoice_pending_booking");
    return JSON.parse(raw);
  } catch {
    return null;
  }
}
import { applyTheme, persistThemePreference, readThemePreference } from "./services/theme";
import {
  getWebAuthnEnvironmentIssue,
  isWebAuthnSupported,
  serializeAuthenticationCredential,
  toPublicKeyRequestOptions,
} from "./services/webauthn";
import "./App.css";
import "./portal.css";
import "./healthcare.css";

const VoiceAssistant = lazy(() => import("./components/VoiceAssistant"));
const Billing = lazy(() => import("./components/Billing"));
const AdminManagement = lazy(() => import("./components/AdminManagement"));
const SecuritySettings = lazy(() => import("./components/SecuritySettings"));
const CareClockWorkspace = lazy(() => import("./components/CareClockWorkspace"));
const EmergencyCardWorkspace = lazy(() => import("./components/EmergencyCardWorkspace"));
const CommandPalette = lazy(() => import("./components/CommandPalette"));
const DoctorWorkspace = lazy(() =>
  import("./components/DoctorWorkspace").then((mod) => ({ default: mod.DoctorWorkspace })),
);
const PatientHealthRecords = lazy(() =>
  import("./components/PatientHealthRecords").then((mod) => ({ default: mod.PatientHealthRecords })),
);
const DPDPPrivacyCenter = lazy(() =>
  import("./components/DPDPPrivacyCenter").then((mod) => ({ default: mod.DPDPPrivacyCenter })),
);
const CarePathPreviewModal = lazy(() =>
  import("./components/LandingCareModals").then((mod) => ({ default: mod.CarePathPreviewModal })),
);
const PublicCareDirectoryModal = lazy(() =>
  import("./components/LandingCareModals").then((mod) => ({ default: mod.PublicCareDirectoryModal })),
);
const PublicTriageModal = lazy(() =>
  import("./components/LandingCareModals").then((mod) => ({ default: mod.PublicTriageModal })),
);

const emptyProfile = {
  full_name: "",
  email: "",
  age: "",
  gender: "prefer_not_to_say",
  blood_group: "",
  height_cm: "",
  weight_kg: "",
  emergency_contact_name: "",
  emergency_contact_relation: "",
  emergency_contact_phone: "",
  chronic_conditions: [],
  current_medications: [],
  preferred_language: "en",
  preferred_consultation_mode: "any",
  abha_id: "",
};

function mapPatientToProfile(patient) {
  return {
    full_name: patient.full_name || "",
    email: patient.email || "",
    age: patient.age != null ? String(patient.age) : "",
    gender: patient.gender || "prefer_not_to_say",
    blood_group: patient.blood_group || "",
    height_cm: patient.height_cm != null ? String(patient.height_cm) : "",
    weight_kg: patient.weight_kg != null ? String(patient.weight_kg) : "",
    emergency_contact_name: patient.emergency_contact_name || "",
    emergency_contact_relation: patient.emergency_contact_relation || "",
    emergency_contact_phone: patient.emergency_contact_phone || "",
    chronic_conditions: Array.isArray(patient.chronic_conditions) ? patient.chronic_conditions : [],
    current_medications: Array.isArray(patient.current_medications) ? patient.current_medications : [],
    preferred_language: patient.preferred_language || "en",
    preferred_consultation_mode: patient.preferred_consultation_mode || "any",
    abha_id: patient.abha_id || "",
  };
}

// Safely retrieves a key from localStorage with exception resilience and default fallback.
function storageGet(key, fallback = "") {
  try {
    return window.localStorage.getItem(key) || fallback;
  } catch {
    return fallback;
  }
}

// Master application component orchestrating auth state, bilingual localization, routing, and portal views.
export default function App() {
  const toast = useToast();
  const isPasswordResetPath = window.location.pathname === "/reset-password";
  const isAdminSetupPath = window.location.pathname === "/setup/administrator";
  const [token, setToken] = useState(() => isPasswordResetPath ? "" : storageGet("ahva_token"));
  const [user, setUser] = useState(readCachedUser);
  const [language, setLanguage] = useState(() => storageGet("carevoice_language", "en"));
  const [theme, setTheme] = useState(readThemePreference);
  const [page, setPage] = useState("Overview");
  const [patients, setPatients] = useState([]);
  const [recentAppointment, setRecentAppointment] = useState(null);
  const [billingRequest, setBillingRequest] = useState(null);
  const [bookingDoctorPrefill, setBookingDoctorPrefill] = useState(null);
  const [specialtyPrefill, setSpecialtyPrefill] = useState("");
  const [assistantPromptPrefill, setAssistantPromptPrefill] = useState("");
  const [healthRecordsTabPrefill, setHealthRecordsTabPrefill] = useState("");
  const [unreadNotifications, setUnreadNotifications] = useState(0);
  const [pendingReviewCount, setPendingReviewCount] = useState(0);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [isOffline, setIsOffline] = useState(() => (typeof navigator !== "undefined" ? navigator.onLine === false : false));
  const [offlineCardOpen, setOfflineCardOpen] = useState(false);
  const [profile, setProfile] = useState(emptyProfile);
  const [accountLoading, setAccountLoading] = useState(Boolean(!isPasswordResetPath && storageGet("ahva_token")));
  const [busy, setBusy] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const sidebarRef = useRef(null);
  const hamburgerRef = useRef(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [authMode, setAuthMode] = useState(() => (
    isPasswordResetPath ? "reset-password" : isAdminSetupPath ? "bootstrap" : "landing"
  ));
  const [bootstrapStatus, setBootstrapStatus] = useState({ setup_available: false, reason: "checking" });
  const [auth, setAuth] = useState({
    full_name: "",
    email: "",
    password: "",
    password_confirmation: "",
    bootstrap_token: "",
    reset_token: new URLSearchParams(window.location.search).get("token") || "",
    consent_notice: false,
    totp_code: "",
  });

  useEffect(() => {
    if (!error) return;
    toast(error, "error");
    setError("");
  }, [error, toast]);

  useEffect(() => {
    if (!notice) return;
    toast(notice, "success");
    setNotice("");
  }, [notice, toast]);

  const refreshNavBadges = useCallback(async () => {
    if (!token || !user) return;
    try {
      const notifPage = await apiRequest("/notifications/me?limit=1", token);
      if (typeof notifPage?.unread_count === "number") {
        setUnreadNotifications(notifPage.unread_count);
      }
    } catch {
      // Non-critical background badge refresh
    }
    if (user?.role === "platform_admin") {
      try {
        const queue = await apiRequest("/providers/review-queue", token);
        const totalPending =
          (queue?.hospitals?.length || 0) +
          (queue?.doctors?.length || 0) +
          (queue?.qualifications?.length || 0);
        setPendingReviewCount(totalPending);
      } catch {
        // Non-critical badge refresh
      }
    }
  }, [token, user]);

  useEffect(() => {
    if (token && user) refreshNavBadges();
    else {
      setUnreadNotifications(0);
      setPendingReviewCount(0);
    }
  }, [token, user, refreshNavBadges]);

  useAutoRefresh(refreshNavBadges, 30000, Boolean(token && user));

  // Real-time FastAPI SSE signal subscription (zero Redis/Celery overhead).
  useLiveEvents(token, user, useCallback((evt) => {
    if (evt?.event === "notification_created" || evt?.event === "reminder_due" || evt?.event === "vitals_anomaly") {
      refreshNavBadges();
    }
  }, [refreshNavBadges]));

  // Global Ctrl+K / Cmd+K Command Palette shortcut (all 5 authenticated roles).
  useEffect(() => {
    if (!token || !user) return undefined;
    const onKeyDown = (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [token, user]);

  // Network offline / online readiness banner listener.
  useEffect(() => {
    const onOffline = () => setIsOffline(true);
    const onOnline = () => setIsOffline(false);
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
    };
  }, []);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => applyTheme(theme, document.documentElement, media);
    apply();
    if (theme !== "system") return undefined;
    media.addEventListener?.("change", apply);
    return () => media.removeEventListener?.("change", apply);
  }, [theme]);

  useEffect(() => {
    document.documentElement.lang = language === "hi" ? "hi" : "en";
  }, [language]);

  // Updates application color theme and saves preference to browser local storage.
  function changeTheme(nextTheme) {
    setTheme(nextTheme);
    if (!persistThemePreference(nextTheme)) setError("The theme preference could not be saved in this browser.");
  }

  useEffect(() => {
    let active = true;
    apiRequest("/auth/bootstrap/status", "")
      .then((result) => {
        if (active) setBootstrapStatus({
          setup_available: result.setup_available === true,
          reason: result.reason || (result.setup_available ? "available" : "unavailable"),
        });
      })
      .catch(() => {
        if (active) setBootstrapStatus({ setup_available: false, reason: "status_unavailable" });
      });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const handleHistoryChange = () => {
      setAuthMode(window.location.pathname === "/setup/administrator" ? "bootstrap" : "landing");
    };
    window.addEventListener("popstate", handleHistoryChange);
    return () => window.removeEventListener("popstate", handleHistoryChange);
  }, []);

  // Switches between landing, login, register, and initial administrator bootstrap authentication modes.
  function changeAuthMode(mode) {
    const nextPath = mode === "bootstrap" ? "/setup/administrator" : "/";
    if (window.location.pathname !== nextPath || window.location.hash) {
      window.history.pushState({}, "", nextPath);
    }
    setAuthMode(mode);
    setError("");
    setNotice("");
  }

  useEffect(() => {
    if (!isPasswordResetPath) return;
    try {
      window.localStorage.removeItem("ahva_token");
      window.localStorage.removeItem("ahva_user");
    } catch {
      setError("Could not clear the expired sign-in session from this browser.");
    }
    setUser(null);
    setPatients([]);
    setRecentAppointment(null);
  }, [isPasswordResetPath]);

  useEffect(() => {
    if (!token) {
      setAccountLoading(false);
      return undefined;
    }
    let active = true;
    setAccountLoading(true);
    // Loads profile and linked patient demographic data for the authenticated session.
    async function loadAccount() {
      try {
        const account = await apiRequest("/auth/me", token);
        const patientRows = account.role === "patient" ? await apiRequest("/patients/", token) : [];
        if (!active) return;
        setUser(account);
        setPage(getDefaultPageForRole(account.role));
        clearStaleUrlHash();
        setPatients(patientRows);
        try {
          window.localStorage.setItem("ahva_user", JSON.stringify(account));
        } catch {
          setError("Your browser could not save session details. The current session is still active.");
        }
        if (patientRows[0]) {
          setProfile(mapPatientToProfile(patientRows[0]));
        } else {
          setProfile({ ...emptyProfile, full_name: account.full_name, email: account.email });
        }
      } catch (reason) {
        if (!active) return;
        if (reason.status === 401 || reason.status === 403) {
          clearLocalSession();
        } else {
          setError(reason.message || "Your account could not be loaded. Please try again.");
        }
      } finally {
        if (active) setAccountLoading(false);
      }
    }
    loadAccount();
    return () => { active = false; };
  }, [token]);

  // Sync document lang attribute for Indic font shaping, accessibility, and CSS typography rules.
  useEffect(() => {
    document.documentElement.lang = language === "hi" ? "hi" : "en";
  }, [language]);

  // Toggles interface language between English and Hindi, persisting the choice in localStorage.
  function changeLanguage(nextLanguage) {
    setLanguage(nextLanguage);
    try {
      window.localStorage.setItem("carevoice_language", nextLanguage);
    } catch {
      setError("The language preference could not be saved in this browser.");
    }
  }

  useEffect(() => {
    document.body.classList.toggle("cv-menu-open", mobileMenuOpen);
    return () => document.body.classList.remove("cv-menu-open");
  }, [mobileMenuOpen]);

  useEffect(() => {
    if (!mobileMenuOpen) return undefined;
    const prevFocus = document.activeElement;
    const sidebar = sidebarRef.current;
    const focusables = () =>
      sidebar
        ? [...sidebar.querySelectorAll("button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex='-1'])")]
            .filter((el) => el.offsetParent !== null)
        : [];
    const initial = focusables()[0];
    initial?.focus();

    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        setMobileMenuOpen(false);
        return;
      }
      if (event.key === "Tab" && sidebar) {
        const list = focusables();
        if (!list.length) return;
        const first = list[0];
        const last = list[list.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      if (hamburgerRef.current && typeof hamburgerRef.current.focus === "function") {
        hamburgerRef.current.focus();
      } else if (prevFocus && typeof prevFocus.focus === "function") {
        prevFocus.focus();
      }
    };
  }, [mobileMenuOpen]);

  // Toggles the mobile responsive hamburger navigation menu drawer open or closed.
  function toggleMobileMenu() {
    setMobileMenuOpen(prev => !prev);
  }

  // Closes the responsive mobile navigation drawer.
  function closeMobileMenu() {
    setMobileMenuOpen(false);
  }

  // Handles navigation item clicks, enforcing role guards, clearing stale hashes, and dismissing mobile drawers.
  const handleNavClick = useCallback((pageId, options) => {
    if (pageId === "Health records" && options?.tab) {
      setHealthRecordsTabPrefill(String(options.tab));
    }
    const safeTarget = user?.role ? getSafePageForRole(user.role, pageId) : pageId;
    const prefersReduced =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (typeof document !== "undefined" && typeof document.startViewTransition === "function" && !prefersReduced && safeTarget !== page) {
      document.startViewTransition(() => setPage(safeTarget));
    } else {
      setPage(safeTarget);
    }
    clearStaleUrlHash();
    setMobileMenuOpen(false);
    setError("");
    setNotice("");
  }, [user?.role, page]);

  // Hard client-side route guard: redirect immediately if page is outside the active role's allowlist.
  useEffect(() => {
    if (!token || !user?.role) return;
    if (!isPageAllowedForRole(user.role, page)) {
      setPage(getDefaultPageForRole(user.role));
    }
    clearStaleUrlHash();
  }, [token, user?.role, page]);

  // Soft inactivity warning before the 20-minute session expires.
  useEffect(() => {
    if (!token || !user) return undefined;
    let warnTimer;
    const resetTimer = () => {
      window.clearTimeout(warnTimer);
      warnTimer = window.setTimeout(() => {
        toast(
          language === "hi"
            ? "निष्क्रियता के कारण आपका सत्र शीघ्र समाप्त हो सकता है। सुरक्षा के लिए सक्रिय रहें या पुनः साइन इन करें।"
            : "Your session may expire soon due to inactivity. Interact with the portal or sign in again to stay secure.",
          "warning",
          { language, duration: 7000 },
        );
      }, 18 * 60 * 1000);
    };
    const events = ["pointerdown", "keydown", "scroll"];
    events.forEach((evt) => window.addEventListener(evt, resetTimer, { passive: true }));
    resetTimer();
    return () => {
      window.clearTimeout(warnTimer);
      events.forEach((evt) => window.removeEventListener(evt, resetTimer));
    };
  }, [token, user, language, toast]);

  // Global 401 listener: automatically clear local credentials when backend rejects an expired/revoked token.
  useEffect(() => {
    const onUnauthorized = () => {
      if (token) {
        clearLocalSession(
          language === "hi"
            ? "आपका सत्र समाप्त हो गया है। कृपया पुनः साइन इन करें।"
            : "Your session has expired. Please sign in again.",
        );
      }
    };
    window.addEventListener("carevoice:unauthorized", onUnauthorized);
    return () => window.removeEventListener("carevoice:unauthorized", onUnauthorized);
  }, [token, language]);

  // Syncs updated account attributes into React component state and local storage.
  function updateCurrentUser(account) {
    setUser(account);
    try {
      window.localStorage.setItem("ahva_user", JSON.stringify(account));
    } catch {
      setError("Your account was updated, but the browser could not refresh its saved session details.");
    }
  }

  // Clears session tokens, stored user profiles, and active patient records from local state.
  function clearLocalSession(errorMessage = "") {
    try {
      window.localStorage.removeItem("ahva_token");
      window.localStorage.removeItem("ahva_user");
    } catch {
      // ignore storage access errors
    }
    setToken("");
    setUser(null);
    setPatients([]);
    setPage("Overview");
    setAuthMode("landing");
    if (window.location.pathname !== "/") window.history.replaceState({}, "", "/");
    if (errorMessage) setError(errorMessage);
    setNotice("");
  }

  // Signs out the user, calling the backend revocation endpoint and purging browser credentials.
  async function signOut() {
    const currentToken = token;
    clearLocalSession();
    if (currentToken) {
      try {
        await apiRequest("/auth/logout", currentToken, { method: "POST" });
      } catch {
        // ignore network or 401 errors on logout
      }
    }
  }

  // Submits user credentials for registration, login, or initial platform bootstrap.
  async function submitAuth(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const path = authMode === "bootstrap" ? "/auth/bootstrap/platform-admin" : `/auth/${authMode}`;
      const body = authMode === "register"
        ? { full_name: auth.full_name, email: auth.email, password: auth.password }
        : authMode === "bootstrap"
          ? {
              full_name: auth.full_name,
              email: auth.email,
              password: auth.password,
              password_confirmation: auth.password_confirmation,
              bootstrap_token: auth.bootstrap_token,
            }
          : authMode === "login"
            ? (() => {
                const trimmedId = auth.email.trim();
                return {
                  ...(trimmedId.includes("@")
                    ? { email: trimmedId, password: auth.password }
                    : { username: trimmedId, password: auth.password }),
                  ...(auth.totp_code?.trim() ? { totp_code: auth.totp_code.trim() } : {}),
                };
              })()
            : { email: auth.email, password: auth.password };
      const result = await apiRequest(path, "", {
        method: "POST",
        body: JSON.stringify(body),
      });
      try {
        window.localStorage.setItem("ahva_token", result.access_token);
        window.localStorage.setItem("ahva_user", JSON.stringify(result.user));
      } catch {
        throw new Error("Your browser could not save the sign-in session. Check browser storage settings and try again.");
      }
      setUser(result.user);
      const pendingBooking = result.user.role === "patient" ? readAndClearPendingBooking() : null;
      if (pendingBooking) {
        setBookingDoctorPrefill(pendingBooking);
        setPage("Find care");
      } else {
        setPage(getDefaultPageForRole(result.user.role));
      }
      setToken(result.access_token);
      if (authMode === "register" && auth.consent_notice) {
        try {
          await apiRequest("/privacy/consents", result.access_token, {
            method: "POST",
            body: JSON.stringify({
              purpose: "account_notice",
              granted: true,
              policy_version: "2026-12-v1",
              channel: "landing",
              notes: "Acknowledged CareVoice synthetic-pilot privacy notice at registration.",
            }),
          });
        } catch {
          // Non-fatal: registration already succeeded; user can review consents in DPDP Privacy Center.
        }
      }
      setNotice(authMode === "register" ? "Your account was created." : "You’re signed in.");
      setAuth((prev) => ({ ...prev, totp_code: "" }));
      setBootstrapStatus({ setup_available: false, reason: "complete" });
      if (authMode === "bootstrap" || window.location.hash) {
        window.history.replaceState({}, "", "/");
      }
    } catch (reason) {
      if (reason?.twoFactorRequired) {
        setAuth((prev) => ({ ...prev, _needsTotp: true }));
      }
      setError(reason.message || "We couldn’t complete sign-in. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  // Requests a time-limited one-time password reset token via transactional email.
  async function submitPasswordResetRequest(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiRequest("/auth/password-reset/request", "", {
        method: "POST",
        body: JSON.stringify({ email: auth.email }),
      });
      setNotice(result.message);
    } catch (reason) {
      setError(reason.message || "Password reset could not be requested.");
    } finally {
      setBusy(false);
    }
  }

  // Submits verified reset token and new strong password to complete account recovery.
  async function submitPasswordReset(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiRequest("/auth/password-reset/confirm", "", {
        method: "POST",
        body: JSON.stringify({ token: auth.reset_token, new_password: auth.password }),
      });
      setAuthMode("login");
      setAuth((current) => ({ ...current, password: "" }));
      window.history.replaceState({}, "", "/");
      setNotice(result.message);
    } catch (reason) {
      setError(reason.message || "Password could not be changed.");
    } finally {
      setBusy(false);
    }
  }

  // Persists patient demographic & health profile information to the backend API.
  async function saveProfile(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    const data = {
      full_name: profile.full_name,
      email: profile.email || user?.email || "",
      age: Number(profile.age),
      gender: profile.gender,
      blood_group: profile.blood_group ? profile.blood_group : null,
      height_cm: profile.height_cm !== "" && profile.height_cm != null ? Number(profile.height_cm) : null,
      weight_kg: profile.weight_kg !== "" && profile.weight_kg != null ? Number(profile.weight_kg) : null,
      emergency_contact_name: profile.emergency_contact_name?.trim() || null,
      emergency_contact_relation: profile.emergency_contact_relation?.trim() || null,
      emergency_contact_phone: profile.emergency_contact_phone?.trim() || null,
      chronic_conditions: Array.isArray(profile.chronic_conditions) ? profile.chronic_conditions : [],
      current_medications: Array.isArray(profile.current_medications) ? profile.current_medications : [],
      preferred_language: profile.preferred_language || "en",
      preferred_consultation_mode: profile.preferred_consultation_mode || "any",
      abha_id: profile.abha_id?.trim() || null,
    };
    try {
      const saved = patients[0]
        ? await apiRequest(`/patients/${patients[0].id}`, token, { method: "PATCH", body: JSON.stringify(data) })
        : await apiRequest("/patients/", token, { method: "POST", body: JSON.stringify(data) });
      setPatients([saved]);
      setProfile(mapPatientToProfile(saved));
      setNotice(language === "hi" ? "आपकी स्वास्थ्य प्रोफ़ाइल सेव हो गई।" : "Your health profile was saved.");
    } catch (reason) {
      setError(reason.message || (language === "hi" ? "आपकी प्रोफ़ाइल सेव नहीं हो सकी।" : "Your profile could not be saved."));
    } finally {
      setBusy(false);
    }
  }

  // Deletes the active patient health profile (confirmed inside ModalPortal dialog).
  async function deleteProfile() {
    if (!patients[0]) return;
    setError("");
    setNotice("");
    try {
      await apiRequest(`/patients/${patients[0].id}`, token, { method: "DELETE" });
      setPatients([]);
      setProfile({ ...emptyProfile, full_name: user.full_name, email: user.email });
      setNotice(language === "hi" ? "आपकी प्रोफ़ाइल हटा दी गई है।" : "Your patient profile was deleted.");
    } catch (reason) {
      setError(reason.message || (language === "hi" ? "आपकी प्रोफ़ाइल हटाई नहीं जा सकी।" : "Your profile could not be deleted."));
    }
  }

  const handleTriageAskAssistant = useCallback(({ symptoms, result }) => {
    const contextLines = [
      symptoms ? `Symptoms: ${symptoms}` : "",
      result?.urgency ? `Pre-screen result: ${result.urgency}` : "",
      result?.specialty_hint ? `Suggested specialty: ${result.specialty_hint}` : "",
    ].filter(Boolean);
    setAssistantPromptPrefill(contextLines.join(" | "));
    handleNavClick("Assistant");
  }, [handleNavClick]);

  const handleTriageExploreSpecialty = useCallback((hint) => {
    setSpecialtyPrefill(String(hint || "").trim());
    handleNavClick("Find care");
  }, [handleNavClick]);

  if (!token || !user) {
    if (token && accountLoading) {
      return (
        <div className="cv-app-shell cv-loading-screen">
          <TopProgressBar active label={language === "hi" ? "सत्र लोड हो रहा है…" : "Loading session…"} />
          <div className="cv-content" style={{ width: "min(1120px, 100%)", margin: "0 auto" }}>
            <PageLoader label={language === "hi" ? "सत्र लोड हो रहा है…" : "Loading session…"} metricCount={4} rowCount={3} />
          </div>
        </div>
      );
    }
    return (
      <AuthScreen
        mode={authMode}
        auth={auth}
        setAuth={setAuth}
        setError={setError}
        setNotice={setNotice}
        busy={busy}
        error={error}
        notice={notice}
        language={language}
        setLanguage={changeLanguage}
        theme={theme}
        setTheme={changeTheme}
        bootstrapStatus={bootstrapStatus}
        setMode={changeAuthMode}
        onSubmit={submitAuth}
        onPasskeyLogin={(result) => {
          try {
            window.localStorage.setItem("ahva_token", result.access_token);
            window.localStorage.setItem("ahva_user", JSON.stringify(result.user));
          } catch {
            setError("Your browser could not save the sign-in session. Check browser storage settings and try again.");
            return;
          }
          setUser(result.user);
          setPage(getDefaultPageForRole(result.user.role));
          setToken(result.access_token);
          setNotice(language === "hi" ? "पासकी से साइन इन सफल हुआ।" : "You’re signed in with your passkey.");
          clearStaleUrlHash();
        }}
        onResetRequest={submitPasswordResetRequest}
        onResetConfirm={submitPasswordReset}
        resetToken={auth.reset_token}
      />
    );
  }

  const isHindi = language === "hi";
  const isAdmin = user?.role === "platform_admin" || user?.role === "hospital_admin";
  const isDoctor = user?.role === "doctor";
  const isPatient = user?.role === "patient";
  const canAccessBilling = isPageAllowedForRole(user?.role, "Billing");
  const homePage = getDefaultPageForRole(user?.role);
  const safePage = getSafePageForRole(user?.role, page);
  const visibleNavigation = getNavigationForRole(user?.role);
  const currentPage = visibleNavigation.find((item) => item.id === safePage);
  const pageLabel = currentPage ? (isHindi ? currentPage.hi : currentPage.en) : safePage;

  return (
    <div className="cv-app-shell">
      <TopProgressBar active={accountLoading || busy} label={isHindi ? "डेटा लोड हो रहा है…" : "Loading workspace…"} />
      {mobileMenuOpen && (
        <div className="cv-menu-backdrop" onClick={closeMobileMenu} role="presentation" aria-hidden="true" />
      )}
      <aside ref={sidebarRef} id="cv-sidebar" className={`cv-sidebar ${mobileMenuOpen ? "open" : ""}`} role="navigation" aria-label={isHindi ? "मुख्य नेविगेशन" : "Main navigation"}>
        <div className="cv-sidebar-head">
          <a className="cv-brand" href="#home" onClick={(event) => { event.preventDefault(); handleNavClick(homePage); }}>
            <span className="cv-brand-mark" aria-hidden="true">✚</span>
            <span>CareVoice<small>HEALTH</small></span>
          </a>
          <button
            type="button"
            className="cv-sidebar-close"
            onClick={closeMobileMenu}
            aria-label={isHindi ? "बंद करें" : "Close menu"}
          >×</button>
        </div>
        <div className="cv-sidebar-mobile-controls">
          <LanguageToggle language={language} setLanguage={changeLanguage} />
          <ThemeSelector theme={theme} setTheme={changeTheme} language={language} />
        </div>
        <div className="cv-nav-label">{isHindi ? "आपका कार्यक्षेत्र" : "YOUR WORKSPACE"}</div>
        <nav className="cv-navigation" aria-label={isHindi ? "मुख्य नेविगेशन" : "Main navigation"}>
          {visibleNavigation.map((item) => {
            const badgeCount =
              item.id === "Notifications"
                ? unreadNotifications
                : item.id === "Provider dashboard" && user?.role === "platform_admin"
                ? pendingReviewCount
                : 0;
            return (
              <button key={item.id} className={`cv-nav-item ${safePage === item.id ? "active" : ""}`} aria-current={safePage === item.id ? "page" : undefined} onClick={() => handleNavClick(item.id)}>
                <span className="cv-nav-icon" aria-hidden="true"><NavIcon name={item.id} /></span>
                <span className="cv-nav-text">{isHindi ? item.hi : item.en}</span>
                {badgeCount > 0 && (
                  <span className="cv-nav-badge" aria-label={isHindi ? `${badgeCount} नए` : `${badgeCount} pending`}>
                    {badgeCount > 99 ? "99+" : badgeCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
        <div className="cv-sidebar-footer">
          <div className="cv-sidebar-emergency" role="region" aria-label={isHindi ? "आपातकालीन सहायता" : "Emergency helpline"}>
            <span className="cv-sidebar-emergency-icon" aria-hidden="true"><AlertIcon size={16} /></span>
            <div className="cv-sidebar-emergency-copy">
              <strong>
                {isHindi ? "आपातकाल?" : "Need urgent help?"}
                <span className="cv-sidebar-emergency-numbers">
                  <a href="tel:112">112</a> <span aria-hidden="true">/</span> <a href="tel:108">108</a>
                </span>
              </strong>
              <p>{isHindi ? "सुरक्षा जाँच में देरी न करें।" : "Do not delay urgent care for an online check."}</p>
            </div>
          </div>
          <div className="cv-sidebar-account">
            <span className="cv-avatar" aria-hidden="true">{user?.full_name?.trim().charAt(0)?.toUpperCase() || "U"}</span>
            <span className="cv-account-name"><strong>{user?.full_name || (isHindi ? "खाता" : "Account")}</strong><small>{roleLabel(user?.role, isHindi)}</small></span>
            <button type="button" onClick={signOut} className="cv-signout" aria-label={isHindi ? "साइन आउट" : "Sign out"} title={isHindi ? "साइन आउट" : "Sign out"}><SignOutIcon size={16} /></button>
          </div>
        </div>
      </aside>

      <main className="cv-main">
        <header className="cv-topbar">
          <div className="cv-topbar-left">
            <button
              ref={hamburgerRef}
              type="button"
              className="cv-hamburger"
              onClick={toggleMobileMenu}
              aria-expanded={mobileMenuOpen}
              aria-controls="cv-sidebar"
              aria-label={isHindi ? "मेनू खोलें" : "Open menu"}
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                <path d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <a className="cv-mobile-brand" href="#home" onClick={(event) => { event.preventDefault(); handleNavClick(homePage); }}>
              <span className="cv-brand-mark" aria-hidden="true">✚</span>
              <span>CareVoice<small>HEALTH</small></span>
            </a>
            <div className="cv-breadcrumb"><span>{isHindi ? "कार्यस्थान" : "Workspace"}</span><b aria-hidden="true">/</b><strong>{pageLabel}</strong></div>
          </div>
          <div className="cv-topbar-actions">
            <button
              type="button"
              className="cv-button cv-button-quiet cv-cmdk-trigger"
              onClick={() => setCommandPaletteOpen(true)}
              aria-label={isHindi ? "त्वरित खोज खोलें (Ctrl+K)" : "Open quick command palette (Ctrl+K)"}
              title={isHindi ? "त्वरित खोज (Ctrl+K)" : "Quick jump (Ctrl+K)"}
            >
              <CareIcon name="search" size={15} />
              <span className="cv-cmdk-trigger-label">{isHindi ? "खोजें" : "Jump"}</span>
              <kbd className="cv-cmdk-kbd">Ctrl K</kbd>
            </button>
            <button
              type="button"
              className={`cv-button cv-button-quiet cv-bell-btn ${safePage === "Notifications" ? "active" : ""}`}
              onClick={() => handleNavClick("Notifications")}
              aria-label={
                unreadNotifications > 0
                  ? (isHindi ? `सूचनाएँ (${unreadNotifications} अपाठित)` : `Notifications (${unreadNotifications} unread)`)
                  : (isHindi ? "सूचनाएँ" : "Notifications")
              }
              title={isHindi ? "सूचना इनबॉक्स" : "Notification inbox"}
            >
              <span aria-hidden="true"><BellIcon size={17} /></span>
              {unreadNotifications > 0 && <span className="cv-bell-count">{unreadNotifications > 99 ? "99+" : unreadNotifications}</span>}
            </button>
            <LanguageToggle language={language} setLanguage={changeLanguage} />
            <ThemeSelector theme={theme} setTheme={changeTheme} language={language} />
            <span className="cv-session-status"><i aria-hidden="true" />{isHindi ? "सुरक्षित सत्र" : "Signed-in session"}</span>
            <button className="cv-mobile-signout" onClick={signOut}>{isHindi ? "बाहर जाएँ" : "Sign out"}</button>
          </div>
        </header>
        {isOffline && (
          <OfflineEmergencyBanner
            language={language}
            expanded={offlineCardOpen}
            onToggle={() => setOfflineCardOpen((prev) => !prev)}
          />
        )}
        <div className={`cv-content ${safePage === "Assistant" ? "cv-content-assistant" : ""}`}>
          {accountLoading ? <PageLoader label={isHindi ? "आपका खाता लोड हो रहा है…" : "Loading your account…"} metricCount={4} rowCount={3} /> : (
            <Suspense fallback={<PageLoader label={isHindi ? "मॉड्यूल लोड हो रहा है…" : "Loading workspace module…"} metricCount={3} rowCount={3} />}>
              <div key={safePage} className={safePage === "Assistant" ? "cv-view-enter cv-view-assistant" : "cv-view-enter"}>
                {safePage === "Overview" && isPatient && <DashboardPage user={user} patient={patients[0]} token={token} onNavigate={handleNavClick} language={language} />}
                {safePage === "Provider dashboard" && isPageAllowedForRole(user?.role, "Provider dashboard") && <ProviderDashboardPage user={user} token={token} onUserUpdated={updateCurrentUser} language={language} onNavigate={handleNavClick} onQueueUpdated={refreshNavBadges} />}
                {safePage === "Doctor workspace" && isDoctor && <DoctorWorkspace token={token} user={user} language={language} onNavigate={handleNavClick} />}
                {safePage === "Administration" && isAdmin && <AdminManagement token={token} user={user} onUserUpdated={updateCurrentUser} onSessionInvalidated={signOut} language={language} />}
                {safePage === "Find care" && isPageAllowedForRole(user?.role, "Find care") && <CareDirectoryPage token={token} onNavigate={handleNavClick} onAppointmentBooked={(appointment) => { setRecentAppointment(appointment); handleNavClick("Appointments"); refreshNavBadges(); }} language={language} canBook={isPatient} patient={patients[0]} preselectedDoctor={bookingDoctorPrefill} onPreselectedHandled={() => setBookingDoctorPrefill(null)} specialtyPrefill={specialtyPrefill} onSpecialtyPrefillHandled={() => setSpecialtyPrefill("")} />}
                {safePage === "Appointments" && isPageAllowedForRole(user?.role, "Appointments") && <AppointmentsPage token={token} language={language} user={user} patient={patients[0]} recentAppointment={recentAppointment} onNavigate={(nextPage, request) => { if (nextPage === "Billing") setBillingRequest(request || null); handleNavClick(nextPage); }} />}
                {safePage === "Health records" && isPatient && <PatientHealthRecords token={token} user={user} language={language} onNavigate={handleNavClick} initialTab={healthRecordsTabPrefill || "timeline"} onInitialTabConsumed={() => setHealthRecordsTabPrefill("")} />}
                {safePage === "Care clock" && isPatient && (
                  <CareClockWorkspace
                    token={token}
                    language={language}
                    onNavigate={handleNavClick}
                    onPrepAssistant={(promptText) => {
                      setAssistantPromptPrefill(promptText);
                      handleNavClick("Assistant");
                    }}
                  />
                )}
                {safePage === "Emergency card" && isPatient && (
                  <EmergencyCardWorkspace
                    token={token}
                    language={language}
                    onNavigate={handleNavClick}
                  />
                )}
                {safePage === "Symptom check" && isPatient && <TriagePage language={language} onNavigate={handleNavClick} onAskAssistant={handleTriageAskAssistant} onExploreSpecialty={handleTriageExploreSpecialty} onBookDoctor={(doc) => { setBookingDoctorPrefill(doc); handleNavClick("Find care"); }} />}
                {safePage === "Assistant" && isPatient && <><ScreenTitle title={isHindi ? "CareVoice सहायक" : "CareVoice assistant"} description={isHindi ? "सामान्य स्वास्थ्य जानकारी, लाइव डॉक्टर स्लॉट, क्लिनिक FAQ व स्टाफ हैंडऑफ़ के लिए लिखें या बोलें।" : "Type or speak for multi-turn intake, live IST slots, clinic FAQs, refill-request routing, or warm staff handoff."} /><VoiceAssistant token={token} user={user} language={language} onNavigate={handleNavClick} initialPrompt={assistantPromptPrefill} onInitialPromptConsumed={() => setAssistantPromptPrefill("")} onBookDoctor={(doc) => { setBookingDoctorPrefill(doc); handleNavClick("Find care"); }} /></>}
                {safePage === "Profile" && isPatient && <ProfilePage profile={profile} setProfile={setProfile} patient={patients[0]} busy={busy} onSave={saveProfile} onDelete={deleteProfile} token={token} user={user} onUserUpdated={updateCurrentUser} language={language} onNavigate={handleNavClick} />}
                {safePage === "Privacy" && isPatient && <DPDPPrivacyCenter token={token} user={user} language={language} onNavigate={handleNavClick} />}
                {safePage === "Security" && isPageAllowedForRole(user?.role, "Security") && (
                  <Suspense fallback={<SkeletonLoader lines={4} label={isHindi ? "सुरक्षा कार्यक्षेत्र लोड हो रहा है…" : "Loading security settings…"} />}>
                    <SecuritySettings token={token} user={user} language={language} />
                  </Suspense>
                )}
                {safePage === "Notifications" && isPageAllowedForRole(user?.role, "Notifications") && <NotificationsPage token={token} user={user} onUserUpdated={updateCurrentUser} language={language} onUnreadChange={setUnreadNotifications} />}
                {safePage === "Billing" && canAccessBilling && <Billing token={token} user={user} language={language} target={billingRequest} onTargetHandled={() => setBillingRequest(null)} />}
              </div>
            </Suspense>
          )}
        </div>
      </main>
      <Suspense fallback={null}>
        {commandPaletteOpen && (
          <CommandPalette
            isOpen={commandPaletteOpen}
            onClose={() => setCommandPaletteOpen(false)}
            user={user}
            language={language}
            theme={theme}
            onNavigate={handleNavClick}
            onChangeTheme={changeTheme}
            onChangeLanguage={changeLanguage}
          />
        )}
      </Suspense>
    </div>
  );
}

// Renders public landing and authentication screens (login, signup, recovery, bootstrap).
function AuthScreen({ mode, setMode, auth, setAuth, setError, setNotice, busy, error, notice, language, setLanguage, theme, setTheme, bootstrapStatus, onSubmit, onPasskeyLogin, onResetRequest, onResetConfirm, resetToken }) {
  const hi = language === "hi";
  const isLogin = mode === "login";
  const isRegister = mode === "register";
  const isResetRequest = mode === "forgot-password";
  const isResetConfirm = mode === "reset-password";
  const isBootstrap = mode === "bootstrap";
  const formSubmit = isResetRequest ? onResetRequest : isResetConfirm ? onResetConfirm : onSubmit;
  const [passkeyBusy, setPasskeyBusy] = useState(false);
  const canShowPasskeyLogin = isLogin && isWebAuthnSupported();

  async function handlePasskeySignIn() {
    setError("");
    setNotice("");
    const envStatus = getWebAuthnEnvironmentIssue("localhost");
    if (!envStatus.supported) {
      setError(
        envStatus.reason === "raw_ip"
          ? (hi
              ? "ब्राउज़र सुरक्षा के कारण पासकी 127.0.0.1 पर काम नहीं करती। कृपया http://localhost:3000 या HTTPS पर खोलें।"
              : "Browsers block WebAuthn passkeys on raw IP addresses (127.0.0.1). Open http://localhost:3000 or HTTPS to sign in with a passkey.")
          : (hi
              ? "इस ब्राउज़र या संदर्भ में पासकी उपलब्ध नहीं है।"
              : "Passkeys are unavailable in this browser or context."),
      );
      return;
    }
    setPasskeyBusy(true);
    try {
      const identifier = auth.email.trim() || undefined;
      const challengePayload = await apiRequest("/auth/passkeys/login/options", "", {
        method: "POST",
        body: JSON.stringify(identifier ? { identifier } : {}),
      });
      const credential = await navigator.credentials.get({
        publicKey: toPublicKeyRequestOptions(challengePayload.options),
      });
      if (!credential) {
        throw new Error(hi ? "पासकी साइन-इन रद्द किया गया।" : "Passkey sign-in was cancelled.");
      }
      const result = await apiRequest("/auth/passkeys/login/verify", "", {
        method: "POST",
        body: JSON.stringify({ credential: serializeAuthenticationCredential(credential) }),
      });
      onPasskeyLogin?.(result);
    } catch (reason) {
      if (reason?.name === "NotAllowedError") {
        setError(hi ? "पासकी अनुरोध रद्द कर दिया गया या समय समाप्त हो गया।" : "Passkey prompt was cancelled or timed out.");
      } else {
        setError(reason?.message || (hi ? "पासकी से साइन इन नहीं हो सका।" : "Could not sign in with passkey."));
      }
    } finally {
      setPasskeyBusy(false);
    }
  }
  const [activeLandingModal, setActiveLandingModal] = useState(null); // "care-path" | "directory" | "triage" | null
  const [directorySpecialty, setDirectorySpecialty] = useState("");
  const [trustPopover, setTrustPopover] = useState(null); // "profile" | "safety" | "lang" | null
  const [liveCounts, setLiveCounts] = useState({ loaded: false, hospitals: 0, doctors: 0 });
  const landingRef = useRef(null);

  useEffect(() => {
    if (mode !== "landing") return undefined;
    const root = landingRef.current;
    if (!root) return undefined;
    const targets = root.querySelectorAll(".cv-reveal");
    if (!targets.length) return undefined;
    const prefersReduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    if (prefersReduced || typeof window.IntersectionObserver !== "function") {
      targets.forEach((el) => el.classList.add("is-visible"));
      return undefined;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: "0px 0px -24px 0px" },
    );
    targets.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [mode]);

  useEffect(() => {
    if (mode !== "landing") return undefined;
    let active = true;
    Promise.allSettled([
      apiRequest("/providers/hospitals?limit=1&offset=0", ""),
      apiRequest("/providers/doctors?limit=1&offset=0", ""),
    ]).then(([hRes, dRes]) => {
      if (!active) return;
      const hospitals = hRes.status === "fulfilled" ? Number(hRes.value?.total || 0) : 0;
      const doctors = dRes.status === "fulfilled" ? Number(dRes.value?.total || 0) : 0;
      setLiveCounts({
        loaded: hRes.status === "fulfilled" || dRes.status === "fulfilled",
        hospitals,
        doctors,
      });
    });
    return () => { active = false; };
  }, [mode]);

  return (
    <main className="cv-public-shell" ref={landingRef}>
      <header className="cv-public-header">
        <div className="cv-public-brand-row">
          <a className="cv-brand" href="#home" onClick={(event) => { event.preventDefault(); setMode("landing"); }}>
            <span className="cv-brand-mark" aria-hidden="true">✚</span>
            <span>CareVoice<small>HEALTH</small></span>
          </a>
        </div>
        <nav className="cv-public-nav" aria-label={hi ? "मुख्य मेनू" : "Main menu"}>
          {mode === "landing" && <><a href="#care">{hi ? "देखभाल सेवाएँ" : "Care services"}</a><a href="#clinics">{hi ? "क्लिनिक पायलट" : "For clinics"}</a><a href="#safety">{hi ? "सुरक्षा पहले" : "Safety first"}</a></>}
          <div className="cv-public-nav-controls">
            <LanguageToggle language={language} setLanguage={setLanguage} />
            <ThemeSelector theme={theme} setTheme={setTheme} language={language} />
          </div>
          <div className="cv-public-auth-actions">
            <button className="cv-button cv-button-quiet" onClick={() => setMode("login")}>{hi ? "साइन इन" : "Sign in"}</button>
            <button className="cv-button cv-button-primary" onClick={() => setMode("register")}>{hi ? "खाता बनाएँ" : "Create account"}</button>
            {bootstrapStatus.setup_available === true && <button className="cv-button cv-button-quiet cv-public-bootstrap-btn" onClick={() => setMode("bootstrap")}>{hi ? "प्रारंभिक व्यवस्थापक सेटअप" : "Initial administrator setup"}</button>}
          </div>
        </nav>
      </header>
      {mode === "landing" ? (
        <>
          <section className="cv-hero" id="home">
            <div className="cv-hero-copy">
              <span className="cv-hero-kicker"><i aria-hidden="true" /> {hi ? "आपकी देखभाल, एक साथ" : "CARE THAT FEELS MORE CONNECTED"}</span>
              <h1>{hi ? <>स्वास्थ्य सेवा<br />जो <em>आपकी सुने।</em></> : <>Healthcare that<br />listens to <em>you.</em></>}</h1>
              <p>{hi ? "अपॉइंटमेंट प्रबंधित करें, अपने क्लिनिक की डायरेक्टरी खोजें और सामान्य स्वास्थ्य जानकारी पाएँ।" : "Manage appointments, explore your clinic’s care directory, and find general health information in one thoughtful portal."}</p>
              <div className="cv-hero-actions"><button className="cv-button cv-button-primary cv-cta-btn" onClick={() => setMode("register")}><span>{hi ? "शुरू करें" : "Get started"}</span> <span className="cv-cta-arrow" aria-hidden="true">→</span></button><button className="cv-button cv-button-secondary" onClick={() => setMode("login")}>{hi ? "पहले से खाता है? साइन इन" : "I already have an account"}</button></div>
              <div className="cv-hero-trust">
                <button type="button" className="cv-trust-chip" onClick={() => setTrustPopover(trustPopover === "profile" ? null : "profile")} aria-expanded={trustPopover === "profile"}>✓ {hi ? "आपके खाते से जुड़ी प्रोफ़ाइल" : "Account-scoped profile"}</button>
                <button type="button" className="cv-trust-chip" onClick={() => setActiveLandingModal("triage")}>✓ {hi ? "नियम-आधारित आपातकालीन जाँच" : "Rule-based emergency checks"}</button>
                <button type="button" className="cv-trust-chip" onClick={() => setLanguage(hi ? "en" : "hi")}>✓ {hi ? "हिंदी और अंग्रेज़ी इंटरफ़ेस" : "English and Hindi interface"}</button>
              </div>
              {trustPopover === "profile" && (
                <div className="cv-trust-popover" role="region" aria-label={hi ? "प्रोफ़ाइल गोपनीयता विवरण" : "Profile isolation details"}>
                  <strong>{hi ? "सख्त खाता अलगाव (RBAC)" : "Strict account-scoped isolation"}</strong>
                  <p>{hi ? "प्रत्येक स्वास्थ्य प्रोफ़ाइल आपके खाते (owner_user_id) से सर्वर स्तर पर सुरक्षित है। आपकी सहमति DPDP सहमति लेज़र में दर्ज होती है और आप कभी भी वापस ले सकते हैं।" : "Every health profile is isolated server-side by owner_user_id and role-based access control. Optional AI storage and recording consents live in your revocable consent ledger."}</p>
                </div>
              )}
            </div>
            <aside className="cv-hero-panel" aria-label={hi ? "पोर्टल सुविधाएँ" : "CareVoice features"}>
              <div className="cv-hero-panel-top">
                <span className="cv-icon-tile">✳</span>
                <span className="cv-feature-tag">{hi ? "आपका केयर पोर्टल" : "YOUR CARE SPACE"}</span>
              </div>
              <h2>{hi ? "बेहतर देखभाल तक आसान पहुँच।" : "A clearer path to the care you need."}</h2>
              <p>{hi ? "क्लिनिक द्वारा उपलब्ध कराए गए वास्तविक रिकॉर्ड से जानकारी पाएँ।" : "See real information returned by your clinic—not fabricated listings or booking confirmations."}</p>
              {liveCounts.loaded && (
                <div className="cv-live-count-pill" aria-live="polite">
                  <i aria-hidden="true" />
                  {liveCounts.hospitals > 0 || liveCounts.doctors > 0
                    ? (hi
                        ? `${liveCounts.hospitals} सत्यापित क्लिनिक · ${liveCounts.doctors} सत्यापित डॉक्टर लाइव`
                        : `${liveCounts.hospitals} verified clinics · ${liveCounts.doctors} verified doctors live`)
                    : (hi
                        ? "लाइव डायरेक्टरी तैयार — अभी कोई सत्यापित क्लिनिक प्रकाशित नहीं"
                        : "Live directory ready — no verified clinics published yet")}
                </div>
              )}
              <div className="cv-feature-lines">
                <button type="button" className="cv-feature-line-btn cv-reveal" onClick={() => setActiveLandingModal("care-path")}>
                  <span>01</span>
                  <b>{hi ? "अपने क्लिनिक से जुड़ें" : "Connect with your clinic"}</b>
                  <small>{hi ? "अपॉइंटमेंट, प्रोफ़ाइल और बिलिंग →" : "Appointments, profile, and billing →"}</small>
                </button>
                <button type="button" className="cv-feature-line-btn cv-reveal" onClick={() => { setDirectorySpecialty(""); setActiveLandingModal("directory"); }}>
                  <span>02</span>
                  <b>{hi ? "स्थानीय देखभाल खोजें" : "Find local care"}</b>
                  <small>{hi ? "डॉक्टर और अस्पताल की लाइव सूची देखें →" : "Explore live doctor and hospital listings →"}</small>
                </button>
                <button type="button" className="cv-feature-line-btn cv-reveal" onClick={() => setActiveLandingModal("triage")}>
                  <span>03</span>
                  <b>{hi ? "सुरक्षा से शुरुआत करें" : "Start with safety"}</b>
                  <small>{hi ? "नियम-आधारित लक्षण जाँच, AI की ज़रूरत नहीं →" : "Deterministic symptom triage, no AI needed →"}</small>
                </button>
              </div>
              <div className="cv-panel-decoration" aria-hidden="true">+</div>
            </aside>
          </section>
          <section className="cv-public-lower cv-reveal" id="care">
            <div className="cv-section-intro"><span className="eyebrow">{hi ? "स्पष्ट और सुलभ देखभाल" : "CARE, WITH CLARITY"}</span><h2>{hi ? "आपकी स्वास्थ्य यात्रा के लिए सहायता" : "Support for your health journey"}</h2><p>{hi ? "अपने क्लिनिक खाते से जुड़ी सुविधाओं के लिए साइन इन करें।" : "Explore live clinic capabilities or sign in to access your account-scoped portal."}</p></div>
            <div className="cv-public-feature-grid">
              <article><span className="cv-icon-tile">▦</span><h3>{hi ? "अपॉइंटमेंट" : "Appointments"}</h3><p>{hi ? "अपने क्लिनिक की सेवा से मुलाक़ात बुक करें, देखें या रद्द करें।" : "Book, review, and cancel visits using your clinic’s appointment service."}</p><button type="button" className="cv-text-button" onClick={() => setActiveLandingModal("care-path")}>{hi ? "कैसे काम करता है →" : "See how it works →"}</button></article>
              <article><span className="cv-icon-tile">♙</span><h3>{hi ? "देखभाल खोजें" : "Find care"}</h3><p>{hi ? "डायरेक्टरी में उपलब्ध डॉक्टर और अस्पताल की प्रोफ़ाइल खोजें।" : "Search doctor and hospital profiles actually available in the directory."}</p><button type="button" className="cv-text-button" onClick={() => { setDirectorySpecialty(""); setActiveLandingModal("directory"); }}>{hi ? "लाइव डायरेक्टरी खोलें →" : "Open live directory →"}</button></article>
              <article><span className="cv-icon-tile">◉</span><h3>CareVoice</h3><p>{hi ? "सामान्य प्रश्न पूछें; यह सहायक पेशेवर देखभाल का विकल्प नहीं है।" : "Ask general questions; the assistant is not a substitute for professional care."}</p><button type="button" className="cv-text-button" onClick={() => setActiveLandingModal("triage")}>{hi ? "लक्षण सुरक्षा जाँच →" : "Try symptom safety check →"}</button></article>
            </div>
          </section>
          <section className="cv-public-lower cv-pilot-section cv-reveal" id="clinics">
            <div className="cv-section-intro">
              <span className="eyebrow">{hi ? "क्लिनिक और पायलट कार्यक्रम" : "FOR CLINICS & PILOTS"}</span>
              <h2>{hi ? "सुरक्षित, चरणबद्ध क्लिनिक रोलआउट।" : "A safe, phased rollout built for real clinics."}</h2>
              <p>
                {hi
                  ? "स्थिर LLM मॉडल + स्वीकृत WHO/NIH/MoHFW RAG + क्लिनिक FAQ + नियम-आधारित आपातकालीन गेट (रोगी चैट पर कोई स्वचालित री-ट्रेनिंग नहीं)।"
                  : "Frozen LLM + approved WHO/NIH/MoHFW RAG + structured clinic FAQs + deterministic emergency triage gate — never auto-training on patient chats."}
              </p>
            </div>
            <div className="cv-pilot-phases-grid">
              <article><span>Phase 0</span><h3>{hi ? "तैयारी" : "Readiness"}</h3><p>{hi ? "सिंथेटिक डेटा, RBAC जाँच, OPD समय व सहमति नोटिस समीक्षा।" : "Synthetic data checks, RBAC isolation, OPD cleanup, and consent notice review."}</p></article>
              <article><span>Phase 1</span><h3>{hi ? "सीमित पायलट" : "Narrow Pilot"}</h3><p>{hi ? "शैडो-मोड समीक्षा, लाइव स्लॉट/FAQ व रिफिल अनुरोध रूटिंग — मानव स्टाफ नियंत्रण में।" : "Shadow-mode review, live slots/FAQs, and refill-request routing with human staff in control."}</p></article>
              <article><span>Phase 2</span><h3>{hi ? "विस्तार" : "Expand"}</h3><p>{hi ? "वॉइस सिम्युलेटर, गैर-PHI लेटेंसी टेलीमेट्री व एस्केलेशन दर (अधूरे ड्रॉप-ऑफ़ अलग रखकर) मापें।" : "Run the voice simulator and measure non-PHI latency, bookings, and escalations (abandoned excluded)."}</p></article>
              <article><span>Phase 3</span><h3>{hi ? "स्केल" : "Scale"}</h3><p>{hi ? "कानूनी DPDP समीक्षा, क्लिनिकल सत्यापन व समर्पित SIP टेलीफोनी के बाद विस्तार।" : "Scale only after legal DPDP review, clinical validation, and dedicated SIP trunking."}</p></article>
            </div>
            <div className="cv-public-feature-grid" style={{ marginTop: "18px" }}>
              <article>
                <span className="cv-icon-tile">◎</span>
                <h3>{hi ? "प्रशासनिक वॉइस AI वर्कफ़्लो" : "Administrative Voice AI Workflows"}</h3>
                <p>
                  {hi
                    ? "बहु-चरणीय लक्षण इनटेक, लाइव 30-मिनट IST डॉक्टर स्लॉट बुकिंग, क्लिनिक FAQ और संरचित रिफिल-समीक्षा हैंडऑफ़ — आपातकालीन 112/108 गेट के साथ।"
                    : "Multi-turn intake, live 30-min IST slot booking, bilingual clinic FAQs, and structured refill-request routing behind a deterministic 112/108 emergency gate."}
                </p>
              </article>
              <article>
                <span className="cv-icon-tile">▤</span>
                <h3>{hi ? "पर-क्लिनिक SaaS वॉइस स्टूडियो" : "Per-Clinic SaaS Voice Studio"}</h3>
                <p>
                  {hi
                    ? "प्रत्येक अस्पताल अपना अभिवादन, सक्रिय वर्कफ़्लो, मासिक सत्र कोटा और 8-परिदृश्य वॉइस सिम्युलेटर सुरक्षित RBAC सीमा में प्रबंधित करता है।"
                    : "Each hospital configures bilingual greetings, enabled workflows, zero-PHI usage quotas, and runs an 8-scenario safety & workflow simulator inside strict RBAC."}
                </p>
              </article>
              <article>
                <span className="cv-icon-tile">✚</span>
                <h3>{hi ? "पंजीकृत चिकित्सक प्राथमिकता" : "Licensed Clinician Primacy"}</h3>
                <p>
                  {hi
                    ? "CareVoice कभी निदान नहीं करता या दवा नहीं लिखता। AI SOAP व Rx ड्राफ़्ट डॉक्टर के E-Sign तक रोगियों से छिपे रहते हैं।"
                    : "CareVoice never diagnoses or prescribes. AI-drafted SOAP notes and prescriptions stay hidden from patients until reviewed and E-signed by the attending doctor."}
                </p>
              </article>
            </div>
            <div className="cv-pilot-actions">
              <button type="button" className="cv-button cv-button-primary" onClick={() => setMode("login")}>
                {hi ? "क्लिनिक / स्टाफ साइन इन →" : "Clinic / Staff Sign In →"}
              </button>
              {bootstrapStatus.setup_available === true && (
                <button type="button" className="cv-button cv-button-secondary" onClick={() => setMode("bootstrap")}>
                  {hi ? "प्लेटफ़ॉर्म एडमिन प्रारंभिक सेटअप" : "Platform Admin Initial Setup"}
                </button>
              )}
            </div>
            <p className="cv-subtle" style={{ textAlign: "center", marginTop: "12px" }}>
              {hi
                ? "तैयारी नियंत्रण केवल सिंथेटिक डेटा पायलट के लिए हैं — यह HIPAA/DPDP प्रमाणन या क्लिनिकल निदान नहीं है।"
                : "Readiness controls only — synthetic data pilot. Not clinically validated, not a medical diagnosis, and not claimed as HIPAA/DPDP certified."}
            </p>
          </section>
          <section className="cv-public-safety" id="safety"><div><span className="eyebrow">{hi ? "सबसे पहले सुरक्षा" : "SAFETY COMES FIRST"}</span><h2>{hi ? "तत्काल मदद चाहिए?" : "Urgent symptoms need urgent care."}</h2><p>{hi ? "यदि आपको तत्काल खतरा हो सकता है, ऑनलाइन जवाब की प्रतीक्षा न करें।" : "If you may be in immediate danger, do not wait for an online response."}</p><div className="cv-emergency-actions"><a href="tel:112">{hi ? "112 पर कॉल करें" : "Call 112"}</a><a href="tel:108">{hi ? "एम्बुलेंस 108" : "Ambulance 108"}</a><a href="tel:14416">{hi ? "टेली-मानस 14416" : "Tele-MANAS 14416"}</a></div></div><PublicTriage language={language} onExploreSpecialty={(hint) => { setDirectorySpecialty(hint || ""); setActiveLandingModal("directory"); }} onBookDoctor={(doc) => { try { window.sessionStorage.setItem("carevoice_pending_booking", JSON.stringify(doc)); } catch {} setMode("login"); }} /></section>
          <footer className="cv-public-footer"><span>© {new Date().getFullYear()} CareVoice Health</span><span>{hi ? "सिंथेटिक डेटा पायलट · वास्तविक रोगी जानकारी न डालें" : "Synthetic data pilot · Do not enter real patient information"}</span></footer>
          <Suspense fallback={null}>
            <CarePathPreviewModal
              open={activeLandingModal === "care-path"}
              onClose={() => setActiveLandingModal(null)}
              language={language}
              onOpenAuth={(nextMode) => setMode(nextMode)}
            />
            <PublicCareDirectoryModal
              open={activeLandingModal === "directory"}
              onClose={() => setActiveLandingModal(null)}
              language={language}
              initialSpecialty={directorySpecialty}
              onBookWithAuth={() => {
                setMode("login");
                setNotice(hi ? "चयनित डॉक्टर के साथ अपॉइंटमेंट पूरा करने के लिए साइन इन करें या खाता बनाएँ।" : "Sign in or create an account to finish booking your selected doctor.");
              }}
            />
            <PublicTriageModal
              open={activeLandingModal === "triage"}
              onClose={() => setActiveLandingModal(null)}
              language={language}
              onExploreSpecialty={(hint) => {
                setDirectorySpecialty(hint || "");
                setActiveLandingModal("directory");
              }}
            />
          </Suspense>
        </>
      ) : (
        <section className="cv-auth-layout">
          <div className="cv-auth-side">
            <button className="cv-back-link" onClick={() => setMode("landing")}>← {hi ? "मुख्य पृष्ठ" : "Back to home"}</button>
            <span className="cv-hero-kicker"><i aria-hidden="true" /> {hi ? "आपका सुरक्षित पोर्टल" : "YOUR PERSONAL CARE PORTAL"}</span>
            <h1>{isRegister ? (hi ? "अपनी देखभाल यात्रा शुरू करें।" : "Make space for better care.") : (hi ? "वापसी पर स्वागत है।" : "Welcome back to your care space.")}</h1>
            <p>{hi ? "आपकी देखभाल से जुड़ी सुविधाएँ एक ही खाते में।" : "Access your profile, appointments, and care directory through your clinic account."}</p>
            <div className="cv-auth-side-note"><span aria-hidden="true">♡</span><p>{hi ? "आपकी गोपनीयता के लिए, इस विकास पोर्टल में केवल सिंथेटिक जानकारी दर्ज करें। आपातकालीन देखभाल में कभी देरी न करें।" : "For your privacy, use only information you intend to store in this development portal. Never delay emergency care."}</p></div>
          </div>
          <form className="cv-auth-card" onSubmit={formSubmit}>
            <span className="eyebrow">{isRegister ? (hi ? "खाता पंजीकरण" : "ACCOUNT REGISTRATION") : isBootstrap ? (hi ? "एक बार का व्यवस्थापक सेटअप" : "ONE-TIME ADMINISTRATOR SETUP") : isResetRequest || isResetConfirm ? (hi ? "पासवर्ड रिकवरी" : "PASSWORD RECOVERY") : (hi ? "सुरक्षित साइन इन" : "SECURE SIGN IN")}</span>
            <h2>{isRegister ? (hi ? "खाता बनाएँ" : "Create your account") : isBootstrap ? (hi ? "प्रारंभिक व्यवस्थापक बनाएँ" : "Create initial administrator") : isResetRequest ? (hi ? "पासवर्ड रीसेट करें" : "Reset your password") : isResetConfirm ? (hi ? "नया पासवर्ड चुनें" : "Choose a new password") : (hi ? "साइन इन करें" : "Sign in")}</h2>
            <p className="cv-subtle">{isBootstrap ? (hi ? "यह केवल पहले व्यवस्थापक के लिए उपलब्ध है। सर्वर ऑपरेटर से सेटअप टोकन प्राप्त करें।" : "Available only for the first administrator. Obtain the setup token from the server operator.") : isResetRequest ? (hi ? "यदि इस ईमेल से खाता जुड़ा है, तो रीसेट निर्देश भेजे जाएँगे।" : "If an account matches this email, reset instructions will be sent.") : isResetConfirm ? (hi ? "रीसेट लिंक से नया पासवर्ड बनाएँ।" : "Set a new password using your reset link.") : isRegister ? (hi ? "शुरू करने के लिए नीचे जानकारी भरें।" : "A few details to get your account started.") : (hi ? "अपने केयर पोर्टल तक पहुँचने के लिए साइन इन करें।" : "Sign in to access your clinic-connected care portal.")}</p>
            {isBootstrap && bootstrapStatus.reason === "token_not_configured" && <div className="cv-error" role="alert">{hi ? "प्रारंभिक सेटअप सक्षम नहीं है। बैकएंड .env में कम से कम 32 अक्षरों वाला ADMIN_BOOTSTRAP_TOKEN सेट करें और बैकएंड रीस्टार्ट करें।" : "Initial setup is not enabled. Set ADMIN_BOOTSTRAP_TOKEN (at least 32 characters) in the backend .env file, then restart the backend."}</div>}
            {isBootstrap && bootstrapStatus.reason === "state_unavailable" && <div className="cv-error" role="alert">{hi ? "सेटअप स्थिति उपलब्ध नहीं है। डेटाबेस माइग्रेशन जाँचें और बैकएंड रीस्टार्ट करें।" : "Setup state is unavailable. Check that database migrations completed, then restart the backend."}</div>}
            {isBootstrap && bootstrapStatus.reason === "status_unavailable" && <div className="cv-error" role="alert">{hi ? "बैकएंड से सेटअप स्थिति नहीं मिल सकी। कनेक्शन जाँचें और पुनः प्रयास करें।" : "Could not check setup availability with the backend. Check the connection and try again."}</div>}
            {isBootstrap && bootstrapStatus.reason === "complete" && <div className="cv-success" role="status">{hi ? "प्रारंभिक व्यवस्थापक सेटअप पहले ही पूरा हो चुका है। साइन इन करें।" : "Initial administrator setup is already complete. Please sign in."}</div>}
            {error && <div className="cv-error" role="alert">{error}</div>}
            {notice && <div className="cv-success" role="status">{notice}</div>}
            {(isRegister || isBootstrap) && <label>{hi ? "पूरा नाम" : "Full name"}<input autoComplete="name" required minLength={2} maxLength={120} value={auth.full_name} onChange={(event) => setAuth({ ...auth, full_name: event.target.value })} placeholder={hi ? "आपका पूरा नाम" : "Your full name"} /></label>}
            {!isResetConfirm && <label>{isLogin ? (hi ? "उपयोगकर्ता नाम या ईमेल" : "Username or email") : (hi ? "ईमेल पता" : "Email address")}<input type={isLogin ? "text" : "email"} autoComplete={isLogin ? "username" : "email"} required maxLength={254} value={auth.email} onChange={(event) => setAuth({ ...auth, email: event.target.value })} placeholder={isLogin ? (hi ? "उपयोगकर्ता नाम या ईमेल पता" : "Username or email address") : "you@example.com"} /></label>}
            {isBootstrap && <label>{hi ? "सेटअप टोकन" : "Setup token"}<input type="password" autoComplete="off" required minLength={32} maxLength={256} value={auth.bootstrap_token} onChange={(event) => setAuth({ ...auth, bootstrap_token: event.target.value })} /></label>}
            {isResetConfirm && !resetToken && <p className="cv-error" role="alert">{hi ? "रीसेट लिंक में टोकन नहीं है। कृपया नया लिंक माँगें।" : "The reset link has no token. Please request a new link."}</p>}
            {(isLogin || isRegister || isResetConfirm || isBootstrap) && <label>{isResetConfirm ? (hi ? "नया पासवर्ड" : "New password") : (hi ? "पासवर्ड" : "Password")}<input type="password" autoComplete={isLogin ? "current-password" : "new-password"} required minLength={isBootstrap ? 12 : isRegister || isResetConfirm ? 10 : 1} maxLength={128} value={auth.password} onChange={(event) => setAuth({ ...auth, password: event.target.value })} placeholder={isLogin ? (hi ? "अपना पासवर्ड दर्ज करें" : "Enter your password") : isBootstrap ? (hi ? "12+ अक्षर, बड़े/छोटे अक्षर, अंक व चिह्न" : "12+ characters with upper/lowercase, number, and symbol") : (hi ? "कम से कम 10 अक्षर" : "At least 10 characters")} /></label>}
            {isBootstrap && <label>{hi ? "पासवर्ड की पुष्टि करें" : "Confirm password"}<input type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={auth.password_confirmation} onChange={(event) => setAuth({ ...auth, password_confirmation: event.target.value })} /></label>}
            {isLogin && auth._needsTotp && (
              <label>
                {hi ? "ऑथेंटिकेटर 6-अंकों का कोड या रिकवरी कोड" : "Authenticator 6-digit or recovery code"}
                <input
                  type="text"
                  name="totp_code"
                  autoComplete="one-time-code"
                  maxLength={16}
                  required
                  autoFocus
                  value={auth.totp_code || ""}
                  onChange={(event) => setAuth({ ...auth, totp_code: event.target.value })}
                  placeholder="123456 or ABCD-EFGH"
                />
              </label>
            )}
            {isRegister && (
              <label className="cv-checkbox-row" style={{ fontSize: "0.86rem", gap: "8px", alignItems: "flex-start" }}>
                <input
                  type="checkbox"
                  checked={Boolean(auth.consent_notice)}
                  onChange={(event) => setAuth({ ...auth, consent_notice: event.target.checked })}
                />
                <span>
                  {hi
                    ? "मैं समझता/समझती हूँ कि यह सिंथेटिक डेटा पायलट पोर्टल है और वैकल्पिक AI चैट स्टोरेज मेरी सहमति से ही सक्रिय होगा (DPDP सहमति लेज़र में दर्ज)।"
                    : "I acknowledge the CareVoice synthetic-pilot privacy notice (policy 2026-12-v1). Optional AI chat storage stays off unless I opt in."}
                </span>
              </label>
            )}
            <button className="cv-button cv-button-primary cv-full" disabled={busy || passkeyBusy || (isBootstrap && !bootstrapStatus.setup_available) || (isResetConfirm && !resetToken)}>{busy && <InlineSpinner />}{busy ? (hi ? "कृपया प्रतीक्षा करें…" : "Please wait…") : isRegister ? (hi ? "खाता बनाएँ" : "Create account") : isBootstrap ? (hi ? "व्यवस्थापक सेटअप करें" : "Set up administrator") : isResetRequest ? (hi ? "रीसेट निर्देश भेजें" : "Send reset instructions") : isResetConfirm ? (hi ? "पासवर्ड बदलें" : "Change password") : (hi ? "साइन इन करें" : "Sign in")} {!busy && <span aria-hidden="true">→</span>}</button>
            {canShowPasskeyLogin && (
              <button
                type="button"
                className="cv-button cv-button-secondary cv-full cv-passkey-login-btn"
                disabled={busy || passkeyBusy}
                onClick={handlePasskeySignIn}
              >
                {passkeyBusy ? <InlineSpinner /> : <CareIcon name="key" size={16} />}
                <span>{passkeyBusy ? (hi ? "पासकी सत्यापित हो रही है…" : "Verifying passkey…") : (hi ? "पासकी से साइन इन करें" : "Sign in with Passkey")}</span>
              </button>
            )}
            {isLogin && <p className="cv-auth-switch"><button type="button" onClick={() => { setError(""); setNotice(""); setMode("forgot-password"); }}>{hi ? "पासवर्ड भूल गए?" : "Forgot password?"}</button></p>}
            {(isLogin || isRegister) ? <p className="cv-auth-switch">{isRegister ? (hi ? "पहले से खाता है?" : "Already have an account?") : (hi ? "CareVoice में नए हैं?" : "New to CareVoice?")} <button type="button" onClick={() => { setError(""); setMode(isRegister ? "login" : "register"); }}>{isRegister ? (hi ? "साइन इन" : "Sign in") : (hi ? "खाता बनाएँ" : "Create account")}</button></p> : <p className="cv-auth-switch"><button type="button" onClick={() => { setError(""); setNotice(""); setMode("login"); }}>{hi ? "साइन इन पर वापस जाएँ" : "Back to sign in"}</button></p>}
            <div className="cv-auth-emergency"><strong>{hi ? "आपातकाल?" : "Is this an emergency?"}</strong><span>{hi ? "112 या 108 पर कॉल करें।" : "Call 112 or 108 now."}</span></div>
          </form>
        </section>
      )}
    </main>
  );
}

// Renders an accessible toggle button group to switch between English and Hindi interface languages.
function LanguageToggle({ language, setLanguage }) {
  return (
    <div className="cv-language-toggle" role="group" aria-label="Interface language">
      <button type="button" aria-pressed={language === "en"} onClick={() => setLanguage("en")}>EN</button>
      <button type="button" aria-pressed={language === "hi"} onClick={() => setLanguage("hi")}>हिं</button>
    </div>
  );
}

// Dropdown selector allowing users to switch between system auto, light, and dark visual themes.
function ThemeSelector({ theme, setTheme, language }) {
  const hi = language === "hi";
  return (
    <label className="cv-theme-selector">
      <span className="cv-sr-only">{hi ? "रंग थीम" : "Color theme"}</span>
      <select
        aria-label={hi ? "रंग थीम" : "Color theme"}
        value={theme}
        onChange={(event) => setTheme(event.target.value)}
      >
        <option value="system">{hi ? "सिस्टम" : "Auto"}</option>
        <option value="light">{hi ? "लाइट" : "Light"}</option>
        <option value="dark">{hi ? "डार्क" : "Dark"}</option>
      </select>
    </label>
  );
}

// Renders subtle offline emergency readiness banner with 112/108/14416 and optional cached ICE summary.
function OfflineEmergencyBanner({ language, expanded, onToggle }) {
  const hi = language === "hi";
  let cached = null;
  try {
    const raw = window.localStorage.getItem("carevoice_offline_emergency_card");
    cached = raw ? JSON.parse(raw) : null;
  } catch {
    cached = null;
  }
  return (
    <div className="cv-offline-banner" role="alert">
      <div className="cv-offline-banner-row">
        <div className="cv-offline-banner-copy">
          <CareIcon name="wifi-off" size={16} />
          <span>
            {hi
              ? "आप ऑफ़लाइन हैं। आपातकाल में तुरंत कॉल करें:"
              : "You are offline. For emergencies call immediately:"}
            {" "}
            <a href="tel:112">112</a> · <a href="tel:108">108</a> · <a href="tel:14416">14416</a>
          </span>
        </div>
        {cached && (
          <button type="button" className="cv-button cv-button-secondary cv-offline-card-btn" onClick={onToggle}>
            <CareIcon name="heart-shield" size={14} />
            <span>{expanded ? (hi ? "छुपाएँ" : "Hide ICE Card") : (hi ? "सहेजा ICE कार्ड देखें" : "View Cached ICE Card")}</span>
          </button>
        )}
      </div>
      {expanded && cached && (
        <div className="cv-offline-card-summary">
          <strong>{cached.full_name}</strong> · {hi ? "रक्त समूह:" : "Blood:"} <b>{cached.blood_group || "N/A"}</b>
          {cached.emergency_contact_phone && (
            <> · ICE: <a href={`tel:${cached.emergency_contact_phone}`}>{cached.emergency_contact_name || "Contact"} ({cached.emergency_contact_phone})</a></>
          )}
          {Array.isArray(cached.allergies) && cached.allergies.length > 0 && (
            <div><small>{hi ? "एलर्जी:" : "Allergies:"} {cached.allergies.join(", ")}</small></div>
          )}
        </div>
      )}
    </div>
  );
}

// Maps role identifier slugs to localized human-readable display badges in English or Hindi.
function roleLabel(role, hindi) {
  if (role === "platform_admin") return hindi ? "प्लेटफ़ॉर्म एडमिन" : "Platform administrator";
  if (role === "hospital_admin") return hindi ? "अस्पताल एडमिन" : "Hospital administrator";
  if (role === "hospital_staff") return hindi ? "अस्पताल टीम" : "Hospital staff";
  if (role === "doctor") return hindi ? "डॉक्टर" : "Doctor";
  return hindi ? "रोगी खाता" : "Patient account";
}
