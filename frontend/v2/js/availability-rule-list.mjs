import { dataTable, emptyState, formatDate, h, labelWithCode, loadingState, pagination, serviceError,
  statusBadge } from "./components.mjs";

const TYPES = [
  ["template", "Template ricorrenti"], ["exception", "Eccezioni"],
  ["closure", "Chiusure di sede"], ["block", "Blocchi di stanza"],
];
const WEEKDAYS = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"];
const civilDate = (value) => formatDate(`${value}T00:00:00Z`, { dateStyle: "medium", timeZone: "UTC" });
const civilTime = (value) => value.length === 8 && value.endsWith(":00") ? value.slice(0, 5) : value;
const hourRange = (row) => `${civilTime(row.local_start)}–${civilTime(row.local_end)}`;
const zoned = (value, timeZone) => formatDate(value, { year: "numeric", month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", timeZoneName: "longOffset", timeZone });

function period(row, timezone) {
  switch (row.kind) {
    case "template":
      return [`${WEEKDAYS[row.weekday]} · ${hourRange(row)}`,
        `Dal ${civilDate(row.valid_from)} al ${civilDate(row.valid_until)}`];
    case "exception": return [civilDate(row.local_date), hourRange(row)];
    case "closure": return [civilDate(row.closed_date)];
    case "block": return [`Da ${zoned(row.starts_at, timezone)}`, `A ${zoned(row.ends_at, timezone)}`];
  }
}

function classification(row) {
  if (row.kind === "exception") return row.effect === "ADD" ? "Aggiunta disponibilità" : "Rimozione disponibilità";
  return { template: "Template ricorrente", closure: "Chiusura di sede", block: "Blocco di stanza" }[row.kind];
}

const option = (value, text) => h("option", { value, text });
function filter(label, input) {
  return h("div", { className: "gov-field" }, h("label", { for: input.id, text: label }), input);
}

export function createAvailabilityRuleList({ api, signal }) {
  const kind = h("select", { name: "kind", id: "availability-rule-kind" },
    TYPES.map(([value, label]) => option(value, label)));
  const site = h("select", { name: "location_public_id", id: "availability-rule-site" },
    option("", "Tutte le sedi autorizzate"));
  const heading = h("h3", { text: "Risultati", tabindex: "-1", className: "gov-rule-results-heading" });
  const announcement = h("p", { role: "status", "aria-atomic": "true", className: "muted" });
  const results = h("div");
  const root = h("section", { className: "card gov-card gov-rule-inventory", "aria-labelledby": "availability-rules-heading" },
    h("h2", { id: "availability-rules-heading", tabindex: "-1", text: "Regole configurate" }),
    h("p", { className: "gov-manager-scope", text: "Questi filtri riguardano l’elenco. La sede di salvataggio si sceglie nell’editor." }),
    h("div", { className: "gov-availability-fields" }, filter("Tipologia di regola", kind), filter("Sede delle regole", site)),
    heading, announcement, results);
  let generation = 0;

  async function load(page = 1, moveFocus = false) {
    const call = ++generation;
    announcement.textContent = "";
    results.setAttribute("aria-busy", "true");
    results.replaceChildren(loadingState("Caricamento delle regole…"));
    try {
      const { payload } = await api.listAvailabilityRules({
        kind: kind.value, location_public_id: site.value || undefined, page,
      });
      if (call !== generation || signal?.aborted) return;
      const table = payload.items.length ? dataTable([
        { label: "Regola", render: (row) => h("span", { dataset: { ruleId: row.public_id }, text: classification(row) }) },
        { label: "Sede", render: (row) => row.location.name },
        { label: "Risorsa", render: (row) => h("div", {},
          h("span", { text: row.practitioner?.name ?? row.room?.name ?? "Intera sede" }),
          row.practitioner ? h("small", { text: row.service_name || "Tutte le prestazioni compatibili", className: "muted" }) : null) },
        { label: "Periodo (fuso operativo)", render: (row) => h("div", {},
          period(row, payload.timezone).map((line) => h("span", { text: line }))) },
        { label: "Stato", render: (row) => statusBadge(row.status) },
      ], payload.items) : emptyState("Nessuna regola configurata", "Le regole salvate per i filtri selezionati compariranno qui.");
      const pager = payload.total > payload.page_size ? pagination({
        page: payload.page, hasNext: Boolean(payload.links.next),
        onPrevious: () => load(payload.page - 1, true), onNext: () => load(payload.page + 1, true),
      }) : null;
      results.replaceChildren(table, ...(pager ? [pager] : []));
      announcement.textContent = payload.total === 1 ? "1 regola" : `${payload.total} regole`;
    } catch (error) {
      if (call !== generation || signal?.aborted) return;
      results.replaceChildren(serviceError(error, () => load(page, true), {
        title: "Impossibile caricare le regole", message: "Riprova a caricare l’elenco delle regole configurate.",
      }));
    } finally {
      if (call === generation && !signal?.aborted) {
        results.setAttribute("aria-busy", "false");
        if (moveFocus) heading.focus();
      }
    }
  }

  kind.addEventListener("change", () => load());
  site.addEventListener("change", () => load());
  queueMicrotask(() => load());
  return {
    root,
    setLocations(locations) {
      const selected = site.value;
      site.replaceChildren(option("", "Tutte le sedi autorizzate"),
        ...locations.map((row) => option(row.public_id, labelWithCode(row.name, row.code))));
      if (locations.some((row) => row.public_id === selected)) site.value = selected;
    },
    showCreated(type, locationId) {
      kind.value = type;
      site.value = [...site.options].some(option => option.value === locationId) ? locationId : "";
      return load();
    },
  };
}
