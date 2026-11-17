"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  collegaMediaQueryUnaVolta,
  collegaNavigazioneUnaVolta,
  creaGestoreCambioContesto,
  impostaStatoEspanso,
  nomeCompattoSoggetto,
  spostaElementoDopo,
  spostaElementoInContenitore,
  statoNavigazionePerRuolo,
  vociNavigazionePerRuolo,
} = require("../frontend/js/app.js");

test("il Paziente vede Home, Visite e Referti", () => {
  assert.deepEqual(
    vociNavigazionePerRuolo("paziente").map((voce) => voce.etichetta),
    ["Home", "Visite", "Referti"]
  );
});

test("il Medico vede le cinque destinazioni previste", () => {
  assert.deepEqual(
    vociNavigazionePerRuolo("medico").map((voce) => voce.etichetta),
    ["Home", "Pazienti", "Medici", "Visite", "Referti"]
  );
});

test("la sezione attiva espone aria-current soltanto sulla voce corretta", () => {
  const stato = statoNavigazionePerRuolo("medico", "visite");
  assert.equal(stato.filter((voce) => voce.attiva).length, 1);
  assert.equal(stato.find((voce) => voce.attiva).sezione, "visite");
  assert.equal(stato.find((voce) => voce.attiva).ariaCurrent, "page");
  assert.ok(stato.filter((voce) => !voce.attiva).every((voce) => voce.ariaCurrent === null));
});

test("il cambio ruolo aggiorna immediatamente il modello della bottom navigation", () => {
  const paziente = statoNavigazionePerRuolo("paziente", "dashboard");
  const medico = statoNavigazionePerRuolo("medico", "dashboard");
  assert.equal(paziente.length, 3);
  assert.equal(medico.length, 5);
  assert.deepEqual(medico.slice(1, 3).map((voce) => voce.sezione), ["pazienti", "medici"]);
});

test("una sezione non valida torna a Home/Dashboard", () => {
  const stato = statoNavigazionePerRuolo("paziente", "medici");
  assert.equal(stato.find((voce) => voce.attiva).sezione, "dashboard");
});

test("listener di navigazione e breakpoint non vengono duplicati", () => {
  const creaElemento = (sezione) => ({
    dataset: { sezione },
    listener: [],
    addEventListener(tipo, callback) { this.listener.push([tipo, callback]); },
  });
  const elementi = [creaElemento("dashboard"), creaElemento("visite")];
  assert.equal(collegaNavigazioneUnaVolta(elementi, () => {}), 2);
  assert.equal(collegaNavigazioneUnaVolta(elementi, () => {}), 0);
  assert.ok(elementi.every((elemento) => elemento.listener.length === 1));

  const mediaQuery = {
    listener: [],
    addEventListener(tipo, callback) { this.listener.push([tipo, callback]); },
  };
  assert.equal(collegaMediaQueryUnaVolta(mediaQuery, () => {}), true);
  assert.equal(collegaMediaQueryUnaVolta(mediaQuery, () => {}), false);
  assert.equal(mediaQuery.listener.length, 1);
});

test("l'identità mobile cambia in modo comprensibile con il soggetto", () => {
  assert.equal(nomeCompattoSoggetto({ nome: "Francesco", cognome: "Bianco" }), "Bianco F.");
  assert.equal(nomeCompattoSoggetto({ nome: "Giulia", cognome: "Conti" }), "Conti G.");
  assert.equal(nomeCompattoSoggetto(null), "Nessun soggetto");
});

test("lo stato logico dell'offcanvas aggiorna aria-expanded", () => {
  const attributi = new Map();
  const pulsante = { setAttribute(nome, valore) { attributi.set(nome, valore); } };
  impostaStatoEspanso(pulsante, true);
  assert.equal(attributi.get("aria-expanded"), "true");
  impostaStatoEspanso(pulsante, false);
  assert.equal(attributi.get("aria-expanded"), "false");
});

test("i controlli vengono spostati fra mobile e desktop senza duplicazioni", () => {
  const controlli = { parentElement: null };
  const destinazioneMobile = {
    append(elemento) {
      elemento.parentElement = this;
      this.figlio = elemento;
    },
  };
  assert.equal(spostaElementoInContenitore(controlli, destinazioneMobile), true);
  assert.equal(spostaElementoInContenitore(controlli, destinazioneMobile), false);
  assert.equal(destinazioneMobile.figlio, controlli);

  const header = {};
  const segnaposto = {
    parentElement: header,
    nextElementSibling: null,
    after(elemento) {
      this.nextElementSibling = elemento;
      elemento.parentElement = this.parentElement;
    },
  };
  assert.equal(spostaElementoDopo(controlli, segnaposto), true);
  assert.equal(spostaElementoDopo(controlli, segnaposto), false);
  assert.equal(controlli.parentElement, header);
});

test("il rollback transazionale resta valido dopo l'integrazione mobile", async () => {
  let stabile = {
    ruolo: "paziente",
    soggettoId: 3,
    sezione: "dashboard",
    soggetti: [{ id: 3 }],
    dati: { versione: "stabile" },
    inizializzato: true,
  };
  let caricamento = false;
  const esegui = creaGestoreCambioContesto({
    leggiStabile: () => stabile,
    prepara: async () => { throw new Error("GET fallita"); },
    applica: (nuovo) => { stabile = nuovo; },
    ripristina: (precedente) => { stabile = precedente; },
    impostaCaricamento: (attivo) => { caricamento = attivo; },
    segnalaErrore: () => {},
  });

  const risultato = await esegui({ tipo: "ruolo", ruolo: "medico" });
  assert.equal(risultato.stato, "errore");
  assert.equal(stabile.ruolo, "paziente");
  assert.equal(stabile.soggettoId, 3);
  assert.equal(caricamento, false);
});
