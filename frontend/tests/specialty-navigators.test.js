import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(__dirname, "../src");

test("VoiceAssistant loads Specialty Care Navigators honestly labeled as non-diagnostic guides", () => {
  const src = fs.readFileSync(path.join(srcDir, "components/VoiceAssistant.jsx"), "utf8");
  assert.ok(src.includes("/assistant/specialists"));
  assert.ok(src.includes("specialist_id: selectedSpecialistId"));
  assert.ok(src.includes("Specialty Care Navigators"));
  assert.ok(src.includes("Non-diagnostic intake guide"));
  assert.ok(src.includes("14416"));
  assert.ok(!/AI Doctor|AI Cardiologist/i.test(src));
});
