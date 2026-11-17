# Fidelity spec — Governance mockup 25/10/2026

Source: 8 user-provided PNG mockups (1487×1058). Target: extracted Salus F44 checkout, not the live Windows V4. No fake API actions/data.

## Chosen implementation
Preserve existing vanilla JS components and API binding; add visually specified structure (headings/icons/intro/section grouping) and scoped CSS rather than replacing pages with static mockups. Build reproducible Playwright fixture at exactly 1487×1058 with the mockup reference and render implementation. Quantify pixel residuals including unavoidable differences from fixture vs mockup data/branding. Then check 768×1024, 390×844, and 360×800.

## Required changes, ordered
1. Organization: align main shell dimensions, hero height, Sedi/Stanze info heading, card grid gaps and panel heights, maintain read-only details and metadata fidelity.
2. Services: align left/right card split; keep actual service API and action semantics.
3. Practitioners: align filter-card/table/detail layout, no fabricated permissions.
4. Privacy: improve table/side panel position and heading; preserve actual edit/publish endpoints.
5. Relationships: align filter-card/table/detail layout without imaginary create/revoke API.
6. Audit: align search/filter/table/cards; preserve real JSON export schema.

## Acceptance / caveats
- Baseline and modified screenshots match viewport, zoom, rendering engine, fake API fixture, and font stack. Comparison to PNG mockup cannot have identical runtime information because mockup displays fictional values and controls unsupported by backend.
- Functional regression suite must pass; HTML document should not overflow horizontally at four viewports.
- Automated pixel MAE over unaligned text is descriptive only, not a quality score; inspect overlays visually.
