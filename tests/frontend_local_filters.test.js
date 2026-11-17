"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  creaCellePaziente,
  creaGestoreCambioContesto,
  descriviNumeroRisultati,
  eseguiInvioForm,
  filtraMedici,
  filtraPazienti,
  filtraVisite,
  normalizzaTestoRicerca,
  validaIntervalloDate,
} = require("../frontend/js/app.js");

const pazienti = [
  {
    id: 1,
    nome: "Luigia",
    cognome: "Verdi",
    email: "luigia.verdi@example.test",
    codice_fiscale: "VRDLGU90A41F205X",
    data_nascita: "1990-01-01",
    telefono: "3332223344",
    consenso_privacy: true,
  },
  {
    id: 2,
    nome: "Marco",
    cognome: "Rossi",
    email: "marco.rossi@example.test",
    codice_fiscale: "RSSMRC80A01H501T",
    data_nascita: "1980-01-01",
    telefono: null,
    consenso_privacy: true,
  },
  {
    id: 3,
    nome: "Anna",
    cognome: "Bianchi",
    email: "anna.bianchi@example.test",
    codice_fiscale: "BNCNNA95H61F839U",
    data_nascita: "1995-06-21",
    telefono: "3336667788",
    consenso_privacy: false,
  },
];

const specialita = [
  { id: 1, nome: "Cardiologia" },
  { id: 2, nome: "Pediatria" },
  { id: 3, nome: "Ortopedia" },
];

const medici = [
  {
    id: 10,
    id_specialita: 1,
    nome: "Marco",
    cognome: "Rossi",
    email: "marco.rossi@clinic.test",
    numero_albo: "ALB-001",
    attivo: true,
  },
  {
    id: 11,
    id_specialita: 2,
    nome: "Sara",
    cognome: "Gallo",
    email: "sara.gallo@clinic.test",
    numero_albo: "ALB-002",
    attivo: false,
  },
  {
    id: 12,
    id_specialita: 3,
    nome: "Giulia",
    cognome: "Neri",
    email: "giulia.neri@clinic.test",
    numero_albo: "ALB-003",
    attivo: true,
  },
];

const visite = [
  {
    id: 101,
    id_paziente: 1,
    id_medico: 10,
    data_ora: "2026-07-10T00:00:00",
    motivo: "Controllo cardiologico",
    stato: "PRENOTATA",
  },
  {
    id: 102,
    id_paziente: 2,
    id_medico: 11,
    data_ora: "2026-07-10T23:59:59",
    motivo: "Visita pediatrica",
    stato: "EFFETTUATA",
  },
  {
    id: 103,
    id_paziente: 3,
    id_medico: 12,
    data_ora: "2026-07-11T12:00:00",
    motivo: "Dolore al ginocchio",
    stato: "ANNULLATA",
  },
  {
    id: 104,
    id_paziente: 1,
    id_medico: 12,
    data_ora: "2026-08-01T09:00:00",
    motivo: "Follow-up ortopedico",
    stato: "EFFETTUATA",
  },
];

const criteriVuoti = {
  stato: "",
  dataIniziale: "",
  dataFinale: "",
  testo: "",
};

test("Pazienti: ricerca per nome", () => {
  assert.deepEqual(filtraPazienti(pazienti, "Luigia").map((p) => p.id), [1]);
});

test("Pazienti: ricerca per codice fiscale", () => {
  assert.deepEqual(filtraPazienti(pazienti, "VRDLGU90A41F205X").map((p) => p.id), [1]);
});

test("Pazienti: ricerca case-insensitive e spazi ignorati", () => {
  assert.equal(normalizzaTestoRicerca("  vErDi   "), "verdi");
  assert.deepEqual(filtraPazienti(pazienti, "  VERDI luigia  ").map((p) => p.id), [1]);
});

test("Pazienti: nessun risultato", () => {
  assert.deepEqual(filtraPazienti(pazienti, "inesistente"), []);
});

test("Pazienti: ricerca vuota ripristina tutti i risultati", () => {
  assert.deepEqual(filtraPazienti(pazienti, "   "), pazienti);
});

test("Medici: ricerca per specialità", () => {
  assert.deepEqual(filtraMedici(medici, specialita, "Pediatria").map((m) => m.id), [11]);
});

test("Medici: ricerca per numero d'albo", () => {
  assert.deepEqual(filtraMedici(medici, specialita, "alb-003").map((m) => m.id), [12]);
});

test("Medici: ricerca distingue Attivo e Non attivo", () => {
  assert.deepEqual(filtraMedici(medici, specialita, "attivo").map((m) => m.id), [10, 12]);
  assert.deepEqual(filtraMedici(medici, specialita, "non attivo").map((m) => m.id), [11]);
});

test("Medici: ricerca vuota ripristina tutti i risultati", () => {
  assert.deepEqual(filtraMedici(medici, specialita, ""), medici);
});

test("Visite: filtro per stato", () => {
  const risultato = filtraVisite(visite, { ...criteriVuoti, stato: "EFFETTUATA" }, pazienti, medici);
  assert.deepEqual(risultato.map((v) => v.id), [102, 104]);
});

test("Visite: filtro per data iniziale inclusiva", () => {
  const risultato = filtraVisite(visite, { ...criteriVuoti, dataIniziale: "2026-07-11" }, pazienti, medici);
  assert.deepEqual(risultato.map((v) => v.id), [103, 104]);
});

test("Visite: filtro per data finale inclusiva", () => {
  const risultato = filtraVisite(visite, { ...criteriVuoti, dataFinale: "2026-07-10" }, pazienti, medici);
  assert.deepEqual(risultato.map((v) => v.id), [101, 102]);
});

test("Visite: intervallo include inizio e fine giornata", () => {
  const risultato = filtraVisite(visite, {
    ...criteriVuoti,
    dataIniziale: "2026-07-10",
    dataFinale: "2026-07-10",
  }, pazienti, medici);
  assert.deepEqual(risultato.map((v) => v.id), [101, 102]);
});

test("Visite: ricerca per paziente", () => {
  assert.deepEqual(
    filtraVisite(visite, { ...criteriVuoti, testo: "Verdi Luigia" }, pazienti, medici).map((v) => v.id),
    [101, 104]
  );
});

test("Visite: ricerca per medico", () => {
  assert.deepEqual(
    filtraVisite(visite, { ...criteriVuoti, testo: "Gallo Sara" }, pazienti, medici).map((v) => v.id),
    [102]
  );
});

test("Visite: ricerca per motivo", () => {
  assert.deepEqual(
    filtraVisite(visite, { ...criteriVuoti, testo: "ginocchio" }, pazienti, medici).map((v) => v.id),
    [103]
  );
});

test("Visite: combinazione AND di più filtri", () => {
  const risultato = filtraVisite(visite, {
    stato: "EFFETTUATA",
    dataIniziale: "2026-07-01",
    dataFinale: "2026-07-31",
    testo: "pediatrica",
  }, pazienti, medici);
  assert.deepEqual(risultato.map((v) => v.id), [102]);
});

test("Visite: intervallo date non valido è segnalato e non produce risultati", () => {
  const validazione = validaIntervalloDate("2026-08-01", "2026-07-01");
  assert.equal(validazione.valido, false);
  assert.match(validazione.messaggio, /iniziale non può essere successiva/);
  assert.deepEqual(filtraVisite(visite, {
    ...criteriVuoti,
    dataIniziale: "2026-08-01",
    dataFinale: "2026-07-01",
  }, pazienti, medici), []);
});

test("Visite: criteri vuoti ripristinano tutti i risultati", () => {
  assert.deepEqual(filtraVisite(visite, criteriVuoti, pazienti, medici), visite);
});

test("Filtri: dataset e criteri originali non vengono mutati", () => {
  const snapshotVisite = JSON.stringify(visite);
  const snapshotPazienti = JSON.stringify(pazienti);
  const criteri = { ...criteriVuoti, stato: "EFFETTUATA", testo: "Luigia" };
  const snapshotCriteri = JSON.stringify(criteri);
  filtraPazienti(pazienti, "Verdi");
  filtraMedici(medici, specialita, "attivo");
  filtraVisite(visite, criteri, pazienti, medici);
  assert.equal(JSON.stringify(visite), snapshotVisite);
  assert.equal(JSON.stringify(pazienti), snapshotPazienti);
  assert.equal(JSON.stringify(criteri), snapshotCriteri);
});

function creaScenarioContesto() {
  let stabile = {
    ruolo: "paziente",
    soggettoId: 1,
    sezione: "visite",
    soggetti: [{ id: 1 }],
    dati: { versione: 1 },
    inizializzato: true,
  };
  const esegui = creaGestoreCambioContesto({
    leggiStabile: () => stabile,
    prepara: async (richiesta) => ({
      ...stabile,
      ruolo: richiesta.ruolo || stabile.ruolo,
      soggettoId: richiesta.soggettoId ?? (richiesta.ruolo ? 10 : stabile.soggettoId),
    }),
    applica: (nuovo) => { stabile = nuovo; },
    ripristina: (precedente) => { stabile = precedente; },
    impostaCaricamento: () => {},
    segnalaErrore: () => {},
  });
  return { esegui, get stabile() { return stabile; } };
}

test("Regressione: cambio ruolo resta transazionale", async () => {
  const scenario = creaScenarioContesto();
  assert.equal((await scenario.esegui({ tipo: "ruolo", ruolo: "medico" })).stato, "applicato");
  assert.equal(scenario.stabile.ruolo, "medico");
});

test("Regressione: cambio soggetto resta transazionale", async () => {
  const scenario = creaScenarioContesto();
  assert.equal((await scenario.esegui({ tipo: "soggetto", soggettoId: 2 })).stato, "applicato");
  assert.equal(scenario.stabile.soggettoId, 2);
});

test("Regressione: le card mobile conservano celle e azioni", () => {
  const html = creaCellePaziente(pazienti[0]);
  assert.match(html, /data-label="Paziente"/);
  assert.match(html, /data-azione="modifica"/);
  assert.match(html, /data-azione="elimina"/);
});

test("Regressione: l'helper submit conserva il testo originale", async () => {
  const attributiPulsante = new Map();
  const attributiForm = new Map();
  const pulsante = {
    innerHTML: "Salva",
    disabled: false,
    getAttribute: (nome) => attributiPulsante.get(nome) ?? null,
    setAttribute: (nome, valore) => attributiPulsante.set(nome, valore),
    removeAttribute: (nome) => attributiPulsante.delete(nome),
  };
  const form = {
    getAttribute: (nome) => attributiForm.get(nome) ?? null,
    setAttribute: (nome, valore) => attributiForm.set(nome, valore),
    removeAttribute: (nome) => attributiForm.delete(nome),
    querySelector: () => null,
    elements: { namedItem: () => null },
  };
  const risultato = await eseguiInvioForm({
    form,
    pulsante,
    testoCaricamento: "Salvataggio…",
    azione: async () => "ok",
  });
  assert.equal(risultato.stato, "successo");
  assert.equal(pulsante.innerHTML, "Salva");
  assert.equal(pulsante.disabled, false);
});

test("Il contatore usa correttamente singolare e plurale", () => {
  assert.equal(descriviNumeroRisultati(1, "visita visualizzata", "visite visualizzate"), "1 visita visualizzata");
  assert.equal(descriviNumeroRisultati(5, "visita visualizzata", "visite visualizzate"), "5 visite visualizzate");
});
