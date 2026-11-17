import { test } from "node:test";
import assert from "node:assert/strict";
import { romeOffsets } from "../frontend/v2/js/governance-availability.mjs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";

test("Rome offsets are independent of browser-local timezone, with DST gaps and folds", () => {
  const original = process.env.TZ;
  try {
    for (const timezone of ["UTC", "Europe/Rome", "America/New_York"]) {
      process.env.TZ = timezone;
      assert.deepEqual(romeOffsets("2026-03-29T01:59"), ["+01:00"]);
      assert.deepEqual(romeOffsets("2026-03-29T02:30"), []);
      assert.deepEqual(romeOffsets("2026-03-29T03:00"), ["+02:00"]);
      assert.deepEqual(romeOffsets("2026-10-25T02:30"), ["+02:00", "+01:00"]);
      assert.deepEqual(romeOffsets("2026-10-25T03:00"), ["+01:00"]);
      assert.deepEqual(romeOffsets("2026-09-01T08:00"), ["+02:00"]);
      assert.deepEqual(romeOffsets("2026-02-30T08:00"), []);
    }
  } finally {
    if (original === undefined) delete process.env.TZ;
    else process.env.TZ = original;
  }
});

test("Scheduling writes use the existing authenticated client and preserve civil input", async () => {
  const api = createApiClient({
    getCsrfToken: () => "qa-token",
    fetchImpl: async (path, options) => {
      assert.equal(path, "/api/v2/admin/availability-exceptions");
      assert.equal(options.credentials, "include");
      assert.equal(options.method, "POST");
      assert.equal(options.headers["X-CSRF-Token"], "qa-token");
      assert.deepEqual(JSON.parse(options.body), { local_date: "2026-10-25", local_start: "02:30" });
      return new Response(JSON.stringify({ data: { public_id: "qa-receipt" } }), { status: 201 });
    },
  });
  assert.deepEqual(await api.createAvailabilityException({ local_date: "2026-10-25", local_start: "02:30" }),
    { public_id: "qa-receipt" });
});
