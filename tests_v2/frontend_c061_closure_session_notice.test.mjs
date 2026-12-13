// C06.1 closure (user decision on BQ-06, EXT-C061-01/02/03, CS-7, IR-3): unsent Nurse values are never kept or offered back
// after a session expiry. The login page states that the values not recorded must be verified and entered again.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { sessionNotice } from "../frontend/v2/js/auth-errors.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const source = (path) => readFile(resolve(root, path), "utf8");

function withSessionStorage(run) {
  const items = new Map();
  const previous = globalThis.sessionStorage;
  globalThis.sessionStorage = { getItem: (k) => items.get(k) ?? null, setItem: (k, v) => items.set(k, String(v)), removeItem: (k) => items.delete(k) };
  try { return run(items); } finally { globalThis.sessionStorage = previous; }
}

test("the expiry notice with unsent Nurse values asks to verify and enter them again, once, and stores no value", () => withSessionStorage((items) => {
  sessionNotice.remember("expiredUnsent");
  assert.deepEqual([...items.values()], ["expiredUnsent"]);           // only the kind of the notice, never a clinical value
  const [text, tone] = sessionNotice.take();
  assert.equal(tone, "warning");
  assert.match(text, /sessione è scaduta o è stata chiusa/i);                // review R11 F3: also a revoked session
  assert.match(text, /potrebbero non essere stati registrati/);           // review R11 F4: never a certainty
  assert.match(text, /non sono stati conservati/);
  assert.match(text, /verificali di nuovo e inseriscili/);
  assert.equal(sessionNotice.take(), null);                           // one-shot
  assert.equal(items.size, 0);
}));

test("the generic expiry notice is unchanged", () => withSessionStorage(() => {
  sessionNotice.remember("expired");
  assert.deepEqual(sessionNotice.take(), ["La sessione è scaduta o è stata chiusa. Accedi di nuovo per continuare.", "warning"]);
}));

test("both session-expiry paths of the app choose the notice from the values on screen", async () => {
  const app = await source("frontend/v2/js/app.mjs");
  // Review R11 F2: evaluated once, synchronously, when the 401 arrives (before any asynchronous step of the MFA path).
  assert.match(app, /onUnauthorized: \(code\) => \{\n(?:\s*\/\/[^\n]*\n)*\s+const unsent = hasUnsentNurseValues\(\);/);   // first statement
  assert.equal(app.match(/hasUnsentNurseValues\(\)/g).length, 1);
  const choices = app.match(/sessionNotice\.remember\(unsent \? "expiredUnsent" : "expired"\)/g) || [];
  assert.equal(choices.length, 2, "MFA_REQUIRED and plain 401 paths");
  assert.doesNotMatch(app, /sessionNotice\.remember\("expired"\)/);
  assert.doesNotMatch(app, /NurseDraft/);
});

test("the Nurse editor keeps no draft, no restore path and no token-lifetime window for clinical values", async () => {
  const nurse = await source("frontend/v2/js/nurse-pages.mjs");
  for (const banned of [/unsentDraft/, /restoreDraft/, /keepDraft/, /savedHalfText/, /OPERATION_KEY_MAX_AGE_MS/, /ripristinat/i, /localStorage|sessionStorage|indexedDB/]) {
    assert.doesNotMatch(nurse, banned, String(banned));
  }
  // EXT-C061-01: only the two halves of the pressure are tracked as pressure halves.
  assert.match(nurse, /if \(item\.key === "systolic" \|\| item\.key === "diastolic"\) \{ savedInPartialRequest\.add\(item\.key\); savedPressureValue\.set\(item\.key, item\.submittedValue\); \}/);
});
