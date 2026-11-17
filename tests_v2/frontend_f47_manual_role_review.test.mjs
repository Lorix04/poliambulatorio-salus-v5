import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { ROUTES, landingPath, matchRoute } from "../frontend/v2/js/router.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const manifestPath = path.join(root, "tests_v2", "f47_role_review_manifest.json");
const runnerPath = path.join(root, "tests_v2", "run_f47_manual_role_review.py");
const appPath = path.join(root, "frontend", "v2", "js", "app.mjs");
const identityPath = path.join(root, "app", "v2", "identity", "service.py");
const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));

const expectedRoles = ["PATIENT", "RECEPTION", "DOCTOR", "NURSE", "HEALTH_MANAGER", "AUDITOR", "SYSADMIN"];
const contexts = new Map([
  ["PATIENT", "PATIENT"],
  ["RECEPTION", "STAFF"],
  ["DOCTOR", "STAFF"],
  ["NURSE", "STAFF"],
  ["HEALTH_MANAGER", "STAFF"],
  ["AUDITOR", "STAFF"],
  ["SYSADMIN", "ADMINISTRATION"],
]);

function protectedRoutesByRole() {
  const result = new Map(expectedRoles.map((role) => [role, []]));
  for (const [pattern, _name, role] of ROUTES) {
    if (result.has(role)) result.get(role).push(pattern);
  }
  return result;
}


test("F47 covers exactly the seven canonical single-current roles", () => {
  assert.equal(manifest.phase, "F47");
  assert.equal(manifest.schema_version, 1);
  assert.deepEqual(manifest.policy.required_roles, expectedRoles);
  assert.deepEqual(manifest.roles.map((row) => row.role_code), expectedRoles);
  const identity = fs.readFileSync(identityPath, "utf8");
  for (const role of expectedRoles) assert.match(identity, new RegExp(`"${role}"`));
});


test("F47 role manifest covers every protected router pattern without granting extras", () => {
  const router = protectedRoutesByRole();
  for (const role of manifest.roles) {
    assert.deepEqual(new Set(role.allowed_route_patterns), new Set(router.get(role.role_code)), role.role_code);
    for (const pattern of role.allowed_route_patterns) {
      const concrete = pattern.replace(":id", "review-id");
      assert.equal(matchRoute(concrete)?.role, role.role_code, `${role.role_code} ${pattern}`);
    }
  }
});


test("F47 login context and landing path are bound to the canonical role", () => {
  for (const role of manifest.roles) {
    assert.equal(role.account_context, contexts.get(role.role_code));
    const session = { active_role: { role_code: role.role_code } };
    assert.equal(landingPath(session), role.landing_path, role.role_code);
    const expectedLogin = role.role_code === "PATIENT" ? "/patient/login" : role.role_code === "SYSADMIN" ? "/administration/login" : "/staff/login";
    assert.equal(role.login_path, expectedLogin, role.role_code);
  }
});


test("F47 includes forced-browsing, sensitive-boundary and logout review for every role", () => {
  for (const role of manifest.roles) {
    assert.ok(role.representative_forbidden_route.startsWith("/"));
    assert.equal(role.allowed_route_patterns.includes(role.representative_forbidden_route), false);
    assert.ok(role.sensitive_boundary.length > 30);
    assert.ok(role.checks.length >= 4);
    const combined = role.checks.map((check) => `${check.title} ${check.procedure} ${check.expected}`).join(" ").toLowerCase();
    assert.match(combined, /forced browsing/);
    assert.match(combined, /logout/);
    assert.ok(role.checks.some((check) => check.evidence.some((entry) => entry.endsWith(".txt"))), role.role_code);
  }
});


test("F47 remains fail-closed and cannot auto-approve a generated manual review", () => {
  const source = fs.readFileSync(runnerPath, "utf8");
  assert.match(source, /F47_MANUAL_ROLE_REVIEWED/);
  assert.match(source, /"status": "PENDING"/);
  assert.match(source, /human_confirmation/);
  assert.match(source, /status != "PASS"/);
  assert.match(source, /missing\/non-empty evidence/);
});


test("F47 reviews the existing frontend role guard instead of introducing a client-side authorization bypass", () => {
  const source = fs.readFileSync(appPath, "utf8");
  assert.match(source, /function roleCanOpen\(route, session\)/);
  assert.match(source, /if \(!roleCanOpen\(route, session\)\)/);
  assert.match(source, /landingPath\(session\)/);
  assert.doesNotMatch(source, /switchRole|rolePicker|role-picker/i);
});
