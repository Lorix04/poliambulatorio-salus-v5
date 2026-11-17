"""Endpoint REST per la gestione dei pazienti (CRUD)."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.paziente import Paziente
from app.models.visita import Visita
from app.schemas.paziente import PazienteCreate, PazienteRead, PazienteUpdate
from app.services.transazioni import commit_o_conflitto

router = APIRouter(prefix="/pazienti", tags=["Pazienti"])


@router.post("", response_model=PazienteRead, status_code=status.HTTP_201_CREATED)
def crea_paziente(dati: PazienteCreate, db: Session = Depends(get_db)) -> Paziente:
    """Crea un nuovo paziente. Il codice fiscale deve essere univoco."""
    cf = dati.codice_fiscale.upper()
    if db.query(Paziente).filter(Paziente.codice_fiscale == cf).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Esiste già un paziente con codice fiscale '{cf}'.",
        )
    paziente = Paziente(**dati.model_dump())
    paziente.codice_fiscale = cf
    db.add(paziente)
    db.commit()
    db.refresh(paziente)
    return paziente


@router.get("", response_model=list[PazienteRead])
def elenca_pazienti(db: Session = Depends(get_db)) -> list[Paziente]:
    """Restituisce l'elenco di tutti i pazienti."""
    return db.query(Paziente).order_by(Paziente.cognome, Paziente.nome).all()


@router.get("/{paziente_id}", response_model=PazienteRead)
def leggi_paziente(paziente_id: int, db: Session = Depends(get_db)) -> Paziente:
    """Restituisce un paziente per id."""
    paziente = db.get(Paziente, paziente_id)
    if paziente is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Paziente con id {paziente_id} non trovato.",
        )
    return paziente


@router.put("/{paziente_id}", response_model=PazienteRead)
def aggiorna_paziente(
    paziente_id: int,
    dati: PazienteUpdate,
    db: Session = Depends(get_db),
) -> Paziente:
    """Aggiorna i campi forniti di un paziente."""
    paziente = db.get(Paziente, paziente_id)
    if paziente is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Paziente con id {paziente_id} non trovato.",
        )
    for campo, valore in dati.model_dump(exclude_unset=True).items():
        setattr(paziente, campo, valore)
    db.commit()
    db.refresh(paziente)
    return paziente


@router.delete("/{paziente_id}", status_code=status.HTTP_204_NO_CONTENT)
def elimina_paziente(paziente_id: int, db: Session = Depends(get_db)) -> None:
    """Elimina fisicamente un paziente soltanto se non possiede visite."""
    paziente = db.get(Paziente, paziente_id)
    if paziente is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Paziente con id {paziente_id} non trovato.",
        )
    if db.query(Visita.id).filter(Visita.id_paziente == paziente_id).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Impossibile eliminare il paziente: è presente uno storico "
                "delle visite che deve essere conservato."
            ),
        )
    db.delete(paziente)
    commit_o_conflitto(
        db,
        "Impossibile eliminare il paziente perché conserva dati clinici collegati.",
    )
