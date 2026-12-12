// C05.1 BR-02, option C (user decision): when no definitive current value exists, the Doctor still sees
// «Nessun valore definitivo corrente» and, separately, «Ultimo valore valido — Storico». The historical value is
// never current, never feeds indicators/calculations, and is never built from invalidated, preliminary,
// superseded or invalidated-encounter values. Q-F05 stays as decided.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { currentObservations, lastValidHistoricalValue, missingCurrentValues, summaryObservations } from "../frontend/v2/js/clinical-projections.mjs";

let seq = 0;
const obs = (status, effective, extra = {}) => ({
  public_id: `o${++seq}`, code: "8480-6", display: "Pressione sistolica", value_type: "QUANTITY",
  value_numeric: String(100 + seq), unit_code: "mm[Hg]", effective_at: effective, recorded_at: effective, status,
  is_current: status !== "ENTERED_IN_ERROR", superseded_by_public_id: null, encounter_invalidated: false, ...extra,
});
// server order: most recent first
const desc = (...rows) => rows.sort((a, b) => new Date(b.effective_at) - new Date(a.effective_at));
const lastValidFor = (rows) => { const [missing] = missingCurrentValues(rows); return missing ? lastValidHistoricalValue(rows, missing) : undefined; };

test("BR-02: a current definitive value means no notice and no historical block", () => {
  const rows = desc(obs("FINAL", "2026-11-08T10:00:00Z"), obs("FINAL", "2026-11-07T10:00:00Z"));
  assert.equal(missingCurrentValues(rows).length, 0);
  assert.equal(lastValidFor(rows), undefined);
});

test("BR-02: last value invalidated with a valid predecessor → the predecessor, as history", () => {
  const valid = obs("FINAL", "2026-11-07T10:00:00Z");
  const rows = desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), valid);
  assert.equal(lastValidFor(rows).public_id, valid.public_id);
});

test("BR-02: several consecutive invalidations reach back to the last valid value", () => {
  const valid = obs("FINAL", "2026-11-05T10:00:00Z");
  const rows = desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), obs("ENTERED_IN_ERROR", "2026-11-07T10:00:00Z"),
    obs("ENTERED_IN_ERROR", "2026-11-06T10:00:00Z"), valid, obs("FINAL", "2026-11-01T10:00:00Z"));
  assert.equal(lastValidFor(rows).public_id, valid.public_id);
});

test("BR-02: no valid predecessor → null (the UI says so, nothing is invented)", () => {
  assert.equal(lastValidFor(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"))), null);
  // other parameters never stand in for this one
  const other = obs("FINAL", "2026-11-01T10:00:00Z", { code: "8462-4", display: "Pressione diastolica" });
  assert.equal(lastValidFor(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), other)), null);
});

test("BR-02: a preliminary value is never the last valid value", () => {
  const valid = obs("FINAL", "2026-11-05T10:00:00Z");
  const rows = desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), obs("PRELIMINARY", "2026-11-07T10:00:00Z"), valid);
  assert.equal(lastValidFor(rows).public_id, valid.public_id);
  assert.equal(lastValidFor(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), obs("PRELIMINARY", "2026-11-07T10:00:00Z"))), null);
});

test("BR-02: a correction counts; the superseded original and an invalidated correction never do", () => {
  const original = obs("FINAL", "2026-11-05T10:00:00Z");
  const correction = obs("CORRECTED", "2026-11-05T10:00:00Z", { recorded_at: "2026-11-05T11:00:00Z", replaces_public_id: original.public_id });
  original.superseded_by_public_id = correction.public_id; original.is_current = false;
  assert.equal(lastValidFor(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), correction, original)).public_id, correction.public_id);
  // ADR-037: invalidating the correction does not restore the original
  const invalidatedCorrection = { ...correction, status: "ENTERED_IN_ERROR", is_current: false };
  assert.equal(lastValidFor(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), invalidatedCorrection, original)), null);
});

test("BR-02: values from an invalidated encounter (or no longer current) are never the last valid value", () => {
  const fromInvalidated = obs("FINAL", "2026-11-06T10:00:00Z", { encounter_invalidated: true, is_current: false });
  const valid = obs("FINAL", "2026-11-04T10:00:00Z");
  assert.equal(lastValidFor(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), fromInvalidated, valid)).public_id, valid.public_id);
  const notCurrent = obs("FINAL", "2026-11-06T10:00:00Z", { is_current: false });
  assert.equal(lastValidFor(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), notCurrent)), null);
});

test("BR-02: revocation / concurrent update — the block is recomputed only from the rows of the latest read", () => {
  const valid = obs("FINAL", "2026-11-05T10:00:00Z");
  const first = desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), valid);
  assert.equal(lastValidFor(first).public_id, valid.public_id);
  // after a reload the valid value is gone (invalidated by a colleague, or access narrowed): no stale carry-over
  const second = desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), { ...valid, status: "ENTERED_IN_ERROR", is_current: false });
  assert.equal(lastValidFor(second), null);
  assert.equal(lastValidFor([]), undefined);
});

test("BR-02: the historical value never enters the current projection or the missing list", () => {
  const valid = obs("FINAL", "2026-11-05T10:00:00Z");
  const rows = desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), valid);
  const input = JSON.stringify(rows);
  const before = JSON.stringify({ current: currentObservations(rows), missing: missingCurrentValues(rows) });
  assert.equal(lastValidHistoricalValue(rows, missingCurrentValues(rows)[0]).public_id, valid.public_id);
  assert.equal(JSON.stringify({ current: currentObservations(rows), missing: missingCurrentValues(rows) }), before);
  assert.equal(JSON.stringify(rows), input);  // input untouched
});

test("BR-02: the Doctor notice keeps the Q-F05 text and adds a separate, labelled history block", async () => {
  // C05.2 A01.w: the notice text moved to the shared clinical-projections.mjs (missingValueNotice), used by doctor-pages.
  const source = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8")
    + await readFile(new URL("../frontend/v2/js/clinical-projections.mjs", import.meta.url), "utf8");
  assert.match(source, /Nessun valore definitivo corrente per/);
  assert.match(source, /Ultimo valore valido — Storico/);
  assert.match(source, /lastValidHistoricalValue\(/);
  assert.match(source, /non è il valore corrente/);
});

test("BR-02: the summary «current» list never shows an older value of a parameter without a current definitive value", () => {
  const older = obs("FINAL", "2026-11-05T10:00:00Z");
  const heart = obs("FINAL", "2026-11-06T10:00:00Z", { code: "8867-4", display: "Frequenza cardiaca" });
  const rows = desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), heart, older);
  assert.ok(currentObservations(rows).some((row) => row.public_id === older.public_id));  // the raw projection still lists it
  assert.deepEqual(summaryObservations(rows, 2).map((row) => row.public_id), [heart.public_id]);
  // with a newer definitive value the parameter is current again and is listed normally
  const fresh = obs("FINAL", "2026-11-09T10:00:00Z");
  assert.deepEqual(summaryObservations(desc(fresh, ...rows), 2).map((row) => row.public_id), [fresh.public_id, heart.public_id]);
});

test("BR-02: the Doctor summary uses the filtered projection", async () => {
  const source = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.match(source, /const latest = summaryObservations\(dossier\.observations, 2\)/);
});

test("CS-C051-01: a newer preliminary value stays in the summary, marked, while the older definitive value is hidden", () => {
  // ADR-037 §8: preliminary values are always shown and marked; only the older value must not look current.
  const older = obs("FINAL", "2026-11-05T10:00:00Z");
  const preliminary = obs("PRELIMINARY", "2026-11-09T10:00:00Z");
  const rows = desc(preliminary, obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), older);
  assert.deepEqual(summaryObservations(rows).map((row) => row.public_id), [preliminary.public_id]);
  // a preliminary value OLDER than the invalidated one is not a candidate for «current» either
  const stalePreliminary = obs("PRELIMINARY", "2026-11-04T10:00:00Z");
  assert.deepEqual(summaryObservations(desc(obs("ENTERED_IN_ERROR", "2026-11-08T10:00:00Z"), stalePreliminary)), []);
});

test("CS-C051-01/08: no «Nessun parametro disponibile» next to a notice, and the absence statement is scoped to the data", async () => {
  const source = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.match(source, /nessun valore valido precedente nei dati disponibili per/);
  assert.match(source, /latest\.length \|\| missing\.length/);
});
