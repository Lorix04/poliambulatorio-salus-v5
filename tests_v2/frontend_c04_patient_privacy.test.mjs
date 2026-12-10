// C04 D9: the Patient privacy page shows what the API returns (consent state and access-log role and activity),
// never invented purposes; the Reception consent card is paginated server-side (PD-11).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { accessRowView, consentRowView, PURPOSE_NOTE } from "../frontend/v2/js/patient-privacy-logic.mjs";
import { consentView } from "../frontend/v2/js/reception-logic.mjs";

const consent = (over = {}) => ({ public_id: "c1", notice_version: "2026.1", status: "GRANTED", decision: "GRANTED",
  purpose_code: "REMINDERS", collection_channel: "IN_PERSON", reason_code: null, recorded_at: "2026-11-02T10:00:00Z",
  current: true, superseded: false, ...over });

test("consent state comes from the API current/superseded flags, never from the decision alone", () => {
  assert.deepEqual(
    [consentRowView(consent()), consentRowView(consent({ current: false })), consentRowView(consent({ current: false, superseded: true }))]
      .map((row) => [row.decision, row.state]),
    [["Acconsento", "In vigore"], ["Acconsento", "Sostituita da una decisione successiva"], ["Acconsento", "Rettificata"]]);
  assert.equal(consentRowView(consent({ decision: "WITHDRAWN", status: "WITHDRAWN" })).decision, "Non acconsento");
  assert.equal(consentRowView(consent({ status: "CORRECTED" })).note, "Registrazione di rettifica");
});

test("the purpose is the recorded code, with the notice version; no invented description", () => {
  const row = consentRowView(consent());
  assert.equal(row.purpose, "REMINDERS");
  assert.equal(row.notice, "Informativa 2026.1");
  assert.match(PURPOSE_NOTE, /codice registrato/);
});

test("access log rows show the role and the activity returned by the API", () => {
  const view = (actor_role, event_code) => accessRowView({ occurred_at: "2026-12-07T01:00:00Z", actor_role, event_code });
  assert.deepEqual([view("DOCTOR", "DOSSIER_READ").subject, view("DOCTOR", "DOSSIER_READ").activity],
    ["Medico", "Consultazione della documentazione clinica"]);
  assert.equal(view("RECEPTION", "PATIENT_RECORD_READ").activity, "Consultazione dei dati anagrafici");
  assert.equal(view("NURSE", "REPORT_READ").activity, "Consultazione di un referto");
  assert.equal(view("HEALTH_MANAGER", "DOCUMENT_DOWNLOAD").activity, "Download di un documento");
  // the Patient's own reads are labelled, never hidden (PAT-SEC-03 / C04-F24)
  // C04.2 F49 adaptation: «Tu» requires the server's `own` flag (identity), not the role alone
  const own = accessRowView({ occurred_at: "2026-12-07T01:00:00Z", actor_role: "PATIENT", event_code: "REPORT_READ", own: true });
  assert.deepEqual([own.subject, own.own], ["Tu", true]);
  // unknown values fall back to neutral text, never to an invented purpose
  assert.deepEqual([view("FUTURE_ROLE", "FUTURE_EVENT").subject, view("FUTURE_ROLE", "FUTURE_EVENT").activity],
    ["Personale autorizzato", "Accesso ai dati"]);
});

test("the privacy page no longer reads fields the API never returns", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  for (const missing of ["purpose_label", "purpose_description", "row.actor_type", "row.purpose ||", "Consultazione dati assistenziali"]) {
    assert.equal(source.includes(missing), false, missing);
  }
  assert.match(source, /consentRowView/);
  assert.match(source, /accessRowView/);
});

test("Reception consent card describes the server page instead of a truncated history", () => {
  const record = (id) => consent({ public_id: id, superseded: false });
  const view = consentView({ current: [record("a")], history: [record("b"), record("c")], history_total: 7,
    history_page: 2, history_page_size: 2 });
  assert.deepEqual([view.history.length, view.page, view.hasPrevious, view.hasNext], [2, 2, true, true]);
  assert.equal(view.historyNote, "Registrazioni 3–4 di 7");
  // page 1 is the newest records, so the C03.1 wording (tests_v2/frontend_c031_reception.test.mjs F34) stays true
  const newest = consentView({ current: [], history: [record("x"), record("y")], history_total: 7, history_page: 1, history_page_size: 2 });
  assert.deepEqual([newest.hasPrevious, newest.hasNext, newest.historyNote], [false, true, "Sono mostrate le 2 registrazioni più recenti di 7."]);
  const last = consentView({ current: [], history: [record("z")], history_total: 7, history_page: 4, history_page_size: 2 });
  assert.deepEqual([last.hasNext, last.historyNote], [false, "Registrazione 7 di 7"]);
  const single = consentView({ current: [], history: [record("a")], history_total: 1, history_page: 1, history_page_size: 25 });
  assert.deepEqual([single.hasPrevious, single.hasNext, single.historyNote], [false, false, null]);
});
