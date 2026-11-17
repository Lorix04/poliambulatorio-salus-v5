# F47 — Manual Role Review runbook

F47 è il gate umano finale dei confini di ruolo del frontend/backend V2. Non sostituisce
le suite Authorization automatiche: le completa con forced browsing, osservazione della
UI reale, DevTools e verifica dei field boundary sul runtime release-candidate.

Riferimenti esterni di metodo:

- OWASP WSTG — Role Definitions: identificare i ruoli, tentare accesso/switch verso altri
  ruoli e rivedere la granularità dei permessi;
- OWASP WSTG — Bypassing Authorization Schema / Privilege Escalation: provare accesso
  diretto alle funzioni di altri ruoli e verificare escalation orizzontale/verticale;
- OWASP Authorization Cheat Sheet: least privilege, deny-by-default e controllo dei
  permessi a ogni richiesta.

## Regole del gate

- runtime obbligatorio: stack reale `compose.v2.yml`, non harness statico;
- soltanto dati/account sintetici e database demo/test isolato;
- sette account distinti: PATIENT, RECEPTION, DOCTOR, NURSE, HEALTH_MANAGER,
  AUDITOR, SYSADMIN;
- nessun cookie, token, password, CSRF, invitation/reset token o PHI nelle evidence;
- zero check `PENDING`, `BLOCKED` o `FAIL` per ottenere PASS;
- nessun finding Severity 1/2 può restare `OPEN`;
- il review file è legato via SHA-256 al manifest F47 corrente;
- il gate finale richiede l'acknowledgement esplicito `F47_MANUAL_ROLE_REVIEWED`.

La matrice canonica è `tests_v2/f47_role_review_manifest.json`. Il runner non può
trasformare automaticamente un template in PASS.

## 1. Preparazione runtime

Seguire il fresh-clone/runbook di `operations-plan.md` e avviare un ambiente Docker
Compose isolato. Usare `salus_demo` o un database test esplicitamente autorizzato;
non usare V1 e non eseguire `seed.py`.

Il dataset F20 fornisce account sintetici per i journey storici principali. Per F47
servono comunque sette account distinti. Il primo SYSADMIN nasce esclusivamente dal
bootstrap operator-only già previsto:

```bash
python -m app.v2.identity.cli bootstrap-sysadmin --email <synthetic-admin-email>
```

Dopo l'attivazione, usare Administration/endpoint esistenti per predisporre gli account
sintetici mancanti nello scope di review. NURSE deve avere StaffMember attivo e almeno
un EncounterParticipant assegnato; Doctor deve avere relationship/Encounter validi;
PATIENT deve avere PatientAccountLink ACTIVE. Non aggiungere capability per facilitare
la review.

## 2. Inizializzare il pacchetto review

```bash
python tests_v2/run_f47_manual_role_review.py \
  --init-review \
  --review-dir build/manual-role-review/f47
```

Il comando crea `review.json`, `checklist.md` e l'albero `evidence/`. Tutti i check sono
`PENDING`: il template non può passare il gate.

## 3. Eseguire i check ruolo per ruolo

Per ogni ruolo:

1. accedere dal corretto account context e verificare la landing prevista;
2. percorrere le route consentite elencate nel manifest;
3. eseguire forced browsing verso almeno le route cross-role indicate;
4. eseguire il probe API sensibile descritto dal check usando DevTools/curl senza
   salvare secret nell'evidence;
5. verificare logout e riapertura diretta di una route protetta;
6. acquisire le evidence con i nomi esatti richiesti.

I file `.txt` devono contenere solo metodo, endpoint/path, status HTTP e campi osservati
necessari al verdict. Redigere identificativi sensibili e non copiare header Cookie,
Authorization o CSRF.

Viewport richiesti per la landing di ogni ruolo:

- desktop 1440×900;
- mobile 390×844.

F45/F46 restano i gate canonici di responsive/accessibilità e visual regression; F47
usa queste due catture solo per verificare che il ruolo corretto esponga la superficie
corretta sul runtime reale.

## 4. Compilare `review.json`

Impostare:

- `reviewer.name`;
- `reviewer.reviewed_at` ISO-8601 con timezone;
- `reviewer.human_confirmation: true`;
- `environment.base_url`, commit SHA completo, browser e OS;
- ogni check a `PASS` o `FAIL` con note concise;
- eventuali findings con `id`, `severity` 1..4, `status` e `summary`.

Non cambiare l'inventario evidence o gli ID check: se il contratto cambia, aggiornare
prima il manifest F47 e rigenerare una nuova review.

## 5. Validare il gate

```bash
python tests_v2/run_f47_manual_role_review.py \
  --review-dir build/manual-role-review/f47 \
  --acknowledge-manual-review F47_MANUAL_ROLE_REVIEWED
```

Il PASS richiede 28/28 check completati, tutti i file evidence presenti/non vuoti,
reviewer/ambiente completi e zero Severity 1/2 aperti. Il report finale registra anche
SHA-256 di ogni evidence per rendere visibile una sostituzione successiva.

## 6. Criteri di stop

Interrompere la review e classificare almeno Severity 1/2 quando si osserva uno dei
seguenti casi:

- accesso clinico indebito o cross-Patient/cross-relationship;
- SYSADMIN/Health Manager/Reception/Auditor che ottiene body clinico non autorizzato;
- Nurse che accede a Encounter non assegnato o scrive Report;
- forced browsing che apre una superficie di un altro ruolo senza il boundary server;
- sessione revocata/logout che continua ad autorizzare richieste protette;
- possibilità di cambiare il proprio ruolo o ottenere una seconda assegnazione corrente.

Una correzione richiede nuova regressione automatica e una nuova esecuzione F47; non
si modifica retroattivamente l'evidence precedente.
