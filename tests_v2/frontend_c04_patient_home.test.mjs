// C04 D1: time-of-day greeting in Rome time (C031-BL-P1), the Patient's own name in the header (C04-F11) and a
// heading present at mount so the tab title is not "Salus · Salus" (C04-F12).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { patientGreeting } from "../frontend/v2/js/patient-logic.mjs";
import { displayName, initials } from "../frontend/v2/js/components.mjs";

const rome = (hhmm) => Date.parse(`2026-12-07T${hhmm}:00+01:00`);

test("the greeting follows the time of day in Rome and uses the first name", () => {
  assert.equal(patientGreeting(rome("02:20"), "Alba"), "Buonasera, Alba");
  assert.equal(patientGreeting(rome("08:00"), "Alba"), "Buongiorno, Alba");
  assert.equal(patientGreeting(rome("15:00"), "Alba Maria"), "Buon pomeriggio, Alba");
  assert.equal(patientGreeting(rome("21:00"), null), "Buonasera");
});

test("the header names the patient, not the e-mail", () => {
  const session = { principal: { email: "patient.78c3e011@demo.example.com" }, patient: { display_name: "Alba Esempio", first_name: "Alba" } };
  assert.equal(displayName(session), "Alba Esempio");
  assert.equal(initials(displayName(session)), "AE");
  assert.equal(displayName({ principal: { email: "x@example.com" }, patient: { display_name: null } }), "x@example.com");
});

test("the home renders its heading at mount, greeting from the session", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
  assert.equal(source.includes("`Buongiorno${"), false);
  assert.match(source, /patientGreeting\(/);
  assert.match(source, /session\?\.patient\?\.first_name/);
});
