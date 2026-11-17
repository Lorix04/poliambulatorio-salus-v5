# Poliambulatorio Salus V5 — copia isolata per ChatGPT Work

> **Provenienza:** ricostruzione integrata dai file della V4 e dalle patch V5, REV2, REV3 e REV4. **NON è il checkout V5 verificato sul PC Windows.** Nessun avvio reale su Docker Desktop/Windows o test PostgreSQL autenticato è stato possibile nell'ambiente di confezionamento. Il collaudo E2E resta obbligatorio.

## 1. Prerequisiti

- Windows 10/11, **Docker Desktop** con motore **Linux containers** in esecuzione e `docker compose` v2.
- PowerShell 5.1 o 7. Connessione a Internet per il primo download delle immagini Docker e delle dipendenze.
- Spazio libero sufficiente per immagini Docker, database, log e file allegati.
- Porta **18080** libera su `127.0.0.1`. La porta 8080 non viene usata per non interferire con un'installazione preesistente.
- **Non** eseguire `seed.py` (V1), `docker compose down -v` o migrazioni sul database della vecchia installazione.

## 2. Estrai e configura

1. Estrai lo ZIP nella cartella **padre** `C:\Users\loren\Documents\Tesi`: lo ZIP contiene già la directory `Salus_V5_Work_Test`. Il risultato deve essere `C:\Users\loren\Documents\Tesi\Salus_V5_Work_Test`. Non estrarlo sopra l’installazione preesistente.
2. Apri PowerShell nella directory estratta, che deve contenere `AGENTS.md`, `compose.v2.yml` e `Setup_Salus_V5.ps1`.
3. Esegui, solo per questo processo PowerShell:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Setup_Salus_V5.ps1
```

Questo script **non avvia né modifica** il database: verifica Docker, genera casualmente le password e le chiavi HMAC, produce i sette file segreti, scrive `.env.work.local` e controlla la sintassi di Compose con `docker compose config --quiet`.

Le credenziali si trovano in una cartella privata **sorella**, chiamata `Salus_V5_Work_Test_private\secrets`, non nel progetto/ZIP. Lo setup **non sovrascrive** una configurazione esistente. Se viene interrotto a metà, non ripetere a caso la generazione di nuovi segreti: controlla prima la cartella privata e gli eventuali container/volumi.

## 3. Avvia applicazione e database di test

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Avvia_Salus_V5.ps1
```

Lo script usa il **solo** progetto Docker `salus-v5-work-<hash-del-percorso>`, generato dalla directory di estrazione; avvia PostgreSQL, applica Alembic, avvia API, worker e frontend, quindi esegue una inizializzazione sintetica protetta. **APP_ENV=test**, **SALUS_TEST_DATABASE=1** e il database nominato **`salus_test_work`** sono condizioni obbligatorie. Un errore interrompe lo script senza cancellare volumi.

Per non creare gli account sintetici usa `-SenzaDatiSintetici`. Non portare questa configurazione su reti pubbliche: l'interfaccia è pubblicata solo su loopback.

## 4. Apri l'applicazione

- **Applicazione V2:** <http://127.0.0.1:18080>
- **Health:** <http://127.0.0.1:18080/health>
- **Ready:** <http://127.0.0.1:18080/ready>
- Le API sono esposte tramite `/api/v2/`; la documentazione OpenAPI si trova **all'interno del container backend** su `http://127.0.0.1:8000/openapi.json` e non viene pubblicata direttamente sul PC.

Per il primo smoke test:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Verifica_Salus_V5.ps1
```

Il comando verifica container, salute PostgreSQL, `/health`, `/ready`, frontend e presenza dell'endpoint Agenda in OpenAPI. **Non è un test di autorizzazione E2E.**

## 5. Account locali per Playwright

`Avvia_Salus_V5.ps1` usa `scripts/seed_work_test.py`, che è **bloccato** se non rileva `APP_ENV=test`, `SALUS_TEST_DATABASE=1`, il database `salus_test_work` e il marker dedicato. Crea **due organizzazioni sintetiche**, due sedi per organizzazione, dati clinici di prova sintetici della fixture canonica e account per tutti e sette i ruoli:

`PATIENT`, `RECEPTION`, `DOCTOR`, `NURSE`, `HEALTH_MANAGER`, `AUDITOR`, `SYSADMIN`.

Gli account PATIENT, RECEPTION, DOCTOR e AUDITOR derivano dalla fixture dimostrativa esistente, ma la password dimostrativa pubblica originale **viene sostituita con la password casuale locale**. Gli account NURSE, HEALTH_MANAGER e SYSADMIN sono aggiunti esclusivamente al database di prova.

Le email di login vengono generate con lo schema `<ruolo-in-minuscolo>.<seed-esadecimale>@demo.example.com` per i sei ruoli contestuali delle due organizzazioni. SYSADMIN usa `sysadmin.work@demo.example.com`. I due seed sono `2026102801` e `2026102802` (conversione esadecimale nel nome utente). Il contesto di accesso sul login deve essere **PATIENT**, **STAFF** oppure **ADMINISTRATION** secondo il ruolo.

Per leggere **localmente** la password dei soli account test, senza inserirla in report o chat:

```powershell
Get-Content -Raw ..\Salus_V5_Work_Test_private\secrets\work_test_password
```

La password può essere usata soltanto nella copia isolata. Non riutilizzarla su altri sistemi. Le sedi B vengono inizialmente create senza appuntamenti: i percorsi multisede e tutte le operazioni mutative richiedono ancora un test E2E su Docker Desktop.

## 6. Fermare e consultare i log

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Ferma_Salus_V5.ps1
```

Arresta **solo** i container del progetto isolato; **non elimina** volumi, dati o segreti.

Per i log, in PowerShell dopo aver eseguito Setup, il comando di verifica mostra il nome progetto. Puoi inoltre usare `docker ps` e `docker logs <nome-container>`; evita di copiare output con token/sessioni o dettagli di account in chat.

Per ripulire questo ambiente alla fine, effettua prima un backup dei dati di test che vuoi conservare. Non utilizzare `down -v` o procedure di eliminazione indiscriminata.

## 7. Usare ChatGPT Work per il collaudo reale

Apri ChatGPT **Work** su Windows, seleziona la cartella `Salus_V5_Work_Test` e chiedi a Work di verificare prima `AGENTS.md`, manifest e ambiente; poi aprire **l'URL HTTP effettivo** `http://127.0.0.1:18080` nel browser collegato, verificare gli accessi dei sette ruoli e usare Playwright Chromium reale per screenshot alle viewport **320, 360, 390, 768, 1440 px**. Work dovrà verificare con PostgreSQL di test le autorizzazioni, la revoca delle sessioni e l'isolamento per sede/organizzazione prima di dichiarare la V5 certificata.

**Se il lancio fallisce:** conserva i log del servizio interessato, non modificare il progetto V5 originale e non sostituire il database di test con un database reale. Gli script sono preparati ma **non validati eseguendoli su Windows** in questa consegna. Vedi `REPORT_BUILD_COMPLETO.md`.
