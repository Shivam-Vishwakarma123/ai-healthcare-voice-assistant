import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(__dirname, "../src");

test("PatientHealthProfile provides complete health fields, live record sync, PDF export, and ModalPortal delete dialog", () => {
  const hpSrc = fs.readFileSync(path.join(srcDir, "components/PatientHealthProfile.jsx"), "utf8");
  assert.ok(hpSrc.includes("/records/allergies"), "Must sync live allergies from /records/allergies");
  assert.ok(hpSrc.includes("/records/vitals?limit=1"), "Must preview latest vitals from /records/vitals");
  assert.ok(hpSrc.includes("/records/summary/pdf"), "Must export real Health Passport PDF");
  assert.ok(hpSrc.includes("blood_group"), "Must expose blood group field");
  assert.ok(hpSrc.includes("height_cm") && hpSrc.includes("weight_kg"), "Must expose height and weight for BMI");
  assert.ok(hpSrc.includes("emergency_contact_phone"), "Must expose emergency contact phone");
  assert.ok(hpSrc.includes("chronic_conditions") && hpSrc.includes("current_medications"), "Must expose chip lists");
  assert.ok(hpSrc.includes("abha_id"), "Must expose optional sandbox ABHA ID");
  assert.ok(hpSrc.includes("<Modal"), "Delete confirmation must use Modal (ModalPortal)");
  assert.ok(!hpSrc.includes("window.confirm"), "Must not use native window.confirm");
});

test("VoiceAssistant removes legacy consultation <select> and renders bounded Recent Consultations list", () => {
  const vaSrc = fs.readFileSync(path.join(srcDir, "components/VoiceAssistant.jsx"), "utf8");
  assert.ok(!vaSrc.includes("cv-history-select"), "Legacy broken consultation <select> must be removed");
  assert.ok(vaSrc.includes("cv-history-list"), "Must render bounded Recent Consultations list");
  assert.ok(vaSrc.includes("cv-history-new-btn"), "Must render compact New consultation button");
  assert.ok(vaSrc.includes("cv-history-clear-btn"), "Must render compact Clear button");
  assert.ok(!vaSrc.includes("window.confirm"), "Clear history must use Modal instead of window.confirm");
});

test("DPDPPrivacyCenter uses canonical /records/fhir/export endpoint", () => {
  const dpdpSrc = fs.readFileSync(path.join(srcDir, "components/DPDPPrivacyCenter.jsx"), "utf8");
  assert.ok(dpdpSrc.includes("/records/fhir/export"), "Must call canonical /records/fhir/export");
  assert.ok(!dpdpSrc.includes("fhir-export"), "Must not call non-existent /fhir-export path");
});
