import { ApiError } from "./api-client.mjs";

export function createIdentityController({ api, store }) {
  return {
    async restore() {
      try {
        store.setSession(await api.restore());
        return true;
      } catch (error) {
        store.clearAll();
        if (error instanceof ApiError && error.status === 401) return false;
        throw error;
      }
    },
    async login(email, password, accountContext) {
      const session = await api.login({
        email,
        password,
        account_context: accountContext,
      });
      store.setSession(session);
      return session;
    },
    async logout() {
      try {
        await api.logout();
      } finally {
        store.clearAll();
      }
    },
    activate: (token, password) => api.activate(token, password),
    recover: (email) => api.recover(email),
    resetPassword: (token, password) => api.resetPassword(token, password),
  };
}
