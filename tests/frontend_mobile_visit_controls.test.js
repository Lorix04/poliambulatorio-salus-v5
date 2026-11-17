"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  calcolaPrenotazioneMobileAperta,
  creaCellePaziente,
  creaGestoreCambioContesto,
  creaStatoInterfacciaFiltriVisite,
  descriviFiltriVisiteAttivi,
  eseguiInvioForm,
  validaIntervalloDate,
} = require("../frontend/js/app.js");

const criteriVuoti = {
  stato: "",
  dataIniziale: "",
  dataFinale: "",
  testo: "",
};

function statoFiltri(criteri = criteriVuoti, altriAperti = false) {
  return creaStatoInterfacciaFiltriVisite(
    criteri,
    validaIntervalloDate(criteri.dataIniziale, criteri.dataFinale),
    altriAperti
  );
}

test("il form prenotazione è chiuso entrando dalla bottom bar", () => {
  assert.equal(calcolaPrenotazioneMobileAperta({ azione: "bottom" }), false);
});

test("il form prenotazione è aperto entrando dalla CTA", () => {
  assert.equal(calcolaPrenotazioneMobileAperta({ azione: "cta" }), true);
});

test("la bottom bar preserva il form aperto quando contiene valori", () => {
  assert.equal(calcolaPrenotazioneMobileAperta({
    azione: "bottom",
    aperta: true,
    contieneValori: true,
  }), true);
});

test("il form resta aperto dopo un errore di validazione o API", () => {
  assert.equal(calcolaPrenotazioneMobileAperta({ azione: "errore" }), true);
  assert.equal(calcolaPrenotazioneMobileAperta({ azione: "bottom", errore: true }), true);
});

test("dopo il successo il form può richiudersi", () => {
  assert.equal(calcolaPrenotazioneMobileAperta({
    azione: "successo",
    aperta: true,
    contieneValori: false,
  }), false);
});

test("le date restano nascoste senza valori", () => {
  assert.equal(statoFiltri().altriFiltriAperti, false);
});

test("le date diventano visibili quando un estremo è valorizzato", () => {
  const stato = statoFiltri({ ...criteriVuoti, dataIniziale: "2026-07-01" });
  assert.equal(stato.altriFiltriAperti, true);
  assert.equal(stato.numeroDateAttive, 1);
});

test("le date restano visibili con intervallo invalido", () => {
  const stato = statoFiltri({
    ...criteriVuoti,
    dataIniziale: "2026-07-20",
    dataFinale: "2026-07-10",
  });
  assert.equal(stato.altriFiltriAperti, true);
});

test("il reset è disabilitato quando non ci sono filtri", () => {
  assert.equal(statoFiltri().resetDisabilitato, true);
});

test("il reset si attiva con qualsiasi criterio", () => {
  assert.equal(statoFiltri({ ...criteriVuoti, stato: "PRENOTATA" }).resetDisabilitato, false);
  assert.equal(statoFiltri({ ...criteriVuoti, testo: "controllo" }).resetDisabilitato, false);
  assert.equal(statoFiltri({ ...criteriVuoti, dataFinale: "2026-08-01" }).resetDisabilitato, false);
});

test("il reset completo azzera conteggio e richiude gli altri filtri", () => {
  const stato = statoFiltri({ ...criteriVuoti }, false);
  assert.equal(stato.numeroFiltriAttivi, 0);
  assert.equal(stato.altriFiltriAperti, false);
  assert.equal(descriviFiltriVisiteAttivi(stato.numeroFiltriAttivi), "Nessun filtro attivo");
});

test("l'intervallo invalido produce un solo messaggio", () => {
  const stato = statoFiltri({
    ...criteriVuoti,
    dataIniziale: "2026-09-01",
    dataFinale: "2026-08-01",
  });
  assert.equal(stato.numeroMessaggiErrore, 1);
  assert.match(stato.messaggioErrore, /data iniziale/i);
});

test("il conteggio risultati è nascosto durante l'errore date", () => {
  const stato = statoFiltri({
    ...criteriVuoti,
    dataIniziale: "2026-09-01",
    dataFinale: "2026-08-01",
  });
  assert.equal(stato.mostraConteggioRisultati, false);
});

test("l'errore date non richiede una seconda card vuota", () => {
  const stato = statoFiltri({
    ...criteriVuoti,
    dataIniziale: "2026-09-01",
    dataFinale: "2026-08-01",
  });
  assert.equal(stato.mostraStatoVuoto, false);
});

test("i calcoli dei controlli mobile non effettuano richieste API", () => {
  let richieste = 0;
  const fetchOriginale = global.fetch;
  global.fetch = () => {
    richieste += 1;
  };
  try {
    calcolaPrenotazioneMobileAperta({ azione: "cta" });
    statoFiltri({ ...criteriVuoti, stato: "EFFETTUATA", testo: "Rossi" });
    assert.equal(richieste, 0);
  } finally {
    global.fetch = fetchOriginale;
  }
});

test("regressione: il cambio contesto resta transazionale", async () => {
  let stabile = {
    ruolo: "paziente",
    soggettoId: 1,
    sezione: "visite",
    soggetti: [{ id: 1 }],
    dati: { contesto: "paziente" },
    inizializzato: true,
  };
  const gestore = creaGestoreCambioContesto({
    leggiStabile: () => stabile,
    prepara: async () => ({
      ruolo: "medico",
      soggettoId: 2,
      sezione: "visite",
      soggetti: [{ id: 2 }],
      dati: { contesto: "medico" },
      inizializzato: true,
    }),
    applica: (nuovo) => { stabile = nuovo; },
    ripristina: (precedente) => { stabile = precedente; },
    impostaCaricamento: () => {},
    segnalaErrore: () => {},
  });
  assert.equal((await gestore({ tipo: "ruolo" })).stato, "applicato");
  assert.equal(stabile.ruolo, "medico");
});

test("regressione: le card Paziente conservano dati e azioni", () => {
  const html = creaCellePaziente({
    id: 1,
    nome: "Luigia",
    cognome: "Verdi",
    email: "luigia@example.test",
    codice_fiscale: "VRDLGU90A41F205X",
    data_nascita: "1990-01-01",
    telefono: "3332223344",
    consenso_privacy: true,
  });
  assert.match(html, /data-label="Codice fiscale"/);
  assert.match(html, /data-azione="modifica"/);
});

test("regressione: il submit helper ripristina il controllo", async () => {
  const attributi = new Map();
  const form = {
    getAttribute: (nome) => attributi.get(nome) ?? null,
    setAttribute: (nome, valore) => attributi.set(nome, valore),
    removeAttribute: (nome) => attributi.delete(nome),
  };
  const pulsante = {
    innerHTML: "Prenota",
    disabled: false,
    getAttribute: () => null,
    setAttribute: () => {},
    removeAttribute: () => {},
  };
  const esito = await eseguiInvioForm({
    form,
    pulsante,
    testoCaricamento: "Prenotazione…",
    azione: async () => true,
  });
  assert.equal(esito.stato, "successo");
  assert.equal(pulsante.innerHTML, "Prenota");
  assert.equal(pulsante.disabled, false);
});
