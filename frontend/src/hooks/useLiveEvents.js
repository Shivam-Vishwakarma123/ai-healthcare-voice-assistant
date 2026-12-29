import { useEffect, useRef } from "react";
import { openEventStream } from "../services/api";

/**
 * Subscribes to the authenticated FastAPI SSE stream (/api/v1/events/stream)
 * using Authorization header via openEventStream (zero query-string token leakage).
 * Dispatches lightweight non-PHI `carevoice:live-event` CustomEvents so badges,
 * reminders, and appointments refresh in real time.
 */
export function useLiveEvents(token, user, onEvent) {
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  useEffect(() => {
    if (!token || !user?.id || typeof window === "undefined" || typeof ReadableStream === "undefined") {
      return undefined;
    }

    let cancelled = false;
    let controller = null;
    let retryTimer = null;
    let attempt = 0;

    async function connect() {
      if (cancelled) return;
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        retryTimer = window.setTimeout(connect, 5000);
        return;
      }
      controller = new AbortController();
      try {
        const response = await openEventStream("/events/stream", token, {
          signal: controller.signal,
        });
        if (response.status === 401) {
          window.dispatchEvent(new CustomEvent("carevoice:unauthorized"));
          return;
        }
        if (!response.ok || !response.body) {
          throw new Error(`SSE HTTP ${response.status}`);
        }
        attempt = 0;
        const reader = response.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        while (!cancelled) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() || "";
          for (const frame of frames) {
            if (!frame || frame.startsWith(":")) continue;
            let eventName = "message";
            const dataLines = [];
            for (const rawLine of frame.split("\n")) {
              const line = rawLine.replace(/\r$/, "");
              if (line.startsWith("event:")) {
                eventName = line.slice(6).trim();
              } else if (line.startsWith("data:")) {
                dataLines.push(line.slice(5).trim());
              }
            }
            if (!dataLines.length) continue;
            let parsed = null;
            try {
              parsed = JSON.parse(dataLines.join("\n"));
            } catch {
              parsed = { event: eventName };
            }
            const detail = {
              event: parsed?.event || eventName,
              data: parsed?.data || null,
              ts: parsed?.ts || new Date().toISOString(),
            };
            if (detail.event !== "connected") {
              window.dispatchEvent(new CustomEvent("carevoice:live-event", { detail }));
              onEventRef.current?.(detail);
            }
          }
        }
      } catch (err) {
        if (cancelled || err?.name === "AbortError") return;
      }

      if (!cancelled) {
        attempt = Math.min(attempt + 1, 5);
        const delayMs = Math.min(30000, 1500 * Math.pow(2, attempt - 1));
        retryTimer = window.setTimeout(connect, delayMs);
      }
    }

    const onOnline = () => {
      window.clearTimeout(retryTimer);
      attempt = 0;
      if (!controller || controller.signal.aborted) {
        connect();
      }
    };
    window.addEventListener("online", onOnline);
    connect();

    return () => {
      cancelled = true;
      window.removeEventListener("online", onOnline);
      window.clearTimeout(retryTimer);
      controller?.abort();
    };
  }, [token, user?.id]);
}
