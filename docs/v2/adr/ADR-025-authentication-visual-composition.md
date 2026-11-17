# ADR-025 — Authentication visual composition

**Status:** Accepted — F37, 2026-09-21
**Context:** post-RC2 visual work; F0–F33 frozen, F34 Tailwind build layer, F35 Salus Design System and F36 Asset System accepted.

## Decision

1. F37 may restyle only the six public authentication surfaces: Patient login, Staff login, Administration login, Account Activation, Password Recovery and Password Reset.
2. The CURRENT mockups are authoritative for composition, hierarchy, branding, illustration placement and visual tone, but they do **not** override the already validated F30–F33 identity contracts.
3. The three login entry points remain fixed account contexts (`PATIENT`, `STAFF`, `ADMINISTRATION`). No role picker, role switch or alternative-role workflow is introduced.
4. Activation and reset retain the existing token-based backend contract. The UI may add password visibility and password-confirmation controls, but still submits only the canonical token + new password payload.
5. Password recovery remains enumeration-safe. Before the API confirms success, the companion panel uses explanatory copy rather than falsely asserting that a message was sent. After a successful generic recovery response it may transition to the success state shown in the mockup.
6. Password reset likewise does not show `Password aggiornata` before the reset succeeds. The right-hand companion starts as security guidance and changes to success only after the API call resolves successfully.
7. Authentication artwork is loaded exclusively from the local F36 asset inventory. Functional controls use the local SVG icon helper; no remote font/icon/image dependency is introduced.
8. Desktop composition follows the six CURRENT auth mockups. Compact layouts intentionally collapse decorative story/artwork regions and prioritize the form, preserving keyboard focus, accessible labels, error summary and full functionality.
9. F37 does not modify backend routes, authorization, persistence, session semantics, account provisioning, API envelopes or schema.

## Consequences

- Public authentication is visually aligned with the new Salus brand without reopening identity architecture.
- Some visual differences from the mockups are deliberate: activation/reset keep an explicit code field because the current contract is token based; recovery/reset never display a success claim before the corresponding command succeeds.
- F37 owns `styles/authentication.css`; the core F35 tokens, F36 assets and existing shared form/error primitives remain reusable.
- Later phases may reuse the same visual vocabulary, but must not infer new authentication capabilities from decorative mockup content.
