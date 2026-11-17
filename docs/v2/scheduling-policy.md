# Scheduling policy

## Modello persistente e slot calcolati

Sono persistenti `AvailabilityTemplate`, `AvailabilityException`, `ClosureDay`, `ScheduleBlock`, `Appointment` e la proiezione tecnica `ResourceOccupancy`. Gli slot liberi **non sono persistiti**:

```text
template + eccezioni + chiusure + block + service/credential + occupancy
→ candidati calcolati dal backend
→ mostrati con istante e slot token
→ interamente rivalidati nella transaction di booking
```

Un template specifica practitioner, location, weekday, local start/end, valid date range e opzionale service scope. Un'eccezione aggiunge o rimuove intervalli datati. ClosureDay chiude organization/location/room. ScheduleBlock occupa practitioner e/o room per un intervallo e reason amministrativo.

## Servizio e intervallo occupato

`HealthcareService` definisce `duration_minutes`, `buffer_before_minutes`, `buffer_after_minutes`, room type, specialties, booking horizon override non superiore al Core e stato. `price_amount` è `NUMERIC(10,2)` nullable con `CHECK >= 0`; `price_currency` è sempre il valore normalizzato `EUR`. Il booking salva `price_amount_snapshot` nullable e `price_currency_snapshot=EUR` insieme a nome, durata e buffer. Gli snapshot non vengono ricalcolati. Il reschedule dello stesso Appointment conserva il prezzo originale; cambiare service è cancel + nuovo Appointment. `ServicePrice` effective-dated è Advanced, non Core.

```text
clinical interval  = [starts_at, starts_at + duration)
occupancy interval = [starts_at - buffer_before,
                      starts_at + duration + buffer_after)
```

Tutti gli intervalli sono half-open `[)`: appuntamenti adiacenti sono ammessi. Durata deve essere positiva e multipla di 5 minuti; buffer non negativi. Lo start candidato avanza di 15 minuti e deve lasciare l'intero occupancy interval nella disponibilità valida.

## Filtri di validità

Un candidato è valido solo se:

1. è futuro/non passato e dentro horizon;
2. service, location, room e practitioner sono attivi/non archiviati;
3. PractitionerService attivo e ProfessionalCredential non scaduta coprono l'istante;
4. template/eccezione rendono disponibile l'intero occupancy interval;
5. nessuna ClosureDay o ScheduleBlock interseca l'intervallo;
6. nessuna occupancy attiva del practitioner o room interseca l'intervallo;
7. room type/capability/capacity è compatibile col service;
8. policy DST e lead time sono soddisfatte.

Ogni condizione viene ripetuta al booking usando stato corrente e lock; uno slot token non è una prenotazione.

## Protezione PostgreSQL

L'estensione `btree_gist` abilita due exclusion constraint deferred-immediate sulla tabella tecnica `resource_occupancy`:

```sql
EXCLUDE USING gist
  (practitioner_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&)
  WHERE (active AND practitioner_id IS NOT NULL);

EXCLUDE USING gist
  (room_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&)
  WHERE (active AND room_id IS NOT NULL);
```

Ogni riga appartiene esattamente a un Appointment o ScheduleBlock tramite due FK nullable e CHECK XOR. `ResourceOccupancy` è una proiezione tecnica persistita e l'unica superficie dei constraint; non è una cache scritta liberamente dall'applicazione. Trigger/funzioni PostgreSQL versionati da Alembic creano, aggiornano e attivano/disattivano la projection a partire dall'owner nella stessa transaction. Il ruolo DB applicativo non può inserire o alterare occupancy arbitrarie. Unique owner impedisce duplicati; reconciliation periodica confronta owner, intervallo, risorse e active flag. Integration test e failure injection provano rollback atomico e rilevamento del projection drift.

Semantica Appointment: `BOOKED` e `CHECKED_IN` hanno occupancy active; `FULFILLED` mantiene occupancy active come record storico dell'intervallo realmente usato, buffer finale incluso; `CANCELLED` è inactive; `NO_SHOW` diventa inactive solo dopo conferma. Nuovi booking Core nel passato sono vietati, quindi l'occupancy storica FULFILLED impedisce inserimenti retroattivi anomali. ScheduleBlock active occupa, cancelled inactive.

## Protocollo comune di lock

Tutti i writer che possono cambiare disponibilità o validità condividono la responsabilità concettuale `SchedulingLockManager`: booking, reschedule/cancel, assegnazione Room e modifiche a PractitionerService, ProfessionalCredential, AvailabilityTemplate, AvailabilityException, ClosureDay e ScheduleBlock. Si usa row lock/version quando esiste una riga appropriata e transaction advisory lock per set/calcoli senza singola riga. Le chiavi `(resource_type, resource_id, local_date)` sono ordinate prima dell'acquisizione; per occupancy che attraversano mezzanotte si bloccano tutte le date locali toccate. Booking e reschedule acquisiscono lock advisory condivisi e row lock `FOR SHARE` sulle dipendenze che leggono e rivalidano; i writer amministrativi e di lifecycle acquisiscono gli stessi lock in modo esclusivo. Booking concorrenti possono quindi avanzare in parallelo, mentre ogni modifica alle dipendenze resta serializzata rispetto a loro; i constraint GiST sull'occupancy decidono atomicamente eventuali overlap fra booking. Dopo i lock e prima del commit, il writer rivalida service active, assignment, credential, availability, exceptions, closures, blocks, room compatibility, practitioner/room overlap, horizon e authorization. Il constraint resta l'ultima difesa contro race.

Una violazione è mappata a `SLOT_ALREADY_BOOKED`, mai esposta come errore SQL.

## First available

Input: service, location, intervallo/horizon, eventuale practitioner preferito e requisiti Patient consentiti. Algoritmo:

1. valida input e capability;
2. costruisce l'insieme dei practitioner qualificati/attivi e delle room compatibili/attive;
3. genera start allineati a 15 minuti dai template, applicando eccezioni e DST;
4. forma combinazioni `(starts_at, practitioner, room)` e applica tutti i filtri sopra;
5. ordina **esattamente** per `starts_at ASC`, `practitioner.public_id ASC`, `room.public_id ASC`;
6. restituisce la prima combinazione, o `null` con range esaminato.

Il database deve ricevere `ORDER BY` completo; nessun ordine fisico/casuale. Stesso snapshot dati e Clock produce lo stesso risultato.

## Room allocation

Il Patient sceglie service/location/time e, opzionalmente, practitioner; non sceglie normalmente Room. Il backend seleziona la prima room compatibile disponibile ordinata per `room.public_id ASC` dopo tutti i filtri. Reception può inviare `room_public_id` solo con `appointment.room.override`, reason obbligatoria e audit; il backend verifica compatibilità e disponibilità e non forza un conflitto.

## Booking e retry

`POST /appointments` richiede `Idempotency-Key`. Fingerprint = SHA-256 di method, path, principal User e JSON canonicale (chiavi ordinate, valori temporalmente normalizzati). Scope unique `(user_id, endpoint, key)`. Stesso fingerprint completed restituisce status/body/public ID originali; fingerprint diverso dà `409 IDEMPOTENCY_CONFLICT`. Un retry dopo timeout attende brevemente il record concorrente; se ancora in corso restituisce `409 IDEMPOTENCY_REQUEST_IN_PROGRESS` e `Retry-After`, senza creare un secondo risultato. Record e appointment committano insieme e si conservano almeno per la finestra idempotency Core di 24 ore.

## Reschedule e cancellazione

Reschedule `BOOKED` crea una singola transizione atomica: rivalida nuovo slot, aggiorna snapshot/occupancy/version, conserva before/after in AppointmentHistory, revoca/ricrea PRE_VISIT se cambia practitioner e produce audit/outbox. Patient può farlo fino a 24 ore; Reception con reason secondo permesso. Cancellation disattiva occupancy e relazione nella stessa transaction. Non si cancella cancellando righe.
