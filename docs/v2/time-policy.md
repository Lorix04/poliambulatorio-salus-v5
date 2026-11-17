# Time policy

## Clock e persistenza

Il dominio dipende dall'interfaccia `Clock.now() -> aware datetime`. Produzione usa `SystemClock` UTC; test usano `FrozenClock` esplicito. È vietato chiamare direttamente `datetime.now()`, `date.today()` o l'orologio del browser nelle policy.

La timezone organizzativa è IANA `Europe/Rome`. Gli istanti persistiti sono PostgreSQL `timestamptz` e normalizzati UTC. Date civili (`date`) e orari ricorrenti (`time` + timezone) non sono convertiti in istanti fino all'espansione. API restituisce RFC 3339 con offset e, quando utile, `timezone: Europe/Rome`.

## DST

- Un input locale inesistente durante il salto primaverile è rifiutato `422 VALIDATION_ERROR` con dettaglio campo.
- Un input locale ambiguo durante il ritorno autunnale deve includere offset valido per `Europe/Rome`; senza disambiguazione è rifiutato.
- L'espansione di un template non espone candidati inesistenti. Per un orario ambiguo espone due slot distinti, ciascuno con istante/offset e `slot_id` firmato distinto, se entrambi superano i filtri.
- Booking usa l'istante assoluto del candidato, poi verifica che offset e timezone dichiarati corrispondano; non ricalcola da una stringa formattata.
- Durate, buffer, expiry e confronti sono calcolati su istanti UTC; la presentazione usa Europe/Rome.

Test di calendario includono le transizioni Europe/Rome dell'anno corrente e successivo, più confini inclusivi/esclusivi.

## Parametri temporali Core

| Policy | Valore | Semantica |
|---|---:|---|
| slot step | 15 min | candidate start locali allineati al template |
| booking horizon | 180 giorni | `start <= now + 180d`; il passato non è prenotabile |
| patient cancel/reschedule | 24 ore | consentito se `starts_at - now >= 24h` |
| late | 10 min | derivato: `checked_in_at > starts_at + 10m`, non persistito come stato |
| no-show eligibility | 15 min | azione manuale dopo `starts_at + 15m` |
| follow-up | 30 giorni | intervallo half-open dalla completion |
| session Staff | idle 30 min; absolute 8 ore | configurabile; activity server-side autorizzata rinnova solo idle |
| session Patient | idle 60 min; absolute 24 ore | configurabile; activity server-side autorizzata rinnova solo idle |
| invitation | 24 ore | scade all'istante `expires_at` |
| password reset | 30 min | scade all'istante `expires_at` |
| idempotency retention | 24 ore | dalla completion del command |

I confini sono half-open salvo indicazione: valido se `now < expires_at`; cancellazione è valida anche esattamente a 24 ore. Il Core non congela una finestra arbitraria di early check-in: la Reception può effettuare check-in secondo la procedura operativa configurata finché lo stato è BOOKED e il no-show non è stato confermato. Dopo `starts_at + 10m` il ritardo è derivato; dopo `starts_at + 15m` il no-show è eleggibile ma richiede conferma manuale. Fulfillment deriva esclusivamente dalla completion dell'Encounter.

CURRENT POST-RC1: timeout dal solo ruolo assegnato; Staff/Administration 30 minuti idle e 8 ore absolute, Patient 60 minuti e 24 ore. Nessun ruolo alternativo attivabile. Conta come activity soltanto una richiesta API con Session valida che supera authentication e tutti i controlli richiesti dall'endpoint. `/health`, `/ready`, asset statici, richieste anonime e risposte 401/403 non aggiornano activity. L'idle può avanzare ma mai oltre `absolute_expires_at`; il cambio amministrativo revoca tutte le sessioni e richiede nuovo login. Tutte le decisioni usano `Clock`.

## Correzione dell'orologio

Host e DB devono sincronizzarsi via NTP. L'applicazione usa il Clock per policy e il DB `transaction_timestamp()` per created/updated auditabili. Monitoraggio e tolleranze interne dell'orologio sono dettagli operativi non normativi e non alterano le regole di dominio o la readiness Core. Nessuna decisione usa timestamp forniti dal client come “adesso”.

## Test di calendario obbligatori

Oltre ai confini ordinari, i test coprono mezzanotte, fine mese, fine anno, DST gap, DST fold e occupancy interval che attraversa mezzanotte. Per quest'ultimo caso vengono verificate tutte le date locali interessate e lo stesso ordine di lock dello scheduling.
