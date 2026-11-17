"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  creaCelleMedico,
  creaCellePaziente,
  creaCelleVisita,
  creaGestoreCambioContesto,
  rigaVuota,
  statoNavigazionePerRuolo,
} = require("../frontend/js/app.js");

const paziente = {
  id: 12,
  nome: "Francesco",
  cognome: "Bianco",
  email: "francesco.bianco.con.indirizzo.molto.lungo@example.test",
  codice_fiscale: "BNCFNC80A01H501Z",
  data_nascita: "1980-01-01",
  telefono: "3331234567",
  consenso_privacy: true,
};

const medico = {
  id: 7,
  nome: "Elena",
  cognome: "Bianchi",
  email: "elena.bianchi@example.test",
  numero_albo: "ALBO-12345",
  attivo: true,
};

const visitaPrenotata = {
  id: 31,
  id_paziente: paziente.id,
  id_medico: medico.id,
  data_ora: "2027-08-05T08:30:00",
  motivo: "Controllo cardiologico periodico",
  stato: "PRENOTATA",
};

function etichette(html) {
  return [...html.matchAll(/data-label="([^"]+)"/g)].map((match) => match[1]);
}

test("le celle Paziente espongono tutte le data-label previste", () => {
  const html = creaCellePaziente(paziente);
  assert.deepEqual(etichette(html), [
    "Paziente",
    "Codice fiscale",
    "Data di nascita",
    "Telefono",
    "Consenso privacy",
    "Azioni",
  ]);
  assert.match(html, /francesco\.bianco\.con\.indirizzo\.molto\.lungo@example\.test/);
  assert.match(html, /BNCFNC80A01H501Z/);
});

test("le celle Medico espongono data-label e informazioni complete", () => {
  const specialita = { nome: "Cardiologia e riabilitazione cardiovascolare" };
  const html = creaCelleMedico(medico, specialita);
  assert.deepEqual(etichette(html), ["Medico", "Specialità", "Numero d'albo", "Stato", "Azioni"]);
  assert.match(html, /Cardiologia e riabilitazione cardiovascolare/);
  assert.match(html, />Attivo</);
});

test("le celle Visita espongono le sei data-label semantiche", () => {
  assert.deepEqual(etichette(creaCelleVisita(visitaPrenotata, paziente, medico, "medico")), [
    "Data e ora",
    "Paziente",
    "Medico",
    "Motivo",
    "Stato",
    "Azioni",
  ]);
});

test("le azioni Paziente hanno nomi accessibili completi", () => {
  const html = creaCellePaziente(paziente);
  assert.match(html, /aria-label="Modifica Bianco Francesco"/);
  assert.match(html, /aria-label="Elimina Bianco Francesco"/);
});

test("un medico inattivo espone solo Modifica e mantiene lo stato esplicito", () => {
  const inattivo = { ...medico, attivo: false };
  const html = creaCelleMedico(inattivo, { nome: "Cardiologia" });
  assert.match(html, /aria-label="Modifica Bianchi Elena"/);
  assert.doesNotMatch(html, /data-azione="disattiva"/);
  assert.doesNotMatch(html, />\s*Disattiva\s*</);
  assert.match(html, />Non attivo</);
});

test("Effettua futuro è realmente disabled e Annulla resta accessibile", () => {
  const html = creaCelleVisita(
    visitaPrenotata,
    paziente,
    medico,
    "medico",
    new Date("2026-07-13T12:00:00")
  );
  assert.match(html, /data-azione="annulla"/);
  assert.match(html, /aria-label="Annulla visita di Bianco Francesco del/);
  assert.match(html, /disabled aria-disabled="true"/);
  assert.match(html, /Effettua sarà disponibile soltanto dopo l'orario della visita/);
});

test("nel ruolo Paziente non viene generata alcuna azione riservata al Medico", () => {
  const html = creaCelleVisita(visitaPrenotata, paziente, medico, "paziente");
  assert.doesNotMatch(html, /data-azione=/);
  assert.doesNotMatch(html, />Effettua</);
  assert.doesNotMatch(html, />Annulla</);
});

test("le visite concluse non espongono transizioni non valide", () => {
  for (const stato of ["EFFETTUATA", "ANNULLATA"]) {
    const html = creaCelleVisita({ ...visitaPrenotata, stato }, paziente, medico, "medico");
    assert.doesNotMatch(html, /data-azione=/, `azioni inattese per ${stato}`);
    assert.match(html, /Nessuna azione disponibile/);
  }
});

test("telefono e motivo assenti sono resi con un segnaposto leggibile", () => {
  const pazienteSenzaTelefono = creaCellePaziente({ ...paziente, telefono: null });
  const visitaSenzaMotivo = creaCelleVisita(
    { ...visitaPrenotata, motivo: null },
    paziente,
    medico,
    "paziente"
  );
  assert.match(pazienteSenzaTelefono, /data-label="Telefono"[^>]*>–<\/td>/);
  assert.match(visitaSenzaMotivo, /data-label="Motivo"[^>]*>–<\/td>/);
});

test("la lista vuota conserva una singola cella semantica e un messaggio", () => {
  const html = rigaVuota(6, "Nessun paziente in anagrafica.", "bi-people");
  assert.match(html, /class="riga-vuota"/);
  assert.match(html, /colspan="6"/);
  assert.match(html, /Nessun paziente in anagrafica\./);
});

test("navigazione mobile e rollback del contesto restano invariati", async () => {
  assert.equal(statoNavigazionePerRuolo("paziente", "visite").length, 3);
  assert.equal(statoNavigazionePerRuolo("medico", "visite").length, 5);

  let stabile = {
    ruolo: "paziente",
    soggettoId: 12,
    sezione: "visite",
    soggetti: [paziente],
    dati: { versione: "stabile" },
    inizializzato: true,
  };
  const esegui = creaGestoreCambioContesto({
    leggiStabile: () => stabile,
    prepara: async () => { throw new Error("GET fallita"); },
    applica: (nuovo) => { stabile = nuovo; },
    ripristina: (precedente) => { stabile = precedente; },
    impostaCaricamento: () => {},
    segnalaErrore: () => {},
  });

  const risultato = await esegui({ tipo: "ruolo", ruolo: "medico" });
  assert.equal(risultato.stato, "errore");
  assert.equal(stabile.ruolo, "paziente");
  assert.equal(stabile.soggettoId, 12);
  assert.equal(stabile.sezione, "visite");
});
