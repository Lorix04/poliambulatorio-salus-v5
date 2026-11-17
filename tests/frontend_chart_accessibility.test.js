"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  abbreviaEtichettaAsse,
  aggiornaTestoRiepilogo,
  configuraGraficoPerViewport,
  creaCelleVisita,
  creaRiepilogoCategorie,
  creaRiepilogoTemporale,
  filtraVisite,
  statoNavigazionePerRuolo,
  titoloTooltipCompleto,
} = require("../frontend/js/app.js");

test("il riepilogo per specialità usa etichette e conteggi del grafico", () => {
  assert.equal(
    creaRiepilogoCategorie("Visite per specialità", [
      { etichetta: "Cardiologia", valore: 4 },
      { etichetta: "Dermatologia", valore: 2 },
    ]),
    "Grafico Visite per specialità. Cardiologia 4, Dermatologia 2."
  );
});

test("il riepilogo per stato conserva i nomi completi in maiuscolo", () => {
  assert.equal(
    creaRiepilogoCategorie("Visite per stato", [
      { etichetta: "PRENOTATA", valore: 5 },
      { etichetta: "EFFETTUATA", valore: 7 },
      { etichetta: "ANNULLATA", valore: 1 },
    ]),
    "Grafico Visite per stato. PRENOTATA 5, EFFETTUATA 7, ANNULLATA 1."
  );
});

test("il riepilogo per medico espone il nominativo completo", () => {
  assert.match(
    creaRiepilogoCategorie("Visite per medico", [
      { etichetta: "Rossi Maria", valore: 3 },
    ]),
    /Rossi Maria 3/
  );
});

test("il riepilogo temporale è cronologico e non muta i dati originali", () => {
  const dati = [
    { periodo: "2026-03", totale: 3 },
    { periodo: "2026-01", totale: 1 },
    { periodo: "2026-02", totale: 2 },
  ];
  const prima = structuredClone(dati);
  const riepilogo = creaRiepilogoTemporale(dati);
  assert.ok(riepilogo.indexOf("2026-01 1") < riepilogo.indexOf("2026-02 2"));
  assert.ok(riepilogo.indexOf("2026-02 2") < riepilogo.indexOf("2026-03 3"));
  assert.deepEqual(dati, prima);
});

test("il riepilogo gestisce esplicitamente l'assenza di dati", () => {
  assert.equal(
    creaRiepilogoCategorie("Visite per specialità", []),
    "Grafico Visite per specialità. Nessun dato disponibile."
  );
});

test("il ridisegno sostituisce il riepilogo invece di duplicarlo", () => {
  const elemento = { textContent: "testo precedente" };
  assert.equal(aggiornaTestoRiepilogo(elemento, "testo aggiornato"), true);
  assert.equal(aggiornaTestoRiepilogo(elemento, "ultimo testo"), true);
  assert.equal(elemento.textContent, "ultimo testo");
  assert.equal(aggiornaTestoRiepilogo(null, "testo"), false);
});

test("su mobile barre e linea usano altezza utile senza aspect ratio", () => {
  for (const tipo of ["bar", "line"]) {
    assert.deepEqual(configuraGraficoPerViewport(tipo, 390), {
      mobile: true,
      maintainAspectRatio: false,
      altezzaUtile: 230,
      posizioneLegenda: "top",
      massimoTick: 6,
      lunghezzaEtichetta: 16,
    });
  }
});

test("su mobile la ciambella è più alta e sposta la legenda in basso", () => {
  const configurazione = configuraGraficoPerViewport("doughnut", 320);
  assert.equal(configurazione.altezzaUtile, 265);
  assert.equal(configurazione.maintainAspectRatio, false);
  assert.equal(configurazione.posizioneLegenda, "bottom");
});

test("a 768 px e su desktop resta il comportamento con aspect ratio", () => {
  for (const larghezza of [768, 1024, 1440]) {
    const configurazione = configuraGraficoPerViewport("doughnut", larghezza);
    assert.equal(configurazione.mobile, false);
    assert.equal(configurazione.maintainAspectRatio, true);
    assert.equal(configurazione.altezzaUtile, null);
    assert.equal(configurazione.posizioneLegenda, "top");
  }
});

test("l'asse mobile può abbreviare senza alterare il tooltip completo", () => {
  const etichetta = "Cardiologia e riabilitazione cardiovascolare";
  assert.equal(abbreviaEtichettaAsse(etichetta, 16), "Cardiologia e r…");
  assert.equal(titoloTooltipCompleto([{ label: etichetta }]), etichetta);
});

test("regressione: la navigazione conserva le voci dei due ruoli", () => {
  assert.equal(statoNavigazionePerRuolo("paziente", "dashboard").length, 3);
  assert.equal(statoNavigazionePerRuolo("medico", "dashboard").length, 5);
});

test("regressione: filtri Visite conservano la selezione per stato", () => {
  const visite = [
    { id: 1, stato: "PRENOTATA", data_ora: "2026-07-13T10:00:00", id_paziente: 1, id_medico: 2 },
    { id: 2, stato: "EFFETTUATA", data_ora: "2026-07-12T10:00:00", id_paziente: 1, id_medico: 2 },
  ];
  const criteri = { testo: "", stato: "EFFETTUATA", dataIniziale: "", dataFinale: "" };
  assert.deepEqual(filtraVisite(visite, criteri, [], []).map((visita) => visita.id), [2]);
});

test("regressione: le card Visite mantengono sei celle semantiche", () => {
  const visita = {
    id: 1,
    stato: "EFFETTUATA",
    data_ora: "2026-07-12T10:00:00",
    motivo: "Controllo",
  };
  const paziente = { nome: "Luigia", cognome: "Verdi" };
  const medico = { nome: "Sara", cognome: "Gallo" };
  const html = creaCelleVisita(visita, paziente, medico, "medico");
  assert.equal((html.match(/data-label=/g) || []).length, 6);
  assert.match(html, /Nessuna azione disponibile/);
});
