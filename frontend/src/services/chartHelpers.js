// Pure formatting, tick-scaling, IST date disambiguation, reference-range parsing,
// and clinical band helpers for CareVoice trend visualizations.

const IST_TZ = "Asia/Kolkata";

export function formatIstDayMonth(isoString) {
  if (!isoString) return "";
  try {
    return new Date(isoString).toLocaleDateString("en-IN", {
      timeZone: IST_TZ,
      day: "numeric",
      month: "short",
    });
  } catch {
    return "";
  }
}

export function formatIstTime(isoString) {
  if (!isoString) return "";
  try {
    return new Date(isoString).toLocaleTimeString("en-IN", {
      timeZone: IST_TZ,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  } catch {
    return "";
  }
}

export function formatIstDayMonthTime(isoString) {
  const dm = formatIstDayMonth(isoString);
  const tm = formatIstTime(isoString);
  return tm ? `${dm} ${tm}` : dm;
}

export function formatIstDateTime(isoString) {
  if (!isoString) return "";
  try {
    const datePart = new Date(isoString).toLocaleDateString("en-IN", {
      timeZone: IST_TZ,
      day: "numeric",
      month: "short",
      year: "numeric",
    });
    const timePart = formatIstTime(isoString);
    return timePart ? `${datePart}, ${timePart} IST` : `${datePart} IST`;
  } catch {
    return String(isoString);
  }
}

// Selects evenly spaced X-axis ticks and disambiguates colliding IST calendar days
// with HH:MM timestamps so identical labels never appear side-by-side.
export function buildXAxisTicks(items, getIso, maxTicks = 6) {
  const total = Array.isArray(items) ? items.length : 0;
  if (total === 0) return [];

  const candidateIndices = [];
  if (total <= maxTicks) {
    for (let i = 0; i < total; i += 1) candidateIndices.push(i);
  } else {
    const step = (total - 1) / (maxTicks - 1);
    for (let t = 0; t < maxTicks; t += 1) {
      candidateIndices.push(Math.round(t * step));
    }
  }
  const uniqueIndices = [...new Set(candidateIndices)].sort((a, b) => a - b);

  // Count day-month occurrences across the selected ticks
  const dayCounts = new Map();
  const rawDays = uniqueIndices.map((idx) => formatIstDayMonth(getIso(items[idx])));
  for (const d of rawDays) {
    dayCounts.set(d, (dayCounts.get(d) || 0) + 1);
  }

  const ticks = [];
  const seenLabels = new Set();
  for (let k = 0; k < uniqueIndices.length; k += 1) {
    const idx = uniqueIndices[k];
    const iso = getIso(items[idx]);
    const dayLabel = rawDays[k];
    const needsTime = (dayCounts.get(dayLabel) || 0) > 1;
    let label = needsTime ? formatIstDayMonthTime(iso) : dayLabel;

    // Guard against exact same-minute collisions producing duplicate labels
    if (seenLabels.has(label) && k !== uniqueIndices.length - 1) {
      continue;
    }
    if (seenLabels.has(label) && ticks.length > 0 && ticks[ticks.length - 1].label === label) {
      // Replace previous identical tick so the latest reading stays anchored on the right
      ticks[ticks.length - 1] = { index: idx, label };
      continue;
    }
    seenLabels.add(label);
    ticks.push({ index: idx, label });
  }
  return ticks;
}

// Parses reference ranges like "70.0–99.0 mg/dL", "70 - 99", "< 200", or ">= 40"
export function parseReferenceRange(rangeStr) {
  if (!rangeStr || typeof rangeStr !== "string") return null;
  const clean = rangeStr.replace(/,/g, "").trim();
  const between = clean.match(/(-?\d+(?:\.\d+)?)\s*[–—-]\s*(-?\d+(?:\.\d+)?)/);
  if (between) {
    const min = Number(between[1]);
    const max = Number(between[2]);
    if (Number.isFinite(min) && Number.isFinite(max) && min < max) {
      return { min, max };
    }
  }
  const upper = clean.match(/^<\s*=?\s*(-?\d+(?:\.\d+)?)/);
  if (upper) {
    const max = Number(upper[1]);
    if (Number.isFinite(max)) return { min: 0, max };
  }
  const lower = clean.match(/^>\s*=?\s*(-?\d+(?:\.\d+)?)/);
  if (lower) {
    const min = Number(lower[1]);
    if (Number.isFinite(min)) return { min, max: null };
  }
  return null;
}

const NICE_STEPS = [0.2, 0.5, 1, 2, 5, 10, 15, 20, 25, 30, 50, 100, 200, 500];

// Computes rounded human-readable Y-axis min, max, and evenly spaced tick labels.
export function computeNiceYScale(values, { floorZero = true, preferredMin = null, preferredMax = null, targetTicks = 5 } = {}) {
  const nums = (values || []).filter((n) => typeof n === "number" && Number.isFinite(n));
  let rawMin = nums.length ? Math.min(...nums) : 0;
  let rawMax = nums.length ? Math.max(...nums) : 100;

  if (preferredMin !== null && Number.isFinite(preferredMin)) rawMin = Math.min(rawMin, preferredMin);
  if (preferredMax !== null && Number.isFinite(preferredMax)) rawMax = Math.max(rawMax, preferredMax);

  if (rawMin === rawMax) {
    const pad = Math.abs(rawMax) * 0.15 || 5;
    rawMin -= pad;
    rawMax += pad;
  } else {
    const span = rawMax - rawMin;
    rawMin -= span * 0.08;
    rawMax += span * 0.08;
  }
  if (floorZero && rawMin < 0) rawMin = 0;

  const roughStep = (rawMax - rawMin) / Math.max(2, targetTicks - 1);
  let step = NICE_STEPS.find((s) => s >= roughStep) || Math.ceil(roughStep / 100) * 100;

  let yMin = Math.floor(rawMin / step) * step;
  if (floorZero && yMin < 0) yMin = 0;
  let yMax = Math.ceil(rawMax / step) * step;

  // Keep ticks clean and bounded (avoid 2-tick or 9-tick extremes)
  let guard = 0;
  while ((yMax - yMin) / step > 6 && guard < 5) {
    const nextIdx = NICE_STEPS.findIndex((s) => s > step);
    step = nextIdx >= 0 ? NICE_STEPS[nextIdx] : step * 2;
    yMin = Math.floor(rawMin / step) * step;
    if (floorZero && yMin < 0) yMin = 0;
    yMax = Math.ceil(rawMax / step) * step;
    guard += 1;
  }

  const ticks = [];
  const decimals = step < 1 ? 1 : 0;
  for (let v = yMin; v <= yMax + step * 0.001; v += step) {
    ticks.push(Number(v.toFixed(decimals)));
  }

  return { yMin, yMax, step, ticks };
}

export function formatTickValue(val, step) {
  if (typeof val !== "number" || !Number.isFinite(val)) return "";
  return step < 1 ? val.toFixed(1) : String(Math.round(val));
}

// Classifies a vital sign observation into a clear clinical band for tooltip display.
export function classifyVitalBand(metricKey, vital, isHindi = false) {
  if (!vital) return { key: "normal", label: isHindi ? "सामान्य" : "Normal" };
  if (metricKey === "bp") {
    const s = vital.bp_systolic;
    const d = vital.bp_diastolic;
    if (typeof s === "number" || typeof d === "number") {
      if ((s ?? 0) >= 140 || (d ?? 0) >= 90) return { key: "high", label: isHindi ? "उच्च" : "High" };
      if ((s ?? 0) >= 120 || (d ?? 0) >= 80) return { key: "elevated", label: isHindi ? "बढ़ा हुआ" : "Elevated" };
      if ((s ?? 100) < 90 || (d ?? 70) < 60) return { key: "elevated", label: isHindi ? "कम" : "Low" };
      return { key: "normal", label: isHindi ? "सामान्य" : "Normal" };
    }
  }
  if (metricKey === "hr" && typeof vital.heart_rate === "number") {
    if (vital.heart_rate > 120) return { key: "high", label: isHindi ? "उच्च" : "High" };
    if (vital.heart_rate > 100 || vital.heart_rate < 60) return { key: "elevated", label: isHindi ? "सीमा से बाहर" : "Elevated" };
    return { key: "normal", label: isHindi ? "सामान्य" : "Normal" };
  }
  if (metricKey === "spo2" && typeof vital.spo2 === "number") {
    if (vital.spo2 < 92) return { key: "high", label: isHindi ? "कम (चेतावनी)" : "Low" };
    if (vital.spo2 < 95) return { key: "elevated", label: isHindi ? "सीमावर्ती" : "Elevated" };
    return { key: "normal", label: isHindi ? "सामान्य" : "Normal" };
  }
  if (metricKey === "glucose" && typeof vital.blood_glucose === "number") {
    if (vital.blood_glucose >= 126 || vital.blood_glucose < 54) return { key: "high", label: isHindi ? "उच्च" : "High" };
    if (vital.blood_glucose >= 100 || vital.blood_glucose < 70) return { key: "elevated", label: isHindi ? "बढ़ा हुआ" : "Elevated" };
    return { key: "normal", label: isHindi ? "सामान्य" : "Normal" };
  }
  if (vital.status === "abnormal") return { key: "high", label: isHindi ? "उच्च / असामान्य" : "High" };
  return { key: "normal", label: isHindi ? "सामान्य" : "Normal" };
}

// Classifies a lab point into Normal / Elevated / High / Improving.
export function classifyLabBand(point, trend, isHindi = false) {
  if (!point) return { key: "normal", label: isHindi ? "सत्यापित" : "Verified" };
  const parsed = parseReferenceRange(point.reference_range || trend?.reference_range);
  if (parsed && typeof point.value === "number") {
    if (parsed.max !== null && point.value > parsed.max) {
      return { key: point.value > parsed.max * 1.2 ? "high" : "elevated", label: point.value > parsed.max * 1.2 ? (isHindi ? "उच्च" : "High") : (isHindi ? "बढ़ा हुआ" : "Elevated") };
    }
    if (parsed.min !== null && point.value < parsed.min) {
      return { key: "elevated", label: isHindi ? "कम" : "Low" };
    }
  }
  if (point.status && point.status.toLowerCase() !== "normal") {
    return { key: "high", label: isHindi ? "असामान्य" : "High" };
  }
  if (trend?.direction === "improving") {
    return { key: "improving", label: isHindi ? "सुधार में" : "Improving" };
  }
  return { key: "normal", label: isHindi ? "सामान्य" : "Normal" };
}
