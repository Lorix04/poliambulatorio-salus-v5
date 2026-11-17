# Architecture Decision Records

Gli ADR sono normalmente immutable decision records. Stato iniziale: `Accepted — FASE 0, 2026-08-22`. L'audit pre-implementazione del 2026-08-23 ha autorizzato errata/chiarimenti coordinati degli ADR esistenti prima del re-audit; sono registrati in [../decisions.md](../decisions.md). Dopo il re-audit, un cambiamento crea un nuovo ADR con `Supersedes` e non riscrive la motivazione storica.

## F29

[ADR-021](ADR-021-single-role-account-contexts.md) è Accepted e sostituisce ADR-004
e le parti multi-role/switch pertinenti di ADR-003/020, marcate HISTORICAL RC1.

## F34

[ADR-022](ADR-022-tailwind-build-time-layer.md) introduce Tailwind CSS 4 come
solo layer build-time incrementale: runtime Vanilla JS/ES Modules invariato,
Preflight disabilitato e utility prefissate `tw:`.

## F35

[ADR-023](ADR-023-salus-design-system-token-contract.md) definisce
`tokens.css` come contratto semantico runtime e `@theme static` come adapter
Tailwind prefissato, mantenendo invariati component API e rendering RC2.

## F36

[ADR-024](ADR-024-local-asset-and-icon-system.md) definisce asset Salus locali,
mark SVG canonico, subset iconografico SVG locale con provenienza/licenza e
curation delle illustrazioni CURRENT, senza CDN/runtime icon dependency.

## F37

[ADR-025](ADR-025-authentication-visual-composition.md) definisce il restyling
delle sei superfici Authentication, usando i mockup come reference visuale senza
modificare account context, single-role o contratti Identity.

## F38

[ADR-026](ADR-026-global-shell-composition.md) definisce la composizione delle
shell autenticate Patient/Staff/Administration, con navigazione responsive,
account disclosure e notification drawer senza role switching.

## F39

[ADR-027](ADR-027-patient-portal-content-composition.md) definisce il restyling
del contenuto Patient Portal sui mockup CURRENT preservando own-patient booking,
azioni Appointment, report visibility, Profile ETag e proiezioni Privacy già
validate.

## F40

[ADR-028](ADR-028-reception-workspace-composition.md) definisce il restyling del
workspace Reception sui mockup CURRENT mantenendo i contratti amministrativi già
esistenti: agenda/pazienti, booking assistito a quattro passi, dettaglio
appuntamento/check-in e notifiche, senza inventare timeline, campi clinici o
capability assenti.
