"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  copiaContesto,
  creaGestoreCambioContesto,
  sezioneValidaPerRuolo,
} = require("../frontend/js/app.js");

function contesto(overrides = {}) {
  return {
    ruolo: "paziente",
    soggettoId: 1,
    sezione: "dashboard",
    soggetti: [{ id: 1, nome: "Anna", cognome: "Verdi" }],
    dati: { etichetta: "paziente-1" },
    inizializzato: true,
    ...overrides,
  };
}

function creaScenario(prepara) {
  let stabile = contesto();
  const loading = [];
  const errori = [];
  let ripristini = 0;

  const esegui = creaGestoreCambioContesto({
    leggiStabile: () => stabile,
    prepara,
    applica: (nuovo) => { stabile = copiaContesto(nuovo); },
    ripristina: (precedente) => {
      ripristini += 1;
      stabile = copiaContesto(precedente);
    },
    impostaCaricamento: (attivo, richiesta) => loading.push([attivo, richiesta.tipo]),
    segnalaErrore: (errore) => errori.push(errore.message),
  });

  return {
    esegui,
    get stabile() { return stabile; },
    loading,
    errori,
    get ripristini() { return ripristini; },
  };
}

test("cambio ruolo riuscito applica il nuovo contesto una sola volta", async () => {
  const medico = contesto({
    ruolo: "medico",
    soggettoId: 7,
    soggetti: [{ id: 7, nome: "Luca", cognome: "Neri" }],
    dati: { etichetta: "medico-7" },
  });
  const scenario = creaScenario(async () => medico);

  const risultato = await scenario.esegui({ tipo: "ruolo", ruolo: "medico" });

  assert.equal(risultato.stato, "applicato");
  assert.equal(scenario.stabile.ruolo, "medico");
  assert.equal(scenario.stabile.soggettoId, 7);
  assert.deepEqual(scenario.loading, [[true, "ruolo"], [false, "ruolo"]]);
  assert.deepEqual(scenario.errori, []);
});

test("cambio ruolo fallito ripristina integralmente il contesto precedente", async () => {
  const scenario = creaScenario(async () => { throw new Error("rete non disponibile"); });
  const prima = copiaContesto(scenario.stabile);

  const risultato = await scenario.esegui({ tipo: "ruolo", ruolo: "medico" });

  assert.equal(risultato.stato, "errore");
  assert.deepEqual(scenario.stabile, prima);
  assert.equal(scenario.ripristini, 1);
  assert.deepEqual(scenario.errori, ["rete non disponibile"]);
});

test("cambio soggetto fallito conserva ruolo, soggetto e dati precedenti", async () => {
  const scenario = creaScenario(async () => { throw new Error("soggetto non caricato"); });

  await scenario.esegui({ tipo: "soggetto", soggettoId: 2 });

  assert.equal(scenario.stabile.ruolo, "paziente");
  assert.equal(scenario.stabile.soggettoId, 1);
  assert.deepEqual(scenario.stabile.dati, { etichetta: "paziente-1" });
  assert.equal(scenario.ripristini, 1);
});

test("una risposta vecchia viene ignorata dopo un cambio più recente", async () => {
  let risolviPrimo;
  let risolviSecondo;
  const primo = new Promise((resolve) => { risolviPrimo = resolve; });
  const secondo = new Promise((resolve) => { risolviSecondo = resolve; });
  const scenario = creaScenario((richiesta) =>
    richiesta.soggettoId === 2 ? primo : secondo
  );

  const cambioA = scenario.esegui({ tipo: "soggetto", soggettoId: 2 });
  const cambioB = scenario.esegui({ tipo: "soggetto", soggettoId: 3 });
  risolviSecondo(contesto({ soggettoId: 3, dati: { etichetta: "paziente-3" } }));
  assert.equal((await cambioB).stato, "applicato");
  risolviPrimo(contesto({ soggettoId: 2, dati: { etichetta: "paziente-2" } }));
  assert.equal((await cambioA).stato, "obsoleto");

  assert.equal(scenario.stabile.soggettoId, 3);
  assert.deepEqual(scenario.errori, []);
  assert.deepEqual(scenario.loading, [
    [true, "soggetto"],
    [true, "soggetto"],
    [false, "soggetto"],
  ]);
});

test("una sezione non consentita torna deterministicamente alla Dashboard", () => {
  assert.equal(sezioneValidaPerRuolo("paziente", "pazienti"), "dashboard");
  assert.equal(sezioneValidaPerRuolo("paziente", "visite"), "visite");
  assert.equal(sezioneValidaPerRuolo("medico", "pazienti"), "pazienti");
});

test("i controlli vengono riabilitati anche dopo un errore", async () => {
  const scenario = creaScenario(async () => { throw new Error("errore GET"); });

  await scenario.esegui({ tipo: "ruolo", ruolo: "medico" });

  assert.deepEqual(scenario.loading, [[true, "ruolo"], [false, "ruolo"]]);
});

test("lo stato stabile non viene modificato parzialmente durante il caricamento", async () => {
  let rifiuta;
  const attesa = new Promise((resolve, reject) => { rifiuta = reject; });
  const scenario = creaScenario(() => attesa);
  const prima = copiaContesto(scenario.stabile);

  const cambio = scenario.esegui({ tipo: "ruolo", ruolo: "medico" });
  assert.deepEqual(scenario.stabile, prima);
  rifiuta(new Error("timeout"));
  await cambio;

  assert.deepEqual(scenario.stabile, prima);
});
