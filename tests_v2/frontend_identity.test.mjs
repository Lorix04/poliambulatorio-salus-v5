import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { ApiError, createApiClient } from "../frontend/v2/js/api-client.mjs";
import { createIdentityController } from "../frontend/v2/js/identity-controller.mjs";
import { createSessionStore } from "../frontend/v2/js/session-store.mjs";

const session = {
  principal: { public_id: "u1", email: "user@example.test" },
  active_role: { user_role_public_id: "ur1", role_code: "PATIENT", role_display_name: "Paziente" },
  account_context: "PATIENT",
  csrf_token: "csrf-memory-only",
  capabilities: ["appointment.search"],
};

test("capability-aware UI state follows only the active session context", () => {
  const store = createSessionStore();
  assert.equal(store.hasCapability("appointment.search"), false);
  store.setSession(session);
  assert.equal(store.hasCapability("appointment.search"), true);
  assert.equal(store.hasCapability("identity.user.manage"), false);
  store.clearAll();
  assert.equal(store.hasCapability("appointment.search"), false);
});

test("session restore and logout update only the in-memory store", async () => {
  const store = createSessionStore();
  const calls = [];
  const controller = createIdentityController({
    store,
    api: { restore: async () => session, logout: async () => calls.push("logout") },
  });
  assert.equal(await controller.restore(), true);
  assert.equal(store.snapshot().session.principal.email, "user@example.test");
  await controller.logout();
  assert.equal(store.snapshot().session, null);
  assert.deepEqual(calls, ["logout"]);
});

test("single-role login sends the required account context", async () => {
  const store = createSessionStore();
  let submit;
  const api = {
    login: async (payload) => {
      submit = payload;
      return session;
    },
  };
  const controller = createIdentityController({ api, store });
  const result = await controller.login(
    "user@example.test", "secret password value", "PATIENT",
  );
  assert.equal(submit.password, "secret password value");
  assert.equal(submit.account_context, "PATIENT");
  assert.equal(result.active_role.role_code, "PATIENT");
  assert.equal(store.snapshot().session.active_role.role_code, "PATIENT");
});

test("terminal login failure leaves no session", async () => {
  const store = createSessionStore();
  const api = { login: async () => { throw new ApiError(401, { code: "UNAUTHENTICATED" }); } };
  const controller = createIdentityController({ api, store });
  await assert.rejects(
    controller.login("x@example.test", "secret password value", "STAFF"),
  );
  assert.equal(store.snapshot().session, null);
});

test("API client injects CSRF only into authenticated mutations", async () => {
  const requests = [];
  const fetchImpl = async (path, options) => {
    requests.push({ path, options });
    return { ok: true, status: 204, json: async () => ({}) };
  };
  const api = createApiClient({ fetchImpl, getCsrfToken: () => "csrf-memory-only" });
  await api.recover("user@example.test");
  await api.logout();
  assert.equal(requests[0].options.headers["X-CSRF-Token"], undefined);
  assert.equal(requests[1].options.headers["X-CSRF-Token"], "csrf-memory-only");
  assert.equal(requests[1].options.credentials, "include");
});

test("activation, recovery and reset use the intended contracts", async () => {
  const calls = [];
  const store = createSessionStore();
  store.setSession(session);
  const api = {
    activate: async (...args) => calls.push(["activate", ...args]),
    recover: async (...args) => calls.push(["recover", ...args]),
    resetPassword: async (...args) => calls.push(["reset", ...args]),
  };
  const controller = createIdentityController({ api, store });
  await controller.activate("invite", "new password value");
  await controller.recover("user@example.test");
  await controller.resetPassword("reset", "new password value");
  assert.equal(store.csrfToken(), "csrf-memory-only");
  assert.deepEqual(calls.map((item) => item[0]), ["activate", "recover", "reset"]);
});

test("Identity modules do not use browser persistence", async () => {
  for (const file of ["session-store.mjs", "identity-controller.mjs", "api-client.mjs"]) {
    const source = await readFile(new URL(`../frontend/v2/js/${file}`, import.meta.url), "utf8");
    assert.doesNotMatch(source, /localStorage|sessionStorage/);
  }
});

test("three login routes map to fixed account contexts without role controls", async () => {
  const appSource = await readFile(
    new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8",
  );
  const html = await readFile(
    new URL("../frontend/v2/index.html", import.meta.url), "utf8",
  );
  assert.match(appSource, /"\/patient\/login": \["PATIENT"/);
  assert.match(appSource, /"\/staff\/login": \["STAFF"/);
  assert.match(appSource, /"\/administration\/login": \["ADMINISTRATION"/);
  assert.doesNotMatch(appSource + html, /role-picker|role-switch|Cambia ruolo|selectRole|switchRole/);
  assert.match(html, /id="assigned-role"/);
  assert.match(html, /href="\/identity\.css"/);
  assert.match(html, /src="\/js\/app\.mjs"/);
});
