# F32 — Clinical, governance e Administration

Data self-audit: 2026-09-19. Baseline: `v2` a
`b0e3ea1ff5b71f80602e48890c59b56c98e62f1b`. Branch:
`feat/v2-32-clinical-governance-admin`.

## Esito

F32 implementa le aree Doctor, Nurse, Auditor, Health Manager e Administration
sul design system F31. Non introduce migration, dipendenze, framework, servizi
Identity distinti o capability. Authorization, field policy e scope restano
server-side. Il visual smoke già eseguito su desktop e 390 px è PASS; il gate
completo responsive/accessibilità e RC2 appartengono a F33.

## Projection backend

- Patient create Reception deriva Organization dal principal e rifiuta un
  `organization_public_id` discordante.
- Encounter list/detail/check-in e transizioni restituiscono un contesto
  autorevole Patient–Appointment–Encounter, con nome, data di nascita,
  prestazione, orario, sede e task scope Nurse.
- Report summary espone il binding pubblico all'Encounter; `GET /reports`
  accetta il filtro opzionale `encounter_public_id` sulla query già autorizzata.
- Le projection governance espongono Organization, Locations, Rooms, Services,
  Practitioners/credentials/assignments, Privacy Notice versions e Care
  Relationships. Sono scoped e non includono dossier, osservazioni o report body.
- Administration espone opzioni di provisioning minime, utenti e sessioni
  paginate senza token, hash, CSRF, password o dati clinici. PATIENT e SYSADMIN sono esclusi
  dal normale provisioning Staff.

## Workspace e confini

| Area | Superfici implementate | Confine verificato |
|---|---|---|
| Doctor | worklist paginata, Encounter, safety banner, start/complete, osservazioni, allergie/problemi/farmaci dichiarati, draft/finalize/amendment/versioni, documenti | relazione clinica e autore; contesto da Encounter |
| Nurse | worklist/task scope, Encounter, safety banner, start consentito dal backend e observation entry | nessuna route referto; dossier limitato da participant/task |
| Auditor | registro filtrabile e paginato, Request ID secondario, export JSON | metadati allowlisted; nessun body clinico |
| Health Manager | Organization, Locations, Rooms, Specialties, Services, Staff, Practitioners, informative create/publish/history, relazioni di cura | scope organizzativo; nessun dossier/body clinico |
| Administration | utenti/filtri, dettaglio, stato, ruolo corrente/scope, session metadata/revoke, provisioning e riassegnazione | shell dedicata; nessuna navigazione clinica |

Le pagine sostituiscono il contenuto con loading prima di ogni reload, così il
contesto del Patient precedente non resta visibile. Le liste nuove usano link
di paginazione server; i filtri Auditor e Administration ripartono da pagina 1.
Il frontend non persiste dati sensibili in storage browser e rende dati testuali
con i componenti condivisi.

## Security audit mirato

I test F32 coprono sessione assente, ruolo errato, scope organizzativo errato,
Doctor non correlato, Reception/Auditor/SYSADMIN senza accesso Encounter,
minimizzazione Administration e provisioning senza ruoli PATIENT/SYSADMIN. Il
filtro report per Encounter non risolve oggetti fuori dalla query autorizzata.
I test V2 preesistenti conservano le verifiche Nurse task scope, direct object
access mascherato, UserRole storico, revoca sessioni e mismatch fra Patient,
Staff e Administration login.

## Scostamenti deliberati

- L'export audit resta JSON perché è il contratto runtime; il CSV del mockup non
  è implementato.
- Le tabelle governance sono projection operative di lettura. Le mutation
  lifecycle restano i command canonici già presenti; F32 non aggiunge delete
  distruttivi o editor generici non richiesti.
- I form clinici usano codici del catalogo e campi esistenti. Non introducono
  prescrizione, rich text, autosave o messaggistica.
- Le sessioni Administration sono quelle minimizzate del singolo account e non
  una nuova registry globale. La revoca agisce su tutte le sessioni dell'utente.
- I conteggi sono i `total` delle API paginate; la UI non inferisce totali dalla
  sola pagina corrente.

## Verifica

La campagna finale dalla HEAD candidata ha prodotto:

- backend V2: **432/432 test runtime PASS** sulla host, inclusi migration,
  concurrency, authorization, security e backup/restore; il solo confronto
  OpenAPI incompatibile con la `.venv-v2` fuori lock è **1/1 PASS** nella
  toolchain bloccata, per una copertura complessiva di **433/433**; il client
  PostgreSQL 17 è stato eseguito nel container test esplicitamente guardato;
- frontend V2: **50/50 PASS**;
- V1 backend tramite safe runner: **37/37 PASS**; frontend V1: **112/112 PASS**;
- Python compile e syntax check di 23 file JS/MJS: PASS;
- OpenAPI rigenerata e confrontata con la toolchain bloccata
  `salus-v2-app:rc1-eval`: PASS/no drift;
- dependency check nella toolchain bloccata: 44 requirement applicabili,
  0 mismatch; nessuna installazione o modifica dipendenze;
- workflow policy, repository safety, diff whitespace, secret/artifact e scope
  scan: PASS.

Il resolver corrente trova release transitive più nuove di quelle committate e
la `.venv-v2` host non coincide col lock. Come previsto dal gate è stata usata
la toolchain bloccata, senza aggiornare `requirements.txt` o l'ambiente. Il
primo pass della suite aveva inoltre rilevato una sola aspettativa RC1 sulla
projection SYSADMIN: il test è stato corretto per verificare l'allowlist F32 e
l'assenza di password/token/CSRF; la suite completa successiva è verde.

Gli hash V1 prima e dopo sono invariati: database
`24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811`,
backup `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35`,
`seed.py` `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B`.

## Residuo

F32 non apre F33. Restano a F33 il gate indipendente completo su reflow,
keyboard, tecnologie assistive, contrasto, visual regression, fresh clone e
decisione RC2. Funzioni Advanced restano escluse.

## Independent final gate — separato dal self-audit

Il successivo [gate indipendente](f32-independent-final-gate.md) ha riprodotto
finding su filtri Auditor, catalogo Reception, Organization inattiva, sessioni
scadute, safety banner Report e testo non salvato prima di finalize. Ha inoltre
corretto l'overflow dei tab clinici a 390 px e difetti puntuali dei form.
Il self-audit e i conteggi sopra restano evidence della candidata precedente;
non certificano l'hardening successivo. Il report indipendente registra test e
verdetto del nuovo gate.
