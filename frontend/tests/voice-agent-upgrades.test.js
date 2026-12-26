import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(__dirname, "../src");

test("VoiceAssistant exposes 6 workflows, barge-in stop, live slot booking, FAQs, refill routing, and latency", () => {
  const vaSrc = fs.readFileSync(path.join(srcDir, "components/VoiceAssistant.jsx"), "utf8");
  assert.ok(vaSrc.includes("symptom_intake_and_guidance"));
  assert.ok(vaSrc.includes("appointment_scheduling_assist"));
  assert.ok(vaSrc.includes("clinic_faq_and_policy"));
  assert.ok(vaSrc.includes("medication_refill_request"));
  assert.ok(vaSrc.includes("post_visit_followup"));
  assert.ok(vaSrc.includes("human_escalation"));
  assert.ok(vaSrc.includes("allow_offline_fallback: true"));
  assert.ok(vaSrc.includes("/assistant/clinic-agent-config"));
  assert.ok(vaSrc.includes("/assistant/health"));
  assert.ok(vaSrc.includes("Idempotency-Key"));
  assert.ok(vaSrc.includes("Stop / Interrupt"));
  assert.ok(vaSrc.includes("Route Refill Request to Clinic"));
  assert.ok(vaSrc.includes("total_latency_ms"));
  assert.ok(vaSrc.includes("/assistant/specialists"));
  assert.ok(vaSrc.includes("specialist_id: selectedSpecialistId"));
  assert.ok(vaSrc.includes("Specialty Care Navigators"));
  assert.ok(vaSrc.includes("Non-diagnostic intake guide"));
  assert.ok(vaSrc.includes("tel:14416"));
});

test("ClinicPilotHub includes Voice Agent Studio, zero-PHI AI telemetry, Simulator tab, and follow-up reminders", () => {
  const hubSrc = fs.readFileSync(path.join(srcDir, "components/ClinicPilotHub.jsx"), "utf8");
  assert.ok(hubSrc.includes("agent_greeting_en"));
  assert.ok(hubSrc.includes("agent_greeting_hi"));
  assert.ok(hubSrc.includes("saas_plan_tier"));
  assert.ok(hubSrc.includes("monthly_ai_session_quota"));
  assert.ok(hubSrc.includes("/admin/voice-simulator/run"));
  assert.ok(hubSrc.includes("/send-followup-reminder"));
  assert.ok(hubSrc.includes("ai_usage"));
});

test("DoctorWorkspace supports inline SOAP dictation feeding AI draft while preserving draft badge", () => {
  const dwSrc = fs.readFileSync(path.join(srcDir, "components/DoctorWorkspace.jsx"), "utf8");
  assert.ok(dwSrc.includes("clinician_notes"));
  assert.ok(dwSrc.includes("Dictate Findings"));
  assert.ok(dwSrc.includes("AI Draft — Clinician Review Required"));
  assert.ok(dwSrc.includes("allergies_considered"));
});
