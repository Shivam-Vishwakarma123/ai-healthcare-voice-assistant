import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../services/api";
import { safeHttpUrl } from "../services/roleAccess";
import { streamSsePost } from "../services/sseStream";
import { createTtsQueue, splitCompletedSentences } from "../services/ttsQueue";
import { cleanupMedicalTranscript } from "../services/medicalSttCleanup";
import { useToast } from "./ToastProvider";
import Modal from "./Modal";
import { InlineSpinner, ThinkingIndicator, TopProgressBar } from "./Loaders";

const WORKFLOW_LAUNCHERS = [
  {
    id: "symptom_intake_and_guidance",
    icon: "🩺",
    en: "Symptom Intake",
    hi: "लक्षण जानकारी",
    promptEn: "I have mild fever and headache since yesterday. What should I monitor?",
    promptHi: "मुझे कल से हल्का बुखार और सिर दर्द है। मुझे क्या ध्यान रखना चाहिए?",
  },
  {
    id: "appointment_scheduling_assist",
    icon: "📅",
    en: "Find Doctor & Book Slot",
    hi: "डॉक्टर व लाइव स्लॉट",
    promptEn: "Help me find a verified doctor and check open appointment slots.",
    promptHi: "मुझे एक सत्यापित डॉक्टर खोजने और खुले अपॉइंटमेंट स्लॉट देखने में मदद करें।",
  },
  {
    id: "clinic_faq_and_policy",
    icon: "🏥",
    en: "Clinic Timings & FAQs",
    hi: "क्लिनिक समय व FAQ",
    promptEn: "What are the OPD timings, departments, and cancellation refund policy?",
    promptHi: "OPD का समय, विभाग और रद्दीकरण रिफंड नीति क्या है?",
  },
  {
    id: "medication_refill_request",
    icon: "💊",
    en: "Refill Request Handoff",
    hi: "दवा रिफिल अनुरोध",
    promptEn: "I need to request a prescription refill review from my clinic.",
    promptHi: "मुझे अपने क्लिनिक से दवा रिफिल समीक्षा का अनुरोध भेजना है।",
  },
  {
    id: "post_visit_followup",
    icon: "🗂️",
    en: "Post-Visit Check",
    hi: "फ़ॉलो-अप जाँच",
    promptEn: "Show my upcoming appointments and finalized post-visit follow-up summary.",
    promptHi: "मेरे आगामी अपॉइंटमेंट और हस्ताक्षरित फ़ॉलो-अप रिकॉर्ड का सारांश दिखाएँ।",
  },
  {
    id: "human_escalation",
    icon: "👤",
    en: "Talk to Clinic Staff",
    hi: "क्लिनिक स्टाफ से बात",
    promptEn: "Please prepare a summary and connect me with human clinic staff.",
    promptHi: "कृपया सारांश तैयार करें और मुझे क्लिनिक स्टाफ से जोड़ें।",
  },
];

function displayDoctorName(name) {
  const clean = String(name || "").trim();
  if (!clean) return "Clinician";
  return /^dr\.?\s/i.test(clean) ? clean : `Dr. ${clean}`;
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

// Interactive multi-turn AI healthcare voice agent with live verified slot booking, clinic FAQs, refill routing, barge-in, and warm staff handoff.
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
  const [handoffNotice, setHandoffNotice] = useState(false);
  const [busy, setBusy] = useState(false);
  const [agentPhase, setAgentPhase] = useState("idle"); // idle | listening | safety_check | lookup | thinking | speaking
  const [savingReport, setSavingReport] = useState(false);
  const [bookingSlotKey, setBookingSlotKey] = useState(null);
  const [bookedSlotKeys, setBookedSlotKeys] = useState(() => new Set());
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

  // Multi-tenant clinic agent selection (public non-PII)
  const [hospitals, setHospitals] = useState([]);
  const [selectedHospitalId, setSelectedHospitalId] = useState("");
  const [clinicAgentConfig, setClinicAgentConfig] = useState(null);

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
  const streamAbortRef = useRef(null);
  const ttsQueueRef = useRef(null);
  const [autoSpeak, setAutoSpeak] = useState(false);

  useEffect(() => {
    ttsQueueRef.current = createTtsQueue({
      lang: voiceLang === "hi" ? "hi-IN" : "en-IN",
      onStateChange: (active) => {
        setSpeaking(active);
        if (active) setAgentPhase("speaking");
      },
    });
    return () => {
      ttsQueueRef.current?.cancelAll();
    };
  }, []);

  useEffect(() => {
    ttsQueueRef.current?.setLang(voiceLang === "hi" ? "hi-IN" : "en-IN");
  }, [voiceLang]);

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

  function stopSpeaking() {
    ttsQueueRef.current?.cancelAll();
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
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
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
    setBusy(false);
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
      streamAbortRef.current?.abort();
      ttsQueueRef.current?.cancelAll();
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
      toast(
        hi
          ? `${displayDoctorName(slot.doctor_name)} के साथ ${slot.display_label} बुक हो गया।`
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
    } catch (err) {
      setError(err.message || "Could not load consultation transcript.");
    } finally {
      setBusy(false);
    }
  }

  async function clearAllHistory() {
    if (!token) return;
    const confirmed = window.confirm(
      hi
        ? "क्या आप निश्चित रूप से अपना संपूर्ण बातचीत इतिहास हटाना चाहते हैं?"
        : "Are you sure you want to permanently clear all consultation history?"
    );
    if (!confirmed) return;
    setBusy(true);
    try {
      await apiRequest("/assistant/conversations", token, { method: "DELETE" });
      setConversations([]);
      setActiveConversationId(null);
      setMessages([]);
      toast(hi ? "बातचीत इतिहास हटा दिया गया है।" : "Consultation history cleared successfully.", "success");
    } catch (err) {
      setError(err.message || "Could not clear consultation history.");
    } finally {
      setBusy(false);
    }
  }

  function startNewConsultation() {
    stopSpeaking();
    setActiveConversationId(null);
    setSelectedIntentHint(null);
    setMessages([]);
    setDraft("");
  }

  async function dispatchPrompt(rawContent, intentHintOverride = null) {
    const content = (rawContent || "").trim();
    if (!content || busy || transcriptionBusy) return;
    stopSpeaking(); // Auto barge-in: stop TTS immediately when user sends a turn
    streamAbortRef.current?.abort();

    const controller = new AbortController();
    streamAbortRef.current = controller;

    const payloadBody = {
      messages: [...messages, { role: "user", content }].slice(-20).map(({ role, content: text }) => ({ role, content: text })),
      conversation_id: activeConversationId,
      consent_to_store: consentToStore,
      intent_hint: intentHintOverride || selectedIntentHint || null,
      hospital_id: selectedHospitalId ? Number(selectedHospitalId) : null,
      language: voiceLang,
      specialist_id: selectedSpecialistId || null,
      allow_offline_fallback: true,
    };

    const nextMessages = [...messages, { role: "user", content }];
    setMessages([...nextMessages, { role: "assistant", content: "", citations: [], urgency: "routine", streaming: true }]);
    setDraft("");
    setTranscriptNeedsConfirmation(false);
    setError("");
    setBusy(true);
    setAgentPhase("safety_check");
    window.clearTimeout(phaseTimerRef.current);
    phaseTimerRef.current = window.setTimeout(() => {
      setAgentPhase((cur) => (cur === "safety_check" ? "lookup" : cur));
    }, 350);

    let streamedText = "";
    let ttsRemainder = "";
    let receivedDone = false;
    const applyFinalAnswer = (result) => {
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
        content: result.reply || streamedText,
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
        ttft_ms: result.ttft_ms ?? null,
        offline_notice: result.offline_notice || null,
        specialist_id: result.specialist_id || null,
        specialist_title: result.specialist_title || null,
        specialist_helplines: result.specialist_helplines || [],
        specialist_disclaimer: result.specialist_disclaimer || null,
        streaming: false,
      };
      setMessages((current) => [...current.slice(0, -1), answer]);
    };

    try {
      await streamSsePost("/assistant/chat/stream", token, payloadBody, {
        signal: controller.signal,
        onEvent: ({ event: eventType, data }) => {
          if (eventType === "stage") {
            if (data?.stage === "emergency_bypass") {
              setAgentPhase("safety_check");
            } else if (data?.stage === "lookup" || data?.stage === "thinking") {
              setAgentPhase(data.stage);
            }
            return;
          }
          if (eventType === "token" && typeof data?.delta === "string") {
            streamedText += data.delta;
            setAgentPhase("thinking");
            setMessages((current) => {
              const last = current[current.length - 1];
              if (!last || last.role !== "assistant") return current;
              return [...current.slice(0, -1), { ...last, content: streamedText, streaming: true }];
            });
            if (autoSpeak && ttsQueueRef.current) {
              ttsQueueRef.current.setLang(voiceLang === "hi" ? "hi-IN" : "en-IN");
              const { sentences, remainder } = splitCompletedSentences(ttsRemainder + data.delta);
              ttsRemainder = remainder;
              sentences.forEach((s) => ttsQueueRef.current.enqueue(s));
            }
            return;
          }
          if (eventType === "actions" && data) {
            setMessages((current) => {
              const last = current[current.length - 1];
              if (!last || last.role !== "assistant") return current;
              return [...current.slice(0, -1), { ...last, ...data }];
            });
            return;
          }
          if (eventType === "done" && data) {
            receivedDone = true;
            if (autoSpeak && ttsRemainder.trim() && ttsQueueRef.current) {
              ttsQueueRef.current.setLang(voiceLang === "hi" ? "hi-IN" : "en-IN");
              ttsQueueRef.current.enqueue(ttsRemainder.trim());
              ttsRemainder = "";
            }
            applyFinalAnswer(data);
          }
        },
      });
      if (!receivedDone && !controller.signal.aborted) {
        if (streamedText) {
          applyFinalAnswer({ reply: streamedText });
        } else {
          const fallbackRes = await apiRequest("/assistant/chat", token, {
            method: "POST",
            body: JSON.stringify(payloadBody),
          });
          applyFinalAnswer(fallbackRes);
        }
      }
    } catch (requestError) {
      if (requestError?.name === "AbortError") {
        setMessages((current) => {
          const last = current[current.length - 1];
          if (last?.streaming && !last.content) return current.slice(0, -1);
          if (last?.streaming) return [...current.slice(0, -1), { ...last, streaming: false }];
          return current;
        });
        return;
      }
      // Graceful non-streaming fallback if stream failed before any tokens arrived
      if (!streamedText) {
        try {
          const fallbackRes = await apiRequest("/assistant/chat", token, {
            method: "POST",
            body: JSON.stringify(payloadBody),
          });
          applyFinalAnswer(fallbackRes);
          return;
        } catch (fallbackError) {
          setError(assistantErrorMessage(fallbackError.message, hi));
        }
      } else {
        setError(assistantErrorMessage(requestError.message, hi));
      }
      setMessages((current) => current.slice(0, -2));
      setDraft(content);
    } finally {
      window.clearTimeout(phaseTimerRef.current);
      if (streamAbortRef.current === controller) streamAbortRef.current = null;
      setBusy(false);
      if (!speaking) setAgentPhase("idle");
    }
  }

  function sendMessage(event) {
    event?.preventDefault();
    if (transcriptNeedsConfirmation) return;
    void dispatchPrompt(draft, selectedIntentHint);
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
      const cleaned = cleanupMedicalTranscript(event.results[0][0].transcript, { specialistId: selectedSpecialistId });
      setDraft(cleaned);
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
    const langTag = effectiveVoiceHi ? "hi-IN" : "en-IN";
    if (ttsQueueRef.current) {
      ttsQueueRef.current.cancelAll();
      ttsQueueRef.current.setLang(langTag);
      const { sentences, remainder } = splitCompletedSentences(content);
      const chunks = [...sentences, ...(remainder.trim() ? [remainder.trim()] : [])];
      (chunks.length ? chunks : [content]).forEach((chunk) => ttsQueueRef.current.enqueue(chunk));
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(content);
    utterance.lang = langTag;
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
    if (agentPhase === "speaking" || speaking) return hi ? "बोल रहा है… (रोकने हेतु टच करें)" : "Speaking… (tap Stop to interrupt)";
    return hi ? "तैयार · वॉइस या टेक्स्ट" : "Ready · Voice or text";
  })();

  const enabledWorkflows = clinicAgentConfig?.enabled_workflows || WORKFLOW_LAUNCHERS.map((w) => w.id);
  const visibleLaunchers = WORKFLOW_LAUNCHERS.filter((w) => enabledWorkflows.includes(w.id));
  const activeSpecialist = specialists.find((s) => s.id === selectedSpecialistId) || specialists[0] || null;

  return (
    <section className="voice-layout">
      <TopProgressBar active={busy || transcriptionBusy} label={phaseText} />
      <div className="card voice-card">
        <div className={`voice-orb-stage state-${orbState}`} style={{ "--mic-level": micLevel.toFixed(3) }} aria-hidden="true">
          <span className="voice-orb-ring voice-orb-ring-outer" />
          <span className="voice-orb-ring voice-orb-ring-mid" />
          <div className={`voice-orb state-${orbState}`}>
            <div className="voice-eq-bars">
              <span /><span /><span /><span /><span />
            </div>
          </div>
        </div>

        <div className={`voice-state-pill state-${orbState}`} aria-live="polite">
          <i aria-hidden="true" />
          {phaseText}
        </div>

        {(speaking || listening || busy) && (
          <button
            type="button"
            className="cv-barge-in-btn"
            onClick={interruptAll}
            aria-label={hi ? "बोलना या सुनना रोकें" : "Stop / interrupt agent"}
          >
            ⏹ {hi ? "रोकें (Barge-In)" : "Stop / Interrupt"}
          </button>
        )}

        <span className="eyebrow">{hi ? "AI हेल्थकेयर वॉइस एजेंट" : "HEALTHCARE VOICE AGENT"}</span>
        <h2>{hi ? "मैं आज आपकी क्या सहायता कर सकता हूँ?" : "What healthcare task can I help with?"}</h2>
        <p>
          {clinicAgentConfig
            ? (hi ? clinicAgentConfig.agent_greeting_hi : clinicAgentConfig.agent_greeting_en)
            : (hi
              ? "लक्षण जानकारी, लाइव डॉक्टर स्लॉट बुकिंग, क्लिनिक FAQ, दवा रिफिल अनुरोध और स्टाफ हैंडऑफ़ — हर संदेश की आपातकालीन जाँच पहले होती है।"
              : "Multi-turn intake, live verified doctor & IST slot lookup, clinic FAQs, refill-request routing, and warm staff handoff — with emergency screening first.")}
        </p>

        {/* Live AI engine status pill (honest runtime telemetry) */}
        {aiHealth && (
          <div className="cv-ai-health-pill" role="status">
            <span className={`cv-dot ${aiHealth.ai_provider?.live_reachable ? "ok" : "warn"}`} aria-hidden="true" />
            <span>
              {aiHealth.ai_provider?.live_reachable
                ? `${aiHealth.ai_provider.provider} · ${aiHealth.ai_provider.model}`
                : (hi ? "फ़ॉलबैक मोड तैयार (लाइव LLM अनुपलब्ध)" : "Offline / Fallback Ready (Live LLM unreachable)")}
            </span>
            <span>· RAG {aiHealth.rag_documents_count ?? 0} docs</span>
          </div>
        )}

        {/* Clinic selector & Voice Language selector */}
        <div className="cv-agent-selectors">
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

        {/* Conversation Consent & Privacy Controls */}
        <div className="cv-conversation-bar">
          <label className="cv-consent-box">
            <input
              type="checkbox"
              checked={autoSpeak}
              onChange={(e) => {
                setAutoSpeak(e.target.checked);
                if (!e.target.checked) stopSpeaking();
              }}
            />
            <span>
              {hi ? "स्ट्रीमिंग वॉइस उत्तर (TTS स्वतः बोलें)" : "Auto-speak streamed replies (sentence TTS)"}
            </span>
          </label>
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
            <div className="cv-conversation-actions">
              {conversations.length > 0 && (
                <select
                  className="cv-history-select"
                  value={activeConversationId || ""}
                  onChange={(e) => loadConversation(Number(e.target.value) || null)}
                >
                  <option value="">{hi ? "-- नया सत्र --" : "-- New consultation --"}</option>
                  {conversations.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.title} ({new Date(c.updated_at).toLocaleDateString()})
                    </option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="cv-clear-history-btn"
                onClick={startNewConsultation}
                title="Start a new chat session"
              >
                + {hi ? "नया" : "New"}
              </button>
              {conversations.length > 0 && (
                <button
                  type="button"
                  className="cv-clear-history-btn"
                  onClick={clearAllHistory}
                  title="Clear all saved consultations"
                >
                  🗑️ {hi ? "इतिहास मिटाएँ" : "Clear history"}
                </button>
              )}
            </div>
          )}
        </div>

        {!consentToStore && (
          <div className="disclaimer">
            🔒 {hi ? "गोपनीयता मोड सक्रिय: यह बातचीत CareVoice सर्वर पर सहेजी नहीं जाएगी।" : "Privacy mode active: Conversation is ephemeral and not stored on the server."}
          </div>
        )}

        <div className="disclaimer">
          {hi
            ? "नाम, फ़ोन नंबर, आधार या व्यक्तिगत पहचान विवरण साझा न करें। आपात स्थिति में 112 या 108 डायल करें।"
            : "Do not share personal identifying details. CareVoice never diagnoses or prescribes. For emergencies, call 112, 108, or Tele-MANAS 14416 immediately."}
        </div>
      </div>

      <section className="card chat-card" aria-label="CareVoice conversation">
        {/* Specialty Care Navigator Selector (single local model, non-diagnostic intake guides) */}
        {specialists.length > 0 && (
          <div className="cv-specialist-section" aria-label={hi ? "विशेषता देखभाल मार्गदर्शक" : "Specialty Care Navigators"}>
            <div className="cv-specialist-header">
              <strong>{hi ? "विशेषता देखभाल मार्गदर्शक" : "Specialty Care Navigators"}</strong>
              <span className="cv-specialist-badge">
                {hi ? "गैर-निदानात्मक गाइड · डॉक्टर नहीं" : "Non-diagnostic intake guide · Not a doctor"}
              </span>
            </div>
            <div className="cv-specialist-bar" role="tablist">
              {specialists.map((nav) => {
                const active = nav.id === selectedSpecialistId;
                return (
                  <button
                    key={nav.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    className={`cv-specialist-pill ${active ? "active" : ""}`}
                    onClick={() => {
                      setSelectedSpecialistId(nav.id);
                      setSelectedIntentHint(nav.id === "clinic_desk" ? "appointment_scheduling_assist" : null);
                    }}
                  >
                    <span aria-hidden="true">{nav.icon}</span>
                    <span>{hi ? nav.title_hi : nav.title_en}</span>
                    <small className="cv-specialist-count">{nav.verified_doctors_count}</small>
                  </button>
                );
              })}
            </div>
            {activeSpecialist && (
              <div className="cv-specialist-info">
                <div>
                  <div className="cv-specialist-desc">
                    {hi ? activeSpecialist.description_hi : activeSpecialist.description_en}
                    {" · "}
                    <strong>
                      {activeSpecialist.verified_doctors_count}{" "}
                      {hi ? "सत्यापित डॉक्टर उपलब्ध" : "verified CareVoice clinician(s)"}
                    </strong>
                  </div>
                  <div className="cv-specialist-helpline">
                    {activeSpecialist.id === "mental_wellness" ? (
                      <a href="tel:14416" className="cv-helpline-link">
                        ☎️ {hi ? "24×7 टेली-मानस 14416" : "24×7 Tele-MANAS 14416"}
                      </a>
                    ) : (
                      <span>{hi ? activeSpecialist.red_flags_hi : activeSpecialist.red_flags_en}</span>
                    )}
                  </div>
                </div>
                <div className="cv-specialist-prompts">
                  {(hi ? activeSpecialist.starter_prompts_hi : activeSpecialist.starter_prompts_en).map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      className="cv-filter-chip"
                      disabled={busy || transcriptionBusy}
                      onClick={() => dispatchPrompt(prompt, activeSpecialist.id === "clinic_desk" ? "appointment_scheduling_assist" : null)}
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* 6 Workflow Quick-Launchers */}
        <div className="cv-workflow-launchers" aria-label={hi ? "वॉइस वर्कफ़्लो शॉर्टकट" : "Voice agent workflows"}>
          {visibleLaunchers.map((wf) => (
            <button
              key={wf.id}
              type="button"
              className="cv-workflow-chip"
              disabled={busy || transcriptionBusy}
              onClick={() => launchWorkflow(wf)}
            >
              <span aria-hidden="true">{wf.icon}</span>
              <span>{hi ? wf.hi : wf.en}</span>
            </button>
          ))}
        </div>

        <div className="chat-messages" aria-live="polite">
          {!messages.length && (
            <p className="chat-empty">
              {hi
                ? "ऊपर कोई वर्कफ़्लो चुनें या लिखकर / बोलकर शुरू करें। लाइव डॉक्टर स्लॉट, क्लिनिक FAQ और रिफिल अनुरोध सीधे काम करते हैं।"
                : "Pick a workflow above, type, or speak to begin. Live IST doctor slots, clinic FAQs, refill-request routing, and warm staff handoffs work directly in chat."}
            </p>
          )}
          {messages.map((message, index) => (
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
                    <span
                      className={`cv-urgency-badge ${
                        message.urgency === "emergency"
                          ? "emergency"
                          : message.urgency === "urgent"
                          ? "urgent"
                          : "routine"
                      }`}
                    >
                      {message.urgency === "emergency" ? "🚨 Emergency" : message.urgency === "urgent" ? "⚠️ Urgent" : "ℹ️ Guidance"}
                    </span>
                  )}
                </div>
              </div>

              <p>{message.content}</p>

              {/* Real measured latency telemetry */}
              {message.role === "assistant" && (message.total_latency_ms !== null && message.total_latency_ms !== undefined) && (
                <div className="cv-latency-strip" aria-label={hi ? "मापी गई विलंबता" : "Measured turnaround latency"}>
                  {message.ttft_ms != null && <span>TTFT: {message.ttft_ms}ms</span>}
                  {message.triage_latency_ms != null && <span>{hi ? "ट्राइएज" : "Triage"}: {message.triage_latency_ms}ms</span>}
                  {message.llm_latency_ms != null && <span>LLM: {message.llm_latency_ms}ms</span>}
                  <span>{hi ? "कुल" : "Total"}: {message.total_latency_ms}ms</span>
                  {message.active_model && <span>{message.active_model}</span>}
                </div>
              )}

              {message.role === "assistant" && message.offline_notice && (
                <div className="cv-alert cv-alert-warning" style={{ margin: "8px 0", fontSize: "0.84rem" }}>
                  ℹ️ {message.offline_notice}
                </div>
              )}

              {message.role === "assistant" && message.conflicting_sources && (
                <div className="cv-alert cv-alert-warning" style={{ margin: "8px 0" }}>
                  <div style={{ fontWeight: "700" }}>⚠️ Conflicting Clinical Guidance Detected:</div>
                  <div style={{ fontSize: "0.88rem", marginTop: "2px" }}>
                    Retrieved public-health sources provide differing urgent-care recommendations. Consult a qualified clinician immediately, or call 112/108 if symptoms worsen.
                  </div>
                </div>
              )}

              {message.role === "assistant" && message.insufficient_reference_material && (
                <div className="cv-alert cv-alert-warning" style={{ margin: "8px 0", background: "var(--cv-surface-tint)", borderColor: "var(--cv-accent-soft)" }}>
                  <div style={{ fontWeight: "700" }}>ℹ️ Clinical Reference Gap:</div>
                  <div style={{ fontSize: "0.88rem", marginTop: "2px" }}>
                    No verified public-health source met the clinical evidence threshold for this query. Discuss personal symptoms with a qualified clinician.
                  </div>
                </div>
              )}

              {message.role === "assistant" && message.precautionary_escalation_note && (
                <div style={{ padding: "8px 12px", background: "var(--cv-surface-soft)", borderRadius: "6px", margin: "8px 0", fontSize: "0.85rem", borderLeft: "3px solid var(--cv-accent)" }}>
                  <strong>Precautionary Escalation:</strong> {message.precautionary_escalation_note}
                </div>
              )}

              {/* Live Open IST Slot Action Cards */}
              {message.role === "assistant" && message.suggested_slots?.length > 0 && (
                <div className="cv-action-section">
                  <div className="cv-action-title">📅 {hi ? "लाइव उपलब्ध IST स्लॉट (30-मिनट)" : "Live Open IST Slots (30-min)"}</div>
                  <div className="cv-slot-grid">
                    {message.suggested_slots.map((slot) => {
                      const slotKey = `${slot.doctor_id}-${slot.scheduled_for}`;
                      const isBooked = bookedSlotKeys.has(slotKey);
                      const isBooking = bookingSlotKey === slotKey;
                      return (
                        <div key={slotKey} className="cv-slot-card">
                          <div>
                            <strong>{displayDoctorName(slot.doctor_name)}</strong>
                            <small>{slot.specialty} · {slot.consultation_type.replace("_", " ")} · ₹{Math.round((slot.fee_minor || 0) / 100)}</small>
                            <small className="cv-slot-time">{slot.display_label}{slot.hospital_name ? ` · ${slot.hospital_name}` : ""}</small>
                          </div>
                          <button
                            type="button"
                            className="cv-doctor-book-btn"
                            disabled={isBooked || isBooking}
                            onClick={() => bookSlotDirectly(slot)}
                          >
                            {isBooking && <InlineSpinner />}
                            {isBooked ? (hi ? "✓ बुक हुआ" : "✓ Booked") : (hi ? "1-क्लिक बुक" : "Book Slot")}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Live Clinic FAQ Cards */}
              {message.role === "assistant" && message.clinic_faqs?.length > 0 && (
                <div className="cv-action-section">
                  <div className="cv-action-title">🏥 {hi ? "सत्यापित क्लिनिक जानकारी व नीतियाँ" : "Verified Clinic FAQs & Policies"}</div>
                  <div className="cv-faq-card-list">
                    {message.clinic_faqs.map((faq) => (
                      <div key={faq.id} className="cv-faq-mini-card">
                        <div className="cv-faq-mini-head">
                          <span className="cv-faq-cat">{faq.category}</span>
                          <strong>{faq.hospital_name}</strong>
                        </div>
                        <div style={{ fontWeight: 600, fontSize: "0.86rem", marginTop: "4px" }}>{faq.question}</div>
                        <div style={{ fontSize: "0.84rem", marginTop: "2px", color: "var(--cv-text-secondary)" }}>{faq.answer}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Safe Medication Refill Request Routing Card */}
              {message.role === "assistant" && message.refill_request && (
                <div className="cv-action-section cv-refill-card">
                  <div className="cv-action-title">💊 {hi ? "सुरक्षित रिफिल समीक्षा अनुरोध" : "Safe Medication Refill Request"}</div>
                  <p style={{ margin: "4px 0 8px", fontSize: "0.84rem" }}>{message.refill_request.safety_notice}</p>
                  {message.refill_request.last_prescription_ref && (
                    <div className="cv-subtle" style={{ marginBottom: "8px" }}>
                      {hi ? "अंतिम हस्ताक्षरित Rx संदर्भ:" : "Latest finalized Rx reference:"} <strong>{message.refill_request.last_prescription_ref}</strong>
                    </div>
                  )}
                  <div className="cv-inline-actions">
                    <button
                      type="button"
                      className="cv-doctor-book-btn"
                      disabled={sentHandoffKeys.has(`refill-${index}`) || sendingHandoffKey === `refill-${index}`}
                      onClick={() => sendStructuredEscalation(message.refill_request, `refill-${index}`)}
                    >
                      {sendingHandoffKey === `refill-${index}` && <InlineSpinner />}
                      {sentHandoffKeys.has(`refill-${index}`)
                        ? (hi ? "✓ क्लिनिक को भेजा गया" : "✓ Routed to Clinic")
                        : (hi ? "क्लिनिक को रिफिल अनुरोध भेजें →" : "Route Refill Request to Clinic →")}
                    </button>
                  </div>
                </div>
              )}

              {/* Post-Visit Follow-Up Items */}
              {message.role === "assistant" && message.followup_items?.length > 0 && (
                <div className="cv-action-section">
                  <div className="cv-action-title">🗂️ {hi ? "आपके अपॉइंटमेंट व हस्ताक्षरित रिकॉर्ड" : "Your Appointments & Finalized Records"}</div>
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
                  <div className="cv-action-title">🤝 {message.handoff_summary.label}</div>
                  <p style={{ margin: "4px 0 8px", fontSize: "0.82rem", color: "var(--cv-text-secondary)" }}>
                    {message.handoff_summary.summary}
                  </p>
                  <div className="cv-inline-actions">
                    <button
                      type="button"
                      className="cv-doctor-book-btn"
                      disabled={sentHandoffKeys.has(`handoff-${index}`) || sendingHandoffKey === `handoff-${index}`}
                      onClick={() => sendStructuredEscalation(message.handoff_summary, `handoff-${index}`)}
                    >
                      {sendingHandoffKey === `handoff-${index}` && <InlineSpinner />}
                      {sentHandoffKeys.has(`handoff-${index}`)
                        ? (hi ? "✓ स्टाफ को भेजा गया" : "✓ Sent to Clinic Desk")
                        : (hi ? "सारांश सहित एस्केलेट करें →" : "Escalate with Summary →")}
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
                  <summary style={{ cursor: "pointer", fontWeight: "600", color: "var(--cv-accent-text)", marginBottom: "0.5rem", display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "8px" }}>
                    <span>📚 {hi ? "सत्यापित स्रोत साक्ष्य व अनिश्चितता" : "Clinical Evidence & Uncertainty"} ({message.citations.length})</span>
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
                    <span>🩺</span>
                    <span>{hi ? "सुझाए गए सत्यापित चिकित्सक:" : "Recommended Verified Clinicians:"}</span>
                  </div>
                  <div className="cv-doctor-grid">
                    {message.recommended_doctors.map((doc) => (
                      <div key={doc.doctor_id} className="cv-doctor-card">
                        <div className="cv-doctor-card-header">
                          <h4 className="cv-doctor-card-name">{displayDoctorName(doc.doctor_name)}</h4>
                          <div className="cv-doctor-card-specialty">{doc.specialty}</div>
                          {doc.hospital_name && (
                            <div className="cv-doctor-card-hospital">🏥 {doc.hospital_name}</div>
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
                  <button className="text-button" type="button" onClick={() => (speaking ? stopSpeaking() : speak(message.content))}>
                    {speaking ? (hi ? "⏹ सुनना रोकें" : "⏹ Stop audio") : (hi ? "🔊 ज़ोर से सुनें" : "🔊 Read aloud")}
                  </button>
                  <button className="text-button cv-copy-btn" type="button" onClick={() => copyReply(message.content, index)}>
                    {copiedIndex === index ? (hi ? "✓ कॉपी हुआ" : "✓ Copied") : (hi ? "📋 कॉपी" : "📋 Copy")}
                  </button>
                  {message.handoff_summary && message.intent === "symptom_intake_and_guidance" && (
                    <button
                      type="button"
                      className="text-button"
                      onClick={() => openCallbackModal(message.handoff_summary)}
                    >
                      👤 {hi ? "सारांश सहित स्टाफ से बात" : "Escalate with summary"}
                    </button>
                  )}
                  {token && index === messages.length - 1 && (
                    <button
                      className="cv-button cv-button-quiet"
                      type="button"
                      disabled={savingReport}
                      onClick={saveAssessmentReport}
                    >
                      {savingReport && <InlineSpinner />}
                      📄 {hi ? "स्वास्थ्य रिकॉर्ड में रिपोर्ट सहेजें" : "Save Assessment Report to Health Records"}
                    </button>
                  )}
                </div>
              )}
            </article>
          ))}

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

        {handoffNotice && (
          <div className="cv-handoff-banner" role="status">
            <span>
              ✓ {hi ? "लक्षण जाँच से संदर्भ जोड़ा गया — भेजने से पहले समीक्षा करें।" : "Symptom context pre-filled from Symptom Check — review before sending."}
            </span>
            <button type="button" className="cv-toast-dismiss" onClick={() => setHandoffNotice(false)} aria-label={hi ? "बंद करें" : "Dismiss"}>✕</button>
          </div>
        )}

        <div className="cv-quick-chips-bar" aria-label={hi ? "त्वरित लक्षण संदर्भ" : "Quick clinical context chips"}>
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

        <form className="chat-form" onSubmit={sendMessage}>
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
            <p className="chat-empty">
              {hi
                ? "वॉइस सेटिंग उपलब्ध नहीं हैं; आप लिखकर जारी रख सकते हैं।"
                : "Voice settings are unavailable; you can continue by typing."}
            </p>
          )}
          <textarea
            aria-label={hi ? "संदेश" : "Message"}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder={
              hi
                ? "लक्षण, डॉक्टर स्लॉट, क्लिनिक FAQ, रिफिल अनुरोध या स्टाफ सहायता लिखें…"
                : "Ask about symptoms, live doctor slots, clinic FAQs, refill requests, or staff handoff…"
            }
            maxLength={4000}
            rows={2}
          />
          <div className="chat-actions">
            <button
              className="secondary"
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
            >
              {listening
                ? (hi ? "⏹ सुनना बंद करें" : "⏹ Stop listening")
                : (hi ? "🎙 बोलकर पूछें" : "🎙 Use voice")}
            </button>
            {speaking && (
              <button className="secondary" type="button" onClick={stopSpeaking}>
                ⏹ {hi ? "रोकें" : "Stop speaking"}
              </button>
            )}
            <button
              className="secondary"
              type="button"
              onClick={() => openCallbackModal(messages.slice().reverse().find((m) => m.handoff_summary)?.handoff_summary || null)}
            >
              {hi ? "👤 क्लिनिक स्टाफ" : "👤 Request human callback"}
            </button>
            <button
              className="primary"
              type="submit"
              disabled={busy || transcriptionBusy || transcriptNeedsConfirmation || !draft.trim()}
            >
              {busy && <InlineSpinner />}
              {busy
                ? (hi ? "भेज रहे हैं…" : "Sending…")
                : (hi ? "संदेश भेजें →" : "Send message →")}
            </button>
          </div>
        </form>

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
    </section>
  );
}
