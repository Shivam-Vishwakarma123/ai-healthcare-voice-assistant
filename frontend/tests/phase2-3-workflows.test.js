import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(__dirname, "../src");

test("useAutoRefresh hook exists and binds visibilitychange listener", () => {
  const hookSrc = fs.readFileSync(path.join(srcDir, "hooks/useAutoRefresh.js"), "utf8");
  assert.ok(hookSrc.includes("export function useAutoRefresh"));
  assert.ok(hookSrc.includes("visibilitychange"));
  assert.ok(hookSrc.includes("document.hidden"));
});

test("App.jsx lazy-loads heavy workspaces, wires notification bell badge, and exposes platform_admin review nav", () => {
  const appSrc = fs.readFileSync(path.join(srcDir, "App.jsx"), "utf8");
  for (const mod of ["Billing", "AdminManagement", "DoctorWorkspace", "PatientHealthRecords", "DPDPPrivacyCenter"]) {
    assert.ok(appSrc.includes(`const ${mod} = lazy(`), `App.jsx must lazy-load ${mod}`);
  }
  assert.ok(appSrc.includes("<Suspense"), "App.jsx must wrap routes in Suspense");
  assert.ok(appSrc.includes("cv-bell-btn"), "App.jsx must render topbar notification bell");
  assert.ok(appSrc.includes("/notifications/me"), "App.jsx must poll unread count via /notifications/me");
  assert.ok(appSrc.includes("pendingReviewCount"), "App.jsx must track pending review count for platform_admin");
  assert.ok(appSrc.includes("onBookDoctor"), "App.jsx must wire VoiceAssistant -> Find care booking bridge");
});

test("PortalScreens.jsx wires scoped notifications, schedule builder, staff reception modals, and 3-tab review workbench", () => {
  const portalSrc = fs.readFileSync(path.join(srcDir, "components/PortalScreens.jsx"), "utf8");
  assert.ok(portalSrc.includes("/notifications/me?"), "NotificationsPage must use /notifications/me");
  assert.ok(portalSrc.includes("/notifications/read-all"), "NotificationsPage must support mark-all-read");
  assert.ok(portalSrc.includes("cv-lifecycle-stepper"), "AppointmentsPage must render lifecycle stepper");
  assert.ok(portalSrc.includes("cv-day-pills"), "ProviderDashboardPage must render interactive weekday pills");
  assert.ok(portalSrc.includes("validateScheduleSelection"), "ProviderDashboardPage must validate schedule overlaps client-side");
  assert.ok(portalSrc.includes("Create Login Account for This Doctor"), "Hospital Admin flow must offer Step 2 doctor account creation");
  assert.ok(portalSrc.includes("Pending Verifications") && portalSrc.includes("Qualifications ("), "Platform Admin must see 3-tab review workbench");
});

test("DoctorWorkspace.jsx enforces allergy banner, Rx frequency presets, document viewer, and sign confirmation modal", () => {
  const dwSrc = fs.readFileSync(path.join(srcDir, "components/DoctorWorkspace.jsx"), "utf8");
  assert.ok(dwSrc.includes("cv-sticky-allergy-banner"), "DoctorWorkspace must show sticky allergy alert banner");
  assert.ok(dwSrc.includes("detectLiveDrugAllergyConflicts"), "DoctorWorkspace must perform live drug-allergy cross-check");
  assert.ok(dwSrc.includes("Confirm Electronic Signature"), "DoctorWorkspace must confirm before e-signing notes or Rx");
  assert.ok(dwSrc.includes("Download Signed Rx PDF"), "DoctorWorkspace must offer Signed Rx PDF download");
  assert.ok(dwSrc.includes("/records/documents?patient_user_id="), "DoctorWorkspace must fetch patient diagnostic documents");
});

test("Strict draft isolation on patient UI and role-scoped hospital_staff provisioning in AdminManagement.jsx", () => {
  const hrSrc = fs.readFileSync(path.join(srcDir, "components/PatientHealthRecords.jsx"), "utf8");
  const pdSrc = fs.readFileSync(path.join(srcDir, "components/PatientDashboard.jsx"), "utf8");
  const adminSrc = fs.readFileSync(path.join(srcDir, "components/AdminManagement.jsx"), "utf8");
  assert.ok(!hrSrc.includes("include_drafts=true"), "PatientHealthRecords must not request drafts");
  assert.ok(!pdSrc.includes("include_drafts=true"), "PatientDashboard must not request drafts");
  assert.ok(pdSrc.includes("Complete your Health Profile"), "PatientDashboard must show non-blocking missing-profile banner");
  assert.ok(adminSrc.includes('value="hospital_staff"'), "AdminManagement provisioning form must include hospital_staff role");
  assert.ok(adminSrc.includes('value="doctor"'), "AdminManagement provisioning form must include doctor role");
});
