# Salus F46 Governance Visual Fidelity Implementation Plan

> For agentic workers: execute in isolated copy using Superpowers TDD, systematic-debugging and verification-before-completion.

**Goal:** Improve reproducible comparison with seven user-supplied Governance mockups while preserving authorized API operations and all previous F45 fixes.

**Architecture:** Keep original vanilla JS governance rendering and CSS scoped under `.governance-main`. Update component DOM arrangement for meaningful semantic grouping; adjust geometry in desktop media queries; retain responsive fallback and audit JSON export. Reuse exact deterministic fixture/data in Playwright comparisons.

**Tech Stack:** Vanilla JS ES modules, CSS, Node test runner, Python Playwright/Chromium, Pillow image comparison.

**Spec:** The user's F46 request and original named mockup PNGs in /mnt/data.

## Global constraints
- Isolated archive F44 updated October 25 only; not user's Windows V4.
- No fabricated names/metadata, no clinical data, no dummy mutation operations; server JSON export only.
- No database changes, push or merge.
- Keep 1487x1058, DPR 1, same test fixture and 100% zoom.
- Report RGB MAE and blurred MAE plus visible residuals; never call visual similarity pixel-perfect.

## Review focus
- Detail card alignment and width at 1487px.
- Privacy current-version details and real action placement.
- Audit explanation panel vs filter alignment.
- Audit modal reason field, JSON-only action and focus.
- Responsive 768/390/360px table scrolling and modal controls.

### Task 1: Reproduce and fix desktop layout
- [ ] Write geometric Playwright test (practitioners/privacy detail panel x and width, audit information panel above full-width filter).
- [ ] Run to observe RED.
- [ ] Apply minimal scoped CSS and audit DOM layout change.
- [ ] Re-run test to observe GREEN.

### Task 2: Reproduce and fix details readability
- [ ] Test credential fields retained in a compact grouped details row.
- [ ] Test Privacy version displayed once in correct order.
- [ ] Run RED, implement minimal JS, run GREEN.

### Task 3: Visual and functional verification
- [ ] Take 24 baseline and 24 updated screenshots; export modal state.
- [ ] Overlay, raw/blur difference, nearest matching geometry.
- [ ] Run node --test full suite and legacy suite, syntax, interactions and viewport checks.
- [ ] Review diff and document residuals and capabilities/contract.
- [ ] Package complete source ZIP and evidence ZIP with SHA manifest.
