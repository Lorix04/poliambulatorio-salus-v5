// C05.1 §12: cross-role Low findings left by C05 — C05-XR-01 (Patient report joins lines), C05-XR-02 (Auditor shows raw
// codes for the Doctor's clinical events) and RV-5 (a repeated identical status message may not be re-announced).
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("XR-01: the Patient report keeps the Doctor's line breaks as separate paragraphs", async () => {
  const { parseReportBody } = await import("../frontend/v2/js/patient-pages.mjs");
  const sections = parseReportBody("Anamnesi\nRiga uno\nRiga due\n\nConclusioni\nTerapia:\n- farmaco A");
  assert.deepEqual(sections, [
    { title: "Anamnesi", lines: ["Riga uno", "Riga due"] },
    { title: "Conclusioni", lines: ["Terapia:", "- farmaco A"] },
  ]);
  assert.deepEqual(parseReportBody(""), [{ title: "Esito", lines: ["Contenuto non disponibile."] }]);
  assert.deepEqual(parseReportBody("Solo testo"), [{ title: "Esito", lines: ["Solo testo"] }]);
  const source = await read("../frontend/v2/js/patient-pages.mjs");
  assert.match(source, /\(section\.lines\.length \? section\.lines : \["Non disponibile\."\]\)\.map\(\(line\) => h\("p", \{ text: line \}\)\)/);
  assert.doesNotMatch(source, /section\.text/);
});

const DOCTOR_EVENTS = ["ENCOUNTER_STARTED", "ENCOUNTER_COMPLETED", "ENCOUNTER_ENTERED_IN_ERROR", "ENCOUNTER_PARTICIPANT_ASSIGNED",
  "ENCOUNTER_PARTICIPANT_ENDED", "OBSERVATION_CREATED", "OBSERVATION_CORRECTED", "OBSERVATION_ENTERED_IN_ERROR",
  "CLINICAL_ASSERTION_CREATED", "DOSSIER_READ", "REPORT_DRAFT_CREATED", "REPORT_DRAFT_UPDATED", "REPORT_AMENDED",
  "REPORT_ENTERED_IN_ERROR", "REPORT_READ", "DOCUMENT_UPLOADED", "DOCUMENT_DOWNLOAD", "APPOINTMENT_CANCELLED"];

test("XR-02: every Doctor clinical event has an Italian label for the Auditor (no raw codes)", async () => {
  const source = await read("../frontend/v2/js/governance-pages.mjs");
  const block = source.slice(source.indexOf("const auditEvents"), source.indexOf("});", source.indexOf("const auditEvents")));
  for (const code of DOCTOR_EVENTS) assert.match(block, new RegExp(`\\b${code}:'[^']+'`), `missing label for ${code}`);
});

test("RV-5: a repeated identical message is re-announced after the live region was emptied", async () => {
  const { announceStatus } = await import("../frontend/v2/js/doctor-logic.mjs");
  const region = { textContent: "Bozza salvata." };
  const queue = [];
  const schedule = (fn, delay) => { queue.push({ fn, delay }); return queue.length; };
  const cancel = (id) => { queue[id - 1].fn = () => {}; };
  announceStatus(region, "Bozza salvata.", { schedule, cancel });
  assert.equal(region.textContent, "", "the region is emptied first, in a separate task");
  assert.ok(queue[0].delay > 0);
  // a newer announcement cancels the pending one: the last message wins
  announceStatus(region, "Referto finalizzato.", { schedule, cancel });
  for (const item of queue) item.fn();
  assert.equal(region.textContent, "Referto finalizzato.");
  const source = await read("../frontend/v2/js/doctor-pages.mjs");
  // R01-BL-17: the same call, now in the helper that checks the page again; both outcome functions use it, none writes directly.
  assert.match(source, /const announceFrom = \(page, message\) => announceStatus\(document\.querySelector\("#route-status"\), message,/);
  for (const name of ["settleAfterWrite", "showOutcomeOnTop"]) assert.match(source.split(`function ${name}(`)[1].split("\n}")[0], /announceFrom\(page, /, name);
  assert.doesNotMatch(source, /#route-status"\)\??\.textContent\s*=/);
});
