import assert from "node:assert/strict";
import test from "node:test";
import {
  ALLOWED_PAGES_BY_ROLE,
  getDefaultPageForRole,
  getNavigationForRole,
  getSafePageForRole,
  isPageAllowedForRole,
  buildCleanWorkspaceUrl,
  safeDownloadName,
  safeHttpUrl,
} from "../src/services/roleAccess.js";

test("authoritative 5-role workspace map prevents privilege creep", () => {
  assert.deepEqual(ALLOWED_PAGES_BY_ROLE.patient, [
    "Overview",
    "Find care",
    "Appointments",
    "Health records",
    "Care clock",
    "Emergency card",
    "Symptom check",
    "Assistant",
    "Profile",
    "Privacy",
    "Security",
    "Notifications",
    "Billing",
  ]);
  assert.deepEqual(ALLOWED_PAGES_BY_ROLE.doctor, [
    "Provider dashboard",
    "Doctor workspace",
    "Appointments",
    "Security",
    "Notifications",
  ]);
  assert.deepEqual(ALLOWED_PAGES_BY_ROLE.hospital_staff, [
    "Provider dashboard",
    "Appointments",
    "Billing",
    "Find care",
    "Security",
    "Notifications",
  ]);
  assert.deepEqual(ALLOWED_PAGES_BY_ROLE.hospital_admin, [
    "Provider dashboard",
    "Administration",
    "Appointments",
    "Billing",
    "Security",
    "Notifications",
  ]);
  assert.deepEqual(ALLOWED_PAGES_BY_ROLE.platform_admin, [
    "Provider dashboard",
    "Administration",
    "Billing",
    "Security",
    "Notifications",
  ]);

  // Verify no duplicates per role and navigation matches allowed pages exactly
  for (const [role, allowed] of Object.entries(ALLOWED_PAGES_BY_ROLE)) {
    assert.equal(new Set(allowed).size, allowed.length, `Duplicate view in ${role}`);
    assert.equal(isPageAllowedForRole(role, getDefaultPageForRole(role)), true);
    assert.deepEqual(getNavigationForRole(role).map((item) => item.id), allowed);
  }

  // Cross-role redirects
  assert.equal(getSafePageForRole("patient", "Administration"), "Overview");
  assert.equal(getSafePageForRole("doctor", "Billing"), "Doctor workspace");
  assert.equal(getSafePageForRole("hospital_staff", "Administration"), "Provider dashboard");
  assert.equal(getSafePageForRole("hospital_admin", "Health records"), "Administration");
  assert.equal(getSafePageForRole("platform_admin", "Doctor workspace"), "Administration");
});

test("URL hygiene strips stale hashes while preserving auth paths", () => {
  assert.equal(buildCleanWorkspaceUrl("/", "", "#clinics"), "/");
  assert.equal(buildCleanWorkspaceUrl("/", "?foo=bar", "#safety"), "/?foo=bar");
  assert.equal(buildCleanWorkspaceUrl("/reset-password", "?token=abc", "#clinics"), "/reset-password?token=abc");
  assert.equal(buildCleanWorkspaceUrl("/setup/administrator", "", "#home"), "/setup/administrator");
});

test("safeHttpUrl blocks javascript and data URIs", () => {
  assert.equal(safeHttpUrl("https://www.who.int/health-topics"), "https://www.who.int/health-topics");
  assert.equal(safeHttpUrl("http://127.0.0.1:3000/docs"), "http://127.0.0.1:3000/docs");
  assert.equal(safeHttpUrl("javascript:alert(1)"), null);
  assert.equal(safeHttpUrl("data:text/html,<script>alert(1)</script>"), null);
  assert.equal(safeHttpUrl(""), null);
});

test("safeDownloadName neutralizes path traversal and control characters", () => {
  assert.equal(safeDownloadName("../../evil\r\n.pdf"), ".._.._evil__.pdf");
  assert.equal(safeDownloadName(""), "download.pdf");
});
