# ADR-023 — Salus Design System token contract

**Status:** Accepted — F35, 2026-09-20
**Context:** post-RC2 visual work; F0–F33 frozen, F34 Tailwind foundation already accepted.

## Decision

Salus V2 uses a single semantic design-token vocabulary for the post-RC2 visual
work.

1. `frontend/v2/styles/tokens.css` is the runtime source of truth for brand,
   neutral, semantic-state, spacing, typography, shape, focus, elevation,
   layout, layering and motion tokens.
2. Existing semantic component classes (`.button`, `.card`, `.field`, `.badge`,
   `.alert`, `.data-table`, shells and page primitives) consume those tokens.
   F35 does not replace the component API and does not require utility classes in
   production markup.
3. `frontend/v2/styles/tailwind.input.css` maps the same semantic tokens through
   `@theme static`; Tailwind remains an adapter/build tool. Utilities keep the
   `tw:` prefix and Preflight remains omitted.
4. Breakpoint contracts remain aligned with the validated RC2 behavior:
   compact/mobile transition at 48rem and staff-shell transition at 64rem.
5. Focus remains explicit and tokenized. No component may remove visible focus;
   later visual work may strengthen it but cannot rely on color alone for state.
6. F35 is intentionally visually neutral for current RC2 screens. Branding
   assets, Lucide icons, local fonts and mockup-specific visual restyling are
   separate F36+ work.

## Rationale

The application is already a validated Vanilla JS/ES Modules release candidate.
A semantic runtime token layer allows every workspace to share one visual
contract without coupling browser behavior to Tailwind or requiring a framework
migration. Mapping that contract into Tailwind provides faster future styling
while preserving the current component semantics and progressive adoption.

## Consequences

- Existing component CSS can be refactored away from duplicated literal values
  without changing rendered pixels.
- Future `tw:*` utilities must map to Salus theme variables instead of creating a
  second palette or spacing system.
- Dynamic Tailwind class-name construction remains prohibited; candidate names
  must be present as complete strings in browser sources.
- The exact Tailwind CLI output remains reproducible from `tailwind.input.css`;
  when the pinned package is unavailable in an isolated environment, a
  compatibility build may be used only as evidence and must be regenerated with
  the pinned package before final release.
