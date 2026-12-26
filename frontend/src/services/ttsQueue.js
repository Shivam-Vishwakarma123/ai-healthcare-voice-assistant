// Centralized sentence-level Web Speech TTS queue with Chromium 15-second cutoff keepalive.
// Splits on '.', '?', '!', and Devanagari danda '।' so speech starts on the first completed sentence.

const SENTENCE_END_RE = /([.?!।]+)\s+/;

export function splitCompletedSentences(buffer) {
  const text = String(buffer || "");
  const sentences = [];
  let rest = text;
  while (rest) {
    const match = SENTENCE_END_RE.exec(rest);
    if (!match) break;
    const endIdx = match.index + match[1].length;
    const sentence = rest.slice(0, endIdx).trim();
    if (sentence) sentences.push(sentence);
    rest = rest.slice(match.index + match[0].length);
  }
  return { sentences, remainder: rest };
}

export function createTtsQueue({ lang = "en-IN", onStateChange } = {}) {
  let queue = [];
  let speaking = false;
  let manuallyPaused = false;
  let keepaliveId = null;
  let activeLang = lang;

  function emit() {
    onStateChange?.(speaking);
  }

  function clearKeepalive() {
    if (keepaliveId !== null) {
      globalThis.clearInterval(keepaliveId);
      keepaliveId = null;
    }
  }

  // Chromium desktop silently terminates speechSynthesis after ~15s.
  // A 10-second pause()/resume() pulse ONLY while actively speaking prevents truncation.
  function startKeepalive(synth) {
    clearKeepalive();
    keepaliveId = globalThis.setInterval(() => {
      if (!speaking || manuallyPaused) return;
      try {
        if (synth.speaking && !synth.paused) {
          synth.pause();
          synth.resume();
        }
      } catch {
        // ignore unsupported browser implementations
      }
    }, 10_000);
  }

  function pump() {
    const synth = typeof globalThis !== "undefined" ? globalThis.speechSynthesis : null;
    const Utterance = typeof globalThis !== "undefined" ? globalThis.SpeechSynthesisUtterance : null;
    if (!synth || !Utterance || manuallyPaused) {
      if (!queue.length) {
        speaking = false;
        clearKeepalive();
        emit();
      }
      return;
    }
    if (speaking || queue.length === 0) return;

    const nextText = queue.shift();
    if (!nextText) {
      pump();
      return;
    }
    const utterance = new Utterance(nextText);
    utterance.lang = activeLang;
    speaking = true;
    emit();
    startKeepalive(synth);

    const finish = () => {
      speaking = false;
      if (queue.length > 0 && !manuallyPaused) {
        pump();
      } else {
        clearKeepalive();
        emit();
      }
    };
    utterance.onend = finish;
    utterance.onerror = finish;
    try {
      synth.speak(utterance);
    } catch {
      finish();
    }
  }

  return {
    setLang(nextLang) {
      activeLang = nextLang || "en-IN";
    },
    enqueue(text) {
      const clean = String(text || "").trim();
      if (!clean) return;
      queue.push(clean);
      pump();
    },
    pause() {
      manuallyPaused = true;
      clearKeepalive();
      try {
        globalThis.speechSynthesis?.pause?.();
      } catch {
        // ignore
      }
    },
    resume() {
      manuallyPaused = false;
      try {
        globalThis.speechSynthesis?.resume?.();
      } catch {
        // ignore
      }
      pump();
    },
    cancelAll() {
      queue = [];
      manuallyPaused = false;
      speaking = false;
      clearKeepalive();
      try {
        globalThis.speechSynthesis?.cancel?.();
      } catch {
        // ignore
      }
      emit();
    },
    isSpeaking() {
      return speaking;
    },
    pendingCount() {
      return queue.length;
    },
  };
}
