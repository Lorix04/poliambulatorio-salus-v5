// C11 P1/P2/P3 (REGOLE_DESIGN 4.8): the bottom sheet. Below 48rem it rises from the bottom and darkens the page; it closes
// by touching the dark area, with Esc or with «Chiudi». From 48rem it is a centred dialog (CSS). It is a modal <dialog>
// mounted through mountDialog: focus trap, Esc held while a command runs, focus back to the opener on close.
import { h, mountDialog } from "./components.mjs";
import { icon } from "./icons.mjs";

/**
 * Opens a sheet. `title` is the visible heading (focused on open). `head` returns the elements of the top row
 * (left: back link; right: step text). Returns { dialog, body, setTitle, setHead, close }.
 */
export function bottomSheet({ id, className = "", trigger = document.activeElement, onClose = () => {} }) {
  const title = h("h2", { className: "bottom-sheet__title", id: `${id}-title`, tabindex: "-1" });
  const back = h("div", { className: "bottom-sheet__back" });
  const step = h("span", { className: "bottom-sheet__step" });
  const close = h("button", { className: "bottom-sheet__close", type: "button", "aria-label": "Chiudi" }, icon("x"));
  const body = h("div", { className: "bottom-sheet__body" });
  const dialog = h("dialog", { className: `bottom-sheet ${className}`.trim(), id, "aria-labelledby": title.id },
    h("div", { className: "bottom-sheet__panel" },
      h("span", { className: "bottom-sheet__handle", "aria-hidden": "true" }),
      h("div", { className: "bottom-sheet__head" }, back, h("div", { className: "bottom-sheet__head-end" }, step, close)),
      title, body));
  const running = () => Boolean(dialog.querySelector('button[aria-busy="true"]'));
  close.addEventListener("click", () => { if (!running()) dialog.close(); });
  // A click on the ::backdrop reaches the <dialog> itself (the panel fills the visible box).
  dialog.addEventListener("click", (event) => { if (event.target === dialog && !running()) dialog.close(); });
  dialog.addEventListener("close", () => onClose(), { once: true });
  mountDialog(dialog, trigger);
  const api = {
    dialog, body,
    setTitle(text) { title.textContent = text; },
    setHead({ backLabel = "", onBack = null, stepText = "" } = {}) {
      back.replaceChildren(backLabel ? h("button", { className: "bottom-sheet__back-button", type: "button", onClick: onBack }, icon("arrow-left"), h("span", { text: backLabel })) : "");
      step.textContent = stepText;
    },
    focusTitle() { title.focus(); },
    close() { if (dialog.open) dialog.close(); },
  };
  return api;
}
