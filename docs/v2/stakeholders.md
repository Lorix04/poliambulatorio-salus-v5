# Stakeholder

| Stakeholder | Obiettivo | Decisioni/azioni Core | Vincoli principali |
|---|---|---|---|
| Patient | Prenotare e consultare i propri dati | profilo limitato, appuntamenti propri, report/documenti propri, notifiche | nessun self-link; solo risorse proprie; cancellazione entro policy |
| Reception | Gestire anagrafiche e agenda | pazienti, inviti portale, booking/check-in/cancel/reschedule | nessun corpo clinico; motivo richiesto per override |
| Doctor | Erogare cura e refertare | dossier nello scope di cura, encounter, osservazioni, report | relazione di cura, ruolo attivo e qualifica validi |
| Nurse | Supportare il percorso clinico | worklist assegnata, osservazioni consentite | nessun report finale; visibilità limitata all'assegnazione |
| Health Manager | Governare struttura e accessi longitudinali | sedi, stanze, servizi, disponibilità, CareRelationship manuale | motivazione e audit; nessun corpo clinico di default |
| Auditor | Verificare conformità | ricerca/esportazione controllata di audit e metadata | sola lettura; nessun corpo clinico |
| SysAdmin | Amministrare identità e operazioni | staff invite, ruoli, session revoke, configurazione operativa | nessun corpo clinico; azioni privilegiate auditate |
| DPO/Privacy owner | Validare consenso, retention e data minimization | approva policy e UAT privacy | non è automaticamente un ruolo applicativo Core |
| Operations | Distribuire, monitorare e recuperare | backup, restore, health/readiness, runbook | accesso minimo; segreti fuori dal repository |
| Sviluppo/QA | Implementare e provare la specifica | ADR, contratti, test, evidenze | gate CI e traceability obbligatori |

Il ruolo applicativo rappresenta una capacità contestuale, non un titolo organizzativo. Una stessa persona fisica usa account ed e-mail distinti fra contesti. Ogni account utilizzabile ha un solo ruolo corrente amministrativamente assegnato; nessuna scelta utente. Vedi [ADR-021](adr/ADR-021-single-role-account-contexts.md).
