// C04.1 F61 (+F28): first availability across the sites that offer the chosen service; only those sites are offered.
// The result is a proposal: the time is confirmed only by the normal booking (selectSlot -> review -> book).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";
import { firstAvailabilityView, firstSearchRange } from "../frontend/v2/js/patient-logic.mjs";

const source = readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
const bookStart = source.indexOf("export function patientBook(");
const book = source.slice(bookStart, source.indexOf("\nexport function", bookStart + 10));
assert.ok(book.length > 5000, "patientBook not found");

function client(payload) {
  const paths = [];
  const api = createApiClient({ getCsrfToken: () => "c", fetchImpl: async (path) => {
    paths.push(path);
    return { ok: true, status: 200, json: async () => payload, headers: new Map() };
  } });
  return { api, paths };
}

test("the API client asks the offering sites and the first availability without a site", async () => {
  const { api, paths } = client({ items: [], data: null, search: { horizon_days: 60 } });
  await api.availabilityLocations("svc-1");
  const result = await api.firstAvailableAcross({ service_public_id: "svc-1", date_from: "2026-12-07", date_to: "2027-02-04" });
  assert.equal(paths[0], "/api/v2/availability/locations?service_public_id=svc-1");
  assert.equal(paths[1], "/api/v2/availability/first?service_public_id=svc-1&date_from=2026-12-07&date_to=2027-02-04");
  assert.deepEqual(result.payload.search, { horizon_days: 60 });  // not unwrapped: the horizon is shown when nothing is found
});

test("the search range is the documented horizon from today", () => {
  assert.deepEqual(firstSearchRange("2026-12-07", 60), { date_from: "2026-12-07", date_to: "2027-02-04" });
  assert.deepEqual(firstSearchRange("2027-02-28", 1), { date_from: "2027-02-28", date_to: "2027-02-28" });
});

test("the summary names site, practitioner, time and tariff from the catalogue", () => {
  const catalog = {
    serviceById: new Map([["svc", { name: "Visita cardiologica", price_amount: "80.00", price_currency: "EUR" }]]),
    locationById: new Map([["loc", { name: "Sede Centro" }]]),
    practitionerById: new Map([["pr", { first_name: "Giulia", last_name: "Conti" }]]),
  };
  const view = firstAvailabilityView({ healthcare_service_public_id: "svc", location_public_id: "loc", practitioner_public_id: "pr",
    starts_at: "2026-12-09T10:30:00Z" }, catalog);
  assert.equal(view.service, "Visita cardiologica");
  assert.equal(view.site, "Sede Centro");
  assert.equal(view.practitioner, "Dr. Giulia Conti");
  assert.match(view.when, /9 dicembre 2026/);
  assert.match(view.when, /11:30/);
  assert.equal(view.tariff, "€ 80,00");
  const unknown = firstAvailabilityView({ healthcare_service_public_id: "x", location_public_id: "y", practitioner_public_id: "z", starts_at: "2026-12-09T10:30:00Z" }, catalog);
  assert.equal(unknown.site, "Sede non indicata");
  assert.equal(unknown.practitioner, "Professionista disponibile");
  assert.equal(unknown.tariff, "Non indicata");
});

test("the booking page offers the action, only the offering sites, and no promise before confirmation", () => {
  assert.match(book, /text: "Trova la prima disponibilità"/);
  assert.match(book, /api\.availabilityLocations\(/);
  assert.match(book, /api\.firstAvailableAcross\(/);
  assert.match(book, /L’orario è confermato solo al termine della prenotazione\./);
  assert.match(book, /option\("", "Qualsiasi professionista"\)/);
  assert.doesNotMatch(book, /"Prima disponibilità"\)/);  // the old empty option, ambiguous next to the new action
  assert.match(book, /scheduling\.selectSlot\(slot\); renderReview\(slot\)/);
});

test("F32: the booking page renders no field the catalogue never returns", () => {
  assert.doesNotMatch(book, /practitioner\?\.specialty|location\?\.address|row\.description/);
});

test("C04.1 QA: the first-availability outcome takes the focus at every width (it opens below the form)", () => {
  assert.match(book, /const showOutcome = \(element\) =>/);
  assert.match(book, /showOutcome\(empty\.querySelector\("h2, h3"\)\)/);
  assert.match(book, /showOutcome\(card\.querySelector\("h2"\)\)/);
  const helper = book.slice(book.indexOf("const showOutcome"), book.indexOf("const showOutcome") + 300);
  assert.doesNotMatch(helper, /if \(!compact\.matches/);  // no early return on a wide screen
});

test("C04.1 QA: after a confirmed booking the review card leaves at every width and the confirmation takes the focus", () => {
  // on a wide screen the disabled «Conferma prenotazione» and an active «Indietro» stayed under the success panel
  assert.match(book, /review\.querySelector\("\.patient-confirmation-card"\)\.hidden = true;/);
  assert.match(book, /showOutcome\(review\.querySelector\("\.patient-booking-success h2"\)\)/);
});

test("C04.1 QA: a time taken meanwhile (409) searches again around that slot, also after a first-availability proposal", () => {
  // the form had no site after «Scegli questo orario», so the 409 retry stopped on «Sede: Questo campo è obbligatorio.»
  assert.match(book, /const searchAround = \(slot\) =>/);
  assert.match(book, /if \(outcome\.kind === "slot-taken"\) \{ slotNotice = outcome\.text; returnToSlots\(\); searchAround\(slot\); return; \}/);
  assert.match(book, /text: "Altri orari di quel giorno", onClick: \(\) => searchAround\(slot\)/);
});

test("C04.1 QA: after a 409 the «no longer available» notice takes the focus at every width", () => {
  // real Chrome rc4: the refreshed slots came back with the notice below the fold and the focus on BODY
  assert.match(book, /if \(notice\) showOutcome\(results\.querySelector\("\.alert"\)\); return; \}/);
  assert.match(book, /if \(notice\) showOutcome\(list\.querySelector\("\.alert"\)\);\n\s+else if \(compact\.matches\) focusStage\(list\.querySelector\("h2"\)\);/);
});
