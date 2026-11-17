# F37 Patient landscape edge fix

Visual-only correction requested during manual review of the Patient Portal login.

- Baseline screenshot captured before the change.
- The patient landscape illustration is enlarged and anchored past the left and bottom edges of the patient story viewport.
- No authentication, API, role, route, or data behavior changed.
- Goal: remove the visible inset/gap at the lower-left edge while keeping the illustration clipped by the existing story container.

Validation note: the browser available in this environment is managed and blocks both localhost and file URLs. The saved `after` image is therefore a deterministic visual preview built from the current Salus screenshot plus the exact revised asset geometry; the CSS regression test is the authoritative automated check. Runtime verification should still be repeated in the local Docker demo.
