// C04.1 F34: a PATIENT account without an ACTIVE portal link gets a clear message, only after the credentials (and the
// second factor) were verified by the server (403 PORTAL_ACCESS_UNAVAILABLE). A wrong password keeps the generic text.
import test from "node:test";
import assert from "node:assert/strict";
import { authErrorMessage } from "../frontend/v2/js/auth-errors.mjs";

const error = (status, code) => Object.assign(new Error(code), { status, code });
const PORTAL = "Accesso al portale non disponibile. Il tuo account non è attualmente abilitato al portale paziente. Contatta la struttura per ricevere assistenza.";

test("the portal-unavailable denial has its own message on every sign-in path", () => {
  for (const operation of ["login", "verified", "mfa"]) {
    assert.equal(authErrorMessage(error(403, "PORTAL_ACCESS_UNAVAILABLE"), operation), PORTAL, operation);
  }
});

test("a wrong password still gets the generic message, which never mentions the portal link", () => {
  const generic = authErrorMessage(error(401, "UNAUTHENTICATED"), "login");
  assert.doesNotMatch(generic, /portale|abilitato/);
});
