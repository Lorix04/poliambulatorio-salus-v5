// C04.2 #72 (C031-U3 on the overview): overdue rows of the Reception queue keep their cells top-aligned at phone width at
// every deterministic Rome time (00:00, 19:59, 20:00, 20:01, 21:30, 23:59, day change, summer time, both DST days) and in
// other browser time zones. The case C042.U3A has a mutant (align-items:center) that must fail.
import test from "node:test";
import { browserContract } from "./browser_contract_test.mjs";

test("C04.2 #72: the overview queue stays top-aligned at every deterministic time", { timeout: 130000 }, async () => {
  await browserContract("C042.U3A");
});
