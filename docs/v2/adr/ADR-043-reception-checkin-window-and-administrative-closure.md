# ADR-043 — Reception: finestra di check-in, chiusura amministrativa (MB-03), stato del portale e contesto operatore (C03)

- **Stato:** attuata in C03 (2026-12-05). Commit C03 soggetto ad approvazione separata.
- **Origine:**
  - MB-03 di ADR-037: «percorso amministrativo conclusivo per gli appuntamenti con Encounter invalidato»;
  - finding del collaudo Reception C03 (`C03_FINDINGS_REGISTER.csv`): F01, F08, F09, F10, F11, F22, F23.
- **Non obiettivi:**
  - nessuna nuova regola clinica;
  - nessuna nuova permission e nessun ampliamento del perimetro delle API;
  - nessuna riapertura di slot già utilizzati.

## D1 — Check-in solo nel giorno locale della visita, per pazienti attivi

- **Regola.** `POST /appointments/{id}/check-in` è accettato solo se:
  - il giorno locale (Europe/Rome, la stessa base già usata dal servizio per le credenziali) dell'inizio della visita coincide con il giorno locale corrente;
  - il paziente è `ACTIVE`.
- **Rifiuto.** Negli altri casi la risposta è `409 INVALID_STATE_TRANSITION`, senza effetti: nessun Encounter, nessuna `ACTIVE_CARE`, appuntamento invariato.
- **Motivo.**
  - Prima del collaudo un check-in anticipato apriva `ACTIVE_CARE`, cioè l'accesso al dossier del medico, anche giorni prima della visita. Prima della visita, `care-relationship-policy.md` prevede solo `PRE_VISIT` (accesso minimo).
  - Il check-in di un paziente archiviato o deceduto era accettato.
- **Ammessi.** Restano ammessi gli arrivi in ritardo nello stesso giorno: il ritardo resta derivato (`late`).
- **Test.**
  - Le fixture della catena clinica usano `VISIT_NOW`, il giorno della visita (`tests_v2/test_encounters.py`).
  - Nuovi test in `tests_v2/test_c03_reception_backend.py`, con i confini di fuso orario.

## D2 — Annullamento di un check-in da parte della Reception: non implementato

- **Conflitto documentale.** `state-machines.md` documentava `CHECKED_IN→CANCELLED` «Reception eccezionale», con l'Encounter in `ENTERED_IN_ERROR`. ADR-037, decisione 1, riserva però l'invalidazione ordinaria dell'Encounter al Doctor responsabile.
- **Percorso esistente.** Il Doctor responsabile invalida l'Encounter non avviato e l'appuntamento diventa `CANCELLED` (`clinical/service.py`). La UI Reception lo indica.
- **Alternative per l'utente** (in `C03_MISSING_FEATURES_REPORT.md`):
  - annullamento eccezionale da parte della Reception, con motivo;
  - ritorno a `BOOKED` di un check-in registrato per errore.

## D3 — Chiusura amministrativa di una visita con accesso clinico invalidato (MB-03)

- **Comando.** `POST /appointments/{id}/administrative-closure`:
  - corpo `{reason_code}`, 1–64 caratteri;
  - `If-Match` obbligatorio;
  - solo `RECEPTION` con `appointment.manage`, entro organizzazione e sede (fuori perimetro: 404).
- **Precondizioni.** Viola una qualsiasi e la risposta è `409 INVALID_STATE_TRANSITION`:
  - appuntamento `CHECKED_IN`;
  - Encounter `ENTERED_IN_ERROR`, quindi visita avviata e poi invalidata (ADR-037);
  - nessuna chiusura già registrata.
- **Effetti:**
  - `version + 1`;
  - evento di storico immutabile `ADMINISTRATIVELY_CLOSED` con il motivo;
  - audit `APPOINTMENT_ADMINISTRATIVELY_CLOSED` con `reason_code`;
  - **stato invariato (`CHECKED_IN`) e occupazione attiva**: la visita è avvenuta, lo slot non viene riaperto e non diventa un appuntamento «mai avvenuto»;
  - nessun evento Outbox e nessuna notifica.
- **DTO.** Campo derivato `administratively_closed_at`, `null` se assente, solo per i ruoli staff (assente nelle risposte al Patient, come `room_public_id`), in:
  - dettaglio;
  - lista;
  - proiezione agenda Reception (una query aggiuntiva per pagina).
- **Schema.** Migrazione `20261205_0023`: estende solo `ck_appointment_history_event`. Il downgrade si rifiuta se esistono chiusure.
- **Perché non un nuovo stato.**
  - ADR-037 ha già scelto lo stato invariato con flag derivato per le visite avviate e invalidate.
  - Un nuovo stato avrebbe cambiato il contratto per Patient, Health Manager, filtri, riconciliazione dell'occupazione e importazione V1, senza vantaggi per la sicurezza.

### Conseguenze per ruolo

| Ruolo | Prima | Dopo |
|---|---|---|
| Reception | Badge «Accesso clinico invalidato», nessuna azione; la visita era conteggiata tra le «già gestite» | Azione «Chiudi amministrativamente» con motivo e riepilogo. Prima della chiusura la visita è conteggiata «da chiudere», dopo «chiusa amministrativamente». Per una nuova prestazione serve una nuova prenotazione |
| Patient | Avviso «registrazione invalidata» | Invariato: nessuna notifica, nessun nuovo stato, nessun nuovo campo nelle risposte, nessun motivo esposto (test `test_patient_reads_a_closed_visit_without_the_administrative_closure_field`) |
| Doctor | Encounter `ENTERED_IN_ERROR`, nessun accesso dalla visita | Invariato |
| Nurse | Nessun accesso all'Encounter invalidato | Invariato |
| Health Manager / Auditor | Stato `CHECKED_IN` nei conteggi | Stato invariato; nuovo evento di audit consultabile nel registro |
| Audit | `ENCOUNTER_ENTERED_IN_ERROR` | In più `APPOINTMENT_ADMINISTRATIVELY_CLOSED` (attore, sessione, ruolo, motivo) e l'evento di storico |

## D4 — Stato del portale e revoca di un invito in attesa

- **Stato del portale.** `GET /patients/{id}` aggiunge `portal_access {status, invitation_expires_at}`.
  - Stati: `NONE`, `INVITED`, `INVITATION_EXPIRED`, `ACTIVE`, `REVOKED`.
  - È presente solo per chi ha `patient.portal.invite`, solo nel dettaglio e non nella lista (nessun N+1).
  - Nessun token e nessun dato dell'account.
- **Revoca di un invito in attesa.** `POST /patients/{id}/portal-link/revoke` accetta anche un collegamento `PENDING`, cioè un invito mai riscattato:
  - collegamento `REVOKED`;
  - inviti `ISSUED` revocati, quindi il token non attiva più nulla;
  - audit `PATIENT_ACCOUNT_LINK_REVOKED`.
  - Senza collegamento `PENDING` o `ACTIVE` la risposta resta 404.

## D5 — Contesto operatore nella sessione

- **Contenuto.** `GET /auth/session` aggiunge `workplace {display_name, organization_name, location_name}`:
  - solo con MFA soddisfatta e ruolo attivo diverso da `PATIENT`;
  - `location_name = null` significa tutte le sedi dell'organizzazione;
  - una sola query su `UserRole`, `Organization`, `Location` e `StaffMember`.
- **Solo visualizzazione.** L'autorizzazione resta lato server sullo stesso `UserRole`.
- **Uso nel frontend.** In C03 solo la shell e la panoramica Reception lo usano; per gli altri ruoli è in backlog.
