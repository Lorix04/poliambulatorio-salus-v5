// Route-local only: no clinical text is persisted outside the editor.
export function reportEditState(readValue, setLeaveGuard = () => {}) {
  let saved = readValue();
  let pending = false;
  const dirty = () => readValue() !== saved;
  setLeaveGuard(() => dirty() || pending);
  return {
    dirty,
    busy: () => pending,
    canFinalize: () => !pending && !dirty(),
    // R01-A: the caller passes the value it SENT; without an argument the current value is confirmed (fields locked).
    saved: (sent = readValue()) => { saved = sent; },
    async run(command) {
      if (pending) return false;
      pending = true;
      try { await command(); return true; }
      finally { pending = false; }
    },
  };
}

/** R01-A (DR-DRAFT-WINDOW): what the editor of a report draft knows, kept apart so that one is never taken for another:
 * the content confirmed by the server with its version and ETag, the snapshot of the request in flight, and the current
 * text (always passed in by the caller, never stored here). Memory only.
 * Phases: idle; saving; finalizing; uncertain (a request whose outcome is unknown: nothing is sent until it is verified);
 * conflict (the saved version is not the one this editor started from); locked (no longer an editable draft).
 * The ETag changes only with a version the server confirmed: the answer to our own write, or a version read back and
 * recognised as ours (reconcile), or the saved version shown to the user and accepted (adopt). */
export function createDraftSession({ body, version, etag }) {
  let confirmed = { body, version, etag };
  let phase = "idle";
  let request = null;
  let sequence = 0;
  const open = (next, sent) => { if (request !== sent) return false; phase = next; if (next === "idle" || next === "conflict") request = null; return true; };
  return {
    phase: () => phase,
    pendingKind: () => request?.kind ?? null,
    version: () => confirmed.version,
    dirty: (current) => current !== confirmed.body,
    editedSinceSent: (current) => Boolean(request) && current !== request.snapshot,
    canSave: () => phase === "idle",
    // An empty report is refused by the server (409): it is not offered.
    canFinalize: (current) => phase === "idle" && current === confirmed.body && current.trim() !== "",
    /** Starts a write with an immutable snapshot, or returns null when it is not allowed now. */
    begin(kind, current) {
      if (kind === "finalize" ? !this.canFinalize(current) : !this.canSave()) return null;
      request = Object.freeze({ id: ++sequence, kind, snapshot: current, etag: confirmed.etag });
      phase = kind === "finalize" ? "finalizing" : "saving";
      return request;
    },
    /** The server confirmed `sent`: the confirmed body is the snapshot, never the text typed meanwhile. */
    confirm(sent, { version: next, etag: tag }) {
      if (request !== sent) return false;
      confirmed = { body: sent.snapshot, version: next, etag: tag }; request = null; phase = "idle";
      return true;
    },
    refuse: (sent) => open("idle", sent),
    uncertain: (sent) => open("uncertain", sent),
    conflict: (sent) => open("conflict", sent),
    lock: () => { phase = "locked"; request = null; },
    /** Explicit verification after an uncertain outcome or a conflict. */
    reconcile(server) {
      if (!(server.version >= confirmed.version)) return "stale";
      const next = server.version === confirmed.version + 1 && phase === "uncertain" && server.body === request?.snapshot;
      if (server.status !== "DRAFT") {
        const finalized = next && request.kind === "finalize" && server.status === "FINAL";
        this.lock();
        return finalized ? "finalized" : "closed";
      }
      if (server.version === confirmed.version) { phase = "idle"; request = null; return "unchanged"; }
      if (next && request.kind === "save") { confirmed = { body: server.body, version: server.version, etag: server.etag }; phase = "idle"; request = null; return "saved"; }
      phase = "conflict"; request = null;
      return "changed";
    },
    /** Background re-read after a save: it may reveal a conflict, it never replaces the confirmed content or the ETag. */
    observe(server) {
      if (phase !== "idle" || !(server.version >= confirmed.version)) return "ignored";
      if (server.status !== "DRAFT") { this.lock(); return "closed"; }
      if (server.version === confirmed.version) return "current";
      phase = "conflict";
      return "changed";
    },
    /** The user saw the saved version and chose how to go on from it. */
    adopt(server) { confirmed = { body: server.body, version: server.version, etag: server.etag }; phase = "idle"; request = null; },
  };
}

/** The visible state of the editor, in words. `saved` is true once this page has had a save confirmed. */
export function draftStatusText({ phase, kind = null, dirty = false, editedSinceSent = false, saved = false, blank = false }) {
  if (phase === "saving") return `Salvataggio in corso…${editedSinceSent ? " Le modifiche successive all’invio andranno salvate a parte." : ""}`;
  if (phase === "finalizing") return "Finalizzazione in corso: il testo non è modificabile.";
  if (phase === "uncertain") return `${kind === "finalize" ? "Esito della finalizzazione" : "Esito del salvataggio"} da verificare.`;
  if (phase === "conflict") return "Versione salvata diversa da quella di partenza: il tuo testo non è salvato.";
  if (phase === "locked") return dirty ? "Bozza non più modificabile: il testo nell’editor non può più essere salvato." : "Bozza non più modificabile.";
  if (!dirty && blank) return "Il testo salvato è vuoto: scrivi il referto e salva la bozza prima di finalizzare.";
  if (!dirty) return saved ? "Bozza salvata. Nessuna modifica da salvare." : "Nessuna modifica da salvare.";
  return saved ? "Bozza salvata. Le modifiche successive non sono ancora salvate." : "Modifiche non salvate. Salva la bozza prima di finalizzare.";
}
