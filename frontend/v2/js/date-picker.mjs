// C11 calendar (owner design 2026-12-20, D-FIG-09/10/30/32): «Altre date» button and month calendar shared by the
// Reception booking and the Patient change. Desktop: popover anchored under the button; below 72rem: full-width panel
// from the bottom (CSS). A green dot marks the days with at least one free slot (GET /availability/days, one call per
// month); days without a dot stay clickable but muted; past days are disabled. Keyboard: arrows, Home/End, PageUp/PageDown,
// Enter or Space to choose, Esc to close; the focus goes back to the button. The pure helpers below have no DOM.
import { h } from "./components.mjs";
import { icon } from "./icons.mjs";

const UTC = "UTC";
const titleFormat = new Intl.DateTimeFormat("it-IT", { month: "long", year: "numeric", timeZone: UTC });
const nameFormat = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: UTC });
const stripDay = new Intl.DateTimeFormat("it-IT", { day: "2-digit", month: "short", year: "numeric", timeZone: UTC });
const stripWeekday = new Intl.DateTimeFormat("it-IT", { weekday: "short", timeZone: UTC });
export const WEEKDAYS = Object.freeze(["Lu", "Ma", "Me", "Gi", "Ve", "Sa", "Do"]);

const toDate = (value) => { const [year, month, day] = value.split("-").map(Number); return new Date(Date.UTC(year, month - 1, day)); };
const toValue = (date) => date.toISOString().slice(0, 10);
const capitalise = (text) => text.charAt(0).toLocaleUpperCase("it-IT") + text.slice(1);

/** «Gennaio 2027» for "2027-01". */
export function monthTitle(month) { return capitalise(titleFormat.format(toDate(`${month}-01`))); }

/** A day moved by `days` and/or `months` (the day of the month is kept when it exists, else the last day). */
export function shiftDate(value, days = 0, months = 0) {
  const date = toDate(value);
  if (months) {
    const target = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + months, 1));
    const last = new Date(Date.UTC(target.getUTCFullYear(), target.getUTCMonth() + 1, 0)).getUTCDate();
    target.setUTCDate(Math.min(date.getUTCDate(), last)); return toValue(target);
  }
  date.setUTCDate(date.getUTCDate() + days); return toValue(date);
}

/** D-FIG-10: the label of a day in the date strip always carries the year. */
export function stripDayLabel(value) {
  const date = toDate(value);
  return { day: stripDay.format(date).replace(".", ""), weekday: stripWeekday.format(date).replace(".", "") };
}

/** Weeks (Monday first) of a month; null outside the month. `available` is a Set of ISO dates, or null while unknown. */
export function calendarMonth(month, { min = null, selected = null, available = null } = {}) {
  const first = toDate(`${month}-01`); const known = available instanceof Set;
  const days = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate();
  const cells = Array((first.getUTCDay() + 6) % 7).fill(null);
  for (let index = 1; index <= days; index += 1) {
    const date = toValue(new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth(), index)));
    const disabled = Boolean(min && date < min);
    const isAvailable = !disabled && known && available.has(date);
    cells.push({ date, label: String(index).padStart(2, "0"), weekday: (cells.length) % 7, disabled, selected: date === selected,
      available: isAvailable, unavailable: !disabled && known && !isAvailable,
      name: `${nameFormat.format(toDate(date))}${isAvailable ? ", disponibile" : ""}` });
  }
  while (cells.length % 7) cells.push(null);
  const weeks = []; for (let index = 0; index < cells.length; index += 7) weeks.push(cells.slice(index, index + 7));
  return { month, title: monthTitle(month), weeks };
}

const KEYS = { "ArrowLeft": [-1, 0], "ArrowRight": [1, 0], "ArrowUp": [-7, 0], "ArrowDown": [7, 0], "PageUp": [0, -1], "PageDown": [0, 1] };

/**
 * The «Altre date» button with its calendar. `loadDays(dateFrom, dateTo)` resolves to an array of ISO dates with free
 * slots (or rejects: the calendar then shows no dots). `onSelect(value)` receives the chosen ISO date.
 */
export function datePicker({ id, label = "Altre date", value = null, min = null, loadDays = null, onSelect }) {
  let selected = value; let shown = (value || min || toValue(new Date())).slice(0, 7); let focusDate = null;
  const cache = new Map();
  const trigger = h("button", { className: "date-picker__trigger", type: "button", id: `${id}-button`, "aria-haspopup": "dialog",
    "aria-expanded": "false", "aria-controls": `${id}-dialog` }, icon("calendar-days"), h("span", { text: label }), icon("chevron-down", { className: "date-picker__chevron" }));
  const title = h("strong", { className: "date-picker__title", id: `${id}-title`, "aria-live": "polite" });
  const previous = h("button", { className: "date-picker__nav", type: "button", "aria-label": "Mese precedente" }, icon("chevron-left"));
  const next = h("button", { className: "date-picker__nav", type: "button", "aria-label": "Mese successivo" }, icon("chevron-right"));
  const grid = h("table", { className: "date-picker__grid", role: "grid", "aria-labelledby": `${id}-title` });
  const popover = h("div", { className: "date-picker__popover", id: `${id}-dialog`, role: "dialog", "aria-modal": "false", "aria-labelledby": `${id}-title`, hidden: true },
    h("div", { className: "date-picker__head" }, title, h("div", { className: "date-picker__navs" }, previous, next)), grid);
  const root = h("div", { className: "date-picker" }, trigger, popover);

  const daysOf = (month) => {
    if (!loadDays) return Promise.resolve(null);
    if (!cache.has(month)) {
      const last = shiftDate(shiftDate(`${month}-01`, 0, 1), -1);
      cache.set(month, Promise.resolve(loadDays(`${month}-01`, last)).then((days) => new Set(days || []), () => null));
    }
    return cache.get(month);
  };
  const render = (available) => {
    const model = calendarMonth(shown, { min, selected, available });
    title.textContent = model.title;
    previous.disabled = Boolean(min && shown <= min.slice(0, 7));
    const headRow = h("tr", {}, ...WEEKDAYS.map((name, index) => h("th", { scope: "col", role: "columnheader", className: index === 6 ? "is-sunday" : "", "aria-label": name, text: name })));
    const enabled = model.weeks.flat().filter((day) => day && !day.disabled).map((day) => day.date);
    if (!enabled.includes(focusDate)) focusDate = enabled.includes(selected) ? selected : enabled[0] || null;
    const body = model.weeks.map((week) => h("tr", {}, ...week.map((day) => {
      if (!day) return h("td", { role: "gridcell", className: "date-picker__blank" });
      const classes = ["date-picker__day", day.weekday === 6 ? "is-sunday" : "", day.selected ? "is-selected" : "", day.unavailable ? "is-unavailable" : "", day.available ? "is-available" : ""].filter(Boolean).join(" ");
      return h("td", { role: "gridcell", "aria-selected": day.selected ? "true" : "false" },
        h("button", { className: classes, type: "button", disabled: day.disabled, tabindex: day.date === focusDate ? "0" : "-1", dataset: { date: day.date },
          "aria-label": day.name, "aria-current": day.selected ? "date" : undefined },
          h("span", { text: day.label }), day.available ? h("span", { className: "date-picker__dot", "aria-hidden": "true" }) : null,
          day.available ? h("span", { className: "sr-only", text: "disponibile" }) : null));
    })));
    grid.setAttribute("aria-busy", available === undefined ? "true" : "false");
    grid.replaceChildren(h("thead", {}, headRow), h("tbody", {}, ...body));
  };
  const show = async (focus = false) => {
    const month = shown; render(undefined);
    const available = await daysOf(month);
    if (month !== shown || popover.hidden) return;
    render(available);
    if (focus) grid.querySelector(`button[data-date="${focusDate}"]`)?.focus();
  };
  const onOutside = (event) => { if (!root.contains(event.target)) close(false); };
  const open = () => {
    if (!popover.hidden) return;
    shown = (selected || min || toValue(new Date())).slice(0, 7); focusDate = selected;
    popover.hidden = false; trigger.setAttribute("aria-expanded", "true"); root.classList.add("is-open");
    document.addEventListener("pointerdown", onOutside, true);
    show(true);
  };
  function close(returnFocus = true) {
    if (popover.hidden) return;
    popover.hidden = true; trigger.setAttribute("aria-expanded", "false"); root.classList.remove("is-open");
    document.removeEventListener("pointerdown", onOutside, true);
    if (returnFocus) trigger.focus();
  }
  const moveMonth = (months) => { shown = shiftDate(`${shown}-01`, 0, months).slice(0, 7); focusDate = null; show(true); };
  trigger.addEventListener("click", () => (popover.hidden ? open() : close()));
  previous.addEventListener("click", () => moveMonth(-1));
  next.addEventListener("click", () => moveMonth(1));
  popover.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); close(); return; }
    const day = event.target.closest?.(".date-picker__day"); if (!day) return;
    let target = null;
    if (KEYS[event.key]) target = shiftDate(day.dataset.date, ...KEYS[event.key]);
    else if (event.key === "Home") target = shiftDate(day.dataset.date, -((toDate(day.dataset.date).getUTCDay() + 6) % 7));
    else if (event.key === "End") target = shiftDate(day.dataset.date, 6 - ((toDate(day.dataset.date).getUTCDay() + 6) % 7));
    if (!target) return;
    event.preventDefault();
    if (min && target < min) target = min;
    focusDate = target;
    if (target.slice(0, 7) !== shown) { shown = target.slice(0, 7); show(true); return; }
    grid.querySelectorAll(".date-picker__day").forEach((button) => button.setAttribute("tabindex", button.dataset.date === target ? "0" : "-1"));
    grid.querySelector(`button[data-date="${target}"]`)?.focus();
  });
  grid.addEventListener("click", (event) => {
    const day = event.target.closest(".date-picker__day"); if (!day || day.disabled) return;
    selected = day.dataset.date; close(); onSelect?.(selected);
  });
  return { element: root, trigger, open, close, setValue: (next) => { selected = next; }, get value() { return selected; } };
}

const monthShort = new Intl.DateTimeFormat("it-IT", { month: "short", timeZone: UTC });

/**
 * C11 P1/P2/P3 (REGOLE_DESIGN 4.9): the same calendar shown in place (inside the Patient change sheet), without the
 * «Altre date» button. The title opens a year view with the twelve months; `today` is outlined; `loadDays` gives the dots.
 */
export function inlineCalendar({ id, min, today = min, value = null, loadDays = null, legend = "", onSelect }) {
  let shown = (value || min).slice(0, 7); let monthView = false; let focusDate = value;
  const cache = new Map();
  const titleButton = h("button", { className: "inline-calendar__title", type: "button", id: `${id}-title`, "aria-label": "Scegli mese e anno", "aria-expanded": "false" });
  const previous = h("button", { className: "inline-calendar__nav", type: "button" }, icon("chevron-left"));
  const next = h("button", { className: "inline-calendar__nav", type: "button" }, icon("chevron-right"));
  const area = h("div", { className: "inline-calendar__area" });
  const root = h("div", { className: "inline-calendar", id },
    h("div", { className: "inline-calendar__head" }, titleButton, h("span", { className: "inline-calendar__navs" }, previous, next)), area,
    legend ? h("p", { className: "inline-calendar__legend" }, h("span", { className: "inline-calendar__legend-dot", "aria-hidden": "true" }), h("span", { text: legend })) : null);
  const daysOf = (month) => {
    if (!loadDays) return Promise.resolve(null);
    if (!cache.has(month)) {
      const last = shiftDate(shiftDate(`${month}-01`, 0, 1), -1);
      cache.set(month, Promise.resolve(loadDays(`${month < min.slice(0, 7) ? min : `${month}-01`}`, last)).then((days) => new Set(days || []), () => null));
    }
    return cache.get(month);
  };
  const year = () => Number(shown.slice(0, 4));
  const drawMonths = () => {
    titleButton.replaceChildren(h("span", { text: String(year()) }), icon("chevron-up"));
    titleButton.setAttribute("aria-expanded", "true");
    previous.setAttribute("aria-label", "Anno precedente"); next.setAttribute("aria-label", "Anno successivo");
    previous.disabled = year() <= Number(min.slice(0, 4));
    const grid = h("div", { className: "inline-calendar__months" });
    for (let index = 0; index < 12; index += 1) {
      const month = `${year()}-${String(index + 1).padStart(2, "0")}`;
      grid.append(h("button", { className: `inline-calendar__month${month === shown ? " is-selected" : ""}`, type: "button", disabled: month < min.slice(0, 7),
        "aria-pressed": month === shown ? "true" : "false", "aria-label": monthTitle(month), onClick: () => { shown = month; monthView = false; show(); } },
        monthShort.format(toDate(`${month}-01`)).replace(".", "")));
    }
    area.replaceChildren(grid);
  };
  const drawDays = (available) => {
    const model = calendarMonth(shown, { min, selected: value, available });
    titleButton.replaceChildren(h("span", { text: model.title }), icon("chevron-down"));
    titleButton.setAttribute("aria-expanded", "false");
    previous.setAttribute("aria-label", "Mese precedente"); next.setAttribute("aria-label", "Mese successivo");
    previous.disabled = shown <= min.slice(0, 7);
    const enabled = model.weeks.flat().filter((day) => day && !day.disabled).map((day) => day.date);
    if (!enabled.includes(focusDate)) focusDate = enabled.includes(value) ? value : enabled[0] || null;
    const head = h("tr", {}, ...WEEKDAYS.map((name, index) => h("th", { scope: "col", className: index === 6 ? "is-sunday" : "", "aria-label": name, text: name })));
    const rows = model.weeks.map((week) => h("tr", {}, ...week.map((day) => {
      if (!day) return h("td", { className: "inline-calendar__blank" });
      const classes = ["inline-calendar__day", day.available ? "is-available" : "", day.unavailable ? "is-unavailable" : "", day.date === today ? "is-today" : "", day.selected ? "is-selected" : ""].filter(Boolean).join(" ");
      return h("td", {}, h("button", { className: classes, type: "button", disabled: day.disabled, tabindex: day.date === focusDate ? "0" : "-1", dataset: { date: day.date },
        "aria-label": `${day.name}${day.date === today ? ", oggi" : ""}` }, h("span", { text: day.label }),
        day.available ? h("span", { className: "inline-calendar__dot", "aria-hidden": "true" }) : null));
    })));
    const table = h("table", { className: "inline-calendar__grid", role: "grid", "aria-labelledby": titleButton.id, "aria-busy": available === undefined ? "true" : "false" },
      h("thead", {}, head), h("tbody", {}, ...rows));
    area.replaceChildren(table);
  };
  async function show(focus = false) {
    if (monthView) { drawMonths(); return; }
    const month = shown; drawDays(undefined);
    const available = await daysOf(month);
    if (month !== shown || monthView) return;
    drawDays(available);
    if (focus) area.querySelector(`button[data-date="${focusDate}"]`)?.focus();
  }
  titleButton.addEventListener("click", () => { monthView = !monthView; show(); });
  previous.addEventListener("click", () => { shown = monthView ? `${year() - 1}${shown.slice(4)}` : shiftDate(`${shown}-01`, 0, -1).slice(0, 7); if (shown < min.slice(0, 7)) shown = min.slice(0, 7); show(); });
  next.addEventListener("click", () => { shown = monthView ? `${year() + 1}${shown.slice(4)}` : shiftDate(`${shown}-01`, 0, 1).slice(0, 7); show(); });
  area.addEventListener("click", (event) => {
    const day = event.target.closest(".inline-calendar__day"); if (!day || day.disabled) return;
    onSelect?.(day.dataset.date);
  });
  area.addEventListener("keydown", (event) => {
    const day = event.target.closest?.(".inline-calendar__day"); if (!day) return;
    let target = null;
    if (KEYS[event.key]) target = shiftDate(day.dataset.date, ...KEYS[event.key]);
    else if (event.key === "Home") target = shiftDate(day.dataset.date, -((toDate(day.dataset.date).getUTCDay() + 6) % 7));
    else if (event.key === "End") target = shiftDate(day.dataset.date, 6 - ((toDate(day.dataset.date).getUTCDay() + 6) % 7));
    if (!target) return;
    event.preventDefault(); if (target < min) target = min; focusDate = target;
    if (target.slice(0, 7) !== shown) { shown = target.slice(0, 7); show(true); return; }
    area.querySelectorAll(".inline-calendar__day").forEach((button) => button.setAttribute("tabindex", button.dataset.date === target ? "0" : "-1"));
    area.querySelector(`button[data-date="${target}"]`)?.focus();
  });
  show();
  return { element: root, setDisabled(disabled) { root.querySelectorAll("button").forEach((button) => { if (disabled) { button.dataset.wasDisabled = String(button.disabled); button.disabled = true; } else if (button.dataset.wasDisabled !== undefined) { button.disabled = button.dataset.wasDisabled === "true"; delete button.dataset.wasDisabled; } }); } };
}
