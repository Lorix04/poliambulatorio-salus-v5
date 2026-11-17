"""Logica di business delle visite: prenotazione e macchina a stati.

Centralizza qui (e non nei router) i controlli su validità del paziente/medico,
data nel futuro, conflitto di slot e transizioni di stato consentite.
"""

from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.medico import Medico
from app.models.paziente import Paziente
from app.models.visita import StatoVisita, Visita
from app.schemas.visita import VisitaCreate

# Durata standard di una visita: usata per il controllo di sovrapposizione slot.
DURATA_SLOT_MINUTI = 30


def _intervalli_si_sovrappongono(
    inizio_a: datetime,
    fine_a: datetime,
    inizio_b: datetime,
    fine_b: datetime,
) -> bool:
    """Restituisce True se due intervalli temporali si sovrappongono."""
    return inizio_a < fine_b and inizio_b < fine_a


def crea_visita(db: Session, dati: VisitaCreate) -> Visita:
    """Prenota una nuova visita applicando tutte le regole di business.

    Solleva:
        404 se il paziente o il medico non esistono;
        409 se il medico non è attivo o se lo slot è in conflitto;
        422 se la data/ora non è nel futuro.
    """
    # 1. Il paziente deve esistere.
    paziente = db.get(Paziente, dati.id_paziente)
    if paziente is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Paziente con id {dati.id_paziente} non trovato.",
        )

    # 2. Il medico deve esistere ed essere attivo.
    medico = db.get(Medico, dati.id_medico)
    if medico is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Medico con id {dati.id_medico} non trovato.",
        )
    if not medico.attivo:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Il medico selezionato non è attivo: impossibile prenotare.",
        )

    # 3. La data/ora deve essere nel futuro.
    if dati.data_ora <= datetime.now():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="La data/ora della visita deve essere nel futuro.",
        )

    # 4. Controllo conflitto slot per lo stesso medico (visite non annullate).
    inizio_nuova = dati.data_ora
    fine_nuova = inizio_nuova + timedelta(minutes=DURATA_SLOT_MINUTI)

    visite_medico = db.scalars(
        select(Visita).where(
            Visita.id_medico == dati.id_medico,
            Visita.stato != StatoVisita.ANNULLATA,
        )
    ).all()

    for visita in visite_medico:
        inizio_esistente = visita.data_ora
        fine_esistente = inizio_esistente + timedelta(minutes=DURATA_SLOT_MINUTI)
        if _intervalli_si_sovrappongono(
            inizio_nuova, fine_nuova, inizio_esistente, fine_esistente
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Slot non disponibile: il medico ha già una visita "
                    f"che si sovrappone a partire dalle {inizio_esistente.isoformat()}."
                ),
            )

    # 5. Tutto valido: crea la visita in stato PRENOTATA.
    visita = Visita(
        id_paziente=dati.id_paziente,
        id_medico=dati.id_medico,
        data_ora=dati.data_ora,
        motivo=dati.motivo,
        stato=StatoVisita.PRENOTATA,
    )
    db.add(visita)
    db.commit()
    db.refresh(visita)
    return visita


def _carica_visita(db: Session, visita_id: int) -> Visita:
    """Carica una visita o solleva 404 se inesistente."""
    visita = db.get(Visita, visita_id)
    if visita is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Visita con id {visita_id} non trovata.",
        )
    return visita


def effettua_visita(db: Session, visita_id: int) -> Visita:
    """Transizione PRENOTATA → EFFETTUATA.

    Solleva 409 se la visita non è nello stato PRENOTATA.
    """
    visita = _carica_visita(db, visita_id)
    if visita.stato is not StatoVisita.PRENOTATA:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Transizione non valida: una visita in stato {visita.stato.value} "
                "non può essere segnata come EFFETTUATA (richiesto stato PRENOTATA)."
            ),
        )
    if visita.data_ora > datetime.now():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Una visita futura non può essere segnata come EFFETTUATA. "
                "Attendere che la data e l'ora della visita siano trascorse."
            ),
        )
    visita.stato = StatoVisita.EFFETTUATA
    db.commit()
    db.refresh(visita)
    return visita


def annulla_visita(db: Session, visita_id: int) -> Visita:
    """Transizione PRENOTATA → ANNULLATA.

    Solleva 409 se la visita non è nello stato PRENOTATA.
    """
    visita = _carica_visita(db, visita_id)
    if visita.stato is not StatoVisita.PRENOTATA:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Transizione non valida: una visita in stato {visita.stato.value} "
                "non può essere ANNULLATA (richiesto stato PRENOTATA)."
            ),
        )
    visita.stato = StatoVisita.ANNULLATA
    db.commit()
    db.refresh(visita)
    return visita
