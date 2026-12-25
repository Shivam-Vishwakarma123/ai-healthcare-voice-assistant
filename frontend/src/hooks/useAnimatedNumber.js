import { useEffect, useRef, useState } from "react";

/**
 * Lightweight requestAnimationFrame count-up hook for KPI numbers & INR balances.
 * Automatically snaps instantly when prefers-reduced-motion: reduce is active.
 */
export function useAnimatedNumber(target, duration = 480) {
  const numericTarget = Number.isFinite(Number(target)) ? Number(target) : 0;
  const [displayValue, setDisplayValue] = useState(numericTarget);
  const prevRef = useRef(0);

  useEffect(() => {
    const prefersReduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;

    if (prefersReduced || duration <= 0) {
      prevRef.current = numericTarget;
      setDisplayValue(numericTarget);
      return undefined;
    }

    const startValue = prevRef.current;
    const delta = numericTarget - startValue;
    if (delta === 0) return undefined;

    let frameId;
    const startedAt = performance.now();

    const step = (now) => {
      const progress = Math.min(1, (now - startedAt) / duration);
      // easeOutCubic
      const eased = 1 - Math.pow(1 - progress, 3);
      setDisplayValue(startValue + delta * eased);
      if (progress < 1) {
        frameId = requestAnimationFrame(step);
      } else {
        prevRef.current = numericTarget;
        setDisplayValue(numericTarget);
      }
    };

    frameId = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frameId);
  }, [numericTarget, duration]);

  return displayValue;
}
