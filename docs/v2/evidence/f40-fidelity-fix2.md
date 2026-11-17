# F40 Fidelity Fix 2 — Reception

## Scope

Final targeted fidelity pass over the four F40 surfaces that remained materially different from the approved Reception mockups after the first fidelity pass:

1. New patient — validation state.
2. Appointment detail — administrative history composition.
3. Notifications — search/actions/grouping/status composition.
4. Check-in registered — dedicated post-check-in administrative composition.

No backend Python contract was changed. The implementation continues to use the existing Reception capabilities and API methods.

## Visual protocol

For every modified surface the evidence folder contains:

- `before/`: screenshot captured from the F40 Fidelity Fix baseline before code changes.
- `mockup/`: approved visual reference.
- `after-hq/`: fresh Chromium screenshot after the fix at 1536 CSS px and DPR 2.
- `compare-hq/`: `MOCKUP CURRENT | BEFORE | AFTER` comparison.
- `mobile-*`: responsive verification at 412, 390, 360 and 320 CSS px for the four modified surfaces.

The screenshots were generated in the same Chromium runtime to avoid browser/rendering drift between before and after captures.

## Changes

### New patient

- A duplicate/invalid fiscal code now produces a dedicated error summary (`Ci sono dati da correggere`).
- The fiscal-code field receives `aria-invalid`, a red invalid state and an inline corrective message.
- Editing the field clears the server-side validation decoration.
- The right guidance rail is visually separated into the highlighted information intro and the `Cosa succede dopo?` sequence.

### Appointment detail and check-in

- `Stato amministrativo` was replaced by a visual `Cronologia amministrativa` timeline matching the approved composition.
- The timeline contains only events derivable from the DTO/state. No fake `Appuntamento spostato` event is invented.
- When a complete history is unavailable, the UI says so explicitly.
- The check-in state adds the real `Check-in registrato` event.
- The post-check-in right rail is reduced to the patient context instead of carrying unrelated normal-state panels.

### Notifications

- Search, `Segna tutte come lette`, tabs and sorting now follow the mockup hierarchy.
- `Segna tutte come lette` deliberately reuses the existing single-notification read API for each unread row; no unsupported bulk endpoint was introduced.
- Notification rows have tighter reference-like density, icon tones, read/unread affordances, `Apri` and contextual ellipsis actions.
- The footer action is `Carica altre notifiche` rather than generic pagination.
- The right rail uses the white `Stato notifiche` card and `Vista alternativa` composition.

## Responsive verification

The four modified surfaces were checked at 412, 390, 360 and 320 CSS px. Every capture reports:

- `scrollWidth == clientWidth`
- no visible element crossing the horizontal viewport bounds
- no page or console errors from the capture harness

See `mobile_metrics.json` and the `mobile-*` folders.

## Test gates

- Targeted F40/Fidelity/Fix2 tests: 17/17 PASS.
- Full frontend V2 suite: 116/116 PASS.
- Frontend V1 regression suite: 112/112 PASS.
- `node --check` for every `frontend/v2/js/*.mjs`: PASS.

Logs are stored in `logs/`.

## Intentional residual differences

The implementation does not manufacture data solely to reproduce a static mockup. In particular:

- Appointment/check-in timelines show only events actually derivable from the available state; missing historical events are not fabricated.
- Notification totals and individual notification records continue to come from the runtime dataset.
- Disabled/unavailable navigation actions remain truthful to the current API/resource state.

These are data/contract differences, not unresolved CSS fidelity defects.
