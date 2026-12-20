// C10.2.1 browser component gate (tests_v2/browser_c1021_contracts.py): production modules in a real Chromium with simulated
// server answers. It is not a database proof: the sandbox lanes measure the session columns and the persisted outcomes.
// A missing Playwright runtime FAILS (set SALUS_PLAYWRIGHT_PYTHON).
import assert from "node:assert/strict";
import test from "node:test";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

async function run(name, mutant) {
  const args = [resolve(root, "tests_v2/browser_c1021_contracts.py"), "--case", name, ...(mutant ? ["--mutant", mutant] : [])];
  try {
    const { stdout } = await execute(python, args, { cwd: root, timeout: 120000, maxBuffer: 4 * 1024 * 1024, windowsHide: true });
    return { code: 0, result: JSON.parse(stdout.trim().split("\n").pop()), stderr: "" };
  } catch (error) {
    const out = String(error.stdout || "").trim().split("\n").pop();
    let result = null; try { result = JSON.parse(out); } catch { /* the runtime itself failed */ }
    return { code: error.code ?? 1, result, stderr: String(error.stderr || error.message) };
  }
}

const CASES = ["E01_MARKER", "E01_UNAUTHORIZED", "F3_NAVIGATE", "F3_INVERTED", "F3_OVERLAP", "E03_STALE_PANEL", "E03_STALE_DIALOG",
  "E03_WINDOW_409_CANCEL", "E03_WINDOW_409_RESCHEDULE", "E03_WINDOW_CLOSES_PANEL", "E03_REREAD_ERROR", "E03_STARTED",
  "E02_REASON_ENTER", "E02_CREATE_LOCK", "E02_CREATE_INFLIGHT",
  // C10.2.1 review (reviews/R01_revisione_anticipata_C10_2_1.md): R1021-01/02/03/05/06/08/12
  "E03_STALE_SLOT_DIALOG", "E03_RELOAD_DOUBLE", "E03_OWN_CHANGE", "E02_SETTLE_PANEL", "E02_CREATE_HOMONYM_VERIFY", "E02_CREATE_VERIFY_SENT",
  // final review (reviews/R02_revisione_finale_C10_2_1.md): R1021F-02 (in E02_SETTLE_PANEL), R1021F-03
  "E02_CREATE_VERIFY_FAIL"];

for (const name of CASES) {
  test(`C10.2.1 browser component ${name}`, async () => {
    const { code, result, stderr } = await run(name);
    assert.equal(result?.status, "PASS", stderr);
    assert.equal(code, 0, stderr);
  });
}

// Each mutant changes one line of a production module; the targeted case must FAIL on an assertion, not on a missing anchor.
const MUTANTS = [["M1021-TIMER", "E01_MARKER"], ["M1021-RETURN", "E01_MARKER"], ["M1021-STALE", "E03_STALE_PANEL"],
  ["M1021-SETTLED", "E02_REASON_ENTER"], ["M1021-SLOTGUARD", "E03_STALE_SLOT_DIALOG"], ["M1021-VERIFYLOCK", "E02_CREATE_LOCK"],
  ["M1021-INFLIGHT", "E02_CREATE_INFLIGHT"], ["M1021-SETTLEPANEL", "E02_SETTLE_PANEL"], ["M1021-HOMONYMRESET", "E02_CREATE_HOMONYM_VERIFY"],
  ["M1021-VERIFYFOCUS", "E02_CREATE_VERIFY_FAIL"]];
for (const [mutant, name] of MUTANTS) {
  test(`C10.2.1 mutant ${mutant} is killed by ${name}`, async () => {
    const { code, result, stderr } = await run(name, mutant);
    assert.doesNotMatch(stderr, /Mutation anchor absent/, "the mutant must apply to the production module");
    assert.notEqual(code, 0, "the mutant survived");
    assert.equal(result?.status, "FAIL", stderr);
    assert.match(stderr, /AssertionError/, stderr);
  });
}
