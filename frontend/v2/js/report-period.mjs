// C11 Paziente › Referti (owner mockup 02_paziente_referti_v2, approved 2026-12-21): the «Periodo» filter. The field opens
// the shared sheet (bottom-sheet.mjs) with quick choices and a month calendar where the patient picks a first and a last
// day, then «Applica». From 40rem the sheet is a popover under the field (CSS; the position is measured here), below it
// rises from the bottom. A green dot marks a day with a valid report, a red one a day with an invalidated report; future
// days are disabled. The pure helpers have no DOM; `day` of a report is its created_at as a civil day (YYYY-MM-DD).
import { h } from "./components.mjs";
import { icon } from "./icons.mjs";
import { bottomSheet } from "./bottom-sheet.mjs";
import { calendarMonth, monthTitle, shiftDate, WEEKDAYS } from "./date-picker.mjs";

const format = (options) => { const formatter = new Intl.DateTimeFormat("it-IT", { ...options, timeZone: "UTC" }); return (day) => formatter.format(new Date(`${day}T00:00:00Z`)); };
const shortDay = format({ day: "numeric", month: "short", year: "numeric" });
const dayAndMonth = format({ day: "numeric", month: "short" });
const monthName = format({ month: "long" });

export const PERIOD_PRESETS = Object.freeze([["month", "Ultimo mese"], ["six", "Ultimi 6 mesi"], ["year", "Quest’anno"], ["all", "Tutto"]]);
const isInvalidated = (row) => row.status === "ENTERED_IN_ERROR";

/** The period of a quick choice; every one but «Tutto» ends today. */
export function presetPeriod(preset, today) {
  if (preset === "all") return { preset, from: null, to: null };
  const from = preset === "month" ? shiftDate(today, 0, -1) : preset === "six" ? shiftDate(today, 0, -6) : `${today.slice(0, 4)}-01-01`;
  return { preset, from, to: today };
}

/** A click on a day: the first one starts a period, the second one ends it (in either order), the next starts again. */
export function nextRange(period, day) {
  if (!period.from || period.to) return { preset: null, from: day, to: null };
  return day < period.from ? { preset: null, from: day, to: period.from } : { preset: null, from: period.from, to: day };
}

function rangeText(from, to) {
  if (from === to) return shortDay(from);
  if (from.slice(0, 7) === to.slice(0, 7)) return `${Number(from.slice(8))} – ${shortDay(to)}`;
  return from.slice(0, 4) === to.slice(0, 4) ? `${dayAndMonth(from)} – ${shortDay(to)}` : `${shortDay(from)} – ${shortDay(to)}`;
}
export function periodText({ preset, from, to }) {
  return preset ? PERIOD_PRESETS.find(([code]) => code === preset)[1] : rangeText(from, to);
}

export function filterReports(rows, { from, to }, type) {
  return rows.filter((row) => (!type || row.report_type === type) && (!from || row.day >= from) && (!to || row.day <= to));
}

/** [["2026-12", rows], …], newest month and newest day first (rows of the same day keep the order received). */
export function groupByMonth(rows) {
  const groups = new Map();
  for (const row of [...rows].sort((a, b) => (a.day < b.day ? 1 : a.day > b.day ? -1 : 0))) {
    const month = row.day.slice(0, 7);
    if (!groups.has(month)) groups.set(month, []);
    groups.get(month).push(row);
  }
  return [...groups];
}

/** Reports of a day ("2026-12-21") or of a month ("2026-12"). */
export function reportMarks(rows, prefix) {
  const found = rows.filter((row) => row.day.startsWith(prefix));
  return { total: found.length, invalidated: found.filter(isInvalidated).length };
}
export function spokenMarks({ total, invalidated }) {
  if (!total) return "";
  const invalid = invalidated ? `, ${invalidated === 1 ? "1 invalidato" : `${invalidated} invalidati`}` : "";
  return `, ${total === 1 ? "1 referto" : `${total} referti`}${invalid}`;
}
const dots = ({ total, invalidated }) => (total ? h("span", { className: "report-period__dots", "aria-hidden": "true" },
  total > invalidated ? h("i") : null, invalidated ? h("i", { className: "is-invalidated" }) : null) : null);

const KEYS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [-7, 0], ArrowDown: [7, 0], PageUp: [0, -1], PageDown: [0, 1] };

/**
 * The «Periodo» field. `rows()` gives the reports to mark (already filtered by type), `oldest` the day of the oldest one.
 * `onChange` runs after «Applica». Leaving the page closes the calendar (closeOverlays in app.mjs).
 */
export function reportPeriodField({ id, labelId, today, oldest = today, rows, onChange }) {
  let applied = presetPeriod("all", today);
  const firstMonth = `${(oldest < today ? oldest : today).slice(0, 4)}-01`; const lastMonth = today.slice(0, 7);
  const text = h("span", { className: "report-archive__value", id: `${id}-value`, text: periodText(applied) });
  const trigger = h("button", { className: "report-archive__control", type: "button", id, "aria-haspopup": "dialog", "aria-expanded": "false",
    "aria-labelledby": `${labelId} ${id}-value`, onClick: () => open() }, icon("calendar-days"), text, icon("chevron-down"));

  function open() {
    let draft = applied; let shown = (applied.to || today).slice(0, 7); let monthsView = false; let focusDay = null;
    const fieldBox = trigger.getBoundingClientRect();
    // The page does not scroll under the calendar: the width of the hidden scrollbar is kept, so nothing moves sideways (CSS).
    document.documentElement.style.setProperty("--report-period-scrollbar", `${window.innerWidth - document.documentElement.getBoundingClientRect().width}px`);
    const close = () => sheet.close();
    const sheet = bottomSheet({ id: `${id}-sheet`, className: "report-period", trigger, onClose: () => {
      trigger.setAttribute("aria-expanded", "false"); window.removeEventListener("resize", onResize);
    } });
    const onResize = () => place(trigger.getBoundingClientRect());
    function place(field) {
      const { offsetHeight, offsetWidth } = sheet.dialog;
      const inside = (value, size, limit) => `${Math.max(12, Math.min(value, limit - size - 12))}px`;
      sheet.dialog.style.setProperty("--report-period-top", inside(field.bottom + 8, offsetHeight, window.innerHeight));
      sheet.dialog.style.setProperty("--report-period-left", inside(field.left, offsetWidth, document.documentElement.clientWidth));
    }
    sheet.setTitle("Scegli il periodo");
    // A press that starts on a day and ends on the dark area is not a click on the dark area.
    let pressedOutside = false;
    sheet.dialog.addEventListener("pointerdown", (event) => { pressedOutside = event.target === sheet.dialog; });
    sheet.dialog.addEventListener("click", (event) => { if (event.target === sheet.dialog && !pressedOutside) event.stopImmediatePropagation(); }, true);

    const quick = h("div", { className: "report-period__quick", role: "group", "aria-label": "Scelte rapide" }, ...PERIOD_PRESETS.map(([preset, label]) =>
      h("button", { type: "button", dataset: { preset }, text: label, onClick: () => { draft = presetPeriod(preset, today); shown = lastMonth; monthsView = false; focusDay = null; draw(); } })));
    const previous = h("button", { type: "button", onClick: () => step(-1) }, icon("chevron-left"));
    const next = h("button", { type: "button", onClick: () => step(1) }, icon("chevron-right"));
    const title = h("button", { className: "report-period__month", type: "button", onClick: () => { monthsView = !monthsView; draw(); } });
    const area = h("div", { className: "report-period__area" });
    const summary = h("p", { role: "status" });
    const apply = h("button", { className: "button", type: "button", text: "Applica", onClick: () => { applied = draft; text.textContent = periodText(applied); close(); onChange(); } });
    sheet.body.append(quick,
      h("div", { className: "report-period__calendar" },
        h("div", { className: "report-period__head" }, previous, title, next), area,
        h("p", { className: "report-period__legend" }, h("span", {}, h("i", { "aria-hidden": "true" }), "Referto"), h("span", {}, h("i", { className: "is-invalidated", "aria-hidden": "true" }), "Referto invalidato"))),
      h("div", { className: "report-period__foot" }, summary, h("button", { className: "button button--quiet", type: "button", text: "Annulla", onClick: close }), apply));

    function step(count) {
      shown = shiftDate(`${shown}-01`, 0, monthsView ? count * 12 : count).slice(0, 7);
      if (shown > lastMonth) shown = lastMonth;
      if (shown < firstMonth) shown = firstMonth;
      focusDay = null; draw();
    }
    function draw(focus = false) {
      const marked = rows(); const year = shown.slice(0, 4);
      quick.querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.preset === draft.preset)));
      title.replaceChildren(h("span", { text: monthsView ? year : monthTitle(shown) }), icon(monthsView ? "chevron-up" : "chevron-down"));
      title.setAttribute("aria-label", monthsView ? `${year}, torna ai giorni` : `${monthTitle(shown)}, scegli mese e anno`);
      title.setAttribute("aria-expanded", String(monthsView));
      previous.setAttribute("aria-label", monthsView ? "Anno precedente" : "Mese precedente");
      next.setAttribute("aria-label", monthsView ? "Anno successivo" : "Mese successivo");
      previous.disabled = monthsView ? year <= firstMonth.slice(0, 4) : shown <= firstMonth;
      next.disabled = monthsView ? year >= lastMonth.slice(0, 4) : shown >= lastMonth;
      area.replaceChildren(monthsView ? monthGrid(marked, year) : dayGrid(marked));
      summary.textContent = draft.preset === "all" ? "Tutti i referti" : draft.to ? rangeText(draft.from, draft.to) : "Scegli il giorno finale";
      apply.disabled = draft.preset !== "all" && !draft.to;
      if (focus) area.querySelector(`[data-date="${focusDay}"]`)?.focus();
    }
    function monthGrid(marked, year) {
      return h("div", { className: "report-period__months" }, ...Array.from({ length: 12 }, (_, index) => {
        const month = `${year}-${String(index + 1).padStart(2, "0")}`; const marks = reportMarks(marked, month);
        return h("button", { type: "button", disabled: month > lastMonth, "aria-current": month === shown ? "true" : undefined,
          "aria-label": `${monthTitle(month)}${spokenMarks(marks)}`, onClick: () => { shown = month; monthsView = false; focusDay = null; draw(true); } },
        h("span", { text: monthName(`${month}-01`).replace(/^./, (letter) => letter.toLocaleUpperCase("it-IT")) }), dots(marks));
      }));
    }
    function dayGrid(marked) {
      const { weeks } = calendarMonth(shown); const days = weeks.flat().filter(Boolean).map((cell) => cell.date);
      const reachable = (day) => days.includes(day) && day <= today;
      if (!reachable(focusDay)) focusDay = [draft.to, draft.from, today].find(reachable) || days[0];
      const cell = ({ date: day, name }) => {
        const marks = reportMarks(marked, day); const start = day === draft.from; const end = day === draft.to;
        const inside = Boolean(draft.to && day >= draft.from && day <= draft.to);
        const classes = [inside && "is-inside", inside && start && "is-start", inside && end && "is-end", day === days[0] && "is-first", day === days.at(-1) && "is-last"].filter(Boolean).join(" ");
        return h("td", { role: "gridcell", className: classes, "aria-selected": String(inside || start) },
          h("button", { className: `report-period__day${start || end ? " is-selected" : ""}${day === today ? " is-today" : ""}`, type: "button", disabled: day > today,
            tabindex: day === focusDay ? "0" : "-1", dataset: { date: day },
            "aria-label": `${name}${day === today ? ", oggi" : ""}${spokenMarks(marks)}${start ? ", inizio periodo" : ""}${end ? ", fine periodo" : ""}` },
          h("span", { text: String(Number(day.slice(8))) }), dots(marks)));
      };
      return h("table", { role: "grid", "aria-label": monthTitle(shown) },
        h("thead", {}, h("tr", {}, ...WEEKDAYS.map((name) => h("th", { scope: "col", text: name })))),
        h("tbody", {}, ...weeks.map((week) => h("tr", {}, ...week.map((day) => (day ? cell(day) : h("td")))))));
    }
    area.addEventListener("click", (event) => {
      const button = event.target.closest(".report-period__day"); if (!button || button.disabled) return;
      focusDay = button.dataset.date; draft = nextRange(draft, focusDay); draw(true);
    });
    area.addEventListener("keydown", (event) => {
      const day = event.target.closest(".report-period__day")?.dataset.date; if (!day) return;
      const weekday = (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7;
      let target = null;
      if (KEYS[event.key]) target = shiftDate(day, ...KEYS[event.key]);
      else if (event.key === "Home") target = shiftDate(day, -weekday);
      else if (event.key === "End") target = shiftDate(day, 6 - weekday);
      if (!target) return;
      event.preventDefault();
      if (target > today) target = today;
      if (target < `${firstMonth}-01`) target = `${firstMonth}-01`;
      focusDay = target; shown = target.slice(0, 7); draw(true);
    });
    draw(); place(fieldBox);
    trigger.setAttribute("aria-expanded", "true");
    window.addEventListener("resize", onResize);
    (quick.querySelector('[aria-pressed="true"]') || area.querySelector('[tabindex="0"]'))?.focus({ preventScroll: true });
  }
  return { element: trigger, get value() { return applied; }, reset() { applied = presetPeriod("all", today); text.textContent = periodText(applied); } };
}
