"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  creaCelleMedico,
  creaCellePaziente,
  eseguiInvioForm,
  inviaForm,
  statoNavigazionePerRuolo,
} = require("../frontend/js/app.js");

function creaElemento({ html = "Salva", disabled = false } = {}) {
  const attributi = new Map();
  return {
    innerHTML: html,
    disabled,
    focusCount: 0,
    getAttribute(nome) {
      return attributi.has(nome) ? attributi.get(nome) : null;
    },
    setAttribute(nome, valore) {
      attributi.set(nome, String(valore));
    },
    removeAttribute(nome) {
      attributi.delete(nome);
    },
    focus() {
      this.focusCount += 1;
    },
  };
}

function creaForm(pulsante, { campi = {}, nonValido = null } = {}) {
  const attributi = new Map();
  return {
    valori: { nome: "Valore preservato" },
    validita: true,
    reportCount: 0,
    getAttribute(nome) {
      return attributi.has(nome) ? attributi.get(nome) : null;
    },
    setAttribute(nome, valore) {
      attributi.set(nome, String(valore));
    },
    removeAttribute(nome) {
      attributi.delete(nome);
    },
    querySelector(selettore) {
      if (selettore === 'button[type="submit"]') return pulsante;
      if (selettore === ":invalid") return nonValido;
      return null;
    },
    checkValidity() {
      return this.validita;
    },
    reportValidity() {
      this.reportCount += 1;
    },
    elements: {
      namedItem(nome) {
        return campi[nome] || null;
      },
    },
  };
}

function creaDifferita() {
  let resolve;
  let reject;
  const promise = new Promise((ok, ko) => {
    resolve = ok;
    reject = ko;
  });
  return { promise, resolve, reject };
}

function opzioniBase(form, pulsante, azione) {
  return {
    form,
    pulsante,
    testoCaricamento: "Salvataggio…",
    azione,
    alErrore: () => {},
  };
}

const medico = {
  id: 7,
  nome: "Elena",
  cognome: "Bianchi",
  email: "elena.bianchi@example.test",
  numero_albo: "ALBO-12345",
  attivo: true,
};

test("il medico attivo espone Modifica e Disattiva", () => {
  const html = creaCelleMedico(medico, { nome: "Cardiologia" });
  assert.match(html, /data-azione="modifica"/);
  assert.match(html, /data-azione="disattiva"/);
  assert.match(html, /aria-label="Disattiva Bianchi Elena"/);
});

test("il medico inattivo espone Modifica ma non Disattiva", () => {
  const html = creaCelleMedico({ ...medico, attivo: false }, { nome: "Cardiologia" });
  assert.match(html, /data-azione="modifica"/);
  assert.doesNotMatch(html, /data-azione="disattiva"/);
});

test("l'invio disabilita immediatamente il submit", async () => {
  const pulsante = creaElemento();
  const form = creaForm(pulsante);
  const differita = creaDifferita();
  const invio = eseguiInvioForm(opzioniBase(form, pulsante, () => differita.promise));
  assert.equal(pulsante.disabled, true);
  differita.resolve();
  await invio;
});

test("un secondo invio concorrente viene ignorato", async () => {
  const pulsante = creaElemento();
  const form = creaForm(pulsante);
  const differita = creaDifferita();
  let chiamate = 0;
  const opzioni = opzioniBase(form, pulsante, () => {
    chiamate += 1;
    return differita.promise;
  });
  const primo = eseguiInvioForm(opzioni);
  const secondo = await eseguiInvioForm(opzioni);
  assert.equal(secondo.stato, "ignorato");
  assert.equal(chiamate, 1);
  differita.resolve();
  await primo;
});

test("form e submit dichiarano aria-busy durante l'invio", async () => {
  const pulsante = creaElemento();
  const form = creaForm(pulsante);
  const differita = creaDifferita();
  const invio = eseguiInvioForm(opzioniBase(form, pulsante, () => differita.promise));
  assert.equal(pulsante.getAttribute("aria-busy"), "true");
  assert.equal(form.getAttribute("aria-busy"), "true");
  differita.resolve();
  await invio;
});

test("lo stato di attesa mostra spinner e messaggio leggibile", async () => {
  const pulsante = creaElemento();
  const form = creaForm(pulsante);
  const differita = creaDifferita();
  const invio = eseguiInvioForm(opzioniBase(form, pulsante, () => differita.promise));
  assert.match(pulsante.innerHTML, /spinner-border/);
  assert.match(pulsante.innerHTML, /Salvataggio…/);
  differita.resolve();
  await invio;
});

test("dopo un errore submit e aria-busy vengono ripristinati", async () => {
  const pulsante = creaElemento();
  const form = creaForm(pulsante);
  const risultato = await eseguiInvioForm(opzioniBase(form, pulsante, async () => {
    throw new Error("Errore simulato");
  }));
  assert.equal(risultato.stato, "errore");
  assert.equal(pulsante.disabled, false);
  assert.equal(pulsante.getAttribute("aria-busy"), null);
  assert.equal(form.getAttribute("aria-busy"), null);
});

test("un errore conserva form e valori e non esegue la chiusura di successo", async () => {
  const pulsante = creaElemento();
  const campo = creaElemento();
  const form = creaForm(pulsante, { campi: { email: campo } });
  let aperto = true;
  const errore = new Error("email: indirizzo non valido");
  const risultato = await eseguiInvioForm({
    ...opzioniBase(form, pulsante, async () => { throw errore; }),
    alSuccesso: () => { aperto = false; },
  });
  assert.equal(risultato.stato, "errore");
  assert.equal(aperto, true);
  assert.deepEqual(form.valori, { nome: "Valore preservato" });
  assert.equal(campo.focusCount, 1);
});

test("il callback di successo può chiudere il form soltanto dopo l'azione", async () => {
  const pulsante = creaElemento();
  const form = creaForm(pulsante);
  let aperto = true;
  const risultato = await eseguiInvioForm({
    ...opzioniBase(form, pulsante, async () => "ok"),
    alSuccesso: () => { aperto = false; },
  });
  assert.equal(risultato.stato, "successo");
  assert.equal(aperto, false);
});

test("il testo originale del submit viene ripristinato esattamente", async () => {
  const originale = '<i class="bi bi-check"></i>Salva';
  const pulsante = creaElemento({ html: originale });
  const form = creaForm(pulsante);
  await eseguiInvioForm(opzioniBase(form, pulsante, async () => null));
  assert.equal(pulsante.innerHTML, originale);
});

test("la validazione nativa impedisce l'azione e segnala il form", async () => {
  const pulsante = creaElemento();
  const form = creaForm(pulsante);
  form.validita = false;
  let chiamate = 0;
  const risultato = await inviaForm(
    { preventDefault() {}, currentTarget: form },
    { testoCaricamento: "Invio…", azione: () => { chiamate += 1; } }
  );
  assert.equal(risultato.stato, "non_valido");
  assert.equal(chiamate, 0);
  assert.equal(form.reportCount, 1);
});

test("la navigazione per ruolo resta invariata", () => {
  assert.equal(statoNavigazionePerRuolo("paziente", "visite").length, 3);
  assert.equal(statoNavigazionePerRuolo("medico", "visite").length, 5);
});

test("le card Paziente conservano dati e azioni semantiche", () => {
  const html = creaCellePaziente({
    id: 12,
    nome: "Francesco",
    cognome: "Bianco",
    email: "francesco@example.test",
    codice_fiscale: "BNCFNC80A01H501Z",
    data_nascita: "1980-01-01",
    telefono: null,
    consenso_privacy: true,
  });
  assert.match(html, /data-label="Paziente"/);
  assert.match(html, /data-azione="modifica"/);
  assert.match(html, /data-azione="elimina"/);
});
