export function createSessionStore() {
  let session = null;
  const listeners = new Set();

  const notify = () => listeners.forEach((listener) => listener(snapshot()));
  const snapshot = () => ({
    session: session ? structuredClone(session) : null,
  });

  return {
    snapshot,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    setSession(value) {
      session = value ? structuredClone(value) : null;
      notify();
    },
    clearAll() {
      session = null;
      notify();
    },
    csrfToken() {
      return session?.csrf_token ?? null;
    },
    hasCapability(code) {
      return Array.isArray(session?.capabilities) && session.capabilities.includes(code);
    },
  };
}
