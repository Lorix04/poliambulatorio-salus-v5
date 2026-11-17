import { alertBox, confirmationDialog, h, loadingState, serviceError, setBusy, validationSummary } from "./components.mjs";
import { collectAllPages } from "./pagination-state.mjs";

const taskTypes = {
  VITAL_SIGNS: "Rilevazione parametri",
  CLINICAL_RECORD: "Supporto alla cartella clinica",
};

export function nurseAssignmentPanel(api, encounterId) {
  const title = h("h2", { id: "nurse-assignments-title", tabindex: "-1", text: "Attività infermieristiche" });
  const feedback = h("div", { role: "status" });
  const body = h("div", { className: "stack" }, loadingState());
  const panel = h("section", { className: "card doctor-card stack", "aria-labelledby": title.id }, title, feedback, body);
  let pending = false;

  const update = async (operation, success) => {
    if (pending) return;
    pending = true;
    feedback.replaceChildren();
    try {
      await operation();
      feedback.textContent = success;
      await load();
      title.focus();
    } catch (error) {
      if (error.status !== 409 && error.status !== 412 && error.status !== 404) throw error;
      await load();
      feedback.append(alertBox("Le attività sono cambiate. Verifica l’elenco aggiornato.", "warning"));
      title.focus();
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
          onConfirm: () => update(() => api.endNurseAssignment(
            item.public_id, `"encounter-participant:${item.public_id}:${item.version}"`,
          ), "Attività terminata."),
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
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (pending || validationSummary(form)) return;
      setBusy(submit, true);
      try {
        await update(() => api.assignNurse(encounterId, {
          staff_public_id: nurse.value, task_scope: task.value,
        }), "Attività assegnata.");
      } catch (error) {
        feedback.replaceChildren(serviceError(error));
      } finally {
        setBusy(submit, false);
      }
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
    } catch (error) {
      body.replaceChildren(serviceError(error, load));
    }
  }

  load();
  return panel;
}
