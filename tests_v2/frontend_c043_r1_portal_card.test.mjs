// C04.3 R1: a relink still pending while the previous account can no longer be relinkable. The server refuses both
// resends (409), so the card must show the real state, must not offer "Reinvia invito" or "Reinvia ricollegamento", must
// explain what Reception can do, and must keep "Ritira invito". After a 409 the message is chosen on the refreshed state.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { portalAccessView, portalConflictNotice, portalFailure } from "../frontend/v2/js/reception-logic.mjs";

const active = { status: "ACTIVE", email: "paziente@example.test" };
const expires = "2026-09-03T05:30:00Z";

test("a pending relink whose account is no longer relinkable offers only the withdrawal, with an explanation", () => {
  for (const status of ["INVITED", "INVITATION_EXPIRED"]) {
    const view = portalAccessView({ status, invitation_expires_at: expires, relink_available: false, relink_pending: true }, active);
    assert.equal(view.canInvite, false, status);
    assert.equal(view.canRelink, false, status);
    assert.equal(view.relinkLabel, null, status);
    assert.equal(view.canRevoke, true, status);
    assert.equal(view.revokeLabel, "Ritira invito", status);
    assert.equal(view.relinkBlocked, true, status);
    assert.match(view.label, /Ricollegamento/, status);
    assert.match(view.detail, /non è più possibile ricollegare l’account precedente/i, status);
    assert.match(view.detail, /Ritira l’invito/, status);
    assert.doesNotMatch(view.detail, /@|e-mail del|altro paziente/, status); // nothing about the account or other patients
  }
});

test("a relinkable pending relink keeps the reissue and the withdrawal", () => {
  const view = portalAccessView({ status: "INVITED", invitation_expires_at: expires, relink_available: true, relink_pending: true }, active);
  assert.deepEqual([view.canInvite, view.canRelink, view.relinkLabel, view.revokeLabel, Boolean(view.relinkBlocked)],
    [false, true, "Reinvia ricollegamento", "Ritira invito", false]);
});

test("a first-time pending invitation keeps the resend of the invitation", () => {
  const view = portalAccessView({ status: "INVITED", invitation_expires_at: expires, relink_available: false, relink_pending: false }, active);
  assert.deepEqual([view.canInvite, view.canRelink, view.revokeLabel, Boolean(view.relinkBlocked)], [true, false, "Ritira invito", false]);
  assert.equal(view.label, "Invito inviato");
});

test("the withdrawal is still offered when the patient is no longer active or has no e-mail", () => {
  const portal = { status: "INVITED", invitation_expires_at: expires, relink_available: false, relink_pending: true };
  for (const patient of [{ status: "DECEASED", email: "x@example.test" }, { status: "ACTIVE", email: null }]) {
    const view = portalAccessView(portal, patient);
    assert.deepEqual([view.canInvite, view.canRelink, view.canRevoke], [false, false, true]);
  }
});

test("a 409 is explained on the refreshed state, not with a generic guess", () => {
  const blocked = portalAccessView({ status: "INVITED", invitation_expires_at: expires, relink_available: false, relink_pending: true }, active);
  for (const action of ["invite", "relink"]) {
    const text = portalConflictNotice(action, blocked);
    assert.match(text, /^Non è più possibile ricollegare l’account precedente/, action); // the notice title already names the action
    assert.match(text, /La scheda è stata aggiornata\.$/, action);
    assert.match(text, /Ritira l’invito/, action);
    assert.doesNotMatch(text, /accesso attivo oppure non ha un indirizzo e-mail/, action);
  }
  // any other refreshed state keeps the existing explanation of the action
  const activeView = portalAccessView({ status: "ACTIVE", relink_available: false, relink_pending: false }, active);
  assert.equal(portalConflictNotice("invite", activeView), portalFailure({ status: 409 }, "invite"));
  assert.equal(portalConflictNotice("relink", null), portalFailure({ status: 409 }, "relink"));
});

test("the patient detail chooses the 409 message after reloading, and offers no action the refreshed card refuses", () => {
  const pages = readFileSync(new URL("../frontend/v2/js/reception-pages.mjs", import.meta.url), "utf8");
  assert.match(pages, /error\.status === 409 \? \(view\) => portalConflictNotice\("invite", view\)/);
  assert.match(pages, /error\.status === 409 \? \(view\) => portalConflictNotice\("relink", view\)/);
  assert.match(pages, /typeof outcome\.text === "function" \? outcome\.text\(portalAccessView\(patient\.portal_access, patient\)\)/);
});
