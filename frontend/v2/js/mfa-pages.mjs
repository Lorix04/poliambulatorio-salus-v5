// C02 / ADR-040, ADR-042 — second-factor screens: challenge and first enrolment of a pending session, own account
// security (factors, recovery codes), and the verified alternative login used while the password login is blocked.
// Every action calls the real identity API; methods are offered only from the server's `mfa_methods` / availability.
import { alertBox, confirmationDialog, emptyState, formatDate, h, loadingState, serviceError, setBusy, validationSummary } from "./components.mjs";
import { icon } from "./icons.mjs";
import { passwordCard, sessionsCard } from "./account-security-cards.mjs";
import { authErrorMessage, passkeyErrorMessage, sessionNotice } from "./auth-errors.mjs";
import { contextBase, landingPath, safeReturnPath } from "./router.mjs";
import { createPasskey, usePasskey, webauthnSupported } from "./webauthn-json.mjs";

const RETURN_KEY = "salus.returnTo";
const KIND_LABEL = Object.freeze({ TOTP: "App di autenticazione", WEBAUTHN: "Passkey" });
const ACCOUNT_CONTEXT = Object.freeze({ patient: "PATIENT", staff: "STAFF", administration: "ADMINISTRATION" });

function storage() { try { return window.sessionStorage; } catch { return null; } }
export function rememberReturnPath(path) { try { if (safeReturnPath(path)) storage()?.setItem(RETURN_KEY, path); } catch { /* storage unavailable */ } }
export function consumeReturnPath() {
  try { const value = storage()?.getItem(RETURN_KEY); storage()?.removeItem(RETURN_KEY); return safeReturnPath(value); } catch { return null; }
}

function card(eyebrow, title, intro, className = "") {
  return h("section", { className: `auth-card auth-card--mfa${className ? ` ${className}` : ""}`, "aria-labelledby": "auth-title" },
    h("p", { className: "eyebrow", text: eyebrow }), h("h1", { id: "auth-title", text: title }), h("p", { className: "page-intro", text: intro }));
}
const statusArea = () => h("div", { className: "auth-status", "aria-live": "polite", "aria-atomic": "true" });
// Errors are announced once (by focus), never also by a live region, and tied to the input they concern.
let errorSequence = 0;
function presentError(status, node, input) {
  const target = node.classList?.contains("alert") ? node : node.querySelector?.(".alert") || node;
  target.id = target.id || `mfa-error-${++errorSequence}`;
  target.setAttribute("tabindex", "-1");
  if (target.getAttribute("role") === "alert") target.removeAttribute("role");
  status.setAttribute("aria-live", "off");
  status.replaceChildren(node);
  // a stale session is not a wrong code: "Accedi di nuovo" takes the focus and the field stays valid (C02.1 review N3)
  const reauthAction = node.classList?.contains("mfa-reauth") ? node.querySelector("button") : null;
  if (reauthAction) reauthAction.focus();
  else if (input) {
    input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", `${input.id}-hint ${target.id}`);
    input.focus(); input.select?.();
  } else target.focus();
}
function clearError(status, input) {
  status.replaceChildren();
  if (input) { input.removeAttribute("aria-invalid"); input.setAttribute("aria-describedby", `${input.id}-hint`); }
}
function showError(status, message, input) { presentError(status, alertBox(message, "danger"), input); }
const defaultRenderError = (error) => alertBox(passkeyErrorMessage(error) || authErrorMessage(error, "mfa"), "danger");

function codeField({ id, label, recovery = false }) {
  const input = h("input", {
    id, name: recovery ? "recovery_code" : "code", type: "text", required: true, autocomplete: recovery ? "off" : "one-time-code",
    inputmode: recovery ? "text" : "numeric", spellcheck: "false", autocapitalize: "characters",
    minlength: recovery ? "10" : "6", maxlength: recovery ? "13" : "7", pattern: recovery ? "[A-Za-z0-9 \\-]{10,13}" : "[0-9 ]{6,7}",
    placeholder: recovery ? "XXXXX-XXXXX" : "123 456", "aria-describedby": `${id}-hint`,
  });
  const hint = h("span", { id: `${id}-hint`, className: "field__hint", text: recovery ? "Uno dei 10 codici salvati durante la configurazione. Ogni codice vale una sola volta." : "Il codice di 6 cifre mostrato ora dall’app di autenticazione." });
  return { input, field: h("div", { className: "field auth-field mfa-code-field" }, h("label", { for: id, text: label }), h("div", { className: "auth-control" }, icon(recovery ? "file-text" : "phone", { className: "auth-control__leading" }), input), hint) };
}

// Recovery codes are shown once: copy, download and an explicit acknowledgement before continuing.
export function recoveryCodesPanel(codes, { onContinue, continueLabel = "Continua", setLeaveGuard }) {
  const list = h("ol", { className: "mfa-recovery-codes", "aria-label": "Codici di recupero" }, ...codes.map((code) => h("li", {}, h("code", { text: code }))));
  const note = h("p", { className: "mfa-recovery-note", role: "status" });
  const copy = h("button", { type: "button", className: "button button--secondary", onClick: async () => {
    try { await navigator.clipboard.writeText(codes.join("\n")); note.textContent = "Codici copiati negli appunti."; }
    catch { note.textContent = "Copia non disponibile in questo browser: usa «Scarica» oppure trascrivili."; }
  } }, icon("file-text"), h("span", { text: "Copia codici" }));
  const download = h("button", { type: "button", className: "button button--secondary", onClick: () => {
    const url = URL.createObjectURL(new Blob([`Salus — codici di recupero\n\n${codes.join("\n")}\n`], { type: "text/plain" }));
    const anchor = h("a", { href: url, download: "salus-codici-recupero.txt" });
    document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    note.textContent = "File scaricato: conservalo in un luogo sicuro.";
  } }, icon("download"), h("span", { text: "Scarica" }));
  const ack = h("input", { id: "mfa-recovery-ack", type: "checkbox" });
  const proceed = h("button", { type: "button", className: "button button--block auth-submit", disabled: true, onClick: () => { setLeaveGuard?.(() => false); onContinue(); } }, h("span", { text: continueLabel }), icon("arrow-right"));
  ack.addEventListener("change", () => { proceed.disabled = !ack.checked; });
  // shown once: leaving (navigation, reload, logout) before the acknowledgement asks for confirmation
  setLeaveGuard?.(() => !ack.checked);
  return h("section", { className: "mfa-recovery", "aria-labelledby": "mfa-recovery-title", tabindex: "-1" },
    h("h2", { id: "mfa-recovery-title", text: "Salva i codici di recupero" }),
    h("p", { text: "Se perdi il telefono o la passkey, ogni codice ti permette un accesso. Non verranno mostrati di nuovo." }),
    list, h("div", { className: "mfa-recovery-actions" }, copy, download), note,
    h("label", { className: "checkbox mfa-recovery-ack", for: "mfa-recovery-ack" }, ack, h("span", { text: "Ho salvato i codici in un luogo sicuro" })),
    proceed);
}

function focusLater(node) { requestAnimationFrame(() => node?.focus?.({ preventScroll: false })); }

// TOTP enrolment (shared by first setup and the security page): QR, manual key, confirmation with a current code.
function totpEnrollmentPanel({ api, onDone, onCancel, renderError = defaultRenderError }) {
  const panel = h("section", { className: "mfa-panel", "aria-labelledby": "mfa-totp-title" },
    h("h2", { id: "mfa-totp-title", text: "App di autenticazione" }), loadingState("Preparazione della chiave…"));
  const status = statusArea();
  (async () => {
    let enrolment;
    try { enrolment = await api.totpEnroll("App di autenticazione"); }
    catch (error) { panel.replaceChildren(panel.firstChild, status); if (onCancel) panel.append(h("button", { type: "button", className: "button button--secondary", text: "Indietro", onClick: onCancel })); presentError(status, renderError(error)); return; }
    const grouped = enrolment.secret.replace(/(.{4})/g, "$1 ").trim();
    const code = codeField({ id: "mfa-totp-confirm", label: "Codice mostrato dall’app" });
    const submit = h("button", { type: "submit", className: "button button--block auth-submit" }, h("span", { text: "Conferma e attiva" }), icon("arrow-right"));
    const form = h("form", { className: "auth-form", novalidate: true }, code.field, submit);
    form.onsubmit = async (event) => {
      event.preventDefault(); clearError(status, code.input); if (validationSummary(form)) return;
      setBusy(submit, true, "Verifica in corso…");
      try { onDone(await api.totpConfirm(enrolment.factor_public_id, code.input.value.replace(/\s+/g, ""))); }
      catch (error) { presentError(status, renderError(error), code.input); }
      finally { setBusy(submit, false); }
    };
    panel.replaceChildren(panel.firstChild,
      h("ol", { className: "mfa-steps" },
        h("li", { text: "Apri un’app di autenticazione (ad esempio quella già usata per altri servizi)." }),
        h("li", { text: "Inquadra il codice QR oppure inserisci la chiave manualmente." }),
        h("li", { text: "Scrivi qui sotto il codice di 6 cifre che l’app mostra." })),
      h("div", { className: "mfa-qr" },
        h("img", { src: enrolment.qr_svg_data_uri, alt: "Codice QR da inquadrare con l’app di autenticazione", width: "180", height: "180" }),
        h("div", { className: "mfa-secret" }, h("span", { text: "Chiave manuale" }), h("code", { text: grouped, "aria-label": `Chiave manuale ${enrolment.secret.split("").join(" ")}` }))),
      status, form, onCancel ? h("button", { type: "button", className: "auth-back-link auth-back-link--text mfa-link-button", text: "Scegli un altro metodo", onClick: onCancel }) : null);
    focusLater(code.input);
  })();
  return panel;
}

function passkeyEnrollmentPanel({ api, onDone, onCancel, renderError = defaultRenderError }) {
  const status = statusArea();
  const name = h("input", { id: "mfa-passkey-label", name: "label", type: "text", maxlength: "80", autocomplete: "off", placeholder: "Ad esempio: Portatile di reparto" });
  const submit = h("button", { type: "submit", className: "button button--block auth-submit" }, icon("key-round"), h("span", { text: "Crea passkey" }));
  const form = h("form", { className: "auth-form", novalidate: true },
    h("div", { className: "field auth-field" }, h("label", { for: "mfa-passkey-label", text: "Nome della passkey (facoltativo)" }), h("div", { className: "auth-control" }, icon("key-round", { className: "auth-control__leading" }), name)),
    submit);
  form.onsubmit = async (event) => {
    event.preventDefault(); clearError(status); setBusy(submit, true, "Conferma sul dispositivo…");
    try {
      const options = await api.webauthnRegistrationOptions();
      const credential = await createPasskey(options.public_key);
      onDone(await api.webauthnRegister(credential, name.value.trim() || null));
    } catch (error) { presentError(status, renderError(error)); }
    finally { setBusy(submit, false); }
  };
  return h("section", { className: "mfa-panel", "aria-labelledby": "mfa-passkey-title" },
    h("h2", { id: "mfa-passkey-title", text: "Passkey" }),
    h("p", { text: "Usa l’impronta, il volto, il PIN del dispositivo o una chiave di sicurezza. È il metodo più resistente al phishing." }),
    status, form, onCancel ? h("button", { type: "button", className: "auth-back-link auth-back-link--text mfa-link-button", text: "Scegli un altro metodo", onClick: onCancel }) : null);
}

function methodChoice({ methods, onTotp, onPasskey }) {
  const passkey = methods.includes("WEBAUTHN") && webauthnSupported(window);
  const options = [];
  if (passkey) options.push(h("button", { type: "button", className: "mfa-method", onClick: onPasskey }, h("span", { className: "mfa-method__icon", "aria-hidden": "true" }, icon("key-round")), h("span", {}, h("strong", { text: "Passkey (consigliata)" }), h("span", { text: "Impronta, volto, PIN del dispositivo o chiave di sicurezza." })), icon("chevron-right")));
  if (methods.includes("TOTP")) options.push(h("button", { type: "button", className: "mfa-method", onClick: onTotp }, h("span", { className: "mfa-method__icon", "aria-hidden": "true" }, icon("phone")), h("span", {}, h("strong", { text: "App di autenticazione" }), h("span", { text: "Codice di 6 cifre generato sul telefono." })), icon("chevron-right")));
  const note = methods.includes("WEBAUTHN") && !passkey && options.length ? h("p", { className: "mfa-note", text: "Le passkey non sono disponibili da questo browser o indirizzo: puoi usare l’app di autenticazione." }) : null;
  if (!options.length) options.push(alertBox("Nessun metodo configurabile da questo browser o indirizzo. Prova da un altro dispositivo o contatta l’amministratore del centro Salus.", "warning"));
  return h("div", { className: "mfa-methods", role: "group", "aria-label": "Metodi disponibili" }, ...options, note);
}

function afterVerification(navigate, store, session) {
  store.setSession(session);
  return navigate(consumeReturnPath() || landingPath(session), { replace: true });
}

function backToLogin(session, store, message, status) {
  store.clearAll();
  const alert = alertBox(message, "danger");
  presentError(status, h("div", { className: "mfa-terminal" }, alert, h("a", { className: "button button--secondary", href: `${contextBase(session)}/login`, "data-route": true, text: "Torna all’accesso" })));
}

// ----- challenge (CHALLENGE session) --------------------------------------------------------------------------------
export function mfaChallengePage({ session, api, store, navigate, logout }) {
  const methods = session.mfa_methods || [];
  const view = card("Verifica in due passaggi", "Conferma il tuo accesso", "Hai inserito la password. Per entrare conferma la tua identità con il secondo fattore.");
  const status = statusArea();
  const fail = (error, input) => {
    // C04.1 F34: PORTAL_ACCESS_UNAVAILABLE is terminal too (the server already closed the pending session)
    if (error?.status === 429 || ["SESSION_REVOKED", "SESSION_EXPIRED", "UNAUTHENTICATED", "PORTAL_ACCESS_UNAVAILABLE"].includes(error?.code)) {
      view.querySelectorAll("form, .mfa-passkey-action, .mfa-link-button, .auth-divider, .mfa-exit").forEach((node) => { node.hidden = true; });
      backToLogin(session, store, authErrorMessage(error, "mfa"), status);
      return;
    }
    showError(status, passkeyErrorMessage(error) || authErrorMessage(error, "mfa"), input);
  };
  const sections = [];
  if (methods.includes("WEBAUTHN") && webauthnSupported(window)) {
    const passkey = h("button", { type: "button", className: "button button--block auth-submit mfa-passkey-action" }, icon("key-round"), h("span", { text: "Usa la passkey" }));
    passkey.addEventListener("click", async () => {
      clearError(status); setBusy(passkey, true, "Conferma sul dispositivo…");
      try { const options = await api.webauthnAuthenticationOptions(); await afterVerification(navigate, store, await api.webauthnVerify(await usePasskey(options.public_key))); }
      catch (error) { fail(error); } finally { setBusy(passkey, false); }
    });
    sections.push(passkey);
  }
  const codeForm = (recovery) => {
    const code = codeField({ id: recovery ? "mfa-recovery" : "mfa-code", label: recovery ? "Codice di recupero" : "Codice dell’app di autenticazione", recovery });
    const submit = h("button", { type: "submit", className: `button button--block ${recovery ? "button--secondary" : "auth-submit"}` }, h("span", { text: recovery ? "Usa il codice di recupero" : "Verifica" }), icon("arrow-right"));
    const form = h("form", { className: "auth-form", novalidate: true }, code.field, submit);
    form.onsubmit = async (event) => {
      event.preventDefault(); clearError(status, code.input); if (validationSummary(form)) return;
      setBusy(submit, true, "Verifica in corso…");
      try { await afterVerification(navigate, store, await api.mfaVerify(recovery ? "RECOVERY_CODE" : "TOTP", recovery ? code.input.value.trim() : code.input.value.replace(/\s+/g, ""))); }
      catch (error) { fail(error, code.input); }
      finally { setBusy(submit, false); }
    };
    return { form, input: code.input };
  };
  let firstInput = null;
  if (methods.includes("TOTP")) {
    if (sections.length) sections.push(h("div", { className: "auth-divider", "aria-hidden": "true" }, h("span", { text: "oppure" })));
    const totp = codeForm(false); firstInput = totp.input; sections.push(totp.form);
  }
  if (methods.includes("RECOVERY_CODE")) {
    const recovery = codeForm(true); recovery.form.hidden = true;
    const toggle = h("button", { type: "button", className: "auth-back-link auth-back-link--text mfa-link-button", "aria-expanded": "false", text: "Non hai il dispositivo? Usa un codice di recupero" });
    toggle.addEventListener("click", () => { recovery.form.hidden = !recovery.form.hidden; toggle.setAttribute("aria-expanded", String(!recovery.form.hidden)); if (!recovery.form.hidden) recovery.input.focus(); });
    sections.push(toggle, recovery.form);
  }
  if (!sections.length) sections.push(alertBox("Nessun secondo fattore utilizzabile da questo browser. Contatta l’amministratore per il recupero assistito.", "warning"));
  view.append(status, ...sections,
    h("div", { className: "auth-assistance" }, icon("info"), h("p", { text: "Hai perso tutti i fattori e i codici? Contatta l’amministratore del centro Salus: dopo la verifica dell’identità potrà reimpostarli." })),
    h("button", { type: "button", className: "button button--secondary button--block mfa-exit", onClick: () => logout() }, icon("log-out"), h("span", { text: "Esci" })));
  if (firstInput) focusLater(firstInput);
  return { node: view, context: contextBase(session).slice(1), title: "Conferma il tuo accesso", variant: "mfa" };
}

// ----- first enrolment (ENROLLMENT session) ----------------------------------------------------------------------
export function mfaSetupPage({ session, api, store, navigate, logout, setLeaveGuard }) {
  const view = card("Verifica in due passaggi", "Proteggi il tuo account", "Il tuo ruolo richiede un secondo fattore oltre alla password. Configuralo ora: servono pochi minuti.");
  const body = h("div", { className: "mfa-body" });
  const exit = h("button", { type: "button", className: "button button--secondary button--block mfa-exit", onClick: () => logout() }, icon("log-out"), h("span", { text: "Esci" }));
  const finish = (result) => {
    // the server regenerated the session and CSRF tokens on completion (C02.1): the pending CSRF is already retired
    store.setSession(result.session);  // C02.1 first enrolment
    const proceed = () => afterVerification(navigate, store, result.session);
    if (result.recovery_codes?.length) {
      exit.hidden = true;  // the session is complete: leaving now would lose the codes shown once
      const panel = recoveryCodesPanel(result.recovery_codes, { onContinue: proceed, continueLabel: "Entra in Salus", setLeaveGuard });
      body.replaceChildren(panel); focusLater(panel);
    } else proceed();
  };
  const choose = ({ focus = false } = {}) => {
    body.replaceChildren(methodChoice({
      methods: session.mfa_methods || [],
      onTotp: () => body.replaceChildren(totpEnrollmentPanel({ api, onDone: finish, onCancel: () => choose({ focus: true }) })),
      onPasskey: () => { const panel = passkeyEnrollmentPanel({ api, onDone: finish, onCancel: () => choose({ focus: true }) }); body.replaceChildren(panel); focusLater(panel.querySelector("input")); },
    }));
    if (focus) focusLater(body.querySelector(".mfa-method, .alert"));
  };
  choose();
  view.append(body, exit);
  return { node: view, context: contextBase(session).slice(1), title: "Proteggi il tuo account", variant: "mfa" };
}

// ----- own account security (application session, every role) -----------------------------------------------------
export function accountSecurityPage({ api, store, logout, signal, setLeaveGuard }) {
  const node = h("main", { className: "page-main account-security", id: "main-content", tabindex: "-1" },
    h("header", { className: "account-security__head" }, h("h1", { text: "Sicurezza dell’account" }),
      h("p", { className: "page-intro", text: "Gestisci la password, le sessioni aperte, il secondo fattore di accesso e i codici di recupero del tuo account." })));
  const body = h("div", { className: "account-security__body" }, loadingState());
  const workspace = h("div", { className: "account-security__workspace" });
  const announcer = h("p", { className: "sr-only", role: "status" });
  // C04.1 F09: password and own sessions, shared by every role; the factor cards keep their own loading state
  const announce = (text) => { announcer.textContent = ""; requestAnimationFrame(() => { announcer.textContent = text; }); };
  node.append(announcer, passwordCard({ api, store, onReauthenticate: () => reauthenticate() }), sessionsCard({ api, signal, announce }), body, workspace);
  const focusFactors = () => focusLater(node.querySelector("#mfa-factors-title"));
  const reauthenticate = () => { rememberReturnPath("/app/account/security"); sessionNotice.remember("reauth"); logout(); };
  const failure = (error) => {
    if (error?.code === "REAUTHENTICATION_REQUIRED") {
      // announced once, as the description of the focused action (C021-A11Y-01: no live region nested in another)
      const message = alertBox(authErrorMessage(error, "mfa"), "warning"); message.id = "mfa-reauth-message"; message.removeAttribute("role");
      return h("div", { className: "mfa-reauth" }, message,
        h("button", { type: "button", className: "button", onClick: reauthenticate, "aria-describedby": message.id }, icon("log-out"), h("span", { text: "Accedi di nuovo" })));
    }
    return alertBox(passkeyErrorMessage(error) || authErrorMessage(error, "mfa"), "danger");
  };
  const showFailure = (error) => { const node = failure(error); workspace.replaceChildren(node); focusLater(node.querySelector("button") || node); };
  const showCodes = (codes) => { const panel = recoveryCodesPanel(codes, { onContinue: async () => { workspace.replaceChildren(); await load(); focusFactors(); }, continueLabel: "Fatto", setLeaveGuard }); workspace.replaceChildren(panel); focusLater(panel); };
  const enrolled = async (result) => {
    store.setSession(result.session);
    if (result.recovery_codes?.length) { showCodes(result.recovery_codes); return; }
    workspace.replaceChildren(); announcer.textContent = "Secondo fattore aggiunto."; await load(); focusFactors();
  };

  async function load() {
    body.replaceChildren(loadingState());
    let data;
    try { data = await api.listMfaFactors(); } catch (error) { if (!signal?.aborted) body.replaceChildren(serviceError(error, load)); return; }
    if (signal?.aborted) return;
    const active = data.factors || [];
    const lastProtected = data.required && active.length === 1;
    const summary = h("section", { className: "account-security__card" },
      h("div", { className: "account-security__status" }, h("span", { className: `mfa-state${active.length ? " mfa-state--on" : ""}`, "aria-hidden": "true" }, icon(active.length ? "shield-check" : "shield")),
        h("div", {}, h("h2", { text: active.length ? "Verifica in due passaggi attiva" : "Verifica in due passaggi non attiva" }),
          h("p", { text: data.required ? "Obbligatoria per il tuo ruolo: deve restare almeno un secondo fattore." : "Facoltativa per il tuo account: se la attivi verrà richiesta a ogni accesso." }))));
    const list = active.length
      ? h("ul", { className: "mfa-factor-list", "aria-label": "Secondi fattori attivi" }, ...active.map((factor) => {
        const remove = h("button", { type: "button", className: "button button--secondary", disabled: lastProtected || undefined, "aria-label": `Rimuovi ${factor.label || KIND_LABEL[factor.kind] || factor.kind}, aggiunto il ${formatDate(factor.activated_at || factor.created_at, { dateStyle: "medium", timeStyle: "short" })}` }, icon("trash"), h("span", { text: "Rimuovi" }));
        remove.addEventListener("click", () => confirmationDialog({
          title: "Rimuovere questo secondo fattore?", danger: true, confirmLabel: "Rimuovi",
          message: "Le altre sessioni aperte del tuo account verranno chiuse.",
          contextRows: [["Metodo", KIND_LABEL[factor.kind] || factor.kind],
            ...(factor.label && factor.label !== KIND_LABEL[factor.kind] ? [["Nome", factor.label]] : []),
            ["Aggiunto il", formatDate(factor.activated_at || factor.created_at, { dateStyle: "medium", timeStyle: "short" })]],
          errorMessage: (error) => authErrorMessage(error, "mfa"),
          onConfirm: async () => {
            try { await api.revokeMfaFactor(factor.public_id); } catch (error) { if (error?.code === "REAUTHENTICATION_REQUIRED") { showFailure(error); return; } throw error; }
            announcer.textContent = "Secondo fattore rimosso."; await load(); focusFactors();
          },
        }));
        return h("li", { className: "mfa-factor" }, h("span", { className: "mfa-method__icon", "aria-hidden": "true" }, icon(factor.kind === "WEBAUTHN" ? "key-round" : "phone")),
          h("div", { className: "mfa-factor__copy" }, h("strong", { text: factor.label || KIND_LABEL[factor.kind] }), h("span", { text: `${factor.label && factor.label !== KIND_LABEL[factor.kind] ? `${KIND_LABEL[factor.kind] || factor.kind} · ` : ""}Aggiunto il ${formatDate(factor.activated_at || factor.created_at)}` }),
            h("span", { text: factor.last_used_at ? `Ultimo utilizzo: ${formatDate(factor.last_used_at, { dateStyle: "medium", timeStyle: "short" })}` : "Non ancora utilizzato" })),
          remove);
      }))
      : emptyState("Nessun secondo fattore", "Aggiungi una passkey o un’app di autenticazione per proteggere l’accesso.");
    const passkeyPossible = data.webauthn_available && webauthnSupported(window);
    const addTotp = h("button", { type: "button", className: "button button--secondary" }, icon("plus"), h("span", { text: "Aggiungi app di autenticazione" }));
    addTotp.addEventListener("click", () => { workspace.replaceChildren(totpEnrollmentPanel({ api, onDone: enrolled, onCancel: () => { workspace.replaceChildren(); focusFactors(); }, renderError: failure })); });
    const actions = [addTotp];
    if (passkeyPossible) {
      const addPasskey = h("button", { type: "button", className: "button button--secondary" }, icon("key-round"), h("span", { text: "Aggiungi passkey" }));
      addPasskey.addEventListener("click", () => { const panel = passkeyEnrollmentPanel({ api, onDone: enrolled, onCancel: () => { workspace.replaceChildren(); focusFactors(); }, renderError: failure }); workspace.replaceChildren(panel); focusLater(panel.querySelector("input")); });
      actions.unshift(addPasskey);
    }
    const factors = h("section", { className: "account-security__card", "aria-labelledby": "mfa-factors-title" }, h("h2", { id: "mfa-factors-title", tabindex: "-1", text: "Secondi fattori" }), list,
      lastProtected ? h("p", { id: "mfa-last-note", className: "mfa-note", text: "È il tuo unico secondo fattore: aggiungine un altro prima di rimuoverlo." }) : null,
      data.webauthn_available && !passkeyPossible ? h("p", { className: "mfa-note", text: "Le passkey non sono disponibili da questo browser o indirizzo." }) : null,
      h("div", { className: "account-security__actions" }, ...actions));
    const regenerate = h("button", { type: "button", className: "button button--secondary", disabled: active.length ? undefined : true }, icon("rotate-ccw"), h("span", { text: "Genera nuovi codici" }));
    regenerate.addEventListener("click", () => confirmationDialog({
      title: "Generare nuovi codici di recupero?", confirmLabel: "Genera",
      message: "I codici attuali smetteranno di funzionare. I nuovi codici verranno mostrati una sola volta.",
      errorMessage: (error) => authErrorMessage(error, "mfa"),
      onConfirm: async () => { try { showCodes((await api.regenerateRecoveryCodes()).recovery_codes); } catch (error) { if (error?.code === "REAUTHENTICATION_REQUIRED") { showFailure(error); return; } throw error; } },
    }));
    const codes = h("section", { className: "account-security__card", "aria-labelledby": "mfa-codes-title" }, h("h2", { id: "mfa-codes-title", text: "Codici di recupero" }),
      h("p", { text: active.length ? `Codici ancora utilizzabili: ${data.recovery_codes_remaining}.` : "Disponibili dopo aver aggiunto un secondo fattore." }),
      h("div", { className: "account-security__actions" }, regenerate));
    body.replaceChildren(summary, factors, codes);
  }
  load();
  return node;
}

// ----- verified alternative login (public) ------------------------------------------------------------------------
export function verifiedLoginPage({ route, api, store, navigate }) {
  const context = Object.hasOwn(ACCOUNT_CONTEXT, route.params.context) ? route.params.context : "staff";
  const base = `/${context}`;
  const view = card("Accesso con verifica rafforzata", "Accedi con il secondo fattore", "Se l’accesso con la sola password è temporaneamente bloccato puoi entrare confermando anche il secondo fattore. La password da sola non basta.", "auth-card--action");
  const status = statusArea();
  const passkey = webauthnSupported(window);
  const email = h("input", { id: "verified-email", name: "email", type: "email", required: true, autocomplete: "username" });
  const password = h("input", { id: "verified-password", name: "password", type: "password", required: true, autocomplete: "current-password", minlength: "15", maxlength: "128" });
  const methods = [passkey ? ["WEBAUTHN", "Passkey"] : null, ["TOTP", "Codice dell’app"], ["RECOVERY_CODE", "Codice di recupero"]].filter(Boolean);
  const radios = methods.map(([value, label], index) => h("label", { className: "mfa-choice" }, h("input", { type: "radio", name: "method", value, checked: index === 0 || undefined }), h("span", { text: label })));
  const code = codeField({ id: "verified-code", label: "Codice" });
  const field = (id, label, input, iconName) => h("div", { className: "field auth-field" }, h("label", { for: id, text: label }), h("div", { className: "auth-control" }, icon(iconName, { className: "auth-control__leading" }), input));
  const submit = h("button", { type: "submit", className: "button button--block auth-submit" }, h("span", { text: "Verifica e accedi" }), icon("arrow-right"));
  const form = h("form", { className: "auth-form", novalidate: true }, field("verified-email", "E-mail", email, "mail"), field("verified-password", "Password", password, "lock"),
    h("fieldset", { className: "mfa-choices" }, h("legend", { text: "Secondo fattore" }), ...radios), code.field, submit);
  const selected = () => form.querySelector("input[name=method]:checked")?.value || "TOTP";
  const sync = () => {
    const method = selected();
    code.field.hidden = method === "WEBAUTHN"; code.input.required = method !== "WEBAUTHN";
    const recovery = method === "RECOVERY_CODE";
    code.field.querySelector("label").textContent = recovery ? "Codice di recupero" : "Codice dell’app di autenticazione";
    code.field.querySelector(".field__hint").textContent = recovery ? "Uno dei 10 codici di recupero salvati. Ogni codice vale una sola volta." : "Il codice di 6 cifre mostrato ora dall’app di autenticazione.";
    code.input.setAttribute("placeholder", recovery ? "XXXXX-XXXXX" : "123 456"); code.input.setAttribute("name", recovery ? "recovery_code" : "code");
    code.input.setAttribute("inputmode", recovery ? "text" : "numeric"); code.input.setAttribute("autocomplete", recovery ? "off" : "one-time-code");
    code.input.setAttribute("maxlength", recovery ? "13" : "7"); code.input.setAttribute("minlength", recovery ? "10" : "6");
    code.input.setAttribute("pattern", recovery ? "[A-Za-z0-9 \\-]{10,13}" : "[0-9 ]{6,7}");
  };
  form.addEventListener("change", (event) => { if (event.target.name === "method") sync(); });
  sync();
  form.onsubmit = async (event) => {
    event.preventDefault(); clearError(status, code.input); if (validationSummary(form)) return;
    setBusy(submit, true, "Verifica in corso…");
    const common = { email: email.value, password: password.value, account_context: ACCOUNT_CONTEXT[context] };
    try {
      let signedIn;
      if (selected() === "WEBAUTHN") {
        const options = await api.verifiedLoginOptions();
        signedIn = await api.verifiedLogin({ ...common, method: "WEBAUTHN", challenge_id: options.challenge_id, credential: await usePasskey(options.public_key) });
      } else {
        const method = selected();
        signedIn = await api.verifiedLogin({ ...common, method, code: method === "TOTP" ? code.input.value.replace(/\s+/g, "") : code.input.value.trim() });
      }
      store.setSession(signedIn);
      navigate(consumeReturnPath() || landingPath(signedIn), { replace: true });
    } catch (error) { showError(status, passkeyErrorMessage(error) || authErrorMessage(error, "verified")); }
    finally { setBusy(submit, false); }
  };
  view.append(status, form, h("a", { className: "auth-back-link auth-back-link--text", href: `${base}/login`, "data-route": true, text: "Torna all’accesso" }),
    h("div", { className: "auth-assistance" }, icon("shield-check"), h("p", { text: "Se non hai configurato un secondo fattore, attendi la fine del blocco (15 minuti) oppure usa il recupero password." })));
  return { node: view, context, title: "Accedi con il secondo fattore", variant: "mfa" };
}
