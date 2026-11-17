# Salus V2 asset system — F36

- `brand/`: canonical Salus vector mark and favicon. The wordmark remains real HTML text.
- `illustrations/`: curated transparent artwork reconstructed from the frozen CURRENT mockups.
- `icons/lucide/`: license/provenance for the reviewed Lucide subset embedded by `js/icons.mjs`.

Large geometric backgrounds may be reproduced with CSS in later visual phases; the PNGs
remain authoritative references/optional production assets. Authentication illustration
placement is F37 scope, not F36.

F36 intentionally adds no font binaries. The runtime keeps the F35 resilient typography
stack (`Inter` when available, then `ui-sans-serif` / system fallbacks). This avoids making
the asset phase depend on a font file and preserves the current rendered baseline until the
later visual fidelity work explicitly chooses and validates typography.
