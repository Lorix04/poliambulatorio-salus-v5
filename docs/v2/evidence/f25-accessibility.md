# FASE 25 — Accessibility evidence

Date: 2026-09-15. Target and design reference: WCAG 2.2 AA. This evidence is
not a certification and does not claim that automated scanning can establish
complete conformance.

## Automated checks

`axe-core` 4.10.3 ran with the `wcag2a`, `wcag2aa`, `wcag21aa`, and `wcag22aa`
tags in Chrome 152 against the real Docker-served frontend and API, using the
isolated synthetic `salus_test_a11y` database.

| Rendered context | Violations | Incomplete | Passed rules |
| --- | ---: | ---: | ---: |
| Login/account tools | 0 | 0 | 22 |
| Reception and scheduling | 0 | 0 | 23 |
| Doctor, clinical workspace, reports/documents | 0 | 1 | 22 |
| Patient portal/privacy/notifications | 0 | 0 | 22 |
| Auditor/audit/notifications | 0 | 0 | 22 |

The single Doctor incomplete result was a contrast determination on a textarea
partially obscured by its own rendered control surface. Manual computed-style
inspection confirmed explicit `#18324a` text on white (approximately 13.2:1),
and the textarea now shares the same explicit control styling as inputs.

## Manual browser and keyboard checks

The in-app browser rendered the application at 390x844, 768x900, 1024x768,
and 1440x900. At each viewport `documentElement.scrollWidth` equalled
`clientWidth`. A 320 CSS-pixel viewport (the WCAG 400% reflow reference) was
also checked after the reflow correction: 305 CSS pixels client and scroll
width, with no document-level horizontal scrollbar.

- Tab and Shift+Tab traverse native controls in DOM/visual order;
- the explicit 3 px amber focus indicator is visible, including on primary
  buttons and selects;
- Enter submits login and Space expands/collapses the account tools;
- the modal dialog traps focus natively, starts on `Torna indietro`, closes
  with Escape, and restores focus to the invoking `Crea correzione` button;
- controls meet the 44 CSS-pixel target height; disabled controls are genuinely
  disabled and not conveyed by color alone;
- labels, headings, landmarks, live regions, dialog names, and button names are
  exposed in the accessibility tree;
- long UUIDs, email addresses, JSON/detail blocks, textarea content, and form
  controls reflow without clipping;
- browser console reported no warning or error during the tested journeys.

The role-selector data and active-role behavior also remain covered by the
versioned frontend identity tests. The deterministic demo users expose one role
each, so the multi-role chooser itself was verified through those component
tests rather than by inventing a new manual demo account.

## Findings corrected

1. `.mjs` responses were served as `application/octet-stream`; `nosniff`
   correctly blocked the application bootstrap. Nginx now declares
   `application/javascript` for `mjs` and a deployment regression test enforces
   it.
2. Sensitive forms now declare POST so a missing script cannot put credentials
   or recovery tokens in a URL query string.
3. Textarea styling, visible focus, disabled-state affordance, long-content
   wrapping, and narrow-viewport control sizing were made explicit.

After these corrections, automated and manual evidence contains no unresolved
WCAG 2.2 AA blocker or major finding within the implemented Core UI.
