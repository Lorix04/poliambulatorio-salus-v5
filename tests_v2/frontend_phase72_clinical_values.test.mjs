import test from "node:test";
import assert from "node:assert/strict";
import { formatClinicalDecimal } from "../frontend/v2/js/clinical-values.mjs";

test("clinical presentation removes only fractional trailing zeros", () => {
  for (const [persisted, display] of [
    ["80.000000", "80"], ["-12.340000", "-12.34"], ["120.000001", "120.000001"],
    ["9007199254740993.000000", "9007199254740993"], ["0.000000", "0"], ["12", "12"],
    [null, null], ["Not a measurement", "Not a measurement"],
  ]) assert.equal(formatClinicalDecimal(persisted), display);
});
