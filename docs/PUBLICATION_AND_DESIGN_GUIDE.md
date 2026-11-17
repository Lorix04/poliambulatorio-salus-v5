# Copia di pubblicazione e lavoro di design

## Identità e confini

Esportazione del working tree Salus V5 del 17 novembre 2026, branch sorgente salus-v5-sync-20261116. La cronologia locale V2 e il candidato congelato 8D rimangono negli archivi originali. Il primo commit di questa copia costituisce una nuova radice Git.

La pubblicazione iniziale richiede approvazione. Il risultato della scansione dei segreti riguarda il contenuto esportato. I controlli di vulnerabilità delle dipendenze e delle basi container restano gate di sicurezza separati.

## Per ChatGPT Work e Figma

Usare frontend/v2/index.html, identity.css, styles/tokens.css, js/components.mjs e js/shells.mjs come punti di ingresso. I tre contesti di accesso sono Patient, Staff e Administration. I sette ruoli conservano capability e scope lato backend.

I mockup originali sono in docs/v2/evidence, nelle sottocartelle mockup e nel file f42-nurse/mockup_originale.png. Le baseline visive F46 si trovano in tests_v2/visual_baselines/f46. Le tre copie necessarie al comparatore F48 sono in qa/admin_f48_evidence. L’indice corrente è docs/v2/ui-mockup-catalog.md. Sono documenti di design con dati dimostrativi. Le screenshot e i log QA storici citati dalle vecchie evidence rimangono negli archivi locali esclusi.

Preservare logo, palette e tipografia Salus. Desktop e mobile condividono stato e servizi. Il redesign mobile corrente è in styles/mobile-workflows.css. La pagina Patient mantiene la ricerca su tutto il catalogo e l’assenza di fermate Tab invisibili.

L’accesso al repository non autorizza l’importazione automatica di file in Figma o la pubblicazione dei prototipi. Per catturare nuove interfacce avviare un ambiente QA autorizzato con dati sintetici.

## Ripetibilità dei test

Installare requirements.txt in un ambiente backend isolato. Installare requirements.frontend-tests.txt in un altro ambiente per Playwright. Il checkout precedente usava runtime già presenti fuori dal progetto. Qui non sono copiati runtime privati.

Prima di test mutativi verificare insieme APP_ENV=test, SALUS_TEST_DATABASE=1, driver postgresql+psycopg, nome salus_test o salus_test_<suffisso>, percorso dati e storage nuovi, utente owner, ruolo runtime con grant reali e assenza di collegamenti a volumi protetti. Leggere app/v2/platform/safety.py e l’inizializzatore infrastrutturale.

Le cinque esclusioni richieste dal perimetro corrente sono

- tests_v2/test_backup_restore.py::test_real_backup_and_isolated_restore_preserve_database_and_document_bytes
- tests_v2/test_backup_restore.py::test_incomplete_restore_cleans_only_owned_target
- tests_v2/test_v1_migration.py::test_mapping_reconciliation_and_rerun_are_deterministic
- tests_v2/test_v1_migration.py::test_hash_and_document_mismatch_fail_closed
- tests_v2/test_v1_migration.py::test_database_failure_rolls_back_entire_import

Usare --deselect per ciascun nodo. L’inventario visuale mobile separato richiede SALUS_MOBILE_EVIDENCE. I confronti storici dipendono dalle rispettive fixture, font e browser e devono essere valutati rispetto alla versione corrente.

## Dipendenze note

La remediation autorizzata della copia aggiorna certifi e dnspython e usa l’integrazione PostCSS ufficiale per compilare Tailwind. La catena della precedente CLI è esclusa dalle dipendenze della copia. Prima dei test frontend eseguire npm ci --ignore-scripts. I comandi di build e watch sono documentati in README.md. [Dettagli della remediation](publication/DEPENDENCY_REMEDIATION.md)

Il lock Python, le basi Docker e i contratti provengono dal working tree corrente. Le remediation operate nelle copie isolate 8A non sono automaticamente presenti qui. Consultare le fonti del distributore e ripetere gli audit prima di costruire un ambiente operativo. La pubblicazione privata per design non attesta l’idoneità alla produzione.
