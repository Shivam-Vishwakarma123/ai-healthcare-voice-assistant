// Resilient SSE ReadableStream parser handling partial chunks across reader.read() calls,
// empty deltas, [DONE] sentinels, and AbortController-driven Barge-In cancellation.

const API_BASE = (import.meta.env?.VITE_API_BASE_URL || "http://localhost:8000/api/v1").replace(/\/+$/, "");

export function parseSseBuffer(rawBuffer) {
  const events = [];
  const normalized = String(rawBuffer || "").replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() ?? "";

  for (const block of blocks) {
    if (!block.trim()) continue;
    let eventName = "message";
    const dataLines = [];
    for (const line of block.split("\n")) {
      if (line.startsWith(":")) continue; // SSE comment / keepalive
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim() || "message";
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (!dataLines.length) continue;
    const rawData = dataLines.join("\n").trim();
    if (!rawData || rawData === "[DONE]") {
      if (rawData === "[DONE]") events.push({ event: "done_sentinel", data: null });
      continue;
    }
    try {
      events.push({ event: eventName, data: JSON.parse(rawData) });
    } catch {
      events.push({ event: eventName, data: { raw: rawData } });
    }
  }
  return { events, remainder };
}

export async function streamSsePost(path, token, body, { signal, onEvent } = {}) {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const headers = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (token) headers.Authorization = `Bearer ${token}`;

  const response = await fetch(`${API_BASE}${normalizedPath}`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok) {
    let detail = `Streaming request failed (${response.status})`;
    try {
      const errJson = await response.json();
      if (typeof errJson?.detail === "string") detail = errJson.detail;
    } catch {
      // keep default status text
    }
    const err = new Error(detail);
    err.status = response.status;
    throw err;
  }

  if (!response.body || typeof response.body.getReader !== "function") {
    throw new Error("Streaming response body is unavailable in this browser.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseSseBuffer(buffer);
      buffer = parsed.remainder;
      for (const evt of parsed.events) {
        if (evt.event === "done_sentinel") return;
        onEvent?.(evt);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      const tail = parseSseBuffer(`${buffer}\n\n`);
      for (const evt of tail.events) {
        if (evt.event !== "done_sentinel") onEvent?.(evt);
      }
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // ignore release errors on aborted streams
    }
  }
}
