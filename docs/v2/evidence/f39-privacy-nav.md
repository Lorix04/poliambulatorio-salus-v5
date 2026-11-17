# F39 — Privacy navigation hierarchy refinement

Date: 2026-09-21

## Decision

Privacy is no longer a top-level Patient Portal destination. Primary Patient navigation now contains Home, Appuntamenti, Referti and Profilo on both desktop and compact layouts. `/app/patient/privacy` remains routable, is reached from the Privacy card in Profilo (and the legal footer link), exposes an explicit “Profilo” back link, and keeps Profilo selected in the primary navigation while Privacy is open.

## Visual evidence

`evidence/f39-privacy-nav/before/` and `after/` contain desktop and Pixel 7 captures for Home, Profilo and Privacy. `compare/` contains side-by-side before/after boards.

## Verification

- V2 frontend tests: 98/98 PASS
- V1 frontend tests: 112/112 PASS
- `node --check frontend/v2/js/*.mjs`: PASS
- Privacy remains a direct route; no backend/API contract changed.
