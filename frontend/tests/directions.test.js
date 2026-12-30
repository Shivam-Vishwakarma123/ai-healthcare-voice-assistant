import assert from "node:assert/strict";
import test from "node:test";

import { formatHospitalPostal, resolveDirectionsUrl } from "../src/utils/directions.js";

test("resolveDirectionsUrl prefers explicit safe directions_url", () => {
  const url = resolveDirectionsUrl({
    directions_url: "https://www.google.com/maps/dir/?api=1&destination=23.259900,77.412600",
    google_maps_directions_url: "https://www.google.com/maps/search/?api=1&query=fallback",
  });
  assert.equal(url, "https://www.google.com/maps/dir/?api=1&destination=23.259900,77.412600");
});

test("resolveDirectionsUrl rejects unsafe schemes and falls back to coords or hospital search", () => {
  const fromCoords = resolveDirectionsUrl({
    directions_url: "javascript:alert(1)",
    latitude: 26.9124,
    longitude: 75.7873,
  });
  assert.equal(fromCoords, "https://www.google.com/maps/dir/?api=1&destination=26.912400,75.787300");

  const fromAddress = resolveDirectionsUrl({
    name: "Null Coords Hospital",
    address: "101 Main Rd",
    city: "Bhopal",
    state: "Madhya Pradesh",
    pin_code: "462001",
    latitude: null,
    longitude: null,
  });
  assert.ok(fromAddress.startsWith("https://www.google.com/maps/search/?api=1&query="));
  assert.ok(fromAddress.includes("Null%20Coords%20Hospital"));
  assert.ok(fromAddress.includes("462001"));
});

test("resolveDirectionsUrl returns null for independent doctor with no location", () => {
  const url = resolveDirectionsUrl({
    full_name: "Dr. Independent",
    hospital_id: null,
    hospital_name: null,
    city: null,
    address: null,
    latitude: null,
    longitude: null,
  });
  assert.equal(url, null);
  assert.equal(formatHospitalPostal({ hospital: { postal_code: "302001" } }), "302001");
});
