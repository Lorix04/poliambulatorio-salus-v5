// C04.1 F09: own password change and own sessions on the shared «Sicurezza account» page (all 7 roles).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";
import { passwordChangeProblem, passwordErrorMessage, sessionRowView } from "../frontend/v2/js/account-security-logic.mjs";

const error = (status, code) => Object.assign(new Error(code), { status, code });

function recordingClient(payload = { data: { csrf_token: "new" } }, status = 200) {
  const calls = [];
  const fetchImpl = async (path, init) => {
    calls.push({ path, init });
    return { ok: status < 400, status, json: async () => payload, headers: new Map() };
  };
  return { calls, api: createApiClient({ fetchImpl, getCsrfToken: () => "csrf-1" }) };
}

test("the API client sends the password change with CSRF and returns the rotated session", async () => {
  const { calls, api } = recordingClient();
  const session = await api.changePassword("vecchia", "nuova");
  assert.deepEqual(session, { csrf_token: "new" });
  assert.equal(calls[0].path, "/api/v2/auth/password/change");
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.headers["X-CSRF-Token"], "csrf-1");
  assert.deepEqual(JSON.parse(calls[0].init.body), { current_password: "vecchia", new_password: "nuova" });
});

test("the API client lists, ends one and ends all other own sessions", async () => {
  const { calls, api } = recordingClient({ data: { items: [] } });
  await api.listOwnSessions();
  await api.revokeOwnSession("a/b");
  await api.revokeOtherSessions();
  assert.deepEqual(calls.map((c) => [c.init.method, c.path]), [
    ["GET", "/api/v2/auth/sessions"],
    ["DELETE", "/api/v2/auth/sessions/a%2Fb"],
    ["POST", "/api/v2/auth/sessions/revoke-others"],
  ]);
  assert.equal(calls[1].init.headers["X-CSRF-Token"], "csrf-1");
  assert.equal(calls[2].init.headers["X-CSRF-Token"], "csrf-1");
});

test("cross-field problems are explained before sending", () => {
  assert.equal(passwordChangeProblem({ current: "a".repeat(15), next: "b".repeat(15), confirm: "c".repeat(15) }), "Le due password nuove non coincidono.");
  assert.equal(passwordChangeProblem({ current: "a".repeat(15), next: "a".repeat(15), confirm: "a".repeat(15) }), "La nuova password deve essere diversa da quella attuale.");
  assert.equal(passwordChangeProblem({ current: "a".repeat(15), next: "b".repeat(15), confirm: "b".repeat(15) }), null);
});

test("server errors of the password change become clear Italian messages", () => {
  assert.equal(passwordErrorMessage(error(422, "CURRENT_PASSWORD_INVALID")), "La password attuale non è corretta.");
  assert.match(passwordErrorMessage(error(429, "RATE_LIMITED")), /Troppi tentativi/);
  assert.match(passwordErrorMessage(error(422, "VALIDATION_ERROR")), /almeno 15 caratteri/);
  assert.match(passwordErrorMessage(error(409, "INVALID_STATE_TRANSITION")), /diversa da quella attuale/);
  assert.match(passwordErrorMessage(error(403, "REAUTHENTICATION_REQUIRED")), /ultimi 10 minuti/);
  assert.match(passwordErrorMessage(error(0, "NETWORK")), /non raggiungibile/);
});

test("a session row shows only what Salus records and never invents a device or a place", () => {
  const view = sessionRowView({ public_id: "p", created_at: "2026-12-07T09:00:00Z", last_seen_at: "2026-12-07T10:30:00Z",
    idle_expires_at: "2026-12-07T11:30:00Z", absolute_expires_at: "2026-12-08T09:00:00Z", current: true, mfa_pending: false });
  assert.equal(view.title, "Sessione corrente");
  assert.equal(view.canRevoke, false);
  assert.ok(view.lines.some((line) => line.startsWith("Avviata il")));
  assert.ok(view.lines.some((line) => line.startsWith("Ultima attività")));
  assert.doesNotMatch(JSON.stringify(view), /dispositivo|browser|Roma|Milano|IP/i);
  const other = sessionRowView({ public_id: "q", created_at: "2026-12-07T08:00:00Z", last_seen_at: "2026-12-07T08:05:00Z",
    idle_expires_at: "2026-12-07T09:05:00Z", absolute_expires_at: "2026-12-08T08:00:00Z", current: false, mfa_pending: true });
  assert.equal(other.title, "Altra sessione");
  assert.equal(other.canRevoke, true);
  assert.ok(other.lines.includes("In attesa del secondo fattore"));
});

test("C04.1 QA: native DOM calls on the security page never receive a null child (rendered as the text «null»)", () => {
  const cards = readFileSync(new URL("../frontend/v2/js/account-security-cards.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(cards, /\.(append|replaceChildren|prepend)\([^;]*\? null :/);
});

test("C04.1 QA: the close-all confirmation agrees in number («Verrà chiusa 1 sessione»)", () => {
  const cards = readFileSync(new URL("../frontend/v2/js/account-security-cards.mjs", import.meta.url), "utf8");
  assert.match(cards, /Verrà chiusa 1 sessione\./);
  assert.doesNotMatch(cards, /Verranno chiuse \$\{others\.length === 1/);
});
