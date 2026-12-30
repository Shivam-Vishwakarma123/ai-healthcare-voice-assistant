/**
 * Sentence-level Web Speech API TTS queue with instant barge-in cancellation.
 * Lets CareVoice speak streaming SSE chunks sentence-by-sentence instead of waiting for full turn generation.
 */

const SENTENCE_BOUNDARY_RE = /(?<=[.!?।])\s+/;

export function createTtsQueue({ lang = "en-IN", rate = 1.02, onSpeakingChange } = {}) {
  let buffer = "";
  let queue = [];
  let speaking = false;
  let cancelled = false;

  const canSpeak = () => typeof window !== "undefined" && "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";

  function notify(state) {
    if (speaking !== state) {
      speaking = state;
      if (typeof onSpeakingChange === "function") onSpeakingChange(state);
    }
  }

  function pump() {
    if (cancelled || !canSpeak() || window.speechSynthesis.speaking) return;
    const next = queue.shift();
    if (!next) {
      notify(false);
      return;
    }
    const clean = next.replace(/[*_`#>]/g, "").trim();
    if (!clean) {
      pump();
      return;
    }
    const utter = new SpeechSynthesisUtterance(clean);
    utter.lang = lang;
    utter.rate = rate;
    utter.onend = () => {
      if (!cancelled) pump();
    };
    utter.onerror = () => {
      if (!cancelled) pump();
    };
    notify(true);
    try {
      window.speechSynthesis.speak(utter);
    } catch {
      notify(false);
    }
  }

  return {
    push(delta) {
      if (cancelled || !canSpeak() || !delta) return;
      buffer += delta;
      const parts = buffer.split(SENTENCE_BOUNDARY_RE);
      if (parts.length > 1) {
        const complete = parts.slice(0, -1);
        buffer = parts[parts.length - 1];
        queue.push(...complete);
        pump();
      }
    },
    flush() {
      if (cancelled || !canSpeak()) return;
      const tail = buffer.trim();
      buffer = "";
      if (tail) {
        queue.push(tail);
        pump();
      }
    },
    cancel() {
      cancelled = true;
      buffer = "";
      queue = [];
      if (canSpeak()) {
        try {
          window.speechSynthesis.cancel();
        } catch {
          // ignore browser speech error
        }
      }
      notify(false);
    },
    reset({ nextLang } = {}) {
      this.cancel();
      cancelled = false;
      if (nextLang) lang = nextLang;
    },
  };
}
