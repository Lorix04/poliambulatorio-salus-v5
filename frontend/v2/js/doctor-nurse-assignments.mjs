import { alertBox, confirmationDialog, h, loadingState, serviceError, setBusy, validationSummary } from "./components.mjs";
import { collectAllPages } from "./pagination-state.mjs";
import { assertionFailure, createServerOperation, outcomeText, serverOperationNotice } from "./doctor-logic.mjs";

const taskTypes = {
  VITAL_SIGNS: "Rilevazione parametri",
  CLINICAL_RECORD: "Supporto alla cartella clinica",
};

/** The server refused: nothing was recorded. Any other failure of a command without a token has an unknown outcome. */
const answered = (error) => Number(error?.status) >= 400 && Number(error.status) < 500 && Number(error.status) !== 408;

export function nurseAssignmentPanel(api, encounterId, whileWriting = (work) => work()) {
  const title = h("h2", { id: "nurse-assignments-title", tabindex: "-1", text: "Attività infermieristiche" });
  const feedback = h("div", { role: "status" });
  const body = h("div", { className: "stack" }, loadingState());
  const panel = h("section", { className: "card doctor-card stack", "aria-labelledby": title.id }, title, feedback, body);
  let pending = false;
  // C05.2-final RV21 A2 (WCAG 2.4.3): replacing the feedback may remove the control that had focus; the new notice takes it.
  const show = (node) => { node.tabIndex = -1; feedback.replaceChildren(node); node.focus(); };
  // C05.2-final ADR-049: one server operation token per assignment (server-side reconciliation, memory only).
  const assignOps = createServerOperation({ api, operation: "clinical.participant.assign", targetType: "Encounter", targetId: encounterId });

  /** Resolves true only when the server recorded the command. */
  const update = async (operation, success, refused) => {
    if (pending) return false;
    pending = true;
    feedback.replaceChildren();
    try {
      try { await operation(); }
      catch (error) {
        // C05.2 EXT-C051-02: an IDEMPOTENCY_* 409 is the outcome of this very request (in progress, key reuse), not a changed
        // list: the caller classifies it and keeps the key when the outcome is uncertain.
        // C05.2-final ADR-049: an OPERATION_* 409 (token unknown, expired, cancelled) is also the outcome of this request.
        // R01 closure Q05: LOCK_WAIT_TIMEOUT too: nothing was registered and the list has not changed because of it.
        if (/^(IDEMPOTENCY_|OPERATION_|LOCK_WAIT_TIMEOUT$)/.test(String(error?.code || "")) || (error.status !== 409 && error.status !== 412 && error.status !== 404)) throw error;
        await load();
        // R01-BL-03: a refusal of the state is certain: what did not happen is said first.
        feedback.append(alertBox(`${refused}: le attività o l’accesso sono cambiati e questa richiesta non ha modificato nulla. Verifica l’elenco aggiornato.`, "warning"));
        title.focus();
        return false;
      }
      // C05.2 EXT-C051-02: the write is confirmed; a failed list refresh is reported as such and never invites a repeat.
      feedback.textContent = success;
      if (await load() === false) feedback.replaceChildren(alertBox(`${success} L’elenco non si è aggiornato: ricarica la pagina. Non ripetere l’operazione: è già registrata.`, "warning"));
      title.focus();
      return true;
    } finally {
      pending = false;
    }
  };

  const assignmentList = (items) => items.length
    ? h("ul", { className: "stack" }, ...items.map((item) => {
      const end = h("button", { className: "button button--secondary", type: "button", text: "Termina attività" });
      end.onclick = () => {
        if (pending) return;
        const dialog = confirmationDialog({
          title: "Terminare l’attività infermieristica?",
          message: "L’infermiere perderà l’accesso a questa visita.",
          contextRows: [["Infermiere", item.display_name], ["Attività", taskTypes[item.task_scope] || item.task_scope]],
          confirmLabel: "Termina attività",
          danger: true,
          onConfirm: () => whileWriting(() => update(() => api.endNurseAssignment(
            item.public_id, `"encounter-participant:${item.public_id}:${item.version}"`,
          ), "Attività terminata.", "Attività non terminata")),
          // RV5-4: without an answer the activity may have ended, so the Nurse may have lost the access already.
          errorMessage: (error) => error?.code === "LOCK_WAIT_TIMEOUT" ? "Attività non terminata: un’altra operazione stava usando gli stessi dati. Attendi qualche secondo e riprova."
            : answered(error) ? "Attività non terminata. Chiudi e verifica l’elenco aggiornato."
            : "Esito non confermato: l’attività potrebbe essere già terminata. Chiudi, ricarica la pagina e verifica l’elenco prima di riprovare.",
          retryAfter: answered,
        });
        dialog.addEventListener("close", () => { if (!end.isConnected) title.focus(); }, { once: true });
      };
      return h("li", { className: "stack" },
        h("span", { text: `${item.display_name} · ${taskTypes[item.task_scope] || item.task_scope}` }), end);
    }))
    : h("p", { className: "muted", text: "Nessuna attività infermieristica attiva." });

  const assignmentForm = (options) => {
    if (!options.length) return h("p", { className: "muted", text: "Nessun infermiere disponibile per questo accesso." });
    const nurse = h("select", { name: "nurse", required: true }, h("option", { value: "", text: "Seleziona" }),
      ...options.map((item) => h("option", { value: item.staff_public_id, text: item.display_name })));
    const task = h("select", { name: "task", required: true }, h("option", { value: "", text: "Seleziona" }),
      ...Object.entries(taskTypes).map(([value, text]) => h("option", { value, text })));
    const submit = h("button", { className: "button", type: "submit", text: "Assegna attività" });
    const form = h("form", { className: "stack", novalidate: true },
      h("label", { className: "field" }, "Infermiere", nurse),
      h("label", { className: "field" }, "Tipo di attività", task), submit);
    const send = (options = {}) => whileWriting(async () => {
      setBusy(submit, true);
      const body = { staff_public_id: nurse.value, task_scope: task.value }; let key = null;
      try {
        const ready = await assignOps.prepare(options);
        if (ready.kind !== "ready") {
          // C05.2-final ADR-049: an earlier assignment recorded, in progress or not verifiable: no new write without a choice.
          const notice = serverOperationNotice(ready);
          const box = alertBox(outcomeText(notice), "warning");
          if (notice.action) box.lastElementChild.append(h("button", { className: "button button--secondary", type: "button", text: notice.action,
            onClick: () => send(ready.kind === "completed-before" ? { newValue: ready.rows } : { acknowledged: ready.rows }) }));
          show(box);
          return;
        }
        key = ready.key;
        const recorded = await update(() => api.assignNurse(encounterId, body, key), "Attività assegnata.", "Attività non assegnata");
        assignOps.settle(recorded ? "done" : "rejected");
      } catch (error) {
        // C05.1 EXT-C05-01: a 5xx or a lost response may follow a committed assignment; the next submit asks the server.
        const outcome = assertionFailure(error, "participants");
        assignOps.settle(outcome.kind);
        show(["uncertain", "confirmed", "conflict", "busy"].includes(outcome.kind) ? alertBox(outcomeText(outcome), "warning") : serviceError(error));
      } finally {
        assignOps.release(key);
        setBusy(submit, false);
      }
    });
    form.onsubmit = (event) => {
      event.preventDefault();
      if (pending || validationSummary(form)) return;
      send();
    };
    return form;
  };

  async function load() {
    try {
      const [options, assignments] = await Promise.all([
        collectAllPages((page, size) => api.listNurseOptions(encounterId, page, size)),
        collectAllPages((page, size) => api.listNurseAssignments(encounterId, page, size)),
      ]);
      body.replaceChildren(assignmentList(assignments.items), assignmentForm(options.items));
      return true;
    } catch (error) {
      body.replaceChildren(serviceError(error, load));
      return false;
    }
  }

  load();
  return panel;
}
