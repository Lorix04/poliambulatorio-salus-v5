import test from "node:test";
import assert from "node:assert/strict";
import { createAuditNotificationsController } from "../frontend/v2/js/audit-notifications.mjs";

test("audit controller forwards deterministic filters and required export reason", async () => {
  const calls = [];
  const api = {
    listAuditEvents: async (values) => calls.push(["list", values]),
    exportAuditEvents: async (body) => calls.push(["export", body]),
  };
  const controller = createAuditNotificationsController({ api });
  await controller.listAudit({ event_code: "LOGIN_FAILED", page: 2 });
  await controller.exportAudit({ outcome: "DENIED" }, "SECURITY_REVIEW");
  assert.deepEqual(calls, [
    ["list", { event_code: "LOGIN_FAILED", page: 2 }],
    ["export", { outcome: "DENIED", reason_code: "SECURITY_REVIEW" }],
  ]);
});

test("notification read uses resource-bound optimistic ETag", async () => {
  const calls = [];
  const controller = createAuditNotificationsController({
    api: {
      markNotificationRead: async (...values) => calls.push(values),
      listNotifications: async (values) => values,
    },
  });
  await controller.markRead({ public_id: "00000000-0000-4000-8000-000000000123", version: 4 });
  assert.deepEqual(calls[0], [
    "00000000-0000-4000-8000-000000000123",
    '"notification:00000000-0000-4000-8000-000000000123:4"',
  ]);
  assert.deepEqual(await controller.listNotifications("UNREAD"), { state: "UNREAD" });
});
