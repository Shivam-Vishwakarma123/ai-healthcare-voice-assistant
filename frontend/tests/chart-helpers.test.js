import assert from "node:assert/strict";
import { test } from "node:test";
import {
  buildXAxisTicks,
  classifyLabBand,
  classifyVitalBand,
  computeNiceYScale,
  formatIstDateTime,
  parseReferenceRange,
} from "../src/services/chartHelpers.js";

test("buildXAxisTicks disambiguates duplicate IST calendar days with HH:MM", () => {
  const readings = [
    { recorded_at: "2026-12-27T04:00:00Z" }, // 27 Dec 09:30 IST
    { recorded_at: "2026-12-29T04:00:00Z" }, // 29 Dec 09:30 IST
    { recorded_at: "2026-12-29T12:45:00Z" }, // 29 Dec 18:15 IST
  ];
  const ticks = buildXAxisTicks(readings, (r) => r.recorded_at, 6);
  const labels = ticks.map((t) => t.label);
  assert.equal(new Set(labels).size, labels.length, "X-axis tick labels must be unique");
  assert.equal(labels[0], "27 Dec");
  assert.ok(labels[1].includes("29 Dec") && labels[1].includes("09:30"), `Got ${labels[1]}`);
  assert.ok(labels[2].includes("29 Dec") && labels[2].includes("18:15"), `Got ${labels[2]}`);
});

test("buildXAxisTicks deduplicates identical same-minute readings", () => {
  const readings = [
    { recorded_at: "2026-12-29T04:00:00Z" },
    { recorded_at: "2026-12-29T04:00:20Z" },
  ];
  const ticks = buildXAxisTicks(readings, (r) => r.recorded_at, 6);
  assert.equal(ticks.length, 1);
  assert.equal(ticks[0].index, 1);
});

test("computeNiceYScale expands to include 182 mmHg and produces clean rounded ticks", () => {
  const bpScale = computeNiceYScale([182, 110, 124, 78], {
    preferredMin: 50,
    preferredMax: 180,
    floorZero: true,
    targetTicks: 5,
  });
  assert.ok(bpScale.yMax >= 182, `yMax ${bpScale.yMax} must accommodate 182 mmHg`);
  assert.ok(bpScale.yMin <= 50);
  assert.ok(bpScale.ticks.every((t) => t % bpScale.step === 0 || Number.isInteger(t)));
  assert.ok(bpScale.step >= 25, `Expected clean BP step, got ${bpScale.step}`);

  const glucoseScale = computeNiceYScale([88, 94, 102], {
    preferredMin: 70,
    preferredMax: 99,
    floorZero: true,
    targetTicks: 5,
  });
  assert.ok(glucoseScale.yMin <= 70 && glucoseScale.yMax >= 102);
  assert.ok([10, 15, 20].includes(glucoseScale.step), `Unexpected glucose step: ${glucoseScale.step}`);
});

test("parseReferenceRange handles en-dash, hyphen, and upper/lower thresholds", () => {
  assert.deepEqual(parseReferenceRange("70.0–99.0 mg/dL"), { min: 70, max: 99 });
  assert.deepEqual(parseReferenceRange("4.0 - 5.6 %"), { min: 4, max: 5.6 });
  assert.deepEqual(parseReferenceRange("< 200 mg/dL"), { min: 0, max: 200 });
  assert.deepEqual(parseReferenceRange(">= 40 mg/dL"), { min: 40, max: null });
  assert.equal(parseReferenceRange("Negative"), null);
});

test("classifyVitalBand and classifyLabBand return accurate clinical bands", () => {
  assert.equal(classifyVitalBand("bp", { bp_systolic: 182, bp_diastolic: 110 }).label, "High");
  assert.equal(classifyVitalBand("bp", { bp_systolic: 126, bp_diastolic: 78 }).label, "Elevated");
  assert.equal(classifyVitalBand("bp", { bp_systolic: 114, bp_diastolic: 74 }).label, "Normal");

  const trend = { reference_range: "70.0–99.0 mg/dL", direction: "improving" };
  assert.equal(classifyLabBand({ value: 88, status: "normal" }, trend).label, "Improving");
  assert.equal(classifyLabBand({ value: 110, status: "abnormal" }, trend).label, "Elevated");
  assert.equal(classifyLabBand({ value: 130, status: "abnormal" }, trend).label, "High");
  assert.ok(formatIstDateTime("2026-12-29T04:00:00Z").endsWith("IST"));
});
