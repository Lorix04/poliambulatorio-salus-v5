# ADR-033 — Responsive & accessibility hardening

**Status:** Accepted — F45, 2026-09-22
**Context:** post-F44 Administration. F38 owns the shared shell foundation; F39–F44 own page content fidelity. F45 is a cross-cutting quality pass and must not invent new workflow, data, role or backend capability.

## Decision

1. F45 treats `09_Responsive/01_Mobile_Validation_Variant_A.png` and `09_Responsive/02_Mobile_Validation_Variant_B.png` as verification boards for existing Patient, Reception and Doctor routes, not as new pages or runtime modes.
2. Responsive behavior must support the explicit gate matrix at 1440×900, 1024×768, 768×1024, 412×844, 390×844, 360×800 and 320×800 without document-level horizontal overflow.
3. The Patient compact shell keeps a fixed four-destination bottom navigation (`Home`, `Appuntamenti`, `Referti`, `Profilo`) and reserves bottom safe-area/content space so the navigation does not remove reachable content.
4. Staff and Administration compact navigation remains off-canvas. While open it is exposed as a modal dialog, page content is inert, Tab remains inside the navigation, Escape closes it, and focus is restored to the disclosure trigger.
5. SPA route changes continue to move keyboard focus predictably to the route `main` when navigation requests focus. A dedicated polite status region announces the new page title; the whole application root is not converted into a live region.
6. Shared dialogs retain native `<dialog>`/`showModal()` behavior. F45 adds deterministic initial-focus fallback and retains focus restoration on close.
7. Shared busy-state controls expose `aria-busy`; visual label changes are not the only state signal.
8. Data tables keep semantic `<th scope="col">`/`<td>` structure. Narrow screens may render rows as labelled cards, while table wrappers that can be horizontally scrolled remain keyboard-focusable and visibly focused.
9. The existing 44 px project touch-target token remains the UI design target. The focus indicator remains 3 px in normal rendering and has a forced-colors fallback at least 2 CSS px thick.
10. User preferences are respected with reduced-motion behavior and additional forced-colors/high-contrast CSS treatment. No essential information depends on animation.
11. The exact 1024 px Patient-header overflow is fixed in CSS rather than hidden with `overflow-x: hidden/clip`; horizontal overflow failures must be corrected at the originating layout.
12. F45 modifies V2 frontend modules, CSS, tests and documentation only. It does not change backend authorization, schemas, clinical exposure or V1 behavior.
13. In the current environment, loopback browser navigation is blocked. Visual evidence therefore runs the real production V2 page/shell modules and CSS inside a deterministic `page.set_content(...)` browser harness with contract-shaped mock API data. The supplied responsive-board bitmaps are preserved verbatim and compared against same-viewport BEFORE/AFTER renders; no mockup is reconstructed or fabricated.

## Consequences

- Shared Patient/Staff/Administration surfaces reflow consistently from desktop through 320 CSS px.
- Keyboard users receive stronger focus, modal and route-change behavior without introducing an ARIA-only replacement for native semantics.
- Fixed/sticky chrome accounts for safe areas and focused-element visibility.
- F45 can be rerun as a deterministic quality gate before F46 visual regression work.
- The original F45 Responsive board bitmaps are now part of the evidence set, with mockup-aware Patient/Reception/Doctor BEFORE/AFTER comparison boards. Remaining visual differences are documented contract/IA choices rather than silently invented capabilities.
