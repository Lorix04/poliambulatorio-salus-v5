// C09-D/E: Auditor register and export. A missing Playwright runtime FAILS.
import assert from "node:assert/strict";
import test from "node:test";
import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

async function contract(name) {
  try {
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c09_auditor_contracts.py"), "--case", name], { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C09 contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

for (const [key, title] of [
  ["LIST_ROME", "date and time are those of the clinic, whatever the time zone of the browser"],
  ["DETAIL", "the detail separates the technical data and never shows an unknown metadata"],
  ["FILTERS_COMBINED", "combined filters reach the server as they are shown"],
  ["FILTERS_REACHABLE", "only the events the perimeter can return are offered"],
  ["INVALID_RANGE", "an error belongs to its field and sends nothing"],
  ["PAGING", "the next pages stay on the reading of the first one; refresh reads again"],
  ["PAGING_KEEPS_THE_FILTER", "the instant of the reading never widens the chosen period"],
  ["EMPTY", "an empty register and an empty search are told apart"],
  ["LIST_ERROR", "a failed reading can be repeated and offers no export"],
  ["EXPORT_SENDING", "RV9-3: the dialog holds while the export is sent, one request only"],
  ["EXPORT_DONE", "the saved file is the answer of the server, with its fingerprint recomputed"],
  ["EXPORT_LIMIT", "an export that stops at the limit is declared incomplete"],
  ["EXPORT_MISMATCH", "a file whose fingerprint differs is not saved"],
  ["EXPORT_OUTCOMES", "every failure says what is certain and nothing is sent again"],
  ["EXPORT_RECEIVED_NOT_SAVED", "an answer that arrived is never told as missing"],
  ["EXPORT_DIFFERS_FROM_THE_LIST", "the reader knows when the file is not the list on the page"],
  ["KEYBOARD_AND_NAMES", "focus, names and hints of the controls"],
  ["STALE_FOCUS_INTENT", "an abandoned page change never takes the focus"],
  ["EXPORT_REASON", "no export without a valid reason"],
  ["EXPORT_AFTER_LEAVING", "a late answer does not save a file on another page"],
  ["NOTIFICATIONS", "the empty notifications page says why it is empty"],
  ["REFLOW", "ten widths without horizontal scrolling"],
]) test(`C09 ${key}: ${title}`, () => contract(key));

test("C09: the canonical form is the one of the server (json.dumps, sorted keys, ASCII)", async () => {
  const { canonicalJson, manifestMatches } = await import("../frontend/v2/js/audit-registry.mjs");
  // Expected text written by Python 3.12: json.dumps(value, sort_keys=True, separators=(",", ":"))
  const value = [{ b: String.fromCodePoint(0xe8, 0x7f, 0x2028, 0x1f600, 0x22, 0x5c, 0x0a, 0x09, 0x01, 0x2f), a: { z: null, y: 1, x: true }, C: [] }];
  assert.equal(canonicalJson(value).replaceAll(String.fromCharCode(0x5c), "~"), '[{"C":[],"a":{"x":true,"y":1,"z":null},"b":"~u00e8~u007f~u2028~ud83d~ude00~"~~~n~t~u0001/"}]');   // ~ stands for the backslash
  assert.equal(await manifestMatches({ items: [], manifest: { row_count: 0, sha256: "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945" } }), true);
  assert.equal(await manifestMatches({ items: [{}], manifest: { row_count: 1, sha256: "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945" } }), false);
  const crypto = Object.getOwnPropertyDescriptor(globalThis, "crypto");
  Object.defineProperty(globalThis, "crypto", { value: undefined, configurable: true });
  try {   // a browser without WebCrypto: not computed, never told as matching
    assert.equal(await manifestMatches({ items: [], manifest: { row_count: 0, sha256: "x" } }), null);
    assert.equal(await manifestMatches({ items: [{}], manifest: { row_count: 0, sha256: "x" } }), false);
  } finally { Object.defineProperty(globalThis, "crypto", crypto); }
});

test("C09: every event code the server can write, and every resource type, has an Italian name", async () => {
  const { auditEvents, targetName } = await import("../frontend/v2/js/governance-pages.mjs");
  const writer = await readFile(resolve(root, "app/v2/identity/audit.py"), "utf8");
  const codes = [...writer.slice(writer.indexOf("IDENTITY_AUDIT_CODES"), writer.indexOf("AUDIT_OUTCOMES")).matchAll(/^\s+"([A-Z_]+)",/gm)].map((match) => match[1]);
  assert.ok(codes.length > 80, String(codes.length));
  assert.deepEqual(codes.filter((code) => !auditEvents[code]), []);
  for (const type of ["Location", "Room", "Practitioner", "PractitionerRole", "PractitionerService", "ProfessionalCredential", "StaffMember", "HealthcareService", "Specialty", "Organization", "PrivacyNoticeVersion",
    "CareRelationship", "AvailabilityTemplate", "AvailabilityException", "ClosureDay", "ScheduleBlock", "PatientAccountLink", "ClinicalCode", "EncounterParticipant", "UserRole"]) assert.notEqual(targetName(type), type, type);
});

// RV-C09-09-4: the real router, not a fake holder. A hold that brings its own sentence (the export) replaces the generic one,
// which sends the reader to a history the Auditor does not have; a hold without it keeps the generic sentence.
test("C09: the router asks the question of the export, not the generic one", async () => {
  const { createRouter } = await import("../frontend/v2/js/router.mjs");
  const ask = async (text) => {
    const handlers = new Map(), routes = [], prompts = [];
    const windowRef = { location: { pathname: "/app/auditor/exports", origin: "https://salus.test" },
      confirm: (message) => { prompts.push(message); return false; },
      addEventListener: (name, handler) => handlers.set(name, handler), removeEventListener: (name) => handlers.delete(name),
      document: { addEventListener() {}, removeEventListener() {} },
      history: { state: {}, replaceState(state, _, path) { this.state = state; windowRef.location.pathname = path; },
        pushState(state, _, path) { this.replaceState(state, _, path); }, go() {} } };
    const router = createRouter({ windowRef, onRoute: (_, context) => routes.push(context) });
    await router.start();
    const release = routes.at(-1).holdLeave("", text);
    assert.equal(router.navigate("/app/auditor/audit"), false);
    release(); router.destroy();
    return prompts.join("\n");
  };
  const exporting = await ask("L’esportazione è in corso. Uscire non annulla la richiesta: il file non sarà salvato.");
  assert.match(exporting, /file non sarà salvato/); assert.doesNotMatch(exporting, /storico/);
  assert.match(await ask(""), /controlla lo storico/);
});
