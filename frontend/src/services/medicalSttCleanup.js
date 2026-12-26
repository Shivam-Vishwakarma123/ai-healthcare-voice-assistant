// Lightweight Medical Context Carryover post-processing for browser Web Speech transcripts.
// Normalizes common Indian clinical/symptom ASR mishearings while keeping text editable before send.

const COMMON_FIXES = [
  [/\bsp\s*o\s*two\b|\bspoh\s*2\b|\bess?\s*p\s*o\s*2\b/gi, "SpO2"],
  [/\bo\s*r\s*s\b|\bo\.r\.s\.?\b/gi, "ORS"],
  [/\bb\s*p\b(?=\s+(?:is|high|low|\d))/gi, "BP"],
  [/\bsinai\s+me(?:in)?\s+dard\b/gi, "seene me dard"],
  [/\bsaans?\s+lene?\s+main\s+dik+at\b/gi, "saans lene me dikkat"],
  [/\btele[\s-]*manus\b/gi, "Tele-MANAS 14416"],
  [/\bhb\s*a\s*1\s*c\b|\bhba\s*one\s*c\b/gi, "HbA1c"],
  [/\bpara\s*set\s*a\s*mol\b/gi, "paracetamol"],
  [/\bseeti\s+r\s*z\s*e?n\b/gi, "cetirizine"],
  [/\bpanto\s*prazole\b/gi, "pantoprazole"],
];

export function cleanupMedicalTranscript(rawTranscript, { specialistId } = {}) {
  let text = String(rawTranscript || "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  for (const [pattern, replacement] of COMMON_FIXES) {
    text = text.replace(pattern, replacement);
  }
  if (specialistId === "heart_bp") {
    text = text.replace(/\bpressure\b/i, (m) => m); // preserve phrasing cleanly
  }
  return text;
}
