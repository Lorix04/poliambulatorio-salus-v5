# Obiettivi e criteri di successo

## Obiettivi

1. Trasformare il prototipo V1 in un sistema con identità e autorizzazione server-side verificabili.
2. Rendere scheduling e transizioni di stato corretti anche sotto concorrenza e retry.
3. Separare appointment amministrativo, encounter clinico e report versionato.
4. Fornire tracciabilità senza copiare il corpo clinico in audit o log.
5. Proteggere documenti, consensi e dati sanitari per ruolo, relazione e campo.
6. Evolvere il frontend Vanilla JS senza perdere usabilità mobile e accessibilità V1.
7. Rendere installazione, migrazione, backup, restore e release riproducibili.

## Risultati misurabili Core

- zero accessi consentiti senza una regola esplicita; test negativi per ogni ruolo e risorsa sensibile;
- zero doppie prenotazioni logiche nei test concorrenti e idempotenti;
- 100% delle transizioni Core coperte da test di dominio e integrazione;
- audit sincrono per mutazioni e letture sensibili, senza payload clinici;
- ripristino provato entro RTO demo di 2 ore e RPO di 24 ore;
- target API definiti in [performance-plan.md](performance-plan.md) sul dataset standard;
- flussi Core completabili da tastiera e verificati rispetto al target WCAG 2.2 AA, senza presentarlo come certificazione già ottenuta;
- fresh clone e smoke test riproducibili dalla documentazione.

## Non-obiettivi della FASE 0

Non produce codice, schema PostgreSQL, migrazioni, container, test runtime o UI V2. Produce un contratto revisionabile che rende le fasi successive deterministiche.
