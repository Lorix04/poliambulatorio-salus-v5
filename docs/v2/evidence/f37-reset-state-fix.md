# F37 Password Reset state correction

## Scope

This correction is limited to the F37 Password Reset presentation/state transition. It does not change the Identity API contract or the required reset token.

## Expected states

- Initial state: only the password reset form is visible and centered.
- Success state: after `identity.resetPassword(...)` resolves successfully, the form card is removed from view and a centered `Password aggiornata` confirmation card is shown.
- Failure state: the reset form remains visible and the existing error handling is preserved.

The success confirmation is exposed as a polite status region so assistive technologies can be notified when the state changes.

## Evidence

- `f37-reset-state-fix/before/password-reset-initial.png`
- `f37-reset-state-fix/after/password-reset-initial.png`
- `f37-reset-state-fix/after/password-reset-success.png`
- `f37-reset-state-fix/after-mobile/password-reset-initial.png`
- `f37-reset-state-fix/after-mobile/password-reset-success.png`

## Validation

- `node --test tests_v2/*.test.mjs`: 73/73 PASS
- `node --test tests/frontend_*.test.js`: 112/112 PASS
- Identity API call remains `identity.resetPassword(token.input.value, password.input.value)`.
