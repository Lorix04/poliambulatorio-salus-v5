# F47 — Manual Role Review evidence

**Data:** 2026-09-22
**Baseline:** F46 — Visual Regression Gate
**Verdict della fase:** **GATE IMPLEMENTATO; REVIEW MANUALE LIVE PENDING**

F47 introduce il gate umano finale sui confini di ruolo senza modificare frontend di
produzione, backend, database, capability o policy autorizzative. Il gate è
intenzionalmente fail-closed: tooling automatico e CI possono verificare struttura,
inventario, evidence e coerenza del review pack, ma **non possono auto-attribuire un
PASS umano**.

## Obiettivo

La review copre esattamente i sette ruoli canonici V2:

1. PATIENT
2. RECEPTION
3. DOCTOR
4. NURSE
5. HEALTH_MANAGER
6. AUDITOR
7. SYSADMIN

Per ciascun ruolo sono richiesti quattro check manuali, per un totale di **28 check**:

- landing/navigation e visibilità del ruolo, con screenshot desktop `1440x900` e mobile `390x844`;
- forced browsing verso una superficie di un altro ruolo;
- verifica di un boundary sensibile tramite richiesta/API osservabile;
- logout e controllo post-logout/stale-session.

Il protocollo completo è in [`../manual-role-review.md`](../manual-role-review.md).

## Implementazione

Sono stati aggiunti:

- `tests_v2/f47_role_review_manifest.json`: manifest versionato dei sette ruoli, route
  protette, boundary, check ed evidence richieste;
- `tests_v2/run_f47_manual_role_review.py`: inizializzazione/validazione fail-closed del
  review pack, binding SHA-256 al manifest, controllo evidence e finding;
- `tests_v2/frontend_f47_manual_role_review.test.mjs`: verifica automatica che manifest,
  router, role codes, account context e guard frontend restino coerenti;
- `docs/v2/manual-role-review.md`: runbook operativo;
- `docs/v2/adr/ADR-035-manual-role-review.md`: decisione architetturale F47.

Il PASS finale richiede esplicitamente:

- reviewer identificato;
- `human_confirmation=true`;
- timestamp ISO-8601 timezone-aware;
- runtime dichiarato `docker-compose`;
- dati esclusivamente sintetici;
- commit SHA a 40 caratteri;
- browser, OS e base URL;
- **28/28 check = PASS**;
- tutte le evidence richieste presenti e non vuote;
- zero finding Severity 1/2 `OPEN`;
- acknowledgement esatto `F47_MANUAL_ROLE_REVIEWED`.

## BEFORE / AFTER visuale

Come richiesto dal protocollo di progetto, prima di introdurre F47 è stato rieseguito
F46 e sono stati conservati i rendering **BEFORE**. Dopo l'implementazione del gate è
stato rieseguito lo stesso visual regression gate e sono stati acquisiti gli **AFTER**.

Confronto diretto BEFORE → AFTER sui 9 screenshot F46:

| Surface | Desktop 1440×900 | Tablet 768×1024 | Mobile 390×844 |
| --- | ---: | ---: | ---: |
| Patient Home | 0 pixel | 0 pixel | 0 pixel |
| Reception Agenda | 0 pixel | 0 pixel | 0 pixel |
| Doctor Encounter | 0 pixel | 0 pixel | 0 pixel |

Dettaglio macchina: [`f47-manual-role-review/visual-before-after.json`](f47-manual-role-review/visual-before-after.json).

Confronti mobile:

- [`patient-home-before-after.png`](f47-manual-role-review/compare-mobile/patient-home-before-after.png)
- [`reception-agenda-before-after.png`](f47-manual-role-review/compare-mobile/reception-agenda-before-after.png)
- [`doctor-encounter-before-after.png`](f47-manual-role-review/compare-mobile/doctor-encounter-before-after.png)

**Conclusione visuale:** F47 non introduce drift UI sulle superfici congelate da F46.

Un confronto ricorsivo del tree `frontend/` contro l’archivio F46 di partenza risulta inoltre **identico**: F47 aggiunge esclusivamente gate, test e documentazione di review.

## Verifiche automatiche eseguite

| Gate | Risultato |
| --- | --- |
| Frontend V2 Node | **155/155 PASS** |
| Frontend V1 Node | **112/112 PASS** |
| Syntax check moduli `frontend/v2/js/*.mjs` | **PASS** |
| F45 responsive/accessibility browser gate | **7/7 viewport PASS** |
| F46 visual gate BEFORE | **9/9 PASS, 0 diff** |
| F46 visual gate AFTER | **9/9 PASS, 0 diff** |
| F47 source-level role review tests | inclusi nei **155/155**, 6/6 PASS |
| F47 PENDING-template negative canary | **FAIL atteso** |

Log conservati in [`f47-manual-role-review/logs/`](f47-manual-role-review/logs/).

### Negative canary

Il template generato con `--init-review` mantiene tutti i 28 check in `PENDING` e non
contiene reviewer/evidence inventati. La successiva validazione, pur passando
l'acknowledgement corretto, è stata respinta come previsto per reviewer/ambiente
mancanti, 28 check non PASS ed evidence assenti.

Questo dimostra che il runner non trasforma un template in un falso PASS. Output:
[`f47-manual-role-review/pending-gate.log`](f47-manual-role-review/pending-gate.log).

## Limiti dell'ambiente corrente

La **review manuale live non è stata dichiarata completata**. Nell'ambiente di lavoro
corrente:

- Docker non è installato, quindi non è possibile avviare lo stack release-candidate
  previsto dal runbook;
- il test backend mirato `tests_v2/test_authorization.py` non arriva alla collection
  perché manca `pwdlib` (`ModuleNotFoundError`), quindi non viene conteggiato come PASS;
- non sono state create evidence fittizie né credenziali reali per simulare la review.

Il log della limitazione backend è:
[`f47-manual-role-review/logs/backend-authorization.log`](f47-manual-role-review/logs/backend-authorization.log).

## Review pack inizializzato

È disponibile un template PENDING in:
[`f47-manual-role-review/review-template/`](f47-manual-role-review/review-template/).

Il reviewer deve eseguire la procedura sul runtime live con sette account sintetici
distinti, compilare `review.json`, produrre le evidence richieste e poi validare con:

```bash
python tests_v2/run_f47_manual_role_review.py \
  --review-dir <review-dir> \
  --acknowledge-manual-review F47_MANUAL_ROLE_REVIEWED
```

Fino a quel momento il verdetto release di F47 resta **PENDING**, come richiesto dal
modello fail-closed.
