import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

// MB-09 (C01.2): the authorized NURSE must distinguish the attachments of an invalidated report from clinically valid
// ones before opening them, with the approved warning. No new permission: the existing encounter-scoped report API.
const ROOT = process.env.SALUS_FE_ROOT ? new URL(`file:///${process.env.SALUS_FE_ROOT.replaceAll("\\", "/")}/`) : new URL("../frontend/v2/js/", import.meta.url);
const read = (name) => readFile(new URL(name, ROOT), "utf8");
const projections = () => import(new URL("clinical-projections.mjs", ROOT).href);
const WARNING = "Documento invalidato. Non deve essere utilizzato per assumere decisioni cliniche.";

test("MB-09: report attachments are grouped per report, invalidated ones flagged, drafts excluded", async () => {
  const { reportDocumentGroups, INVALIDATED_DOCUMENT_WARNING } = await projections();
  assert.equal(INVALIDATED_DOCUMENT_WARNING, WARNING);
  const doc = (id) => ({ public_id: id, kind: "CLINICAL", status: "AVAILABLE" });
  const groups = reportDocumentGroups([
    { public_id: "r-eie", status: "ENTERED_IN_ERROR", versions: [{ version_no: 1, status: "FINAL", documents: [doc("d-old")] }] },
    { public_id: "r-final", status: "FINAL", versions: [{ version_no: 1, status: "FINAL", documents: [doc("d-ok")] }] },
    { public_id: "r-draft", status: "DRAFT", versions: [{ version_no: 1, status: "DRAFT", documents: [doc("d-draft")] }] },
    { public_id: "r-amended", status: "AMENDED", versions: [
      { version_no: 1, status: "FINAL", documents: [doc("d-v1")] },
      { version_no: 2, status: "AMENDED", documents: [doc("d-v2")] }] },
    { public_id: "r-amended-eie", status: "ENTERED_IN_ERROR", versions: [
      { version_no: 1, status: "FINAL", documents: [doc("d-x1")] },
      { version_no: 2, status: "AMENDED", documents: [doc("d-x2")] }] },
    { public_id: "r-draft-eie", status: "ENTERED_IN_ERROR", versions: [{ version_no: 1, status: "DRAFT", documents: [doc("d-dx")] }] },
    { public_id: "r-empty", status: "FINAL", versions: [{ version_no: 1, status: "FINAL", documents: [] }] },
  ]);
  assert.deepEqual(groups.map((g) => [g.report.public_id, g.invalidated, g.documents.map((d) => d.public_id)]), [
    ["r-final", false, ["d-ok"]],
    ["r-amended", false, ["d-v1", "d-v2"]],
    ["r-eie", true, ["d-old"]],
    ["r-amended-eie", true, ["d-x1", "d-x2"]],   // every version of an invalidated report is flagged
  ]);
  assert.equal(groups[2].documents[0].version_no, 1);
  assert.deepEqual(reportDocumentGroups(undefined), []);
});

test("MB-09 review F2/F5: the group view links the warning and the attachment label to every action", async () => {
  const { reportDocumentGroupView, INVALIDATED_DOCUMENT_WARNING } = await projections();
  const doc = (id, version_no) => ({ public_id: id, version_no });
  const invalid = reportDocumentGroupView({ invalidated: true, documents: [doc("a", 1), doc("b", 2)] }, "g7");
  assert.equal(invalid.warning, INVALIDATED_DOCUMENT_WARNING);
  assert.equal(invalid.warningId, "g7-warning");
  assert.deepEqual(invalid.rows.map((r) => [r.label, r.action, r.describedBy]), [
    ["Allegato 1 · versione 1", "Apri documento invalidato", "g7-doc-1 g7-warning"],
    ["Allegato 2 · versione 2", "Apri documento invalidato", "g7-doc-2 g7-warning"],
  ]);
  assert.ok(invalid.rows.every((r) => r.describedBy.split(" ").includes(invalid.warningId)));
  const valid = reportDocumentGroupView({ invalidated: false, documents: [doc("c", 1)] }, "g8");
  assert.equal(valid.warning, null);
  assert.equal(valid.warningId, null);
  assert.deepEqual(valid.rows.map((r) => [r.labelId, r.action, r.describedBy]), [["g8-doc-1", "Apri", "g8-doc-1"]]);
});

test("MB-09 review F1: a report invalidated after loading is never opened without its warning", async () => {
  const { mayOpenWithoutRefresh } = await projections();
  assert.equal(mayOpenWithoutRefresh({ invalidated: false }, "FINAL"), true);
  assert.equal(mayOpenWithoutRefresh({ invalidated: false }, "AMENDED"), true);
  assert.equal(mayOpenWithoutRefresh({ invalidated: false }, "ENTERED_IN_ERROR"), false);  // stale: re-render first
  assert.equal(mayOpenWithoutRefresh({ invalidated: false }, undefined), false);           // report no longer visible
  assert.equal(mayOpenWithoutRefresh({ invalidated: true }, "ENTERED_IN_ERROR"), true);    // warning already shown
  const pages = await read("nurse-pages.mjs");
  const panel = pages.slice(pages.indexOf("function nurseReportDocuments"), pages.indexOf("export function nurseEncounterPage"));
  // the status is re-checked through the audit-free list projection before a valid-looking attachment is opened
  assert.match(panel, /mayOpenWithoutRefresh\(/);
  assert.ok(panel.indexOf("mayOpenWithoutRefresh(") < panel.indexOf("api.downloadDocument("));
  assert.match(panel, /reportDocumentGroupView\(/);
  // a static warning is not an assertive live region on page load (F6)
  assert.match(panel, /setAttribute\("role", "note"\)/);
});

test("MB-09 re-review D2-D3: a refused open never downloads; the notice also fits a report no longer visible", async () => {
  const pages = await read("nurse-pages.mjs");
  const panel = pages.slice(pages.indexOf("function nurseReportDocuments"), pages.indexOf("export function nurseEncounterPage"));
  // D2: the refusal branch re-renders, notifies and returns BEFORE any download call
  const refusal = panel.match(/if \(!mayOpenWithoutRefresh\(group, latest\)\) \{([\s\S]*?)\n\s*\}/);
  assert.ok(refusal, "refusal branch present");
  assert.match(refusal[1], /await load\(\);/);
  assert.match(refusal[1], /\breturn;/);
  assert.doesNotMatch(refusal[1], /downloadDocument/);
  // the re-check matches the clicked report by its public id
  assert.match(panel, /find\(\(row\) => row\.public_id === group\.report\.public_id\)\?\.status/);
  // D3: the notice also fits a report that is no longer visible (ended assignment), without asserting a status change
  assert.ok(panel.includes("Documento non più disponibile o stato del referto cambiato: verifica le avvertenze prima di aprire un documento."));
  // the opened tab keeps "noopener" (D4 is a documented limitation, not a code change)
  assert.match(panel, /window\.open\(url, "_blank", "noopener"\)/);
});

test("MB-09: the nurse workspace shows report attachments with the approved warning before any download", async () => {
  const pages = await read("nurse-pages.mjs");
  assert.match(pages, /import \{[^}]*reportDocumentGroups[^}]*\} from "\.\/clinical-projections\.mjs"/);
  // only an assignment that can read reports (CLINICAL_RECORD) gets the panel; the server stays the authority
  assert.match(pages, /task_scope === "CLINICAL_RECORD"/);
  // Lotto 2 / MB-14 supersedes the C01.2 first-page read (1, 25): every authorized page is collected
  assert.match(pages, /collectAllPages\(\(page, size\) => api\.listReports\(page, size, encounter\.public_id\)\)/);
  assert.match(pages, /api\.getReport\(/);
  assert.match(pages, /api\.downloadDocument\(/);
  // texts, labels and ARIA links come from the tested view model (reportDocumentGroupView); the panel renders the
  // warning element as a child placed before the list of rows, and every button carries the view's description
  const panel = pages.slice(pages.indexOf("function nurseReportDocuments"), pages.indexOf("export function nurseEncounterPage"));
  assert.match(panel, /alertBox\(view\.warning, "danger"\)/);
  assert.match(panel, /warning\.id = view\.warningId/);
  assert.match(panel, /text: row\.action, "aria-describedby": row\.describedBy/);
  assert.match(panel, /h\("span", \{ id: row\.labelId, text: row\.label \}\)/);
  assert.match(panel, /warning, h\("ul", \{\}, \.\.\.rows\)/);   // child order: title, warning, rows
  assert.ok(panel.includes('statusBadge("ENTERED_IN_ERROR")'));
  // read-only: no upload, amendment or report mutation from the nurse workspace
  for (const forbidden of ["uploadDocument", "changeReport", "createReport"]) assert.ok(!pages.includes(forbidden), forbidden);
});

test("MB-09: the doctor view uses the same approved warning text", async () => {
  const doctor = await read("doctor-pages.mjs");
  assert.ok(doctor.includes(WARNING) || doctor.includes("INVALIDATED_DOCUMENT_WARNING"));
});
