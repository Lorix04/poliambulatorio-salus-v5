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
    saved: () => { saved = readValue(); },
    async run(command) {
      if (pending) return false;
      pending = true;
      try { await command(); return true; }
      finally { pending = false; }
    },
  };
}
