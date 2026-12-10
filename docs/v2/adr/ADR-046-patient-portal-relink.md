# ADR-046 — Ricollegamento dell'account portale precedente dello stesso paziente (C04.2, F34)

- **Stato:** ACCETTATA per C04.2. È una decisione autonoma registrata in
  `artifacts/qa-salus-v5-claude-c04_2-20261209/C04_2_PRODUCT_DECISIONS.md` (D-04…D-11), da confermare all'approvazione
  del checkpoint.
- **Origine:** requisito C04.2 §2 dell'utente: un percorso RELINK sicuro per un account esistente, già scollegato dal
  medesimo paziente.
- **Sostituisce parzialmente ADR-021, solo per questo caso.** ADR-021 dice che lo storico dei link REVOKED non autorizza
  a riutilizzare *automaticamente* il vecchio User. Quella regola resta valida: il ricollegamento qui descritto non è
  automatico. È una richiesta esplicita della Reception, dopo la verifica dell'identità allo sportello, seguita da un
  riscatto del paziente con nuova password e nuovo accesso.
- **Non obiettivi:**
  - nessun ruolo, permission o procedura di identificazione nuova;
  - nessun trasferimento di account fra persone;
  - nessun collegamento fra organizzazioni;
  - nessuna migrazione.

## Decisioni

**D1 — Chi e come.**
- Il ricollegamento lo chiede la Reception con la permission esistente `patient.portal.invite`, tramite
  `POST /api/v2/patients/{id}/portal-link/relink` (`reason_code`; risposta 202).
- L'interfaccia chiede di confermare la verifica dell'identità con un documento. Non si conserva alcuna copia né
  alcun dato del documento: solo `reason_code` `IDENTITY_VERIFIED_AT_DESK` e l'evento di audit (C04.3, precisazione 2).
- Il ricollegamento non è una procedura di recupero per sospetta compromissione dell'account (C04.3, precisazione 3):
  in quel caso si revoca l'accesso e si usano reset della password e reset dei fattori con step-up. Questo
  contenimento non ripristina l'accesso al portale (D5); il ripristino dopo una compromissione è in backlog
  (MB-C043-07, `artifacts/qa-salus-v5-claude-c04_3-20261210/C04_3_MANDATORY_BACKLOG.md`).
- Ogni altro ruolo riceve 403; una richiesta anonima riceve 401; un paziente fuori dall'organizzazione o non attivo
  riceve 404.

**D2 — Quale account.** L'account si ricava solo dallo storico dei link di questo paziente: è quello dell'ultimo link
che nomina un account. Non si cerca mai per e-mail. Il ricollegamento è possibile (altrimenti 409
`INVALID_STATE_TRANSITION`, senza modifiche) solo se:
- l'account è `ACTIVE` e ha una password;
- l'e-mail dell'account coincide con l'e-mail registrata del paziente. È una condizione in più, non il criterio di
  ricerca: il token arriva alla casella dell'account;
- l'account non è mai stato collegato a un altro paziente;
- l'account ha un ruolo `PATIENT` corrente, attivo e valido nell'organizzazione del paziente;
- il paziente non ha un link `ACTIVE` né un primo invito `PENDING`.

**D3 — Record.**
- Ogni ricollegamento crea una nuova riga `PatientAccountLink` `PENDING`, che nomina l'account e diventa `ACTIVE` al
  riscatto.
- Le righe `REVOKED` restano immutate (IDN-INV-01), con le loro date: le finestre storiche non si perdono (F49).
- Una seconda richiesta mentre il ricollegamento è `PENDING` riemette il token sulla stessa riga e revoca quello
  precedente.
- Un primo invito (`portal-invitations`) mentre è pendente un ricollegamento riceve 409.

**D4 — Token e riscatto.**
- L'invito ha `purpose=PATIENT_PORTAL_RELINK`, dura 24 ore ed è monouso.
- È consegnato con il canale esistente `patient-invitation` all'e-mail registrata.
- Il riscatto usa lo stesso endpoint `POST /api/v2/auth/invitations/activate` e rispetta la politica del reset della
  password:
  - la password viene validata e deve essere diversa da quella precedente;
  - `credential_version` aumenta;
  - le sessioni e i token di reset `ISSUED` sono revocati;
  - **non** si apre una sessione (204 senza cookie): il paziente deve accedere di nuovo con password e secondo fattore.
- Il secondo fattore e i codici di recupero restano. Se l'account non è più `ACTIVE` il riscatto riceve 400
  `INVALID_OR_EXPIRED_TOKEN`; se le condizioni di D2 non valgono più riceve 409.

**D5 — Revoca.** La revoca di un link (`portal-link/revoke`):
- revoca anche i token di reset della password `ISSUED` dell'account;
- revoca le sessioni, come già faceva.

Un reset fatto dopo la revoca cambia la password ma non concede alcun accesso: il login riceve 403
`PORTAL_ACCESS_UNAVAILABLE`.

**D6 — Audit (solo aggiunte).**

| Momento | Eventi | Attore | Note |
|---|---|---|---|
| Richiesta | `PATIENT_ACCOUNT_LINK_RELINK_ISSUED` e `INVITATION_CREATED` | Reception | `reason_code` |
| Riscatto | `INVITATION_USED`, `PASSWORD_RESET_COMPLETED` e `PATIENT_ACCOUNT_LINK_RELINKED` | l'account | eventuale `SESSION_REVOKED` con `PATIENT_RELINKED` |

**D7 — Concorrenza.** Ordine globale dei lock (dal C04.3): lock consultivo dell'e-mail → users → patient →
invitations → link. Ogni percorso che tocca l'account lo blocca prima del paziente; ogni percorso che tocca inviti e
link blocca prima il paziente. Sotto il lock del paziente invito, attivazione, revoca e correzione dell'e-mail bloccano
gli inviti `ISSUED` prima del link. Due eccezioni:
- la richiesta di ricollegamento (link → invitations, riga sotto), che non può incrociarsi con gli altri percorsi
  perché tutti tengono già il lock del paziente;
- le transazioni del paziente stesso (users → link → patient, ultima riga): si serializzano sulla riga dell'account, e
  invito e ricollegamento rifiutano un link `ACTIVE` prima di qualsiasi lock (sotto, C04.2 L36).

| Operazione | Ordine dei lock |
|---|---|
| Richiesta di ricollegamento | users → patient → link → invitations |
| Riscatto del ricollegamento | users → patient → invitation → link |
| Revoca o ritiro | users (se il link porta un account) → patient → invitations `ISSUED` → link (dal C04.3 F1; prima users → link e patient insieme → invitations) |
| Prima attivazione | lock e-mail → users → patient → invitation → link (dal C04.3 S4; prima patient → invitation → link → users) |
| Invito di prima attivazione | patient → invitations → link (dal C04.2; prima link → invitations); dal C04.3 rifiuta sotto il lock del paziente un link vivo con account |
| Correzione dell'e-mail da parte della Reception | patient → invitations `ISSUED` → link (dal C04.3, SEC-C043-01) |
| Transazioni del paziente | users (FOR SHARE, guardia) → link → patient (invariata) |

Controllo senza lock della richiesta (dal C04.2, invariato): se per lo stesso paziente è in sospeso un invito di prima
attivazione (link `PENDING` senza account), la richiesta di ricollegamento risponde 409 **prima di qualsiasi lock**.
L'invito e il link della prima attivazione sono già confermati quando il riscatto può partire, quindi il controllo li
vede sempre; il controllo sotto lock resta (`test_relink_issue_racing_a_first_time_activation_never_deadlocks`).

Revisione concorrenza C04.2 (L36): quattro casi, corretti; i primi tre riprodotti con un lock tenuto dal test, il quarto con una pausa nel servizio:
- reinvito contro prima attivazione: la prima attivazione blocca prima il paziente (`test_a_reinvitation_racing_a_first_time_activation_never_deadlocks`);
- reinvito contro ritiro dello stesso invito: l’invito blocca gli inviti `ISSUED` prima del link (`test_a_reinvitation_racing_a_withdrawal_never_deadlocks`);
- modifica dei propri recapiti da parte del paziente (la guardia di transazione tiene il link `ACTIVE`, poi il paziente) contro invito o ricollegamento: entrambi rifiutano un link `ACTIVE` prima di qualsiasi lock (necessario per l’invito, difensivo per il ricollegamento, che si serializza già sulla riga dell’account) (`test_a_profile_update_racing_a_reception_invitation_never_deadlocks`);
- revoca che, dopo la lettura senza lock, trova un account che non ha bloccato (attivazione confermata nel frattempo): 409 senza modifiche, la Reception ripete (`test_a_revocation_that_finds_an_account_it_did_not_lock_asks_to_retry`).

Revisione C04.3. S4 e F1 sono riprodotti su PostgreSQL 17 reale come risposta 500 (deadlock) prima della correzione;
il ricontrollo dell'e-mail è una guardia della correzione S4 (il suo RED era un blocco, non un 500). Tutto è corretto
alla causa, senza ritentativi.
- **S4.** Una finestra residua del C04.2: invito e attivazione si completavano tra il controllo senza lock e il lock
  del paziente nel ricollegamento.
  - La prima attivazione legge senza lock l'e-mail del paziente dell'invito. Prende il lock consultivo dell'e-mail e la
    riga dell'account con quell'e-mail, poi il paziente.
  - Sotto il lock del paziente ricontrolla l'e-mail. Se nel frattempo è cambiata risponde 409 senza modifiche
    (`test_a_first_time_activation_rechecks_the_patient_email_under_the_patient_lock`). Una correzione dell'e-mail da
    parte della Reception ritira comunque l'invito (SEC-C043-01, sotto).
- **Variante «fratello».** Aggiornamento del profilo del paziente contro invito. L'invito, sotto il lock del paziente,
  rifiuta (409) un link vivo che è `ACTIVE` o porta già un account, prima di bloccare inviti e link.
- **F1** (revisione DB indipendente). La revoca bloccava `links JOIN patients` senza `OF`, quindi il paziente dopo gli
  inviti e il link: l'ordine inverso di invito e attivazione per un link `PENDING` di prima attivazione. Riprodotto con
  due scenari, ritiro contro reinvito (500 dell'invito) e ritiro contro prima attivazione (500 dell'attivazione).
  - Ora la revoca blocca esplicitamente il paziente, poi gli inviti `ISSUED`, poi solo la riga del link
    (`FOR UPDATE OF patient_account_links`).
  - Test: `test_a_withdrawal_racing_a_reinvitation_never_deadlocks` e
    `test_a_withdrawal_racing_a_first_time_activation_never_deadlocks`.
- **Invariante.** Ogni passaggio di un link ad `ACTIVE` e ogni emissione di ricollegamento prende prima il lock del
  paziente, quindi la lettura del link sotto quel lock è stabile. L'invariante vale per le transizioni verso
  `PENDING` o `ACTIVE`; la revoca non la richiede.

Test in `tests_v2/test_c043_relink_concurrency.py`: otto scenari, `deadlock_timeout` 1 s.
- Solo i due scenari F1 usano un lock tenuto dal test (interleaving controllato).
- S4: pausa dell'attivazione; con la correzione si ferma prima di qualsiasi lock, quindi il GREEN dimostra l'assenza
  di contesa, non un interleaving.
- Aggiornamento del profilo: pausa dell'aggiornamento del paziente mentre il servizio tiene il lock del link
  (interleaving controllato dal servizio).
- Ricontrollo dell'e-mail: un hook sincrono cambia l'e-mail con SQL diretto nello stesso thread; non è uno scenario
  concorrente e non passa dalla Reception, quindi SEC-C043-01 non scatta.
- L'ordine della correzione dell'e-mail (SEC-C043-01) è verificato staticamente; nessuno scenario concorrente lo
  esercita (backlog MB-C043-06).
- Gli scenari con `Barrier` sono prove di coerenza sotto carico, non dimostrazioni di un ordine.
- La mutazione che ripristina ciascun ordine precedente, o che toglie il ricontrollo, fa fallire il test
  corrispondente (campagna MU1–MU3, MU6 del C04.3).

Fuori ambito:
- la creazione dell'utente SYSADMIN di bootstrap non prende il lock dell'e-mail (preesistente, protetta dal vincolo
  unico su `normalized_email`);
- residui Low in backlog:
  - MB-C043-03: il ricollegamento non ha un rifiuto sotto lock se, dopo un cambio di e-mail, esiste un altro account
    con la stessa e-mail;
  - MB-C043-04: l'attivazione prende i lock dell'e-mail e dell'account prima di verificare stato e scadenza del token;
  - MB-C043-05: il token di prima attivazione non è legato alla casella a cui è stato inviato (vedi SEC-C043-01).
- Gli identificativi MB-C043-* sono definiti in
  `artifacts/qa-salus-v5-claude-c04_3-20261210/C04_3_MANDATORY_BACKLOG.md`.

**SEC-C043-01 — Correzione dell'e-mail con un invito in sospeso (dal C04.3).** Quando la Reception cambia l'e-mail
registrata del paziente (chiave normalizzata diversa, anche se l'e-mail viene svuotata) e c'è un invito di prima
attivazione in sospeso (link `PENDING` senza account), l'invito viene ritirato nella stessa transazione:
- link e inviti `ISSUED` passano a `REVOKED`;
- audit `PATIENT_ACCOUNT_LINK_REVOKED` con `reason_code` `PATIENT_EMAIL_CHANGED`.

Senza questa regola il token inviato al vecchio indirizzo restava valido fino a 24 h e permetteva a chi lo
possedeva di creare il primo account portale del paziente. Un ricollegamento in sospeso non viene toccato: il suo
riscatto rifiuta già un'e-mail che non coincide (D2) e la scheda lo mostra come non più completabile (D8). La Reception
invia un nuovo invito al nuovo indirizzo. Test: `tests_v2/test_c043_email_change_invitation.py`.

Limite: la protezione copre solo la correzione tramite `PATCH /api/v2/patients/{id}`. Il token non è legato alla
casella a cui è stato inviato: un cambio di e-mail fatto per un'altra via non lo ritira (MB-C043-05).

Il ricollegamento accetta solo `reason_code` `IDENTITY_VERIFIED_AT_DESK` (422 altrimenti).

Su un indice parziale unico c'è al più un link vivo per paziente e un link `ACTIVE` per account. Sono verificati su
PostgreSQL reale:
- riscatti concorrenti: un solo vincitore;
- richieste concorrenti: un solo link `PENDING` e un solo token valido;
- revoca contro riscatto: nessun errore, esito finale revocato;
- revoca contro login: nessuna sessione residua.

**D8 — Stato per la Reception.** `portal_access.relink_available` (bool) dice se l'azione si applica ora: un account
precedente ancora ricollegabile, oppure un ricollegamento già pendente da riemettere. È solo un'indicazione:
l'endpoint ricontrolla tutto sotto lock.

Dal C04.3 (R1) `portal_access.relink_pending` (bool) dice se l'invito pendente è un ricollegamento (link `PENDING` che
porta già l'account precedente). Con `relink_pending` vero e `relink_available` falso il ricollegamento non può più
essere completato (per esempio l'e-mail del paziente è cambiata): il server rifiuta reinvio dell'invito e del
ricollegamento (409) e la scheda offre solo «Ritira invito», con una spiegazione che non nomina l'account né il motivo.
Dopo un 409 il messaggio è scelto sullo stato ricaricato.

## Conseguenze

- Test: `tests_v2/test_c042_relink.py` (backend, PostgreSQL reale) e `tests_v2/frontend_c042_relink.test.mjs`; C04.3:
  `tests_v2/test_c043_relink_concurrency.py`, `tests_v2/test_c043_r1_portal_state.py`,
  `tests_v2/test_c043_email_change_invitation.py`, `tests_v2/test_c043_relink_expiry.py`,
  `tests_v2/frontend_c043_r1_portal_card.test.mjs`.
- Contratti aggiornati: `api-contracts.md`, `audit-policy.md`, `openapi-v2.json`, `traceability-matrix.md`
  (IDN-031).
- Rischio residuo: se l'e-mail del paziente cambia dopo la revoca, il ricollegamento non è disponibile (D2). Un nuovo
  invito crea un account nuovo, con un'e-mail che nessun account usa ancora.
