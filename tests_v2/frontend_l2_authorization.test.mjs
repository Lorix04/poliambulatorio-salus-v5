import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

// Lotto 2 — frontend side of MB-14 (complete nurse report list) and MB-15 (server-side guard on invalidated attachments).
const ROOT = process.env.SALUS_FE_ROOT ? new URL(`file:///${process.env.SALUS_FE_ROOT.replaceAll("\\", "/")}/`) : new URL("../frontend/v2/js/", import.meta.url);
const read = (name) => readFile(new URL(name, ROOT), "utf8");
const load = (name) => import(new URL(name, ROOT).href);

test("MB-15: an ordinary open never asks for the historical consultation; an acknowledged one says so explicitly", async () => {
  const { createApiClient } = await load("api-client.mjs");
  const calls = [];
  const api = createApiClient({ getCsrfToken: () => "csrf", fetchImpl: async (path) => {
    calls.push(path);
    return { ok: true, status: 200, blob: async () => "bytes", json: async () => ({}) };
  } });
  await api.downloadDocument("d-1");
  await api.downloadDocument("d-2", { acknowledgeInvalidated: true });
  assert.deepEqual(calls, ["/api/v2/documents/d-1/content", "/api/v2/documents/d-2/content?acknowledge_invalidated=true"]);
});

test("MB-15: the server refusal of a stale ordinary open is recognized by its error code", async () => {
  const { createApiClient } = await load("api-client.mjs");
  const { isSourceInvalidated } = await load("clinical-projections.mjs");
  const api = createApiClient({ getCsrfToken: () => "csrf", fetchImpl: async () => ({
    ok: false, status: 409, json: async () => ({ code: "DOCUMENT_SOURCE_INVALIDATED", message: "x", details: {} }) }) });
  const error = await api.downloadDocument("d-3").catch((e) => e);
  assert.equal(isSourceInvalidated(error), true);
  assert.equal(isSourceInvalidated({ code: "RESOURCE_NOT_FOUND" }), false);
  assert.equal(isSourceInvalidated(undefined), false);
});

test("MB-15 / MB-14: the nurse panel reads every page, acknowledges only invalidated groups and reloads on a stale open", async () => {
  const pages = await read("nurse-pages.mjs");
  const panel = pages.slice(pages.indexOf("function nurseReportDocuments"), pages.indexOf("export function nurseEncounterPage"));
  // MB-14: no silent truncation at the first page of 25 reports, both when loading and when re-checking
  assert.doesNotMatch(panel, /api\.listReports\(1, 25/);
  assert.equal((panel.match(/collectAllPages\(\(page, size\) => api\.listReports\(page, size, encounter\.public_id\)\)/g) || []).length, 2);
  // MB-15: the acknowledgement follows the group shown to the nurse, never a blanket flag
  assert.match(panel, /api\.downloadDocument\(doc\.public_id, \{ acknowledgeInvalidated: group\.invalidated \}\)/);
  // a server refusal (stale page) re-renders the panel with its warnings and opens nothing
  const refusal = panel.match(/if \(isSourceInvalidated\(error\)\) \{([\s\S]*?)\n\s*\}/);
  assert.ok(refusal, "server refusal branch present");
  assert.match(refusal[1], /await load\(\);/);
  assert.doesNotMatch(refusal[1], /window\.open/);
});

test("Review C-F2: the draft view reloads on a stale open, like the final view", async () => {
  const doctor = await read("doctor-pages.mjs");
  const draftView = doctor.slice(doctor.indexOf("function doctorDraftReport"), doctor.indexOf("function doctorInvalidatedReport("));
  // R01 (RV-R01-01 F5): the reload goes through closed(), which first offers unsaved text to be copied. Behaviour with and
  // without unsaved text: browser case SOURCE_INVALIDATED of frontend_r01_report_draft.test.mjs.
  assert.match(draftView, /const onSourceInvalidated = \(\) => closed\(/);
  assert.equal(draftView.match(/reportDocumentRows\(api, ?(?:report|fresh), ?\{ onSourceInvalidated \}\)/g)?.length, 2);
  assert.match(draftView, /await refreshAfterWrite\(reload, message\);/);
});

test("Review C-F1: the nurse empty state speaks of this access, not of the patient's whole history", async () => {
  const pages = await read("nurse-pages.mjs");
  assert.ok(pages.includes("Nessuna rilevazione registrata in questo accesso."));
  assert.ok(!pages.includes("Nessuna rilevazione precedente visibile."));
});

test("MB-15: the doctor views acknowledge only inside the invalidated report view and reload on a stale open", async () => {
  const doctor = await read("doctor-pages.mjs");
  const rows = doctor.slice(doctor.indexOf("function reportDocumentRows"), doctor.indexOf("function doctorUploadForm"));
  assert.match(rows, /function reportDocumentRows\(api, report, \{ acknowledgeInvalidated = false, onSourceInvalidated = null \} = \{\}\)/);
  assert.match(rows, /api\.downloadDocument\(row\.public_id, \{ acknowledgeInvalidated \}\)/);
  assert.match(rows, /isSourceInvalidated\(error\)/);
  const invalidatedView = doctor.slice(doctor.indexOf("function doctorInvalidatedReport("), doctor.indexOf("function doctorInvalidatedReportWithNew"));
  assert.match(invalidatedView, /reportDocumentRows\(api, report, \{ acknowledgeInvalidated: true \}\)/);
  const finalView = doctor.slice(doctor.indexOf("function doctorFinalReport"));
  assert.match(finalView, /reportDocumentRows\(api, ?report, ?\{ onSourceInvalidated: reload \}\)/);
});
