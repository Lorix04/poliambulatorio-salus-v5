/**
 * api.js — Punto unico di accesso al backend.
 *
 * Tutte le chiamate HTTP verso FastAPI sono isolate qui: app.js non usa mai
 * fetch direttamente, ma solo le funzioni esposte da questo modulo (window.api).
 * I nomi di endpoint e campi rispecchiano esattamente i router/schemi del backend.
 */

// Indirizzo del backend FastAPI (server di sviluppo).
const BASE_URL = "http://127.0.0.1:8000";

/**
 * Estrae un messaggio d'errore leggibile dalla risposta del backend.
 * FastAPI/Pydantic restituiscono `detail` come stringa (errori applicativi)
 * oppure come array di oggetti (errori di validazione 422).
 */
function estraiMessaggioErrore(dati, stato) {
  if (!dati || dati.detail === undefined) {
    return `Errore ${stato}: richiesta non riuscita.`;
  }
  const dettaglio = dati.detail;
  if (typeof dettaglio === "string") {
    return dettaglio;
  }
  if (Array.isArray(dettaglio)) {
    // Errori di validazione: "campo: messaggio".
    return dettaglio
      .map((e) => {
        const campo = Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : "";
        return campo ? `${campo}: ${e.msg}` : e.msg;
      })
      .join("; ");
  }
  return `Errore ${stato}.`;
}

/**
 * Wrapper centrale su fetch: imposta gli header JSON, gestisce il 204
 * (nessun contenuto) e trasforma le risposte 4xx/5xx in eccezioni con
 * messaggio leggibile, così la UI può mostrarlo all'utente.
 */
async function richiesta(percorso, opzioni = {}) {
  let risposta;
  try {
    risposta = await fetch(BASE_URL + percorso, {
      headers: { "Content-Type": "application/json" },
      ...opzioni,
    });
  } catch (errore) {
    // Tipicamente backend spento o problema di rete/CORS.
    throw new Error(
      "Impossibile contattare il backend. Verifica che sia avviato su " +
        BASE_URL + "."
    );
  }

  if (risposta.status === 204) {
    return null; // DELETE/soft-delete: nessun corpo.
  }

  let dati = null;
  try {
    dati = await risposta.json();
  } catch {
    dati = null;
  }

  if (!risposta.ok) {
    throw new Error(estraiMessaggioErrore(dati, risposta.status));
  }
  return dati;
}

// ---------------------------------------------------------------------------
// Funzioni API raggruppate per risorsa.
// ---------------------------------------------------------------------------

const api = {
  // --- Specialità ---
  listaSpecialita: () => richiesta("/specialita"),

  // --- Pazienti ---
  listaPazienti: () => richiesta("/pazienti"),
  creaPaziente: (dati) =>
    richiesta("/pazienti", { method: "POST", body: JSON.stringify(dati) }),
  aggiornaPaziente: (id, dati) =>
    richiesta(`/pazienti/${id}`, { method: "PUT", body: JSON.stringify(dati) }),
  eliminaPaziente: (id) => richiesta(`/pazienti/${id}`, { method: "DELETE" }),

  // --- Medici ---
  listaMedici: () => richiesta("/medici"),
  creaMedico: (dati) =>
    richiesta("/medici", { method: "POST", body: JSON.stringify(dati) }),
  aggiornaMedico: (id, dati) =>
    richiesta(`/medici/${id}`, { method: "PUT", body: JSON.stringify(dati) }),
  // DELETE sul backend è un soft delete (imposta attivo=false).
  disattivaMedico: (id) => richiesta(`/medici/${id}`, { method: "DELETE" }),

  // --- Visite ---
  listaVisite: () => richiesta("/visite"),
  prenotaVisita: (dati) =>
    richiesta("/visite", { method: "POST", body: JSON.stringify(dati) }),
  effettuaVisita: (id) =>
    richiesta(`/visite/${id}/effettua`, { method: "PATCH" }),
  annullaVisita: (id) =>
    richiesta(`/visite/${id}/annulla`, { method: "PATCH" }),

  // --- Referti ---
  listaReferti: () => richiesta("/referti"),
  creaReferto: (dati) =>
    richiesta("/referti", { method: "POST", body: JSON.stringify(dati) }),

  // --- Statistiche (dashboard) ---
  statVisitePerSpecialita: () => richiesta("/statistiche/visite-per-specialita"),
  statVisitePerStato: () => richiesta("/statistiche/visite-per-stato"),
  statVisitePerMedico: () => richiesta("/statistiche/visite-per-medico"),
  statVisitePerPeriodo: () => richiesta("/statistiche/visite-per-periodo"),
};

// Espone l'oggetto api globalmente per app.js.
window.api = api;
