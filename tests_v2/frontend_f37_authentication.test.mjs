import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("F37 composes all authentication routes from the local Salus asset system", async () => {
  const [shells, identityCss] = await Promise.all([
    read("../frontend/v2/js/shells.mjs"),
    read("../frontend/v2/identity.css"),
  ]);
  for (const asset of [
    "auth-patient-landscape.png", "auth-patient-organic-shapes.png",
    "auth-staff-campus.png", "auth-staff-arcs.png",
    "auth-admin-shield-gear.png", "auth-admin-geometric-bg.png",
    "auth-activation-geometric-leaves.png",
  ]) assert.match(shells, new RegExp(asset.replaceAll(".", "\\.")), `missing ${asset}`);
  assert.match(identityCss, /styles\/authentication\.css/);
});

test("F37 preserves fixed account contexts and does not add role switching", async () => {
  const [auth, router] = await Promise.all([
    read("../frontend/v2/js/auth-pages.mjs"),
    read("../frontend/v2/js/router.mjs"),
  ]);
  assert.match(auth, /"\/patient\/login": \["PATIENT"/);
  assert.match(auth, /"\/staff\/login": \["STAFF"/);
  assert.match(auth, /"\/administration\/login": \["ADMINISTRATION"/);
  assert.doesNotMatch(auth, /role[-_ ]?picker|cambia ruolo|switch role/i);
  assert.match(router, /\["\/patient\/login", "login", "public"\]/);
  assert.match(router, /\["\/staff\/login", "login", "public"\]/);
  assert.match(router, /\["\/administration\/login", "login", "public"\]/);
});

test("F37 improves authentication controls without changing identity API contracts", async () => {
  const [auth, identity] = await Promise.all([
    read("../frontend/v2/js/auth-pages.mjs"),
    read("../frontend/v2/js/identity-controller.mjs"),
  ]);
  for (const name of ["mail", "lock", "key-round"]) assert.match(auth, new RegExp(`iconName: "${name}"`));
  for (const name of ["eye", "arrow-right"]) assert.match(auth, new RegExp(`icon\\("${name}"\\)`));
  assert.match(auth, /password_confirm/);
  assert.match(auth, /setCustomValidity/);
  assert.match(identity, /activate:\s*\(token, password\)\s*=>\s*api\.activate\(token, password\)/);
  assert.match(identity, /resetPassword:\s*\(token, password\)\s*=>\s*api\.resetPassword\(token, password\)/);
  assert.match(identity, /recover:\s*\(email\)\s*=>\s*api\.recover\(email\)/);
});

test("F37 authentication CSS has dedicated desktop and compact compositions", async () => {
  const css = await read("../frontend/v2/styles/authentication.css");
  for (const selector of [
    ".auth-shell--patient.auth-shell--login", ".auth-story--staff", ".auth-story--administration",
    ".auth-action-layout", ".auth-companion", ".auth-control", ".auth-submit",
  ]) assert.match(css, new RegExp(selector.replaceAll(".", "\\.")));
  assert.match(css, /@media\(max-width:63\.99rem\)/);
  assert.match(css, /@media\(max-width:47\.99rem\)/);
  assert.match(css, /auth-botanical-leaves\.png/);
  assert.match(css, /auth-organic-background\.png/);
});
