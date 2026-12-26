import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { parseSseBuffer } from "../src/services/sseStream.js";
import { createTtsQueue, splitCompletedSentences } from "../src/services/ttsQueue.js";
import { cleanupMedicalTranscript } from "../src/services/medicalSttCleanup.js";

test("parseSseBuffer handles partial chunks, keepalives, empty deltas, and [DONE]", () => {
  const chunk1 = ": keepalive\n\nevent: stage\ndata: {\"stage\":\"lookup\"}\n\nevent: token\ndata: {\"delta\":\"Hel";
  const r1 = parseSseBuffer(chunk1);
  assert.equal(r1.events.length, 1);
  assert.deepEqual(r1.events[0], { event: "stage", data: { stage: "lookup" } });
  assert.ok(r1.remainder.includes("{\"delta\":\"Hel"));

  const chunk2 = `${r1.remainder}lo\"}\n\nevent: token\ndata: \n\ndata: [DONE]\n\n`;
  const r2 = parseSseBuffer(chunk2);
  assert.equal(r2.events.length, 2);
  assert.deepEqual(r2.events[0], { event: "token", data: { delta: "Hello" } });
  assert.deepEqual(r2.events[1], { event: "done_sentinel", data: null });
  assert.equal(r2.remainder, "");
});

test("splitCompletedSentences splits EN punctuation and Devanagari danda cleanly", () => {
  const en = splitCompletedSentences("Hello! How are you? Feeling mild fever");
  assert.deepEqual(en.sentences, ["Hello!", "How are you?"]);
  assert.equal(en.remainder, "Feeling mild fever");

  const hi = splitCompletedSentences("नमस्ते। कृपया आराम करें और पानी पिएँ। आपातकाल में 112");
  assert.deepEqual(hi.sentences, ["नमस्ते।", "कृपया आराम करें और पानी पिएँ।"]);
  assert.equal(hi.remainder, "आपातकाल में 112");
});

test("createTtsQueue supports sequential enqueue, 10s keepalive, and cancelAll barge-in", () => {
  const spoken = [];
  let cancelled = 0;
  let paused = 0;
  let resumed = 0;
  let intervalFn = null;
  let cleared = 0;

  const origSynth = globalThis.speechSynthesis;
  const origUtt = globalThis.SpeechSynthesisUtterance;
  const origSetInt = globalThis.setInterval;
  const origClearInt = globalThis.clearInterval;

  globalThis.speechSynthesis = {
    speaking: true,
    paused: false,
    speak(utt) { spoken.push(utt); },
    cancel() { cancelled += 1; },
    pause() { paused += 1; },
    resume() { resumed += 1; },
  };
  globalThis.SpeechSynthesisUtterance = class {
    constructor(text) {
      this.text = text;
      this.lang = "";
      this.onend = null;
      this.onerror = null;
    }
  };
  globalThis.setInterval = (fn) => { intervalFn = fn; return 77; };
  globalThis.clearInterval = () => { cleared += 1; };

  try {
    const states = [];
    const q = createTtsQueue({ lang: "hi-IN", onStateChange: (s) => states.push(s) });
    q.enqueue("First sentence.");
    q.enqueue("Second sentence.");
    assert.equal(spoken.length, 1);
    assert.equal(spoken[0].lang, "hi-IN");
    assert.equal(q.pendingCount(), 1);
    assert.equal(q.isSpeaking(), true);

    // Simulate 10s keepalive firing during speech
    assert.equal(typeof intervalFn, "function");
    intervalFn();
    assert.equal(paused, 1);
    assert.equal(resumed, 1);

    // Advance queue after utterance finishes
    spoken[0].onend();
    assert.equal(spoken.length, 2);
    assert.equal(spoken[1].text, "Second sentence.");

    // Instant Barge-In cancel
    q.cancelAll();
    assert.equal(cancelled, 1);
    assert.equal(q.isSpeaking(), false);
    assert.equal(q.pendingCount(), 0);
    assert.ok(cleared >= 1);
    assert.equal(states[states.length - 1], false);
  } finally {
    globalThis.speechSynthesis = origSynth;
    globalThis.SpeechSynthesisUtterance = origUtt;
    globalThis.setInterval = origSetInt;
    globalThis.clearInterval = origClearInt;
  }
});

test("cleanupMedicalTranscript corrects common Indian clinical ASR mishearings", () => {
  assert.equal(
    cleanupMedicalTranscript("my sp o two is 92 and sinai mein dard with tele manus"),
    "my SpO2 is 92 and seene me dard with Tele-MANAS 14416"
  );
  assert.equal(
    cleanupMedicalTranscript("taking para set a mol and o r s and b p is high"),
    "taking paracetamol and ORS and BP is high"
  );
});

test("GlobalAiCopilot uses ModalPortal, Ctrl+K, and read/navigate-only UX", () => {
  const copilotSrc = fs.readFileSync(
    path.resolve("src/components/GlobalAiCopilot.jsx"),
    "utf8"
  );
  assert.match(copilotSrc, /<ModalPortal>/);
  assert.match(copilotSrc, /event\.key\.toLowerCase\(\)\s*===\s*"k"/);
  assert.match(copilotSrc, /\/assistant\/copilot/);
  assert.match(copilotSrc, /Read\/navigate-only assistant/);
  assert.match(copilotSrc, /cleanupMedicalTranscript/);
  assert.match(copilotSrc, /createTtsQueue/);
});

test("VoiceAssistant streams SSE tokens with AbortController barge-in and sentence TTS", () => {
  const src = fs.readFileSync(
    path.resolve("src/components/VoiceAssistant.jsx"),
    "utf8"
  );
  assert.match(src, /streamSsePost\("\/assistant\/chat\/stream"/);
  assert.match(src, /new AbortController\(\)/);
  assert.match(src, /splitCompletedSentences/);
  assert.match(src, /cleanupMedicalTranscript/);
  assert.match(src, /streamAbortRef\.current\?\.abort\(\)/);
});

test("DPDPPrivacyCenter exposes standalone opt-in consents for AI explainer and ambient scribe", () => {
  const src = fs.readFileSync(
    path.resolve("src/components/DPDPPrivacyCenter.jsx"),
    "utf8"
  );
  assert.match(src, /ai_document_explainer/);
  assert.match(src, /ambient_scribe/);
});
