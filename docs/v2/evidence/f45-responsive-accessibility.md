# F45 — Responsive & Accessibility evidence

**Status:** IMPLEMENTED — 2026-09-22
**Scope:** shared V2 responsive/accessibility layer across Patient, Staff, Governance and Administration shells, plus mobile-fidelity refinement against the supplied F45 boards.

## Canonical responsive references

The two original boards supplied for this phase are now materialized in the evidence set:

- `mockup/01_Mobile_Validation_Variant_A.png`
- `mockup/02_Mobile_Validation_Variant_B.png`

They verify existing routes rather than defining new pages:

- `/app/patient/home`
- `/app/reception/agenda`
- `/app/doctor/encounters/:id`

Variant B is used as the primary density/composition reference because it is the more compact, internally consistent board. Variant A remains a second visual reference for shell, card and safety hierarchy.

The mockups contain mobile-OS chrome (status/navigation bars). The browser captures intentionally do not fabricate OS chrome: only application-owned UI is compared.

## User-required visual protocol

The requested visual protocol was applied to this refinement before changing the production source:

1. preserve the previous F45 implementation as the **BEFORE** source;
2. render **BEFORE** Patient, Reception and Doctor at 390×844;
3. compare BEFORE to both supplied mockup variants;
4. modify V2 source only;
5. render **AFTER** at the identical viewport/timezone/data fixture;
6. generate four-column comparison boards: **Mockup A → Mockup B → BEFORE → AFTER**;
7. rerun the cross-shell browser/reflow gate at 1440×900, 1024×768, 768×1024, 412×844, 390×844, 360×800 and 320×800.

### Rendering method

Managed Chromium blocks direct loopback navigation in this environment. To avoid claiming a live-backend E2E screenshot, `capture_mobile_fidelity.py` uses `page.set_content(...)`, then loads the **real production V2 ES modules** (`patient-pages.mjs`, `workflow-pages.mjs`, `doctor-pages.mjs`, `shells.mjs`, shared components/icons) through browser Blob module URLs together with the **real production CSS**. Deterministic mock API responses provide only data already represented by the project contracts. Captures use `Europe/Rome` and 390×844 for like-for-like comparison.

This is therefore a deterministic production-module render, not a screenshot of an invented static mockup and not a live backend/browser E2E claim.

Evidence folders:

- `mockup/`
- `before-mockup-live/`
- `after-mockup-live/`
- `compare-mockup/`
- `before/`, `after/`, `compare-390/` for the earlier cross-shell responsive gate

## Mobile fidelity changes from the supplied boards

### Patient Home

- mobile hero copy now follows the supplied board hierarchy;
- next appointment becomes a compact information card instead of exposing desktop-oriented action density in the first viewport;
- the primary booking CTA is a full-width Salus action labeled `Prenota una visita`;
- the report card is compact and followed by the privacy/protection note shown in the references;
- canonical Patient navigation remains four destinations (`Home`, `Appuntamenti`, `Referti`, `Profilo`) rather than deleting `Profilo` merely to imitate the three-item mockup. This preserves the project IA and the Profile route that owns account/privacy entry points.

### Reception Agenda

- compact Staff header now exposes a passive `Reception` role strip beneath the main mobile header;
- `Agenda di oggi`, date navigation and appointment count match the board hierarchy;
- agenda rows reflow into appointment cards with time, patient, service, professional, real location/room, status and full-width `Apri` action;
- `Nuova prenotazione` becomes the bottom mobile `Prenotazione` action;
- BOOKED styling is aligned visually to the green `Prenotata` state in the supplied boards;
- the implementation does **not** fabricate the mockup's `In attesa` backend state: when the real fixture status is BOOKED it remains BOOKED/Prenotata.

### Doctor Encounter

- compact Staff header now exposes passive `Medico` context;
- the Patient Safety Banner is reduced to a mobile patient/visit/state summary while preserving actual encounter data;
- allergy warning, four-section tabs, clinical reason, vitals and active problems are compacted so the report CTA remains visible in the first viewport;
- `Crea referto` uses the document icon shown by the reference;
- the encounter lifecycle action remains available below the first clinical viewport rather than replacing the report CTA shown in the mockups;
- canonical sections remain `Riepilogo`, `Parametri`, `Problemi`, `Referto`; the UI does not invent `Note` or generic `Altro` features that the current Doctor contract does not implement.

## Cross-shell accessibility/reflow hardening retained

- no document-level horizontal scrolling at the 320 CSS px reflow gate;
- Patient fixed bottom navigation and Staff compact chrome account for safe-area insets;
- Staff/Administration off-canvas navigation is modal while open, with inert background, `aria-modal`, Escape close, Tab containment and focus restoration;
- dedicated polite SPA route announcements without turning the whole application into a live region;
- shared async controls expose `aria-busy`;
- pagination exposes `aria-current="page"`;
- focus indicator remains 3 CSS px in normal rendering and 2 CSS px in forced-colors mode;
- shared scrollable table wrappers are keyboard reachable while preserving `<th>` / `<td>` semantics;
- `prefers-reduced-motion`, `prefers-contrast` and `forced-colors` treatments remain active;
- project primary-control touch target floor remains 44 CSS px.

## Accessibility research used

F45 follows native HTML semantics first. The external research used to validate this pass includes:

- W3C WCAG 2.2 SC 1.4.10 Reflow — content should work without loss of information/functionality at a width equivalent to 320 CSS px;
- W3C WAI-ARIA APG Modal Dialog Pattern — modal background inert, focus stays in the dialog, Tab/Shift+Tab cycle within it, Escape closes it, and focus moves inside when opened;
- W3C WCAG 2.2 SC 2.5.8 Target Size (Minimum) — minimum 24×24 CSS px or the defined spacing/equivalent exceptions. Salus deliberately keeps the stronger 44 px project target for primary controls.

This remains an **AA-oriented engineering target**, not an external accessibility certification.

## Browser/reflow gate

`tests_v2/run_browser_f45_accessibility_gate.py` checks representative shared markup with production CSS for document overflow, landmarks, labels, target sizing, reduced motion and focus visibility.

Fresh result:

- 1440×900 — PASS
- 1024×768 — PASS
- 768×1024 — PASS
- 412×844 — PASS
- 390×844 — PASS
- 360×800 — PASS
- 320×800 — PASS

All seven report `overflow=False`, normal focus `3px`, forced-colors focus `2px`, no undersized project primary targets and reduced-motion override active. See `browser-gate.log`.

## Fresh verification

- `node --test tests_v2/frontend_*.test.mjs` → **144/144 PASS**.
- `node --test tests/frontend_*.test.js` → **112/112 PASS**.
- `node --check frontend/v2/js/*.mjs` → **PASS** for the full V2 module set.
- F45 refinement changes V2 frontend source/tests/docs only; backend Python, database schema, authorization and V1 runtime source are unchanged.

## Visual comparison artifacts

Primary mockup-aware comparisons:

- `compare-mockup/01_patient_mockups-before-after.png`
- `compare-mockup/02_reception_mockups-before-after.png`
- `compare-mockup/03_doctor_mockups-before-after.png`
- `compare-mockup/00_all_mobile_mockups-before-after.png`

Raw like-for-like captures:

- `before-mockup-live/patient-390.png` → `after-mockup-live/patient-390.png`
- `before-mockup-live/reception-390.png` → `after-mockup-live/reception-390.png`
- `before-mockup-live/doctor-390.png` → `after-mockup-live/doctor-390.png`

See [ADR-033](../adr/ADR-033-responsive-accessibility-hardening.md) for the architectural decision.
