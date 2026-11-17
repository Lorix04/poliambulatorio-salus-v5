"""Endpoint REST per la gestione dei medici (CRUD)."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.medico import Medico
from app.models.specialita import Specialita
from app.schemas.medico import MedicoCreate, MedicoRead, MedicoUpdate
from app.services.transazioni import commit_o_conflitto

router = APIRouter(prefix="/medici", tags=["Medici"])


def _verifica_specialita_esistente(db: Session, id_specialita: int) -> None:
    """Solleva 404 se la specialità indicata non esiste."""
    if db.get(Specialita, id_specialita) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Specialità con id {id_specialita} non trovata.",
        )


@router.post("", response_model=MedicoRead, status_code=status.HTTP_201_CREATED)
def crea_medico(dati: MedicoCreate, db: Session = Depends(get_db)) -> Medico:
    """Crea un nuovo medico. Email e numero d'albo devono essere univoci."""
    _verifica_specialita_esistente(db, dati.id_specialita)
    if db.query(Medico).filter(Medico.email == dati.email).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Esiste già un medico con email '{dati.email}'.",
        )
    if db.query(Medico).filter(Medico.numero_albo == dati.numero_albo).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Esiste già un medico con numero albo '{dati.numero_albo}'.",
        )
    medico = Medico(**dati.model_dump())
    db.add(medico)
    commit_o_conflitto(
        db,
        "Impossibile creare il medico: email o numero d'albo già utilizzati.",
    )
    db.refresh(medico)
    return medico


@router.get("", response_model=list[MedicoRead])
def elenca_medici(
    solo_attivi: bool = False,
    db: Session = Depends(get_db),
) -> list[Medico]:
    """Restituisce l'elenco dei medici, opzionalmente solo quelli attivi."""
    query = db.query(Medico)
    if solo_attivi:
        query = query.filter(Medico.attivo.is_(True))
    return query.order_by(Medico.cognome, Medico.nome).all()


@router.get("/{medico_id}", response_model=MedicoRead)
def leggi_medico(medico_id: int, db: Session = Depends(get_db)) -> Medico:
    """Restituisce un medico per id."""
    medico = db.get(Medico, medico_id)
    if medico is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Medico con id {medico_id} non trovato.",
        )
    return medico


@router.put("/{medico_id}", response_model=MedicoRead)
def aggiorna_medico(
    medico_id: int,
    dati: MedicoUpdate,
    db: Session = Depends(get_db),
) -> Medico:
    """Aggiorna i campi forniti di un medico."""
    medico = db.get(Medico, medico_id)
    if medico is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Medico con id {medico_id} non trovato.",
        )
    aggiornamenti = dati.model_dump(exclude_unset=True)
    if "id_specialita" in aggiornamenti:
        _verifica_specialita_esistente(db, aggiornamenti["id_specialita"])
    if "email" in aggiornamenti and db.query(Medico).filter(
        Medico.email == aggiornamenti["email"],
        Medico.id != medico_id,
    ).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Esiste già un altro medico con email '{aggiornamenti['email']}'.",
        )
    if "numero_albo" in aggiornamenti and db.query(Medico).filter(
        Medico.numero_albo == aggiornamenti["numero_albo"],
        Medico.id != medico_id,
    ).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Esiste già un altro medico con numero albo "
                f"'{aggiornamenti['numero_albo']}'."
            ),
        )
    for campo, valore in aggiornamenti.items():
        setattr(medico, campo, valore)
    commit_o_conflitto(
        db,
        "Impossibile aggiornare il medico: email o numero d'albo già utilizzati.",
    )
    db.refresh(medico)
    return medico


@router.delete("/{medico_id}", status_code=status.HTTP_204_NO_CONTENT)
def elimina_medico(medico_id: int, db: Session = Depends(get_db)) -> None:
    """Disattiva (soft delete) un medico anziché eliminarlo.

    In ambito sanitario lo storico delle visite va preservato: invece di
    cancellare il medico (rischiando di violare i vincoli FK), lo si rende
    non attivo così da escluderlo da nuove prenotazioni.
    """
    medico = db.get(Medico, medico_id)
    if medico is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Medico con id {medico_id} non trovato.",
        )
    medico.attivo = False
    db.commit()
