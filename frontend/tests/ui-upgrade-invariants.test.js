import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(__dirname, "../src");

test("Loaders.jsx exports required skeleton, progress, spinner, and thinking components", () => {
  const loadersSrc = fs.readFileSync(path.join(srcDir, "components/Loaders.jsx"), "utf8");
  for (const name of [
    "export function TopProgressBar",
    "export function InlineSpinner",
    "export function SkeletonBlock",
    "export function SkeletonMetricGrid",
    "export function SkeletonDirectoryGrid",
    "export function SkeletonRowList",
    "export function PageLoader",
    "export function SkeletonLoader",
    "export function ThinkingIndicator",
  ]) {
    assert.ok(loadersSrc.includes(name), `Loaders.jsx must export ${name}`);
  }
});

test("ToastProvider.jsx supports 4000ms/5500ms durations, pause-on-hover/focus, countdown bar, and ARIA live regions", () => {
  const toastSrc = fs.readFileSync(path.join(srcDir, "components/ToastProvider.jsx"), "utf8");
  assert.match(toastSrc, /success:\s*4000/);
  assert.match(toastSrc, /info:\s*4000/);
  assert.match(toastSrc, /warning:\s*5500/);
  assert.match(toastSrc, /error:\s*5500/);
  assert.ok(toastSrc.includes("onMouseEnter"), "Toast must pause on mouse enter");
  assert.ok(toastSrc.includes("onMouseLeave"), "Toast must resume on mouse leave");
  assert.ok(toastSrc.includes("onFocus"), "Toast must pause on focus");
  assert.ok(toastSrc.includes("onBlur"), "Toast must resume on blur");
  assert.ok(toastSrc.includes("cv-toast-progress-fill"), "Toast must render countdown progress bar");
  assert.ok(toastSrc.includes("cv-toast-action"), "Toast must support optional action button");
  assert.ok(toastSrc.includes('aria-live={toast.type === "error" ? "assertive" : "polite"}'));
});

test("App.jsx preserves mobile drawer Escape/backdrop dismissal and focus trapping", () => {
  const appSrc = fs.readFileSync(path.join(srcDir, "App.jsx"), "utf8");
  assert.ok(appSrc.includes("sidebarRef"), "App.jsx must attach ref to sidebar drawer");
  assert.ok(appSrc.includes("hamburgerRef"), "App.jsx must restore focus to hamburger trigger");
  assert.ok(appSrc.includes('event.key === "Escape"'), "Drawer must dismiss on Escape");
  assert.ok(appSrc.includes('event.key === "Tab"'), "Drawer must trap Tab focus on mobile");
  assert.ok(appSrc.includes("TopProgressBar"), "App.jsx must render TopProgressBar");
  assert.ok(appSrc.includes("PageLoader"), "App.jsx must render PageLoader while loading account");
});

test("healthcare.css enforces responsive toast positioning, modal viewport bounds, reduced motion, and touch targets", () => {
  const css = fs.readFileSync(path.join(srcDir, "healthcare.css"), "utf8");
  assert.ok(css.includes("z-index: 1200;"), "Toast region must sit at z-index 1200");
  assert.ok(css.includes("width: min(380px, calc(100vw - 2rem));"), "Desktop toast width must fit viewport");
  assert.ok(css.includes("@media (max-width: 639px)"), "Mobile toast breakpoint must be defined");
  assert.ok(css.includes("max-height: min(88dvh, 760px);") || css.includes("max-height: calc(100dvh - 2rem);"), "Modals must constrain height to viewport");
  assert.ok(css.includes("color: var(--cv-danger-fg);"), "Emergency pill must use danger foreground token for contrast");
  assert.ok(css.includes("cv-top-progress-bar"), "Top progress bar styles must be present");
  assert.ok(css.includes("cv-skeleton-shimmer"), "Skeleton shimmer animation must be present");
  assert.ok(css.includes("cv-thinking-indicator"), "Thinking indicator styles must be present");
  assert.ok(css.includes("@media (prefers-reduced-motion: reduce)"), "Reduced motion must be respected");
});
