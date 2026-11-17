# F39 Patient Portal — visual fidelity correction

## Scope

This follow-up pass corrects the visual drift introduced during F39 while keeping the established V2 API, authorization, scheduling, report, profile, privacy and asset-system contracts unchanged.

The comparison set covers the nine CURRENT Patient Portal references supplied for:

- Home
- I miei appuntamenti
- Prenota una visita
- Conferma prenotazione
- Referti
- Dettaglio referto
- Profilo
- Privacy
- Dettaglio appuntamento

## Evidence workflow

The original post-F39 screenshots were copied into `f39-fidelity-fix/before/` before source changes. The CURRENT references are stored in `f39-fidelity-fix/mockup/`. After the correction, the pages were rendered again from the actual V2 page modules and production CSS with deterministic mock API data and stored in `f39-fidelity-fix/after/`.

Direct browser navigation to the local application is blocked in the execution environment, so the AFTER evidence uses Chromium/Playwright with the real V2 ES-module graph loaded in-browser and the real production styles inlined. This is visual-regression evidence, not a claim of a live backend end-to-end session.

The master board is `f39-fidelity-fix/F39_Mockup_Before_After.png`; individual three-way boards are in `f39-fidelity-fix/compare/`.

## Main corrections

- Rebuilt the Patient Home composition around the CURRENT appointment, profile, booking CTA, reports and notifications hierarchy.
- Restored the appointments title, CTA, segmented tabs, date tiles, status badges and row geometry.
- Reworked booking around a search-style service selector, location selector, guidance card, availability rows and a dedicated confirmation state.
- Reworked report list/detail hierarchy, filters, metadata strip, report document surface and attachments.
- Rebuilt Profile as personal-data/contact cards with Account and Privacy companion cards.
- Rebuilt Privacy around notice metadata, consent/access tables and the profile contact-data callout.
- Reworked appointment detail into the CURRENT detail/help composition while preserving the existing business-rule gates for reschedule/cancel.
- Added only the missing local `search` icon to the existing local Lucide-compatible asset subset.
- Fixed the pre-existing Patient shell notification callback syntax error encountered while executing the real modules for visual evidence.
- Added responsive collapse rules using the existing semantic design tokens; no new runtime CSS/icon dependency was introduced.

## Deliberate contract-safe differences from the visual references

Some mockup elements are intentionally not reproduced when they conflict with the canonical application contract:

- The Profile mockup shows `Cambia password`, but F38/F39 explicitly prohibit inventing that unsupported account action.
- Privacy continues to expose the minimized projections already defined by the application rather than inventing staff identities or extra clinical/audit detail.
- Appointment reschedule/cancel controls still obey the scheduling business rules and are not forced visible only to match a screenshot.
- Report detail does not fabricate patient, clinician or document metadata that is absent from the report payload.
- Booking keeps the required date/practitioner contract fields even where the visual reference simplifies the flow.
- Appointment filtering remains semantically correct: the `Prossimi` tab does not deliberately mix past appointments even though the supplied static reference shows both sections at once.

## Verification

Final frontend verification after the fidelity changes:

- V2 frontend suite: **94/94 passed** (`frontend-v2-tests.txt`).
- Protected V1 frontend regression suite: **112/112 passed** (`frontend-v1-tests.txt`).
- Every `frontend/v2/js/*.mjs` module passes `node --check` (`syntax-check.txt`).

The temporary visual harness used only to capture deterministic evidence was removed from `frontend/v2/` before packaging.
