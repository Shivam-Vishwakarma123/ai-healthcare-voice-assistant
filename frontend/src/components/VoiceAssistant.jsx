import { useEffect, useRef, useState } from "react";
import { apiRequest, openAssistantStream } from "../services/api";
import { formatDoctorName } from "../utils/formatters";
import { createTtsQueue } from "../utils/ttsQueue";
import { safeHttpUrl } from "../services/roleAccess";
import { useToast } from "./ToastProvider";
import Modal from "./Modal";
import CareIcon from "./CareIcons";
import LocationSearchBar from "./LocationSearchBar";
import { InlineSpinner, ThinkingIndicator, TopProgressBar } from "./Loaders";

const WORKFLOW_LAUNCHERS = [
  {
    id: "symptom_intake_and_guidance",
    en: "Symptom Intake",
    hi: "लक्षण जानकारी",
    descEn: "Structured check & red-flag screen",
    descHi: "लक्षण व सुरक्षा जाँच",
    promptEn: "I have mild fever and headache since yesterday. What should I monitor?",
    promptHi: "मुझे कल से हल्का बुखार और सिर दर्द है। मुझे क्या ध्यान रखना चाहिए?",
  },
  {
    id: "appointment_scheduling_assist",
    en: "Find Doctor & Book Slot",
    hi: "डॉक्टर व लाइव स्लॉट",
    descEn: "Verified clinicians & live IST slots",
    descHi: "सत्यापित डॉक्टर व खुले स्लॉट",
    promptEn: "Help me find a verified doctor and check open appointment slots.",
    promptHi: "मुझे एक सत्यापित डॉक्टर खोजने और खुले अपॉइंटमेंट स्लॉट देखने में मदद करें।",
  },
  {
    id: "clinic_faq_and_policy",
    en: "Clinic Timings & FAQs",
    hi: "क्लिनिक समय व FAQ",
    descEn: "OPD hours, departments & refunds",
    descHi: "OPD समय, विभाग व रिफंड नीति",
    promptEn: "What are the OPD timings, departments, and cancellation refund policy?",
    promptHi: "OPD का समय, विभाग और रद्दीकरण रिफंड नीति क्या है?",
  },
  {
    id: "medication_refill_request",
    en: "Refill Request Handoff",
    hi: "दवा रिफिल अनुरोध",
    descEn: "Route refill review to clinic staff",
    descHi: "क्लिनिक टीम को रिफिल अनुरोध",
    promptEn: "I need to request a prescription refill review from my clinic.",
    promptHi: "मुझे अपने क्लिनिक से दवा रिफिल समीक्षा का अनुरोध भेजना है।",
  },
  {
    id: "post_visit_followup",
    en: "Post-Visit Check",
    hi: "फ़ॉलो-अप जाँच",
    descEn: "Upcoming visits & signed summaries",
    descHi: "आगामी विज़िट व हस्ताक्षरित सारांश",
    promptEn: "Show my upcoming appointments and finalized post-visit follow-up summary.",
    promptHi: "मेरे आगामी अपॉइंटमेंट और हस्ताक्षरित फ़ॉलो-अप रिकॉर्ड का सारांश दिखाएँ।",
  },
  {
    id: "human_escalation",
    en: "Talk to Clinic Staff",
    hi: "क्लिनिक स्टाफ से बात",
    descEn: "Warm handoff with summary",
    descHi: "संक्षिप्त सारांश सहित संपर्क",
    promptEn: "Please prepare a summary and connect me with human clinic staff.",
    promptHi: "कृपया सारांश तैयार करें और मुझे क्लिनिक स्टाफ से जोड़ें।",
  },
];

function displayDoctorName(name, hi = false) {
  return formatDoctorName(name, { hi, fallback: hi ? "चिकित्सक" : "Clinician" });
}

function makeIdempotencyKey() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `cv-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function assistantErrorMessage(message, hindi) {
  const detail = String(message || "");
  if (/ollama|model.{0,80}(not downloaded|not found)|not downloaded.{0,80}model/i.test(detail)) {
    return hindi
      ? "AI सेवा अभी उपलब्ध नहीं है। नियम-आधारित मार्गदर्शन उपलब्ध है; कृपया फिर प्रयास करें।"
      : "The AI service is temporarily unavailable. Deterministic guidance remains available; please retry.";
  }
  return detail || (hindi ? "संदेश भेजा नहीं जा सका। कृपया फिर प्रयास करें।" : "Your message could not be sent. Please try again.");
}

function engineModeLabel(mode, hi) {
  switch (mode) {
    case "live_llm":
      return hi ? "लाइव AI" : "Live AI";
    case "deterministic_tool":
      return hi ? "लाइव क्लिनिक डेटा" : "Live Clinic Tool";
    case "offline_fallback":
      return hi ? "ऑफ़लाइन / फ़ॉलबैक मार्गदर्शन" : "Offline / Fallback Mode";
    case "emergency_gate":
      return hi ? "आपातकालीन सुरक्षा गेट" : "Emergency Gate";
    case "safety_block":
      return hi ? "सुरक्षा नियम अवरोध" : "Safety Guardrail";
    default:
      return mode || (hi ? "सहायक" : "Assistant");
  }
}

function urgencyMeta(urgency, hi) {
  if (urgency === "emergency") {
    return { cls: "emergency", icon: "shield", label: hi ? "आपातकाल" : "Emergency" };
  }
  if (urgency === "urgent") {
    return { cls: "urgent", icon: "alert", label: hi ? "तत्काल" : "Urgent" };
  }
  return { cls: "routine", icon: "info", label: hi ? "मार्गदर्शन" : "Guidance" };
}

// Interactive multi-turn AI healthcare voice agent — viewport-fitted, chat-first studio layout
// with compact controls rail, popover Specialty Care Navigators, barge-in stop, live slot booking,
// clinic FAQs, refill-request routing, and warm staff handoff.
export default function VoiceAssistant({
  token,
  user,
  language = "en",
  onNavigate,
  onBookDoctor,
  initialPrompt = "",
  onInitialPromptConsumed,
}) {
  const toast = useToast();
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [voiceLang, setVoiceLang] = useState(language === "hi" ? "hi" : "en");
  const [selectedIntentHint, setSelectedIntentHint] = useState(null);
  const [locationFilter, setLocationFilter] = useState({ country_code: "IN", postal_code: "", lat: null, lng: null, radius_km: 25 });
  const [handoffNotice, setHandoffNotice] = useState(false);
  const [busy, setBusy] = useState(false);
  const [agentPhase, setAgentPhase] = useState("idle"); // idle | listening | safety_check | lookup | thinking | speaking
  const [savingReport, setSavingReport] = useState(false);
  const [bookingSlotKey, setBookingSlotKey] = useState(null);
  const [bookedSlotKeys, setBookedSlotKeys] = useState(() => new Set());
  const [slotToConfirm, setSlotToConfirm] = useState(null);
  const [sendingHandoffKey, setSendingHandoffKey] = useState(null);
  const [sentHandoffKeys, setSentHandoffKeys] = useState(() => new Set());
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [copiedIndex, setCopiedIndex] = useState(null);
  const [transcriptionBusy, setTranscriptionBusy] = useState(false);
  const [speechConfig, setSpeechConfig] = useState(null);
  const [speechConfigError, setSpeechConfigError] = useState("");
  const [aiHealth, setAiHealth] = useState(null);
  const [transcriptNeedsConfirmation, setTranscriptNeedsConfirmation] = useState(false);
  const [error, setError] = useState("");

  // Layout UI states (compact popover + responsive controls rail drawer)
  const [navMenuOpen, setNavMenuOpen] = useState(false);
  const [controlsOpen, setControlsOpen] = useState(false);

  // Multi-tenant clinic agent selection (public non-PII)
  const [hospitals, setHospitals] = useState([]);
  const [selectedHospitalId, setSelectedHospitalId] = useState("");
  const [clinicAgentConfig, setClinicAgentConfig] = useState(null);

  // Patient pre-chat appointment context (strictly non-PII, finalized Rx only)
  const [preChatContext, setPreChatContext] = useState(null);
  const [usePreChatContext, setUsePreChatContext] = useState(true);
  const [preChatDismissed, setPreChatDismissed] = useState(false);

  // Specialty Care Navigators (single local model, safe non-diagnostic guides)
  const [specialists, setSpecialists] = useState([]);
  const [selectedSpecialistId, setSelectedSpecialistId] = useState("general_health");

  // Consent and history state
  const [consentToStore, setConsentToStore] = useState(() => {
    try {
      return localStorage.getItem("carevoice_history_consent") === "true";
    } catch {
      return false;
    }
  });
  const [conversations, setConversations] = useState([]);
  const [activeConversationId, setActiveConversationId] = useState(null);
  const [clearHistoryOpen, setClearHistoryOpen] = useState(false);
  const [clearingHistory, setClearingHistory] = useState(false);
  const [callbackOpen, setCallbackOpen] = useState(false);
  const [callbackHospitals, setCallbackHospitals] = useState([]);
  const [callbackForm, setCallbackForm] = useState({
    hospital_id: "",
    reason: "human_requested",
    urgency: "routine",
    summary: "",
  });
  const [callbackBusy, setCallbackBusy] = useState(false);

  const recognitionRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const recordedChunksRef = useRef([]);
  const recordingTimeoutRef = useRef(null);
  const audioCtxRef = useRef(null);
  const analyserFrameRef = useRef(null);
  const chatEndRef = useRef(null);
  const phaseTimerRef = useRef(null);
  const navPopoverRef = useRef(null);

  const hi = language === "hi";
  const effectiveVoiceHi = voiceLang === "hi";
  const orbState =
    busy || transcriptionBusy
      ? "thinking"
      : listening
      ? "listening"
      : speaking
      ? "speaking"
      : "idle";

  useEffect(() => {
    setVoiceLang(language === "hi" ? "hi" : "en");
  }, [language]);

  useEffect(() => {
    if (!initialPrompt) return;
    setDraft(initialPrompt);
    setHandoffNotice(true);
    onInitialPromptConsumed?.();
  }, [initialPrompt, onInitialPromptConsumed]);

  useEffect(() => {
    if (messages.length > 0 || busy) {
      chatEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  }, [messages.length, busy]);

  // Close Specialty Care Navigator popover or Controls drawer on Escape / outside click
  useEffect(() => {
    if (!navMenuOpen && !controlsOpen) return;
    const onPointerDown = (e) => {
      if (navMenuOpen && navPopoverRef.current && !navPopoverRef.current.contains(e.target)) {
        setNavMenuOpen(false);
      }
    };
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        setNavMenuOpen(false);
        setControlsOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [navMenuOpen, controlsOpen]);

  function stopSpeaking() {
    try {
      window.speechSynthesis?.cancel?.();
    } catch {
      // ignore unsupported synthesis cancel
    }
    setSpeaking(false);
    if (!busy && !listening && !transcriptionBusy) {
      setAgentPhase("idle");
    }
  }

  function interruptAll() {
    stopSpeaking();
    try {
      if (mediaRecorderRef.current?.state === "recording") {
        mediaRecorderRef.current.stop();
      }
      recognitionRef.current?.stop();
    } catch {
      // ignore
    }
    setListening(false);
    setAgentPhase("idle");
  }

  function stopMicVisualizer() {
    if (analyserFrameRef.current) {
      cancelAnimationFrame(analyserFrameRef.current);
      analyserFrameRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    setMicLevel(0);
  }

  function startMicVisualizer(stream) {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx || !stream) return;
      const ctx = new AudioCtx();
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 64;
      source.connect(analyser);
      audioCtxRef.current = ctx;
      const bins = new Uint8Array(analyser.frequencyBinCount);
      const tick = () => {
        analyser.getByteFrequencyData(bins);
        let sum = 0;
        for (let i = 0; i < bins.length; i += 1) sum += bins[i];
        const avg = bins.length ? sum / bins.length / 255 : 0;
        setMicLevel(Math.min(1, avg * 1.8));
        analyserFrameRef.current = requestAnimationFrame(tick);
      };
      analyserFrameRef.current = requestAnimationFrame(tick);
    } catch {
      // Graceful CSS fallback
    }
  }

  useEffect(() => {
    if (!error) return;
    toast(error, "error");
    setError("");
  }, [error, toast]);

  useEffect(() => {
    let active = true;
    apiRequest("/assistant/speech-to-text/config", token)
      .then((config) => {
        if (active) setSpeechConfig(config);
      })
      .catch((reason) => {
        if (active) setSpeechConfigError(reason.message || "Speech input settings could not be loaded.");
      });

    apiRequest("/assistant/health", "")
      .then((health) => {
        if (active) setAiHealth(health);
      })
      .catch(() => {});

    apiRequest("/providers/hospitals?limit=50&offset=0", "")
      .then((page) => {
        if (active && Array.isArray(page?.items)) {
          setHospitals(page.items);
          setCallbackHospitals(page.items);
        }
      })
      .catch(() => {});

    apiRequest("/assistant/specialists", "")
      .then((data) => {
        if (active && Array.isArray(data?.items)) {
          setSpecialists(data.items);
        }
      })
      .catch(() => {});

    return () => {
      active = false;
      recognitionRef.current?.stop();
      if (mediaRecorderRef.current?.state === "recording") {
        mediaRecorderRef.current.onstop = null;
        mediaRecorderRef.current.stop();
      }
      mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
      stopMicVisualizer();
      window.speechSynthesis?.cancel?.();
      window.clearTimeout(recordingTimeoutRef.current);
      window.clearTimeout(phaseTimerRef.current);
    };
  }, [token]);

  // Fetch per-clinic voice agent studio configuration when user selects a hospital
  useEffect(() => {
    let active = true;
    const qs = selectedHospitalId ? `?hospital_id=${encodeURIComponent(selectedHospitalId)}` : "";
    apiRequest(`/assistant/clinic-agent-config${qs}`, "")
      .then((cfg) => {
        if (active) setClinicAgentConfig(cfg);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [selectedHospitalId]);

  useEffect(() => {
    if (!token || user?.role !== "patient") {
      setPreChatContext(null);
      return;
    }
    let active = true;
    apiRequest("/assistant/pre-chat-context", token)
      .then((ctx) => {
        if (active && ctx) {
          setPreChatContext(ctx);
          if (ctx.has_upcoming_appointment) {
            setPreChatDismissed(false);
            setUsePreChatContext(true);
          }
        }
      })
      .catch(() => {
        if (active) setPreChatContext(null);
      });
    return () => {
      active = false;
    };
  }, [token, user?.role]);

  useEffect(() => {
    if (!token || !consentToStore) {
      setConversations([]);
      return;
    }
    let active = true;
    apiRequest("/assistant/conversations", token)
      .then((data) => {
        if (active && Array.isArray(data)) setConversations(data);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [token, consentToStore]);

  async function handleConsentChange(e) {
    const nextConsent = e.target.checked;
    setConsentToStore(nextConsent);
    try {
      localStorage.setItem("carevoice_history_consent", nextConsent ? "true" : "false");
    } catch {
      // ignore localStorage errors
    }
    if (!nextConsent) setActiveConversationId(null);
    if (token) {
      try {
        await apiRequest("/privacy/consents", token, {
          method: "POST",
          body: JSON.stringify({
            purpose: "ai_chat_storage",
            granted: nextConsent,
            policy_version: "2026-12-v1",
            channel: "voice_assistant",
          }),
        });
      } catch {
        // non-blocking consent ledger sync
      }
    }
  }

  async function openCallbackModal(prefill = null) {
    setCallbackOpen(true);
    if (prefill) {
      setCallbackForm({
        hospital_id: prefill.hospital_id ? String(prefill.hospital_id) : (selectedHospitalId || (callbackHospitals[0]?.id ? String(callbackHospitals[0].id) : "")),
        reason: prefill.reason || "human_requested",
        urgency: prefill.urgency === "urgent" ? "urgent" : "routine",
        summary: prefill.summary || "",
      });
    }
    try {
      const hospPage = await apiRequest("/providers/hospitals?limit=50&offset=0", "");
      const items = Array.isArray(hospPage?.items) ? hospPage.items : [];
      setCallbackHospitals(items);
      if (items[0]?.id && !prefill?.hospital_id && !callbackForm.hospital_id) {
        setCallbackForm((prev) => ({ ...prev, hospital_id: selectedHospitalId || String(items[0].id) }));
      }
    } catch {
      // keep existing
    }
  }

  async function sendStructuredEscalation(payload, cardKey) {
    if (!token) {
      toast(hi ? "अनुरोध भेजने के लिए कृपया साइन इन करें।" : "Please sign in to route requests to clinic staff.", "warning", { language });
      return;
    }
    setSendingHandoffKey(cardKey);
    try {
      await apiRequest("/escalations", token, {
        method: "POST",
        body: JSON.stringify({
          hospital_id: payload.hospital_id ? Number(payload.hospital_id) : (selectedHospitalId ? Number(selectedHospitalId) : null),
          source: "voice_assistant",
          reason: payload.reason || "human_requested",
          urgency: payload.urgency === "urgent" ? "urgent" : "routine",
          summary: String(payload.summary || "").slice(0, 950),
        }),
      });
      setSentHandoffKeys((prev) => new Set(prev).add(cardKey));
      toast(
        payload.reason === "refill_request"
          ? (hi ? "रिफिल समीक्षा अनुरोध क्लिनिक टीम को भेजा गया।" : "Refill review request routed to clinic staff.")
          : (hi ? "संक्षिप्त सारांश सहित क्लिनिक डेस्क को सूचित किया गया।" : "Structured handoff sent to the clinic reception queue."),
        "success",
        { language },
      );
    } catch (err) {
      toast(err?.message || (hi ? "अनुरोध भेजा नहीं जा सका।" : "Could not send request."), "error", { language });
    } finally {
      setSendingHandoffKey(null);
    }
  }

  async function submitCallbackRequest(event) {
    event.preventDefault();
    if (callbackForm.summary.trim().length < 5) return;
    setCallbackBusy(true);
    try {
      await apiRequest("/escalations", token, {
        method: "POST",
        body: JSON.stringify({
          hospital_id: callbackForm.hospital_id ? Number(callbackForm.hospital_id) : null,
          source: "voice_assistant",
          reason: callbackForm.reason,
          urgency: callbackForm.urgency,
          summary: callbackForm.summary.trim(),
        }),
      });
      toast(hi ? "आपका मानव सहायता अनुरोध क्लिनिक डेस्क को भेजा गया।" : "Callback request sent to the clinic reception desk.", "success", { language });
      setCallbackOpen(false);
      setCallbackForm((prev) => ({ ...prev, summary: "" }));
    } catch (err) {
      toast(err?.message || (hi ? "अनुरोध भेजा नहीं जा सका।" : "Could not send callback request."), "error", { language });
    } finally {
      setCallbackBusy(false);
    }
  }

  async function bookSlotDirectly(slot) {
    const slotKey = `${slot.doctor_id}-${slot.scheduled_for}`;
    if (!token || user?.role !== "patient") {
      if (onBookDoctor) {
        onBookDoctor({
          doctor_id: slot.doctor_id,
          doctor_name: slot.doctor_name,
          specialty: slot.specialty,
          hospital_name: slot.hospital_name,
          fee_minor: slot.fee_minor,
        });
      }
      return;
    }
    setBookingSlotKey(slotKey);
    try {
      await apiRequest("/providers/appointments", token, {
        method: "POST",
        headers: { "Idempotency-Key": makeIdempotencyKey() },
        body: JSON.stringify({
          doctor_id: slot.doctor_id,
          scheduled_for: slot.scheduled_for,
          consultation_type: slot.consultation_type || "in_person",
          notes: "Booked via CareVoice Assistant",
        }),
      });
      setBookedSlotKeys((prev) => new Set(prev).add(slotKey));
      setSlotToConfirm(null);
      toast(
        hi
          ? `${displayDoctorName(slot.doctor_name, true)} के साथ ${slot.display_label} बुक हो गया।`
          : `Appointment booked with ${displayDoctorName(slot.doctor_name)} for ${slot.display_label}.`,
        "success",
        {
          language,
          action: onNavigate
            ? { label: hi ? "अपॉइंटमेंट देखें" : "View Appointments", onClick: () => onNavigate("Appointments") }
            : undefined,
        },
      );
    } catch (err) {
      toast(err?.message || (hi ? "स्लॉट बुक नहीं हो सका।" : "Could not book that slot. It may have just been taken."), "error", { language });
    } finally {
      setBookingSlotKey(null);
    }
  }

  async function loadConversation(convId) {
    if (!convId) {
      setActiveConversationId(null);
      setMessages([]);
      return;
    }
    setBusy(true);
    try {
      const data = await apiRequest(`/assistant/conversations/${convId}`, token);
      setActiveConversationId(data.id);
      const loadedMessages = (data.messages || []).map((m) => ({
        role: m.role,
        content: m.content,
        citations: m.citations || [],
        urgency: m.structured_data?.urgency || m.metadata_json?.urgency || "routine",
        intent: m.structured_data?.intent || null,
        engine_mode: m.structured_data?.engine_mode || null,
        total_latency_ms: m.structured_data?.total_latency_ms ?? null,
      }));
      setMessages(loadedMessages);
      setControlsOpen(false);
    } catch (err) {
      setError(err.message || "Could not load consultation transcript.");
    } finally {
      setBusy(false);
    }
  }

  async function clearAllHistory() {
    if (!token) return;
    setClearingHistory(true);
    try {
      await apiRequest("/assistant/conversations", token, { method: "DELETE" });
      setConversations([]);
      setActiveConversationId(null);
      setMessages([]);
      setClearHistoryOpen(false);
      toast(hi ? "बातचीत इतिहास हटा दिया गया है।" : "Consultation history cleared successfully.", "success");
    } catch (err) {
      setError(err.message || "Could not clear consultation history.");
    } finally {
      setClearingHistory(false);
    }
  }

  function startNewConsultation() {
    stopSpeaking();
    setActiveConversationId(null);
    setSelectedIntentHint(null);
    setMessages([]);
    setDraft("");
    setNavMenuOpen(false);
  }

  async function dispatchPrompt(rawContent, intentHintOverride = null, forceAppointmentContext = null) {
    const content = (rawContent || "").trim();
    if (!content || busy || transcriptionBusy) return;
    stopSpeaking(); // Auto barge-in: stop TTS immediately when user sends a turn
    setNavMenuOpen(false);

    const isPatient = user?.role === "patient";
    const hasApptCtx = Boolean(isPatient && preChatContext?.has_upcoming_appointment && preChatContext?.appointment?.appointment_id);
    const shouldIncludeApptCtx = forceAppointmentContext !== null
      ? Boolean(forceAppointmentContext && hasApptCtx)
      : Boolean(usePreChatContext && !preChatDismissed && hasApptCtx);

    const nextMessages = [...messages, { role: "user", content }];
    setMessages(nextMessages);
    setDraft("");
    setTranscriptNeedsConfirmation(false);
    setError("");
    setBusy(true);
    setAgentPhase("safety_check");
    window.clearTimeout(phaseTimerRef.current);
    phaseTimerRef.current = window.setTimeout(() => {
      setAgentPhase((cur) => (cur === "safety_check" ? "lookup" : cur));
    }, 350);

    const payloadBody = {
      messages: nextMessages.slice(-20).map(({ role, content: text }) => ({ role, content: text })),
      conversation_id: activeConversationId,
      consent_to_store: consentToStore,
      intent_hint: intentHintOverride || selectedIntentHint || null,
      hospital_id: selectedHospitalId ? Number(selectedHospitalId) : null,
      language: voiceLang,
      specialist_id: selectedSpecialistId || null,
      allow_offline_fallback: true,
      include_appointment_context: shouldIncludeApptCtx,
      country_code: locationFilter.country_code || "IN",
      ...(locationFilter.postal_code?.trim() ? { postal_code: locationFilter.postal_code.trim() } : {}),
      ...(locationFilter.lat != null && locationFilter.lng != null ? { lat: locationFilter.lat, lng: locationFilter.lng } : {}),
      radius_km: Number(locationFilter.radius_km) || 25,
      ...(shouldIncludeApptCtx
        ? { appointment_context_id: Number(preChatContext.appointment.appointment_id) }
        : {}),
    };

    const ttsQueue = createTtsQueue({ lang: effectiveVoiceHi ? "hi-IN" : "en-IN" });
    try {
      let result = null;
      // Prefer unbuffered SSE token streaming for low TTFA; seamlessly fall back to JSON /chat if needed.
      try {
        const streamResp = await openAssistantStream(payloadBody, token);
        const contentType = streamResp.headers.get("content-type") || "";
        if (streamResp.ok && contentType.includes("text/event-stream") && streamResp.body) {
          const reader = streamResp.body.getReader();
          const decoder = new TextDecoder("utf-8");
          let rawBuf = "";
          let streamedText = "";
          let bubbleCreated = false;
          let currentEvent = "message";

          const handleEvent = (evtName, dataObj) => {
            if (evtName === "stage") {
              if (dataObj?.stage === "emergency_gate") setAgentPhase("safety_check");
              else if (dataObj?.stage === "retrieval_complete") setAgentPhase("compose");
            } else if (evtName === "token" && typeof dataObj?.delta === "string") {
              streamedText += dataObj.delta;
              if (!bubbleCreated) {
                bubbleCreated = true;
                setMessages((cur) => [...cur, { role: "assistant", content: streamedText, urgency: "routine" }]);
              } else {
                setMessages((cur) => {
                  const copy = [...cur];
                  const last = copy[copy.length - 1];
                  if (last && last.role === "assistant") {
                    copy[copy.length - 1] = { ...last, content: streamedText };
                  }
                  return copy;
                });
              }
            } else if (evtName === "done") {
              result = dataObj;
            }
          };

          while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            rawBuf += decoder.decode(value, { stream: true });
            const blocks = rawBuf.split(/\n\n/);
            rawBuf = blocks.pop() || "";
            for (const block of blocks) {
              const lines = block.split(/\r?\n/);
              let evt = currentEvent;
              const dataLines = [];
              for (const line of lines) {
                if (line.startsWith("event:")) evt = line.slice(6).trim();
                else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
              }
              if (dataLines.length > 0) {
                try {
                  handleEvent(evt, JSON.parse(dataLines.join("\n")));
                } catch {
                  // Ignore malformed keepalive comment frame
                }
              }
            }
          }
          ttsQueue.flush();
          if (bubbleCreated && result) {
            setMessages((cur) => cur.slice(0, -1));
          }
        }
      } catch {
        ttsQueue.cancel();
        result = null;
      }

      if (!result) {
        result = await apiRequest("/assistant/chat", token, {
          method: "POST",
          body: JSON.stringify(payloadBody),
        });
      }
      setSelectedIntentHint(null);

      if (result.conversation_id) {
        if (!activeConversationId) setActiveConversationId(result.conversation_id);
        if (consentToStore && token) {
          apiRequest("/assistant/conversations", token).then((data) => {
            if (Array.isArray(data)) setConversations(data);
          }).catch(() => {});
        }
      }

      const answer = {
        role: "assistant",
        content: result.reply,
        citations: result.citations || [],
        urgency: result.urgency || "routine",
        recommended_doctors: result.recommended_doctors || [],
        suggested_slots: result.suggested_slots || [],
        clinic_faqs: result.clinic_faqs || [],
        followup_items: result.followup_items || [],
        refill_request: result.refill_request || null,
        handoff_summary: result.handoff_summary || null,
        follow_up_questions: result.follow_up_questions || [],
        conflicting_sources: result.conflicting_sources || result.source_conflict || false,
        insufficient_reference_material: result.insufficient_reference_material || false,
        precautionary_escalation_note: result.precautionary_escalation_note || null,
        retrieval_confidence: result.retrieval_confidence ?? null,
        intent: result.intent || null,
        engine_mode: result.engine_mode || null,
        active_model: result.active_model || null,
        triage_latency_ms: result.triage_latency_ms ?? null,
        llm_latency_ms: result.llm_latency_ms ?? null,
        total_latency_ms: result.total_latency_ms ?? null,
        offline_notice: result.offline_notice || null,
        specialist_id: result.specialist_id || null,
        specialist_title: result.specialist_title || null,
        specialist_helplines: result.specialist_helplines || [],
        specialist_disclaimer: result.specialist_disclaimer || null,
      };
      setMessages((current) => [...current, answer]);
    } catch (requestError) {
      ttsQueue.cancel();
      setError(assistantErrorMessage(requestError.message, hi));
      setMessages((current) => current.slice(0, -1));
      setDraft(content);
    } finally {
      window.clearTimeout(phaseTimerRef.current);
      setBusy(false);
      setAgentPhase("idle");
    }
  }

  function sendMessage(event) {
    event?.preventDefault();
    if (transcriptNeedsConfirmation) return;
    void dispatchPrompt(draft, selectedIntentHint);
  }

  function handleComposerKeyDown(event) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent?.isComposing) {
      event.preventDefault();
      if (!busy && !transcriptionBusy && !transcriptNeedsConfirmation && draft.trim()) {
        void dispatchPrompt(draft, selectedIntentHint);
      }
    }
  }

  function launchWorkflow(workflow) {
    const text = hi ? workflow.promptHi : workflow.promptEn;
    setSelectedIntentHint(workflow.id);
    if (!busy && !transcriptionBusy) {
      void dispatchPrompt(text, workflow.id);
    } else {
      setDraft(text);
    }
  }

  async function saveAssessmentReport() {
    if (!token || savingReport) return;
    setSavingReport(true);
    try {
      const report = await apiRequest("/records/reports/generate", token, {
        method: "POST",
        body: JSON.stringify({
          conversation_id: activeConversationId || null,
          report_type: "symptom_assessment",
        }),
      });
      toast(
        hi
          ? `आकलन रिपोर्ट (${report.report_id || "Saved"}) स्वास्थ्य रिकॉर्ड में सहेजी गई।`
          : `Assessment report (${report.report_id || "Saved"}) added to your Health Records.`,
        "success",
        {
          language,
          action: onNavigate
            ? { label: hi ? "रिकॉर्ड देखें" : "View Records", onClick: () => onNavigate("Health records") }
            : undefined,
        },
      );
    } catch (err) {
      toast(
        err?.message || (hi ? "मूल्यांकन रिपोर्ट सहेजी नहीं जा सकी।" : "Could not save assessment report."),
        "error",
        { language },
      );
    } finally {
      setSavingReport(false);
    }
  }

  function applyQuickChip(snippet) {
    setDraft((prev) => (prev.trim() ? `${prev.trim()} · ${snippet}` : snippet));
  }

  function startListening() {
    stopSpeaking(); // Barge-in: cancel TTS when patient starts speaking again
    setError("");
    if (!speechConfig) {
      setError(
        speechConfigError ||
          (hi ? "वॉइस सेटिंग लोड हो रही हैं। कृपया प्रतीक्षा करें या लिखें।" : "Voice settings are loading. Please wait or type your message.")
      );
      return;
    }
    if (speechConfig.provider !== "browser") {
      void startServerRecording();
      return;
    }
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      setError("Voice input is not supported in this browser. Try Chrome, Edge, or type your message.");
      return;
    }
    const recognition = new SpeechRecognition();
    recognition.lang = effectiveVoiceHi ? "hi-IN" : "en-IN";
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      setDraft(event.results[0][0].transcript);
      setTranscriptNeedsConfirmation(true);
    };
    recognition.onerror = (event) =>
      setError(`Microphone could not transcribe speech (${event.error}). Check browser microphone permission.`);
    recognition.onend = () => {
      setListening(false);
      setAgentPhase("idle");
    };
    recognitionRef.current = recognition;
    setListening(true);
    setAgentPhase("listening");
    try {
      recognition.start();
    } catch {
      setListening(false);
      setAgentPhase("idle");
      setError("Could not start voice capture. Check microphone permission and try again.");
    }
  }

  async function startServerRecording() {
    if (!speechConfig?.transcription_enabled) {
      setError(hi ? "कॉन्फ़िगर किया गया वॉइस प्रदाता उपलब्ध नहीं है। आप लिखकर जारी रख सकते हैं।" : "The configured speech provider is unavailable. You can continue by typing.");
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      setError(hi ? "यह ब्राउज़र रिकॉर्डिंग का समर्थन नहीं करता। कृपया लिखें।" : "This browser cannot record audio. Please type your message.");
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find((type) =>
        window.MediaRecorder.isTypeSupported(type)
      );
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      mediaStreamRef.current = stream;
      mediaRecorderRef.current = recorder;
      recordedChunksRef.current = [];
      startMicVisualizer(stream);
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) recordedChunksRef.current.push(event.data);
      };
      recorder.onerror = () => {
        setError(hi ? "ऑडियो रिकॉर्डिंग विफल हुई। कृपया दोबारा प्रयास करें या लिखें।" : "Audio recording failed. Try again or type your message.");
        recorder.onstop = null;
        if (recorder.state === "recording") recorder.stop();
        stopMediaStream();
        setListening(false);
        setAgentPhase("idle");
      };
      recorder.onstop = () => {
        window.clearTimeout(recordingTimeoutRef.current);
        stopMediaStream();
        setListening(false);
        void transcribeRecording(recorder.mimeType || "audio/webm");
      };
      recorder.start();
      setListening(true);
      setAgentPhase("listening");
      recordingTimeoutRef.current = window.setTimeout(() => {
        if (recorder.state === "recording") recorder.stop();
      }, 60_000);
    } catch {
      stream?.getTracks().forEach((track) => track.stop());
      setListening(false);
      setAgentPhase("idle");
      setError(hi ? "माइक्रोफ़ोन शुरू नहीं हो सका। अनुमति जाँचें या लिखें।" : "Could not start the microphone. Check permission or type your message.");
    }
  }

  function stopMediaStream() {
    stopMicVisualizer();
    mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
    mediaStreamRef.current = null;
  }

  async function transcribeRecording(mimeType) {
    const audio = new Blob(recordedChunksRef.current, { type: mimeType });
    recordedChunksRef.current = [];
    if (!audio.size) {
      setError(hi ? "कोई ऑडियो रिकॉर्ड नहीं हुआ। कृपया फिर से बोलें या लिखें।" : "No audio was recorded. Try again or type your message.");
      return;
    }
    if (audio.size > speechConfig.max_audio_bytes) {
      setError(hi ? "रिकॉर्डिंग आकार सीमा से बड़ी है। छोटा संदेश रिकॉर्ड करें या लिखें।" : "The recording exceeds the size limit. Record a shorter message or type it.");
      return;
    }
    setTranscriptionBusy(true);
    setAgentPhase("thinking");
    setError("");
    try {
      const extension = mimeType.includes("ogg") ? "ogg" : mimeType.includes("mp4") ? "mp4" : "webm";
      const form = new FormData();
      form.append("file", audio, `voice.${extension}`);
      form.append("language", effectiveVoiceHi ? "hi" : "en");
      const result = await apiRequest("/assistant/speech-to-text", token, {
        method: "POST",
        body: form,
      });
      setDraft(result.transcript);
      setTranscriptNeedsConfirmation(result.requires_confirmation);
    } catch (reason) {
      setError(
        reason.message ||
          (hi ? "आवाज़ लिखित रूप में नहीं बदली जा सकी। आप लिखकर जारी रख सकते हैं।" : "Audio could not be transcribed. You can continue by typing.")
      );
    } finally {
      setTranscriptionBusy(false);
      setAgentPhase("idle");
    }
  }

  function speak(content) {
    if (!("speechSynthesis" in window)) {
      setError("Speech playback is not supported in this browser.");
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(content);
    utterance.lang = effectiveVoiceHi ? "hi-IN" : "en-IN";
    utterance.onstart = () => {
      setSpeaking(true);
      setAgentPhase("speaking");
    };
    utterance.onend = () => {
      setSpeaking(false);
      setAgentPhase("idle");
    };
    utterance.onerror = () => {
      setSpeaking(false);
      setAgentPhase("idle");
    };
    setSpeaking(true);
    setAgentPhase("speaking");
    window.speechSynthesis.speak(utterance);
  }

  async function copyReply(content, index) {
    try {
      await navigator.clipboard?.writeText(content);
      setCopiedIndex(index);
      toast(hi ? "उत्तर कॉपी हो गया।" : "Reply copied to clipboard.", "success", { language, duration: 2200 });
      window.setTimeout(() => setCopiedIndex((cur) => (cur === index ? null : cur)), 2000);
    } catch {
      toast(hi ? "कॉपी नहीं हो सका।" : "Could not copy reply.", "error", { language });
    }
  }

  const phaseText = (() => {
    if (agentPhase === "listening" || listening) return hi ? "सुन रहा है…" : "Listening…";
    if (agentPhase === "safety_check") return hi ? "सुरक्षा जाँच (112/108)…" : "Safety check (112/108)…";
    if (agentPhase === "lookup") return hi ? "क्लिनिक डेटा / RAG देख रहा है…" : "Looking up clinic data & RAG…";
    if (agentPhase === "thinking" || busy || transcriptionBusy) return hi ? "सहायक सोच रहा है…" : "Thinking…";
    if (agentPhase === "speaking" || speaking) return hi ? "बोल रहा है… (रोकें)" : "Speaking… (tap Stop)";
    return hi ? "तैयार · वॉइस या टेक्स्ट" : "Ready · Voice or text";
  })();

  const enabledWorkflows = clinicAgentConfig?.enabled_workflows || WORKFLOW_LAUNCHERS.map((w) => w.id);
  const visibleLaunchers = WORKFLOW_LAUNCHERS.filter((w) => enabledWorkflows.includes(w.id));
  const activeSpecialist = specialists.find((s) => s.id === selectedSpecialistId) || specialists[0] || null;
  const showModifierChips = messages.length > 0 || draft.trim().length > 0;
  const preChatLabel = preChatContext?.appointment
    ? (hi
        ? `आगामी: ${displayDoctorName(preChatContext.appointment.doctor_name, true)} · ${preChatContext.appointment.short_ist_date} · ${preChatContext.finalized_prescriptions_count || 0} अंतिम Rx`
        : `Upcoming: ${displayDoctorName(preChatContext.appointment.doctor_name)} · ${preChatContext.appointment.short_ist_date} · ${preChatContext.finalized_prescriptions_count || 0} finalized Rx`)
    : "";
  const specialistStripText = activeSpecialist
    ? (activeSpecialist.id === "mental_wellness"
        ? (hi ? activeSpecialist.description_hi : activeSpecialist.description_en)
        : (hi ? activeSpecialist.red_flags_hi : activeSpecialist.red_flags_en))
    : "";

  return (
    <section className="cv-studio-layout" aria-label={hi ? "CareVoice सहायक कार्यस्थल" : "CareVoice assistant studio"}>
      <TopProgressBar active={busy || transcriptionBusy} label={phaseText} />

      {/* MAIN CHAT-FIRST CANVAS (~75% width on desktop, full width on tablet/mobile) */}
      <div className="card cv-studio-main" aria-label="CareVoice conversation">
        {/* Compact Studio Header Bar: Specialty Navigator Dropdown + Runtime Status + Actions */}
        <div className="cv-studio-topbar">
          <div className="cv-nav-trigger-wrap" ref={navPopoverRef}>
            {specialists.length > 0 ? (
              <button
                type="button"
                className={`cv-specialist-trigger ${navMenuOpen ? "open" : ""}`}
                aria-haspopup="listbox"
                aria-expanded={navMenuOpen}
                aria-label={hi ? "विशेषता देखभाल मार्गदर्शक चुनें" : "Choose Specialty Care Navigator"}
                onClick={() => setNavMenuOpen((open) => !open)}
              >
                <span className="cv-specialist-trigger-icon">
                  <CareIcon name={activeSpecialist?.id || "general_health"} size={15} />
                </span>
                <span className="cv-specialist-trigger-label">
                  {activeSpecialist ? (hi ? activeSpecialist.title_hi : activeSpecialist.title_en) : (hi ? "विशेषता देखभाल मार्गदर्शक" : "Specialty Care Navigators")}
                </span>
                {activeSpecialist && (
                  <small className="cv-specialist-count" title={hi ? "सत्यापित डॉक्टर" : "Verified clinicians"}>
                    {activeSpecialist.verified_doctors_count}
                  </small>
                )}
                <CareIcon name="chevron-down" size={14} className={`cv-chevron ${navMenuOpen ? "rotated" : ""}`} />
              </button>
            ) : (
              <span className="cv-studio-title-fallback">
                <CareIcon name="general_health" size={16} />
                {hi ? "CareVoice सहायक" : "CareVoice assistant"}
              </span>
            )}
            <span className="cv-specialist-badge">
              {hi ? "गैर-निदानात्मक गाइड · डॉक्टर नहीं" : "Non-diagnostic intake guide"}
            </span>

            {navMenuOpen && specialists.length > 0 && (
              <div
                className="cv-specialist-popover"
                role="listbox"
                aria-label={hi ? "विशेषता देखभाल मार्गदर्शक" : "Specialty Care Navigators"}
              >
                <div className="cv-specialist-popover-head">
                  <div>
                    <strong>{hi ? "विशेषता देखभाल मार्गदर्शक" : "Specialty Care Navigators"}</strong>
                    <small>{hi ? "गैर-निदानात्मक गाइड · डॉक्टर नहीं" : "Non-diagnostic intake guide · Not a doctor"}</small>
                  </div>
                  <button
                    type="button"
                    className="cv-icon-btn"
                    onClick={() => setNavMenuOpen(false)}
                    aria-label={hi ? "बंद करें" : "Close navigator menu"}
                  >
                    <CareIcon name="x" size={15} />
                  </button>
                </div>
                <div className="cv-specialist-popover-grid">
                  {specialists.map((nav) => {
                    const active = nav.id === selectedSpecialistId;
                    return (
                      <button
                        key={nav.id}
                        type="button"
                        role="option"
                        aria-selected={active}
                        className={`cv-specialist-option ${active ? "active" : ""}`}
                        onClick={() => {
                          setSelectedSpecialistId(nav.id);
                          setSelectedIntentHint(nav.id === "clinic_desk" ? "appointment_scheduling_assist" : null);
                          setNavMenuOpen(false);
                        }}
                      >
                        <span className="cv-specialist-option-icon">
                          <CareIcon name={nav.id} size={16} />
                        </span>
                        <span className="cv-specialist-option-copy">
                          <strong>{hi ? nav.title_hi : nav.title_en}</strong>
                          <small>{nav.verified_doctors_count} {hi ? "सत्यापित डॉक्टर" : "verified"}</small>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>

          <div className="cv-studio-topbar-actions">
            {aiHealth && (
              <span className="cv-studio-health-dot" role="status" title={
                aiHealth.ai_provider?.live_reachable
                  ? `${aiHealth.ai_provider.provider} · ${aiHealth.ai_provider.model} · RAG ${aiHealth.rag_documents_count ?? 0} docs`
                  : (hi ? "फ़ॉलबैक मोड तैयार" : "Offline / Fallback Ready")
              }>
                <i className={`cv-dot ${aiHealth.ai_provider?.live_reachable ? "ok" : "warn"}`} aria-hidden="true" />
                <span className="cv-studio-health-text">
                  {aiHealth.ai_provider?.live_reachable ? aiHealth.ai_provider.model : (hi ? "फ़ॉलबैक" : "Fallback")}
                </span>
              </span>
            )}
            <button
              type="button"
              className="cv-studio-icon-action"
              onClick={startNewConsultation}
              title={hi ? "नया परामर्श सत्र" : "New consultation"}
              aria-label={hi ? "नया परामर्श सत्र" : "New consultation"}
            >
              <CareIcon name="plus" size={15} />
              <span className="cv-action-label-desktop">{hi ? "नया" : "New"}</span>
            </button>
            <button
              type="button"
              className={`cv-studio-icon-action cv-rail-toggle-btn ${controlsOpen ? "active" : ""}`}
              onClick={() => setControlsOpen((o) => !o)}
              aria-expanded={controlsOpen}
              aria-controls="cv-studio-controls-rail"
              aria-label={hi ? "सत्र सेटिंग्स और इतिहास" : "Session controls & history"}
            >
              <CareIcon name="sliders" size={15} />
              <span>{hi ? "सेटिंग्स" : "Controls"}</span>
            </button>
          </div>
        </div>

        {/* Concise 1-line active navigator safety strip (no tall boxed card) */}
        {activeSpecialist && (
          <div className="cv-specialist-strip" aria-live="polite">
            <span className="cv-specialist-strip-text" title={specialistStripText}>
              {activeSpecialist.id === "mental_wellness" ? (
                <a href="tel:14416" className="cv-helpline-inline">
                  <CareIcon name="phone" size={13} />
                  {hi ? "24×7 टेली-मानस 14416" : "24×7 Tele-MANAS 14416"}
                </a>
              ) : (
                <CareIcon name="shield" size={13} />
              )}{" "}
              <span>{specialistStripText}</span>
            </span>
          </div>
        )}

        {/* Locked 1-line dismissible Pre-Chat Appointment Context Chip (patients only, <=38px desktop) */}
        {user?.role === "patient" && preChatContext?.has_upcoming_appointment && preChatContext?.appointment && !preChatDismissed && (
          <div className={`cv-prechat-chip ${usePreChatContext ? "active" : ""}`} role="region" aria-label={hi ? "आगामी अपॉइंटमेंट संदर्भ" : "Upcoming appointment context"}>
            <span className="cv-prechat-chip-icon" aria-hidden="true">
              <CareIcon name="calendar" size={13} />
            </span>
            <span className="cv-prechat-chip-label" title={preChatLabel}>
              {preChatLabel}
            </span>
            <div className="cv-prechat-chip-actions">
              <button
                type="button"
                className={`cv-prechat-btn ${usePreChatContext ? "on" : ""}`}
                aria-pressed={usePreChatContext}
                onClick={() => setUsePreChatContext((prev) => !prev)}
              >
                {usePreChatContext ? (hi ? "उपयोग में" : "Using") : (hi ? "उपयोग" : "Use")}
              </button>
              <button
                type="button"
                className="cv-prechat-btn cv-prechat-btn-prep"
                disabled={busy || transcriptionBusy}
                onClick={() => {
                  setUsePreChatContext(true);
                  dispatchPrompt(
                    hi
                      ? "मेरी आगामी डॉक्टर विज़िट के लिए गैर-निदानात्मक तैयारी प्रश्न सुझाएँ।"
                      : "Help me prepare non-diagnostic questions for my upcoming doctor visit.",
                    null,
                    true,
                  );
                }}
              >
                {hi ? "तैयारी" : "Prep"}
              </button>
              <button
                type="button"
                className="cv-prechat-dismiss"
                aria-label={hi ? "संदर्भ चिप हटाएँ" : "Dismiss appointment context chip"}
                onClick={() => setPreChatDismissed(true)}
              >
                <CareIcon name="x" size={12} />
              </button>
            </div>
          </div>
        )}

        {/* Scrollable Workspace Body: Welcome Canvas OR Active Chat Thread */}
        <div className="cv-studio-scroll" aria-live="polite">
          {!messages.length ? (
            <div className="cv-welcome-canvas">
              <div className="cv-welcome-orb-row">
                <div className={`voice-orb-stage cv-orb-compact state-${orbState}`} style={{ "--mic-level": micLevel.toFixed(3) }} aria-hidden="true">
                  <span className="voice-orb-ring voice-orb-ring-outer" />
                  <span className="voice-orb-ring voice-orb-ring-mid" />
                  <div className={`voice-orb state-${orbState}`}>
                    <div className="voice-eq-bars">
                      <span /><span /><span /><span /><span />
                    </div>
                  </div>
                </div>
                <div className="cv-welcome-heading">
                  <div className={`voice-state-pill state-${orbState}`} aria-live="polite">
                    <i aria-hidden="true" />
                    {phaseText}
                  </div>
                  <h2>{hi ? "मैं आज आपकी क्या सहायता कर सकता हूँ?" : "What healthcare task can I help with?"}</h2>
                  <p>
                    {clinicAgentConfig
                      ? (hi ? clinicAgentConfig.agent_greeting_hi : clinicAgentConfig.agent_greeting_en)
                      : (hi
                        ? "लक्षण इनटेक, लाइव डॉक्टर स्लॉट, क्लिनिक FAQ, रिफिल अनुरोध और स्टाफ हैंडऑफ़ — हर संदेश की आपातकालीन जाँच पहले।"
                        : "Symptom intake, live verified IST slots, clinic FAQs, refill routing, and warm staff handoff — emergency-screened first.")}
                  </p>
                </div>
              </div>

              {(speaking || listening) && (
                <button
                  type="button"
                  className="cv-barge-in-btn"
                  onClick={interruptAll}
                  aria-label={hi ? "बोलना या सुनना रोकें" : "Stop / interrupt agent"}
                >
                  <CareIcon name="stop" size={13} />
                  {hi ? "रोकें (Barge-In)" : "Stop / Interrupt"}
                </button>
              )}

              {/* ONE unified clean starter grid (6 workflows, monochrome SVG outline icons) */}
              <div className="cv-starter-grid" aria-label={hi ? "त्वरित कार्य चुनें" : "Voice agent workflows"}>
                {visibleLaunchers.map((wf) => (
                  <button
                    key={wf.id}
                    type="button"
                    className="cv-starter-card"
                    disabled={busy || transcriptionBusy}
                    onClick={() => launchWorkflow(wf)}
                  >
                    <span className="cv-starter-card-icon">
                      <CareIcon name={wf.id} size={17} />
                    </span>
                    <span className="cv-starter-card-copy">
                      <strong>{hi ? wf.hi : wf.en}</strong>
                      <small>{hi ? wf.descHi : wf.descEn}</small>
                    </span>
                  </button>
                ))}
              </div>

              <LocationSearchBar value={locationFilter} onChange={setLocationFilter} language={voiceLang} compact />
              {/* Show contextual navigator starter prompts only when user switches away from default */}
              {activeSpecialist && activeSpecialist.id !== "general_health" && (
                <div className="cv-contextual-prompts" aria-label={hi ? "सुझाए गए प्रश्न" : "Suggested prompts"}>
                  {(hi ? activeSpecialist.starter_prompts_hi : activeSpecialist.starter_prompts_en).map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      className="cv-prompt-ghost-btn"
                      disabled={busy || transcriptionBusy}
                      onClick={() => dispatchPrompt(prompt, activeSpecialist.id === "clinic_desk" ? "appointment_scheduling_assist" : null)}
                    >
                      <span>{prompt}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="chat-messages cv-studio-messages">
              {messages.map((message, index) => {
                const uMeta = urgencyMeta(message.urgency, hi);
                return (
                  <article className={`chat-message cv-msg-enter ${message.role}`} style={{ animationDelay: `${Math.min(index, 4) * 35}ms` }} key={`${index}-${message.role}`}>
                    <div className="cv-msg-meta-row">
                      <b>{message.role === "user" ? (hi ? "आप" : "You") : "CareVoice"}</b>
                      <div className="cv-msg-badges">
                        {message.role === "assistant" && message.specialist_title && (
                          <span className="cv-engine-badge">{message.specialist_title}</span>
                        )}
                        {message.role === "assistant" && message.engine_mode && (
                          <span className={`cv-engine-badge mode-${message.engine_mode}`}>
                            {engineModeLabel(message.engine_mode, hi)}
                          </span>
                        )}
                        {message.role === "assistant" && message.urgency && (
                          <span className={`cv-urgency-badge ${uMeta.cls}`}>
                            <CareIcon name={uMeta.icon} size={12} />
                            {uMeta.label}
                          </span>
                        )}
                      </div>
                    </div>

                    <p>{message.content}</p>

                    {/* Real measured latency telemetry */}
                    {message.role === "assistant" && (message.total_latency_ms !== null && message.total_latency_ms !== undefined) && (
                      <div className="cv-latency-strip" aria-label={hi ? "मापी गई विलंबता" : "Measured turnaround latency"}>
                        {message.triage_latency_ms != null && <span>{hi ? "ट्राइएज" : "Triage"}: {message.triage_latency_ms}ms</span>}
                        {message.llm_latency_ms != null && <span>LLM: {message.llm_latency_ms}ms</span>}
                        <span>{hi ? "कुल" : "Total"}: {message.total_latency_ms}ms</span>
                        {message.active_model && <span>{message.active_model}</span>}
                      </div>
                    )}

                    {message.role === "assistant" && message.offline_notice && (
                      <div className="cv-alert cv-alert-warning cv-msg-callout">
                        <CareIcon name="info" size={14} />
                        <span>{message.offline_notice}</span>
                      </div>
                    )}

                    {message.role === "assistant" && message.conflicting_sources && (
                      <div className="cv-alert cv-alert-warning cv-msg-callout">
                        <CareIcon name="alert" size={14} />
                        <div>
                          <strong>Conflicting Clinical Guidance Detected:</strong>{" "}
                          Retrieved public-health sources provide differing urgent-care recommendations. Consult a qualified clinician immediately, or call 112/108 if symptoms worsen.
                        </div>
                      </div>
                    )}

                    {message.role === "assistant" && message.insufficient_reference_material && (
                      <div className="cv-alert cv-alert-warning cv-msg-callout cv-msg-callout-info">
                        <CareIcon name="info" size={14} />
                        <div>
                          <strong>Clinical Reference Gap:</strong>{" "}
                          No verified public-health source met the clinical evidence threshold for this query. Discuss personal symptoms with a qualified clinician.
                        </div>
                      </div>
                    )}

                    {message.role === "assistant" && message.precautionary_escalation_note && (
                      <div className="cv-precaution-note">
                        <strong>Precautionary Escalation:</strong> {message.precautionary_escalation_note}
                      </div>
                    )}

                    {/* Live Open IST Slot Action Cards — grouped cleanly by Doctor with wrapping IST slot pills */}
                    {message.role === "assistant" && message.suggested_slots?.length > 0 && (() => {
                      const grouped = [];
                      const byDoc = new Map();
                      for (const slot of message.suggested_slots) {
                        const key = String(slot.doctor_id);
                        if (!byDoc.has(key)) {
                          const entry = {
                            doctor_id: slot.doctor_id,
                            doctor_name: slot.doctor_name,
                            specialty: slot.specialty,
                            hospital_name: slot.hospital_name,
                            consultation_type: slot.consultation_type,
                            fee_minor: slot.fee_minor,
                            slots: [],
                          };
                          byDoc.set(key, entry);
                          grouped.push(entry);
                        }
                        byDoc.get(key).slots.push(slot);
                      }
                      return (
                        <div className="cv-action-section">
                          <div className="cv-action-title">
                            <CareIcon name="calendar" size={14} />
                            {hi ? "लाइव उपलब्ध IST स्लॉट (30-मिनट)" : "Live Open IST Slots (30-min)"}
                          </div>
                          <div className="cv-assistant-slot-groups">
                            {grouped.map((group) => (
                              <div key={group.doctor_id} className="cv-assistant-slot-doctor-card">
                                <div className="cv-assistant-slot-doctor-head">
                                  <div>
                                    <strong>{displayDoctorName(group.doctor_name)}</strong>
                                    <small>
                                      {group.specialty}
                                      {group.hospital_name ? ` · ${group.hospital_name}` : ""}
                                      {group.consultation_type ? ` · ${group.consultation_type.replace("_", " ")}` : ""}
                                    </small>
                                  </div>
                                  <span className="cv-assistant-slot-fee">₹{Math.round((group.fee_minor || 0) / 100)}</span>
                                </div>
                                <div className="cv-assistant-slot-pills" role="group" aria-label={`${displayDoctorName(group.doctor_name)} slots`}>
                                  {group.slots.map((slot) => {
                                    const slotKey = `${slot.doctor_id}-${slot.scheduled_for}`;
                                    const isBooked = bookedSlotKeys.has(slotKey);
                                    const isBooking = bookingSlotKey === slotKey;
                                    return (
                                      <button
                                        key={slotKey}
                                        type="button"
                                        className={`cv-assistant-slot-pill ${isBooked ? "is-booked" : ""}`}
                                        disabled={isBooked || isBooking}
                                        onClick={() => {
                                          if (!token || user?.role !== "patient") {
                                            void bookSlotDirectly(slot);
                                          } else {
                                            setSlotToConfirm(slot);
                                          }
                                        }}
                                      >
                                        {isBooking && <InlineSpinner />}
                                        {isBooked && <CareIcon name="check" size={13} />}
                                        <span>{isBooked ? (hi ? `${slot.display_label} · बुक` : `${slot.display_label} · Booked`) : slot.display_label}</span>
                                      </button>
                                    );
                                  })}
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      );
                    })()}

                    {/* Live Clinic FAQ Cards */}
                    {message.role === "assistant" && message.clinic_faqs?.length > 0 && (
                      <div className="cv-action-section">
                        <div className="cv-action-title">
                          <CareIcon name="building" size={14} />
                          {hi ? "सत्यापित क्लिनिक जानकारी व नीतियाँ" : "Verified Clinic FAQs & Policies"}
                        </div>
                        <div className="cv-faq-card-list">
                          {message.clinic_faqs.map((faq) => (
                            <div key={faq.id} className="cv-faq-mini-card">
                              <div className="cv-faq-mini-head">
                                <span className="cv-faq-cat">{faq.category}</span>
                                <strong>{faq.hospital_name}</strong>
                              </div>
                              <div className="cv-faq-q">{faq.question}</div>
                              <div className="cv-faq-a">{faq.answer}</div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Safe Medication Refill Request Routing Card */}
                    {message.role === "assistant" && message.refill_request && (
                      <div className="cv-action-section cv-refill-card">
                        <div className="cv-action-title">
                          <CareIcon name="pill" size={14} />
                          {hi ? "सुरक्षित रिफिल समीक्षा अनुरोध" : "Safe Medication Refill Request"}
                        </div>
                        <p className="cv-card-note">{message.refill_request.safety_notice}</p>
                        {message.refill_request.last_prescription_ref && (
                          <div className="cv-subtle" style={{ marginBottom: "8px" }}>
                            {hi ? "अंतिम हस्ताक्षरित Rx संदर्भ:" : "Latest finalized Rx reference:"} <strong>{message.refill_request.last_prescription_ref}</strong>
                          </div>
                        )}
                        <div className="cv-inline-actions">
                          <button
                            type="button"
                            className={`cv-doctor-book-btn ${sentHandoffKeys.has(`refill-${index}`) ? "is-completed" : ""}`}
                            disabled={sentHandoffKeys.has(`refill-${index}`) || sendingHandoffKey === `refill-${index}`}
                            onClick={() => sendStructuredEscalation(message.refill_request, `refill-${index}`)}
                          >
                            {sendingHandoffKey === `refill-${index}` && <InlineSpinner />}
                            {sentHandoffKeys.has(`refill-${index}`) && <CareIcon name="check" size={13} />}
                            <span>
                              {sentHandoffKeys.has(`refill-${index}`)
                                ? (hi ? "क्लिनिक को भेजा गया" : "Routed to Clinic")
                                : (hi ? "क्लिनिक को रिफिल अनुरोध भेजें →" : "Route Refill Request to Clinic →")}
                            </span>
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Post-Visit Follow-Up Items */}
                    {message.role === "assistant" && message.followup_items?.length > 0 && (
                      <div className="cv-action-section">
                        <div className="cv-action-title">
                          <CareIcon name="clipboard" size={14} />
                          {hi ? "आपके अपॉइंटमेंट व हस्ताक्षरित रिकॉर्ड" : "Your Appointments & Finalized Records"}
                        </div>
                        <div className="cv-faq-card-list">
                          {message.followup_items.map((item, idx) => (
                            <div key={`${item.type}-${idx}`} className="cv-faq-mini-card">
                              <strong>{item.title}</strong>
                              <div className="cv-subtle" style={{ marginTop: "2px" }}>{item.subtitle}</div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Warm Human Escalation Handoff Card */}
                    {message.role === "assistant" && message.handoff_summary && (message.intent === "human_escalation" || message.intent === "post_visit_followup") && (
                      <div className="cv-action-section cv-handoff-card">
                        <div className="cv-action-title">
                          <CareIcon name="handshake" size={14} />
                          {message.handoff_summary.label}
                        </div>
                        <p className="cv-card-note">{message.handoff_summary.summary}</p>
                        <div className="cv-inline-actions">
                          <button
                            type="button"
                            className={`cv-doctor-book-btn ${sentHandoffKeys.has(`handoff-${index}`) ? "is-completed" : ""}`}
                            disabled={sentHandoffKeys.has(`handoff-${index}`) || sendingHandoffKey === `handoff-${index}`}
                            onClick={() => sendStructuredEscalation(message.handoff_summary, `handoff-${index}`)}
                          >
                            {sendingHandoffKey === `handoff-${index}` && <InlineSpinner />}
                            {sentHandoffKeys.has(`handoff-${index}`) && <CareIcon name="check" size={13} />}
                            <span>
                              {sentHandoffKeys.has(`handoff-${index}`)
                                ? (hi ? "स्टाफ को भेजा गया" : "Sent to Clinic Desk")
                                : (hi ? "सारांश सहित एस्केलेट करें →" : "Escalate with Summary →")}
                            </span>
                          </button>
                          <button
                            type="button"
                            className="cv-button cv-button-quiet"
                            onClick={() => openCallbackModal(message.handoff_summary)}
                          >
                            {hi ? "सारांश संपादित करें" : "Edit & Send"}
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Verified RAG Citations */}
                    {message.role === "assistant" && message.citations?.length > 0 && (
                      <details className="chat-citations" open>
                        <summary className="cv-citation-summary">
                          <span className="cv-inline-icon-label">
                            <CareIcon name="book" size={14} />
                            {hi ? "सत्यापित स्रोत साक्ष्य व अनिश्चितता" : "Clinical Evidence & Uncertainty"} ({message.citations.length})
                          </span>
                          {message.retrieval_confidence !== null && message.retrieval_confidence !== undefined && (
                            <span className={`cv-badge ${message.retrieval_confidence >= 0.45 ? "cv-badge-routine" : "cv-badge-urgent"}`} style={{ fontSize: "0.75rem" }}>
                              Confidence: {(message.retrieval_confidence * 100).toFixed(0)}%
                            </span>
                          )}
                        </summary>
                        <ul>
                          {message.citations.map((citation) => (
                            <li key={`${citation.source_url}-${citation.version}`}>
                              {safeHttpUrl(citation.source_url) ? (
                                <a href={safeHttpUrl(citation.source_url)} target="_blank" rel="noopener noreferrer">
                                  {citation.title}
                                </a>
                              ) : (
                                <strong>{citation.title}</strong>
                              )}
                              <span className="cv-source-licence"> · {citation.licence}</span>
                              <br />
                              <small>
                                {citation.provenance} · v{citation.version} · retrieved{" "}
                                {new Date(citation.retrieval_date).toLocaleDateString()}
                              </small>
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}

                    {/* Verified Doctor Recommendation Cards */}
                    {message.role === "assistant" && message.recommended_doctors?.length > 0 && (
                      <div className="cv-doctor-recommendations">
                        <div className="cv-doctor-recommendations-title">
                          <CareIcon name="stethoscope" size={14} />
                          <span>{hi ? "सुझाए गए सत्यापित चिकित्सक:" : "Recommended Verified Clinicians:"}</span>
                        </div>
                        <div className="cv-doctor-grid">
                          {message.recommended_doctors.map((doc) => (
                            <div key={doc.doctor_id} className="cv-doctor-card">
                              <div className="cv-doctor-card-header">
                                <h4 className="cv-doctor-card-name">{displayDoctorName(doc.doctor_name)}</h4>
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
                                <span className="cv-doctor-card-fee">₹{Math.round((doc.fee_minor || 0) / 100)}</span>
                                {(onBookDoctor || onNavigate) && (
                                  <button
                                    type="button"
                                    className="cv-doctor-book-btn"
                                    onClick={() => (onBookDoctor ? onBookDoctor(doc) : onNavigate("Find care"))}
                                  >
                                    {hi ? "बुक विज़िट →" : "Book visit →"}
                                  </button>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {message.role === "assistant" && (
                      <div className="cv-assistant-message-actions">
                        <button className="text-button cv-msg-action-btn" type="button" onClick={() => (speaking ? stopSpeaking() : speak(message.content))}>
                          <CareIcon name={speaking ? "stop" : "volume"} size={13} />
                          <span>{speaking ? (hi ? "सुनना रोकें" : "Stop audio") : (hi ? "ज़ोर से सुनें" : "Read aloud")}</span>
                        </button>
                        <button className="text-button cv-copy-btn cv-msg-action-btn" type="button" onClick={() => copyReply(message.content, index)}>
                          <CareIcon name={copiedIndex === index ? "check" : "copy"} size={13} />
                          <span>{copiedIndex === index ? (hi ? "कॉपी हुआ" : "Copied") : (hi ? "कॉपी" : "Copy")}</span>
                        </button>
                        {message.handoff_summary && message.intent === "symptom_intake_and_guidance" && (
                          <button
                            type="button"
                            className="text-button cv-msg-action-btn"
                            onClick={() => openCallbackModal(message.handoff_summary)}
                          >
                            <CareIcon name="user" size={13} />
                            <span>{hi ? "सारांश सहित स्टाफ से बात" : "Escalate with summary"}</span>
                          </button>
                        )}
                        {token && index === messages.length - 1 && (
                          <button
                            className="cv-button cv-button-quiet cv-save-report-btn"
                            type="button"
                            disabled={savingReport}
                            onClick={saveAssessmentReport}
                          >
                            {savingReport ? <InlineSpinner /> : <CareIcon name="file" size={13} />}
                            <span>{hi ? "स्वास्थ्य रिकॉर्ड में रिपोर्ट सहेजें" : "Save Assessment Report to Health Records"}</span>
                          </button>
                        )}
                      </div>
                    )}
                  </article>
                );
              })}

              {transcriptionBusy && (
                <ThinkingIndicator
                  variant="waveform"
                  stage={hi ? "आवाज़ को लिखित रूप में बदला जा रहा है…" : "Transcribing your voice input…"}
                  subtext={hi ? "सुरक्षित स्पीच-टू-टेक्स्ट प्रोसेसिंग" : "Secure speech-to-text processing"}
                />
              )}
              {busy && (
                <ThinkingIndicator
                  variant="waveform"
                  stage={phaseText}
                  subtext={hi ? "सुरक्षा गेट + लाइव क्लिनिक डेटा + सत्यापित RAG" : "Emergency gate + live clinic data + verified RAG"}
                />
              )}
              <div ref={chatEndRef} aria-hidden="true" />
            </div>
          )}
        </div>

        {/* ALWAYS-PINNED BOTTOM COMPOSER (Strictly visible above the fold on 320px–1440px+) */}
        <div className="cv-studio-composer">
          {handoffNotice && (
            <div className="cv-handoff-banner" role="status">
              <span className="cv-inline-icon-label">
                <CareIcon name="check" size={13} />
                {hi ? "लक्षण जाँच से संदर्भ जोड़ा गया — भेजने से पहले समीक्षा करें।" : "Symptom context pre-filled from Symptom Check — review before sending."}
              </span>
              <button type="button" className="cv-toast-dismiss" onClick={() => setHandoffNotice(false)} aria-label={hi ? "बंद करें" : "Dismiss"}>
                <CareIcon name="x" size={13} />
              </button>
            </div>
          )}

          {/* Progressive disclosure: compact symptom modifier chips appear only during active intake */}
          {showModifierChips && (
            <div className="cv-quick-chips-bar cv-quick-chips-compact" aria-label={hi ? "त्वरित लक्षण संदर्भ" : "Quick clinical context chips"}>
              {(hi
                ? [
                    "अवधि: 2-3 दिन से",
                    "गंभीरता: मध्यम",
                    "तापमान: 100-101°F",
                    "सांस लेने में कठिनाई नहीं है",
                  ]
                : [
                    "Duration: 2–3 days",
                    "Severity: Moderate",
                    "Temperature: ~101°F",
                    "No chest pain or shortness of breath",
                  ]
              ).map((chip) => (
                <button
                  key={chip}
                  type="button"
                  className="cv-filter-chip"
                  onClick={() => applyQuickChip(chip)}
                >
                  + {chip}
                </button>
              ))}
            </div>
          )}

          <form className="chat-form cv-composer-form" onSubmit={sendMessage}>
            {transcriptNeedsConfirmation && (
              <div className="notice" role="status">
                {hi
                  ? "कृपया ट्रांसक्रिप्ट की समीक्षा करें और पुष्टि करें। आप इसे संपादित कर सकते हैं।"
                  : "Review and confirm the voice transcript. You can edit it before sending."}
                <button type="button" onClick={() => setTranscriptNeedsConfirmation(false)}>
                  {hi ? "ट्रांसक्रिप्ट की पुष्टि करें" : "Confirm transcript"}
                </button>
              </div>
            )}
            {speechConfigError && (
              <p className="cv-composer-hint">
                {hi
                  ? "वॉइस सेटिंग उपलब्ध नहीं हैं; आप लिखकर जारी रख सकते हैं।"
                  : "Voice settings are unavailable; you can continue by typing."}
              </p>
            )}
            <div className="cv-composer-box">
              <textarea
                aria-label={hi ? "संदेश" : "Message"}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={handleComposerKeyDown}
                placeholder={
                  hi
                    ? "लक्षण, डॉक्टर स्लॉट, क्लिनिक FAQ, रिफिल अनुरोध या स्टाफ सहायता लिखें…"
                    : "Ask about symptoms, live doctor slots, clinic FAQs, refill requests, or staff handoff…"
                }
                maxLength={4000}
                rows={2}
              />
              <div className="chat-actions cv-composer-actions">
                <div className="cv-composer-actions-left">
                  <button
                    className={`secondary cv-composer-btn ${listening ? "is-recording" : ""}`}
                    type="button"
                    onClick={
                      listening
                        ? () => {
                            if (mediaRecorderRef.current?.state === "recording") mediaRecorderRef.current.stop();
                            else recognitionRef.current?.stop();
                          }
                        : startListening
                    }
                    disabled={busy || transcriptionBusy}
                    aria-label={listening ? (hi ? "सुनना बंद करें" : "Stop listening") : (hi ? "बोलकर पूछें" : "Use voice")}
                  >
                    <CareIcon name={listening ? "stop" : "mic"} size={15} />
                    <span>{listening ? (hi ? "सुनना बंद" : "Stop listening") : (hi ? "बोलें" : "Use voice")}</span>
                  </button>
                  {speaking && (
                    <button className="secondary cv-composer-btn is-speaking" type="button" onClick={stopSpeaking}>
                      <CareIcon name="stop" size={14} />
                      <span>{hi ? "रोकें" : "Stop / Interrupt"}</span>
                    </button>
                  )}
                  <button
                    className="secondary cv-composer-btn cv-composer-staff-btn"
                    type="button"
                    onClick={() => openCallbackModal(messages.slice().reverse().find((m) => m.handoff_summary)?.handoff_summary || null)}
                  >
                    <CareIcon name="headset" size={15} />
                    <span>{hi ? "क्लिनिक स्टाफ" : "Clinic staff"}</span>
                  </button>
                </div>
                <button
                  className="primary cv-composer-send"
                  type="submit"
                  disabled={busy || transcriptionBusy || transcriptNeedsConfirmation || !draft.trim()}
                >
                  {busy ? <InlineSpinner /> : <CareIcon name="send" size={15} />}
                  <span>
                    {busy
                      ? (hi ? "भेज रहे हैं…" : "Sending…")
                      : (hi ? "भेजें" : "Send")}
                  </span>
                </button>
              </div>
            </div>
          </form>
        </div>
      </div>

      {/* COMPACT CONTROLS RAIL (280px on >= 1200px, collapsible panel on < 1200px) */}
      <aside
        id="cv-studio-controls-rail"
        className={`card cv-studio-rail ${controlsOpen ? "open" : ""}`}
        aria-label={hi ? "सहायक नियंत्रण व इतिहास" : "Assistant controls and history"}
      >
        <div className="cv-rail-head">
          <span className="eyebrow">{hi ? "सत्र नियंत्रण" : "SESSION CONTROLS"}</span>
          <button
            type="button"
            className="cv-icon-btn cv-rail-close-btn"
            onClick={() => setControlsOpen(false)}
            aria-label={hi ? "सेटिंग्स बंद करें" : "Close controls"}
          >
            <CareIcon name="x" size={15} />
          </button>
        </div>

        <div className="cv-rail-content">
          <div className="cv-rail-section cv-rail-controls-section">
            {aiHealth && (
              <div className="cv-ai-health-pill cv-rail-health" role="status">
                <span className={`cv-dot ${aiHealth.ai_provider?.live_reachable ? "ok" : "warn"}`} aria-hidden="true" />
                <span className="cv-rail-health-label">
                  {aiHealth.ai_provider?.live_reachable
                    ? `${aiHealth.ai_provider.provider} · ${aiHealth.ai_provider.model}`
                    : (hi ? "फ़ॉलबैक मोड तैयार" : "Offline / Fallback Ready")}
                </span>
                <span className="cv-rail-rag-count">RAG {aiHealth.rag_documents_count ?? 0}</span>
              </div>
            )}

            <div className="cv-rail-selectors">
              <label>
                <span>{hi ? "क्लिनिक संदर्भ" : "Clinic scope"}</span>
                <select value={selectedHospitalId} onChange={(e) => setSelectedHospitalId(e.target.value)}>
                  <option value="">{hi ? "सभी सत्यापित क्लिनिक" : "All verified clinics"}</option>
                  {hospitals.map((h) => (
                    <option key={h.id} value={h.id}>{h.name} ({h.city})</option>
                  ))}
                </select>
              </label>
              <label>
                <span>{hi ? "वॉइस भाषा" : "Voice language"}</span>
                <select value={voiceLang} onChange={(e) => setVoiceLang(e.target.value)}>
                  <option value="en">English (en-IN)</option>
                  <option value="hi">हिन्दी / Hinglish (hi-IN)</option>
                </select>
              </label>
            </div>
          </div>

          <div className="cv-rail-section cv-rail-history">
            <span className="eyebrow">{hi ? "इतिहास व सहमति" : "HISTORY & CONSENT"}</span>
            <label className="cv-consent-box">
              <input
                type="checkbox"
                checked={consentToStore}
                onChange={handleConsentChange}
                disabled={!token}
              />
              <span>
                {hi
                  ? "परामर्श इतिहास सहेजें (सहमति आवश्यक)"
                  : "Save consultation history (explicit consent)"}
              </span>
            </label>

            {consentToStore && token && (
              <div className="cv-rail-history-controls">
                <div className="cv-history-header-row">
                  <button
                    type="button"
                    className="cv-history-new-btn"
                    onClick={startNewConsultation}
                    title={hi ? "नया परामर्श सत्र शुरू करें" : "Start a new consultation"}
                  >
                    <CareIcon name="plus" size={14} />
                    <span>{hi ? "नया परामर्श" : "New consultation"}</span>
                  </button>
                  <button
                    type="button"
                    className="cv-history-clear-btn"
                    onClick={() => setClearHistoryOpen(true)}
                    disabled={!conversations.length || busy}
                    title={hi ? "सभी सहेजे गए सत्र मिटाएँ" : "Clear all saved consultations"}
                    aria-label={hi ? "इतिहास मिटाएँ" : "Clear consultation history"}
                  >
                    <CareIcon name="trash" size={13} />
                    <span>{hi ? "मिटाएँ" : "Clear"}</span>
                  </button>
                </div>

                {conversations.length > 0 ? (
                  <>
                    <div className="cv-history-subhead">
                      <span>{hi ? "हाल के परामर्श" : "Recent Consultations"}</span>
                      <span className="cv-history-count">{conversations.length}</span>
                    </div>
                    <ul
                      className="cv-history-list"
                      role="list"
                      aria-label={hi ? "हाल के परामर्श" : "Recent consultations"}
                    >
                      {conversations.map((c) => {
                        const isActive = activeConversationId === c.id;
                        const dateLabel = (() => {
                          try {
                            return new Date(c.updated_at).toLocaleDateString(hi ? "hi-IN" : "en-IN", {
                              day: "numeric",
                              month: "short",
                            });
                          } catch {
                            return "";
                          }
                        })();
                        return (
                          <li key={c.id} className="cv-history-list-item">
                            <button
                              type="button"
                              className={`cv-history-item ${isActive ? "active" : ""}`}
                              aria-current={isActive ? "true" : undefined}
                              title={c.title}
                              onClick={() => loadConversation(c.id)}
                              disabled={busy}
                            >
                              <span className="cv-history-item-title">{c.title}</span>
                              <span className="cv-history-item-meta">
                                {(c.urgency_level === "urgent" || c.urgency_level === "emergency") && (
                                  <i
                                    className={`cv-history-urgency-dot ${c.urgency_level}`}
                                    aria-hidden="true"
                                  />
                                )}
                                <span>{dateLabel}</span>
                              </span>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </>
                ) : (
                  <p className="cv-history-empty">
                    {hi
                      ? "कोई सहेजा गया परामर्श नहीं है। शुरू करने के लिए संदेश भेजें।"
                      : "No saved consultations yet. Send a message to begin."}
                  </p>
                )}
              </div>
            )}

            {!consentToStore && (
              <p className="cv-rail-note">
                <CareIcon name="lock" size={13} />
                <span>
                  {hi
                    ? "गोपनीयता मोड सक्रिय: यह बातचीत सर्वर पर सहेजी नहीं जाएगी।"
                    : "Privacy mode active: conversation is ephemeral and not saved on the server."}
                </span>
              </p>
            )}
          </div>

          <div className="cv-rail-footer">
            <div className="cv-rail-safety">
              <CareIcon name="shield" size={14} />
              <span>
                {hi
                  ? "व्यक्तिगत पहचान विवरण साझा न करें। आपात स्थिति में 112, 108 या टेली-मानस 14416 पर कॉल करें।"
                  : "Avoid sharing personal IDs. CareVoice never diagnoses or prescribes. Emergencies: 112, 108, or Tele-MANAS 14416."}
              </span>
            </div>
          </div>
        </div>
      </aside>

      <Modal
        isOpen={Boolean(slotToConfirm)}
        onClose={() => !bookingSlotKey && setSlotToConfirm(null)}
        title={hi ? "अपॉइंटमेंट बुक करें" : "Book a visit"}
        size="small"
        language={language}
        footer={
          slotToConfirm ? (
            <div className="cv-inline-actions" style={{ justifyContent: "flex-end", width: "100%" }}>
              <button
                type="button"
                className="cv-button cv-button-secondary"
                disabled={Boolean(bookingSlotKey)}
                onClick={() => setSlotToConfirm(null)}
              >
                {hi ? "रद्द करें" : "Cancel"}
              </button>
              <button
                type="button"
                className="cv-button cv-button-primary"
                disabled={Boolean(bookingSlotKey)}
                onClick={() => bookSlotDirectly(slotToConfirm)}
              >
                {bookingSlotKey && <InlineSpinner />}
                {hi ? "स्लॉट की पुष्टि करें" : "Confirm booking"}
              </button>
            </div>
          ) : null
        }
      >
        {slotToConfirm && (
          <div style={{ display: "grid", gap: "10px" }}>
            <div style={{ fontSize: "15px", fontWeight: 700, color: "var(--cv-text-primary)" }}>
              {displayDoctorName(slotToConfirm.doctor_name)}
            </div>
            <div className="cv-subtle" style={{ fontSize: "13px" }}>
              {slotToConfirm.specialty}
              {slotToConfirm.hospital_name ? ` · ${slotToConfirm.hospital_name}` : ""}
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "8px", alignItems: "center" }}>
              <span className="cv-hp-pill cv-hp-pill-bmi">{slotToConfirm.display_label}</span>
              <span className="cv-hp-pill cv-hp-pill-muted">
                {(slotToConfirm.consultation_type || "in_person").replace("_", " ")}
              </span>
              <span className="cv-hp-pill cv-hp-pill-muted">
                ₹{Math.round((slotToConfirm.fee_minor || 0) / 100)}
              </span>
            </div>
            <p className="cv-subtle" style={{ margin: 0, fontSize: "12px" }}>
              {hi
                ? "पुष्टि पर यह अपॉइंटमेंट तुरंत क्लिनिक API में बुक किया जाएगा (Idempotency सुरक्षित)।"
                : "No advance payment is required now; confirming books this live IST slot directly via the clinic API."}
            </p>
          </div>
        )}
      </Modal>

      <Modal
        isOpen={clearHistoryOpen}
        onClose={() => !clearingHistory && setClearHistoryOpen(false)}
        title={hi ? "परामर्श इतिहास मिटाएँ" : "Clear consultation history"}
        size="small"
        language={language}
        footer={
          <div className="cv-inline-actions" style={{ justifyContent: "flex-end", width: "100%" }}>
            <button
              type="button"
              className="cv-button cv-button-secondary"
              disabled={clearingHistory}
              onClick={() => setClearHistoryOpen(false)}
            >
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button
              type="button"
              className="cv-button cv-button-danger"
              disabled={clearingHistory}
              onClick={clearAllHistory}
            >
              {clearingHistory && <InlineSpinner />}
              {hi ? "हाँ, इतिहास मिटाएँ" : "Yes, clear history"}
            </button>
          </div>
        }
      >
        <p style={{ margin: 0, lineHeight: 1.6 }}>
          {hi
            ? "क्या आप निश्चित रूप से अपना संपूर्ण सहेजा गया परामर्श इतिहास स्थायी रूप से हटाना चाहते हैं?"
            : "Are you sure you want to permanently clear all saved consultations? This cannot be undone."}
        </p>
      </Modal>

      <Modal
        isOpen={callbackOpen}
        onClose={() => setCallbackOpen(false)}
        title={hi ? "क्लिनिक स्टाफ से कॉलबैक अनुरोध" : "Request Human Staff Callback"}
        language={language}
      >
        <form className="cv-form" onSubmit={submitCallbackRequest}>
          <p className="cv-subtle">
            {hi
              ? "गैर-निदानात्मक संदेश और संक्षिप्त सारांश क्लिनिक डेस्क को भेजा जाएगा। आपातकाल में 112 या 108 पर कॉल करें।"
              : "Send a sanitized handoff summary to a verified clinic desk so you never repeat yourself. For emergencies, call 112 or 108."}
          </p>
          <label>
            {hi ? "क्लिनिक / अस्पताल" : "Clinic / hospital"}
            <select
              value={callbackForm.hospital_id}
              onChange={(e) => setCallbackForm({ ...callbackForm, hospital_id: e.target.value })}
            >
              <option value="">{hi ? "कोई भी उपलब्ध टीम" : "Any available clinic desk"}</option>
              {callbackHospitals.map((h) => (
                <option key={h.id} value={h.id}>{h.name} ({h.city})</option>
              ))}
            </select>
          </label>
          <div className="cv-form-row">
            <label>
              {hi ? "कारण" : "Reason"}
              <select value={callbackForm.reason} onChange={(e) => setCallbackForm({ ...callbackForm, reason: e.target.value })}>
                <option value="human_requested">{hi ? "मानव सहायता चाहिए" : "Speak with a human"}</option>
                <option value="refill_request">{hi ? "दवा रिफिल समीक्षा अनुरोध" : "Medication refill request"}</option>
                <option value="post_visit_followup">{hi ? "फ़ॉलो-अप प्रश्न" : "Post-visit follow-up"}</option>
                <option value="low_confidence">{hi ? "AI उत्तर स्पष्ट नहीं था" : "AI reply unclear / low confidence"}</option>
                <option value="complex_query">{hi ? "जटिल प्रश्न" : "Complex clinic question"}</option>
                <option value="payment_help">{hi ? "भुगतान सहायता" : "Billing / payment help"}</option>
              </select>
            </label>
            <label>
              {hi ? "प्राथमिकता" : "Urgency"}
              <select value={callbackForm.urgency} onChange={(e) => setCallbackForm({ ...callbackForm, urgency: e.target.value })}>
                <option value="routine">{hi ? "सामान्य" : "Routine"}</option>
                <option value="urgent">{hi ? "तत्काल (गैर-आपातकाल)" : "Urgent (non-emergency)"}</option>
              </select>
            </label>
          </div>
          <label>
            {hi ? "संक्षिप्त विवरण *" : "Handoff summary *"}
            <textarea
              required
              minLength={5}
              maxLength={1000}
              rows={4}
              value={callbackForm.summary}
              onChange={(e) => setCallbackForm({ ...callbackForm, summary: e.target.value })}
              placeholder={hi ? "उदा. मुझे अपॉइंटमेंट समय व OPD शुल्क के बारे में जानकारी चाहिए।" : "e.g., Need help confirming OPD hours and booking a follow-up visit."}
            />
          </label>
          <div className="cv-inline-actions" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="cv-button cv-button-quiet" onClick={() => setCallbackOpen(false)}>
              {hi ? "रद्द करें" : "Cancel"}
            </button>
            <button type="submit" className="cv-button cv-button-primary" disabled={callbackBusy}>
              {callbackBusy && <InlineSpinner />}
              {hi ? "अनुरोध भेजें →" : "Send callback request →"}
            </button>
          </div>
        </form>
      </Modal>
    </section>
  );
}
