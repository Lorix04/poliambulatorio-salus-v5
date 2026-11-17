"""Popolamento del database con dati di esempio.

Esegue un reset completo (drop + create) e inserisce specialità, medici,
pazienti, visite nei tre stati e alcuni referti.

Uso:
    python seed.py
"""

from datetime import date, datetime, timedelta

from app.database import Base, SessionLocal, engine
from app.models.medico import Medico
from app.models.paziente import Paziente
from app.models.referto import Referto
from app.models.specialita import Specialita
from app.models.visita import StatoVisita, Visita


def popola() -> None:
    """Ricrea le tabelle e inserisce i dati di esempio."""
    # Reset completo per avere un seed riproducibile.
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        adesso = datetime.now()

        # --- Specialità ---------------------------------------------------
        cardiologia = Specialita(nome="Cardiologia", descrizione="Diagnosi e cura delle malattie del cuore.")
        dermatologia = Specialita(nome="Dermatologia", descrizione="Patologie della pelle e degli annessi cutanei.")
        ortopedia = Specialita(nome="Ortopedia", descrizione="Apparato muscolo-scheletrico.")
        pediatria = Specialita(nome="Pediatria", descrizione="Salute dell'età evolutiva.")
        db.add_all([cardiologia, dermatologia, ortopedia, pediatria])
        db.flush()  # assegna gli id senza chiudere la transazione

        # --- Medici -------------------------------------------------------
        medici = [
            Medico(specialita=cardiologia, nome="Marco", cognome="Rossi",
                   email="marco.rossi@poliambulatorio.it", numero_albo="CA1001", attivo=True),
            Medico(specialita=cardiologia, nome="Elena", cognome="Bianchi",
                   email="elena.bianchi@poliambulatorio.it", numero_albo="CA1002", attivo=True),
            Medico(specialita=dermatologia, nome="Luca", cognome="Verdi",
                   email="luca.verdi@poliambulatorio.it", numero_albo="DE2001", attivo=True),
            Medico(specialita=ortopedia, nome="Giulia", cognome="Neri",
                   email="giulia.neri@poliambulatorio.it", numero_albo="OR3001", attivo=True),
            Medico(specialita=pediatria, nome="Sara", cognome="Gallo",
                   email="sara.gallo@poliambulatorio.it", numero_albo="PE4001", attivo=False),
        ]
        db.add_all(medici)

        # --- Pazienti -----------------------------------------------------
        pazienti = [
            Paziente(codice_fiscale="RSSMRA85M01H501Z", nome="Mario", cognome="Russo",
                     data_nascita=date(1985, 8, 1), email="mario.russo@email.it",
                     telefono="3331112233", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="VRDLGU90A41F205X", nome="Luigia", cognome="Verdi",
                     data_nascita=date(1990, 1, 1), email="luigia.verdi@email.it",
                     telefono="3332223344", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="BNCFNC78T20L219K", nome="Francesco", cognome="Bianco",
                     data_nascita=date(1978, 12, 20), email="francesco.bianco@email.it",
                     telefono="3333334455", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="CNTGLI92E45F205R", nome="Giulia", cognome="Conti",
                     data_nascita=date(1992, 5, 5), email="giulia.conti@email.it",
                     telefono="3334445566", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="FRRMRC80A01F205T", nome="Marco", cognome="Ferrari",
                     data_nascita=date(1980, 1, 1), email="marco.ferrari@email.it",
                     telefono="3335556677", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="SPSNNA95H61F839U", nome="Anna", cognome="Esposito",
                     data_nascita=date(1995, 6, 21), email="anna.esposito@email.it",
                     telefono="3336667788", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="RMNPLA75L15H501V", nome="Paolo", cognome="Romano",
                     data_nascita=date(1975, 7, 15), email="paolo.romano@email.it",
                     telefono="3337778899", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="GRCSFO00T51F205W", nome="Sofia", cognome="Greco",
                     data_nascita=date(2000, 12, 11), email="sofia.greco@email.it",
                     telefono="3338889900", consenso_privacy=True, data_consenso=adesso),
            Paziente(codice_fiscale="MRNDVD88C10L219Y", nome="Davide", cognome="Marino",
                     data_nascita=date(1988, 3, 10), email="davide.marino@email.it",
                     telefono="3339990011", consenso_privacy=False, data_consenso=None),
        ]
        db.add_all(pazienti)
        db.flush()

        # --- Visite ------------------------------------------------------
        # Definite in forma tabellare per rendere evidente la distribuzione
        # su pazienti, medici, mesi e stati. Ogni riga è:
        #   (indice paziente, indice medico, giorni rispetto ad "adesso",
        #    ora, minuto, motivo, tipo)
        # dove "tipo" è: eff = EFFETTUATA, ann = ANNULLATA, pren = PRENOTATA.
        #
        # Gli offset sono relativi al momento dell'esecuzione: quelli negativi
        # cadono nel passato (visite effettuate o annullate), quelli positivi
        # nel futuro (visite prenotate). Con la data odierna le visite si
        # distribuiscono da aprile a ottobre, così il grafico dell'andamento
        # per periodo ha un punto per ciascun mese. Gli offset sono tutti
        # distinti, quindi nessuna coppia di visite dello stesso medico si
        # sovrappone.
        EFF, ANN, PREN = StatoVisita.EFFETTUATA, StatoVisita.ANNULLATA, StatoVisita.PRENOTATA
        dati_visite = [
            # --- Passato: aprile -> inizio luglio (effettuate e annullate) ---
            (0, 1, -92, 9, 0, "Ecocardiogramma di controllo.", "eff"),
            (3, 2, -86, 10, 30, "Mappatura dei nei.", "eff"),
            (4, 4, -78, 11, 0, "Visita pediatrica di controllo.", "eff"),
            (2, 3, -70, 15, 0, "Dolore lombare persistente.", "eff"),
            (1, 0, -64, 8, 30, "Controllo pressione arteriosa.", "eff"),
            (5, 2, -58, 12, 0, "Dermatite da contatto.", "ann"),
            (0, 3, -50, 16, 0, "Distorsione alla caviglia.", "eff"),
            (6, 2, -44, 9, 30, "Controllo nevo sospetto.", "eff"),
            (7, 1, -38, 14, 0, "Holter pressorio 24 ore.", "eff"),
            (2, 0, -32, 11, 30, "Elettrocardiogramma.", "eff"),
            (8, 3, -26, 10, 0, "Visita ortopedica.", "ann"),
            (4, 4, -20, 15, 30, "Bilancio di salute.", "eff"),
            (3, 2, -14, 9, 0, "Rimozione di verruca.", "eff"),
            (5, 0, -8, 12, 30, "Visita cardiologica.", "eff"),
            (1, 3, -6, 16, 30, "Dolore al ginocchio.", "eff"),
            (0, 1, -4, 10, 0, "Ecocardiogramma.", "eff"),
            (6, 2, -3, 11, 0, "Psoriasi, controllo periodico.", "ann"),
            (2, 4, -1, 15, 0, "Controllo pediatrico.", "eff"),
            # --- Futuro: luglio -> ottobre (prenotate) ---------------------
            (0, 0, 5, 9, 0, "Controllo pressione.", "pren"),
            (3, 3, 12, 10, 30, "Visita ortopedica.", "pren"),
            (7, 2, 19, 11, 30, "Visita dermatologica.", "pren"),
            (1, 1, 26, 8, 30, "Visita cardiologica.", "pren"),
            (5, 3, 33, 15, 0, "Controllo post-frattura.", "pren"),
            (2, 0, 45, 9, 30, "Elettrocardiogramma da sforzo.", "pren"),
            (8, 2, 54, 12, 0, "Controllo dermatologico.", "pren"),
            (4, 1, 66, 10, 0, "Visita cardiologica.", "pren"),
            (6, 3, 75, 16, 0, "Visita ortopedica.", "pren"),
            (0, 2, 86, 14, 30, "Controllo dei nei.", "pren"),
            (3, 0, 98, 9, 0, "Visita cardiologica di controllo.", "pren"),
        ]
        stato_da_tipo = {"eff": EFF, "ann": ANN, "pren": PREN}
        visite = []
        visita_per_offset = {}  # offset -> Visita, per collegare i referti
        for idx_paz, idx_med, giorni, ora, minuto, motivo, tipo in dati_visite:
            data_ora = (adesso + timedelta(days=giorni)).replace(
                hour=ora, minute=minuto, second=0, microsecond=0
            )
            visita = Visita(
                paziente=pazienti[idx_paz],
                medico=medici[idx_med],
                data_ora=data_ora,
                stato=stato_da_tipo[tipo],
                motivo=motivo,
            )
            visite.append(visita)
            visita_per_offset[giorni] = visita
        db.add_all(visite)
        db.flush()

        # --- Referti (solo per alcune visite EFFETTUATE) -----------------
        # Non tutte le visite effettuate sono refertate: quelle senza referto
        # restano disponibili per la creazione del referto nell'interfaccia.
        # Ogni riga collega il referto alla visita tramite il suo offset.
        dati_referti = [
            (-92, "Funzione cardiaca nella norma."),
            (-86, "Nei benigni, controllo annuale consigliato."),
            (-70, "Lombalgia aspecifica, prescritta terapia conservativa."),
            (-64, "Ipertensione lieve, avviato monitoraggio domiciliare."),
            (-50, "Distorsione di primo grado, riposo funzionale."),
            (-44, "Nevo benigno, nessun intervento necessario."),
            (-38, "Tracciato pressorio nella norma."),
            (-32, "Ritmo sinusale regolare."),
            (-6, "Lieve gonalgia, consigliata fisioterapia."),
            (-4, "Lieve insufficienza mitralica, follow-up a sei mesi."),
        ]
        referti = [
            Referto(
                visita=visita_per_offset[offset],
                diagnosi=diagnosi,
                data_emissione=visita_per_offset[offset].data_ora,
            )
            for offset, diagnosi in dati_referti
        ]
        db.add_all(referti)

        db.commit()
        print("Database popolato con successo:")
        print(f"  - {len([cardiologia, dermatologia, ortopedia, pediatria])} specialità")
        print(f"  - {len(medici)} medici")
        print(f"  - {len(pazienti)} pazienti")
        print(f"  - {len(visite)} visite")
        print(f"  - {len(referti)} referti")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    popola()
