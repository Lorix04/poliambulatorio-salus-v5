"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  applicaResetBozzaVisita,
  calcolaDataConsenso,
  calcolaPrenotazioneMobileAperta,
  copiaContesto,
  creaGestoreCambioContesto,
  deveAzzerareBozzaVisita,
  sezioneValidaPerRuolo,
} = require("../frontend/js/app.js");

function contesto(overrides = {}) {
  return {
    ruolo: "paziente",
    soggettoId: 1,
    sezione: "visite",
    soggetti: [{ id: 1 }],
    dati: {},
    inizializzato: true,
    ...overrides,
  };
}

function creaControllo(value = "") {
  const attributi = new Map();
  const classi = new Set(["is-invalid", "was-validated"]);
  return {
    value,
    disabled: false,
    validazione: "errore precedente",
    setCustomValidity(valore) { this.validazione = valore; },
    setAttribute(nome, valore) { attributi.set(nome, String(valore)); },
    getAttribute(nome) { return attributi.get(nome) ?? null; },
    removeAttribute(nome) { attributi.delete(nome); },
    classList: {
      remove(...nomi) { nomi.forEach((nome) => classi.delete(nome)); },
      contains(nome) { return classi.has(nome); },
    },
  };
}

function creaFormBozza({
  paziente = "9",
  medico = "8",
  dataOra = "2026-08-05T08:30",
  motivo = "Controllo",
} = {}) {
  const controlli = {
    id_paziente: creaControllo(paziente),
    id_medico: creaControllo(medico),
    data_ora: creaControllo(dataOra),
    motivo: creaControllo(motivo),
    submit: creaControllo(),
  };
  for (const controllo of Object.values(controlli)) {
    controllo.setAttribute("aria-invalid", "true");
    controllo.setAttribute("aria-busy", "true");
  }
  const attributi = new Map([["aria-busy", "true"]]);
  const classiForm = new Set(["was-validated"]);
  return {
    controlli,
    resetCount: 0,
    elements: {
      namedItem(nome) { return controlli[nome]; },
    },
    reset() {
      this.resetCount += 1;
      for (const nome of ["id_paziente", "id_medico", "data_ora", "motivo"]) {
        controlli[nome].value = "";
      }
    },
    querySelectorAll() { return Object.values(controlli); },
    removeAttribute(nome) { attributi.delete(nome); },
    getAttribute(nome) { return attributi.get(nome) ?? null; },
    classList: {
      remove(...nomi) { nomi.forEach((nome) => classiForm.delete(nome)); },
      contains(nome) { return classiForm.has(nome); },
    },
  };
}

function applicaSeNecessario(form, precedente, successivo, statoInterfaccia) {
  if (!deveAzzerareBozzaVisita(precedente, successivo)) return false;
  return applicaResetBozzaVisita(form, successivo, statoInterfaccia);
}

test("cambio Paziente riuscito azzera medico, data e motivo", () => {
  const form = creaFormBozza();
  const stato = {
    prenotazioneAperta: true,
    errorePrenotazione: true,
    chiaveContestoForm: "paziente:1",
  };
  const applicato = applicaSeNecessario(
    form,
    contesto(),
    contesto({ soggettoId: 2 }),
    stato
  );

  assert.equal(applicato, true);
  assert.equal(form.controlli.id_paziente.value, "2");
  assert.equal(form.controlli.id_medico.value, "");
  assert.equal(form.controlli.data_ora.value, "");
  assert.equal(form.controlli.motivo.value, "");
  assert.equal(stato.prenotazioneAperta, true);
});

test("cambio Medico riuscito azzera paziente, data e motivo", () => {
  const form = creaFormBozza();
  const stato = {
    prenotazioneAperta: false,
    errorePrenotazione: true,
    chiaveContestoForm: "medico:7",
  };
  applicaSeNecessario(
    form,
    contesto({ ruolo: "medico", soggettoId: 7 }),
    contesto({ ruolo: "medico", soggettoId: 8 }),
    stato
  );

  assert.equal(form.controlli.id_paziente.value, "");
  assert.equal(form.controlli.id_medico.value, "8");
  assert.equal(form.controlli.data_ora.value, "");
  assert.equal(form.controlli.motivo.value, "");
  assert.equal(stato.prenotazioneAperta, false);
});

test("cambio ruolo azzera completamente la bozza", () => {
  const form = creaFormBozza();
  applicaSeNecessario(
    form,
    contesto(),
    contesto({ ruolo: "medico", soggettoId: 7 }),
    { prenotazioneAperta: true, errorePrenotazione: false, chiaveContestoForm: "paziente:1" }
  );

  assert.equal(form.controlli.id_paziente.value, "");
  assert.equal(form.controlli.id_medico.value, "7");
  assert.equal(form.controlli.data_ora.value, "");
  assert.equal(form.controlli.motivo.value, "");
});

test("navigazione di sezione nello stesso contesto preserva la bozza", () => {
  const form = creaFormBozza();
  const applicato = applicaSeNecessario(
    form,
    contesto({ sezione: "visite" }),
    contesto({ sezione: "dashboard" }),
    { prenotazioneAperta: true, errorePrenotazione: false, chiaveContestoForm: "paziente:1" }
  );

  assert.equal(applicato, false);
  assert.equal(form.resetCount, 0);
  assert.equal(form.controlli.motivo.value, "Controllo");
});

test("chiusura e riapertura del pannello nello stesso contesto preservano i valori", () => {
  const form = creaFormBozza();
  assert.equal(calcolaPrenotazioneMobileAperta({ azione: "toggle", aperta: true }), false);
  assert.equal(calcolaPrenotazioneMobileAperta({ azione: "toggle", aperta: false }), true);
  assert.equal(form.controlli.motivo.value, "Controllo");
  assert.equal(form.resetCount, 0);
});

test("rollback dopo GET fallita conserva la bozza precedente", async () => {
  let stabile = contesto();
  const form = creaFormBozza();
  const stato = {
    prenotazioneAperta: true,
    errorePrenotazione: false,
    chiaveContestoForm: "paziente:1",
  };
  const gestore = creaGestoreCambioContesto({
    leggiStabile: () => stabile,
    prepara: async () => { throw new Error("GET fallita"); },
    applica: (successivo) => {
      applicaSeNecessario(form, stabile, successivo, stato);
      stabile = copiaContesto(successivo);
    },
    ripristina: (precedente) => { stabile = copiaContesto(precedente); },
    impostaCaricamento: () => {},
    segnalaErrore: () => {},
  });

  assert.equal((await gestore({ tipo: "soggetto", soggettoId: 2 })).stato, "errore");
  assert.equal(form.controlli.motivo.value, "Controllo");
  assert.equal(form.resetCount, 0);
});

test("una risposta obsoleta non cancella la bozza del contesto più recente", async () => {
  let stabile = contesto();
  let risolviPrima;
  let risolviSeconda;
  const prima = new Promise((resolve) => { risolviPrima = resolve; });
  const seconda = new Promise((resolve) => { risolviSeconda = resolve; });
  const form = creaFormBozza();
  const stato = {
    prenotazioneAperta: true,
    errorePrenotazione: false,
    chiaveContestoForm: "paziente:1",
  };
  const gestore = creaGestoreCambioContesto({
    leggiStabile: () => stabile,
    prepara: (richiesta) => richiesta.soggettoId === 2 ? prima : seconda,
    applica: (successivo) => {
      applicaSeNecessario(form, stabile, successivo, stato);
      stabile = copiaContesto(successivo);
    },
    ripristina: () => {},
    impostaCaricamento: () => {},
    segnalaErrore: () => {},
  });

  const vecchioCambio = gestore({ tipo: "soggetto", soggettoId: 2 });
  const nuovoCambio = gestore({ tipo: "soggetto", soggettoId: 3 });
  risolviSeconda(contesto({ soggettoId: 3 }));
  assert.equal((await nuovoCambio).stato, "applicato");
  form.controlli.motivo.value = "Bozza del paziente 3";
  risolviPrima(contesto({ soggettoId: 2 }));
  assert.equal((await vecchioCambio).stato, "obsoleto");
  assert.equal(form.controlli.motivo.value, "Bozza del paziente 3");
  assert.equal(form.resetCount, 1);
});

test("reset rimuove validazioni e aria-busy residui", () => {
  const form = creaFormBozza();
  const stato = {
    prenotazioneAperta: true,
    errorePrenotazione: true,
    chiaveContestoForm: "paziente:1",
  };
  applicaResetBozzaVisita(form, contesto({ soggettoId: 2 }), stato);

  assert.equal(form.getAttribute("aria-busy"), null);
  assert.equal(form.classList.contains("was-validated"), false);
  for (const controllo of Object.values(form.controlli)) {
    assert.equal(controllo.getAttribute("aria-invalid"), null);
    assert.equal(controllo.getAttribute("aria-busy"), null);
    assert.equal(controllo.validazione, "");
    assert.equal(controllo.classList.contains("is-invalid"), false);
  }
  assert.equal(stato.errorePrenotazione, false);
});

test("il solo reset non genera richieste API", () => {
  let richieste = 0;
  const fetchOriginale = global.fetch;
  global.fetch = () => { richieste += 1; };
  try {
    applicaResetBozzaVisita(
      creaFormBozza(),
      contesto({ soggettoId: 2 }),
      { prenotazioneAperta: true, errorePrenotazione: false, chiaveContestoForm: "paziente:1" }
    );
    assert.equal(richieste, 0);
  } finally {
    global.fetch = fetchOriginale;
  }
});

test("filtri e navigazione mobile restano indipendenti dal reset", () => {
  assert.equal(sezioneValidaPerRuolo("paziente", "visite"), "visite");
  assert.equal(sezioneValidaPerRuolo("medico", "pazienti"), "pazienti");
  assert.equal(calcolaPrenotazioneMobileAperta({
    azione: "bottom",
    aperta: true,
    contieneValori: true,
  }), true);
});

test("privacy true → true conserva esattamente la data esistente", () => {
  const dataEsistente = "2025-03-04T10:15:30.123456";
  assert.equal(
    calcolaDataConsenso(true, dataEsistente, true, "2099-01-01T00:00:00"),
    dataEsistente
  );
});

test("privacy false → true usa esclusivamente il clock iniettato", () => {
  const oraControllata = "2026-07-13T15:20:30.000Z";
  assert.equal(calcolaDataConsenso(false, null, true, oraControllata), oraControllata);
});

test("privacy true → false restituisce null", () => {
  assert.equal(
    calcolaDataConsenso(true, "2025-03-04T10:15:30", false, "irrilevante"),
    null
  );
});

test("privacy false → false non introduce una data", () => {
  assert.equal(calcolaDataConsenso(false, null, false, "2099-01-01T00:00:00"), null);
});

test("modifiche non privacy non alterano la data di consenso", () => {
  const paziente = {
    telefono: "3331112222",
    indirizzo: "Via Uno 1",
    consenso_privacy: true,
    data_consenso: "2024-06-01T09:45:00",
  };
  const modificato = { ...paziente, telefono: "3339998888", indirizzo: "Via Due 2" };
  assert.equal(
    calcolaDataConsenso(
      paziente.consenso_privacy,
      paziente.data_consenso,
      modificato.consenso_privacy,
      "2099-01-01T00:00:00"
    ),
    paziente.data_consenso
  );
});
