// C02 T10 — authentication UI: MFA routing, WebAuthn JSON, error-code mapping, API client contracts, page wiring.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { ApiError, createApiClient } from "../frontend/v2/js/api-client.mjs";
import { authErrorMessage, passkeyErrorMessage } from "../frontend/v2/js/auth-errors.mjs";
import { landingPath, matchRoute, safeReturnPath } from "../frontend/v2/js/router.mjs";
import {
  base64urlToBuffer, bufferToBase64url, creationOptionsFromJSON, credentialToJSON, requestOptionsFromJSON, webauthnSupported,
} from "../frontend/v2/js/webauthn-json.mjs";

const read = (path) => readFile(new URL(`../frontend/v2/${path}`, import.meta.url), "utf8");
const session = (overrides = {}) => ({
  principal: { public_id: "u1", email: "doctor@example.test" },
  active_role: { user_role_public_id: "ur1", role_code: "DOCTOR", role_display_name: "Medico" },
  account_context: "STAFF", csrf_token: "csrf", capabilities: [], mfa_state: "SATISFIED", mfa_methods: [], ...overrides,
});

test("C02 routes: MFA pages per context, verified login, account security for every role", () => {
  assert.deepEqual([matchRoute("/staff/mfa")?.name, matchRoute("/staff/mfa")?.role], ["mfa-challenge", "MFA"]);
  assert.equal(matchRoute("/patient/mfa/setup")?.name, "mfa-setup");
  assert.deepEqual([matchRoute("/administration/login/verified")?.name, matchRoute("/administration/login/verified")?.role], ["login-verified", "public"]);
  assert.deepEqual([matchRoute("/app/account/security")?.name, matchRoute("/app/account/security")?.role], ["account-security", "ANY"]);
  assert.equal(matchRoute("/evil/mfa"), null);
});

test("C02 a pending session lands only on its second-factor page", () => {
  assert.equal(landingPath(session({ mfa_state: "CHALLENGE" })), "/staff/mfa");
  assert.equal(landingPath(session({ mfa_state: "ENROLLMENT", account_context: "ADMINISTRATION", active_role: { role_code: "SYSADMIN" } })), "/administration/mfa/setup");
  assert.equal(landingPath(session({ mfa_state: "CHALLENGE", account_context: "PATIENT", active_role: { role_code: "PATIENT" } })), "/patient/mfa");
  assert.equal(landingPath(session()), "/app/doctor/today");
});

test("C02 return-to after a new sign-in is an exact allow-list, never a free URL", () => {
  assert.equal(safeReturnPath("/app/account/security"), "/app/account/security");
  for (const candidate of ["https://evil.example/app/account/security", "//evil.example", "/app/account/security/../x", "/app/doctor/today", "", null, "javascript:alert(1)"]) {
    assert.equal(safeReturnPath(candidate), null, String(candidate));
  }
});

test("C02 WebAuthn JSON conversion round-trips without the native parsers", () => {
  const bytes = new Uint8Array([0, 1, 2, 250, 251, 252, 253, 254, 255]);
  assert.deepEqual(new Uint8Array(base64urlToBuffer(bufferToBase64url(bytes.buffer))), bytes);
  assert.equal(bufferToBase64url(new Uint8Array([251, 255]).buffer), "-_8");
  const creation = creationOptionsFromJSON({ challenge: "AAEC", rp: { id: "localhost", name: "Salus" }, user: { id: "AQID", name: "a", displayName: "a" },
    pubKeyCredParams: [], excludeCredentials: [{ id: "BAUG", type: "public-key" }] }, {});
  assert.deepEqual([...new Uint8Array(creation.challenge)], [0, 1, 2]);
  assert.deepEqual([...new Uint8Array(creation.user.id)], [1, 2, 3]);
  assert.deepEqual([...new Uint8Array(creation.excludeCredentials[0].id)], [4, 5, 6]);
  const request = requestOptionsFromJSON({ challenge: "AAEC", rpId: "localhost", allowCredentials: [] }, {});
  assert.deepEqual(request.allowCredentials, []);
  const native = creationOptionsFromJSON({ challenge: "x" }, { parseCreationOptionsFromJSON: (json) => ({ native: json.challenge }) });
  assert.deepEqual(native, { native: "x" });
});

test("C02 credentials are serialised with rawId and the user handle the server needs", () => {
  const buffer = (...values) => new Uint8Array(values).buffer;
  const assertion = credentialToJSON({ id: "AQ", rawId: buffer(1), type: "public-key", authenticatorAttachment: "platform",
    response: { clientDataJSON: buffer(2), authenticatorData: buffer(3), signature: buffer(4), userHandle: buffer(5) },
    getClientExtensionResults: () => ({}) });
  assert.deepEqual(assertion.response, { clientDataJSON: "Ag", authenticatorData: "Aw", signature: "BA", userHandle: "BQ" });
  assert.equal(assertion.rawId, "AQ");
  const registration = credentialToJSON({ id: "AQ", rawId: buffer(1), type: "public-key",
    response: { clientDataJSON: buffer(2), attestationObject: buffer(6), getTransports: () => ["internal"] } });
  assert.deepEqual(registration.response, { clientDataJSON: "Ag", attestationObject: "Bg", transports: ["internal"] });
  assert.deepEqual(credentialToJSON({ toJSON: () => ({ native: true }) }), { native: true });
  assert.equal(webauthnSupported({ isSecureContext: false, PublicKeyCredential: {}, navigator: { credentials: { create() {}, get() {} } } }), false);
  assert.equal(webauthnSupported({ isSecureContext: true, PublicKeyCredential: {}, navigator: { credentials: { create() {}, get() {} } } }), true);
  // an IP address can never be a WebAuthn RP ID: no passkey control on IP origins (it could only fail)
  const capable = (hostname) => webauthnSupported({ isSecureContext: true, PublicKeyCredential: {}, location: { hostname }, navigator: { credentials: { create() {}, get() {} } } });
  assert.deepEqual(["127.0.0.1", "[::1]", "10.0.0.7", "localhost", "salus.example.it"].map(capable), [false, false, false, true, true]);
});

test("C02 error codes, not raw server text, decide the user message", () => {
  const error = (status, code) => new ApiError(status, { code, message: "server text" });
  assert.match(authErrorMessage(error(401, "UNAUTHENTICATED"), "login"), /Credenziali non valide/);
  assert.match(authErrorMessage(error(429, "RATE_LIMITED"), "login"), /verifica rafforzata/);
  assert.match(authErrorMessage(error(401, "MFA_CODE_INVALID"), "mfa"), /Codice non valido/);
  assert.match(authErrorMessage(error(429, "RATE_LIMITED"), "mfa"), /accedi di nuovo/);
  assert.match(authErrorMessage(error(403, "REAUTHENTICATION_REQUIRED"), "mfa"), /ultimi 10 minuti/);
  assert.match(authErrorMessage(error(409, "MFA_LAST_FACTOR"), "mfa"), /almeno un secondo fattore/);
  assert.match(authErrorMessage(error(400, "INVALID_OR_EXPIRED_TOKEN"), "reset"), /non è valido o è scaduto/);
  assert.match(authErrorMessage(error(422, "VALIDATION_ERROR"), "activate"), /15 caratteri/);
  assert.match(authErrorMessage(error(502, "UNKNOWN_ERROR"), "login"), /non è disponibile/);
  assert.match(authErrorMessage(new TypeError("Failed to fetch"), "login"), /connessione/);
  assert.doesNotMatch(authErrorMessage(error(401, "UNAUTHENTICATED"), "login"), /server text/);
  assert.match(passkeyErrorMessage({ name: "NotAllowedError" }), /annullata/);
  // browser QA 2026-12-04: a second ceremony while one is pending raised OperationError, shown as "Servizio non raggiungibile"
  assert.match(passkeyErrorMessage({ name: "OperationError" }), /già in corso/);
  assert.equal(passkeyErrorMessage(new Error("other")), null);
});

test("C02 API client survives a non-JSON error and reports the 401 code", async () => {
  const codes = [];
  const html = createApiClient({ getCsrfToken: () => "c", fetchImpl: async () => ({ ok: false, status: 502, json: async () => { throw new SyntaxError("Unexpected token <"); } }) });
  await assert.rejects(html.restore(), (error) => error instanceof ApiError && error.status === 502 && error.code === "UNKNOWN_ERROR");
  const pending = createApiClient({ getCsrfToken: () => "c", onUnauthorized: (code) => codes.push(code),
    fetchImpl: async () => ({ ok: false, status: 401, json: async () => ({ code: "MFA_REQUIRED" }) }) });
  await assert.rejects(pending.listEncounters());
  assert.deepEqual(codes, ["MFA_REQUIRED"]);
});

test("C02 API client calls the second-factor contracts with CSRF only where a session exists", async () => {
  const calls = [];
  const api = createApiClient({ getCsrfToken: () => "csrf-1", fetchImpl: async (path, init) => {
    calls.push([init.method, path, init.headers["X-CSRF-Token"], init.body ? JSON.parse(init.body) : undefined]);
    return { ok: true, status: 200, json: async () => ({ data: {} }) };
  } });
  await api.mfaVerify("TOTP", "123456");
  await api.totpEnroll("Telefono");
  await api.totpConfirm("f1", "123456");
  await api.webauthnRegistrationOptions();
  await api.webauthnRegister({ rawId: "x" }, "Chiave");
  await api.webauthnAuthenticationOptions();
  await api.webauthnVerify({ rawId: "x" });
  await api.listMfaFactors();
  await api.revokeMfaFactor("f1");
  await api.regenerateRecoveryCodes();
  await api.verifiedLoginOptions();
  await api.verifiedLogin({ email: "a", password: "b", account_context: "STAFF", method: "TOTP", code: "123456" });
  await api.resetAdminUserMfa("u2", { reasonCode: "DEVICE_LOST", identityVerified: true });
  assert.deepEqual(calls, [
    ["POST", "/api/v2/auth/mfa/verify", "csrf-1", { method: "TOTP", code: "123456" }],
    ["POST", "/api/v2/auth/mfa/totp/enroll", "csrf-1", { label: "Telefono" }],
    ["POST", "/api/v2/auth/mfa/totp/confirm", "csrf-1", { factor_public_id: "f1", code: "123456" }],
    ["POST", "/api/v2/auth/mfa/webauthn/registration/options", "csrf-1", {}],
    ["POST", "/api/v2/auth/mfa/webauthn/registration/verify", "csrf-1", { credential: { rawId: "x" }, label: "Chiave" }],
    ["POST", "/api/v2/auth/mfa/webauthn/authentication/options", "csrf-1", {}],
    ["POST", "/api/v2/auth/mfa/webauthn/authentication/verify", "csrf-1", { credential: { rawId: "x" } }],
    ["GET", "/api/v2/auth/mfa/factors", undefined, undefined],
    ["DELETE", "/api/v2/auth/mfa/factors/f1", "csrf-1", undefined],
    ["POST", "/api/v2/auth/mfa/recovery-codes", "csrf-1", {}],
    ["POST", "/api/v2/auth/login/verified/options", undefined, {}],
    ["POST", "/api/v2/auth/login/verified", undefined, { email: "a", password: "b", account_context: "STAFF", method: "TOTP", code: "123456" }],
    ["POST", "/api/v2/admin/users/u2/mfa/reset", "csrf-1", { reason_code: "DEVICE_LOST", identity_verified: true }],
  ]);
});

test("C02 the application gates pending sessions and routes MFA_REQUIRED to the second factor", async () => {
  const app = await read("js/app.mjs");
  assert.match(app, /isPendingMfa\(session\) && route\.role !== "MFA"/);  // every non-MFA route bounces a pending session
  assert.match(app, /MFA_REQUIRED/);
  assert.match(app, /mfaChallengePage|mfa-pages\.mjs/);
  assert.match(app, /accountSecurityPage/);
  assert.match(app, /sessionNotice|salus\.notice/);
});

test("C02 authentication pages: mapped errors, verified-login link, token prefill, no duplicate show-password", async () => {
  const pages = await read("js/auth-pages.mjs");
  assert.match(pages, /authErrorMessage/);
  assert.match(pages, /\/login\/verified/);
  assert.match(pages, /searchParams\.get\("token"\)|get\("token"\)/);
  assert.match(pages, /history\.replaceState/);
  assert.doesNotMatch(pages, /show_password/);
  assert.doesNotMatch(pages, /text: "Administration"/);
  const mfa = await read("js/mfa-pages.mjs");
  for (const marker of ["one-time-code", "recovery_codes", "webauthnSupported", "REAUTHENTICATION_REQUIRED", "mfa_methods", "confirmationDialog"]) {
    assert.ok(mfa.includes(marker), marker);
  }
});

test("C02 administrators can reset another account's second factor; auditors read the new events", async () => {
  const admin = await read("js/administration-pages.mjs");
  assert.match(admin, /resetAdminUserMfa/);
  assert.match(admin, /DEVICE_LOST/);
  const governance = await read("js/governance-pages.mjs");
  for (const code of ["MFA_FACTOR_ENROLLED", "MFA_FACTOR_REVOKED", "MFA_CHALLENGE_SUCCEEDED", "MFA_CHALLENGE_FAILED",
    "MFA_RECOVERY_CODE_USED", "MFA_RECOVERY_CODES_REGENERATED", "MFA_FACTORS_RESET", "LOGIN_VERIFIED_ALTERNATIVE"]) {
    assert.ok(governance.includes(`${code}:`), code);
  }
  const shells = await read("js/shells.mjs");
  assert.match(shells, /\/app\/account\/security/);
});
