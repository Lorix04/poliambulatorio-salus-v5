# ADR-024 — Local asset and icon system

**Status:** Accepted — F36, 2026-09-20
**Context:** post-RC2 visual work; F0–F33 frozen, F34 Tailwind build layer and F35 Salus Design System accepted.

## Decision

1. Salus V2 owns a local asset tree under `frontend/v2/assets/`. Production UI does
   not depend on an external image CDN, icon font or remote icon runtime.
2. The canonical brand symbol is `assets/brand/salus-mark.svg`. The `Salus`
   wordmark remains real HTML text in the shared `brand()` component; the generated
   raster logo is reference material, not the runtime logo.
3. The favicon is derived from the same vector mark. Brand geometry has one source
   in the application and is not redrawn separately per shell.
4. Authentication artwork reconstructed from the frozen CURRENT mockups is curated
   and checksummed under `assets/illustrations/`. F36 versions the assets but does
   not place them in the auth layouts; composition/restyle begins in F37.
5. Shared functional iconography uses a reviewed local Lucide-compatible SVG subset
   embedded as node data in `js/icons.mjs`. Only icons actually required by the V2
   shared shell/components are shipped. The corresponding license/provenance is
   versioned under `assets/icons/lucide/`.
6. Improvised Unicode glyphs in the shared shell, common alerts, empty states,
   Reception KPI icons and Patient quick action are replaced with the SVG helper.
   Accessible names remain on the interactive control; decorative SVGs use
   `aria-hidden=true`.
7. F36 does not add font binaries. The F35 resilient typography stack remains
   authoritative (`Inter` when locally available, then `ui-sans-serif`/system
   fallbacks). A typography change would be a separate visual decision and gate.
8. Large geometric/organic PNGs may serve as mockup-derived reference or optional
   production art. If a later page can reproduce them more robustly with CSS using
   F35 tokens, F37+ may do so without changing this asset inventory decision.

## Consequences

- Brand/icon rendering is deterministic and local, with no third-party network
  request from the runtime.
- Shared UI gains coherent SVG icon geometry while preserving the existing
  component/routing/security architecture.
- F36 intentionally has a small visible delta (logo mark + icons); it is not the
  authentication/page restyle.
- Illustration placement, page composition and the full mockup fidelity pass remain
  F37+ scope.
