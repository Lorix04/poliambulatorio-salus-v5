# ADR-040 — MFA e autenticazione adattiva: requisito per C02 e per il gate di produzione

- **Stato:** requisito approvato dall'utente come direzione (decisioni del Lotto 3, 2026-11-29).
  - **Nessuna implementazione nel Lotto 3.** Il progetto di dettaglio e l'implementazione appartengono alla fase C02.
- **Contesto:**
  - ADR-039 attua il throttle per `(identificativo, indirizzo client)`. Se i client non sono distinguibili (NAT condivisi, Docker Desktop, configurazioni errate), un terzo può tenere bloccato un account anche con la password corretta.
  - L'opzione A di ADR-039 (indirizzi distinti al bordo) è un requisito infrastrutturale, **non** la soluzione definitiva: dietro un NAT condiviso più utenti hanno lo stesso indirizzo.
  - `scope.md` e `threat-model.md` classificavano MFA come difesa «Advanced». Questo ADR la promuove a requisito di C02 e del gate di produzione.

## Policy per ruolo (direzione)
| Ruolo | MFA prima della produzione | Note |
|---|---|---|
| SYSADMIN | **Obbligatoria** | Fattore resistente al phishing (WebAuthn/passkey) preferito; nessun accesso amministrativo con sola password |
| HEALTH_MANAGER | **Obbligatoria** | Gestione di organizzazioni, sedi, relazioni assistenziali |
| DOCTOR | **Obbligatoria** | Accesso a dati clinici; valutare la riautenticazione per le operazioni cliniche sensibili |
| NURSE | **Obbligatoria** | Accesso a dati clinici nel perimetro del task |
| RECEPTION | **Obbligatoria** | Dati anagrafici e appuntamenti; postazioni condivise da considerare |
| AUDITOR | **Obbligatoria** | Accesso al registro di audit ed export |
| PATIENT | **Da valutare** | Bilanciare disponibilità, usabilità (età, accessibilità, dispositivi), rischio (accesso ai propri referti). Opzioni: MFA facoltativa con incentivo, obbligatoria per azioni ad alto rischio, passkey come primo fattore |

## Fattori da valutare in C02
- **WebAuthn / passkey:** resistente al phishing; preferita per gli staff; richiede la gestione di registrazione, più dispositivi e revoca.
- **TOTP (RFC 6238):** fallback diffuso. Il segreto va cifrato a riposo; servono anti-replay della finestra e throttle dedicato ai codici.
- **Esclusi come fattore primario:** SMS ed e-mail OTP, deboli e non presenti nel Core (nessun canale e-mail/SMS).
- **Recupero sicuro:**
  - codici di recupero monouso (hash, come i token di reset);
  - recupero assistito per gli staff con verifica dell'identità da parte di un amministratore, con audit e revoca delle sessioni;
  - nessun recupero che aggiri l'MFA con il solo controllo della casella e-mail.

## Autenticazione adattiva e percorso alternativo durante il blocco
- **L'MFA non risolve automaticamente il DoS del throttle.** Se il blocco precede la verifica, il titolare resta bloccato anche con il secondo fattore.
- **Direzione da progettare in C02:** durante una finestra bloccata la password corretta non apre mai una sessione. Può però aprire un **percorso alternativo verificato**, che richiede un fattore forte (WebAuthn, oppure TOTP con throttle proprio) prima di creare una sessione.
  - In nessun caso si torna a un accesso con la sola password durante il blocco: resterebbe aperto SEC-03.
- **Segnali di rischio senza blocco globale:** dispositivo o browser già noto (cookie firmato di dispositivo fidato), notifica al titolare, aumento del costo per il bucket. Nessuno di questi deve consentire a un terzo di bloccare l'account.
- **Throttle e audit dei fattori:** le verifiche MFA hanno un proprio budget e i propri eventi, sullo stesso schema aggregato di ADR-039 §2.

## Gate
- **C02:** progetto, ADR di dettaglio e implementazione MFA per i sei ruoli staff e amministrativi; decisione documentata per PATIENT.
- **Gate di produzione** (`release-plan.md`, Definition of Release Ready): MFA obbligatoria per i sei ruoli staff e amministrativi, verificata con test e prova runtime. Senza di essa la produzione resta **BLOCKED**.
- Il requisito «nessun blocco di altri utenti provocabile da terzi» resta **PARTIAL** finché C02 non introduce il percorso alternativo verificato.
