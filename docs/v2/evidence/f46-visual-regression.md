# F46 — Visual Regression Gate evidence

**Status:** IMPLEMENTED — 2026-09-22
**Scope:** deterministic screenshot baselines and fail-closed pixel comparison for the approved post-F45 V2 visual state.

## User-required visual protocol

F46 is test infrastructure, not a visual redesign, but the requested BEFORE/AFTER discipline was still preserved:

1. before touching F46 infrastructure, render the existing F45 Patient Home, Reception Agenda and Doctor Encounter at 390×844;
2. implement only visual-regression tooling/tests/docs — no production CSS or V2 page module was changed;
3. render the same three surfaces again with the same F45 capture harness;
4. compare BEFORE and AFTER pixel-for-pixel.

Result: all three BEFORE/AFTER pairs are **byte-level visual equivalents after decode: 0 changed pixels**.

Artifacts:

- `before-mobile/patient-390.png` → `after-mobile/patient-390.png`
- `before-mobile/reception-390.png` → `after-mobile/reception-390.png`
- `before-mobile/doctor-390.png` → `after-mobile/doctor-390.png`
- `compare-mobile/*-before-after.png`

This confirms that F46 freezes the approved F45 presentation rather than introducing a new appearance.

## Gate architecture

Canonical runner:

```text
python tests_v2/run_browser_f46_visual_regression.py
```

The runner uses Playwright Chromium through the Python API and renders the **real production V2 CSS and ES modules** with deterministic, contract-shaped synthetic fixtures. It uses `page.set_content(...)` because the managed execution environment does not reliably allow loopback navigation; therefore this is a deterministic production-module render and not a claim of live-backend E2E coverage.

Determinism controls:

- fixed clock: `2026-09-17T08:30:00+02:00`;
- timezone: `Europe/Rome`;
- locale: `it-IT`;
- light color scheme;
- reduced motion enabled;
- `device_scale_factor=1`;
- screenshot scale `css`;
- animations disabled during capture;
- no real Patient or staff data;
- no database writes.

Pinned visual-only dependencies are kept in `requirements.visual.txt`; they are not added to the application runtime lock.

## Reviewed baseline matrix

Baselines live in `tests_v2/visual_baselines/f46/` and are described by `manifest.json`.

| Surface | Desktop | Tablet | Mobile |
|---|---:|---:|---:|
| Patient Home | 1440×900 | 768×1024 | 390×844 |
| Reception Agenda | 1440×900 | 768×1024 | 390×844 |
| Doctor Encounter | 1440×900 | 768×1024 | 390×844 |

Total: **9 reviewed baselines**.

Matrix preview: `baseline-matrix.png`.

## Fail-closed baseline policy

Before rendering, a normal gate run verifies that:

- the baseline inventory is exactly the expected 3×3 matrix;
- every PNG exists;
- every PNG SHA-256 matches the committed manifest;
- no baseline is silently created when missing.

A baseline update is refused unless the operator explicitly uses both:

```text
--update-baselines --acknowledge-visual-change F46_VISUAL_CHANGE_REVIEWED
```

This prevents an ordinary test execution from normalizing an accidental visual regression.

## Pixel policy

For equal-sized expected/actual PNGs:

- a pixel is considered changed when at least one RGB channel differs by more than **24**;
- the allowed changed-pixel ratio is at most **0.0002 = 0.02%**;
- dimension drift always fails;
- on failure the runner writes `expected`, `actual`, `diff`, `comparison` and machine-readable `report.json`.

The tolerance is intentionally narrow. F46 prefers controlling the render environment over using a broad threshold that could hide genuine layout changes.

## Environment fingerprint

The reviewed baseline manifest records:

- Chromium `144.0.7559.96`;
- Playwright Python `1.57.0`;
- Linux x86_64 renderer fingerprint;
- locale/timezone/device scale/color scheme/reduced-motion settings.

The normal runner reports environment drift. `--strict-environment` converts browser-major, Playwright, OS or machine drift into a failure before image comparison.

Playwright's own documentation notes that screenshot rendering may vary by OS, browser version, settings and other host factors; the strict mode exists so release validation can run in a controlled renderer rather than increasing pixel tolerance.

## Comparator canary

A negative canary was executed by modifying a 40×40 rectangle in a copy of the Patient Home mobile baseline. The comparator detected:

- changed pixels: **1600**;
- diff ratio: **0.4861%**;
- allowed ratio: **0.02%**;
- result: **FAIL as expected**.

The corresponding failure `expected/actual/diff/comparison` artifacts are under `canary/failures/`. The committed baseline itself was not modified.

## Fresh gate results

### F46 visual gate

`python tests_v2/run_browser_f46_visual_regression.py --strict-environment ...`

- Patient Home desktop — PASS, 0 changed pixels
- Patient Home tablet — PASS, 0 changed pixels
- Patient Home mobile — PASS, 0 changed pixels
- Reception Agenda desktop — PASS, 0 changed pixels
- Reception Agenda tablet — PASS, 0 changed pixels
- Reception Agenda mobile — PASS, 0 changed pixels
- Doctor Encounter desktop — PASS, 0 changed pixels
- Doctor Encounter tablet — PASS, 0 changed pixels
- Doctor Encounter mobile — PASS, 0 changed pixels

Overall: **9/9 PASS, 0 changed pixels**. See `logs/f46-strict-gate.log` and `strict-gate/report.json`.

### Existing regression gates

- `node --test tests_v2/frontend_*.test.mjs` → **149/149 PASS**;
- `node --test tests/frontend_*.test.js` → **112/112 PASS**;
- `node --check frontend/v2/js/*.mjs` → **PASS** for all V2 modules;
- F45 browser accessibility/reflow gate → **7/7 viewport PASS** from 1440 down to 320 CSS px.

F46 changes test tooling, baselines and documentation only. Backend Python, database schema, authorization, V1 runtime and V2 production UI source remain unchanged.

## Files introduced by F46

- `tests_v2/run_browser_f46_visual_regression.py`
- `tests_v2/frontend_f46_visual_regression.test.mjs`
- `tests_v2/visual_baselines/f46/manifest.json`
- `tests_v2/visual_baselines/f46/*.png` (9 reviewed baselines)
- `requirements.visual.txt`
- `docs/v2/adr/ADR-034-visual-regression-gate.md`
- this evidence document and its capture/diff/log artifacts.

See [ADR-034](../adr/ADR-034-visual-regression-gate.md) for the architectural decision.
