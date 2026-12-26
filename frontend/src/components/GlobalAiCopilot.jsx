import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../services/api";
import { cleanupMedicalTranscript } from "../services/medicalSttCleanup";
import { createTtsQueue } from "../services/ttsQueue";
import ModalPortal from "./ModalPortal";
import { InlineSpinner } from "./Loaders";

// Global role-aware non-mutating CareVoice AI Copilot drawer (FAB + Ctrl+K / Cmd+K).
// Mounted through ModalPortal so the entire viewport (including sidebar) is dimmed cleanly.
export default function GlobalAiCopilot({
  token,
  user,
  currentPage,
  language = "en",
  onNavigate,
}) {
  const hi = language === "hi";
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [listening, setListening] = useState(false);
  const [messages, setMessages] = useState([]);
  const [error, setError] = useState("");
  const inputRef = useRef(null);
  const recognitionRef = useRef(null);
  const ttsRef = useRef(null);

  useEffect(() => {
    ttsRef.current = createTtsQueue({
      lang: hi ? "hi-IN" : "en-IN",
      onStateChange: (active) => setSpeaking(active),
    });
    return () => {
      ttsRef.current?.cancelAll();
      recognitionRef.current?.stop?.();
    };
  }, []);

  useEffect(() => {
    ttsRef.current?.setLang(hi ? "hi-IN" : "en-IN");
  }, [hi]);

  useEffect(() => {
    function onKeyDown(event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setOpen((prev) => !prev);
      } else if (event.key === "Escape" && open) {
        setOpen(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  useEffect(() => {
    if (open) {
      window.setTimeout(() => inputRef.current?.focus?.({ preventScroll: true }), 60);
    } else {
      ttsRef.current?.cancelAll();
      recognitionRef.current?.stop?.();
      setListening(false);
    }
  }, [open]);

  function stopVoice() {
    ttsRef.current?.cancelAll();
    recognitionRef.current?.stop?.();
    setListening(false);
  }

  function startVoice() {
    stopVoice();
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      setError(hi ? "इस ब्राउज़र में वॉइस इनपुट समर्थित नहीं है।" : "Voice input is not supported in this browser.");
      return;
    }
    const rec = new SpeechRec();
    rec.lang = hi ? "hi-IN" : "en-IN";
    rec.interimResults = false;
    rec.onresult = (e) => {
      const cleaned = cleanupMedicalTranscript(e.results[0][0].transcript);
      setInput(cleaned);
    };
    rec.onerror = () => setListening(false);
    rec.onend = () => setListening(false);
    recognitionRef.current = rec;
    setListening(true);
    try {
      rec.start();
    } catch {
      setListening(false);
    }
  }

  async function askCopilot(event) {
    event?.preventDefault();
    const msg = input.trim();
    if (!msg || busy) return;
    stopVoice();
    setError("");
    setMessages((prev) => [...prev, { role: "user", content: msg }]);
    setInput("");
    setBusy(true);
    try {
      const res = await apiRequest("/assistant/copilot", token, {
        method: "POST",
        body: JSON.stringify({
          message: msg,
          current_page: currentPage,
          language: hi ? "hi" : "en",
        }),
      });
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: res.reply,
          urgency: res.urgency,
          engine_mode: res.engine_mode,
          actions: res.actions || [],
          helplines: res.helplines || [],
          disclaimer: res.disclaimer,
        },
      ]);
      if (res.reply) {
        ttsRef.current?.enqueue(res.reply);
      }
    } catch (err) {
      setError(err?.message || (hi ? "कोपायलट अनुरोध विफल रहा।" : "Copilot request failed."));
    } finally {
      setBusy(false);
    }
  }

  if (!token || !user) return null;

  return (
    <>
      <button
        type="button"
        className="cv-copilot-fab"
        onClick={() => setOpen(true)}
        aria-label={hi ? "CareVoice AI कोपायलट खोलें (Ctrl+K)" : "Open CareVoice AI Copilot (Ctrl+K)"}
        title={hi ? "AI कोपायलट (Ctrl+K)" : "CareVoice AI Copilot (Ctrl+K)"}
      >
        <span aria-hidden="true">✦</span>
        <span className="cv-copilot-fab-label">{hi ? "AI सहायक" : "AI Copilot"}</span>
      </button>

      {open && (
        <ModalPortal>
          <div
            className="cv-modal-backdrop cv-copilot-backdrop"
            role="presentation"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) setOpen(false);
            }}
          >
            <aside
              className="cv-copilot-drawer"
              role="dialog"
              aria-modal="true"
              aria-labelledby="cv-copilot-title"
            >
              <div className="cv-modal-header">
                <div>
                  <h2 id="cv-copilot-title" style={{ margin: 0, fontSize: "1.05rem" }}>
                    ✦ {hi ? "CareVoice AI कोपायलट" : "CareVoice AI Copilot"}
                  </h2>
                  <p className="cv-subtle" style={{ margin: "2px 0 0", fontSize: "0.78rem" }}>
                    {hi
                      ? `${user.role} · केवल सुरक्षित नेविगेशन (Ctrl+K)`
                      : `${user.role} · Read/navigate-only assistant (Ctrl+K)`}
                  </p>
                </div>
                <button
                  type="button"
                  className="cv-modal-close"
                  onClick={() => setOpen(false)}
                  aria-label={hi ? "बंद करें" : "Close"}
                >
                  ×
                </button>
              </div>

              <div className="cv-modal-body cv-copilot-body">
                {!messages.length && (
                  <div className="cv-copilot-empty">
                    <p>
                      {hi
                        ? "कहीं भी जाने, खोजने या नियम-आधारित मदद लेने के लिए पूछें। आपातकाल में 112/108 डायल करें।"
                        : "Ask to jump to a workspace, filter care, or check emergency guidance. Zero autonomous edits — every action needs your click."}
                    </p>
                    <div className="cv-copilot-suggestions">
                      {(hi
                        ? ["सत्यापित डॉक्टर खोजें", "मेरे स्वास्थ्य रिकॉर्ड खोलें", "बिल और रिफंड नीति"]
                        : ["Find a verified doctor", "Open my health records", "Explain billing & refunds"]
                      ).map((q) => (
                        <button key={q} type="button" className="cv-filter-chip" onClick={() => setInput(q)}>
                          {q}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {messages.map((m, idx) => (
                  <div key={idx} className={`cv-copilot-msg ${m.role} ${m.urgency === "emergency" ? "emergency" : ""}`}>
                    <div style={{ fontSize: "0.74rem", fontWeight: 700, opacity: 0.75, marginBottom: "4px" }}>
                      {m.role === "user" ? (hi ? "आप" : "You") : "CareVoice Copilot"}
                      {m.urgency === "emergency" ? " · 🚨 112/108" : ""}
                    </div>
                    <div style={{ fontSize: "0.88rem", lineHeight: 1.5 }}>{m.content}</div>
                    {m.helplines?.length > 0 && (
                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", marginTop: "8px" }}>
                        {m.helplines.map((num) => (
                          <a key={num} href={`tel:${String(num).replace(/\D/g, "")}`} className="cv-helpline-link">
                            ☎️ {num}
                          </a>
                        ))}
                      </div>
                    )}
                    {m.actions?.length > 0 && (
                      <div className="cv-copilot-actions">
                        {m.actions.map((act) => (
                          <button
                            key={`${act.target}-${act.label}`}
                            type="button"
                            className="cv-button cv-button-secondary"
                            style={{ fontSize: "0.8rem", minHeight: "36px" }}
                            onClick={() => {
                              setOpen(false);
                              onNavigate?.(act.target, act.filters || null);
                            }}
                          >
                            {act.label} →
                          </button>
                        ))}
                      </div>
                    )}
                    {m.disclaimer && (
                      <div className="cv-subtle" style={{ fontSize: "0.72rem", marginTop: "6px" }}>
                        {m.disclaimer}
                      </div>
                    )}
                  </div>
                ))}

                {error && <div className="cv-error" role="alert">{error}</div>}
              </div>

              <div className="cv-modal-footer" style={{ flexDirection: "column", alignItems: "stretch", gap: "8px" }}>
                {(speaking || listening) && (
                  <button type="button" className="cv-barge-in-btn" onClick={stopVoice}>
                    ⏹ {hi ? "रोकें (Barge-In)" : "Stop / Interrupt"}
                  </button>
                )}
                <form className="cv-copilot-form" onSubmit={askCopilot}>
                  <input
                    ref={inputRef}
                    type="text"
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    placeholder={hi ? "यहाँ पूछें…" : "Ask CareVoice Copilot…"}
                    maxLength={2000}
                    aria-label={hi ? "कोपायलट संदेश" : "Copilot message"}
                  />
                  <button
                    type="button"
                    className="cv-button cv-button-quiet"
                    onClick={listening ? stopVoice : startVoice}
                    aria-label={hi ? "बोलकर पूछें" : "Voice input"}
                  >
                    {listening ? "⏹" : "🎙"}
                  </button>
                  <button type="submit" className="cv-button cv-button-primary" disabled={busy || !input.trim()}>
                    {busy ? <InlineSpinner /> : "→"}
                  </button>
                </form>
              </div>
            </aside>
          </div>
        </ModalPortal>
      )}
    </>
  );
}
