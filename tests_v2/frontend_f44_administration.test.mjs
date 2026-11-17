import test from "node:test";
import { browserContract } from "./browser_contract_test.mjs";

test("F44 Administration shell matches the approved information architecture", async () => {
  await browserContract("F44.1");
});

test("F44 users page adds mockup-aligned search, status, role and reset filters", async () => {
  await browserContract("F44.2");
});

test("F44 account detail preserves the real single-role and session projection contracts", async () => {
  await browserContract("F44.3");
});

test("F44 new account keeps required provisioning fields and shows success only after the API succeeds", async () => {
  await browserContract("F44.4");
});

test("F44 visual layer uses semantic tokens and responsive Administration composition", async () => {
  await browserContract("F44.5");
});

test("F44 tables and filters retain accessible structural labels", async () => {
  await browserContract("F44.6");
});
