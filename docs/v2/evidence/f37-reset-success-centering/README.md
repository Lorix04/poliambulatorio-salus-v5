# F37 — Password Reset success centering fix

**Date:** 2026-09-21

Scope: visual-only correction requested during F37 manual review.

- Before: success icon/title/subtitle were left aligned inside the centered success card.
- After: success icon/title/subtitle are horizontally centered.
- Success note and `Vai al login` CTA remain full-width.
- Identity/API flow is unchanged: the success card appears only after `resetPassword(token, password)` resolves successfully.

Evidence uses the same project CSS/classes in a deterministic static harness.
