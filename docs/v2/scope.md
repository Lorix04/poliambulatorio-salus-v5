# Scope V2

**CURRENT POST-RC1 DESIGN CONTRACT:** [ADR-021](adr/ADR-021-single-role-account-contexts.md).
Account/e-mail distinti fra contesti; niente Person globale, federation, merge,
auto-link o sessioni cross-context. F29 non implementa runtime.

## CORE THESIS

Il Core produce un sistema dimostrabile end-to-end per una singola organizzazione sanitaria con più sedi:

- PostgreSQL, Alembic, configurazione per ambiente, health/readiness e Docker Compose locale;
- identità `User`, sessioni opache server-side, CSRF, inviti, recupero password, account single-role, UserRole storico e contesti Patient/Staff/Administration separati secondo ADR-021;
- `Patient`, `StaffMember`, `Practitioner`, organizzazione, sedi, stanze, servizi e qualifiche;
- autorizzazione deny-by-default che combina permesso, scope, relazione di cura e visibilità campo;
- disponibilità persistente e slot liberi calcolati, booking deterministico, check-in, cancellazione, riprogrammazione e no-show;
- dossier clinico minimo, encounter, osservazioni e report versionati;
- documenti controllati, consenso/privacy, audit sincrono, history, outbox limitato e notifiche in-app;
- API `/api/v2`, frontend Vanilla JS progressivamente modulare, test, accessibilità, performance, UAT, backup/restore e release riproducibile.

## ADVANCED

Restano separati dal Core e richiedono esplicita promozione di scope: login OIDC/SSO, MFA (promossa a requisito di C02 e del gate di produzione per i ruoli staff/amministrativi da [ADR-040](adr/ADR-040-mfa-and-adaptive-authentication-requirement.md)), antivirus/ICAP sui documenti, object storage esterno, PostgreSQL Row-Level Security, scheduling multi-risorsa complesso, dashboard analitiche avanzate, notifiche e-mail/SMS, osservabilità distribuita, HA e autoscaling.

## FUTURE WORK

Sono fuori dalla tesi Core: microservizi, multi-tenancy tra organizzazioni indipendenti, interoperabilità FHIR completa, telemedicina, pagamenti, prescrizione elettronica, app native, AI clinica e decision support.

## Esclusioni esplicite

- Nessun microservizio: l'architettura è un Modular Monolith.
- Nessuno slot libero persistito.
- Nessun self-link arbitrario `User`–`Patient`.
- Nessuna somma implicita dei privilegi di più ruoli.
- Nessun accesso clinico derivato dal solo ruolo.
- Nessun contenuto clinico in audit, notification o log applicativo.
- Nessun aggiornamento in-place di un report `FINAL`.
- Nessuna Room normalmente scelta dal paziente.
- Nessun mega-refactor frontend preventivo.
- Nessuna migrazione V1 o implementazione V2 durante FASE 0.

## Assunzioni congelate

Una sola `Organization`, timezone operativa `Europe/Rome`, lingua primaria italiana, valuta EUR, browser evergreen, PostgreSQL come unico database runtime V2. Il dataset dimostrativo resta sintetico. Le policy cliniche e privacy devono essere validate in UAT prima del rilascio; la specifica non sostituisce una valutazione legale o medico-organizzativa.
