// C04 D8 (C04-F22/F36): the Patient profile validates contacts with the server rules, says when nothing changed,
// explains failures, guards unsaved edits and no longer shows a status badge that nothing computes.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { profileChanges, profileFieldErrors, profileSaveFailure } from "../frontend/v2/js/patient-logic.mjs";

test("field rules mirror PATCH /patients/me (app/v2/patients/api.py OwnProfileUpdate)", () => {
  assert.deepEqual(profileFieldErrors({ email: "mario.rossi@example.com", phone: "+39 06 1234-567", address: "" }), {});
  assert.deepEqual(profileFieldErrors({ email: " ", phone: "", address: "" }), { email: "Inserisci l’e-mail: serve per l’accesso al portale." });
  assert.match(profileFieldErrors({ email: "two@@example.com" }).email, /non è valida/);
  assert.match(profileFieldErrors({ email: "a@b.it", phone: "chiamami" }).phone, /cifre/);
  assert.match(profileFieldErrors({ email: "a@b.it", phone: "---" }).phone, /cifre/);
});

test("only real changes count, with the server normalization", () => {
  const row = { email: "a@b.it", phone: null, address: "Roma" };
  assert.deepEqual(profileChanges(row, { email: " a@b.it ", phone: "  ", address: "Roma " }), []);
  assert.deepEqual(profileChanges(row, { email: "a@b.it", phone: "+39 06", address: "" }), ["phone", "address"]);
});

test("save failures are explained", () => {
  assert.match(profileSaveFailure({ status: 422, code: "VALIDATION_ERROR" }), /Controlla/);
  assert.match(profileSaveFailure(new TypeError("Failed to fetch")), /connessione/);
  assert.match(profileSaveFailure({ name: "TimeoutError" }), /connessione/);
  assert.match(profileSaveFailure({ status: 404 }), /segreteria/);
  assert.match(profileSaveFailure({ status: 503 }), /Riprova/);
});

test("the profile page uses the rules, guards unsaved edits and shows no static status badge", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
  assert.equal(source.includes("Dati di contatto aggiornati"), false);
  assert.match(source, /export function patientProfile\(\{ portal, setLeaveGuard \}\)/);
  assert.match(source, /setLeaveGuard\?\.\(\(\) => dirty\(\)\)/);
  assert.match(source, /profileFieldErrors\(/);
  assert.match(source, /Nessuna modifica da salvare/);
  assert.match(source, /profileSaveFailure\(error\)/);
  assert.match(source, /autocomplete: "email"/);
});
