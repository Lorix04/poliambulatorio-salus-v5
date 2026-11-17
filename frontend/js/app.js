/**
 * app.js — Logica dell'interfaccia (SPA).
 *
 * Si occupa esclusivamente di UI: navigazione tra sezioni, rendering di
 * tabelle e grafici, gestione dei form e dei messaggi. Tutte le chiamate al
 * backend passano da window.api (definito in api.js).
 */

"use strict";

// ---------------------------------------------------------------------------
// Stato applicativo (cache locali e ruolo corrente).
// ---------------------------------------------------------------------------

let ruoloCorrente = "paziente"; // ruolo iniziale
let soggettoCorrente = null; // id del paziente o del medico che si sta impersonando
let sezioneCorrente = "dashboard";
let cacheSpecialita = [];
let cachePazienti = [];
let cacheMedici = [];
let cacheVisite = [];
let cacheReferti = [];
let cacheStatisticheDashboard = null;
const grafici = {}; // istanze Chart.js, per poterle distruggere prima di ridisegnare
let visitaDaAnnullare = null;
let pulsanteOrigineAnnullamento = null;
let annullamentoInCorso = false;
let pulsanteOrigineModalePaziente = null;
let pulsanteOrigineModaleMedico = null;
let consensoPazienteIniziale = false;
let dataConsensoPazienteIniziale = null;
let versioneContesto = 0;
const inviiFormInCorso = new WeakMap();
const criteriLocali = {
  pazienti: { testo: "" },
  medici: { testo: "" },
  visite: { stato: "", dataIniziale: "", dataFinale: "", testo: "" },
};
const statoControlliVisiteMobile = {
  prenotazioneAperta: false,
  errorePrenotazione: false,
  altriFiltriAperti: false,
  chiaveContestoForm: null,
};

const SEZIONI_PER_RUOLO = {
  paziente: ["dashboard", "visite", "referti"],
  medico: ["dashboard", "pazienti", "medici", "visite", "referti"],
};

const VOCI_NAVIGAZIONE = {
  dashboard: "Home",
  pazienti: "Pazienti",
  medici: "Medici",
  visite: "Visite",
  referti: "Referti",
};

const elementiNavigazioneCollegati = new WeakSet();
const mediaQueryCollegate = new WeakSet();

let contestoStabile = {
  ruolo: "paziente",
  soggettoId: null,
  sezione: "dashboard",
  soggetti: [],
  dati: null,
  inizializzato: false,
};

// Mappatura stato visita -> colori/pill (coerente in tabelle e grafici).
// I colori del grafico "per stato" restano semantici ma in tonalità tenui,
// coerenti con le pill morbide usate nelle tabelle.
const COLORI_STATO = {
  PRENOTATA: "#e6bd6a",
  EFFETTUATA: "#3fa98a",
  ANNULLATA: "#d99a9a",
};
const BADGE_STATO = {
  PRENOTATA: "pill pill-prenotata",
  EFFETTUATA: "pill pill-effettuata",
  ANNULLATA: "pill pill-annullata",
};

// Palette coordinata, derivata dal teal e da tinte tenui compatibili, usata
// per i grafici a barre/linea (il grafico per stato usa COLORI_STATO).
const PALETTE_GRAFICI = ["#0f6e56", "#1d9e75", "#4fb79a", "#7fbfa9", "#3e7ca8"];

// Griglia e assi molto tenui, coerenti con l'estetica sanitaria.
const GRIGLIA = "rgba(18, 33, 30, 0.06)";
// Forza tacche intere sugli assi dei conteggi: non esistono mezze visite.
const TACCHE_INTERE = { stepSize: 1, precision: 0 };

// ---------------------------------------------------------------------------
// Utilità generiche.
// ---------------------------------------------------------------------------

/** Mostra un messaggio non bloccante (toast Bootstrap). */
function mostraMessaggio(testo, tipo = "success") {
  const colori = { success: "text-bg-success", danger: "text-bg-danger", info: "text-bg-info" };
  const el = document.createElement("div");
  el.className = `toast align-items-center border-0 ${colori[tipo] || colori.info}`;
  el.setAttribute("role", "alert");
  el.innerHTML = `
    <div class="d-flex">
      <div class="toast-body">${escapeHtml(testo)}</div>
      <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
    </div>`;
  document.getElementById("areaMessaggi").appendChild(el);
  const toast = new bootstrap.Toast(el, { delay: 4500 });
  toast.show();
  el.addEventListener("hidden.bs.toast", () => el.remove());
}

/** Esegue un'azione asincrona gestendo eventuali errori del backend. */
async function conGestioneErrori(azione, messaggioOk) {
  try {
    await azione();
    if (messaggioOk) mostraMessaggio(messaggioOk, "success");
  } catch (errore) {
    // I 4xx del backend arrivano qui come Error con messaggio leggibile.
    mostraMessaggio(errore.message, "danger");
  }
}

/** Ripristina un attributo esattamente al valore precedente. */
function ripristinaAttributo(elemento, nome, valorePrecedente) {
  if (valorePrecedente === null || valorePrecedente === undefined) {
    elemento.removeAttribute(nome);
  } else {
    elemento.setAttribute(nome, valorePrecedente);
  }
}

/** Individua il controllo associato a un errore backend, se riconoscibile. */
function trovaFocusErroreForm(form, errore, pulsanteInvio) {
  let campo = errore?.campo || null;
  if (!campo && typeof errore?.message === "string") {
    campo = errore.message.match(/(?:^|;\s*)([a-z_]+):/i)?.[1] || null;
  }

  if (campo && typeof form.elements?.namedItem === "function") {
    const trovato = form.elements.namedItem(campo);
    const controllo = trovato?.focus ? trovato : trovato?.[0];
    if (controllo?.focus) return controllo;
  }

  const controlloNonValido = form.querySelector?.(":invalid");
  return controlloNonValido?.focus ? controlloNonValido : pulsanteInvio;
}

/**
 * Esegue un invio asincrono con stato uniforme e transazionale per il form.
 * Una WeakMap impedisce richieste duplicate senza lasciare stato persistente.
 */
async function eseguiInvioForm({
  form,
  pulsante,
  testoCaricamento,
  azione,
  alSuccesso,
  alErrore,
  individuaFocusErrore = trovaFocusErroreForm,
}) {
  if (inviiFormInCorso.has(form)) return { stato: "ignorato" };

  const tokenInvio = {};
  const htmlOriginale = pulsante.innerHTML;
  const disabledOriginale = pulsante.disabled;
  const ariaBusyPulsanteOriginale = pulsante.getAttribute("aria-busy");
  const ariaBusyFormOriginale = form.getAttribute("aria-busy");
  let elementoFocusErrore = null;

  inviiFormInCorso.set(form, tokenInvio);
  pulsante.disabled = true;
  pulsante.setAttribute("aria-busy", "true");
  form.setAttribute("aria-busy", "true");
  pulsante.innerHTML =
    `<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>` +
    escapeHtml(testoCaricamento);

  try {
    const risultato = await azione();
    if (alSuccesso) await alSuccesso(risultato);
    return { stato: "successo", risultato };
  } catch (errore) {
    elementoFocusErrore = individuaFocusErrore(form, errore, pulsante);
    if (alErrore) {
      await alErrore(errore);
    } else {
      mostraMessaggio(errore.message, "danger");
    }
    return { stato: "errore", errore };
  } finally {
    if (inviiFormInCorso.get(form) === tokenInvio) {
      inviiFormInCorso.delete(form);
      pulsante.innerHTML = htmlOriginale;
      pulsante.disabled = disabledOriginale;
      ripristinaAttributo(pulsante, "aria-busy", ariaBusyPulsanteOriginale);
      ripristinaAttributo(form, "aria-busy", ariaBusyFormOriginale);
      elementoFocusErrore?.focus();
    }
  }
}

/** Applica validazione nativa e poi delega l'invio al gestore uniforme. */
function inviaForm(evento, opzioni) {
  evento.preventDefault();
  const form = evento.currentTarget;
  if (!form.checkValidity()) {
    form.reportValidity();
    return Promise.resolve({ stato: "non_valido" });
  }
  return eseguiInvioForm({
    ...opzioni,
    form,
    pulsante: form.querySelector('button[type="submit"]'),
  });
}

/** Evita l'iniezione di HTML quando si stampano dati dell'utente. */
function escapeHtml(valore) {
  if (valore === null || valore === undefined) return "";
  return String(valore)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

/** Normalizza una ricerca senza alterare il valore mostrato nel controllo. */
function normalizzaTestoRicerca(valore) {
  return String(valore ?? "")
    .trim()
    .toLocaleLowerCase("it-IT")
    .replace(/\s+/g, " ");
}

/** Considera l'intervallo date un solo filtro, anche quando ha due estremi. */
function contaFiltriVisiteAttivi(criteri = {}) {
  const statoAttivo = Boolean(String(criteri.stato ?? "").trim());
  const testoAttivo = Boolean(normalizzaTestoRicerca(criteri.testo));
  const intervalloAttivo = Boolean(
    String(criteri.dataIniziale ?? "").trim() || String(criteri.dataFinale ?? "").trim()
  );
  return Number(statoAttivo) + Number(testoAttivo) + Number(intervalloAttivo);
}

/** Conta separatamente le date soltanto per il badge del pannello mobile. */
function contaDateVisiteAttive(criteri = {}) {
  return [criteri.dataIniziale, criteri.dataFinale]
    .filter((valore) => Boolean(String(valore ?? "").trim())).length;
}

function descriviFiltriVisiteAttivi(numero) {
  if (numero === 0) return "Nessun filtro attivo";
  return numero === 1 ? "1 filtro attivo" : `${numero} filtri attivi`;
}

/** Stato puro del pannello filtri, condiviso da rendering e test Node. */
function creaStatoInterfacciaFiltriVisite(
  criteri,
  validazione,
  altriFiltriAperti = false
) {
  const numeroFiltriAttivi = contaFiltriVisiteAttivi(criteri);
  const numeroDateAttive = contaDateVisiteAttive(criteri);
  const valido = Boolean(validazione?.valido);
  return {
    numeroFiltriAttivi,
    numeroDateAttive,
    resetDisabilitato: numeroFiltriAttivi === 0,
    altriFiltriAperti: numeroDateAttive > 0 || !valido || Boolean(altriFiltriAperti),
    mostraConteggioRisultati: valido,
    mostraStatoVuoto: valido,
    numeroMessaggiErrore: valido ? 0 : 1,
    messaggioErrore: valido ? "" : String(validazione?.messaggio ?? ""),
  };
}

/** Determina l'apertura del form mobile senza leggere o modificare il DOM. */
function calcolaPrenotazioneMobileAperta({
  azione = "mantieni",
  aperta = false,
  contieneValori = false,
  errore = false,
} = {}) {
  if (azione === "cta" || azione === "errore") return true;
  if (azione === "successo") return false;
  if (azione === "bottom") return Boolean(contieneValori || errore);
  if (azione === "toggle") return !aperta;
  return Boolean(aperta);
}

/** Crea una descrizione breve usando gli stessi valori mostrati nel grafico. */
function creaRiepilogoCategorie(titolo, elementi = [], massimoElementi = 10) {
  const validi = elementi
    .map((elemento) => ({
      etichetta: String(elemento?.etichetta ?? "").trim(),
      valore: Number(elemento?.valore ?? 0),
    }))
    .filter((elemento) => elemento.etichetta && Number.isFinite(elemento.valore));
  if (validi.length === 0) return `Grafico ${titolo}. Nessun dato disponibile.`;

  const visibili = validi.slice(0, massimoElementi);
  const parti = visibili.map((elemento) => `${elemento.etichetta} ${elemento.valore}`);
  if (validi.length > visibili.length) {
    parti.push(`e altre ${validi.length - visibili.length} categorie`);
  }
  return `Grafico ${titolo}. ${parti.join(", ")}.`;
}

/** Ordina cronologicamente una copia dei dati e ne genera il riepilogo. */
function creaRiepilogoTemporale(elementi = [], massimoElementi = 12) {
  const ordinati = [...elementi].sort((a, b) =>
    String(a?.periodo ?? "").localeCompare(String(b?.periodo ?? ""), "it")
  );
  return creaRiepilogoCategorie(
    "Andamento visite per periodo",
    ordinati.map((elemento) => ({
      etichetta: elemento?.periodo,
      valore: elemento?.totale,
    })),
    massimoElementi
  );
}

function abbreviaEtichettaAsse(etichetta, lunghezzaMassima = 16) {
  const testo = String(etichetta ?? "");
  if (testo.length <= lunghezzaMassima) return testo;
  return `${testo.slice(0, Math.max(1, lunghezzaMassima - 1)).trimEnd()}…`;
}

/** Mantiene il testo originale nel tooltip anche se l'asse è abbreviato. */
function titoloTooltipCompleto(elementi = []) {
  return String(elementi[0]?.label ?? "");
}

/** Parametri puri usati sia da Chart.js sia dai test responsive. */
function configuraGraficoPerViewport(tipo, larghezza = 1024) {
  const mobile = Number(larghezza) < 768;
  const ciambella = tipo === "doughnut";
  return {
    mobile,
    maintainAspectRatio: !mobile,
    altezzaUtile: mobile ? (ciambella ? 265 : 230) : null,
    posizioneLegenda: mobile && ciambella ? "bottom" : "top",
    massimoTick: mobile ? 6 : null,
    lunghezzaEtichetta: mobile ? 16 : null,
  };
}

/** Sostituisce il riepilogo precedente senza aggiungere nuovi nodi o testo. */
function aggiornaTestoRiepilogo(elemento, testo) {
  if (!elemento) return false;
  elemento.textContent = testo;
  return true;
}

/** Verifica tutti i termini della ricerca, indipendentemente dal loro ordine. */
function contieneTerminiRicerca(valori, ricerca) {
  const criterio = normalizzaTestoRicerca(ricerca);
  if (!criterio) return true;
  const testo = normalizzaTestoRicerca(valori.filter(Boolean).join(" "));
  return criterio.split(" ").every((termine) => testo.includes(termine));
}

/** Filtra una copia logica dell'anagrafica Pazienti senza mutare la cache. */
function filtraPazienti(pazienti, ricerca) {
  return pazienti.filter((paziente) => contieneTerminiRicerca([
    paziente.nome,
    paziente.cognome,
    paziente.email,
    paziente.codice_fiscale,
    paziente.telefono,
  ], ricerca));
}

/** Filtra i Medici includendo specialità, albo e stato leggibile. */
function filtraMedici(medici, specialita, ricerca) {
  const criterio = normalizzaTestoRicerca(ricerca);
  const nomeSpecialita = new Map(specialita.map((voce) => [voce.id, voce.nome]));
  return medici.filter((medico) => {
    if (criterio === "attivo" && !medico.attivo) return false;
    if (["non attivo", "inattivo"].includes(criterio) && medico.attivo) return false;
    const stato = medico.attivo ? "attivo" : "non attivo inattivo";
    return contieneTerminiRicerca([
      medico.nome,
      medico.cognome,
      medico.email,
      nomeSpecialita.get(medico.id_specialita),
      medico.numero_albo,
      stato,
    ], criterio);
  });
}

/** Converte un valore date HTML in un istante locale verificato. */
function dataLocaleDaInput(valore, fineGiornata = false) {
  if (!valore) return null;
  const parti = /^(\d{4})-(\d{2})-(\d{2})$/.exec(valore);
  if (!parti) return null;
  const anno = Number(parti[1]);
  const mese = Number(parti[2]) - 1;
  const giorno = Number(parti[3]);
  const data = fineGiornata
    ? new Date(anno, mese, giorno, 23, 59, 59, 999)
    : new Date(anno, mese, giorno, 0, 0, 0, 0);
  if (
    data.getFullYear() !== anno
    || data.getMonth() !== mese
    || data.getDate() !== giorno
  ) return null;
  return data;
}

/** Valida e prepara un intervallo date inclusivo. */
function validaIntervalloDate(dataIniziale, dataFinale) {
  const inizio = dataLocaleDaInput(dataIniziale, false);
  const fine = dataLocaleDaInput(dataFinale, true);
  if (dataIniziale && !inizio) {
    return { valido: false, inizio: null, fine: null, messaggio: "Data iniziale non valida." };
  }
  if (dataFinale && !fine) {
    return { valido: false, inizio: null, fine: null, messaggio: "Data finale non valida." };
  }
  if (inizio && fine && inizio > fine) {
    return {
      valido: false,
      inizio,
      fine,
      messaggio: "La data iniziale non può essere successiva alla data finale.",
    };
  }
  return { valido: true, inizio, fine, messaggio: "" };
}

/** Filtra le visite con logica AND su stato, intervallo e testo. */
function filtraVisite(visite, criteri = {}, pazienti = [], medici = []) {
  const intervallo = validaIntervalloDate(criteri.dataIniziale, criteri.dataFinale);
  if (!intervallo.valido) return [];
  const pazientiPerId = new Map(pazienti.map((paziente) => [paziente.id, paziente]));
  const mediciPerId = new Map(medici.map((medico) => [medico.id, medico]));

  return visite.filter((visita) => {
    if (criteri.stato && visita.stato !== criteri.stato) return false;
    if (intervallo.inizio || intervallo.fine) {
      const dataVisita = new Date(visita.data_ora);
      if (Number.isNaN(dataVisita.getTime())) return false;
      if (intervallo.inizio && dataVisita < intervallo.inizio) return false;
      if (intervallo.fine && dataVisita > intervallo.fine) return false;
    }
    const paziente = pazientiPerId.get(visita.id_paziente);
    const medico = mediciPerId.get(visita.id_medico);
    return contieneTerminiRicerca([
      paziente?.nome,
      paziente?.cognome,
      medico?.nome,
      medico?.cognome,
      visita.motivo,
    ], criteri.testo);
  });
}

/** Produce un conteggio correttamente flesso per la UI e aria-live. */
function descriviNumeroRisultati(numero, singolare, plurale) {
  return `${numero} ${numero === 1 ? singolare : plurale}`;
}

/** Formatta una data/ora ISO in formato italiano leggibile. */
function formatDataOra(iso) {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("it-IT", {
    day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

/** Formatta una data (senza ora) in formato italiano. */
function formatData(iso) {
  if (!iso) return "–";
  return new Date(iso).toLocaleDateString("it-IT");
}

/** Separa data e ora per l'intestazione delle card visita su mobile. */
function partiDataOra(iso) {
  if (!iso) return { data: "–", ora: "–" };
  const valore = new Date(iso);
  if (Number.isNaN(valore.getTime())) return { data: "–", ora: "–" };
  return {
    data: valore.toLocaleDateString("it-IT"),
    ora: valore.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" }),
  };
}

/**
 * Calcola la data del consenso a partire dalla transizione effettiva.
 * L'istante corrente viene ricevuto come parametro per mantenere la funzione
 * pura e facilmente verificabile senza dipendere dall'orologio del browser.
 */
function calcolaDataConsenso(
  consensoIniziale,
  dataConsensoIniziale,
  consensoAttuale,
  istanteCorrente
) {
  if (consensoIniziale === consensoAttuale) {
    return consensoAttuale ? dataConsensoIniziale : null;
  }
  return consensoAttuale ? istanteCorrente : null;
}

/** Costruisce la chiave stabile cui appartiene una bozza di prenotazione. */
function creaChiaveContestoBozza(contesto) {
  return `${contesto.ruolo}:${contesto.soggettoId ?? ""}`;
}

/** Decide il reset soltanto tra due contesti stabili effettivamente diversi. */
function deveAzzerareBozzaVisita(precedente, successivo) {
  return Boolean(
    precedente?.inizializzato
    && creaChiaveContestoBozza(precedente) !== creaChiaveContestoBozza(successivo)
  );
}

/** Descrive i valori vuoti e il solo soggetto bloccato del nuovo contesto. */
function creaStatoBozzaVisitaVuota(contesto) {
  const soggettoId = contesto.soggettoId == null ? "" : String(contesto.soggettoId);
  return {
    idPaziente: contesto.ruolo === "paziente" ? soggettoId : "",
    idMedico: contesto.ruolo === "medico" ? soggettoId : "",
    dataOra: "",
    motivo: "",
  };
}

/**
 * Applica al form una bozza vuota senza modificarne lo stato aperto/chiuso.
 * Non effettua chiamate API e rimuove soltanto validazioni/stati temporanei.
 */
function applicaResetBozzaVisita(form, contesto, statoInterfaccia) {
  if (!form) return false;

  const statoVuoto = creaStatoBozzaVisitaVuota(contesto);
  const paziente = form.elements.namedItem("id_paziente");
  const medico = form.elements.namedItem("id_medico");
  const dataOra = form.elements.namedItem("data_ora");
  const motivo = form.elements.namedItem("motivo");

  form.reset();
  paziente.value = statoVuoto.idPaziente;
  medico.value = statoVuoto.idMedico;
  dataOra.value = statoVuoto.dataOra;
  motivo.value = statoVuoto.motivo;
  paziente.disabled = contesto.ruolo !== "medico";
  medico.disabled = contesto.ruolo === "medico";

  form.removeAttribute("aria-busy");
  for (const controllo of form.querySelectorAll("input, select, textarea, button")) {
    controllo.setCustomValidity?.("");
    controllo.classList?.remove("is-invalid", "was-validated");
    controllo.removeAttribute("aria-invalid");
    controllo.removeAttribute("aria-busy");
  }
  form.classList?.remove("was-validated");

  statoInterfaccia.errorePrenotazione = false;
  statoInterfaccia.chiaveContestoForm = creaChiaveContestoBozza(contesto);
  return true;
}

/** Una visita prenotata è effettuabile solo quando il suo orario è trascorso. */
function visitaPuoEssereEffettuata(visita, istanteCorrente = new Date()) {
  if (visita.stato !== "PRENOTATA") return false;
  const dataOraVisita = new Date(visita.data_ora);
  return !Number.isNaN(dataOraVisita.getTime()) && dataOraVisita <= istanteCorrente;
}

/** Restituisce una sezione sempre valida e deterministica per il ruolo. */
function sezioneValidaPerRuolo(ruolo, sezioneRichiesta) {
  const consentite = SEZIONI_PER_RUOLO[ruolo] || SEZIONI_PER_RUOLO.paziente;
  return consentite.includes(sezioneRichiesta) ? sezioneRichiesta : "dashboard";
}

/** Copia il contesto stabile senza condividere la lista dei soggetti. */
function copiaContesto(contesto) {
  return {
    ...contesto,
    soggetti: [...contesto.soggetti],
  };
}

/**
 * Coordina transizioni asincrone con semantica "vince l'ultima richiesta".
 * Le dipendenze sono iniettate per rendere verificabile la transazione senza DOM.
 */
function creaGestoreCambioContesto({
  leggiStabile,
  prepara,
  applica,
  ripristina,
  impostaCaricamento,
  segnalaErrore,
}) {
  let sequenza = 0;

  return async function eseguiCambio(richiesta) {
    const tentativo = ++sequenza;
    const precedente = copiaContesto(leggiStabile());
    impostaCaricamento(true, richiesta);

    try {
      const preparato = await prepara(richiesta, precedente);
      if (tentativo !== sequenza) return { stato: "obsoleto" };

      applica(preparato);
      return { stato: "applicato" };
    } catch (errore) {
      if (tentativo !== sequenza) return { stato: "obsoleto" };

      ripristina(precedente);
      segnalaErrore(errore);
      return { stato: "errore", errore };
    } finally {
      // Un tentativo vecchio non deve riabilitare i controlli del successivo.
      if (tentativo === sequenza) impostaCaricamento(false, richiesta);
    }
  };
}

/** Voci ordinate e consentite per la navigazione del ruolo indicato. */
function vociNavigazionePerRuolo(ruolo) {
  const sezioni = SEZIONI_PER_RUOLO[ruolo] || SEZIONI_PER_RUOLO.paziente;
  return sezioni.map((sezione) => ({ sezione, etichetta: VOCI_NAVIGAZIONE[sezione] }));
}

/** Stato accessibile delle voci, con fallback alla Dashboard se necessario. */
function statoNavigazionePerRuolo(ruolo, sezioneRichiesta) {
  const sezioneAttiva = sezioneValidaPerRuolo(ruolo, sezioneRichiesta);
  return vociNavigazionePerRuolo(ruolo).map((voce) => ({
    ...voce,
    attiva: voce.sezione === sezioneAttiva,
    ariaCurrent: voce.sezione === sezioneAttiva ? "page" : null,
  }));
}

/** Cognome e iniziale sono compatti ma restano riconoscibili su smartphone. */
function nomeCompattoSoggetto(soggetto) {
  if (!soggetto) return "Nessun soggetto";
  const cognome = (soggetto.cognome || "").trim();
  const inizialeNome = (soggetto.nome || "").trim().charAt(0);
  return `${cognome}${inizialeNome ? ` ${inizialeNome}.` : ""}`.trim() || "Soggetto";
}

/** Sposta un nodo solo quando la destinazione effettiva cambia. */
function spostaElementoInContenitore(elemento, destinazione) {
  if (elemento.parentElement === destinazione) return false;
  destinazione.append(elemento);
  return true;
}

/** Riposiziona un nodo subito dopo un segnaposto desktop, senza duplicarlo. */
function spostaElementoDopo(elemento, segnaposto) {
  if (segnaposto.nextElementSibling === elemento) return false;
  segnaposto.after(elemento);
  return true;
}

/** Collega una sola volta i listener delle navigazioni desktop e mobile. */
function collegaNavigazioneUnaVolta(elementi, callback) {
  let collegati = 0;
  for (const elemento of elementi) {
    if (elementiNavigazioneCollegati.has(elemento)) continue;
    elemento.addEventListener("click", () => callback(elemento.dataset.sezione, elemento));
    elementiNavigazioneCollegati.add(elemento);
    collegati += 1;
  }
  return collegati;
}

/** Collega una sola volta la reazione al passaggio fra breakpoint. */
function collegaMediaQueryUnaVolta(mediaQuery, callback) {
  if (mediaQueryCollegate.has(mediaQuery)) return false;
  mediaQuery.addEventListener("change", callback);
  mediaQueryCollegate.add(mediaQuery);
  return true;
}

/** Mantiene esplicito lo stato aperto/chiuso del pulsante hamburger. */
function impostaStatoEspanso(pulsante, espanso) {
  pulsante.setAttribute("aria-expanded", espanso ? "true" : "false");
}

/** Popola una <select> con un placeholder e una lista di opzioni. */
function popolaSelect(select, elementi, valore, etichetta, placeholder) {
  select.innerHTML = `<option value="">${placeholder}</option>`;
  for (const el of elementi) {
    const opt = document.createElement("option");
    opt.value = valore(el);
    opt.textContent = etichetta(el);
    select.appendChild(opt);
  }
}

/** Trova un elemento in cache per id. */
const trovaPaziente = (id) => cachePazienti.find((p) => p.id === id);
const trovaMedico = (id) => cacheMedici.find((m) => m.id === id);
const trovaSpecialita = (id) => cacheSpecialita.find((s) => s.id === id);
const trovaVisita = (id) => cacheVisite.find((v) => v.id === id);

/** Nome leggibile del soggetto impersonato ("Cognome Nome"), o null. */
function nomeSoggetto() {
  const elenco = ruoloCorrente === "medico" ? cacheMedici : cachePazienti;
  const soggetto = elenco.find((x) => x.id === soggettoCorrente);
  return soggetto ? `${soggetto.cognome} ${soggetto.nome}` : null;
}

/** Iniziali "CN" (cognome + nome) per l'avatar di una persona. */
function iniziali(nome, cognome) {
  const c = (cognome || "").trim();
  const n = (nome || "").trim();
  return ((c[0] || "") + (n[0] || "")).toUpperCase() || "?";
}

/** Cella "persona": avatar con iniziali, nome in evidenza ed email sotto. */
function cellaPersona(nome, cognome, email) {
  return `
    <div class="persona">
      <span class="avatar" aria-hidden="true">${escapeHtml(iniziali(nome, cognome))}</span>
      <span class="persona-testo">
        <span class="persona-nome">${escapeHtml(cognome)} ${escapeHtml(nome)}</span>
        <span class="persona-email">${escapeHtml(email)}</span>
      </span>
    </div>`;
}

/** Nome completo coerente per testi e nomi accessibili delle azioni. */
function nomeCompletoPersona(persona) {
  if (!persona) return "Soggetto non disponibile";
  return `${persona.cognome || ""} ${persona.nome || ""}`.trim() || "Soggetto non disponibile";
}

/** Celle semantiche della tabella Pazienti, riusate come card solo via CSS mobile. */
function creaCellePaziente(paziente) {
  const nomeCompleto = nomeCompletoPersona(paziente);
  const nomeAccessibile = escapeHtml(nomeCompleto);
  const consenso = paziente.consenso_privacy
    ? `<span class="pill pill-effettuata">
         <span class="testo-tabella-desktop">Sì</span>
         <span class="testo-card-mobile">Consenso prestato</span>
       </span>`
    : `<span class="pill pill-neutro">
         <span class="testo-tabella-desktop">No</span>
         <span class="testo-card-mobile">Consenso non prestato</span>
       </span>`;

  return `
    <td class="cella-identita" data-label="Paziente" headers="intestazione-paziente">
      ${cellaPersona(paziente.nome, paziente.cognome, paziente.email)}
    </td>
    <td class="dato-secondario" data-label="Codice fiscale" headers="intestazione-paziente-cf">${escapeHtml(paziente.codice_fiscale)}</td>
    <td data-label="Data di nascita" headers="intestazione-paziente-nascita">${formatData(paziente.data_nascita)}</td>
    <td class="dato-secondario" data-label="Telefono" headers="intestazione-paziente-telefono">${escapeHtml(paziente.telefono) || "–"}</td>
    <td data-label="Consenso privacy" headers="intestazione-paziente-consenso">${consenso}</td>
    <td class="text-end cella-azioni" data-label="Azioni" headers="intestazione-paziente-azioni">
      <div class="azioni-riga-card">
        <button class="btn btn-sm btn-azione solo-medico" data-azione="modifica" data-id="${escapeHtml(paziente.id)}" title="Modifica ${nomeAccessibile}" aria-label="Modifica ${nomeAccessibile}">
          <i class="bi bi-pencil" aria-hidden="true"></i><span class="testo-card-mobile">Modifica</span>
        </button>
        <button class="btn btn-sm btn-azione btn-azione-negativa solo-medico" data-azione="elimina" data-id="${escapeHtml(paziente.id)}" title="Elimina ${nomeAccessibile}" aria-label="Elimina ${nomeAccessibile}">
          <i class="bi bi-trash" aria-hidden="true"></i><span class="testo-card-mobile">Elimina</span>
        </button>
      </div>
    </td>`;
}

/** Celle semantiche della tabella Medici, riusate come card solo via CSS mobile. */
function creaCelleMedico(medico, specialita) {
  const nomeCompleto = nomeCompletoPersona(medico);
  const nomeAccessibile = escapeHtml(nomeCompleto);
  const pulsanteDisattiva = medico.attivo
    ? `<button class="btn btn-sm btn-azione solo-medico" data-azione="disattiva" data-id="${escapeHtml(medico.id)}" title="Disattiva ${nomeAccessibile}" aria-label="Disattiva ${nomeAccessibile}">
         <i class="bi bi-person-dash" aria-hidden="true"></i> Disattiva
       </button>`
    : "";
  const stato = medico.attivo
    ? '<span class="pill pill-effettuata">Attivo</span>'
    : '<span class="pill pill-neutro">Non attivo</span>';

  return `
    <td class="cella-identita" data-label="Medico" headers="intestazione-medico">
      ${cellaPersona(medico.nome, medico.cognome, medico.email)}
    </td>
    <td data-label="Specialità" headers="intestazione-medico-specialita">${escapeHtml(specialita?.nome || "?")}</td>
    <td class="dato-secondario" data-label="Numero d'albo" headers="intestazione-medico-albo">${escapeHtml(medico.numero_albo)}</td>
    <td data-label="Stato" headers="intestazione-medico-stato">${stato}</td>
    <td class="text-end cella-azioni" data-label="Azioni" headers="intestazione-medico-azioni">
      <div class="azioni-riga-card">
        <button class="btn btn-sm btn-azione solo-medico" data-azione="modifica" data-id="${escapeHtml(medico.id)}" title="Modifica ${nomeAccessibile}" aria-label="Modifica ${nomeAccessibile}">
          <i class="bi bi-pencil" aria-hidden="true"></i><span class="testo-card-mobile">Modifica</span>
        </button>
        ${pulsanteDisattiva}
      </div>
    </td>`;
}

/** Azioni visita dipendenti dal ruolo e dallo stato, senza effetti collaterali. */
function creaAzioniVisita(visita, paziente, ruolo, istanteCorrente) {
  const nessunaAzione = `
    <span class="testo-tabella-desktop text-muted small">–</span>
    <span class="testo-card-mobile testo-nessuna-azione">Nessuna azione disponibile</span>`;
  if (ruolo !== "medico" || visita.stato !== "PRENOTATA") return nessunaAzione;

  const nomePaziente = nomeCompletoPersona(paziente);
  const riferimento = `${nomePaziente} del ${formatDataOra(visita.data_ora)}`;
  const riferimentoAccessibile = escapeHtml(riferimento);
  const puoEffettuare = visitaPuoEssereEffettuata(visita, istanteCorrente);
  const motivoDisabilitazione =
    "Effettua sarà disponibile soltanto dopo l'orario della visita.";
  const pulsanteEffettua = puoEffettuare
    ? `<button type="button" class="btn btn-sm btn-azione btn-azione-positiva solo-medico" data-azione="effettua" data-id="${escapeHtml(visita.id)}" aria-label="Effettua visita di ${riferimentoAccessibile}"><i class="bi bi-check-lg me-1" aria-hidden="true"></i>Effettua</button>`
    : `<span class="azione-disabilitata" title="${motivoDisabilitazione}">
         <button type="button" class="btn btn-sm btn-azione btn-azione-positiva solo-medico" disabled aria-disabled="true" aria-label="Effettua visita di ${riferimentoAccessibile} non disponibile. ${motivoDisabilitazione}"><i class="bi bi-check-lg me-1" aria-hidden="true"></i>Effettua</button>
       </span>`;

  return `${pulsanteEffettua}
    <button type="button" class="btn btn-sm btn-azione btn-azione-negativa solo-medico" data-azione="annulla" data-id="${escapeHtml(visita.id)}" aria-label="Annulla visita di ${riferimentoAccessibile}"><i class="bi bi-x-lg me-1" aria-hidden="true"></i>Annulla</button>`;
}

/** Celle semantiche della tabella Visite per entrambi i ruoli. */
function creaCelleVisita(
  visita,
  paziente,
  medico,
  ruolo,
  istanteCorrente = new Date()
) {
  const dataOra = partiDataOra(visita.data_ora);
  const azioni = creaAzioniVisita(visita, paziente, ruolo, istanteCorrente);
  return `
    <td class="cella-data-visita" data-label="Data e ora" headers="intestazione-visita-data">
      <span class="testo-tabella-desktop">${formatDataOra(visita.data_ora)}</span>
      <span class="testo-card-mobile data-ora-card"><strong>${dataOra.data}</strong><span>ore ${dataOra.ora}</span></span>
    </td>
    <td class="cella-paziente" data-label="Paziente" headers="intestazione-visita-paziente">${escapeHtml(nomeCompletoPersona(paziente))}</td>
    <td class="cella-medico" data-label="Medico" headers="intestazione-visita-medico">${escapeHtml(nomeCompletoPersona(medico))}</td>
    <td class="cella-motivo" data-label="Motivo" headers="intestazione-visita-motivo">${escapeHtml(visita.motivo) || "–"}</td>
    <td class="cella-stato-visita" data-label="Stato" headers="intestazione-visita-stato"><span class="${BADGE_STATO[visita.stato]}">${escapeHtml(visita.stato)}</span></td>
    <td class="text-end cella-azioni" data-label="Azioni" headers="intestazione-visita-azioni"><div class="azioni-riga-card">${azioni}</div></td>`;
}

/** Riga di "stato vuoto": messaggio garbato con icona tenue, al centro. */
function rigaVuota(colonne, testo, icona = "bi-inbox") {
  return `
    <tr class="riga-vuota">
      <td colspan="${colonne}">
        <div class="vuoto"><i class="bi ${icona}"></i><span>${escapeHtml(testo)}</span></div>
      </td>
    </tr>`;
}

// ---------------------------------------------------------------------------
// Controllo accessi — SIMULAZIONE LATO CLIENT.
//
// ATTENZIONE: questa NON è una vera autenticazione, e nemmeno una vera
// autorizzazione. Ruolo e soggetto impersonato sono scelti da due tendine, e
// ogni restrizione (sezioni nascoste, filtro delle visite e dei referti per
// soggetto, campi bloccati nei form) è applicata *solo* nel browser, a scopo
// dimostrativo del concetto di controllo accessi in ambito sanitario.
//
// In particolare il filtraggio dei dati è puramente cosmetico: il backend
// espone comunque GET /visite e GET /referti senza restrizioni, quindi i dati
// di tutti i pazienti transitano dalla rete e sono leggibili con gli strumenti
// per sviluppatori del browser. Un sistema reale (conforme al GDPR) imporrebbe
// login, token e filtraggio *lato server*, restituendo al paziente solo le
// proprie righe: qui il backend, per scelta di progetto, resta invariato.
// ---------------------------------------------------------------------------

/** Visite di competenza del soggetto impersonato (filtro lato client). */
function visiteDelSoggetto() {
  if (soggettoCorrente === null) return [];
  return ruoloCorrente === "medico"
    ? cacheVisite.filter((v) => v.id_medico === soggettoCorrente)
    : cacheVisite.filter((v) => v.id_paziente === soggettoCorrente);
}

/** Sincronizza menu desktop e bottom navigation da un solo stato applicativo. */
function sincronizzaNavigazione() {
  const stati = statoNavigazionePerRuolo(ruoloCorrente, sezioneCorrente);
  const consentite = new Set(stati.map((voce) => voce.sezione));
  const navigazioneMobile = document.getElementById("navigazioneMobile");
  navigazioneMobile.dataset.ruolo = ruoloCorrente;

  document.querySelectorAll("#menu [data-sezione], #navigazioneMobile [data-sezione]")
    .forEach((elemento) => {
      const consentita = consentite.has(elemento.dataset.sezione);
      const attiva = elemento.dataset.sezione === sezioneCorrente && consentita;
      elemento.classList.toggle("d-none", !consentita);
      elemento.classList.toggle("attivo", attiva);
      if (attiva) elemento.setAttribute("aria-current", "page");
      else elemento.removeAttribute("aria-current");
    });
}

/** Chiude l'offcanvas solo se esiste un'istanza attualmente aperta. */
function chiudiOffcanvasMobile() {
  const elemento = document.getElementById("offcanvasContesto");
  const istanza = bootstrap.Offcanvas.getInstance(elemento);
  if (istanza) istanza.hide();
}

/** Sposta le istanze DOM condivise fra desktop e offcanvas. */
function configuraShellPerViewport(mobile) {
  const controlli = document.getElementById("controlliContesto");
  const identita = document.getElementById("identitaCompleta");
  const contesto = document.getElementById("contestoSidebar");

  if (mobile) {
    spostaElementoInContenitore(controlli, document.getElementById("destinazioneControlliMobile"));
    spostaElementoInContenitore(identita, document.getElementById("destinazioneIdentitaMobile"));
    spostaElementoInContenitore(contesto, document.getElementById("destinazioneContestoMobile"));
  } else {
    chiudiOffcanvasMobile();
    spostaElementoDopo(controlli, document.getElementById("segnapostoControlliDesktop"));
    spostaElementoDopo(identita, document.getElementById("segnapostoIdentitaDesktop"));
    spostaElementoDopo(contesto, document.getElementById("segnapostoContestoDesktop"));
  }
  sincronizzaNavigazione();
}

/** Inizializza relocation e accessibilità dell'offcanvas una sola volta. */
function inizializzaShellResponsiva() {
  const mediaQuery = window.matchMedia("(max-width: 767.98px)");
  configuraShellPerViewport(mediaQuery.matches);
  collegaMediaQueryUnaVolta(mediaQuery, (evento) => configuraShellPerViewport(evento.matches));

  const offcanvas = document.getElementById("offcanvasContesto");
  const toggle = document.getElementById("menuMobileToggle");
  offcanvas.addEventListener("show.bs.offcanvas", (evento) => {
    if (document.querySelector(".modal.show")) {
      evento.preventDefault();
      return;
    }
    impostaStatoEspanso(toggle, true);
  });
  offcanvas.addEventListener("shown.bs.offcanvas", () => {
    const primoControllo = offcanvas.querySelector(
      ".offcanvas-body select:not(:disabled), .offcanvas-body button:not(:disabled)"
    );
    primoControllo?.focus({ preventScroll: true });
  });
  offcanvas.addEventListener("hidden.bs.offcanvas", () => {
    impostaStatoEspanso(toggle, false);
    if (toggle.offsetParent !== null) toggle.focus({ preventScroll: true });
  });
}

/**
 * Applica al DOM i permessi del ruolo corrente: visibilità degli elementi
 * riservati, voci di menu accessibili e testo esplicativo nella barra laterale.
 */
function aggiornaPermessiRuolo() {
  const isMedico = ruoloCorrente === "medico";

  // Mostra/nasconde gli elementi riservati a ciascun ruolo.
  document.querySelectorAll(".solo-medico").forEach((el) => el.classList.toggle("d-none", !isMedico));
  document.querySelectorAll(".solo-paziente").forEach((el) => el.classList.toggle("d-none", isMedico));

  document.getElementById("etichettaSoggetto").textContent = isMedico ? "Medico:" : "Paziente:";
  sincronizzaNavigazione();

  // La scheda utente nell'header, la nota breve e il contesto della sidebar
  // sono aggiornati separatamente da aggiornaSidebar().
}

/**
 * Aggiorna la scheda utente nell'header e i contenuti dinamici della sidebar
 * (nota di ruolo e scheda di contesto) in base al soggetto selezionato.
 *
 * La parte statica (avatar, nome, etichette) è resa subito; la scheda di
 * contesto richiede l'elenco delle visite e viene completata dopo il fetch.
 * È tollerante agli errori di rete: la sidebar è puramente informativa e non
 * deve bloccare il resto dell'interfaccia.
 */
async function aggiornaSidebar(usaCache = false) {
  const versioneRichiesta = versioneContesto;
  try {
    const isMedico = ruoloCorrente === "medico";
    const elenco = isMedico ? cacheMedici : cachePazienti;
    const soggetto = elenco.find((x) => x.id === soggettoCorrente) || null;

    // --- Scheda utente nell'header (avatar + nome + ruolo). ---
    const avatar = document.getElementById("headerAvatar");
    const nomeEl = document.getElementById("headerNome");
    const ruoloEl = document.getElementById("headerRuolo");
    if (soggetto) {
      avatar.textContent = iniziali(soggetto.nome, soggetto.cognome);
      nomeEl.textContent = `${soggetto.cognome} ${soggetto.nome}`;
      if (isMedico) {
        const spec = trovaSpecialita(soggetto.id_specialita);
        ruoloEl.textContent = spec ? `Medico · ${spec.nome}` : "Medico";
      } else {
        ruoloEl.textContent = "Paziente";
      }
    } else {
      avatar.textContent = "–";
      nomeEl.textContent = "Nessun soggetto";
      ruoloEl.textContent = isMedico ? "Medico" : "Paziente";
    }

    const nomeCompleto = soggetto
      ? `${soggetto.cognome} ${soggetto.nome}`
      : "Nessun soggetto";
    const descrizioneIdentita = `${nomeCompleto}, ${ruoloEl.textContent}`;
    document.getElementById("identitaCompleta").setAttribute("aria-label", descrizioneIdentita);
    document.getElementById("mobileAvatar").textContent = soggetto
      ? iniziali(soggetto.nome, soggetto.cognome)
      : "–";
    const nomeMobile = document.getElementById("mobileNome");
    nomeMobile.textContent = nomeCompattoSoggetto(soggetto);
    nomeMobile.title = nomeCompleto;
    document.getElementById("identitaMobile").setAttribute("aria-label", descrizioneIdentita);

    // --- Pulsante d'azione e nota breve nella sidebar. ---
    document.getElementById("sidebarAzioneTesto").textContent = isMedico
      ? "Nuova visita"
      : "Prenota visita";
    document.getElementById("infoRuolo").textContent = !soggetto
      ? "Nessun soggetto disponibile."
      : isMedico
        ? "Gestisci la tua agenda e le anagrafiche."
        : "Consulti le tue visite e prenoti a tuo nome.";

    // --- Scheda di contesto nella sidebar (dipende dalle visite). ---
    const titoloEl = document.getElementById("sidebarSchedaTitolo");
    const corpoEl = document.getElementById("sidebarSchedaCorpo");
    titoloEl.textContent = isMedico ? "Da effettuare" : "Prossimo appuntamento";
    if (!soggetto) {
      corpoEl.innerHTML = '<span class="text-muted">Nessun soggetto selezionato.</span>';
      return;
    }

    // Le liste (GET non filtrate lato server) valgono per qualunque soggetto:
    // le si aggiorna qui così la scheda resta coerente a ogni cambio.
    if (!usaCache) {
      const [visite, pazienti, medici] = await Promise.all([
        api.listaVisite(),
        api.listaPazienti(),
        api.listaMedici(),
      ]);
      if (versioneRichiesta !== versioneContesto) return;
      [cacheVisite, cachePazienti, cacheMedici] = [visite, pazienti, medici];
    }

    const adesso = new Date();
    const mie = visiteDelSoggetto();

    if (isMedico) {
      // "Da effettuare": quante visite prenotate ha il medico e la prossima.
      const prenotate = mie
        .filter((v) => v.stato === "PRENOTATA")
        .sort((a, b) => a.data_ora.localeCompare(b.data_ora));
      const prossima = prenotate.find((v) => new Date(v.data_ora) >= adesso) || prenotate[0];
      if (prenotate.length === 0) {
        corpoEl.innerHTML = '<span class="text-muted">Nessuna visita da effettuare.</span>';
      } else {
        const paz = prossima ? trovaPaziente(prossima.id_paziente) : null;
        corpoEl.innerHTML =
          `<div class="sidebar-conteggio">${prenotate.length}</div>` +
          '<div class="dato-secondario mb-2">visite prenotate</div>' +
          (prossima
            ? '<div class="sidebar-prossima">' +
              `<span class="data">${formatDataOra(prossima.data_ora)}</span>` +
              `<span>${paz ? escapeHtml(paz.cognome + " " + paz.nome) : "?"}</span>` +
              "</div>"
            : "");
      }
    } else {
      // "Prossimo appuntamento": la prenotata più vicina del paziente.
      const future = mie
        .filter((v) => v.stato === "PRENOTATA" && new Date(v.data_ora) >= adesso)
        .sort((a, b) => a.data_ora.localeCompare(b.data_ora));
      const prossima = future[0];
      if (!prossima) {
        corpoEl.innerHTML = '<span class="text-muted">Nessuna visita in programma.</span>';
      } else {
        const med = trovaMedico(prossima.id_medico);
        corpoEl.innerHTML =
          '<div class="sidebar-prossima">' +
          `<span class="data">${formatDataOra(prossima.data_ora)}</span>` +
          `<span>Dott. ${med ? escapeHtml(med.cognome + " " + med.nome) : "?"}</span>` +
          (prossima.motivo ? `<span class="dato-secondario">${escapeHtml(prossima.motivo)}</span>` : "") +
          "</div>";
      }
    }
  } catch (errore) {
    // Errore di rete: si lascia la sidebar nel suo stato precedente.
  }
}

/** Carica in variabili locali tutti i dati necessari al contesto richiesto. */
async function caricaDatiContesto(ruolo, sezione) {
  const [pazienti, medici, specialita, visite, referti] = await Promise.all([
    api.listaPazienti(),
    api.listaMedici(),
    api.listaSpecialita(),
    api.listaVisite(),
    api.listaReferti(),
  ]);

  let statistiche = cacheStatisticheDashboard;
  if (ruolo === "medico" && sezione === "dashboard") {
    const [perSpecialita, perStato, perMedico, perPeriodo] = await Promise.all([
      api.statVisitePerSpecialita(),
      api.statVisitePerStato(),
      api.statVisitePerMedico(),
      api.statVisitePerPeriodo(),
    ]);
    statistiche = { perSpecialita, perStato, perMedico, perPeriodo };
  }

  return { pazienti, medici, specialita, visite, referti, statistiche };
}

/** Aggiorna insieme le cache globali a partire da un pacchetto già completo. */
function applicaDatiContesto(dati) {
  cachePazienti = dati.pazienti;
  cacheMedici = dati.medici;
  cacheSpecialita = dati.specialita;
  cacheVisite = dati.visite;
  cacheReferti = dati.referti;
  cacheStatisticheDashboard = dati.statistiche;
}

/** Sincronizza i due select esclusivamente con un contesto già stabile. */
function sincronizzaSelettoriContesto(contesto) {
  const ruoloSelect = document.getElementById("selettoreRuolo");
  const soggettoSelect = document.getElementById("selettoreSoggetto");
  ruoloSelect.value = contesto.ruolo;
  soggettoSelect.innerHTML = "";

  for (const soggetto of contesto.soggetti) {
    const opt = document.createElement("option");
    opt.value = soggetto.id;
    opt.textContent = `${soggetto.cognome} ${soggetto.nome}`;
    soggettoSelect.appendChild(opt);
  }
  soggettoSelect.value = contesto.soggettoId ?? "";
}

/** Riflette i criteri correnti nei controlli senza avviare alcun caricamento. */
function sincronizzaControlliFiltri() {
  if (typeof document === "undefined") return;
  document.getElementById("ricercaPazienti").value = criteriLocali.pazienti.testo;
  document.getElementById("ricercaMedici").value = criteriLocali.medici.testo;
  document.getElementById("filtroVisiteStato").value = criteriLocali.visite.stato;
  document.getElementById("filtroVisiteDataIniziale").value = criteriLocali.visite.dataIniziale;
  document.getElementById("filtroVisiteDataFinale").value = criteriLocali.visite.dataFinale;
  document.getElementById("filtroVisiteTesto").value = criteriLocali.visite.testo;
}

/** Azzera i filtri soltanto dopo un cambio ruolo/soggetto riuscito. */
function azzeraFiltriContesto() {
  criteriLocali.pazienti.testo = "";
  criteriLocali.medici.testo = "";
  Object.assign(criteriLocali.visite, {
    stato: "",
    dataIniziale: "",
    dataFinale: "",
    testo: "",
  });
  statoControlliVisiteMobile.altriFiltriAperti = false;
  sincronizzaControlliFiltri();
}

/** Disabilita i controlli e comunica in modo accessibile il cambio in corso. */
function impostaStatoCambioContesto(inCorso, richiesta) {
  const ruoloSelect = document.getElementById("selettoreRuolo");
  const soggettoSelect = document.getElementById("selettoreSoggetto");
  const contenitore = document.querySelector(".navbar-controlli");

  ruoloSelect.disabled = inCorso;
  soggettoSelect.disabled = inCorso || contestoStabile.soggetti.length === 0;
  for (const elemento of [ruoloSelect, soggettoSelect, contenitore]) {
    if (!elemento) continue;
    if (inCorso) elemento.setAttribute("aria-busy", "true");
    else elemento.removeAttribute("aria-busy");
  }

  if (!inCorso && richiesta.controllo?.isConnected) {
    window.setTimeout(() => richiesta.controllo.focus({ preventScroll: true }), 0);
  }
}

/** Prepara il contesto richiesto senza mutare stato applicativo o DOM stabile. */
async function preparaCambioContesto(richiesta, precedente) {
  const ruolo = richiesta.tipo === "ruolo" ? richiesta.ruolo : precedente.ruolo;
  if (!SEZIONI_PER_RUOLO[ruolo]) throw new Error("Ruolo non valido.");

  const sezione = sezioneValidaPerRuolo(ruolo, precedente.sezione);
  const dati = await caricaDatiContesto(ruolo, sezione);
  const soggetti = ruolo === "medico"
    ? dati.medici.filter((medico) => medico.attivo)
    : dati.pazienti;

  let soggettoId;
  if (richiesta.tipo === "soggetto") {
    soggettoId = Number(richiesta.soggettoId);
    if (!soggetti.some((soggetto) => soggetto.id === soggettoId)) {
      throw new Error("Il soggetto selezionato non è più disponibile.");
    }
  } else {
    const precedenteAncoraValido = ruolo === precedente.ruolo
      && soggetti.some((soggetto) => soggetto.id === precedente.soggettoId);
    soggettoId = precedenteAncoraValido
      ? precedente.soggettoId
      : (soggetti[0]?.id ?? null);
  }

  return {
    ruolo,
    soggettoId,
    sezione,
    soggetti,
    dati,
    inizializzato: true,
  };
}

/** Commit unico: solo dati completi possono diventare il contesto visibile. */
function applicaContestoPreparato(contesto) {
  const ruoloCambiato = contestoStabile.inizializzato
    && contestoStabile.ruolo !== contesto.ruolo;
  const contestoCambiato = !contestoStabile.inizializzato
    || contestoStabile.ruolo !== contesto.ruolo
    || contestoStabile.soggettoId !== contesto.soggettoId;
  const azzeraBozzaVisita = deveAzzerareBozzaVisita(contestoStabile, contesto);
  applicaDatiContesto(contesto.dati);
  ruoloCorrente = contesto.ruolo;
  soggettoCorrente = contesto.soggettoId;
  sezioneCorrente = contesto.sezione;
  contestoStabile = copiaContesto(contesto);
  versioneContesto += 1;

  if (contestoCambiato) azzeraFiltriContesto();
  if (azzeraBozzaVisita) {
    applicaResetBozzaVisita(
      document.getElementById("formVisita"),
      contestoStabile,
      statoControlliVisiteMobile
    );
  }
  sincronizzaSelettoriContesto(contestoStabile);
  aggiornaPermessiRuolo();
  mostraSezione(contestoStabile.sezione, true);
  aggiornaSidebar(true);
  if (ruoloCambiato) chiudiOffcanvasMobile();
}

/** Ripristina select e stato applicativo dall'ultimo snapshot stabile. */
function ripristinaContesto(precedente) {
  contestoStabile = copiaContesto(precedente);
  ruoloCorrente = precedente.ruolo;
  soggettoCorrente = precedente.soggettoId;
  sezioneCorrente = precedente.sezione;
  sincronizzaSelettoriContesto(precedente);

  if (precedente.inizializzato && precedente.dati) {
    applicaDatiContesto(precedente.dati);
    versioneContesto += 1;
    aggiornaPermessiRuolo();
    mostraSezione(precedente.sezione, true);
    aggiornaSidebar(true);
  }
}

const eseguiCambioContesto = creaGestoreCambioContesto({
  leggiStabile: () => contestoStabile,
  prepara: preparaCambioContesto,
  applica: applicaContestoPreparato,
  ripristina: ripristinaContesto,
  impostaCaricamento: impostaStatoCambioContesto,
  segnalaErrore: (errore) => mostraMessaggio(errore.message, "danger"),
});

/** Cambio di ruolo atomico; una sezione non consentita torna alla Dashboard. */
function cambiaRuolo(nuovoRuolo, controllo = null) {
  return eseguiCambioContesto({ tipo: "ruolo", ruolo: nuovoRuolo, controllo });
}

/** Cambio di soggetto atomico, senza cambiare il ruolo stabile. */
function cambiaSoggetto(id, controllo = null) {
  return eseguiCambioContesto({ tipo: "soggetto", soggettoId: id, controllo });
}

// ---------------------------------------------------------------------------
// Navigazione tra sezioni.
// ---------------------------------------------------------------------------

const caricatori = {
  dashboard: caricaDashboard,
  pazienti: caricaPazienti,
  medici: caricaMedici,
  visite: caricaVisite,
  referti: caricaReferti,
};

function mostraSezione(nome, usaCache = false, origine = "navigazione") {
  nome = sezioneValidaPerRuolo(ruoloCorrente, nome);
  sezioneCorrente = nome;
  if (!usaCache && contestoStabile.inizializzato) {
    contestoStabile = { ...contestoStabile, sezione: nome };
  }
  // Nasconde tutte le sezioni e mostra quella richiesta.
  document.querySelectorAll("main > section").forEach((s) => s.classList.add("d-none"));
  document.getElementById(`sezione-${nome}`).classList.remove("d-none");
  if (nome === "visite") {
    sincronizzaPrenotazioneVisitaMobile(
      origine === "bottom" || origine === "cta" ? origine : "mantieni"
    );
  }
  sincronizzaNavigazione();
  // Carica i dati della sezione.
  if (caricatori[nome]) return caricatori[nome](usaCache);
  return Promise.resolve();
}

// ---------------------------------------------------------------------------
// Sezione DASHBOARD.
//
// Esistono due dashboard alternative, coerenti con il ruolo impersonato:
//  - Medico: indicatori aggregati dell'intero poliambulatorio e quattro grafici;
//  - Paziente: riepilogo personale (proprie visite, propri referti, conteggi),
//    perché le statistiche complessive della struttura non lo riguardano.
// La visibilità dei due blocchi è governata dalle classi solo-medico /
// solo-paziente in aggiornaPermessiRuolo().
// ---------------------------------------------------------------------------

function caricaDashboard(usaCache = false) {
  return ruoloCorrente === "medico"
    ? caricaDashboardMedico(usaCache)
    : caricaDashboardPaziente(usaCache);
}

/** Riepilogo personale del paziente impersonato (filtro lato client). */
async function caricaDashboardPaziente(usaCache = false) {
  const versioneRichiesta = versioneContesto;
  await conGestioneErrori(async () => {
    if (!usaCache) {
      const [visite, pazienti, medici, referti] = await Promise.all([
        api.listaVisite(),
        api.listaPazienti(),
        api.listaMedici(),
        api.listaReferti(),
      ]);
      if (versioneRichiesta !== versioneContesto) return;
      [cacheVisite, cachePazienti, cacheMedici, cacheReferti] =
        [visite, pazienti, medici, referti];
    }

    const nome = nomeSoggetto();
    document.getElementById("sottotitoloDashboard").textContent = nome
      ? `Riepilogo personale di ${nome}.`
      : "Nessun paziente selezionato.";

    // Visite del paziente, dalla più recente alla più vecchia.
    const mieVisite = visiteDelSoggetto()
      .slice()
      .sort((a, b) => b.data_ora.localeCompare(a.data_ora));

    const adesso = new Date();
    const inProgramma = mieVisite
      .filter((v) => v.stato === "PRENOTATA" && new Date(v.data_ora) >= adesso)
      .sort((a, b) => a.data_ora.localeCompare(b.data_ora));

    const idMieVisite = new Set(mieVisite.map((v) => v.id));
    const mieiReferti = cacheReferti
      .filter((r) => idMieVisite.has(r.id_visita))
      .sort((a, b) => b.data_emissione.localeCompare(a.data_emissione));

    // Conteggi semplici, relativi al solo paziente selezionato.
    document.getElementById("mieVisite").textContent = mieVisite.length;
    document.getElementById("mieVisiteFuture").textContent = inProgramma.length;
    document.getElementById("mieiReferti").textContent = mieiReferti.length;

    // Prossimo appuntamento (la prenotata più vicina nel tempo).
    const prossima = inProgramma[0];
    const boxProssima = document.getElementById("prossimoAppuntamento");
    if (prossima) {
      const med = trovaMedico(prossima.id_medico);
      boxProssima.innerHTML =
        `<strong>${formatDataOra(prossima.data_ora)}</strong> con ` +
        `<strong>Dott. ${med ? escapeHtml(med.cognome + " " + med.nome) : "?"}</strong>` +
        (prossima.motivo ? ` — ${escapeHtml(prossima.motivo)}` : "");
    } else {
      boxProssima.innerHTML = '<span class="text-muted">Nessuna visita in programma.</span>';
    }

    // Elenco delle proprie visite, con lo stato.
    const corpoVisite = document.getElementById("tabellaMieVisite");
    corpoVisite.innerHTML = "";
    if (mieVisite.length === 0) {
      corpoVisite.innerHTML = rigaVuota(4, "Nessuna visita.", "bi-calendar-x");
    }
    for (const v of mieVisite) {
      const med = trovaMedico(v.id_medico);
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${formatDataOra(v.data_ora)}</td>
        <td>${med ? escapeHtml(med.cognome + " " + med.nome) : "?"}</td>
        <td>${escapeHtml(v.motivo) || "–"}</td>
        <td><span class="${BADGE_STATO[v.stato]}">${v.stato}</span></td>`;
      corpoVisite.appendChild(tr);
    }

    // Elenco dei propri referti.
    const corpoReferti = document.getElementById("tabellaMieiReferti");
    corpoReferti.innerHTML = "";
    if (mieiReferti.length === 0) {
      corpoReferti.innerHTML = rigaVuota(4, "Nessun referto.", "bi-file-earmark");
    }
    for (const r of mieiReferti) {
      const visita = trovaVisita(r.id_visita);
      const med = visita ? trovaMedico(visita.id_medico) : null;
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${formatDataOra(r.data_emissione)}</td>
        <td>${visita ? formatDataOra(visita.data_ora) : "–"}</td>
        <td>${med ? escapeHtml(med.cognome + " " + med.nome) : "?"}</td>
        <td>${escapeHtml(r.diagnosi)}</td>`;
      corpoReferti.appendChild(tr);
    }
  });
}

/** Statistiche aggregate dell'intero poliambulatorio (ruolo Medico). */
async function caricaDashboardMedico(usaCache = false) {
  const versioneRichiesta = versioneContesto;
  await conGestioneErrori(async () => {
    if (!usaCache) {
      const [perSpecialita, perStato, perMedico, perPeriodo, pazienti, medici, referti] =
        await Promise.all([
        api.statVisitePerSpecialita(),
        api.statVisitePerStato(),
        api.statVisitePerMedico(),
        api.statVisitePerPeriodo(),
        api.listaPazienti(),
        api.listaMedici(),
        api.listaReferti(),
      ]);
      if (versioneRichiesta !== versioneContesto) return;
      cacheStatisticheDashboard = { perSpecialita, perStato, perMedico, perPeriodo };
      [cachePazienti, cacheMedici, cacheReferti] = [pazienti, medici, referti];
    }

    if (!cacheStatisticheDashboard) {
      throw new Error("Statistiche della dashboard non disponibili.");
    }
    const { perSpecialita, perStato, perMedico, perPeriodo } = cacheStatisticheDashboard;
    const pazienti = cachePazienti;
    const medici = cacheMedici;
    const referti = cacheReferti;

    document.getElementById("sottotitoloDashboard").textContent =
      "Statistiche complessive del poliambulatorio.";

    // Numeri riassuntivi.
    const totaleVisite = perStato.reduce((acc, r) => acc + r.totale, 0);
    document.getElementById("contaVisite").textContent = totaleVisite;
    document.getElementById("contaPazienti").textContent = pazienti.length;
    document.getElementById("contaMedici").textContent = medici.filter((m) => m.attivo).length;
    document.getElementById("contaReferti").textContent = referti.length;

    const configurazioneViewport = configuraGraficoPerViewport(
      "bar",
      typeof window === "undefined" ? 1024 : window.innerWidth
    );
    const ticksConteggi = {
      ...TACCHE_INTERE,
      ...(configurazioneViewport.massimoTick
        ? { maxTicksLimit: configurazioneViewport.massimoTick }
        : {}),
    };
    // Assi con conteggi: tacche intere e griglia tenue (l'asse dei conteggi è
    // Y per le barre verticali e la linea, X per le barre orizzontali).
    const asseConteggi = {
      beginAtZero: true,
      ticks: ticksConteggi,
      grid: { color: GRIGLIA },
    };
    const callbackEtichettaMobile = function callbackEtichettaMobile(valore) {
      const completa = this.getLabelForValue(valore);
      return configurazioneViewport.mobile
        ? abbreviaEtichettaAsse(completa, configurazioneViewport.lunghezzaEtichetta)
        : completa;
    };
    const asseCategorieVerticale = {
      grid: { display: false },
      ticks: configurazioneViewport.mobile
        ? {
          autoSkip: false,
          minRotation: 35,
          maxRotation: 35,
          callback: callbackEtichettaMobile,
        }
        : {},
    };
    const asseCategorieOrizzontale = {
      grid: { display: false },
      ticks: configurazioneViewport.mobile
        ? { autoSkip: false, callback: callbackEtichettaMobile }
        : {},
    };
    const assePeriodi = {
      grid: { display: false },
      ticks: configurazioneViewport.mobile
        ? { autoSkip: true, maxTicksLimit: 6, minRotation: 0, maxRotation: 0 }
        : {},
    };
    const perStatoNormalizzato = perStato.map((r) => ({
      ...r,
      stato: String(r.stato).toUpperCase(),
    }));
    const perPeriodoOrdinato = [...perPeriodo].sort((a, b) =>
      String(a.periodo).localeCompare(String(b.periodo), "it")
    );

    // Grafico: visite per specialità (barre verticali, palette coordinata).
    disegnaGrafico(
      "graficoSpecialita",
      "bar",
      {
        labels: perSpecialita.map((r) => r.specialita),
        datasets: [{
          label: "Visite",
          data: perSpecialita.map((r) => r.totale),
          backgroundColor: perSpecialita.map((_, i) => PALETTE_GRAFICI[i % PALETTE_GRAFICI.length]),
          borderRadius: 6,
        }],
      },
      { scales: { y: asseConteggi, x: asseCategorieVerticale } },
      creaRiepilogoCategorie(
        "Visite per specialità",
        perSpecialita.map((r) => ({ etichetta: r.specialita, valore: r.totale }))
      )
    );

    // Grafico: visite per stato (ciambella, colori semantici tenui).
    disegnaGrafico(
      "graficoStato",
      "doughnut",
      {
        labels: perStatoNormalizzato.map((r) => r.stato),
        datasets: [{
          data: perStatoNormalizzato.map((r) => r.totale),
          backgroundColor: perStatoNormalizzato.map(
            (r) => COLORI_STATO[r.stato] || "#c3ccca"
          ),
          borderWidth: 0,
        }],
      },
      {},
      creaRiepilogoCategorie(
        "Visite per stato",
        perStatoNormalizzato.map((r) => ({ etichetta: r.stato, valore: r.totale }))
      )
    );

    // Grafico: visite per medico (barre orizzontali).
    disegnaGrafico(
      "graficoMedico",
      "bar",
      {
        labels: perMedico.map((r) => r.medico),
        datasets: [{
          label: "Visite",
          data: perMedico.map((r) => r.totale),
          backgroundColor: perMedico.map((_, i) => PALETTE_GRAFICI[i % PALETTE_GRAFICI.length]),
          borderRadius: 6,
        }],
      },
      { indexAxis: "y", scales: { x: asseConteggi, y: asseCategorieOrizzontale } },
      creaRiepilogoCategorie(
        "Visite per medico",
        perMedico.map((r) => ({ etichetta: r.medico, valore: r.totale }))
      )
    );

    // Grafico: andamento per periodo (linea teal con riempimento tenue).
    disegnaGrafico(
      "graficoPeriodo",
      "line",
      {
        labels: perPeriodoOrdinato.map((r) => r.periodo),
        datasets: [{
          label: "Visite",
          data: perPeriodoOrdinato.map((r) => r.totale),
          borderColor: "#0f6e56",
          backgroundColor: "rgba(15, 110, 86, 0.08)",
          pointBackgroundColor: "#0f6e56",
          tension: 0.3,
          fill: true,
        }],
      },
      { scales: { y: asseConteggi, x: assePeriodi } },
      creaRiepilogoTemporale(perPeriodoOrdinato)
    );
  });
}

/** Crea/ricrea un grafico Chart.js distruggendo l'eventuale istanza precedente. */
function disegnaGrafico(idCanvas, tipo, dati, opzioniExtra = {}, riepilogo = "") {
  if (grafici[idCanvas]) grafici[idCanvas].destroy();

  const canvas = document.getElementById(idCanvas);
  const idRiepiloghi = {
    graficoSpecialita: "riepilogoGraficoSpecialita",
    graficoStato: "riepilogoGraficoStato",
    graficoMedico: "riepilogoGraficoMedico",
    graficoPeriodo: "riepilogoGraficoPeriodo",
  };
  aggiornaTestoRiepilogo(document.getElementById(idRiepiloghi[idCanvas]), riepilogo);

  const configurazione = configuraGraficoPerViewport(
    tipo,
    typeof window === "undefined" ? 1024 : window.innerWidth
  );
  const { plugins: pluginExtra = {}, ...altreOpzioni } = opzioniExtra;
  const legendaExtra = pluginExtra.legend || {};
  const etichetteLegendaExtra = legendaExtra.labels || {};
  const tooltipExtra = pluginExtra.tooltip || {};
  const callbackTooltipExtra = tooltipExtra.callbacks || {};

  grafici[idCanvas] = new Chart(canvas, {
    type: tipo,
    data: dati,
    options: {
      responsive: true,
      maintainAspectRatio: configurazione.maintainAspectRatio,
      ...altreOpzioni,
      plugins: {
        ...pluginExtra,
        legend: {
          display: tipo === "doughnut",
          position: configurazione.posizioneLegenda,
          ...legendaExtra,
          labels: {
            ...(configurazione.mobile
              ? { boxWidth: 14, boxHeight: 14, padding: 12, usePointStyle: true }
              : {}),
            ...etichetteLegendaExtra,
          },
        },
        tooltip: {
          ...tooltipExtra,
          callbacks: {
            title: titoloTooltipCompleto,
            ...callbackTooltipExtra,
          },
        },
      },
    },
  });
}

/** Ridisegna i grafici dalla cache soltanto quando cambia il breakpoint mobile. */
function inizializzaGraficiResponsivi() {
  const mediaQuery = window.matchMedia("(max-width: 767.98px)");
  collegaMediaQueryUnaVolta(mediaQuery, () => {
    if (
      ruoloCorrente === "medico"
      && sezioneCorrente === "dashboard"
      && cacheStatisticheDashboard
    ) {
      caricaDashboardMedico(true);
    }
  });
}

// ---------------------------------------------------------------------------
// Sezione PAZIENTI.
// ---------------------------------------------------------------------------

function renderizzaPazienti() {
  const risultati = filtraPazienti(cachePazienti, criteriLocali.pazienti.testo);
  const ricercaAttiva = Boolean(normalizzaTestoRicerca(criteriLocali.pazienti.testo));
  const corpo = document.getElementById("tabellaPazienti");
  corpo.innerHTML = "";

  if (cachePazienti.length === 0) {
    corpo.innerHTML = rigaVuota(6, "Nessun paziente in anagrafica.", "bi-people");
  } else if (risultati.length === 0 && ricercaAttiva) {
    corpo.innerHTML = rigaVuota(
      6,
      "Nessun paziente corrisponde alla ricerca.",
      "bi-search"
    );
  }

  for (const paziente of risultati) {
    const tr = document.createElement("tr");
    tr.innerHTML = creaCellePaziente(paziente);
    corpo.appendChild(tr);
  }
  document.getElementById("conteggioPazienti").textContent = descriviNumeroRisultati(
    risultati.length,
    "paziente trovato",
    "pazienti trovati"
  );
  aggiornaPermessiRuolo();
}

async function caricaPazienti(usaCache = false) {
  const versioneRichiesta = versioneContesto;
  await conGestioneErrori(async () => {
    if (!usaCache) {
      const pazienti = await api.listaPazienti();
      if (versioneRichiesta !== versioneContesto) return;
      cachePazienti = pazienti;
    }
    renderizzaPazienti();
  });
}

/** Apre la modale paziente in modalità creazione o modifica. */
function apriModalePaziente(paziente = null, pulsanteOrigine = null) {
  pulsanteOrigineModalePaziente = pulsanteOrigine || document.activeElement;
  document.getElementById("formPaziente").reset();
  document.getElementById("pazienteId").value = paziente ? paziente.id : "";
  consensoPazienteIniziale = Boolean(paziente?.consenso_privacy);
  dataConsensoPazienteIniziale = paziente?.data_consenso ?? null;
  if (paziente) {
    document.getElementById("pazienteNome").value = paziente.nome;
    document.getElementById("pazienteCognome").value = paziente.cognome;
    document.getElementById("pazienteCf").value = paziente.codice_fiscale;
    document.getElementById("pazienteNascita").value = paziente.data_nascita;
    document.getElementById("pazienteEmail").value = paziente.email;
    document.getElementById("pazienteTelefono").value = paziente.telefono || "";
    document.getElementById("pazienteConsenso").checked = paziente.consenso_privacy;
  }
  // Il codice fiscale non è modificabile dopo la creazione (chiave naturale).
  document.getElementById("pazienteCf").disabled = Boolean(paziente);
  bootstrap.Modal.getOrCreateInstance(document.getElementById("modalePaziente")).show();
}

async function salvaPaziente(evento) {
  const id = document.getElementById("pazienteId").value;
  return inviaForm(evento, {
    testoCaricamento: "Salvataggio…",
    azione: async () => {
      const consensoAttuale = document.getElementById("pazienteConsenso").checked;
      const dati = {
        nome: document.getElementById("pazienteNome").value.trim(),
        cognome: document.getElementById("pazienteCognome").value.trim(),
        data_nascita: document.getElementById("pazienteNascita").value,
        email: document.getElementById("pazienteEmail").value.trim(),
        telefono: document.getElementById("pazienteTelefono").value.trim() || null,
      };

      const isCreazione = !id;
      const consensoCambiato = consensoAttuale !== consensoPazienteIniziale;
      // In modifica, se il consenso non è cambiato, i due campi vengono omessi:
      // il backend conserva così esattamente anche la data già memorizzata.
      if (isCreazione || consensoCambiato) {
        dati.consenso_privacy = consensoAttuale;
        dati.data_consenso = calcolaDataConsenso(
          consensoPazienteIniziale,
          dataConsensoPazienteIniziale,
          consensoAttuale,
          consensoAttuale ? new Date().toISOString() : null
        );
      }

      if (id) {
        return api.aggiornaPaziente(Number(id), dati);
      }
      // In creazione si invia anche il codice fiscale.
      dati.codice_fiscale = document.getElementById("pazienteCf").value.trim().toUpperCase();
      return api.creaPaziente(dati);
    },
    alSuccesso: async () => {
      await caricaPazienti();
      bootstrap.Modal.getInstance(document.getElementById("modalePaziente")).hide();
      mostraMessaggio(id ? "Paziente aggiornato." : "Paziente creato.", "success");
    },
  });
}

async function eliminaPaziente(id) {
  if (!confirm("Eliminare definitivamente questo paziente?")) return;
  await conGestioneErrori(async () => {
    await api.eliminaPaziente(id);
    await caricaPazienti();
  }, "Paziente eliminato.");
}

// ---------------------------------------------------------------------------
// Sezione MEDICI.
// ---------------------------------------------------------------------------

function renderizzaMedici() {
  const risultati = filtraMedici(
    cacheMedici,
    cacheSpecialita,
    criteriLocali.medici.testo
  );
  const ricercaAttiva = Boolean(normalizzaTestoRicerca(criteriLocali.medici.testo));
  const corpo = document.getElementById("tabellaMedici");
  corpo.innerHTML = "";

  if (cacheMedici.length === 0) {
    corpo.innerHTML = rigaVuota(5, "Nessun medico in anagrafica.", "bi-person-badge");
  } else if (risultati.length === 0 && ricercaAttiva) {
    corpo.innerHTML = rigaVuota(
      5,
      "Nessun medico corrisponde alla ricerca.",
      "bi-search"
    );
  }

  for (const medico of risultati) {
    const specialita = trovaSpecialita(medico.id_specialita);
    const tr = document.createElement("tr");
    tr.innerHTML = creaCelleMedico(medico, specialita);
    corpo.appendChild(tr);
  }
  document.getElementById("conteggioMedici").textContent = descriviNumeroRisultati(
    risultati.length,
    "medico trovato",
    "medici trovati"
  );
  aggiornaPermessiRuolo();
}

async function caricaMedici(usaCache = false) {
  const versioneRichiesta = versioneContesto;
  await conGestioneErrori(async () => {
    // Servono anche le specialità per mostrarne il nome.
    if (!usaCache) {
      const [medici, specialita] = await Promise.all([api.listaMedici(), api.listaSpecialita()]);
      if (versioneRichiesta !== versioneContesto) return;
      [cacheMedici, cacheSpecialita] = [medici, specialita];
    }
    renderizzaMedici();
  });
}

function apriModaleMedico(medico = null, pulsanteOrigine = null) {
  pulsanteOrigineModaleMedico = pulsanteOrigine || document.activeElement;
  document.getElementById("formMedico").reset();
  document.getElementById("medicoId").value = medico ? medico.id : "";
  // Popola la tendina specialità.
  popolaSelect(
    document.getElementById("medicoSpecialita"),
    cacheSpecialita,
    (s) => s.id,
    (s) => s.nome,
    "Seleziona specialità…"
  );
  if (medico) {
    document.getElementById("medicoNome").value = medico.nome;
    document.getElementById("medicoCognome").value = medico.cognome;
    document.getElementById("medicoSpecialita").value = medico.id_specialita;
    document.getElementById("medicoAlbo").value = medico.numero_albo;
    document.getElementById("medicoEmail").value = medico.email;
    document.getElementById("medicoAttivo").checked = medico.attivo;
  }
  bootstrap.Modal.getOrCreateInstance(document.getElementById("modaleMedico")).show();
}

async function salvaMedico(evento) {
  const id = document.getElementById("medicoId").value;
  return inviaForm(evento, {
    testoCaricamento: "Salvataggio…",
    azione: async () => {
      const dati = {
        id_specialita: Number(document.getElementById("medicoSpecialita").value),
        nome: document.getElementById("medicoNome").value.trim(),
        cognome: document.getElementById("medicoCognome").value.trim(),
        email: document.getElementById("medicoEmail").value.trim(),
        numero_albo: document.getElementById("medicoAlbo").value.trim(),
        attivo: document.getElementById("medicoAttivo").checked,
      };
      return id
        ? api.aggiornaMedico(Number(id), dati)
        : api.creaMedico(dati);
    },
    alSuccesso: async () => {
      await caricaMedici();
      bootstrap.Modal.getInstance(document.getElementById("modaleMedico")).hide();
      mostraMessaggio(id ? "Medico aggiornato." : "Medico creato.", "success");
    },
  });
}

async function disattivaMedico(id) {
  // Soft delete: il medico resta in archivio ma non è più prenotabile.
  if (!confirm("Disattivare questo medico? Non sarà più disponibile per nuove visite.")) return;
  await conGestioneErrori(async () => {
    await api.disattivaMedico(id);
    await caricaMedici();
  }, "Medico disattivato.");
}

// ---------------------------------------------------------------------------
// Sezione VISITE.
// ---------------------------------------------------------------------------

function viewportVisiteMobile() {
  return typeof window !== "undefined" && window.matchMedia("(max-width: 767.98px)").matches;
}

function viewportVisiteStretto() {
  return typeof window !== "undefined" && window.matchMedia("(max-width: 575.98px)").matches;
}

/** I campi bloccati sul soggetto corrente non sono valori inseriti dall'utente. */
function formVisitaContieneValori() {
  if (typeof document === "undefined") return false;
  const valoreSoggettoScelto = ruoloCorrente === "medico"
    ? document.getElementById("visitaPaziente").value
    : document.getElementById("visitaMedico").value;
  return Boolean(
    valoreSoggettoScelto ||
    document.getElementById("visitaDataOra").value ||
    document.getElementById("visitaMotivo").value.trim()
  );
}

/** Applica apertura e accessibilità del form soltanto sotto il breakpoint mobile. */
function sincronizzaPrenotazioneVisitaMobile(azione = "mantieni", ripristinaFocus = false) {
  if (typeof document === "undefined") return false;
  const toggle = document.getElementById("togglePrenotazioneVisita");
  const pannello = document.getElementById("pannelloPrenotazioneVisita");
  const mobile = viewportVisiteMobile();

  if (!mobile) {
    pannello.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    return true;
  }

  const aperta = calcolaPrenotazioneMobileAperta({
    azione,
    aperta: statoControlliVisiteMobile.prenotazioneAperta,
    contieneValori: formVisitaContieneValori(),
    errore: statoControlliVisiteMobile.errorePrenotazione,
  });
  statoControlliVisiteMobile.prenotazioneAperta = aperta;
  pannello.hidden = !aperta;
  toggle.setAttribute("aria-expanded", aperta ? "true" : "false");
  if (ripristinaFocus) toggle.focus();
  return aperta;
}

/** Sincronizza il sotto-pannello date; sopra 576 px resta sempre visibile. */
function sincronizzaAltriFiltriVisiteMobile(statoInterfaccia = null) {
  if (typeof document === "undefined") return false;
  const toggle = document.getElementById("toggleAltriFiltriVisite");
  const pannello = document.getElementById("pannelloAltriFiltriVisite");
  const badgeDate = document.getElementById("conteggioDateAttive");
  const validazione = validaIntervalloDate(
    criteriLocali.visite.dataIniziale,
    criteriLocali.visite.dataFinale
  );
  const stato = statoInterfaccia || creaStatoInterfacciaFiltriVisite(
    criteriLocali.visite,
    validazione,
    statoControlliVisiteMobile.altriFiltriAperti
  );

  badgeDate.textContent = stato.numeroDateAttive === 1
    ? "1 data"
    : `${stato.numeroDateAttive} date`;
  badgeDate.classList.toggle("d-none", stato.numeroDateAttive === 0);

  if (!viewportVisiteStretto()) {
    pannello.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    return true;
  }

  statoControlliVisiteMobile.altriFiltriAperti = stato.altriFiltriAperti;
  pannello.hidden = !stato.altriFiltriAperti;
  toggle.setAttribute("aria-expanded", stato.altriFiltriAperti ? "true" : "false");
  return stato.altriFiltriAperti;
}

/** Inizializza una sola volta i due breakpoint specifici della pagina Visite. */
function inizializzaControlliVisiteResponsivi() {
  const mediaPrenotazione = window.matchMedia("(max-width: 767.98px)");
  const mediaDate = window.matchMedia("(max-width: 575.98px)");
  sincronizzaPrenotazioneVisitaMobile("bottom");
  sincronizzaAltriFiltriVisiteMobile();
  collegaMediaQueryUnaVolta(mediaPrenotazione, () =>
    sincronizzaPrenotazioneVisitaMobile("mantieni")
  );
  collegaMediaQueryUnaVolta(mediaDate, () => sincronizzaAltriFiltriVisiteMobile());
}

function renderizzaVisite() {
  const visiteVisibili = visiteDelSoggetto();
  const validazione = validaIntervalloDate(
    criteriLocali.visite.dataIniziale,
    criteriLocali.visite.dataFinale
  );
  const statoInterfaccia = creaStatoInterfacciaFiltriVisite(
    criteriLocali.visite,
    validazione,
    statoControlliVisiteMobile.altriFiltriAperti
  );
  const risultati = validazione.valido
    ? filtraVisite(visiteVisibili, criteriLocali.visite, cachePazienti, cacheMedici)
    : [];
  const errore = document.getElementById("erroreIntervalloVisite");
  const campiData = [
    document.getElementById("filtroVisiteDataIniziale"),
    document.getElementById("filtroVisiteDataFinale"),
  ];

  errore.textContent = statoInterfaccia.messaggioErrore;
  errore.classList.toggle("d-none", validazione.valido);
  for (const campo of campiData) {
    if (validazione.valido) campo.removeAttribute("aria-invalid");
    else campo.setAttribute("aria-invalid", "true");
  }

  const corpo = document.getElementById("tabellaVisite");
  corpo.innerHTML = "";
  if (validazione.valido && visiteVisibili.length === 0) {
    corpo.innerHTML = rigaVuota(6, "Nessuna visita.", "bi-calendar-x");
  } else if (validazione.valido && risultati.length === 0) {
    corpo.innerHTML = rigaVuota(
      6,
      "Nessuna visita corrisponde ai filtri.",
      "bi-funnel"
    );
  }

  for (const visita of risultati) {
    const paziente = trovaPaziente(visita.id_paziente);
    const medico = trovaMedico(visita.id_medico);
    const tr = document.createElement("tr");
    tr.className = `visita-ruolo-${ruoloCorrente}`;
    tr.innerHTML = creaCelleVisita(visita, paziente, medico, ruoloCorrente);
    corpo.appendChild(tr);
  }
  const conteggio = document.getElementById("conteggioVisite");
  conteggio.textContent = validazione.valido
    ? descriviNumeroRisultati(
      risultati.length,
      "visita visualizzata",
      "visite visualizzate"
    )
    : "";
  conteggio.classList.toggle("d-none", !statoInterfaccia.mostraConteggioRisultati);
  document.getElementById("conteggioFiltriAttivi").textContent =
    descriviFiltriVisiteAttivi(statoInterfaccia.numeroFiltriAttivi);

  const reset = document.getElementById("azzeraFiltriVisite");
  reset.disabled = statoInterfaccia.resetDisabilitato;
  reset.title = statoInterfaccia.resetDisabilitato
    ? "Nessun filtro da azzerare"
    : "Azzera tutti i filtri delle visite";
  sincronizzaAltriFiltriVisiteMobile(statoInterfaccia);
  aggiornaPermessiRuolo();
}

/** Legge i soli controlli locali e aggiorna la tabella senza fetch. */
function aggiornaCriteriVisiteDaControlli() {
  Object.assign(criteriLocali.visite, {
    stato: document.getElementById("filtroVisiteStato").value,
    dataIniziale: document.getElementById("filtroVisiteDataIniziale").value,
    dataFinale: document.getElementById("filtroVisiteDataFinale").value,
    testo: document.getElementById("filtroVisiteTesto").value,
  });
  renderizzaVisite();
}

/** Ripristina i criteri Visite nel contesto corrente senza cambiare focus. */
function azzeraFiltriVisite() {
  const reset = document.getElementById("azzeraFiltriVisite");
  const ripristinaFocus = document.activeElement === reset;
  Object.assign(criteriLocali.visite, {
    stato: "",
    dataIniziale: "",
    dataFinale: "",
    testo: "",
  });
  statoControlliVisiteMobile.altriFiltriAperti = false;
  sincronizzaControlliFiltri();
  renderizzaVisite();
  if (ripristinaFocus) document.getElementById("filtroVisiteStato").focus();
}

async function caricaVisite(usaCache = false) {
  const versioneRichiesta = versioneContesto;
  await conGestioneErrori(async () => {
    if (!usaCache) {
      const [visite, pazienti, medici] = await Promise.all([
        api.listaVisite(),
        api.listaPazienti(),
        api.listaMedici(),
      ]);
      if (versioneRichiesta !== versioneContesto) return;
      [cacheVisite, cachePazienti, cacheMedici] = [visite, pazienti, medici];
    }

    // Popola le tendine del form di prenotazione.
    const selPaziente = document.getElementById("visitaPaziente");
    const selMedico = document.getElementById("visitaMedico");
    const chiaveContestoForm = `${ruoloCorrente}:${soggettoCorrente ?? ""}`;
    const stessoContestoForm =
      statoControlliVisiteMobile.chiaveContestoForm === chiaveContestoForm;
    const pazienteScelto = stessoContestoForm ? selPaziente.value : "";
    const medicoScelto = stessoContestoForm ? selMedico.value : "";
    popolaSelect(selPaziente, cachePazienti, (p) => p.id, (p) => `${p.cognome} ${p.nome}`, "Seleziona paziente…");
    popolaSelect(
      selMedico,
      cacheMedici.filter((m) => m.attivo), // solo medici attivi sono prenotabili
      (m) => m.id,
      (m) => `${m.cognome} ${m.nome}`,
      "Seleziona medico…"
    );

    // Blocco del campo corrispondente al soggetto impersonato: il paziente
    // prenota solo per sé, il medico solo sulla propria agenda. Il blocco va
    // riapplicato qui, dopo ogni popolaSelect, altrimenti il ricaricamento
    // della sezione lo azzererebbe.
    const isMedico = ruoloCorrente === "medico";
    selPaziente.disabled = !isMedico;
    selMedico.disabled = isMedico;
    if (soggettoCorrente !== null) {
      (isMedico ? selMedico : selPaziente).value = soggettoCorrente;
    }
    const selectModificabile = isMedico ? selPaziente : selMedico;
    const valoreDaRipristinare = isMedico ? pazienteScelto : medicoScelto;
    if (valoreDaRipristinare && [...selectModificabile.options]
      .some((opzione) => opzione.value === valoreDaRipristinare)) {
      selectModificabile.value = valoreDaRipristinare;
    }
    statoControlliVisiteMobile.chiaveContestoForm = chiaveContestoForm;

    // Impedisce (lato UI) di scegliere una data passata.
    document.getElementById("visitaDataOra").min = new Date().toISOString().slice(0, 16);

    // La cache resta integra: filtri e rendering operano su un nuovo array.
    renderizzaVisite();
  });
}

async function prenotaVisita(evento) {
  const isMedico = ruoloCorrente === "medico";
  const esito = await inviaForm(evento, {
    testoCaricamento: "Prenotazione…",
    azione: async () => {
      // Il campo bloccato non viene letto dal form ma dal soggetto impersonato:
      // una <select> disabilitata non partecipa alla validazione HTML.
      const dati = {
        id_paziente: isMedico
          ? Number(document.getElementById("visitaPaziente").value)
          : soggettoCorrente,
        id_medico: isMedico
          ? soggettoCorrente
          : Number(document.getElementById("visitaMedico").value),
        data_ora: document.getElementById("visitaDataOra").value,
        motivo: document.getElementById("visitaMotivo").value.trim() || null,
      };
      if (!dati.id_paziente || !dati.id_medico) {
        const errore = new Error("Seleziona sia il paziente sia il medico.");
        errore.campo = isMedico ? "id_paziente" : "id_medico";
        throw errore;
      }
      return api.prenotaVisita(dati);
    },
    alSuccesso: async () => {
      await caricaVisite();
      aggiornaSidebar(); // aggiorna "prossimo appuntamento" / "da effettuare"
      document.getElementById("formVisita").reset();
      document.getElementById(isMedico ? "visitaMedico" : "visitaPaziente").value =
        soggettoCorrente;
      statoControlliVisiteMobile.errorePrenotazione = false;
      mostraMessaggio("Visita prenotata.", "success");
      if (viewportVisiteMobile()) {
        sincronizzaPrenotazioneVisitaMobile("successo", true);
      } else {
        document.getElementById(isMedico ? "visitaPaziente" : "visitaMedico").focus();
      }
    },
  });
  if (esito.stato === "errore" || esito.stato === "non_valido") {
    statoControlliVisiteMobile.errorePrenotazione = true;
    sincronizzaPrenotazioneVisitaMobile("errore");
  }
  return esito;
}

async function effettuaVisita(id) {
  await conGestioneErrori(async () => {
    await api.effettuaVisita(id);
    await caricaVisite();
    aggiornaSidebar(); // il conteggio "da effettuare" può essere cambiato
  }, "Visita segnata come effettuata.");
}

/** Apre il dialogo senza eseguire alcuna richiesta di modifica. */
function apriConfermaAnnullamento(id, pulsanteOrigine) {
  const visita = trovaVisita(id);
  const paziente = visita ? trovaPaziente(visita.id_paziente) : null;
  if (!visita || !paziente || visita.stato !== "PRENOTATA") {
    mostraMessaggio("La visita selezionata non è più annullabile.", "danger");
    return;
  }

  visitaDaAnnullare = visita;
  pulsanteOrigineAnnullamento = pulsanteOrigine;
  document.getElementById("confermaAnnullamentoPaziente").textContent =
    `${paziente.cognome} ${paziente.nome}`;
  document.getElementById("confermaAnnullamentoDataOra").textContent =
    formatDataOra(visita.data_ora);

  bootstrap.Modal.getOrCreateInstance(
    document.getElementById("modaleConfermaAnnullamento")
  ).show();
}

function impostaRichiestaAnnullamento(inCorso) {
  annullamentoInCorso = inCorso;
  const conferma = document.getElementById("btnConfermaAnnullamento");
  const indietro = document.getElementById("btnTornaIndietroAnnullamento");
  conferma.disabled = inCorso;
  indietro.disabled = inCorso;
  conferma.textContent = inCorso ? "Annullamento in corso…" : "Conferma annullamento";
}

/** Esegue la PATCH soltanto dopo l'azione esplicita nel modale. */
async function confermaAnnullamentoVisita() {
  if (!visitaDaAnnullare || annullamentoInCorso) return;

  const id = visitaDaAnnullare.id;
  impostaRichiestaAnnullamento(true);
  try {
    await api.annullaVisita(id);
    await caricaVisite();
    aggiornaSidebar();
    impostaRichiestaAnnullamento(false);
    bootstrap.Modal.getInstance(
      document.getElementById("modaleConfermaAnnullamento")
    ).hide();
    mostraMessaggio("Visita annullata.", "success");
  } catch (errore) {
    impostaRichiestaAnnullamento(false);
    mostraMessaggio(errore.message, "danger");
    document.getElementById("btnConfermaAnnullamento").focus();
  }
}

// ---------------------------------------------------------------------------
// Sezione REFERTI.
// ---------------------------------------------------------------------------

async function caricaReferti(usaCache = false) {
  const versioneRichiesta = versioneContesto;
  await conGestioneErrori(async () => {
    if (!usaCache) {
      const [referti, visite, pazienti, medici] = await Promise.all([
        api.listaReferti(),
        api.listaVisite(),
        api.listaPazienti(),
        api.listaMedici(),
      ]);
      if (versioneRichiesta !== versioneContesto) return;
      [cacheReferti, cacheVisite, cachePazienti, cacheMedici] =
        [referti, visite, pazienti, medici];
    }

    // Nel form si possono refertare solo le visite EFFETTUATE, non ancora
    // refertate e — per il ruolo Medico — di competenza del medico impersonato.
    const idGiaRefertate = new Set(cacheReferti.map((r) => r.id_visita));
    const refertabili = visiteDelSoggetto().filter(
      (v) => v.stato === "EFFETTUATA" && !idGiaRefertate.has(v.id)
    );
    popolaSelect(
      document.getElementById("refertoVisita"),
      refertabili,
      (v) => v.id,
      (v) => {
        const paz = trovaPaziente(v.id_paziente);
        return `#${v.id} – ${paz ? paz.cognome + " " + paz.nome : "?"} – ${formatDataOra(v.data_ora)}`;
      },
      "Seleziona visita effettuata…"
    );

    // Tabella referti: solo quelli relativi alle visite del soggetto impersonato.
    const idVisiteVisibili = new Set(visiteDelSoggetto().map((v) => v.id));
    const refertiVisibili = cacheReferti.filter((r) => idVisiteVisibili.has(r.id_visita));

    const corpo = document.getElementById("tabellaReferti");
    corpo.innerHTML = "";
    if (refertiVisibili.length === 0) {
      corpo.innerHTML = rigaVuota(4, "Nessun referto.", "bi-file-earmark");
    }
    for (const r of refertiVisibili) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${r.id}</td>
        <td>#${r.id_visita}</td>
        <td>${escapeHtml(r.diagnosi)}</td>
        <td>${formatDataOra(r.data_emissione)}</td>`;
      corpo.appendChild(tr);
    }
    aggiornaPermessiRuolo();
  });
}

async function creaReferto(evento) {
  return inviaForm(evento, {
    testoCaricamento: "Creazione…",
    azione: () => api.creaReferto({
      id_visita: Number(document.getElementById("refertoVisita").value),
      diagnosi: document.getElementById("refertoDiagnosi").value.trim(),
    }),
    alSuccesso: async () => {
      await caricaReferti();
      document.getElementById("formReferto").reset();
      mostraMessaggio("Referto emesso.", "success");
      document.getElementById("refertoVisita").focus();
    },
  });
}

// ---------------------------------------------------------------------------
// Collegamento eventi (eseguito al caricamento della pagina).
// ---------------------------------------------------------------------------

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", () => {
  // Aspetto coordinato dei grafici (tipografia e colore del testo tenue).
  if (window.Chart) {
    Chart.defaults.font.family =
      "Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
    Chart.defaults.color = "#5f6b68";
  }

  inizializzaShellResponsiva();
  inizializzaControlliVisiteResponsivi();
  inizializzaGraficiResponsivi();

  // Menu desktop e bottom navigation condividono lo stesso handler.
  collegaNavigazioneUnaVolta(
    document.querySelectorAll("#menu [data-sezione], #navigazioneMobile [data-sezione]"),
    (sezione, elemento) => mostraSezione(
      sezione,
      false,
      elemento.closest("#navigazioneMobile") ? "bottom" : "menu"
    )
  );

  // Selettori di ruolo e soggetto (simulazione lato client del controllo accessi).
  document.getElementById("selettoreRuolo").addEventListener("change", (e) => {
    cambiaRuolo(e.target.value, e.target);
  });
  document.getElementById("selettoreSoggetto").addEventListener("change", (e) => {
    cambiaSoggetto(Number(e.target.value), e.target);
  });

  // Pulsanti "Nuovo".
  document.getElementById("btnNuovoPaziente").addEventListener("click", (evento) =>
    apriModalePaziente(null, evento.currentTarget)
  );
  document.getElementById("btnNuovoMedico").addEventListener("click", (evento) =>
    apriModaleMedico(null, evento.currentTarget)
  );

  // Ricerca e filtri operano esclusivamente sulle cache già caricate.
  document.getElementById("ricercaPazienti").addEventListener("input", (evento) => {
    criteriLocali.pazienti.testo = evento.currentTarget.value;
    renderizzaPazienti();
  });
  document.getElementById("azzeraRicercaPazienti").addEventListener("click", () => {
    criteriLocali.pazienti.testo = "";
    document.getElementById("ricercaPazienti").value = "";
    renderizzaPazienti();
  });

  document.getElementById("ricercaMedici").addEventListener("input", (evento) => {
    criteriLocali.medici.testo = evento.currentTarget.value;
    renderizzaMedici();
  });
  document.getElementById("azzeraRicercaMedici").addEventListener("click", () => {
    criteriLocali.medici.testo = "";
    document.getElementById("ricercaMedici").value = "";
    renderizzaMedici();
  });

  document.getElementById("filtroVisiteStato").addEventListener(
    "change",
    aggiornaCriteriVisiteDaControlli
  );
  document.getElementById("filtroVisiteDataIniziale").addEventListener(
    "change",
    aggiornaCriteriVisiteDaControlli
  );
  document.getElementById("filtroVisiteDataFinale").addEventListener(
    "change",
    aggiornaCriteriVisiteDaControlli
  );
  document.getElementById("filtroVisiteTesto").addEventListener(
    "input",
    aggiornaCriteriVisiteDaControlli
  );
  document.getElementById("azzeraFiltriVisite").addEventListener("click", azzeraFiltriVisite);
  document.getElementById("togglePrenotazioneVisita").addEventListener("click", () => {
    sincronizzaPrenotazioneVisitaMobile("toggle");
  });
  document.getElementById("toggleAltriFiltriVisite").addEventListener("click", () => {
    statoControlliVisiteMobile.altriFiltriAperti =
      !statoControlliVisiteMobile.altriFiltriAperti;
    sincronizzaAltriFiltriVisiteMobile();
  });

  // Azione primaria della sidebar: porta alla sezione Visite (in entrambi i ruoli).
  document.getElementById("sidebarAzione").addEventListener("click", () => {
    mostraSezione("visite", false, "cta");
    chiudiOffcanvasMobile();
  });

  // Form (creazione/modifica e azioni).
  document.getElementById("formPaziente").addEventListener("submit", salvaPaziente);
  document.getElementById("formMedico").addEventListener("submit", salvaMedico);
  document.getElementById("formVisita").addEventListener("submit", prenotaVisita);
  document.getElementById("formReferto").addEventListener("submit", creaReferto);

  const modalePaziente = document.getElementById("modalePaziente");
  modalePaziente.addEventListener("shown.bs.modal", () => {
    document.getElementById("pazienteNome").focus();
  });
  modalePaziente.addEventListener("hidden.bs.modal", () => {
    const origine = pulsanteOrigineModalePaziente;
    pulsanteOrigineModalePaziente = null;
    const destinazione = origine?.isConnected
      ? origine
      : document.getElementById("btnNuovoPaziente");
    window.setTimeout(() => {
      if (!document.querySelector(".modal.show")) destinazione?.focus();
    }, 100);
  });

  const modaleMedico = document.getElementById("modaleMedico");
  modaleMedico.addEventListener("shown.bs.modal", () => {
    document.getElementById("medicoNome").focus();
  });
  modaleMedico.addEventListener("hidden.bs.modal", () => {
    const origine = pulsanteOrigineModaleMedico;
    pulsanteOrigineModaleMedico = null;
    const destinazione = origine?.isConnected
      ? origine
      : document.getElementById("btnNuovoMedico");
    window.setTimeout(() => {
      if (!document.querySelector(".modal.show")) destinazione?.focus();
    }, 100);
  });

  const modaleConfermaAnnullamento = document.getElementById("modaleConfermaAnnullamento");
  modaleConfermaAnnullamento.addEventListener("shown.bs.modal", () => {
    document.getElementById("btnTornaIndietroAnnullamento").focus();
  });
  modaleConfermaAnnullamento.addEventListener("hide.bs.modal", (evento) => {
    if (annullamentoInCorso) evento.preventDefault();
  });
  modaleConfermaAnnullamento.addEventListener("hidden.bs.modal", () => {
    visitaDaAnnullare = null;
    impostaRichiestaAnnullamento(false);
    const pulsanteDaRipristinare = pulsanteOrigineAnnullamento;
    pulsanteOrigineAnnullamento = null;
    // Bootstrap completa il ripristino del proprio focus dopo hidden.bs.modal:
    // rimandiamo quindi il focus al ciclo successivo per tornare con certezza
    // al pulsante che aveva aperto il dialogo.
    if (pulsanteDaRipristinare?.isConnected) {
      window.setTimeout(() => pulsanteDaRipristinare.focus(), 100);
    }
  });
  document
    .getElementById("btnConfermaAnnullamento")
    .addEventListener("click", confermaAnnullamentoVisita);

  // Delegazione eventi sulle tabelle (pulsanti azione nelle righe).
  document.getElementById("tabellaPazienti").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-azione]");
    if (!btn) return;
    const id = Number(btn.dataset.id);
    if (btn.dataset.azione === "modifica") apriModalePaziente(trovaPaziente(id), btn);
    else if (btn.dataset.azione === "elimina") eliminaPaziente(id);
  });

  document.getElementById("tabellaMedici").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-azione]");
    if (!btn) return;
    const id = Number(btn.dataset.id);
    if (btn.dataset.azione === "modifica") apriModaleMedico(trovaMedico(id), btn);
    else if (btn.dataset.azione === "disattiva") disattivaMedico(id);
  });

  document.getElementById("tabellaVisite").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-azione]");
    if (!btn) return;
    const id = Number(btn.dataset.id);
    if (btn.dataset.azione === "effettua") effettuaVisita(id);
    else if (btn.dataset.azione === "annulla") apriConfermaAnnullamento(id, btn);
  });

  // Stato iniziale: carica i soggetti del ruolo di partenza, applica i
  // permessi e mostra la dashboard.
  sezioneCorrente = "dashboard";
  cambiaRuolo(document.getElementById("selettoreRuolo").value);
});

// Helper puri esportati soltanto nell'ambiente Node dei test automatici.
if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    abbreviaEtichettaAsse,
    applicaResetBozzaVisita,
    aggiornaTestoRiepilogo,
    calcolaDataConsenso,
    calcolaPrenotazioneMobileAperta,
    collegaMediaQueryUnaVolta,
    collegaNavigazioneUnaVolta,
    copiaContesto,
    configuraGraficoPerViewport,
    creaCelleMedico,
    creaCellePaziente,
    creaCelleVisita,
    creaChiaveContestoBozza,
    creaGestoreCambioContesto,
    creaRiepilogoCategorie,
    creaRiepilogoTemporale,
    creaStatoInterfacciaFiltriVisite,
    creaStatoBozzaVisitaVuota,
    deveAzzerareBozzaVisita,
    contaDateVisiteAttive,
    contaFiltriVisiteAttivi,
    descriviFiltriVisiteAttivi,
    descriviNumeroRisultati,
    eseguiInvioForm,
    filtraMedici,
    filtraPazienti,
    filtraVisite,
    impostaStatoEspanso,
    inviaForm,
    nomeCompattoSoggetto,
    normalizzaTestoRicerca,
    rigaVuota,
    sezioneValidaPerRuolo,
    spostaElementoDopo,
    spostaElementoInContenitore,
    statoNavigazionePerRuolo,
    titoloTooltipCompleto,
    validaIntervalloDate,
    vociNavigazionePerRuolo,
  };
}
