import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { isDuplicateToast, sanitizeToastMessage } from "../services/toastPolicy";

const ToastContext = createContext(null);
const DURATIONS = { success: 4000, info: 4000, warning: 5500, error: 5500 };

// Context provider managing floating UI notifications with auto-dismiss countdown, pause-on-hover/focus, actions, and deduplication.
export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const timers = useRef(new Map());
  const recent = useRef(new Map());

  const clearTimer = useCallback((id) => {
    const entry = timers.current.get(id);
    if (entry?.timeoutId) clearTimeout(entry.timeoutId);
    return entry;
  }, []);

  const dismiss = useCallback((id) => {
    const entry = clearTimer(id);
    if (entry?.exitId) clearTimeout(entry.exitId);
    timers.current.delete(id);

    setToasts((items) =>
      items.map((item) => (item.id === id ? { ...item, exiting: true } : item)),
    );

    const exitId = setTimeout(() => {
      setToasts((items) => items.filter((item) => item.id !== id));
    }, 180);
    timers.current.set(`exit-${id}`, { exitId });
  }, [clearTimer]);

  const scheduleTimer = useCallback((id, delay) => {
    const existing = clearTimer(id);
    const remaining = Math.max(200, delay);
    const timeoutId = setTimeout(() => dismiss(id), remaining);
    timers.current.set(id, {
      ...existing,
      timeoutId,
      startedAt: Date.now(),
      remaining,
      paused: false,
    });
  }, [clearTimer, dismiss]);

  const pauseToast = useCallback((id) => {
    const entry = timers.current.get(id);
    if (!entry || entry.paused) return;
    if (entry.timeoutId) clearTimeout(entry.timeoutId);
    const elapsed = Date.now() - (entry.startedAt || Date.now());
    const remaining = Math.max(250, (entry.remaining ?? 4000) - elapsed);
    timers.current.set(id, {
      ...entry,
      timeoutId: null,
      remaining,
      paused: true,
    });
    setToasts((items) => items.map((item) => (item.id === id ? { ...item, paused: true } : item)));
  }, []);

  const resumeToast = useCallback((id) => {
    const entry = timers.current.get(id);
    if (!entry || !entry.paused) return;
    setToasts((items) => items.map((item) => (item.id === id ? { ...item, paused: false } : item)));
    scheduleTimer(id, entry.remaining ?? 2000);
  }, [scheduleTimer]);

  const showToast = useCallback((message, type = "info", options = {}) => {
    const normalizedType = ["success", "error", "warning", "info"].includes(type) ? type : "info";
    const lang = options.language || (typeof document !== "undefined" ? document.documentElement.lang : "en");
    const text = sanitizeToastMessage(message, lang);
    if (!text) return;
    const key = `${normalizedType}:${text}`;
    const now = Date.now();
    if (isDuplicateToast(key, now, recent.current, options.dedupeMs ?? 2000)) return;

    const id = globalThis.crypto?.randomUUID?.() || `${now}-${Math.random()}`;
    const duration = options.duration ?? DURATIONS[normalizedType] ?? 4000;
    const action = options.action && typeof options.action.onClick === "function"
      ? { label: String(options.action.label || "Retry"), onClick: options.action.onClick }
      : null;

    setToasts((items) => {
      const evicted = items.length >= 4 ? items.slice(0, items.length - 3) : [];
      evicted.forEach((old) => {
        clearTimer(old.id);
        timers.current.delete(old.id);
      });
      return [
        ...items.slice(-3),
        { id, message: text, type: normalizedType, duration, action, paused: false, exiting: false },
      ];
    });

    scheduleTimer(id, duration);
  }, [clearTimer, scheduleTimer]);

  useEffect(() => () => {
    timers.current.forEach((entry) => {
      if (entry?.timeoutId) clearTimeout(entry.timeoutId);
      if (entry?.exitId) clearTimeout(entry.exitId);
    });
    timers.current.clear();
  }, []);

  return (
    <ToastContext.Provider value={showToast}>
      {children}
      <div className="cv-toast-region" aria-label="Notifications" aria-relevant="additions removals">
        {toasts.map((toast) => {
          const isUrgent = toast.type === "error" || toast.type === "warning";
          const icon =
            toast.type === "success" ? "✓"
              : toast.type === "error" ? "!"
              : toast.type === "warning" ? "⚠"
              : "i";
          return (
            <div
              key={toast.id}
              className={`cv-toast cv-toast-${toast.type} ${toast.paused ? "is-paused" : ""} ${toast.exiting ? "is-exiting" : ""}`.trim()}
              role={isUrgent ? "alert" : "status"}
              aria-live={toast.type === "error" ? "assertive" : "polite"}
              aria-atomic="true"
              onMouseEnter={() => pauseToast(toast.id)}
              onMouseLeave={() => resumeToast(toast.id)}
              onFocus={() => pauseToast(toast.id)}
              onBlur={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget)) {
                  resumeToast(toast.id);
                }
              }}
            >
              <span className="cv-toast-icon" aria-hidden="true">{icon}</span>
              <div className="cv-toast-body">
                <span className="cv-toast-message">{toast.message}</span>
                {toast.action && (
                  <button
                    type="button"
                    className="cv-toast-action"
                    onClick={() => {
                      const fn = toast.action.onClick;
                      dismiss(toast.id);
                      fn();
                    }}
                  >
                    {toast.action.label}
                  </button>
                )}
              </div>
              <button
                type="button"
                className="cv-toast-dismiss"
                onClick={() => dismiss(toast.id)}
                aria-label="Dismiss notification"
              >
                ✕
              </button>
              <div className="cv-toast-progress" aria-hidden="true">
                <span
                  className="cv-toast-progress-fill"
                  style={{ animationDuration: `${toast.duration}ms` }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

// React hook exposing sanitized notification dispatch method to child components.
export function useToast() {
  const showToast = useContext(ToastContext);
  if (!showToast) throw new Error("useToast must be used within ToastProvider");
  return showToast;
}
