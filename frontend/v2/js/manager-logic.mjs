/** C07-T8 Health Manager overview — indicator definitions (pure, no DOM). Calendar days are Europe/Rome days
 * (the backend organization_timezone default, used by GET /appointments?local_date); instants are compared as instants. */
const ROME = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome" });
const DAY = 86400000;

/** The Europe/Rome calendar day (YYYY-MM-DD) of an instant. */
export const romeDay = (instant = new Date()) => ROME.format(instant);

const ROME_OFFSET = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Rome", timeZoneName: "longOffset" });

/** The instant (ISO, UTC) at which a Europe/Rome calendar day begins; null for an empty field. Used by the audit filters. */
export function auditDayBoundary(day, daysLater = 0) {
  if (!day) return null;
  // Compute the calendar date in UTC first. Rome's DST transitions do not occur at midnight.
  const midnight = new Date(day + "T00:00:00Z");
  midnight.setUTCDate(midnight.getUTCDate() + daysLater);
  const offset = ROME_OFFSET.formatToParts(midnight).find((part) => part.type === "timeZoneName").value;
  const localMidnight = midnight.toISOString().slice(0, -1) + (offset.slice(3) || "Z");
  return new Date(localMidnight).toISOString();
}

/** A calendar day shifted by whole days (no time-of-day, so DST cannot drift it). */
export function addDays(day, days) {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
}

/** The calendar day of a credential end: a plain date stays as is, a datetime becomes its Europe/Rome day. */
const endDay = (value) => (/^\d{4}-\d{2}-\d{2}$/.test(value) ? value : romeDay(new Date(value)));

/** Practitioners by the state of their professional credential today, counted once each (INT-03).
 * A credential is in force on a day when the server accepts it for booking eligibility (scheduling/service.py compute_slots:
 * status VALID with verified_at set, then `_eligible`): status VALID, verified, and valid_from <= day <= valid_until (a
 * missing valid_from counts as already started). A missing status or verification flag never counts as in force (RV-C07-07 F5;
 * RV-C07-08 N6: a missing status falls in notInForce, a missing flag in unverified; the server always sends both).
 * - expired: none in force and one has lapsed (status EXPIRED, or a VALID one ended before today);
 * - notInForce: none in force and none lapsed (only revoked, pending or future credentials);
 * - expiring: in force, and the cover reachable through contiguous VALID verified credentials ends within today + 30 days
 *   (a renewal starting the day after the current end extends it; a gap, a revoked or an unverified renewal does not; RV01-4);
 * - unverified: none in force, but a VALID credential would cover today if it were verified (not bookable: shown, not hidden);
 * - without: no credential registered. */
export function credentialSummary(practitioners, today = romeDay(), horizon = 30) {
  const limit = addDays(today, horizon);
  const result = { expired: 0, expiring: 0, without: 0, notInForce: 0, unverified: 0, total: practitioners.length };
  for (const row of practitioners) {
    const credentials = (row.credentials || []).filter((item) => item?.valid_until);
    if (!credentials.length) { result.without += 1; continue; }
    const startDay = (item) => (item.valid_from ? endDay(item.valid_from) : null);
    const coversToday = (item) => (startDay(item) === null || startDay(item) <= today) && endDay(item.valid_until) >= today;
    const valid = credentials.filter((item) => item.status === "VALID" && item.verified === true);
    const inForce = valid.filter(coversToday);
    if (!inForce.length) {
      if (credentials.some((item) => item.status === "VALID" && item.verified !== true && coversToday(item))) { result.unverified += 1; continue; }
      const lapsed = credentials.some((item) => item.status === "EXPIRED" || (item.status === "VALID" && endDay(item.valid_until) < today));
      result[lapsed ? "expired" : "notInForce"] += 1;
      continue;
    }
    let cover = inForce.map((item) => endDay(item.valid_until)).sort().at(-1);
    for (let extended = true; extended;) {
      extended = false;
      for (const item of valid) {
        const begins = startDay(item), ends = endDay(item.valid_until);
        if (ends > cover && (begins === null || begins <= addDays(cover, 1))) { cover = ends; extended = true; }
      }
    }
    if (cover <= limit) result.expiring += 1;
  }
  return result;
}

/** ACTIVE LONGITUDINAL relationships whose end lies in (now, now + horizon days]. */
export function expiringLongitudinal(rows, now = Date.now(), horizon = 30) {
  return rows.filter((row) => {
    if (row.scope !== "LONGITUDINAL" || row.status !== "ACTIVE" || !row.valid_until) return false;
    const end = Date.parse(row.valid_until);
    return end > now && end <= now + horizon * DAY;
  }).length;
}

/** C07 final closure N5/F57: the class of a failed Health Manager command (docs/v2/error-catalog.md).
 * - uncertain: no HTTP answer, 408, 5xx or 409 IDEMPOTENCY_REQUEST_IN_PROGRESS (C10.1: the same command is still running) —
 *   the write may have been committed;
 * - conflict: other 409 and 412 — nothing changed, the state moved on (re-read before deciding);
 * - busy: 409 LOCK_WAIT_TIMEOUT (R01 closure Q05) — another operation held the same data, the transaction was rolled back;
 * - session: 401 — refused before any change; the central session handling takes over (no automatic resubmission);
 * - rate_limited: 429 — refused before any change (the contract sends no Retry-After);
 * - validation: 400/422 — refused before any change, the input may be corrected;
 * - refused: any other answered 4xx (403, 404, ...) — refused before any change. */
export function commandOutcome(error) {
  const status = error?.status;
  // C05.1 EXT-C05-01 / C07 final review F1: a 2xx whose body could not be read means the server committed the write.
  if (error?.bodyUnreadable || (Number.isInteger(status) && status >= 200 && status < 300)) return "confirmed";
  if (!Number.isInteger(status) || status === 408 || status >= 500) return "uncertain";
  if (status === 409 && error.code === "LOCK_WAIT_TIMEOUT") return "busy";
  // C10.1 D4 (error-catalog: the same command is still running): its outcome is not known yet, as in doctor-logic/nurse.
  if (status === 409 && error.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS") return "uncertain";
  if (status === 409 || status === 412) return "conflict";
  if (status === 401) return "session";
  if (status === 429) return "rate_limited";
  if (status === 400 || status === 422) return "validation";
  return "refused";
}

/** A 409 that speaks of the data. A given up lock wait (Q05) is a 409 too, but nothing changed and nothing is in conflict;
 * C10.2 B (BL-C101-03): a request still in progress (IDEMPOTENCY_REQUEST_IN_PROGRESS) is not a conflict either, its outcome
 * is unknown. Same classification as commandOutcome. */
export const isConflict = (error) => Number(error?.status) === 409 && commandOutcome(error) === "conflict";

/** C10.2 B: the same request is still running on the server. Its outcome is not known yet: never «nothing changed», never a
 * second submission before `check` (where the user sees whether it was applied). */
export const inProgressText = (check) =>
  `La stessa richiesta risulta ancora in elaborazione e il suo esito non è ancora noto. Non inviarla di nuovo: attendi qualche secondo e ${check} prima di procedere.`;

/** A blocked confirmation is never re-enabled in the same dialog: the user closes it and starts again from the re-read list. */
export const blocksRetry = (outcome) => outcome === "conflict" || outcome === "uncertain" || outcome === "session" || outcome === "confirmed";

/** "confirmed": the server accepted the command but its answer is unreadable; the list must be re-read, never resubmitted. */
export const confirmedText = (what) =>
  `Richiesta accettata dal server, ma la risposta non è leggibile: ${what}. Non ripetere l’operazione: chiudi e verifica l’elenco aggiornato.`;

export const sessionText = (noChange = "nulla è stato modificato") =>
  `Sessione scaduta: la richiesta non è stata eseguita e ${noChange}. Accedi di nuovo e ripeti l’operazione dall’elenco.`;
/** Never sent again by itself: the user decides. The rollback is certain for THIS request only: whoever held the data may
 * be an earlier request of the same user, still in progress. */
export const busyText = (noChange = "questa richiesta non ha modificato nulla") =>
  `Un’altra operazione stava usando gli stessi dati: ${noChange}. Attendi qualche secondo e riprova.`;
export const rateLimitedText = (noChange = "nulla è stato modificato") =>
  `Troppe richieste in poco tempo: ${noChange}. Attendi qualche istante prima di riprovare.`;
