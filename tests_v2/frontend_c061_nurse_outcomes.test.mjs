// C06.1 EXT-C06-01 and PD-12 — pure functions of the Nurse module.
// batchFactTexts: the facts of a stopped batch are built only from each reading's own outcome. Every stop position of a
// three-reading batch (systolic, diastolic, heart rate) with every stopping outcome (refused, uncertain, blocked = not sent)
// is checked: a pressure is «registrata solo in parte» only when the other half is certainly not saved, an uncertain
// reading is never stated as not saved, and the old catch-all sentence never comes back.
import assert from "node:assert/strict";
import test from "node:test";
import { batchFactTexts, birthLabel, homonymPatients, writeOutcome } from "../frontend/v2/js/nurse-pages.mjs";

const batch = () => [{ key: "systolic", label: "Sistolica" }, { key: "diastolic", label: "Diastolica" }, { key: "heart", label: "Frequenza cardiaca" }];
const run = (stopAt, stopOutcome) => {
  const pending = batch();
  const outcome = new Map();
  pending.forEach((item, index) => {
    if (index < stopAt) outcome.set(item, "saved");
    else if (index === stopAt && stopOutcome !== "not-sent") outcome.set(item, stopOutcome);
  });
  return { pending, outcome, texts: batchFactTexts(pending, outcome) };
};

const EXPECTED_PRESSURE = {
  "0:rejected": null, "0:not-sent": null,
  "0:uncertain": "Pressione arteriosa: esito della sistolica incerto, potrebbe essere stata salvata; diastolica non salvata. Rileggi le rilevazioni prima di inviare di nuovo la pressione.",
  "1:rejected": "Pressione arteriosa registrata solo in parte: sistolica salvata, diastolica non salvata.",
  "1:not-sent": "Pressione arteriosa registrata solo in parte: sistolica salvata, diastolica non salvata.",
  "1:uncertain": "Pressione arteriosa: sistolica salvata; esito della diastolica incerto, potrebbe essere stata salvata. Rileggi le rilevazioni prima di inviare di nuovo la pressione.",
  "2:rejected": null, "2:not-sent": null, "2:uncertain": null,
};

for (const stopAt of [0, 1, 2]) {
  for (const stopOutcome of ["rejected", "uncertain", "not-sent"]) {
    test(`batch stopped at operation ${stopAt + 1} (${stopOutcome}) states only proven facts`, () => {
      const { texts } = run(stopAt, stopOutcome);
      const pressure = texts.find((text) => text.startsWith("Pressione arteriosa")) || null;
      assert.equal(pressure, EXPECTED_PRESSURE[`${stopAt}:${stopOutcome}`]);
      const all = texts.join(" ");
      assert.doesNotMatch(all, /non risultano salvate|le altre non sono state inviate/);
      if (stopOutcome === "uncertain") {
        assert.match(all, /Per le rilevazioni con esito incerto non è possibile sapere se siano state salvate/);
        assert.doesNotMatch(all, /registrata solo in parte/);
      } else {
        assert.doesNotMatch(all, /esito incerto/);
      }
      assert.equal(/«salvata» sono registrate/.test(all), stopAt > 0);
      assert.equal(/rifiutate dal server non sono state salvate/.test(all), stopOutcome === "rejected");
      // a reading after the stop is «non inviata»: stated as not transmitted, never as not registered elsewhere
      assert.equal(/«non inviata» non sono state trasmesse/.test(all), stopAt < 2 || stopOutcome === "not-sent");
    });
  }
}

test("the user's fixture: systolic saved, diastolic uncertain", () => {
  const pending = [{ key: "systolic" }, { key: "diastolic" }];
  const outcome = new Map([[pending[0], "saved"], [pending[1], "uncertain"]]);
  const all = batchFactTexts(pending, outcome).join(" ");
  assert.doesNotMatch(all, /registrata solo in parte|diastolica non salvata|non risultano salvate/);
  assert.match(all, /sistolica salvata; esito della diastolica incerto, potrebbe essere stata salvata/);
});

test("a single reading or a complete pressure needs no extra fact", () => {
  const single = [{ key: "heart" }];
  assert.deepEqual(batchFactTexts(single, new Map([[single[0], "rejected"]])), []);
  const pair = [{ key: "systolic" }, { key: "diastolic" }];
  assert.deepEqual(batchFactTexts(pair, new Map([[pair[0], "saved"], [pair[1], "saved"]])), ["Le rilevazioni indicate come «salvata» sono registrate."]);
});

test("homonyms are found only among the given authorized rows, by name and birth date", () => {
  const row = (id, patient, name, dob) => ({ public_id: id, patient: { public_id: patient, display_name: name, date_of_birth: dob } });
  const rows = [row("e1", "p1", "Mario Rossi", "1950-05-05"), row("e2", "p2", "mario  rossi", "1950-05-05"), row("e3", "p1", "Mario Rossi", "1950-05-05"),
    row("e4", "p3", "Mario Rossi", "1951-05-05"), row("e5", "p4", "Màrio Rossi", "1950-05-05T00:00:00")];
  assert.deepEqual([...homonymPatients(rows)].sort(), ["p1", "p2", "p4"]);
  assert.deepEqual([...homonymPatients([rows[0], rows[2], rows[3]])], []);       // the same patient twice is not a homonym
  assert.deepEqual([...homonymPatients([])], []);
});

// C06.1 review C061-CS-1 / FE-9: the outcome of one write is classified like the shared ADR-049 classifier. A 409
// IDEMPOTENCY_REQUEST_IN_PROGRESS may still commit (uncertain); a 401 refuses this attempt before any write (not saved,
// session expired, distinct from a refusal of the value); a timeout or network error is uncertain.
test("write outcome classification never claims non-registration without proof", () => {
  const err = (status, code) => ({ status, code });
  assert.equal(writeOutcome(err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS")), "uncertain");
  assert.equal(writeOutcome(err(0)), "uncertain");
  assert.equal(writeOutcome(new TypeError("Failed to fetch")), "uncertain");
  assert.equal(writeOutcome(err(408)), "uncertain");
  assert.equal(writeOutcome(err(502)), "uncertain");
  assert.equal(writeOutcome(err(201)), "uncertain");                  // committed, unreadable body: the re-read reconciles
  assert.equal(writeOutcome(err(401, "SESSION_EXPIRED")), "expired");
  assert.equal(writeOutcome(err(422, "VALIDATION_ERROR")), "rejected");
  assert.equal(writeOutcome(err(404, "RESOURCE_NOT_FOUND")), "rejected");
  assert.equal(writeOutcome(err(409, "OPERATION_EXPIRED")), "rejected");
});

test("an expired session is a certain non-save, worded as such", () => {
  const pending = [{ key: "systolic" }, { key: "diastolic" }, { key: "heart" }];
  const outcome = new Map([[pending[0], "saved"], [pending[1], "expired"]]);
  const all = batchFactTexts(pending, outcome).join(" ");
  assert.match(all, /Pressione arteriosa registrata solo in parte: sistolica salvata, diastolica non salvata\./);
  assert.match(all, /sessione scaduta non sono state salvate/);
  assert.doesNotMatch(all, /rifiutate dal server|esito incerto/);
});

// C061-CS-13 / CS-15: the birth date is a calendar date (no time-zone shift west of UTC), worded neutrally.
test("birth date label is a calendar date in any time zone", () => {
  const previous = process.env.TZ;
  try {
    for (const zone of ["America/New_York", "Pacific/Honolulu", "Europe/Rome", "Asia/Tokyo"]) {
      process.env.TZ = zone;
      const label = birthLabel("1984-03-12");
      assert.match(label, /^Data di nascita 12\/03\/1984 · \d+ anni$/, `${zone}: ${label}`);
    }
    assert.equal(birthLabel(null), "Data di nascita non disponibile");
  } finally { if (previous === undefined) delete process.env.TZ; else process.env.TZ = previous; }
});
