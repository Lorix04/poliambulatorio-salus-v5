// C04.2 F34 / ADR-046: Reception relinks the patient's own previous portal account. The card offers "Ricollega account
// precedente" only when the server says the action applies (portal_access.relink_available); a first-time invitation is not
// offered at the same time (it could not activate: the e-mail already belongs to the previous account). The server re-checks.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { portalAccessView, portalFailure } from "../frontend/v2/js/reception-logic.mjs";
import { createPatientPortalController } from "../frontend/v2/js/patient-portal.mjs";

const active = { status: "ACTIVE", email: "paziente@example.test" };

test("a revoked access with a relinkable previous account offers the relink, not a new first-time invitation", () => {
  const view = portalAccessView({ status: "REVOKED", invitation_expires_at: null, relink_available: true }, active);
  assert.equal(view.canRelink, true);
  assert.equal(view.relinkLabel, "Ricollega account precedente");
  assert.equal(view.canInvite, false);
  assert.match(view.detail, /ricollegare l’account usato in precedenza/);
});

test("a revoked access without a relinkable account keeps the first-time invitation and no relink", () => {
  const view = portalAccessView({ status: "REVOKED", invitation_expires_at: null, relink_available: false }, active);
  assert.equal(view.canRelink, false);
  assert.equal(view.relinkLabel, null);
  assert.equal(view.canInvite, true);
});

test("a pending relink is reissued with the relink action and can still be withdrawn", () => {
  for (const status of ["INVITED", "INVITATION_EXPIRED"]) {
    const view = portalAccessView({ status, invitation_expires_at: "2026-09-03T05:30:00Z", relink_available: true }, active);
    assert.equal(view.canRelink, true, status);
    assert.equal(view.relinkLabel, "Reinvia ricollegamento", status);
    assert.equal(view.canInvite, false, status);
    assert.equal(view.revokeLabel, "Ritira invito", status);
  }
});

test("the relink follows the same patient preconditions as the invitation (active patient with an e-mail)", () => {
  const blocked = portalAccessView({ status: "REVOKED", relink_available: true }, { status: "ACTIVE", email: null });
  assert.equal(blocked.canRelink, false);
  assert.match(blocked.inviteBlocked, /indirizzo e-mail/);
  assert.equal(portalAccessView({ status: "ACTIVE", relink_available: false }, active).canRelink, false);
});

test("relink failures are explained by action", () => {
  assert.match(portalFailure({ status: 409 }, "relink"), /Ricollegamento non disponibile/);
  assert.match(portalFailure({ status: 404 }, "relink"), /non è più attivo o non è disponibile/);
  assert.match(portalFailure({ status: 403 }, "relink"), /autorizzazione/);
});

test("the controller posts the relink with the desk identity-check reason", async () => {
  const calls = [];
  const controller = createPatientPortalController({ api: { relinkPatientPortal: async (...args) => { calls.push(args); return { payload: { data: {} } }; } } });
  await controller.relink("pa1", "IDENTITY_VERIFIED_AT_DESK");
  assert.deepEqual(calls, [["pa1", "IDENTITY_VERIFIED_AT_DESK"]]);
  const client = readFileSync(new URL("../frontend/v2/js/api-client.mjs", import.meta.url), "utf8");
  assert.match(client, /relinkPatientPortal: \(publicId, reasonCode\) => request\(`\/api\/v2\/patients\/\$\{publicId\}\/portal-link\/relink`/);
});

test("the patient detail asks to confirm the identity check before relinking", () => {
  const pages = readFileSync(new URL("../frontend/v2/js/reception-pages.mjs", import.meta.url), "utf8");
  assert.match(pages, /view\?\.canRelink/);
  assert.match(pages, /portal\.relink\(id, "IDENTITY_VERIFIED_AT_DESK"\)/);
  assert.match(pages, /verificato l’identità del paziente/);
  assert.match(pages, /portalFailure\(error, "relink"\)/);
});

test("a relink redemption refused for reusing the previous password tells the patient what to do", async () => {
  // ADR-046 D3: the relink token sets a NEW password (reset policy); the server answers 409 INVALID_STATE_TRANSITION
  // both for the reused password and for a link that is no longer relinkable. The copy must cover both, not blame the code.
  const { authErrorMessage } = await import("../frontend/v2/js/auth-errors.mjs");
  const message = authErrorMessage({ status: 409, code: "INVALID_STATE_TRANSITION" }, "activate");
  assert.match(message, /password diversa/);
  assert.match(message, /nuovo invito/);
});

test("a revocation refused because the access changed meanwhile says so and reloads the card", () => {
  // C04.2 DB review L36 row 4: the server answers 409 when an activation committed between its unlocked read and its locks;
  // the generic «check the connection» text would be wrong. Same handling as the relink: close, explain, reload.
  const message = portalFailure({ status: 409 }, "revoke");
  assert.match(message, /appena cambiato/);
  assert.match(message, /aggiornata/);
  const pages = readFileSync(new URL("../frontend/v2/js/reception-pages.mjs", import.meta.url), "utf8");
  assert.match(pages, /portal\.revoke\(id, "PATIENT_REQUESTED"\); \}\s*catch \(error\) \{[^}]*error\.status === 404 \|\| error\.status === 409\)[^}]*portalFailure\(error, "revoke"\)[^}]*await load\(\)/);
});
