const unsafeDetails = /traceback|stack trace|sqlalchemy|psycopg|select\s+.+\s+from\s|insert\s+into|update\s+\w+\s+set|razorpay_key_secret|webhook_secret|authorization:\s*bearer|\b(?:otp|cvv|card number)\s*[:=]|at\s+\w+\s+\([^)]+:\d+:\d+\)/i;

const rawHttpDump = /^\s*\{\s*"(?:detail|error|message|traceback|status_code)"\s*:/i;

// Strips database traces, credentials, raw HTTP JSON dumps, or sensitive headers from toast messages before rendering to users.
export function sanitizeToastMessage(value, language = "en") {
  const message = String(value || "").trim();
  if (!message) return "";
  if (unsafeDetails.test(message) || rawHttpDump.test(message)) {
    return language === "hi"
      ? "कुछ गलत हो गया। कृपया पुनः प्रयास करें। समस्या बनी रहे तो सहायता से संपर्क करें।"
      : "Something went wrong. Please try again. If the problem continues, contact support.";
  }
  return message.length > 320 ? `${message.slice(0, 317)}…` : message;
}

// Debounces rapid identical notification toasts within a configurable sliding time window (default 2000ms).
export function isDuplicateToast(key, now, recent, windowMs = 2000) {
  const previous = recent.get(key) || 0;
  if (now - previous < windowMs) return true;
  if (recent.size >= 100) recent.clear();
  recent.set(key, now);
  return false;
}
