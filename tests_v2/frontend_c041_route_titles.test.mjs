// C04.1 F48 (+F55b, F74): the browser tab title is a static, data-free label per canonical route; the visible h1 and the
// route announcement stay separate. A page whose only heading is a service error still gets an h1 and an announcement.
import assert from "node:assert/strict";
import test from "node:test";
import { ROUTES, followLateHeading } from "../frontend/v2/js/router.mjs";
import { ROUTE_TITLES, routeTitle } from "../frontend/v2/js/route-titles.mjs";

const AUTHENTICATED = ROUTES.filter(([, , role]) => !["public", "MFA"].includes(role));

test("every authenticated route has a static tab title", () => {
  const missing = AUTHENTICATED.filter(([, name]) => !ROUTE_TITLES[name]).map(([pattern]) => pattern);
  assert.deepEqual(missing, []);
  for (const [pattern, name, role] of AUTHENTICATED) {
    assert.equal(routeTitle({ name, role, pattern }), ROUTE_TITLES[name], pattern);
  }
});

test("the approved Patient titles", () => {
  const byName = (name) => routeTitle({ name, role: "PATIENT" });
  assert.equal(byName("patient-home"), "Home");
  assert.equal(byName("patient-book"), "Prenota una visita");
  assert.equal(byName("patient-appointments"), "Appuntamenti");
  assert.equal(byName("patient-appointment"), "Dettaglio appuntamento");
  assert.equal(byName("patient-reports"), "Referti");
  assert.equal(byName("patient-report"), "Dettaglio referto");
  assert.equal(byName("patient-privacy"), "Privacy");
  assert.equal(byName("account-security"), "Sicurezza account");
});

test("titles carry no person, service or clinical detail and never fall back to a bare «Salus»", () => {
  for (const title of Object.values(ROUTE_TITLES)) {
    assert.match(title, /^[A-ZÀ-Ü][\p{L} ]+$/u, title);
    assert.doesNotMatch(title, /cardiolog|dermatolog|visita specialistica|Buongiorno|Buonasera|Ciao/i, title);
  }
  assert.equal(routeTitle({ name: "unknown-route", role: "DOCTOR" }), "Area riservata");
  assert.equal(routeTitle(null), "Area riservata");
});

function fakeDom() {
  const made = [];
  const node = (tag, text = "", className = "") => ({ tagName: tag.toUpperCase(), textContent: text, className,
    replaceWith(other) { this.replaced = other; state.errorHeading = null; state.h1 = other; } });
  const state = { h1: null, errorHeading: null };
  const root = { querySelector: (selector) => selector === "h1" ? state.h1
    : selector === ".service-error h2" ? state.errorHeading : null };
  const document = { createElement: (tag) => { const n = node(tag); made.push(n); return n; } };
  return { state, root, document, node, made };
}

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

test("F55b/F74: a service error without a page heading becomes the page h1 and is announced once", () => {
  const { Observer, instances } = fakeObserver();
  const dom = fakeDom();
  const heard = [];
  const waiting = followLateHeading({ root: dom.root, signal: new AbortController().signal, Observer, onHeading: (text) => heard.push(text), document: dom.document });
  assert.equal(waiting, true);
  dom.state.errorHeading = dom.node("h2", "Il servizio è temporaneamente non disponibile.");
  instances[0].fire();
  assert.equal(dom.state.h1.tagName, "H1");
  assert.equal(dom.state.h1.textContent, "Il servizio è temporaneamente non disponibile.");
  assert.deepEqual(heard, ["Il servizio è temporaneamente non disponibile."]);
  assert.equal(instances[0].connected, false);
});
