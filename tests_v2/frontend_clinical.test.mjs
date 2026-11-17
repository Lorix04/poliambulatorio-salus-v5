import assert from "node:assert/strict";
import test from "node:test";

import { createClinicalWorkspace } from "../frontend/v2/js/clinical-workspace.mjs";

test("clinical workspace preserves ETags across lifecycle commands", async () => {
  const calls = [];
  const headers = (etag) => ({ get: () => etag });
  const api = {
    listEncounters: async () => ({ payload: { items: [{ public_id: "e1" }] } }),
    getEncounter: async () => ({ payload: { data: { public_id: "e1", status: "PLANNED" } }, headers: headers('"encounter:e1:1"') }),
    startEncounter: async (id, etag) => {
      calls.push(["start", id, etag]);
      return { payload: { data: { public_id: id, status: "IN_PROGRESS" } }, headers: headers('"encounter:e1:2"') };
    },
    completeEncounter: async (id, etag) => {
      calls.push(["complete", id, etag]);
      return { payload: { data: { public_id: id, status: "COMPLETED" } }, headers: headers('"encounter:e1:3"') };
    },
    getDossier: async (id) => ({ patient: { public_id: id }, observations: [] }),
    createObservation: async (id, body) => ({ id, body }),
  };
  const workspace = createClinicalWorkspace({ api });
  assert.equal((await workspace.list()).length, 1);
  await workspace.load("e1");
  await workspace.start();
  await workspace.complete();
  assert.deepEqual(calls, [
    ["start", "e1", '"encounter:e1:1"'],
    ["complete", "e1", '"encounter:e1:2"'],
  ]);
  assert.equal((await workspace.dossier("p1")).patient.public_id, "p1");
});
