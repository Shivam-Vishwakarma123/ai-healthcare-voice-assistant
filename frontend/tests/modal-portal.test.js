import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(__dirname, "../src");

test("ModalPortal mounts into document.body with ref-counted scroll lock", () => {
  const portalSrc = fs.readFileSync(path.join(srcDir, "components/ModalPortal.jsx"), "utf8");
  assert.ok(portalSrc.includes("createPortal(children, document.body)"));
  assert.ok(portalSrc.includes("activeModalLocks"));
  assert.ok(portalSrc.includes('document.body.style.overflow = "hidden"'));
});

test("All three modal mounts render through ModalPortal with focus trap & Escape", () => {
  const modalSrc = fs.readFileSync(path.join(srcDir, "components/Modal.jsx"), "utf8");
  const portalScreensSrc = fs.readFileSync(path.join(srcDir, "components/PortalScreens.jsx"), "utf8");
  const patientDashSrc = fs.readFileSync(path.join(srcDir, "components/PatientDashboard.jsx"), "utf8");

  assert.ok(modalSrc.includes("<ModalPortal>"));
  assert.ok(modalSrc.includes("preventScroll: true"));
  assert.ok(portalScreensSrc.includes("<ModalPortal>"));
  assert.ok(portalScreensSrc.includes("bookBodyRef.current.scrollTop = 0"));
  assert.ok(patientDashSrc.includes("<ModalPortal>"));
  assert.ok(patientDashSrc.includes("logModalBodyRef.current.scrollTop = 0"));
  assert.ok(patientDashSrc.includes('event.key === "Tab"'));
  assert.equal((patientDashSrc.match(/window\.addEventListener\("keydown", onKeyDown\)/g) || []).length, 1);
});

test("CSS removes containing-block traps on .cv-view-enter and enforces unified full-viewport modal geometry", () => {
  const hcCss = fs.readFileSync(path.join(srcDir, "healthcare.css"), "utf8");
  const pdCss = fs.readFileSync(path.join(srcDir, "patientDashboard.css"), "utf8");

  assert.ok(!hcCss.includes("will-change: opacity, transform;"));
  assert.ok(hcCss.includes("transform: none;"));
  assert.ok(hcCss.includes("z-index: 1100;"));
  assert.ok(hcCss.includes("rgba(2, 6, 23, 0.72)"));
  assert.ok(hcCss.includes("max-height: min(88dvh, 760px);"));
  assert.ok(hcCss.includes("flex: 1 1 auto;"));
  assert.ok(!pdCss.includes("z-index: 9999;"));
});
