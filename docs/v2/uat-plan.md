# User Acceptance Test plan

## Ambiente e governance

UAT usa stack release-candidate isolato, dataset sintetico riconoscibile, e-mail/canali sink, Clock controllabile solo in fixture e nessuna connessione a V1. Ogni tester riceve uno o più account con ruoli espliciti; nel post-RC1 si verifica deny cross-context, cambio amministrativo e nuovo login con account single-role distinti. Product owner coordina; stakeholder di [stakeholders.md](stakeholders.md) firmano il proprio ambito; Privacy/Security approvano i controlli trasversali.

## UAT Core moderato

Quando realisticamente disponibili, 3–5 partecipanti svolgono quattro journey principali: Reception, Doctor, Patient e SysAdmin. Per ogni journey si misurano completion, tempo, errori, richieste di assistenza e feedback qualitativo. I risultati non sono presunti in FASE 0.

| Journey | Percorso principale |
|---|---|
| Patient | activation, own-scope, search/booking/cancel, notification/report access |
| Reception | Patient/invito, booking/room automatica, check-in/no-show senza body clinico |
| Doctor | PRE_VISIT/ACTIVE_CARE, Encounter, Report FINAL/amendment e documenti autorizzati |
| SysAdmin | staff invite, role/session governance e conferma di nessun accesso clinico |

## Structured acceptance checklist

| ID | Persona | Scenario/criterio |
|---|---|---|
| UAT-01 | Patient | attiva account con invito, accede soltanto al Patient collegato |
| UAT-02 — HISTORICAL RC1 | Multi-role | scenario originale di switch, non applicabile al nuovo prodotto; evidence preservata |
| UAT-03 | Patient | cerca first available, prenota, riceve notifica, retry non duplica |
| UAT-04 | Patient | reschedule/cancel a ≥24h; sotto soglia riceve errore chiaro |
| UAT-05 | Reception | crea Patient/consenso/invito senza vedere corpo clinico |
| UAT-06 | Reception | prenota con room automatica, check-in e gestione no-show/cancel con reason |
| UAT-07 | Doctor | PRE_VISIT vede solo minimo; ACTIVE_CARE apre dossier necessario |
| UAT-08 | Nurse | worklist assegnata consente Observation; rimozione revoca accesso |
| UAT-09 | Doctor | start/complete Encounter e Appointment diventa FULFILLED atomicamente |
| UAT-10 | Doctor/Patient | finalizza report, Patient notificato; FINAL readonly; amendment preserva versione |
| UAT-11 | Patient/Doctor | upload/download documento autorizzato; ruolo estraneo negato |
| UAT-12 | Health Manager | crea/revoca LONGITUDINAL con reason senza acquisire accesso clinico |
| UAT-13 | Auditor | ricerca/esporta audit senza corpo clinico; query audidata |
| UAT-14 | SysAdmin | invita staff, assegna/revoca ruolo/sessioni senza accesso clinico |
| UAT-15 | Tutti | flussi tastiera/mobile/errori e session expiry sono comprensibili |
| UAT-16 | Operations | backup+restore temporaneo, readiness e smoke soddisfatti |

Gli item 01–16 sono una checklist strutturata di acceptance: 01/03/04 confluiscono nel journey Patient; 05/06 nel journey Reception; 07/09/10/11 nel journey Doctor; 14 nel journey SysAdmin. Nel piano HISTORICAL RC1, Multi-role, Nurse, Health Manager e Auditor erano security acceptance; accessibility e session expiry sono accessibility acceptance; backup/restore è operations acceptance. Non sono sedici UAT moderati equivalenti.

## Criteri di accettazione

`Severity 1` significa authorization/privacy violation, data loss/corruption, stato clinico/amministrativo pericolosamente errato o indisponibilità totale Core senza workaround. `Severity 2` significa workflow Core inutilizzabile o materialmente errato senza workaround ragionevole, senza breach/corruption confermati.

Gate: zero Severity 1 irrisolte e zero Severity 2 irrisolte nei quattro journey Core. Security/operations/accessibility checklist applicano inoltre i propri gate. Ogni esito registra build/commit, migration head, dataset version, actor role, pass/fail, defect ed evidence. Nessun workaround che richieda bypass sicurezza è accettabile.

Feedback che cambia una policy congelata torna a ADR/traceability e rende la fase non Ready; non si corregge silenziosamente in UAT.

## UAT post-RC1 (PLANNED)

UAT-F30-01: tre accessi, context errato negato. UAT-F30-02: cambio amministrativo,
revoca tutte Session e nuovo login. UAT-F30-03: collisione invito Patient negata
senza enumeration/auto-link. UAT-F32-01: banner/Encounter/Patient coerenti anche
con navigation race. F33 ripete journey/negative matrix, senza ereditare PASS RC1.
