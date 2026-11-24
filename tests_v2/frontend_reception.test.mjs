import test from "node:test";
import assert from "node:assert/strict";

import { createReceptionController } from "../frontend/v2/js/reception.mjs";

function headers(etag) { return { get: (name) => name === "ETag" ? etag : null }; }

test("reception search, load and optimistic update keep current ETag", async () => {
  const calls = [];
  const api = {
    listPatients: async (query) => ({ payload: { items: [{ public_id: "p1" }] }, headers: headers(null) }),
    getPatient: async (id) => ({ payload: { data: { public_id: id, email: "a@example.com" } }, headers: headers('"patient:p1:1"') }),
    updatePatient: async (id, body, etag) => {
      calls.push({ id, body, etag });
      return { payload: { data: { public_id: id, ...body } }, headers: headers('"patient:p1:2"') };
    },
  };
  const controller = createReceptionController({ api });
  assert.equal((await controller.searchPatients("Ada"))[0].public_id, "p1");
  await controller.loadPatient("p1");
  await controller.updatePatient({ phone: "+3901" });
  assert.deepEqual(calls[0], { id: "p1", body: { phone: "+3901" }, etag: '"patient:p1:1"' });
  assert.equal(controller.selectedPatient().etag, '"patient:p1:2"');
});

test("reception daily agenda uses an explicit local business date", async () => {
  let query;
  const controller = createReceptionController({ api: {
    listAppointments: async (value) => { query = value; return { payload: { items: [] } }; },
  } });
  await controller.todayAppointments("2026-08-31");
  assert.deepEqual(query, { local_date: "2026-08-31", page: 1, page_size: 100 });
});


test("reception forwards filters and ordering for each server page", async () => {
  let params;
  const controller = createReceptionController({ api: {
    listPatients: async (values) => { params = values; return { payload: { items: [], page: 2, total: 6 } }; },
  }});
  const page = await controller.patientPage("Alba Collaudo", 2, 25, { status: "DECEASED", sort: "dob" });
  assert.deepEqual(params, { q: "Alba Collaudo", page: 2, page_size: 25, status: "DECEASED", sort: "dob" });
  assert.equal(page.total, 6);
});
