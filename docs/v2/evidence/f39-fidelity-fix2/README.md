# F39 Patient Portal — fidelity fix 2

Workflow used for each visual surface: approved CURRENT mockup → BEFORE capture from the F39 fidelity-fix baseline → code change → AFTER capture in the same Chromium/Playwright environment → visual comparison.

Pages covered: Home, I miei appuntamenti, Prenota visita, Conferma prenotazione, Referti, Dettaglio referto, Profilo, Privacy, Dettaglio appuntamento.

Functional constraints intentionally preserved while aligning the visuals:
- no invented account feature such as "Cambia password";
- privacy access log remains identity-minimised;
- appointment actions that are not permitted by scheduling rules are shown disabled rather than made operational;
- report metadata is rendered only when available from the patient-facing API projection.

Verification logs are in `logs/`.
