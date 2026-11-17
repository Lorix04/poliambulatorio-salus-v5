# Document storage policy

## Architettura

Metadata e relazioni sono in PostgreSQL; bytes sono in storage controllato separato, mai sotto la document root del frontend e mai esposti con URL statico. L'adapter Core è filesystem privato montato in volume dedicato; object storage è ADVANCED senza cambiare il contratto.

`storage_key` è server-generated, non contiene nome Patient o filename originale, usa prefisso ambiente/organization e UUID casuali. Il DB conserva `kind` deterministico (`CLINICAL` o `ADMINISTRATIVE`), category opzionale, filename display sanificato, declared/detected MIME, extension, byte size, SHA-256, storage key, uploader, timestamps, stato e retention/legal hold. La sensibilità non è mai derivata dal filename.

Gli stati Document Core sono esclusivamente `PENDING_UPLOAD`, `AVAILABLE`, `QUARANTINED`, `ARCHIVED`. `PENDING_UPLOAD` è lo stato iniziale canonico e non è scaricabile; non esiste un alias Document `PENDING`.

## Upload

1. autenticare, verificare active role, permission, target e relationship;
2. streammare in file temporaneo fuori web root con limite hard 10 MiB e quota;
3. calcolare SHA-256 e rilevare content signature; consentire solo PDF, JPEG, PNG coerenti con estensione/MIME;
4. rifiutare path traversal, polyglot evidente, file vuoto e metadata filename pericoloso;
5. creare/riservare metadata/link `PENDING_UPLOAD`, spostare atomicamente a key definitiva e verificare il risultato con protocollo compensativo documentato;
6. portare a `AVAILABLE` soltanto dopo store/hash/finalizzazione metadata; se il commit finale fallisce, cancellare temp/finale tramite cleanup idempotente o lasciare solo uno stato non scaricabile da riconciliare; se storage move fallisce, nessun metadata `AVAILABLE`;
7. auditare esito senza filename sensibile se non necessario.

Core non promette antivirus: content detection + allowlist è obbligatorio; scanning antivirus/quarantine automatica è ADVANCED. Un file sospetto passa a QUARANTINED e non è scaricabile.

## Download

`GET /api/v2/documents/{public_id}/content` rivaluta sessione, active role, ownership/scope, CareRelationship/worklist, target link, stato e field policy ad ogni richiesta. Non rilascia storage path. Dopo AuditEvent sincrono, streamma con `Content-Disposition` sicuro, `X-Content-Type-Options: nosniff`, MIME rilevato, cache privata/no-store per clinico e range support opzionale. Link firmati diretti non sono Core.

Reception può scaricare documenti `ADMINISTRATIVE` secondo permission. Per `CLINICAL` vede soltanto metadata minima quando amministrativamente necessaria e non può scaricare body; SysAdmin non può scaricarli. Doctor/Patient seguono policy clinica; Auditor vede solo metadata ammessi. La revoca relationship blocca download immediatamente salvo accesso autore/storico separato previsto.

## Integrità, backup e restore

Un job ricalcola a campione/full SHA-256 e confronta size; mismatch porta QUARANTINED, alert e AuditEvent. Backup consistente comprende dump PostgreSQL, snapshot document volume e manifest `storage_key,size,sha256`, tutti con stesso backup ID. Un restore è riuscito soltanto se ripristina PostgreSQL, bytes e manifest e verifica tutti gli hash/assenza orphan o missing prima dell'authorization smoke. Metadata DB senza file equivale a `RESTORE FAILED`.

Retention segue [data-lifecycle.md](data-lifecycle.md). Il Core non implementa purge automatico dei documenti; un eventuale processo futuro coordinerà bytes e metadata con protocollo idempotente, autorizzazione e legal hold. Encryption at rest è responsabilità volume/infrastruttura Core; TLS protegge il transito.
