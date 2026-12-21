// C11 P1/P2/P3 (owner mockup 01_paziente_dettaglio_sposta_annulla_mobile.html, REGOLE_DESIGN 4.6-4.13): «Sposta» in three
// steps (day, time, confirmation) and «Annulla» inside the bottom sheet. Every value shown comes from the reading of the
// visit, the catalogue or the availability API; the server decides the change window and re-checks every command.
// Owner defaults 2026-12-21: the site only, never a room (B-01); no practitioner filter (B-04).
import { alertBox, h, setBusy } from "./components.mjs";
import { icon } from "./icons.mjs";
import { bottomSheet } from "./bottom-sheet.mjs";
import { inlineCalendar, shiftDate } from "./date-picker.mjs";
import { uniquePatientSlots } from "./patient-logic.mjs";

const ROME = "Europe/Rome";
export const SLOT_ROW_HEIGHT = 58;
export const SLOT_VISIBLE_ROWS = 4;
const FIRST_HORIZON_DAYS = 59;          // /availability/first with a site: well inside the 180-day core horizon

const fmt = (options) => new Intl.DateTimeFormat("it-IT", { timeZone: ROME, ...options });
const weekdayShort = fmt({ weekday: "short" });
const dayNumber = fmt({ day: "numeric" });
const monthShort = fmt({ month: "short" });
const yearNumber = fmt({ year: "numeric" });
const timeOf = (value) => fmt({ hour: "2-digit", minute: "2-digit" }).format(new Date(value));
const civil = (value) => (value.length === 10 ? new Date(`${value}T12:00:00Z`) : new Date(value));
const clean = (text) => text.replace(".", "").toLocaleLowerCase("it-IT");
/** ISO civil day (Rome) of a server instant. */
export const romeDay = (value) => { const parts = Object.fromEntries(fmt({ year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(value)).map((p) => [p.type, p.value])); return `${parts.year}-${parts.month}-${parts.day}`; };

/** The date box of the detail: «DOM», «27», «dic 2026». */
export function visitDateBox(startsAt) {
  const date = new Date(startsAt);
  return { weekday: clean(weekdayShort.format(date)).toLocaleUpperCase("it-IT"), day: dayNumber.format(date), monthYear: `${clean(monthShort.format(date))} ${yearNumber.format(date)}` };
}

/** «dom 27 dic 2026» for an ISO day or a server instant (read in Rome). */
export function sheetDayLabel(value) {
  const date = civil(value);
  return `${clean(weekdayShort.format(date))} ${dayNumber.format(date)} ${clean(monthShort.format(date))} ${yearNumber.format(date)}`;
}

/** Texts of the two indicators of the slot list, from its scroll position. */
export function slotIndicators(scrollTop, total, rowHeight = SLOT_ROW_HEIGHT, visible = SLOT_VISIBLE_ROWS) {
  const before = Math.max(0, Math.min(total, Math.round(scrollTop / rowHeight)));
  const after = Math.max(0, total - before - visible);
  const plural = (count, word) => `${count} ${count === 1 ? "orario" : "orari"} ${word}`;
  return { before: before > 0 ? plural(before, "prima") : "inizio della giornata", after: after > 0 ? plural(after, "dopo") : "fine della giornata" };
}

export function money(amount, currency = "EUR") {
  if (amount === null || amount === undefined) return "Non indicato";
  const value = new Intl.NumberFormat("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(amount));
  return currency === "EUR" ? `€ ${value}` : `${value} ${currency}`;
}

export function priceOf(row, catalog) {
  if (row.price_amount !== null && row.price_amount !== undefined) return money(row.price_amount, row.price_currency || "EUR");
  const service = catalog?.serviceById?.get?.(row.service_public_id);
  return money(service?.price_amount, service?.price_currency || "EUR");
}

/** What the detail shows, from the reading and the catalogue only (null when unknown: the row is not drawn). */
export function visitFacts(row, catalog) {
  const practitioner = catalog?.practitionerById?.get(row.practitioner_public_id);
  const location = catalog?.locationById?.get(row.location_public_id);
  return {
    practitioner: practitioner ? `Dr. ${practitioner.first_name} ${practitioner.last_name}` : null,
    site: location?.name || null,
    duration: row.duration_minutes ? `${row.duration_minutes} minuti` : null,
    // the booked price snapshot; the catalogue tariff only when the reading has none (as the detail did before C11)
    price: priceOf(row, catalog),
  };
}

const practitionerName = (catalog, id) => { const person = catalog?.practitionerById?.get(id); return person ? `Dr. ${person.first_name} ${person.last_name}` : "Professionista disponibile"; };
const footer = (...children) => h("div", { className: "change-sheet__footer", dataset: { commandActions: "" } }, ...children);  // mountDialog holds Esc while busy
const button = (text, className, onClick, iconName = null, extra = {}) => h("button", { className: `button ${className}`.trim(), type: "button", onClick, ...extra }, iconName ? icon(iconName) : null, h("span", { text }));

/**
 * Opens the sheet. `kind` is "sposta" or "annulla". `today` is the first selectable day (the page passes it).
 * `errorText(error)` / `retryAllowed(error)` / `suspendedError(reason)` are the Patient rules of the detail page.
 */
export function patientChangeSheet({ kind, api, scheduling, row, catalog, today, trigger, isSuspended = () => null, onWindowClosed = () => {}, onStale = () => {},
  onRescheduled = async () => {}, onCancelled = async () => {}, errorText, retryAllowed = () => true, suspendedError, initial = null, onClose = () => {} }) {
  const site = catalog?.locationById?.get(row.location_public_id)?.name || null;
  const scope = { service_public_id: row.service_public_id, location_public_id: row.location_public_id };
  const current = { label: sheetDayLabel(row.starts_at), time: timeOf(row.starts_at), practitioner: practitionerName(catalog, row.practitioner_public_id) };
  let step = 1; let day = initial?.date || null; let slots = null; let selected = null; let first; let blocked = false;
  let suspended = null; let suspendAction = null; let outcome = false; let pending = null;     // pending: the notice shown above the refreshed times
  const sheet = bottomSheet({ id: "patient-change-sheet", className: `change-sheet change-sheet--${kind}`, trigger, onClose: () => onClose() });
  const live = h("p", { className: "sr-only", role: "status" });

  // the same texts as confirmationDialog: the caller's Patient text, otherwise the generic outcome (412: data changed)
  const describe = (error) => {
    const shown = errorText(error) ?? (error?.status === 412 ? "I dati sono cambiati nel frattempo: la modifica non è stata registrata." : "Operazione non completata. Verifica lo stato aggiornato prima di riprovare.");
    return shown && typeof shown === "object" ? shown : { text: shown };
  };
  const fail = (error, area) => {
    const { text, tone = "danger" } = describe(error);
    area.querySelector(".alert")?.remove();
    const failure = alertBox(text, tone); failure.tabIndex = -1; area.prepend(failure);
    blocked = blocked || !retryAllowed(error);
    if (error?.code === "BOOKING_WINDOW_CLOSED") onWindowClosed();
    // C11-QA Q-21: the visit changed meanwhile (412): the page re-reads it and suspends the commands until «Ricarica i dettagli»
    if (error?.status === 412) onStale();
    return failure;
  };
  const runCommand = async (confirm, others, area, command) => {
    if (confirm.getAttribute("aria-busy") === "true") return;
    setBusy(confirm, true); others.forEach((node) => { node.disabled = true; });
    try { if (isSuspended()) throw suspendedError(isSuspended()); await command(); }
    catch (error) {
      // C04 D4: a time taken meanwhile brings back the refreshed times of the same day, with the reason above them
      if (error?.code === "SLOT_ALREADY_BOOKED" && day && confirm.isConnected) {
        pending = describe(error); step = 2; selected = null; slots = null; render(); loadSlots();
        sheet.body.querySelector(".alert")?.focus(); return;
      }
      const failure = fail(error, area);
      setBusy(confirm, false); others.forEach((node) => { node.disabled = false; });
      applySuspension();                                  // a suspension that arrived meanwhile keeps the commands disabled
      if (blocked) confirm.disabled = true;
      failure.focus();
    }
  };

  const suspendNotice = () => {
    if (!suspended) return null;
    return h("div", { className: "patient-reschedule-suspended change-sheet__suspended", role: "status", tabindex: "-1" },
      icon("info"), h("span", { text: suspended }),
      // the page's own way out of the suspension: «Ricarica i dettagli» (stale reading) or «Aggiorna» (window unknown)
      suspendAction ? button(suspendAction.label, "button--secondary change-sheet__reload", (event) => suspendAction.run(event), "rotate-ccw") : null);
  };
  const applySuspension = () => {
    sheet.body.querySelector(".change-sheet__suspended")?.remove();
    const notice = suspendNotice(); if (notice) sheet.body.prepend(notice);
    // «Indietro» and «Mantieni la visita» are exits, not commands: they stay usable
    for (const control of sheet.body.querySelectorAll("button:not(.change-sheet__reload):not(.change-sheet__secondary), [role=listbox]")) {
      if (control.closest(".change-sheet__suspended")) continue;
      if (suspended) { control.dataset.suspended = "true"; if (control.matches("button")) control.disabled = true; else control.setAttribute("aria-disabled", "true"); }
      else if (control.dataset.suspended) { delete control.dataset.suspended; if (control.matches("button")) control.disabled = false; else control.removeAttribute("aria-disabled"); }
    }
  };

  const loadDays = async (from, to) => (await api.availabilityDays({ ...scope, date_from: from, date_to: to })).payload.days;
  const firstFrom = async (from) => api.firstAvailable({ ...scope, date_from: from, date_to: shiftDate(from, FIRST_HORIZON_DAYS) });
  async function loadSlots() {
    const wanted = day;
    try {
      const items = uniquePatientSlots(await scheduling.search({ ...scope, date_from: wanted, date_to: wanted }));
      if (wanted !== day) return;
      slots = items; if (step === 2) render();
    } catch (error) {
      if (error?.name === "AbortError" || wanted !== day) return;
      slots = { error }; if (step === 2) render();
    }
  }

  function stepOne() {
    sheet.setHead({ stepText: "Passo 1 di 3" }); sheet.setTitle("Scegli il giorno");
    const currentBox = h("p", { className: "change-sheet__current", text: `Attuale: ${current.label} · ${current.time} · ${current.practitioner}` });
    const quickText = h("span", { className: "change-sheet__quick-text", text: "Ricerca della prima disponibilità…" });
    const quick = h("button", { className: "change-sheet__quick", type: "button", disabled: true },
      h("span", { className: "change-sheet__quick-icon", "aria-hidden": "true" }, icon("bolt")),
      h("span", {}, h("span", { className: "change-sheet__quick-title", text: "Prima disponibile" }), quickText));
    const showFirst = () => {
      if (first === undefined) return;
      if (!first || first.error) { quickText.textContent = first?.error ? "Prima disponibilità non disponibile al momento" : "Nessuna disponibilità nei prossimi due mesi"; quick.disabled = true; return; }
      quickText.textContent = `${sheetDayLabel(first.starts_at)} · ${timeOf(first.starts_at)} · ${practitionerName(catalog, first.practitioner_public_id)}`;
      quick.disabled = Boolean(suspended);
    };
    quick.addEventListener("click", async () => {
      if (!first || first.error) return;
      day = romeDay(first.starts_at); slots = null; selected = null; step = 3; setBusy(quick, true);
      try { slots = uniquePatientSlots(await scheduling.search({ ...scope, date_from: day, date_to: day })); }
      catch (error) { slots = { error }; }
      selected = Array.isArray(slots) ? slots.findIndex((slot) => slot.starts_at === first.starts_at && slot.practitioner_public_id === first.practitioner_public_id) : -1;
      if (selected < 0) { selected = null; step = 2; }
      render();
    });
    if (first === undefined) { firstFrom(today).then((slot) => { first = slot || null; }, (error) => { first = { error }; }).finally(() => { if (quick.isConnected) showFirst(); }); }
    else showFirst();
    const calendar = inlineCalendar({ id: "patient-change-calendar", min: today, today, value: day, loadDays, legend: "giorni con orari liberi",
      onSelect: (date) => { day = date; slots = null; selected = null; step = 2; render(); loadSlots(); } });
    sheet.body.append(currentBox, quick, calendar.element);
  }

  function emptyDay() {
    const go = h("div", { className: "change-sheet__empty-action" });
    const empty = h("div", { className: "change-sheet__empty" },
      h("span", { className: "change-sheet__empty-icon", "aria-hidden": "true" }, icon("calendar-x")),
      h("p", { className: "change-sheet__empty-title", text: "Nessun orario libero" }),
      h("p", { className: "change-sheet__empty-text", text: "In questo giorno non ci sono disponibilità." }), go);
    firstFrom(shiftDate(day, 1)).then((slot) => {
      if (!slot || !go.isConnected) return;
      const target = romeDay(slot.starts_at);
      go.replaceChildren(button(`Vai a ${sheetDayLabel(target)}`, "button--secondary change-sheet__go", () => { day = target; slots = null; selected = null; render(); loadSlots(); }));
      applySuspension();
    }, () => {});
    return empty;
  }

  function slotList(items) {
    const up = h("p", { className: "slot-picker__indicator", "aria-hidden": "true" });
    const down = h("p", { className: "slot-picker__indicator", "aria-hidden": "true" });
    const list = h("div", { className: "slot-picker__scroll", role: "listbox", "aria-label": "Orari disponibili", tabindex: "0" });
    items.forEach((slot, index) => {
      const on = index === selected;
      const option = h("div", { className: `slot-picker__row${on ? " is-selected" : ""}`, role: "option", "aria-selected": on ? "true" : "false", id: `patient-slot-${index}`, dataset: { index: String(index) } },
        h("span", { className: "slot-picker__time", text: timeOf(slot.starts_at) }),
        h("span", { className: "slot-picker__main" }, h("span", { className: "slot-picker__title", text: practitionerName(catalog, slot.practitioner_public_id) }),
          h("span", { className: "slot-picker__sub", text: [site, priceOf(row, catalog)].filter(Boolean).join(" · ") })),
        icon(on ? "circle-check-big" : "circle", { className: "slot-picker__check" }));
      list.append(option);
    });
    if (selected !== null) list.setAttribute("aria-activedescendant", `patient-slot-${selected}`);
    const indicators = () => { const text = slotIndicators(list.scrollTop, items.length); up.replaceChildren(icon("arrow-up"), h("span", { text: text.before })); down.replaceChildren(icon("arrow-down"), h("span", { text: text.after })); };
    const choose = (index, keepFocus) => {
      if (suspended) return;
      const scroll = list.scrollTop; selected = index; render();
      const next = sheet.body.querySelector(".slot-picker__scroll"); if (!next) return;
      next.scrollTop = scroll;
      const top = index * SLOT_ROW_HEIGHT;
      if (top < next.scrollTop) next.scrollTop = top; else if (top + SLOT_ROW_HEIGHT > next.scrollTop + next.clientHeight) next.scrollTop = top + SLOT_ROW_HEIGHT - next.clientHeight;
      if (keepFocus) next.focus();
    };
    list.addEventListener("click", (event) => { const option = event.target.closest("[role=option]"); if (option) choose(Number(option.dataset.index), false); });
    list.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      event.preventDefault(); choose(selected === null ? 0 : Math.max(0, Math.min(items.length - 1, selected + (event.key === "ArrowDown" ? 1 : -1))), true);
    });
    list.addEventListener("scroll", indicators, { passive: true });
    setTimeout(indicators, 0); indicators();
    return h("div", { className: "slot-picker" }, up, list, down);
  }

  function stepTwo() {
    sheet.setHead({ backLabel: "Giorno", onBack: () => { step = 1; render(); }, stepText: "Passo 2 di 3" }); sheet.setTitle("Scegli l’orario");
    const subtitle = h("p", { className: "change-sheet__subtitle" });
    sheet.body.append(subtitle);
    if (pending) { const notice = alertBox(pending.text, pending.tone || "danger"); notice.tabIndex = -1; sheet.body.append(h("div", { className: "change-sheet__feedback" }, notice)); }
    if (slots === null) { subtitle.textContent = `${sheetDayLabel(day)} · ricerca degli orari…`; sheet.body.append(h("div", { className: "change-sheet__loading", role: "status", "aria-busy": "true" }, h("span", { text: "Caricamento…" }))); return; }
    if (slots.error) { subtitle.textContent = sheetDayLabel(day); const area = h("div", {}); sheet.body.append(area); fail(slots.error, area); return; }
    if (!slots.length) { subtitle.textContent = sheetDayLabel(day); sheet.body.append(emptyDay()); return; }
    subtitle.textContent = `${sheetDayLabel(day)} · ${slots.length} ${slots.length === 1 ? "orario libero" : "orari liberi"}`;
    const error = h("p", { className: "change-sheet__error", id: "patient-slot-error" });
    const label = selected === null ? "Continua" : `Continua · ${timeOf(slots[selected].starts_at)}`;
    const next = button(label, "change-sheet__primary", () => {
      if (selected === null) { error.textContent = "Seleziona un orario per continuare"; return; }
      pending = null; step = 3; render();
    }, null, { "aria-describedby": error.id });
    sheet.body.append(slotList(slots), error, footer(next));
  }

  function stepThree() {
    sheet.setHead({ backLabel: "Orario", onBack: () => { step = 2; render(); }, stepText: "Passo 3 di 3" }); sheet.setTitle("Conferma");
    const slot = slots[selected];
    const card = (title, dayText, time, after) => h("div", { className: `change-sheet__compare-card${after ? " is-after" : ""}` },
      h("span", { className: "change-sheet__compare-label", text: title }), h("span", { className: "change-sheet__compare-day", text: dayText }), h("span", { className: "change-sheet__compare-time", text: time }));
    const compare = h("div", { className: "change-sheet__compare" },
      card("Prima", current.label.split(" ").slice(0, 3).join(" "), current.time, false), icon("arrow-right", { className: "change-sheet__compare-arrow" }),
      card("Dopo", sheetDayLabel(slot.starts_at), timeOf(slot.starts_at), true));
    const facts = h("dl", { className: "change-sheet__rows" }, ...[["Professionista", practitionerName(catalog, slot.practitioner_public_id)], ["Sede", site],
      ["Durata", row.duration_minutes ? `${row.duration_minutes} minuti` : null], ["Tariffa", `${priceOf(row, catalog)} · invariata`]]
      .filter(([, value]) => value).map(([label, value]) => h("div", { className: "change-sheet__row" }, h("dt", { text: label }), h("dd", { text: value }))));
    const area = h("div", { className: "change-sheet__feedback" });
    const back = button("Indietro", "button--secondary change-sheet__secondary", () => { step = 2; render(); });
    const confirm = button("Conferma spostamento", "change-sheet__primary", () => runCommand(confirm, [back], area, async () => {
      scheduling.selectSlot(slot);
      await scheduling.reschedule("PATIENT_REQUEST");
      outcome = { label: sheetDayLabel(slot.starts_at), time: timeOf(slot.starts_at), practitioner: practitionerName(catalog, slot.practitioner_public_id) };
      step = 4; render(); live.textContent = "Appuntamento spostato";
      await onRescheduled();
    }));
    if (blocked) confirm.disabled = true;
    sheet.body.append(compare, facts, area, footer(confirm, back));
  }

  function stepOutcome() {
    sheet.setHead({}); sheet.setTitle("Appuntamento spostato");
    sheet.dialog.classList.add("change-sheet--outcome");
    const done = button("Fatto", "change-sheet__primary", () => sheet.close());
    sheet.body.append(h("div", { className: "change-sheet__outcome" },
      h("span", { className: "change-sheet__outcome-icon", "aria-hidden": "true" }, icon("calendar-check")),
      h("p", { className: "change-sheet__outcome-title", "aria-hidden": "true", text: "Appuntamento spostato" }),
      h("p", { className: "change-sheet__outcome-when", text: `${outcome.label} · ${outcome.time}` }),
      h("p", { className: "change-sheet__outcome-who", text: [outcome.practitioner, site].filter(Boolean).join(" · ") })), footer(done));
  }

  function cancelView() {
    sheet.setHead({}); sheet.setTitle("Annullare la visita?");
    const intro = h("div", { className: "change-sheet__danger-intro" },
      h("span", { className: "change-sheet__danger-icon", "aria-hidden": "true" }, icon("trash")),
      h("p", { text: "L’operazione è definitiva. Potrai prenotare una nuova visita." }));
    const facts = h("dl", { className: "change-sheet__box" }, ...[["Visita", row.service_name], ["Quando", `${current.label} · ${current.time}`], ["Professionista", current.practitioner], ["Dove", site]]
      .filter(([, value]) => value).map(([label, value]) => h("div", { className: "change-sheet__row" }, h("dt", { text: label }), h("dd", { text: value }))));
    const area = h("div", { className: "change-sheet__feedback" });
    const keep = button("Mantieni la visita", "button--secondary change-sheet__secondary change-sheet__keep", () => sheet.close());
    const confirm = button("Sì, annulla la visita", "button--danger change-sheet__primary", () => runCommand(confirm, [keep], area, async () => {
      await scheduling.cancel("PATIENT_REQUEST");
      sheet.close(); await onCancelled();
    }));
    if (blocked) confirm.disabled = true;
    sheet.body.append(intro, facts, area, footer(confirm, keep));
  }

  function render() {
    sheet.dialog.classList.remove("change-sheet--outcome");
    sheet.body.replaceChildren();
    if (kind === "annulla") cancelView();
    else if (step === 1) stepOne();
    else if (step === 2) stepTwo();
    else if (step === 3) stepThree();
    else stepOutcome();
    sheet.body.append(live);
    applySuspension();
    if (pending && step === 2 && !sheet.body.contains(document.activeElement)) sheet.body.querySelector(".change-sheet__feedback .alert")?.focus();
  }

  if (kind === "sposta" && day) { step = 2; loadSlots(); }
  render(); setTimeout(() => sheet.focusTitle(), 0);
  return {
    get open() { return sheet.dialog.open; },
    values: () => ({ open: sheet.dialog.open && step < 4, kind, date: day || "" }),
    setSuspended(reason, action = null) {
      const next = reason || null;
      if (next === suspended && (action?.label ?? null) === (suspendAction?.label ?? null)) return;
      suspended = next; suspendAction = next ? action : null;
      const active = document.activeElement;
      const focused = sheet.dialog.contains(active) && active.matches("button:not(.bottom-sheet__close):not(.bottom-sheet__back-button), [role=listbox]");
      const inNotice = Boolean(active?.closest?.(".change-sheet__suspended"));
      if (!suspended && step === 1) render(); else applySuspension();
      if (suspended && focused) sheet.body.querySelector(".change-sheet__suspended")?.focus();
      else if (inNotice && !active.isConnected) sheet.focusTitle();        // the notice and its button are gone
    },
    close: () => sheet.close(),
  };
}
