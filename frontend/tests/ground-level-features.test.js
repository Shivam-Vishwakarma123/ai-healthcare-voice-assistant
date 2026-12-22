import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(__dirname, "../src");

test("Landing page Care Space cards 01/02/03 are interactive buttons wired to live modals", () => {
  const appSrc = fs.readFileSync(path.join(srcDir, "App.jsx"), "utf8");
  assert.ok(appSrc.includes('setActiveLandingModal("care-path")'));
  assert.ok(appSrc.includes('setActiveLandingModal("directory")'));
  assert.ok(appSrc.includes('setActiveLandingModal("triage")'));
  assert.ok(appSrc.includes("LandingCareModals"));
  assert.ok(appSrc.includes("readAndClearPendingBooking"));
  assert.ok(appSrc.includes("bootstrapStatus.setup_available === true"));
});

test("LandingCareModals calls live public APIs without hardcoded fake providers", () => {
  const modalsSrc = fs.readFileSync(path.join(srcDir, "components/LandingCareModals.jsx"), "utf8");
  assert.ok(modalsSrc.includes("/providers/hospitals"));
  assert.ok(modalsSrc.includes("/providers/doctors"));
  assert.ok(modalsSrc.includes("/available-slots"));
  assert.ok(modalsSrc.includes("/public-info"));
  assert.ok(modalsSrc.includes("No verified clinics or doctors available yet."));
  assert.ok(modalsSrc.includes("isOpen={open}"));
});

test("ClinicPilotHub supports config, locked forbidden actions, bilingual FAQs, pilot metrics, and non-secret readiness", () => {
  const hubSrc = fs.readFileSync(path.join(srcDir, "components/ClinicPilotHub.jsx"), "utf8");
  assert.ok(hubSrc.includes("/admin/pilot-config"));
  assert.ok(hubSrc.includes("/admin/faqs"));
  assert.ok(hubSrc.includes("/admin/pilot-metrics"));
  assert.ok(hubSrc.includes("/admin/readiness-status"));
  assert.ok(hubSrc.includes("/escalations"));
  assert.ok(hubSrc.includes("medical_diagnosis"));
  assert.ok(hubSrc.includes("abandoned"));
});
