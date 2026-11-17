# F39 — Patient bottom navigation size refinement

## Goal
After Privacy became a child of Profile, the primary mobile navigation contains four destinations. The available width is therefore used to improve legibility rather than keeping the former compact five-destination sizing.

## Before
- 4.25rem navigation height
- 1.15rem icons
- 0.67rem labels on ordinary mobile widths
- 0.62rem labels below 400px

## After
- 4.85rem navigation height plus safe-area inset
- icon size responsive from 1.35rem to 1.6rem
- label size responsive from 0.74rem to 0.82rem on normal mobile widths
- 0.72rem below 400px and 0.68rem only below 352px to keep Appuntamenti on one line
- semibold labels and slightly larger active indicator
- content bottom padding and scroll padding updated to match the larger fixed navigation

## Responsive verification
No horizontal overflow on the nine F39 Patient Portal states at 320, 360, 375, 390 and 412 CSS px. Responsive metrics are stored under `after/mobile-*`.

## Regression
- V2 frontend: 99/99 passed
- V1 frontend: 112/112 passed
- `node --check frontend/v2/js/*.mjs`: passed
