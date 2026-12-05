// C02.1 — external review closure, frontend side: administrator re-confirmation before an assisted MFA reset
// (C02-EXT-01) and the rotated CSRF token after a completed second factor (C02-EXT-02).
import assert from "node:assert/strict";
import test from "node:test";

import { ApiError, createApiClient } from "../frontend/v2/js/api-client.mjs";
import { authErrorMessage, sessionNotice } from "../frontend/v2/js/auth-errors.mjs";
import { safeReturnPath } from "../frontend/v2/js/router.mjs";
import { browserContract } from "./browser_contract_test.mjs";

const USER = "3f1c2a4e-8b7d-4c6a-9e5f-1a2b3c4d5e6f";

test("C02.1 the assisted reset sends the reason and the administrator's identity attestation", async () => {
  const calls = [];
  const api = createApiClient({ getCsrfToken: () => "csrf-1", fetchImpl: async (path, init) => {
    calls.push([init.method, path, init.headers["X-CSRF-Token"], JSON.parse(init.body)]);
    return { ok: true, status: 204, json: async () => ({}) };
  } });
  await api.resetAdminUserMfa(USER, { reasonCode: "FACTOR_COMPROMISED", identityVerified: true });
  assert.deepEqual(calls, [["POST", `/api/v2/admin/users/${USER}/mfa/reset`, "csrf-1",
    { reason_code: "FACTOR_COMPROMISED", identity_verified: true }]]);
});

test("C02.1 after signing in again an administrator returns only to an exact user page", () => {
  assert.equal(safeReturnPath(`/administration/users/${USER}`), `/administration/users/${USER}`);
  assert.equal(safeReturnPath("/app/account/security"), "/app/account/security");
  for (const candidate of [`/administration/users/${USER}/assignment`, `/administration/users/${USER}/`, `/administration/users/${USER}?x=1`,
    `//evil.example/administration/users/${USER}`, `https://evil.example/administration/users/${USER}`, "/administration/users/u1",
    `/administration/users/${USER.toUpperCase()}`, `/administration/users/${USER}#x`, "/administration/users/", "/administration"]) {
    assert.equal(safeReturnPath(candidate), null, candidate);
  }
});

test("C02.1 the administrator is told why the reset needs a new sign-in and where it returns", () => {
  const stale = new ApiError(403, { code: "REAUTHENTICATION_REQUIRED", message: "server text" });
  assert.match(authErrorMessage(stale, "adminReset"), /reimpostare il secondo fattore/);
  assert.match(authErrorMessage(stale, "adminReset"), /ultimi 10 minuti/);
  const store = new Map();
  globalThis.sessionStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) };
  try {
    sessionNotice.remember("reauthAdmin");
    const [text, tone] = sessionNotice.take();
    assert.match(text, /scheda dell’utente/);
    assert.equal(tone, "info");
    assert.equal(sessionNotice.take(), null);  // one-shot
  } finally { delete globalThis.sessionStorage; }
});

test("C02.1 reset panel: attestation required, stale session leads to a focused sign-in-again action (real Chromium)", async () => {
  await browserContract("C021.1");
});

test("C02.1 first enrolment adopts the rotated session and CSRF before showing the recovery codes (real Chromium)", async () => {
  await browserContract("C021.2");
});

test("C02.1 account security: a stale session on a sensitive action is announced once by the focused sign-in-again action (real Chromium)", async () => {
  await browserContract("C021.3");
});
