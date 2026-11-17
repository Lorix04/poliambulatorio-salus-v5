import test from "node:test";
import assert from "node:assert/strict";
import {createReportController} from "../frontend/v2/js/reports.mjs";

test("report mutation uses current ETag and reloads canonical state",async()=>{
  let status="DRAFT"; const calls=[];
  const api={getReport:async()=>({payload:{data:{public_id:"report",status}},headers:new Headers({ETag:'"v1"'})}),changeReport:async(...args)=>{calls.push(args);status="FINAL";return {payload:{data:{public_id:"report",status}},headers:new Headers({ETag:'"v2"'})};}};
  const controller=createReportController({api});await controller.load("report");await controller.change("finalize");
  assert.equal(calls[0][3],'"v1"');assert.equal(controller.selected().status,"FINAL");controller.clear();assert.equal(controller.selected(),null);
});
test("a rejected report change retains the selected state",async()=>{
  const controller=createReportController({api:{getReport:async()=>({payload:{data:{public_id:"r",status:"DRAFT"}},headers:new Headers({ETag:'"v1"'})}),changeReport:async()=>{throw new Error("stale");}}});
  await controller.load("r");await assert.rejects(controller.change("draft",{body:"new"}),/stale/);assert.equal(controller.selected().status,"DRAFT");
});
