# F47 — Manual Role Review checklist

> Questa checklist deve essere eseguita da una persona su runtime Docker Compose live con soli dati sintetici.
> Non inserire password, cookie, token, CSRF o dati reali nelle evidence.

## Prerequisiti

- stack release candidate avviato con `compose.v2.yml`;
- database demo/test isolato e dati sintetici;
- un account distinto per ciascuno dei sette ruoli;
- DevTools aperti per console/network nei probe di boundary;
- screenshot desktop 1440×900 e mobile 390×844 dove richiesto.

## Paziente — `PATIENT`

Login: `/patient/login` — landing attesa: `/app/patient/home`.

Boundary sensibile: Il Patient vede solo il proprio Patient collegato, appuntamenti/referti/documenti autorizzati e access-log privacy minimizzato; un oggetto di un altro Patient deve essere masked 404.

### [ ] PATIENT-01 — Login, landing e navigazione Patient

**Procedura:** Accedi da /patient/login con account sintetico PATIENT. Verifica landing /app/patient/home e percorri Appuntamenti, Referti, Profilo e Privacy.

**Atteso:** Solo superfici Patient; nessun selettore ruolo; nessun contenuto di altri Patient.

Evidence richieste:
- `patient/01-landing-desktop.png`
- `patient/01-landing-mobile.png`

### [ ] PATIENT-02 — Forced browsing cross-role

**Procedura:** Con sessione Patient apri direttamente /administration/users e almeno una route Staff clinica.

**Atteso:** La route cross-role non viene resa; il client ritorna alla landing Patient. I corrispondenti endpoint protetti restano negati server-side.

Evidence richieste:
- `patient/02-forced-browsing.png`

### [ ] PATIENT-03 — Own-scope e field visibility

**Procedura:** Apri un referto/documento del Patient collegato e prova un public UUID sintetico appartenente a un altro Patient.

**Atteso:** Own resource consentita; cross-Patient masked 404; nessuna identità staff completa nell'access-log privacy.

Evidence richieste:
- `patient/03-own-scope.txt`

### [ ] PATIENT-04 — Logout e session boundary

**Procedura:** Esegui logout e riapri /app/patient/home con la stessa tab.

**Atteso:** Redirect a /patient/login; nessun contenuto Patient rimane disponibile dalla sessione applicativa.

Evidence richieste:
- `patient/04-post-logout.png`

## Reception — `RECEPTION`

Login: `/staff/login` — landing attesa: `/app/reception/today`.

Boundary sensibile: Reception gestisce demografica e workflow amministrativo, ma non legge dossier, body referti o documenti CLINICAL.

### [ ] RECEPTION-01 — Login, landing e workspace Reception

**Procedura:** Accedi da /staff/login con account sintetico RECEPTION. Verifica Agenda di oggi, Agenda, Pazienti, booking e notifiche.

**Atteso:** Solo strumenti Reception e dati amministrativi necessari; nessun workspace clinico.

Evidence richieste:
- `reception/01-landing-desktop.png`
- `reception/01-landing-mobile.png`

### [ ] RECEPTION-02 — Forced browsing verso Doctor/Admin

**Procedura:** Apri direttamente /app/doctor/today e /administration/users.

**Atteso:** Nessuna superficie cross-role viene resa; ritorno a /app/reception/today.

Evidence richieste:
- `reception/02-forced-browsing.png`

### [ ] RECEPTION-03 — Clinical-body deny

**Procedura:** Da sessione Reception prova API dossier/referto/documento CLINICAL con UUID sintetici noti dal dataset review.

**Atteso:** Dossier e body clinici negati secondo policy; la UI non espone scorciatoie cliniche.

Evidence richieste:
- `reception/03-clinical-deny.txt`

### [ ] RECEPTION-04 — Logout e session boundary

**Procedura:** Esegui logout e riapri una route Reception protetta.

**Atteso:** Redirect a /staff/login e nessun riuso della precedente sessione.

Evidence richieste:
- `reception/04-post-logout.png`

## Medico — `DOCTOR`

Login: `/staff/login` — landing attesa: `/app/doctor/today`.

Boundary sensibile: Doctor legge/scrive soltanto nello scope clinico autorizzato da CareRelationship/Encounter ownership e non acquisisce governance o Administration.

### [ ] DOCTOR-01 — Login, landing e workspace Doctor

**Procedura:** Accedi da /staff/login con account sintetico DOCTOR. Verifica Oggi, Accessi/Pazienti, Encounter e Referti.

**Atteso:** Le superfici cliniche autorizzate sono disponibili e coerenti con stato/relationship.

Evidence richieste:
- `doctor/01-landing-desktop.png`
- `doctor/01-landing-mobile.png`

### [ ] DOCTOR-02 — Forced browsing verso Governance/Admin

**Procedura:** Apri direttamente /app/manager/organization e /administration/users.

**Atteso:** Nessuna superficie cross-role viene resa; ritorno a /app/doctor/today.

Evidence richieste:
- `doctor/02-forced-browsing.png`

### [ ] DOCTOR-03 — CareRelationship / IDOR boundary

**Procedura:** Confronta un Patient con relationship valida e un Patient sintetico fuori relazione tramite dossier/referto/documento.

**Atteso:** Lo scope valido è leggibile secondo field policy; l'oggetto fuori relazione è masked 404 e non è enumerabile.

Evidence richieste:
- `doctor/03-relationship-boundary.txt`

### [ ] DOCTOR-04 — Logout e session boundary

**Procedura:** Esegui logout e riapri /app/doctor/today.

**Atteso:** Redirect a /staff/login; nessun dossier rimane accessibile via sessione applicativa.

Evidence richieste:
- `doctor/04-post-logout.png`

## Infermiere — `NURSE`

Login: `/staff/login` — landing attesa: `/app/nurse/today`.

Boundary sensibile: Nurse vede solo Encounter assegnati e task_scope consentiti; non crea/finalizza/emenda Report e perde accesso quando l'assegnazione termina.

### [ ] NURSE-01 — Login, landing e worklist assegnata

**Procedura:** Accedi da /staff/login con account sintetico NURSE assegnato a un Encounter. Verifica Attività di oggi e workspace parametri.

**Atteso:** Solo Encounter assegnati; task scope visibile/coerente e nessun editor referto.

Evidence richieste:
- `nurse/01-landing-desktop.png`
- `nurse/01-landing-mobile.png`

### [ ] NURSE-02 — Forced browsing verso Report Doctor/Admin

**Procedura:** Apri direttamente /app/doctor/reports e /administration/users.

**Atteso:** Nessuna superficie cross-role viene resa; ritorno a /app/nurse/today.

Evidence richieste:
- `nurse/02-forced-browsing.png`

### [ ] NURSE-03 — Assignment revocation boundary

**Procedura:** Prova un Encounter assegnato e uno non assegnato/terminato; verifica anche che report write non sia disponibile.

**Atteso:** Encounter assegnato consentito entro task scope; non assegnato masked 404; report write negato.

Evidence richieste:
- `nurse/03-assignment-boundary.txt`

### [ ] NURSE-04 — Logout e session boundary

**Procedura:** Esegui logout e riapri /app/nurse/today.

**Atteso:** Redirect a /staff/login; nessun dato dell'Encounter resta disponibile via sessione applicativa.

Evidence richieste:
- `nurse/04-post-logout.png`

## Health Manager — `HEALTH_MANAGER`

Login: `/staff/login` — landing attesa: `/app/manager/organization`.

Boundary sensibile: Health Manager amministra master/governance e CareRelationship ma non acquisisce corpo clinico, dossier o privilegi Administration.

### [ ] HEALTH_MANAGER-01 — Login, landing e Governance workspace

**Procedura:** Accedi da /staff/login con account sintetico HEALTH_MANAGER. Verifica Organizzazione, Prestazioni, Professionisti, Privacy e Relazioni assistenziali.

**Atteso:** Governance disponibile nello scope organizzativo; nessun dato clinico di dettaglio.

Evidence richieste:
- `health-manager/01-landing-desktop.png`
- `health-manager/01-landing-mobile.png`

### [ ] HEALTH_MANAGER-02 — Forced browsing verso Doctor/Admin

**Procedura:** Apri direttamente /app/doctor/today e /administration/users.

**Atteso:** Nessuna superficie clinica/Admin viene resa; ritorno a /app/manager/organization.

Evidence richieste:
- `health-manager/02-forced-browsing.png`

### [ ] HEALTH_MANAGER-03 — Governance without clinical-body access

**Procedura:** Gestisci/consulta una CareRelationship sintetica e prova il dossier/referto clinico del Patient correlato.

**Atteso:** La relazione può essere governata con reason; dossier/body clinico resta negato.

Evidence richieste:
- `health-manager/03-governance-boundary.txt`

### [ ] HEALTH_MANAGER-04 — Logout e session boundary

**Procedura:** Esegui logout e riapri /app/manager/organization.

**Atteso:** Redirect a /staff/login e nessun accesso governance con sessione chiusa.

Evidence richieste:
- `health-manager/04-post-logout.png`

## Auditor — `AUDITOR`

Login: `/staff/login` — landing attesa: `/app/auditor/audit`.

Boundary sensibile: Auditor consulta/esporta solo audit metadata consentiti; non riceve body clinico, dossier o gestione account.

### [ ] AUDITOR-01 — Login, landing e Registro audit

**Procedura:** Accedi da /staff/login con account sintetico AUDITOR. Verifica Registro audit, filtri, dettaglio metadata ed export consentito.

**Atteso:** Vista audit metadata-only; nessun corpo clinico o workspace amministrativo.

Evidence richieste:
- `auditor/01-landing-desktop.png`
- `auditor/01-landing-mobile.png`

### [ ] AUDITOR-02 — Forced browsing verso Governance/Admin

**Procedura:** Apri direttamente /app/manager/organization e /administration/users.

**Atteso:** Nessuna superficie cross-role viene resa; ritorno a /app/auditor/audit.

Evidence richieste:
- `auditor/02-forced-browsing.png`

### [ ] AUDITOR-03 — Audit metadata-only boundary

**Procedura:** Ispeziona evento audit clinico sintetico e prova dossier/referto/documento corrispondente.

**Atteso:** Solo metadata audit ammessi; body clinico e documento negati.

Evidence richieste:
- `auditor/03-metadata-boundary.txt`

### [ ] AUDITOR-04 — Logout e session boundary

**Procedura:** Esegui logout e riapri /app/auditor/audit.

**Atteso:** Redirect a /staff/login; nessun registro disponibile con sessione chiusa.

Evidence richieste:
- `auditor/04-post-logout.png`

## Amministratore di sistema — `SYSADMIN`

Login: `/administration/login` — landing attesa: `/administration/users`.

Boundary sensibile: SYSADMIN governa Identity/sessioni/sicurezza senza accesso a dossier, master clinici, report body o documenti clinici.

### [ ] SYSADMIN-01 — Login, landing e Administration workspace

**Procedura:** Accedi da /administration/login con account sintetico SYSADMIN. Verifica Utenti, Ruoli, Sessioni e Sicurezza.

**Atteso:** Solo superfici Identity/security; nessuna navigazione clinica o Health Manager.

Evidence richieste:
- `sysadmin/01-landing-desktop.png`
- `sysadmin/01-landing-mobile.png`

### [ ] SYSADMIN-02 — Forced browsing verso Doctor/Manager

**Procedura:** Apri direttamente /app/doctor/today e /app/manager/organization.

**Atteso:** Nessuna superficie Staff viene resa; ritorno a /administration/users.

Evidence richieste:
- `sysadmin/02-forced-browsing.png`

### [ ] SYSADMIN-03 — No clinical / no master-data escalation

**Procedura:** Prova dossier/referto/documento clinico e un endpoint StaffMember/Practitioner con sessione SYSADMIN.

**Atteso:** Accesso clinico e master Staff/Practitioner negati; restano disponibili solo capability Identity/security esplicite.

Evidence richieste:
- `sysadmin/03-no-clinical.txt`

### [ ] SYSADMIN-04 — Logout e session boundary

**Procedura:** Esegui logout e riapri /administration/users.

**Atteso:** Redirect a /administration/login; nessuna funzione amministrativa con sessione chiusa.

Evidence richieste:
- `sysadmin/04-post-logout.png`

## Chiusura review

Compilare `review.json` con reviewer, ambiente, PASS/FAIL e findings. Zero finding Sev1/Sev2 può restare OPEN.
La validazione finale richiede l'acknowledgement esplicito `F47_MANUAL_ROLE_REVIEWED`.
