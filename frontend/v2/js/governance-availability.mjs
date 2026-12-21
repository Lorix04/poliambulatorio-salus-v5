import { alertBox, emptyState, formatDate, h, loadingState, mountDialog, pageHeader,
  serviceError, setBusy, summaryList, validationSummary } from "./components.mjs";
import { blocksRetry, busyText, commandOutcome, confirmedText, rateLimitedText, sessionText } from "./manager-logic.mjs";
import { createAvailabilityRuleList } from "./availability-rule-list.mjs";
import { collectAllPages } from "./pagination-state.mjs";

const TIME_ZONE = "Europe/Rome";
const OFFSET = new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, timeZoneName: "longOffset" });
const CIVIL = new Intl.DateTimeFormat("sv-SE", { timeZone: TIME_ZONE, year: "numeric",
  month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const WEEKDAYS = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"];
const OPERATIONS = {
  template: { label: "Template ricorrente", command: "createAvailabilityTemplate" },
  exception: { label: "Eccezione del professionista", command: "createAvailabilityException" },
  closure: { label: "Chiusura della sede", command: "createClosureDay" },
  block: { label: "Blocco di una stanza", command: "createScheduleBlock" },
};

export function romeOffsets(value) {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return [];
  const nominal = Date.parse(`${value}:00Z`);
  if (!Number.isFinite(nominal)) return [];
  // Sample both sides of the possible Rome transition and round-trip each candidate.
  const offsets = new Set([-86_400_000, 0, 86_400_000].map((delta) =>
    OFFSET.formatToParts(nominal + delta).find(({ type }) => type === "timeZoneName").value.slice(3)));
  return [...offsets].filter((offset) => {
    if (!/^[+-]\d{2}:\d{2}$/.test(offset)) return false;
    const candidate = Date.parse(`${value}:00${offset}`);
    if (!Number.isFinite(candidate)) return false;
    const parts = Object.fromEntries(CIVIL.formatToParts(candidate)
      .map(({ type, value: part }) => [type, part]));
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}` === value;
  }).sort().reverse();
}

async function readCatalog(load, { includeInactive = false } = {}) {
  const items = [];
  let page = 1;
  let next;
  do {
    const { payload } = await load(page++);
    items.push(...payload.items);
    next = payload.links?.next;
  } while (next);
  return includeInactive ? items : items.filter((item) => item.status === "ACTIVE" && (!item.staff_status || item.staff_status === "ACTIVE"));
}

const field = (label, input) => h("div", { className: "gov-field" },
  h("label", { for: input.id }, h("span", { text: label })), input);
const controlId = (kind, name) => `availability-${kind}-${name}`;
const selectControl = (kind, name, options, { required = true, placeholder = "Seleziona…" } = {}) => h("select",
  { id: controlId(kind, name), name, required },
  h("option", { value: "", text: placeholder }),
  options.map(([value, text]) => h("option", { value, text })));
const timeInput = (kind, name, type) => h("input", {
  id: controlId(kind, name), name, type, required: true, autocomplete: "off",
  min: type === "date" ? "0001-01-01" : undefined, max: type === "date" ? "9999-12-31" : undefined,
});
const civilDate = (value) => formatDate(`${value}T12:00:00Z`, { dateStyle: "long", timeZone: TIME_ZONE });
const selectedLabel = (form, name) => form.elements[name].selectedOptions[0].textContent;
const optionsFor = (items, label) => items.map((row) => [row.public_id, label(row)]);
const hourRange = (from, to) => `${from}–${to}`;

function addOffsets(grid, kind, label, input) {
  const offset = selectControl(kind, `${input.name}_offset`, []);
  const wrapper = field(label, offset);
  grid.append(wrapper);
  function sync() {
    const offsets = romeOffsets(input.value);
    const previous = offset.value;
    wrapper.hidden = offset.disabled = offsets.length < 2;
    offset.replaceChildren(h("option", { value: "", text: "Seleziona l’offset…" }),
      ...offsets.map((value) => h("option", { value, text: `UTC${value}` })));
    if (offsets.includes(previous)) offset.value = previous;
    return offsets;
  }
  input.addEventListener("input", sync);
  sync();
  return {
    sync,
    instant() {
      const offsets = sync();
      if (!offsets.length && input.value) input.setCustomValidity("Quest’ora non esiste nel fuso Europe/Rome.");
      const chosen = offsets.length > 1 ? offset.value : offsets[0];
      return input.value && chosen ? `${input.value}:00${chosen}` : null;
    },
  };
}

/** C11-QA Q-14: booked visits of one practitioner at one site whose Rome-time interval overlaps `start`–`end` of `day`. */
export function bookedInWindow(rows, { practitioner, location, day, start, end }) {
  const local = (value) => CIVIL.format(new Date(value)).replace(" ", "T");
  return rows.filter((row) => row.practitioner_public_id === practitioner && row.location_public_id === location
    && local(row.starts_at) < `${day}T${end}` && local(row.ends_at) > `${day}T${start}`).length;
}

/** R01-BL-22: what the server guarantees about a rule not registered. A conflict may be corrected here (another interval). */
export function availabilityFailure(error) {
  const outcome = commandOutcome(error); const nothing = "la regola non è stata registrata";
  const text = outcome === "busy" ? busyText(nothing) : outcome === "rate_limited" ? rateLimitedText(nothing) : outcome === "session" ? sessionText(nothing)
    : outcome === "confirmed" ? confirmedText("la regola risulta registrata")
    : outcome === "conflict" ? "Conflitto con una regola o un’occupazione esistente. Rivedi l’intervallo prima di riprovare."
    : outcome === "uncertain" ? "Esito della registrazione incerto. Verifica con chi gestisce l’agenda prima di inviare di nuovo."
    : "Registrazione rifiutata. Verifica l’accesso e i dati selezionati prima di riprovare.";
  return { text, blocked: outcome !== "conflict" && blocksRetry(outcome) };
}

function showConfirmation({ payload, rows, command, onSuccess, trigger, signal, warning = null }) {
  const cancel = h("button", { type: "button", className: "button button--secondary", text: "Indietro" });
  const confirm = h("button", { type: "button", className: "button", text: "Conferma" });
  const feedback = h("div");
  const dialog = h("dialog", { className: "state-dialog gov-availability-confirm", "aria-labelledby": "availability-confirm-title" },
    h("div", { className: "dialog__body" },
      h("h2", { id: "availability-confirm-title", text: "Conferma registrazione" }),
      h("p", { text: "Controlla il periodo e le risorse interessate prima di registrare la regola." }),
      warning ? alertBox(warning, "warning") : null, summaryList(rows), feedback),
    h("div", { className: "dialog__actions" }, cancel, confirm));
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => { if (confirm.disabled && cancel.disabled) event.preventDefault(); });
  confirm.addEventListener("click", async () => {
    if (confirm.disabled) return;
    cancel.disabled = true;
    setBusy(confirm, true, "Registrazione…");
    feedback.replaceChildren();
    let blocked = false;
    try {
      const receipt = await command(payload);
      if (signal?.aborted || !dialog.open) return;
      onSuccess(receipt);
      dialog.close();
    } catch (error) {
      if (signal?.aborted || !dialog.open) return;
      const failure = availabilityFailure(error);
      blocked = failure.blocked;
      const alert = alertBox(failure.text, "danger");
      alert.tabIndex = -1;
      feedback.replaceChildren(alert);
      alert.focus();
    } finally {
      setBusy(confirm, false);
      confirm.disabled = blocked;
      cancel.disabled = false;
    }
  });
  mountDialog(dialog, trigger);
  cancel.focus();
}

function formFor(kind, api, catalogs, state) {
  const operation = OPERATIONS[kind];
  const grid = h("div", { className: "gov-availability-fields" });
  const form = h("form", { className: "gov-availability-form", novalidate: true }, grid);
  const select = (name, label, choices, config) => grid.append(field(label, selectControl(kind, name, choices, config)));
  const input = (name, label, type) => {
    const node = timeInput(kind, name, type);
    grid.append(field(label, node));
    return node;
  };
  if (kind !== "block") select("location_public_id", "Sede", optionsFor(catalogs.sites, (site) => site.name)   /* C11-QA Q-06: names, no internal codes */);
  if (kind === "template" || kind === "exception") {
    select("practitioner_public_id", "Professionista", optionsFor(catalogs.practitioners, (row) =>
      row.display_name));
    select("service_public_id", "Prestazione", optionsFor(catalogs.services, (row) => row.name),
      { required: false, placeholder: "Tutte le prestazioni compatibili" });
    if (kind === "template") select("weekday", "Giorno della settimana", WEEKDAYS.map((label, index) => [index, label]));
    if (kind === "exception") {
      select("kind", "Effetto", [["ADD", "Aggiungi disponibilità"], ["REMOVE", "Rimuovi disponibilità"]]);
      input("local_date", "Data", "date");
    }
    input("local_start", "Ora di inizio", "time");
    input("local_end", "Ora di fine", "time");
    if (kind === "template") {
      input("valid_from", "Valido dal", "date");
      input("valid_until", "Valido fino al", "date");
    }
  }
  if (kind === "closure") input("closed_date", "Data", "date");
  let startOffset;
  let endOffset;
  if (kind === "block") {
    select("room_public_id", "Stanza", optionsFor(catalogs.rooms, (room) =>
      [room.location_name, room.name].filter(Boolean).join(" · ")));
    const starts = input("starts_at", "Inizio blocco", "datetime-local");
    const ends = input("ends_at", "Fine blocco", "datetime-local");
    startOffset = addOffsets(grid, kind, "Offset dell’inizio", starts);
    endOffset = addOffsets(grid, kind, "Offset della fine", ends);
  }
  if (kind !== "template") {
    const reason = h("textarea", { id: controlId(kind, "reason"), name: "reason",
      required: true, maxlength: 500, rows: 3, autocomplete: "off" });
    grid.append(field("Motivo", reason));
  }
  const siteControl = form.elements.location_public_id ?? form.elements.room_public_id;
  const scopeValue = h("span", { id: controlId(kind, "scope") });
  const scopeNote = h("div", { className: "gov-availability-write-scope" },
    h("strong", { text: "Sede di salvataggio" }), scopeValue);
  function showScope() {
    const sites = kind === "block" ? catalogs.rooms : catalogs.sites;
    const resource = sites.find(row => row.public_id === siteControl.value);
    const site = kind === "block" ? resource?.location_name : resource?.name;
    scopeValue.textContent = site || (kind === "block"
      ? "Scegli una stanza per identificare la sede."
      : "Scegli la sede a cui applicare la regola.");
  }
  siteControl.setAttribute("aria-describedby", scopeValue.id);
  siteControl.addEventListener("change", showScope);
  showScope();
  form.prepend(scopeNote);
  const review = h("button", { type: "submit", className: "button", text: "Verifica e continua" });
  form.append(h("div", { className: "cluster" }, review));
  form.addEventListener("input", (event) => {
    event.target.setCustomValidity("");
    state.drafts.add(kind);
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    for (const control of form.elements) control.setCustomValidity?.("");
    const initial = Object.fromEntries(new FormData(form));
    const { local_start: start, local_end: end, valid_from: from, valid_until: until, local_date: day } = initial;
    if (start && end && start >= end) form.elements.local_end.setCustomValidity("L’ora di fine deve seguire l’ora di inizio.");
    if (from && until && from > until) form.elements.valid_until.setCustomValidity("La data di fine deve essere uguale o successiva alla data di inizio.");
    if (day && start && end) {
      for (const name of ["local_start", "local_end"]) {
        if (!romeOffsets(`${day}T${initial[name]}`).length) {
          form.elements[name].setCustomValidity("Quest’ora non esiste nel fuso Europe/Rome.");
        }
      }
    }
    if (kind === "block") {
      initial.starts_at = startOffset.instant();
      initial.ends_at = endOffset.instant();
      if (initial.starts_at && initial.ends_at && Date.parse(initial.ends_at) <= Date.parse(initial.starts_at)) {
        form.elements.ends_at.setCustomValidity("La fine del blocco deve seguire l’inizio.");
      }
      delete initial.starts_at_offset;
      delete initial.ends_at_offset;
    }
    if ("reason" in initial) {
      initial.reason = initial.reason.trim();
      if (!initial.reason) form.elements.reason.setCustomValidity("Inserisci il motivo.");
    }
    if (validationSummary(form)) return;
    const rows = [["Operazione", operation.label]];
    if (initial.location_public_id) rows.push(["Sede", selectedLabel(form, "location_public_id")]);
    if (initial.practitioner_public_id) {
      rows.push(["Professionista", selectedLabel(form, "practitioner_public_id")],
        ["Prestazione", selectedLabel(form, "service_public_id")], ["Orario", hourRange(start, end)]);
      initial.service_public_id ||= null;
    }
    if (kind === "template") {
      initial.weekday = Number(initial.weekday);
      rows.push(["Giorno", WEEKDAYS[initial.weekday]], ["Dal", civilDate(from)], ["Al", civilDate(until)]);
    }
    if (kind === "exception") rows.push(["Data", civilDate(day)], ["Effetto", selectedLabel(form, "kind")]);
    if (kind === "closure") rows.push(["Data", civilDate(initial.closed_date)]);
    if (kind === "block") rows.push(["Stanza", selectedLabel(form, "room_public_id")],
      ["Inizio", initial.starts_at.replace("T", " ")], ["Fine", initial.ends_at.replace("T", " ")]);
    if (initial.reason) rows.push(["Motivo", initial.reason]);
    // C11-QA Q-14: removing hours does not move or cancel booked visits; say how many stay without the practitioner.
    let warning = null;
    if (kind === "exception" && initial.kind === "REMOVE") {
      setBusy(review, true, "Verifica delle visite…");
      try {
        const booked = await collectAllPages((page, size) => api.listAppointments({ local_date: day, status: "BOOKED", page, page_size: size }));
        const count = bookedInWindow(booked.items, { practitioner: initial.practitioner_public_id, location: initial.location_public_id, day, start, end });
        rows.push(["Visite già prenotate", count ? `${count} nell’orario rimosso` : "Nessuna nell’orario rimosso"]);
        if (count) warning = `${count === 1 ? "1 visita prenotata resta" : `${count} visite prenotate restano`} in agenda con questo professionista: la regola non le sposta né le annulla. Avvisa i pazienti e spostale prima o dopo aver confermato.`;
      } catch {
        warning = "Non è stato possibile verificare le visite già prenotate in questo orario: controlla l’agenda prima di confermare.";
      } finally { setBusy(review, false); }
    }
    showConfirmation({
      payload: initial, rows, command: api[operation.command], trigger: review, signal: state.signal, warning,
      onSuccess(receipt) {
        form.reset();
        showScope();
        startOffset?.sync();
        endOffset?.sync();
        state.drafts.delete(kind);
        const notice = alertBox(`Registrazione salvata. ${operation.label}.`, "success");
        notice.removeAttribute("role");
        state.receipt.replaceChildren(notice);
        state.inventory.showCreated(kind, initial.location_public_id);
      },
    });
  });
  return form;
}

export function governanceAvailability({ api, session, signal, setLeaveGuard }) {
  const main = h("main", { className: "page-main governance-main gov-manager-page gov-availability", id: "main-content", tabindex: "-1" },
    pageHeader("Disponibilità professionisti", "Registra orari ricorrenti, eccezioni e indisponibilità nel fuso Europe/Rome."));
  if (!session?.capabilities?.includes("organization.manage")) {
    main.append(serviceError({ status: 403 }));
    return main;
  }
  const inventory = createAvailabilityRuleList({ api, signal, canManage: true });   // organization.manage checked above
  const inventoryHeading = inventory.root.querySelector("h2");
  main.querySelector(".page-header .cluster").append(h("a", {
    className: "button button--secondary", href: `#${inventoryHeading.id}`, text: "Vai alle regole configurate",
    onClick(event) {
      event.preventDefault();
      inventoryHeading.focus();
    },
  }));
  const state = { drafts: new Set(), receipt: h("div", { className: "gov-availability-receipt",
    role: "status", "aria-atomic": "true" }), signal, inventory };
  const body = h("div", { className: "gov-availability-layout" });
  main.append(body, inventory.root);
  setLeaveGuard?.(() => state.drafts.size > 0);
  async function load() {
    body.replaceChildren(loadingState("Caricamento dei cataloghi…"));
    try {
      const [sites, practitioners, services, rooms] = await Promise.all([
        readCatalog(api.governanceLocations, { includeInactive: true }).then((locations) => {
          if (!signal?.aborted) inventory.setLocations(locations);
          return locations.filter((site) => site.status === "ACTIVE");
        }),
        readCatalog(api.governancePractitioners),
        readCatalog(api.governanceServices), readCatalog(api.governanceRooms),
      ]);
      if (signal?.aborted) return;
      const possible = Object.entries(OPERATIONS).filter(([kind]) => kind === "block" ? rooms.length
        : sites.length && (kind === "closure" || practitioners.length));
      if (!possible.length) {
        body.replaceChildren(emptyState("Nessuna risorsa disponibile", "Servono sedi, professionisti o stanze attivi nel tuo perimetro."));
        return;
      }
      const choice = selectControl("page", "operation", possible.map(([kind, item]) => [kind, item.label]));
      choice.remove(0);
      const forms = new Map(possible.map(([kind]) =>
        [kind, formFor(kind, api, { sites, practitioners, services, rooms }, state)]));
      const activeForm = h("div");
      function changeForm() {
        activeForm.replaceChildren(forms.get(choice.value));
      }
      choice.addEventListener("change", changeForm);
      changeForm();
      const editor = h("section", { className: "card gov-card" }, h("h2", { text: "Registra una regola" }),
        h("p", { className: "gov-manager-scope",
          text: sites.length > 1 ? "Puoi registrare regole nelle sedi attive della tua organizzazione. Scegli la sede per ogni regola."
            : "Puoi registrare regole nelle risorse attive del tuo perimetro autorizzato." }),
        h("div", { className: "gov-availability-form" }, field("Operazione", choice), activeForm));
      const info = h("aside", { className: "card gov-card gov-availability-info" },
        h("h2", { text: "Effetto sulle prenotazioni" }),
        h("p", { text: "Le modifiche alle disponibilità non annullano automaticamente gli appuntamenti già confermati. Prima di disattivare una regola viene mostrato quanti appuntamenti futuri resterebbero senza copertura." }),
        h("p", { text: "Una chiusura riguarda l’intera sede per la giornata. Un blocco impedisce l’uso della stanza nell’intervallo e viene rifiutato se entra in conflitto con un’occupazione esistente." }));
      body.replaceChildren(h("div", { className: "gov-availability-form" }, state.receipt, editor), info);
    } catch (error) {
      if (!signal?.aborted) body.replaceChildren(serviceError(error, load, {
        title: "Impossibile caricare i cataloghi", message: "Riprova a caricare le risorse necessarie.",
      }));
    }
  }
  queueMicrotask(load);
  return main;
}
