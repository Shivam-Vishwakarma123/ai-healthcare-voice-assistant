import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Visibility-aware periodic refresh hook.
 * Pauses polling while document.hidden is true and triggers a catch-up refresh when visible again.
 */
export function useAutoRefresh(refreshFn, intervalMs = 30000, enabled = true) {
  const fnRef = useRef(refreshFn);
  const inFlightRef = useRef(false);
  const lastRunRef = useRef(Date.now());
  const [lastUpdated, setLastUpdated] = useState(() => new Date());
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    fnRef.current = refreshFn;
  }, [refreshFn]);

  const triggerRefresh = useCallback(async ({ silent = false } = {}) => {
    if (!enabled || inFlightRef.current || typeof fnRef.current !== "function") {
      return;
    }
    inFlightRef.current = true;
    if (!silent) setRefreshing(true);
    try {
      await fnRef.current();
      lastRunRef.current = Date.now();
      setLastUpdated(new Date());
    } finally {
      inFlightRef.current = false;
      setRefreshing(false);
    }
  }, [enabled]);

  useEffect(() => {
    if (!enabled || intervalMs <= 0 || typeof document === "undefined") {
      return undefined;
    }

    const timer = setInterval(() => {
      if (!document.hidden) {
        triggerRefresh({ silent: true });
      }
    }, intervalMs);

    const handleVisibility = () => {
      if (!document.hidden && Date.now() - lastRunRef.current >= intervalMs) {
        triggerRefresh({ silent: true });
      }
    };

    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [enabled, intervalMs, triggerRefresh]);

  return { lastUpdated, refreshing, triggerRefresh, markUpdated: () => setLastUpdated(new Date()) };
}
