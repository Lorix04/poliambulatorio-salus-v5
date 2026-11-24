// Format only the presentation, avoiding number conversion and rounding.
export function formatClinicalDecimal(value) {
  if (typeof value !== "string" || !/^-?\d+\.\d+$/.test(value)) return value;
  return value.replace(/0+$/, "").replace(/\.$/, "");
}
