import { alertBox, brand, h, setBusy, validationSummary } from "./components.mjs";
import { icon } from "./icons.mjs";
import { landingPath } from "./router.mjs";
import { authErrorMessage, sessionNotice } from "./auth-errors.mjs";
import { consumeReturnPath } from "./mfa-pages.mjs";

export const LOGIN_CONTEXTS = Object.freeze({
  "/patient/login": ["PATIENT", "Portale Paziente", "Accedi", "Inserisci le tue credenziali per accedere al portale Salus."],
  "/staff/login": ["STAFF", "Workspace staff", "Accesso operatori", "Accedi con il tuo account organizzativo."],
  "/administration/login": ["ADMINISTRATION", "Accesso privilegiato", "Amministrazione di sistema", "Accesso riservato agli amministratori autorizzati per la gestione tecnica di account, ruoli e sessioni."],
});
const CONTEXT_PATH = { patient: "/patient", staff: "/staff", administration: "/administration" };
const ACCOUNT_CONTEXT = { patient: "PATIENT", staff: "STAFF", administration: "ADMINISTRATION" };

function authBrandLockup(context) {
  const node = h("div", { className: "auth-card__brand" }, brand());
  if (context === "administration") node.append(h("span", { className: "auth-card__brand-subtitle", text: "Amministrazione" }));
  return node;
}

function authCard(eyebrow, title, intro, { context = "patient", showBrand = false, className = "" } = {}) {
  const node = h("section", { className: `auth-card${className ? ` ${className}` : ""}`, "aria-labelledby": "auth-title" });
  if (showBrand) node.append(authBrandLockup(context));
  node.append(h("p", { className: "eyebrow", text: eyebrow }), h("h1", { id: "auth-title", text: title }), h("p", { className: "page-intro", text: intro }));
  return node;
}
function messageArea() { return h("div", { className: "auth-status", "aria-live": "polite", "aria-atomic": "true" }); }
// C02: the error is announced and receives focus, so keyboard and screen-reader users land on what went wrong.
function showFailure(status, message, ...extra) {
  const alert = alertBox(message, "danger");
  alert.setAttribute("tabindex", "-1");
  alert.removeAttribute("role");          // announced once, by the focus move (no live region or alert role on top)
  status.setAttribute("aria-live", "off");
  status.replaceChildren(alert, ...extra.filter(Boolean));
  alert.focus();
}

function authField({ label, id, name, type = "text", autocomplete, required = false, minlength, maxlength, placeholder = "", hint = "", iconName, readOnly = false }) {
  const hintId = hint ? `${id}-hint` : null;
  const input = h("input", { id, name, type, autocomplete, required, minlength, maxlength, placeholder, readonly: readOnly || undefined, "aria-describedby": hintId || undefined });
  const control = h("div", { className: "auth-control" }, iconName ? icon(iconName, { className: "auth-control__leading" }) : null, input);
  const field = h("div", { className: "field auth-field" }, h("label", { for: id, text: label }), control);
  if (hint) field.append(h("span", { id: hintId, className: "field__hint", text: hint }));
  return { field, input, control };
}

function passwordField({ id, name, label = "Password", autocomplete = "current-password", placeholder = "La tua password", hint = "", showText = false }) {
  const { field, input, control } = authField({ label, id, name, type: "password", autocomplete, required: true, minlength: "15", maxlength: "128", placeholder, hint, iconName: "lock" });
  const actionLabel = h("span", { className: "auth-control__action-label", text: "Mostra" });
  const toggle = h("button", { className: `auth-control__action${showText ? " auth-control__action--labeled" : ""}`, type: "button", "aria-label": `Mostra ${label.toLowerCase()}`, "aria-pressed": "false" }, icon("eye"), showText ? actionLabel : null);
  const setVisibility = (visible) => {
    input.type = visible ? "text" : "password";
    const verb = visible ? "Nascondi" : "Mostra";
    toggle.setAttribute("aria-label", `${verb} ${label.toLowerCase()}`);
    toggle.setAttribute("aria-pressed", String(visible));
    actionLabel.textContent = verb;
    toggle.classList.toggle("is-active", visible);
  };
  toggle.addEventListener("click", () => setVisibility(input.type !== "text"));
  control.append(toggle);
  return { field, input, toggle, setVisibility };
}

function passwordRulesPanel(input) {
  const id = `${input.id}-rules`;
  const rules = ["Almeno 15 caratteri", "Meglio se con lettere, numeri e simboli", "Puoi usare spazi e caratteri Unicode"];
  const ruleIds = rules.map((_, index) => `${id}-${index + 1}`);
  const described = [input.getAttribute("aria-describedby"), ...ruleIds].filter(Boolean).join(" ");
  input.setAttribute("aria-describedby", described);
  // C02: the length rule reflects what is typed (the only enforced rule); the other two are guidance, not checks.
  const state = h("span", { className: "sr-only", text: ": non ancora soddisfatto" });
  const lengthRule = h("p", { className: "auth-password-rule", dataset: { met: "false" } }, icon("circle"), h("span", { id: ruleIds[0] }, rules[0], state));
  input.addEventListener("input", () => {
    const met = [...input.value].length >= 15;
    lengthRule.dataset.met = String(met);
    lengthRule.firstChild.replaceWith(icon(met ? "circle-check-big" : "circle"));
    state.textContent = met ? ": soddisfatto" : ": non ancora soddisfatto";
  });
  return h("div", { id, className: "auth-password-rules auth-password-rules--inline", role: "group", "aria-label": "Requisiti password" },
    lengthRule, ...rules.slice(1).map((text, index) => h("p", {}, icon("info"), h("span", { id: ruleIds[index + 1], text }))),
  );
}

function actionInfo(message, tone = "info") {
  return h("div", { className: `auth-action-info auth-action-info--${tone}`, role: "note" }, icon("info"), h("p", { text: message }));
}

function loginSupport(context) {
  if (context === "patient") return h("div", { className: "auth-assistance" }, icon("info"), h("p", { text: "Se hai bisogno di assistenza, contatta il tuo centro Salus." }));
  if (context === "administration") return h("div", { className: "auth-assistance" }, icon("info"), h("p", { text: "Questa area non consente l’accesso ai contenuti clinici dei pazienti." }));
  return h("div", { className: "auth-assistance" }, icon("shield-check"), h("div", {}, h("strong", { text: "Accesso riservato" }), h("p", { text: "L’accesso è riservato al personale autorizzato del Centro Salus." })));
}

export function loginPage({ path, identity, navigate }) {
  const [accountContext, eyebrow, title, intro] = LOGIN_CONTEXTS[path] || LOGIN_CONTEXTS["/staff/login"];
  const context = accountContext.toLowerCase() === "patient" ? "patient" : accountContext.toLowerCase() === "administration" ? "administration" : "staff";
  const card = authCard(eyebrow, title, intro, { context, showBrand: context !== "patient", className: `auth-card--${context}` });
  const status = messageArea();
  const email = authField({ label: context === "staff" ? "E-mail di lavoro" : context === "administration" ? "E-mail amministrativa" : "E-mail", id: "login-email", name: "email", type: "email", autocomplete: "username", required: true, placeholder: context === "patient" ? "nome.cognome@example.it" : "nome.cognome@salus.it", iconName: "mail" });
  const password = passwordField({ id: "login-password", name: "password" });
  const buttonLabel = context === "administration" ? "Accedi all’amministrazione" : "Accedi";
  const submit = h("button", { className: "button button--block auth-submit", type: "submit" }, h("span", { text: buttonLabel }), icon("arrow-right"));
  const form = h("form", { method: "post", novalidate: true, className: "auth-form" }, email.field, password.field);
  form.append(submit);
  const notice = sessionNotice.take();
  if (notice) status.append(alertBox(...notice));
  form.onsubmit = async (event) => {
    event.preventDefault(); form.querySelector(".error-summary")?.remove(); status.replaceChildren(); if (validationSummary(form)) return;
    setBusy(submit, true, "Accesso in corso…");
    try {
      const session = await identity.login(email.input.value, password.input.value, accountContext);
      // a pending session goes to its second-factor step (which honours the return path); a full one may return now
      const pending = session?.mfa_state && session.mfa_state !== "SATISFIED";
      navigate(pending ? landingPath(session) : consumeReturnPath() || landingPath(session), { replace: true });
    } catch (error) {
      // C02: a blocked password login offers the verified path (password + second factor), never a bypass.
      const verified = error?.status === 429 ? h("a", { className: "button button--secondary button--block auth-verified-link", href: `${CONTEXT_PATH[context]}/login/verified`, "data-route": true }, icon("shield-check"), h("span", { text: "Accedi con verifica rafforzata" })) : null;
      showFailure(status, authErrorMessage(error, "login"), verified);
    } finally { setBusy(submit, false); }
  };
  const links = h("div", { className: "auth-links" }, h("a", { href: `${CONTEXT_PATH[context]}/recovery`, "data-route": true, text: "Password dimenticata?" }));
  if (context === "patient") links.append(h("span", { className: "auth-activation-link" }, "Devi attivare il tuo account? ", h("a", { href: "/patient/activate", "data-route": true, text: "Attiva account" })));
  card.append(status, form, h("div", { className: "auth-divider", "aria-hidden": "true" }, h("span", { text: context === "patient" ? "oppure" : "" })), links, loginSupport(context));
  return { node: card, context, title, variant: "login" };
}

function companionSection(iconName, title, text) {
  return h("div", { className: "auth-companion__section" }, icon(iconName), h("div", {}, h("strong", { text: title }), h("p", { text })));
}

function companionSurface(...children) {
  return h("div", { className: "auth-companion__surface" }, ...children);
}

function actionCompanion(name) {
  if (name === "recovery") return h("aside", {
    className: "auth-companion auth-companion--recovery",
    "aria-label": "Informazioni sul recupero account",
    role: "status",
    "aria-live": "polite",
    "aria-atomic": "true",
    tabindex: "-1",
    hidden: true,
    dataset: { state: "initial" },
  }, companionSurface(
    h("div", { className: "auth-companion__symbol auth-companion__symbol--success" }, icon("check")),
    h("h2", { text: "Dopo l’invio" }),
    h("p", { className: "page-intro", text: "Se esiste un account idoneo associato a questa e-mail, riceverai le istruzioni per reimpostare la password." }),
    companionSection("info", "Cosa succede ora?", "Controlla la tua casella di posta. Potrebbe essere necessario qualche minuto; verifica anche la cartella spam."),
    companionSection("shield-check", "La tua sicurezza è importante", "Per proteggere i tuoi dati, Salus usa lo stesso messaggio di conferma indipendentemente dall’esistenza dell’account."),
  ));
  if (name === "reset") return h("aside", {
    className: "auth-companion auth-companion--reset",
    "aria-label": "Esito reimpostazione password",
    role: "status",
    "aria-live": "polite",
    "aria-atomic": "true",
    hidden: true,
    dataset: { state: "initial" },
  });
  return null;
}

function markCompanionSuccess(companion, name, base) {
  if (!companion) return;
  companion.dataset.state = "success";
  companion.hidden = false;
  const successBody = name === "recovery"
    ? companionSurface(
      h("div", { className: "auth-companion__symbol auth-companion__symbol--success" }, icon("check")),
      h("h2", { text: "Richiesta ricevuta" }),
      h("p", { className: "page-intro", text: "Se esiste un account idoneo associato a questa e-mail, riceverai le istruzioni per reimpostare la password." }),
      companionSection("info", "Cosa succede ora?", "Controlla la tua casella di posta. Potrebbe essere necessario qualche minuto; verifica anche la cartella spam."),
      companionSection("shield-check", "La tua sicurezza è importante", "Per proteggere i tuoi dati, Salus usa lo stesso messaggio di conferma per tutte le richieste, indipendentemente dall’esistenza dell’account."),
    )
    : companionSurface(
      h("div", { className: "auth-companion__symbol auth-companion__symbol--success" }, icon("check")),
      h("h2", { text: "Password aggiornata" }),
      h("p", { className: "page-intro", text: "Per motivi di sicurezza, accedi nuovamente." }),
      h("div", { className: "auth-companion__success-note" }, icon("info"), h("p", { text: "La tua password è stata modificata con successo. Ora puoi effettuare l’accesso con le nuove credenziali." })),
      h("a", { className: "button button--block auth-companion__cta", href: `${base}/login`, "data-route": true }, h("span", { text: "Vai al login" }), icon("arrow-right")),
    );
  companion.replaceChildren(successBody);
}

export function accountActionPage({ route, identity }) {
  const context = Object.hasOwn(ACCOUNT_CONTEXT, route.params.context) ? route.params.context : "staff";
  const base = CONTEXT_PATH[context];
  const config = route.name === "activate"
    ? ["Attivazione account", "Attiva il tuo account", "Completa l’attivazione del tuo account per accedere ai servizi di Salus.", "Attiva account"]
    : route.name === "reset"
      ? ["Sicurezza account", "Imposta una nuova password", "Scegli una nuova password per proteggere il tuo account Salus.", "Salva nuova password"]
      : ["Recupero account", "Recupera accesso", "Inserisci l’e-mail associata al tuo account. Se l’account esiste, riceverai le istruzioni per reimpostare la password.", "Invia istruzioni"];
  const card = authCard(config[0], config[1], config[2], { context, className: `auth-card--action auth-card--${route.name}` });
  const status = messageArea();
  const form = h("form", { method: "post", novalidate: true, className: "auth-form" });
  let token; let email; let password; let confirmation;
  if (route.name !== "recovery") {
    token = authField({ label: route.name === "activate" ? "Codice di attivazione" : "Codice ricevuto", id: "action-token", name: "token", autocomplete: "off", required: true, placeholder: "Codice di sicurezza", iconName: "key-round" });
    token.field.classList.add("auth-token-field");
    form.append(token.field);
    try {
      const fromLink = new URL(window.location.href).searchParams.get("token");
      if (fromLink) {
        token.input.value = fromLink;
        window.history.replaceState(window.history.state, "", window.location.pathname);  // the code never stays in history
      }
    } catch { /* manual entry stays available */ }
  }
  if (route.name === "recovery") {
    email = authField({ label: "E-mail", id: "action-email", name: "email", type: "email", autocomplete: "email", required: true, placeholder: "nome.cognome@example.it", iconName: "mail" });
    form.append(email.field);
  } else {
    password = passwordField({ id: "action-password", name: "password", label: "Nuova password", autocomplete: "new-password", placeholder: "Nuova password", hint: "Usa almeno 15 caratteri. Puoi usare spazi e caratteri Unicode.", showText: true });
    confirmation = passwordField({ id: "action-password-confirm", name: "password_confirm", label: "Conferma password", autocomplete: "new-password", placeholder: "Ripeti la password", showText: true });
    form.append(password.field);
    if (route.name === "reset") form.append(passwordRulesPanel(password.input));
    form.append(confirmation.field);
  }
  const submit = h("button", { className: "button button--block auth-submit", type: "submit" }, h("span", { text: config[3] }), icon("arrow-right"));
  const backLink = route.name === "activate"
    ? h("a", { className: "button button--secondary button--block auth-back-link", href: `${base}/login`, "data-route": true, text: "Torna all’accesso" })
    : h("a", { className: "auth-back-link auth-back-link--text", href: `${base}/login`, "data-route": true, text: "Torna all’accesso" });
  form.append(submit, backLink);
  if (route.name === "activate") form.append(actionInfo("Dopo l’attivazione dovrai accedere nuovamente con la nuova password."));
  if (route.name === "recovery") form.append(actionInfo("Dopo aver impostato una nuova password, dovrai accedere nuovamente al tuo account."));
  const companion = actionCompanion(route.name);
  const layout = companion
    ? h("div", {
      className: `auth-action-layout${route.name === "reset" ? " auth-action-layout--reset" : route.name === "recovery" ? " auth-action-layout--recovery" : ""}`,
      dataset: { state: "initial" },
    }, card, companion)
    : null;
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (route.name === "recovery" && submit.disabled) return;
    form.querySelector(".error-summary")?.remove(); status.replaceChildren();
    if (confirmation) confirmation.input.setCustomValidity(password.input.value === confirmation.input.value ? "" : "Le password non coincidono.");
    if (validationSummary(form)) return;
    setBusy(submit, true, route.name === "recovery" ? "Invio in corso…" : undefined);
    try {
      if (route.name === "activate") await identity.activate(token.input.value, password.input.value);
      else if (route.name === "reset") await identity.resetPassword(token.input.value, password.input.value);
      else await identity.recover(email.input.value);
      if (companion) markCompanionSuccess(companion, route.name, base);
      if (route.name === "reset") {
        card.hidden = true;
        if (layout) layout.dataset.state = "success";
      }
      if (route.name === "activate") {
        form.hidden = true;
        status.append(alertBox("Account attivato. Ora puoi accedere con la nuova password.", "success"), h("a", { className: "button", href: `${base}/login`, "data-route": true, text: "Torna all’accesso" }));
      } else if (route.name === "recovery") {
        card.hidden = true;
        if (layout) layout.dataset.state = "success";
        companion?.focus({ preventScroll: true });
      } else {
        form.hidden = true;
      }
    } catch (error) {
      showFailure(status, authErrorMessage(error, route.name === "recovery" ? "recover" : route.name));
    } finally {
      if (route.name === "recovery" || !form.hidden) setBusy(submit, false);
    }
  };
  card.append(status, form);
  const node = layout || card;
  return { node, context, title: config[1], variant: route.name };
}
