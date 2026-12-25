import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../services/api";
import { safeHttpUrl } from "../services/roleAccess";
import { useToast } from "./ToastProvider";
import Modal from "./Modal";
import { InlineSpinner, ThinkingIndicator, TopProgressBar } from "./Loaders";

function assistantErrorMessage(message, hindi) {
  const detail = String(message || "");
  if (/ollama|model.{0,80}(not downloaded|not found)|not downloaded.{0,80}model/i.test(detail)) {
    return hindi
      ? "AI सेवा अभी उपलब्ध नहीं है। सुरक्षा जाँच का परिणाम उपलब्ध है; कृपया बाद में फिर प्रयास करें।"
      : "The AI service is temporarily unavailable. Your safety-check result remains available; please try again later.";
  }
  return detail || (hindi ? "संदेश भेजा नहीं जा सका। कृपया फिर प्रयास करें।" : "Your message could not be sent. Please try again.");
}

// Interactive AI voice and text health assistant providing clinical triage, RAG evidence citations, and doctor discovery.
export default function VoiceAssistant({ token, language = "en", onNavigate, onBookDoctor, initialPrompt = "", onInitialPromptConsumed }) {
  const toast = useToast();
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [handoffNotice, setHandoffNotice] = useState(false);
  const [busy, setBusy] = useState(false);
  const [savingReport, setSavingReport] = useState(false);
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [copiedIndex, setCopiedIndex] = useState(null);
  const [transcriptionBusy, setTranscriptionBusy] = useState(false);
  const [speechConfig, setSpeechConfig] = useState(null);
  const [speechConfigError, setSpeechConfigError] = useState("");
  const [transcriptNeedsConfirmation, setTranscriptNeedsConfirmation] = useState(false);
  const [error, setError] = useState("");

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
  const [callbackForm, setCallbackForm] = useState({ hospital_id: "", reason: "human_requested", urgency: "routine", summary: "" });
  const [callbackBusy, setCallbackBusy] = useState(false);

  const recognitionRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const recordedChunksRef = useRef([]);
  const recordingTimeoutRef = useRef(null);
  const audioCtxRef = useRef(null);
  const analyserFrameRef = useRef(null);
  const chatEndRef = useRef(null);
  const hi = language === "hi";
  const orbState = busy || transcriptionBusy ? "thinking" : listening ? "listening" : speaking ? "speaking" : "idle";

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
      // Graceful CSS fallback if Web Audio is unavailable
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
    };
  }, [token]);

  // Load conversation history if user has consented
  useEffect(() => {
    if (!token || !consentToStore) {
      setConversations([]);
      return;
    }
    let active = true;
    apiRequest("/assistant/conversations", token)
      .then((data) => {
        if (active && Array.isArray(data)) {
          setConversations(data);
        }
      })
      .catch(() => {
        // Silently tolerate if conversations route is unavailable
      });
    return () => {
      active = false;
    };
  }, [token, consentToStore]);

  // Updates user consent for conversation transcript persistence under DPDP Act 2023.
  async function handleConsentChange(e) {
    const nextConsent = e.target.checked;
    setConsentToStore(nextConsent);
    try {
      localStorage.setItem("carevoice_history_consent", nextConsent ? "true" : "false");
    } catch {
      // ignore localStorage quota errors
    }
    if (!nextConsent) {
      setActiveConversationId(null);
    }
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

  async function openCallbackModal() {
    setCallbackOpen(true);
    try {
      const hospPage = await apiRequest("/providers/hospitals?limit=50&offset=0", "");
      const items = Array.isArray(hospPage?.items) ? hospPage.items : [];
      setCallbackHospitals(items);
      if (items[0]?.id && !callbackForm.hospital_id) {
        setCallbackForm((prev) => ({ ...prev, hospital_id: String(items[0].id) }));
      }
    } catch {
      setCallbackHospitals([]);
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

  // Fetches a prior consultation session transcript with clinical citations and urgency classification.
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
        urgency: m.metadata_json?.urgency || "routine",
      }));
      setMessages(loadedMessages);
    } catch (err) {
      setError(err.message || "Could not load consultation transcript.");
    } finally {
      setBusy(false);
    }
  }

  // Permanently clears all saved user consultation history from client state and backend database.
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

  // Resets active conversation thread to start a clean triage and medical information consultation.
  function startNewConsultation() {
    setActiveConversationId(null);
    setMessages([]);
    setDraft("");
  }

  // Dispatches user prompt to AI assistant with triage classification, RAG retrieval, and recommendation extraction.
  async function sendMessage(event) {
    event?.preventDefault();
    const content = draft.trim();
    if (!content || busy || transcriptionBusy || transcriptNeedsConfirmation) return;

    const nextMessages = [...messages, { role: "user", content }];
    setMessages(nextMessages);
    setDraft("");
    setError("");
    setBusy(true);

    try {
      const result = await apiRequest("/assistant/chat", token, {
        method: "POST",
        body: JSON.stringify({
          messages: nextMessages.slice(-20),
          conversation_id: activeConversationId,
          consent_to_store: consentToStore,
        }),
      });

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
        conflicting_sources: result.conflicting_sources || result.source_conflict || false,
        insufficient_reference_material: result.insufficient_reference_material || false,
        precautionary_escalation_note: result.precautionary_escalation_note || null,
        retrieval_confidence: result.retrieval_confidence ?? null,
      };
      setMessages((current) => [...current, answer]);
      if (result.conversation_id && !activeConversationId) {
        setActiveConversationId(result.conversation_id);
      }
    } catch (requestError) {
      setError(assistantErrorMessage(requestError.message, hi));
      setMessages((current) => current.slice(0, -1));
      setDraft(content);
    } finally {
      setBusy(false);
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

  // Initiates microphone capture routing to browser Web Speech API or server-side Whisper transcription.
  function startListening() {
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
    recognition.lang = hi ? "hi-IN" : "en-IN";
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      setDraft(event.results[0][0].transcript);
      setTranscriptNeedsConfirmation(true);
    };
    recognition.onerror = (event) =>
      setError(`Microphone could not transcribe speech (${event.error}). Check browser microphone permission.`);
    recognition.onend = () => setListening(false);
    recognitionRef.current = recognition;
    setListening(true);
    try {
      recognition.start();
    } catch {
      setListening(false);
      setError("Could not start voice capture. Check microphone permission and try again.");
    }
  }

  // Records audio chunks via MediaRecorder API for upstream backend speech-to-text transcription.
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
      };
      recorder.onstop = () => {
        window.clearTimeout(recordingTimeoutRef.current);
        stopMediaStream();
        setListening(false);
        void transcribeRecording(recorder.mimeType || "audio/webm");
      };
      recorder.start();
      setListening(true);
      recordingTimeoutRef.current = window.setTimeout(() => {
        if (recorder.state === "recording") recorder.stop();
      }, 60_000);
    } catch {
      stream?.getTracks().forEach((track) => track.stop());
      setListening(false);
      setError(hi ? "माइक्रोफ़ोन शुरू नहीं हो सका। अनुमति जाँचें या लिखें।" : "Could not start the microphone. Check permission or type your message.");
    }
  }

  // Releases hardware microphone media stream tracks when voice capture terminates.
  function stopMediaStream() {
    stopMicVisualizer();
    mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
    mediaStreamRef.current = null;
  }

  // Sends audio binary payload to backend speech-to-text endpoint for clinical transcription.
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
    setError("");
    try {
      const extension = mimeType.includes("ogg") ? "ogg" : mimeType.includes("mp4") ? "mp4" : "webm";
      const form = new FormData();
      form.append("file", audio, `voice.${extension}`);
      form.append("language", hi ? "hi" : "en");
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
    }
  }

  // Synthesizes voice assistant text responses into spoken audio using browser SpeechSynthesis API.
  function speak(content) {
    if (!("speechSynthesis" in window)) {
      setError("Speech playback is not supported in this browser.");
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(content);
    utterance.lang = hi ? "hi-IN" : "en-IN";
    utterance.onstart = () => setSpeaking(true);
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    setSpeaking(true);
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

  return (
    <section className="voice-layout">
      <TopProgressBar active={busy || transcriptionBusy} label={hi ? "सहायक प्रक्रिया चल रही है…" : "Assistant working…"} />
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
          {orbState === "listening"
            ? (hi ? "सुन रहा है…" : "Listening…")
            : orbState === "thinking"
            ? (hi ? "सत्यापित स्रोत देख रहा है…" : "Thinking & checking safety…")
            : orbState === "speaking"
            ? (hi ? "बोल रहा है…" : "Speaking…")
            : (hi ? "तैयार · वॉइस या टेक्स्ट" : "Ready · Voice or text")}
        </div>
        <span className="eyebrow">{hi ? "AI वॉइस सहायक" : "AI VOICE ASSISTANT"}</span>
        <h2>{hi ? "आपको किस बारे में मदद चाहिए?" : "What would you like help with?"}</h2>
        <p>
          {hi
            ? "सामान्य स्वास्थ्य जानकारी पूछें या पोर्टल में मदद लें। आपातकालीन लक्षणों की जाँच स्वचालित रूप से पहले होती है।"
            : "Ask general health-information questions or get help navigating the care directory. Deterministic emergency triage pre-screens every inquiry."}
        </p>

        {/* Conversation Consent & Privacy Controls */}
        <div className="cv-conversation-bar">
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
            ? "नाम, व्यक्तिगत संपर्क विवरण या पहचान योग्य स्वास्थ्य जानकारी साझा न करें। आपात स्थिति में 112 या 108 डायल करें।"
            : "Do not share personal identifying details. For acute red-flag symptoms, contact emergency services (112, 108, or Tele-MANAS 14416) immediately."}
        </div>
      </div>

      <section className="card chat-card" aria-label="CareVoice conversation">
        <div className="chat-messages" aria-live="polite">
          {!messages.length && (
            <p className="chat-empty">
              {hi
                ? "आपकी बातचीत यहाँ दिखाई देगी। लिखकर या बोलकर शुरू करें।"
                : "Your conversation will appear here. Start by typing or using voice input."}
            </p>
          )}
          {messages.map((message, index) => (
            <article className={`chat-message cv-msg-enter ${message.role}`} style={{ animationDelay: `${Math.min(index, 4) * 35}ms` }} key={`${index}-${message.role}`}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
                <b>{message.role === "user" ? (hi ? "आप" : "You") : "CareVoice"}</b>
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

              <p>{message.content}</p>

              {/* Module 4: Conflicting Clinical Guidance Alert */}
              {message.role === "assistant" && message.conflicting_sources && (
                <div className="cv-alert cv-alert-warning" style={{ margin: "8px 0" }}>
                  <div style={{ fontWeight: "700" }}>⚠️ Conflicting Clinical Guidance Detected:</div>
                  <div style={{ fontSize: "0.88rem", marginTop: "2px" }}>
                    Retrieved public-health sources provide differing urgent-care or triage recommendations. CareVoice does not select or synthesize conflicting guidance. Please consult a qualified clinician immediately, or call 112/108 if symptoms worsen.
                  </div>
                </div>
              )}

              {/* Module 4: Insufficient Reference Material Notice */}
              {message.role === "assistant" && message.insufficient_reference_material && (
                <div className="cv-alert cv-alert-warning" style={{ margin: "8px 0", background: "var(--cv-surface-tint)", borderColor: "var(--cv-accent-soft)" }}>
                  <div style={{ fontWeight: "700" }}>ℹ️ Clinical Reference Gap (Threshold &lt; 0.45):</div>
                  <div style={{ fontSize: "0.88rem", marginTop: "2px" }}>
                    No verified public-health source reached the required clinical evidence threshold for this query. This response is limited to general educational orientation, not clinical guidance.
                  </div>
                </div>
              )}

              {/* Module 4: Precautionary Escalation Note */}
              {message.role === "assistant" && message.precautionary_escalation_note && (
                <div style={{ padding: "8px 12px", background: "var(--cv-surface-soft)", borderRadius: "6px", margin: "8px 0", fontSize: "0.85rem", borderLeft: "3px solid var(--cv-accent)" }}>
                  <strong>Precautionary Escalation:</strong> {message.precautionary_escalation_note}
                </div>
              )}

              {/* Expandable Clinical Evidence & Uncertainty Panel */}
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

              {/* Doctor recommendation cards */}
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
                          <h4 className="cv-doctor-card-name">Dr. {doc.doctor_name}</h4>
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
                          <span className="cv-doctor-card-fee">
                            ₹{Math.round(doc.fee_minor / 100)}
                          </span>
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
                  <button className="text-button" type="button" onClick={() => speak(message.content)}>
                    🔊 {hi ? "ज़ोर से सुनें" : "Read aloud"}
                  </button>
                  <button className="text-button cv-copy-btn" type="button" onClick={() => copyReply(message.content, index)}>
                    {copiedIndex === index ? (hi ? "✓ कॉपी हुआ" : "✓ Copied") : (hi ? "📋 कॉपी" : "📋 Copy")}
                  </button>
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
              stage={hi ? "लक्षणों की जाँच और क्लिनिकल संदर्भ देखा जा रहा है…" : "Screening symptoms & checking clinical references…"}
              subtext={hi ? "आपातकालीन नियम व सत्यापित स्वास्थ्य स्रोत" : "Safety triage & verified public-health sources"}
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
                "लक्षण की गंभीरता: मध्यम",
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
            placeholder={hi ? "सामान्य स्वास्थ्य प्रश्न लिखें…" : "Type a health or portal navigation question…"}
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
                ? hi
                  ? "सुनना बंद करें"
                  : "Stop listening"
                : hi
                ? "🎙 बोलकर पूछें"
                : "🎙 Use voice"}
            </button>
            <button
              className="secondary"
              type="button"
              onClick={openCallbackModal}
            >
              {hi ? "👤 क्लिनिक स्टाफ से बात करें" : "👤 Request human callback"}
            </button>
            <button
              className="primary"
              type="submit"
              disabled={busy || transcriptionBusy || transcriptNeedsConfirmation || !draft.trim()}
            >
              {busy && <InlineSpinner />}
              {busy
                ? hi
                  ? "भेज रहे हैं…"
                  : "Sending…"
                : hi
                ? "संदेश भेजें →"
                : "Send message →"}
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
                ? "यदि AI मदद नहीं कर सकता या आप किसी व्यक्ति से बात करना चाहते हैं, तो संक्षिप्त गैर-निदानात्मक संदेश भेजें। आपातकाल में 112 या 108 पर कॉल करें।"
                : "Send a brief non-diagnostic request to a verified clinic desk. For emergencies, call 112 or 108 immediately."}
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
              {hi ? "संक्षिप्त विवरण *" : "How can our team help? *"}
              <textarea
                required
                minLength={5}
                maxLength={1000}
                rows={3}
                value={callbackForm.summary}
                onChange={(e) => setCallbackForm({ ...callbackForm, summary: e.target.value })}
                placeholder={hi ? "उदा. मुझे अपॉइंटमेंट समय व OPD शुल्क के बारे में जानकारी चाहिए।" : "e.g., I need help confirming OPD hours and booking a follow-up visit."}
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
