# Salus F48 Administration — Fidelity & Reproducibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans; complete each task RED→GREEN.

**Goal:** Improve F47 Administration detail/new fidelity, remove redundant users action, make screenshot comparison self-contained, with existing API behavior preserved.

**Architecture:** Restrict changes to Administration JS/CSS and QA tooling; use existing deterministic browser fixtures and source mockups from the project; no backend changes.

**Tech Stack:** Vanilla JS modules, CSS, Playwright Chromium, Python Pillow, Node test runner.

**Spec:** User F48 request, F47 mockups bundled in qa/admin_f48_evidence.

## Global Constraints
- Preserve Governance F46, backend, scopes, account transitions, mandatory employee_code, and invitation semantics.
- No production data, credential changes, push or deployment.
- Screenshots at native viewport 1487×1058 plus full-page height clearly separated.

## Review Focus
- Mouse and keyboard access to actions after redundant ellipsis removal.
- Account status and role assignment semantics.
- Long/unavailable API session fields must stay truthful.
- Input labels, error states, focus and mobile reflow.
- Visual metric can worsen despite improved geometry; preserve all evidence.

### Task 1: Reproducible visual comparison
- [ ] Write failing test for no absolute external '/mnt/data' dependence
- [ ] Run RED; update comparator to use bundled mockups and bounded viewport plus full-page metadata
- [ ] Run GREEN and produce comparison screenshots

### Task 2: Users action
- [ ] Write failing test for duplicate ellipsis navigation
- [ ] Run RED; remove redundant control; preserve Apri and keyboard link
- [ ] Run GREEN

### Task 3: Detail and New visual geometry
- [ ] Write Playwright geometry assertions from mockups and baseline screenshot
- [ ] Run RED, save before screenshot
- [ ] Make scoped CSS/semantic changes minimizing false actions
- [ ] Run GREEN; capture after screenshot and compare

### Task 4: QA and packaging
- [ ] Re-run full Node V2 and legacy suites, Playwright scripted interactions and responsive capture
- [ ] Review diff (excluding Governance/backend), accessibility, page errors and horizontal overflow
- [ ] Build full ZIP, incremental patch ZIP, visual evidence ZIP, report, inspect archive integrity
