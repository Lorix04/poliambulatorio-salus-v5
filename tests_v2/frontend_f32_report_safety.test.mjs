import assert from 'node:assert/strict';
import test from 'node:test';
import { reportEditState } from '../frontend/v2/js/report-edit-state.mjs';
import { createRouter } from '../frontend/v2/js/router.mjs';

test('report dirty state blocks finalization, clears only on successful save and returns after editing', async () => {
  let text = 'persisted', guard;
  const state = reportEditState(() => text, (check) => { guard = check; });
  assert.equal(state.canFinalize(), true);
  text = 'unsaved'; assert.equal(state.canFinalize(), false); assert.equal(guard(), true);
  await assert.rejects(state.run(async () => { throw new Error('412'); }));
  assert.equal(state.dirty(), true); assert.equal(text, 'unsaved');
  await state.run(async () => state.saved());
  assert.equal(state.canFinalize(), true);
  text = 'edited again'; assert.equal(state.dirty(), true);
});

test('pending mutation prevents duplicate commands and remains a leave guard', async () => {
  let guard, finish, calls = 0;
  const state = reportEditState(() => 'same', (check) => { guard = check; });
  const pending = state.run(() => { calls++; return new Promise((resolve) => { finish = resolve; }); });
  assert.equal(state.canFinalize(), false); assert.equal(guard(), true);
  assert.equal(await state.run(() => { calls++; }), false);
  finish(); await pending;
  assert.equal(calls, 1); assert.equal(state.canFinalize(), true);
});

test('amendment body and reason both participate in unsaved state', async () => {
  let body = 'final', reason = '';
  const state = reportEditState(() => JSON.stringify([body, reason]));
  reason = 'CORRECTION'; assert.equal(state.dirty(), true);
  await assert.rejects(state.run(async () => { throw new Error('stale version'); }));
  assert.equal(state.dirty(), true);
  body = 'corrected'; await state.run(async () => state.saved());
  assert.equal(state.dirty(), false);
});

test('router warns on dirty navigation and back, restores history, but expiry forces clearance', async () => {
  const handlers = new Map(), routes = [], moves = [];
  let accept = false, prompts = 0;
  const windowRef = { location: { pathname: '/app/doctor/today', origin: 'https://salus.test' },
    confirm: () => { prompts++; return accept; },
    addEventListener: (name, handler) => handlers.set(name, handler), removeEventListener: (name) => handlers.delete(name),
    document: { addEventListener() {}, removeEventListener() {} },
    history: { state: {}, replaceState(state, _, path) { this.state = state; windowRef.location.pathname = path; },
      pushState(state, _, path) { this.replaceState(state, _, path); }, go: (delta) => moves.push(delta) } };
  const router = createRouter({ windowRef, onRoute: (_, context) => routes.push(context) });
  await router.start(); await router.navigate('/app/doctor/reports/report');
  routes.at(-1).setLeaveGuard(() => true);
  assert.equal(router.navigate('/app/doctor/today'), false);
  assert.equal(routes.at(-1).signal.aborted, false);
  let prevented = false; handlers.get('beforeunload')({ preventDefault: () => { prevented = true; } }); assert.equal(prevented, true);
  windowRef.location.pathname = '/app/doctor/today';
  handlers.get('popstate')({ state: { salusIndex: 0 } }); assert.deepEqual(moves, [1]);
  windowRef.location.pathname = '/app/doctor/reports/report';
  handlers.get('popstate')({ state: { salusIndex: 1 } });
  assert.equal(routes.length, 2);
  const previous = routes.at(-1);
  await router.navigate('/staff/login', { replace: true, force: true });
  assert.equal(previous.signal.aborted, true); assert.equal(prompts, 2);
  router.destroy(); assert.equal(handlers.size, 0);
});
