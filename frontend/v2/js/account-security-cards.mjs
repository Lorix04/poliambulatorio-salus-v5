// C04.1 F09: «Password» and «Sessioni attive» cards of the shared «Sicurezza account» page (every role).
import { alertBox, confirmationDialog, h, loadingState, serviceError, setBusy, validationSummary } from "./components.mjs";
import { icon } from "./icons.mjs";
import { passwordChangeProblem, passwordErrorMessage, sessionRowView, sessionsErrorMessage } from "./account-security-logic.mjs";

function focusLater(node) { requestAnimationFrame(() => node?.focus?.({ preventScroll: false })); }

function passwordInput(id, label, autocomplete, hint) {
  const input = h("input", { id, name: id, type: "password", required: true, autocomplete, spellcheck: "false",
    ...(autocomplete === "new-password" ? { minLength: 15, maxLength: 128 } : { maxLength: 512 }),
    ...(hint ? { "aria-describedby": `${id}-hint` } : {}) });
  const field = h("div", { className: "field" }, h("label", { for: id }, label), input,
    hint ? h("p", { id: `${id}-hint`, className: "field__hint", text: hint }) : null);
  return { field, input };
}

/** Change of the own password. On success the session was rotated by the server: the page adopts it (new CSRF). */
export function passwordCard({ api, store, onReauthenticate }) {
  const status = h("div", { className: "account-security__feedback" });
  const current = passwordInput("account-current-password", "Password attuale", "current-password");
  const next = passwordInput("account-new-password", "Nuova password", "new-password", "Almeno 15 caratteri. Puoi usare una frase, spazi e caratteri accentati.");
  const confirm = passwordInput("account-confirm-password", "Ripeti la nuova password", "new-password");
  const submit = h("button", { type: "submit", className: "button" }, icon("key-round"), h("span", { text: "Cambia password" }));
  const form = h("form", { className: "account-security__form", novalidate: true, "aria-describedby": "account-password-note" },
    current.field, next.field, confirm.field, h("div", { className: "account-security__actions" }, submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    status.replaceChildren();
    const problem = passwordChangeProblem({ current: current.input.value, next: next.input.value, confirm: confirm.input.value });
    confirm.input.setCustomValidity(problem === "Le due password nuove non coincidono." ? problem : "");
    next.input.setCustomValidity(problem && problem !== "Le due password nuove non coincidono." ? problem : "");
    if (validationSummary(form)) return;
    setBusy(submit, true, "Aggiornamento in corso…");
    try {
      const session = await api.changePassword(current.input.value, next.input.value);
      store.setSession(session);  // the old CSRF token is no longer accepted
      form.reset();
      const done = alertBox("Password aggiornata. Le altre sessioni aperte del tuo account sono state chiuse.", "success");
      done.tabIndex = -1;
      status.replaceChildren(done);
      focusLater(done);
    } catch (error) {
      const message = alertBox(passwordErrorMessage(error), error?.code === "REAUTHENTICATION_REQUIRED" ? "warning" : "danger");
      if (error?.code === "REAUTHENTICATION_REQUIRED") {
        message.id = "account-password-reauth"; message.removeAttribute("role");
        const again = h("button", { type: "button", className: "button", onClick: onReauthenticate, "aria-describedby": message.id }, icon("log-out"), h("span", { text: "Accedi di nuovo" }));
        status.replaceChildren(h("div", { className: "mfa-reauth" }, message, again));
        focusLater(again);
      } else {
        status.replaceChildren(message);
        if (error?.code === "CURRENT_PASSWORD_INVALID") { current.input.setAttribute("aria-invalid", "true"); current.input.select(); current.input.focus(); }
      }
    } finally { setBusy(submit, false); }
  });
  current.input.addEventListener("input", () => current.input.removeAttribute("aria-invalid"));
  return h("section", { className: "account-security__card", "aria-labelledby": "account-password-title" },
    h("h2", { id: "account-password-title", text: "Password" }),
    h("p", { id: "account-password-note", text: "Dopo il cambio resterai collegato qui; le altre sessioni aperte del tuo account verranno chiuse." }),
    status, form);
}

/** The account's live sessions with start and last activity, as Salus records them; end one or all the others. */
export function sessionsCard({ api, signal, announce }) {
  const title = h("h2", { id: "account-sessions-title", tabindex: "-1", text: "Sessioni attive" });
  const body = h("div", { className: "account-security__sessions" }, loadingState());
  const feedback = h("div", { className: "account-security__feedback" });
  const card = h("section", { className: "account-security__card", "aria-labelledby": "account-sessions-title" }, title,
    h("p", { text: "Le sessioni in cui il tuo account è collegato. Se non riconosci una sessione, chiudila e cambia la password." }),
    feedback, body);

  async function load({ focus = false } = {}) {
    let data;
    try { data = await api.listOwnSessions(); } catch (error) { if (!signal?.aborted) body.replaceChildren(serviceError(error, load)); return; }
    if (signal?.aborted) return;
    const views = (data.items || []).map(sessionRowView);
    const others = views.filter((view) => view.canRevoke);
    const list = h("ul", { className: "account-session-list", "aria-label": "Sessioni attive del tuo account" }, ...views.map((view) => {
      const action = view.canRevoke
        ? h("button", { type: "button", className: "button button--secondary", "aria-label": view.revokeLabel }, icon("log-out"), h("span", { text: "Chiudi" }))
        : h("span", { className: "badge badge--success", text: "In uso ora" });
      if (view.canRevoke) action.addEventListener("click", () => confirmationDialog({
        title: "Chiudere questa sessione?", confirmLabel: "Chiudi sessione", danger: true,
        message: "Chi la sta usando dovrà accedere di nuovo.", contextRows: [["Sessione", view.lines.join(" · ")]],
        errorMessage: sessionsErrorMessage,
        onConfirm: async () => {
          try { await api.revokeOwnSession(view.id); }
          catch (error) { if (error?.code !== "RESOURCE_NOT_FOUND") throw error; }
          announce("Sessione chiusa."); await load({ focus: true });
        },
      }));
      return h("li", { className: "account-session" }, h("span", { className: "mfa-method__icon", "aria-hidden": "true" }, icon(view.canRevoke ? "clock" : "shield-check")),
        h("div", { className: "account-session__copy" }, h("strong", { text: view.title }), ...view.lines.map((line) => h("span", { text: line }))), action);
    }));
    const endAll = h("button", { type: "button", className: "button button--secondary", disabled: others.length ? undefined : true }, icon("log-out"), h("span", { text: "Chiudi tutte le altre sessioni" }));
    endAll.addEventListener("click", () => confirmationDialog({
      title: "Chiudere tutte le altre sessioni?", confirmLabel: "Chiudi le altre", danger: true,
      message: `${others.length === 1 ? "Verrà chiusa 1 sessione." : `Verranno chiuse ${others.length} sessioni.`} Questa sessione resta aperta.`,
      errorMessage: sessionsErrorMessage,
      onConfirm: async () => {
        const { revoked_count: count } = await api.revokeOtherSessions();
        announce(count === 1 ? "1 sessione chiusa." : `${count} sessioni chiuse.`); await load({ focus: true });
      },
    }));
    const none = others.length ? [] : [h("p", { className: "mfa-note", text: "Non ci sono altre sessioni aperte." })];
    body.replaceChildren(list, ...none, h("div", { className: "account-security__actions" }, endAll));
    if (focus) focusLater(title);
  }
  load();
  return card;
}
