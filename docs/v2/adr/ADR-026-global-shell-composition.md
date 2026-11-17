# ADR-026 — Global application shell composition

**Status:** Accepted — F38, 2026-09-21
**Context:** post-RC2 visual work; F0–F33 frozen, F34 Tailwind foundation, F35 Salus Design System, F36 Asset System and F37 Authentication accepted.

## Decision

1. F38 owns only the authenticated **global shells**: Patient Portal, Staff workspaces and Salus Administration. It may change header, global navigation, sidebar/off-canvas navigation, passive account context, notification drawer, footer and responsive shell composition. It does not restyle page-specific F39+ content.
2. `shells.mjs` remains the single composition layer. Runtime remains Vanilla JS/ES Modules; no new UI framework or runtime dependency is introduced.
3. The single-role model remains authoritative. Role, organization and location are passive context only. F38 does not add a role picker, role switch, role impersonation or client-side authorization decision.
4. Patient navigation is canonicalized in one `PATIENT_NAV` contract and uses the already existing Patient routes. Desktop uses the top navigation from the CURRENT mockups; compact viewports use the same four primary destinations as a viewport-fixed bottom navigation. Compact sticky headers disable `backdrop-filter` so they do not establish a containing block that traps fixed descendants. The Patient header uses the given-name presentation from the CURRENT mockup while the expanded account disclosure retains the full identity. Privacy remains a routed secondary destination owned by Profilo: it is removed from primary desktop/mobile navigation, Profilo stays selected while Privacy is open, and the Privacy page exposes an explicit back link to Profilo. No new Patient route is invented.
5. Staff and Administration use capability-filtered existing routes in an icon sidebar. On compact viewports the same navigation becomes an off-canvas panel with explicit close control, Escape handling, focus containment and backdrop.
6. Staff header context shows only data already present in the authorized session projection. Administration remains visually and semantically separate from clinical workspaces.
7. The account popover is implemented as a disclosure (`button` + `aria-expanded`/`aria-controls`) rather than claiming ARIA `menu` semantics it does not implement. It exposes identity context and only the currently supported action, `Esci`. Mockup actions such as account settings or password change are not rendered until corresponding routes/contracts exist.
8. The notification drawer uses the existing own-account notifications API. It may show title, message, time, read/unread state, per-notification `Segna come letta`, pagination and `Vedi tutte` only where a notifications route already exists. F38 does not invent bulk-read because the current API does not expose it.
9. Header, navigation, main region and footer use native HTML landmarks or labelled navigation regions. Multiple navigation regions have distinct accessible labels.
10. Shared footer links that have no current route remain non-interactive text. Patient Privacy remains an actual route, and the Patient legal line follows the CURRENT shell copy (“Un’organizzazione più sana, insieme.”). F38 does not add placeholder navigation that would lead nowhere.
11. Visual fidelity is checked against the CURRENT global-component and responsive mockups, but functionality remains bounded by validated F30–F33 contracts.

## Consequences

- Authenticated areas share one coherent header/sidebar/account/notification/footer language without duplicating shell logic in page modules.
- Patient compact navigation and Staff off-canvas navigation are derived from the same desktop destinations, reducing responsive drift.
- Account and notification UI remain truthful to available backend capabilities instead of displaying dead mockup controls.
- Page content remains intentionally outside F38; F39–F44 can refine each workspace without reopening global shell behavior.
