// C10.1 C10-D6 (withdrawn by the external audit EXT-C10-03): canonicalJson in audit-registry.mjs must produce the bytes of
// the server's json.dumps(items, sort_keys=True, separators=(",", ":")) (app/v2/audit/service.py). Parity test only: the
// serialization is not changed. Python is the interpreter on PATH (the frontend lane venv); a missing Python FAILS.
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";

const { canonicalJson } = await import("../frontend/v2/js/audit-registry.mjs");
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

function serverBytes(value) {
  const script = "import json,sys; v=json.loads(sys.stdin.buffer.read().decode('utf-8')); sys.stdout.write(json.dumps(v, sort_keys=True, separators=(',', ':')))";
  return execFileSync(python, ["-I", "-c", script], { input: JSON.stringify(value), encoding: "utf8", windowsHide: true });
}

const CASES = {
  "U+007F alone": "\u007f",
  "accent and U+007F in an object": { b: "caffè\u007f", a: 1 },
  "code points 0..255": Array.from({ length: 256 }, (_, code) => String.fromCharCode(code)),
  "astral character (surrogate pair)": ["\u{1F600}", "x\u{10FFFF}"],
  "audit-like rows": [{ public_id: "00000000-0000-4000-8000-000000000001", event_code: "AUDIT_EXPORT_CREATED", metadata: { reason_code: "VERIFICA_ACCESSI", count: 2 }, outcome: "SUCCESS", occurred_at: "2026-12-19T17:00:00+00:00" }],
};

for (const [name, value] of Object.entries(CASES)) {
  test(`C10-D6 canonicalJson matches the server serialization: ${name}`, () => {
    assert.equal(canonicalJson(value), serverBytes(value));
  });
}

test("C10-D6 the U+007F text is the 8-byte escaped form on both sides", () => {
  assert.equal(canonicalJson("\u007f"), '"\\u007f"');
  assert.equal(canonicalJson("\u007f").length, 8);
});
