export function consentLabel(row) {
  const decision = row.decision === "GRANTED" ? "Concesso" : "Revocato";
  return `${decision} · ${row.purpose_code} · informativa ${row.notice_version}`;
}

export function accessLabel(row, locale = "it-IT") {
  const when = new Date(row.occurred_at).toLocaleString(locale);
  return `${when} · ${row.event_code} · ${row.actor_role ?? "Ruolo non disponibile"}`;
}

function renderRows(target, rows, formatter, emptyMessage) {
  target.replaceChildren(...rows.map((row) => {
    const item = document.createElement("article");
    item.textContent = formatter(row);
    return item;
  }));
  if (!rows.length) target.textContent = emptyMessage;
}

export function mountPrivacy({ api, store, root, message }) {
  const notice = root.querySelector("[data-privacy-notice]");
  const results = root.querySelector("[data-privacy-results]");

  async function loadNotice() {
    const row = await api.getCurrentPrivacyNotice();
    notice.replaceChildren();
    if (!row) {
      notice.textContent = "Nessuna informativa pubblicata.";
      return;
    }
    const heading = document.createElement("h3");
    heading.textContent = `${row.title} (${row.version_code})`;
    const body = document.createElement("p");
    body.textContent = row.body;
    notice.append(heading, body);
  }

  root.querySelector("[data-privacy-consents]").onclick = () => {
    api.listOwnConsents().then(({ payload }) => {
      renderRows(results, payload.items, consentLabel, "Nessun consenso registrato.");
    }).catch((error) => message(error.message));
  };
  root.querySelector("[data-privacy-access]").onclick = () => {
    api.listOwnAccessLog().then(({ payload }) => {
      renderRows(results, payload.items, accessLabel, "Nessun accesso registrato.");
    }).catch((error) => message(error.message));
  };
  store.subscribe(({ session }) => {
    root.hidden = !session || !store.hasCapability("privacy.read.own");
    results.replaceChildren();
    if (!root.hidden) loadNotice().catch((error) => message(error.message));
  });
}
