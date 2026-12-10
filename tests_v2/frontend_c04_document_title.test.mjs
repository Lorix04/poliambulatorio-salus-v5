// C04-F12: pages that render their h1 after loading data (Patient booking, appointment detail, ...) left the tab titled
// "Salus · Salus", because app.mjs reads the h1 only at mount. The shell now follows the first late h1.
// C04.1 F48: the late h1 is only announced; the tab title is the static route title (route-titles.mjs).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { followLateHeading } from "../frontend/v2/js/router.mjs";

function fakeObserver() {
  const instances = [];
  class Observer {
    constructor(callback) { this.callback = callback; this.connected = false; instances.push(this); }
    observe() { this.connected = true; }
    disconnect() { this.connected = false; }
    fire() { if (this.connected) this.callback([]); }
  }
  return { Observer, instances };
}

const rootWith = () => { const state = { h1: null }; return { state, querySelector: (selector) => (selector === "h1" ? state.h1 : null) }; };

test("the first h1 rendered after mount titles the tab, then the watch stops", () => {
  const { Observer, instances } = fakeObserver();
  const root = rootWith();
  const titles = [];
  followLateHeading({ root, signal: new AbortController().signal, Observer, onHeading: (text) => titles.push(text) });
  instances[0].fire();                                   // a mutation without h1 changes nothing
  assert.deepEqual(titles, []);
  root.state.h1 = { textContent: "Visita cardiologica" };
  instances[0].fire();
  assert.deepEqual(titles, ["Visita cardiologica"]);
  assert.equal(instances[0].connected, false);
  root.state.h1 = { textContent: "Altro" };
  instances[0].fire();
  assert.deepEqual(titles, ["Visita cardiologica"]);
});

test("leaving the route stops the watch; no observer when the h1 is already there", () => {
  const { Observer, instances } = fakeObserver();
  const root = rootWith();
  const controller = new AbortController();
  const titles = [];
  followLateHeading({ root, signal: controller.signal, Observer, onHeading: (text) => titles.push(text) });
  controller.abort();
  root.state.h1 = { textContent: "Pagina precedente" };
  instances[0].fire();
  assert.deepEqual(titles, []);
  assert.equal(instances[0].connected, false);
  const ready = rootWith(); ready.state.h1 = { textContent: "Home" };
  followLateHeading({ root: ready, signal: new AbortController().signal, Observer, onHeading: (text) => titles.push(text) });
  assert.equal(instances.length, 1);
});

test("review R5a: followLateHeading says whether it is waiting, so the shell announces the route once", () => {
  const { Observer } = fakeObserver();
  assert.equal(followLateHeading({ root: rootWith(), signal: new AbortController().signal, Observer, onHeading: () => {} }), true);
  const ready = rootWith(); ready.state.h1 = { textContent: "Home" };
  assert.equal(followLateHeading({ root: ready, signal: new AbortController().signal, Observer, onHeading: () => {} }), false);
  const app = fs.readFileSync(new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8");
  assert.match(app, /waitingHeading = followLateHeading\(/);
  assert.match(app, /if \(!waitingHeading\) announceRoute\(/);
});

test("C04.1 F48: the app shell titles the tab statically and lets the late heading only announce the route", () => {
  const app = fs.readFileSync(new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8");
  assert.match(app, /document\.title = `\$\{routeTitle\(route\)\} · Salus`/);
  assert.match(app, /followLateHeading\(\{ root, signal, onHeading: announceRoute \}\)/);
  assert.doesNotMatch(app, /querySelector\("h1"\)\?\.textContent \|\| "Salus"\} · Salus/);
  // the booking page never titles itself
  const booking = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
  assert.equal(booking.includes('document.title = "Prenota una visita · Salus"'), false);
});
