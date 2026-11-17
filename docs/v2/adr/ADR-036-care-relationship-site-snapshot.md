# ADR-036 — Snapshot esplicito della sede delle relazioni assistenziali

Stato: Accepted per il collaudo locale V5, 2026-10-29. L'utente ha scelto
esplicitamente «Aggiungere scope di sede e migrazione di test».

Supersedes: la rappresentazione priva di sede di CareRelationship nella policy
e nel domain model, limitatamente all'ambito geografico; le capability per scope,
la durata e le regole di ownership clinica restano normative.

## Problema e decisione

Il filtro di sede sulle sole sorgenti Encounter/Appointment corregge accessi
oltre sede ma esclude anche LONGITUDINAL manuali valide. La relazione registra
`scope_level` e `location_id`, con FK composita verso la stessa organizzazione.
LOCATION richiede sede; ORGANIZATION e UNRESOLVED richiedono sede nulla.

Le nuove relazioni automatiche salvano la sede della sorgente. Per le manuali,
la sede è risolta nell'ordine: input esplicito autorizzato, sede del creatore,
sede corrente del Doctor destinatario quando il creatore opera sull'intera
organizzazione. Una sede incompatibile con l'assegnazione del creatore o del
Doctor viene rifiutata. In assenza di sede serve una selezione esplicita:
`CARE_LOCATION_REQUIRED`, HTTP 422. L'omissione non crea grant globali.

Un principal limitato a sede legge/revoca solo LOCATION corrispondenti. Le
relazioni manuali storiche UNRESOLVED non concedono accesso clinico; restano
visibili alla governance di organizzazione per sostituzione esplicita. Non si
ricava la sede storica dalle assegnazioni correnti di creatore o medico.

## Migrazione, API e sicurezza

`20261029_0016` aggiunge i due campi, CHECK, FK composita e indice. Backfill
esclusivamente da Encounter/Appointment della medesima organizzazione.
Preserva righe, versioni e prove storiche. Downgrade con dati presenti è vietato
(FORWARD_FIX_ONLY); non è una procedura di ripristino ordinaria.

POST longitudinal accetta `location_public_id` opzionale. Il DTO di governance
espone sede e stato di risoluzione. Nessuna nuova permission. Query cliniche,
lista governance e revoca condividono l'ambito. Il comando entered-in-error
controlla anch'esso la sede prima di acquisire l'episodio.

Applicazione autorizzata soltanto sui database di test verificati. Nessuna
migrazione su demo, V1 o ambienti non di test; nessun push/deploy.

## Verifica

RED HTTP: creazione manuale 201 seguita da relazione invisibile e dossier 404.
GREEN atteso: creazione, lista e dossier nello scope; diniego oltre sede e dopo
revoca. Test PostgreSQL includono FK inter-organizzazione e legacy UNRESOLVED.
Evidenze in `qa/v5-work-20261029/` e `tests_v2/test_care_site_scope.py`.
