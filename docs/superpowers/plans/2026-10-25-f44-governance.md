# F44 Governance Mockup Alignment Implementation Plan

> **For agentic workers:** Implement in this isolated F43.2-derived checkout with TDD and no push, backend change, secrets, or demo-data mutation.

**Goal:** Make Auditor and Health Manager Governance pages visually closer to the eight supplied F44 references while preserving the existing API and authorized feature scope.

**Architecture:** Preserve the existing vanilla JS DOM renderers and scoped `governance.css`. Improve component primitives and detail-panel information hierarchy, then adjust responsive styling. Keep read-only catalog/relationship functions read-only, and keep audit exports JSON-only as required by its live API.

**Tech Stack:** Vanilla ES modules, CSS, Node.js test runner, Playwright Chromium on isolated DOM with synthetic fixture responses.

**Spec:** Eight screenshot references attached October 25, 2026 (Organization, Services, Practitioners, Privacy, Care Relationships, Auditor A/B, Audit Export).

## Review Focus
- Small-screen table and toolbar reflow without document overflow.
- Auditor filter names and JSON export contract unchanged.
- Management actions not invented where API mutations are unavailable.
- Empty/error/loading states and actual data labels preserved.
- Existing F43.2 login corrections unaffected.

### Task 1: Evidence and regression tests
- [ ] Capture original six pages and audit export modal at desktop/tablet/mobile/compact; report baseline errors.
- [ ] Write regression tests for rich details, scoped improvements, accessible labels and export API invariants.
- [ ] Confirm new tests fail for missing F44 markup before implementation.

### Task 2: Shared Governance composition
- [ ] Add rich fact rows, iconic section headings, search field decorator, and consistent detail cards.
- [ ] Make organization, services, practitioners, privacy and relationships visually consistent with mockups.
- [ ] Preserve API contracts and read-only behavior.

### Task 3: Auditor filter/export
- [ ] Improve compact filters, export summary, visual hierarchy and focus states while keeping required reason_code and JSON export.

### Task 4: Final review
- [ ] Pass specific F44 tests and full frontend suite, then capture same Playwright viewports after and compare.
- [ ] Review diff for unintended changes; package full project and separate modified files/evidence with a provenance note.
