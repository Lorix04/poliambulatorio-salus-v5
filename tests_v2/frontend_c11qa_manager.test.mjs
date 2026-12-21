// C11-QA (collaudo realistico): Health Manager findings fixed in the frontend.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { bookedInWindow } from "../frontend/v2/js/governance-availability.mjs";

const source = fs.readFileSync(new URL("../frontend/v2/js/governance-availability.mjs", import.meta.url), "utf8");
const visit = (practitioner, location, startsAt, endsAt) => ({ practitioner_public_id: practitioner, location_public_id: location, starts_at: startsAt, ends_at: endsAt });

test("Q-14: booked visits of that practitioner, site and day that overlap the removed hours are counted", () => {
  const rows = [
    visit("doc", "cen", "2026-12-28T08:30:00+01:00", "2026-12-28T09:00:00+01:00"),   // inside
    visit("doc", "cen", "2026-12-28T12:45:00+01:00", "2026-12-28T13:15:00+01:00"),   // overlaps the end
    visit("doc", "cen", "2026-12-28T13:00:00+01:00", "2026-12-28T13:30:00+01:00"),   // starts when the removal ends
    visit("doc", "nor", "2026-12-28T09:00:00+01:00", "2026-12-28T09:30:00+01:00"),   // other site
    visit("other", "cen", "2026-12-28T09:00:00+01:00", "2026-12-28T09:30:00+01:00"), // other practitioner
    visit("doc", "cen", "2026-12-28T07:00:00Z", "2026-12-28T07:30:00Z"),              // 08:00-08:30 Rome, ends at the start
  ];
  assert.equal(bookedInWindow(rows, { practitioner: "doc", location: "cen", day: "2026-12-28", start: "08:30", end: "13:00" }), 2);
});

test("Q-14: removing hours warns, before the confirmation, about the visits left without the practitioner", () => {
  const submit = source.slice(source.indexOf('form.addEventListener("submit"'), source.indexOf("showConfirmation({", source.indexOf('form.addEventListener("submit"')));
  assert.match(submit, /initial\.kind === "REMOVE"/);
  assert.match(submit, /api\.listAppointments\(\{ local_date: day, status: "BOOKED", page, page_size: size \}\)/);
  assert.match(source, /function showConfirmation\(\{ payload, rows, command, onSuccess, trigger, signal, warning = null \}\)/);
  assert.match(source, /warning \? alertBox\(warning, "warning"\) : null/);
});

test("Q-06: the availability editor and the rule filter name sites, practitioners and rooms without internal codes or ids", () => {
  const list = fs.readFileSync(new URL("../frontend/v2/js/availability-rule-list.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /labelWithCode\(/);
  assert.doesNotMatch(source, /employee_code/);
  assert.doesNotMatch(source, /room\.name, room\.code/);
  assert.doesNotMatch(source, /Riferimento \$\{receipt\.public_id\}/);
  assert.doesNotMatch(list, /labelWithCode\(row\.name, row\.code\)/);
  const workflow = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(workflow, /\[room\.name, room\.code\]/, "Reception room labels without the room code");
});

test("Q-34: the read-only note of the organization page speaks to the user, not about APIs", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/governance-pages.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /API dedicate/);
  assert.match(source, /'Puoi consultare questi dati: le modifiche spettano a chi gestisce l’organizzazione\.'/);
});
