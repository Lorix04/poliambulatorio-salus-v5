"""Endpoint REST per la gestione delle specialità (CRUD)."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.medico import Medico
from app.models.specialita import Specialita
from app.schemas.specialita import SpecialitaCreate, SpecialitaRead, SpecialitaUpdate
from app.services.transazioni import commit_o_conflitto

router = APIRouter(prefix="/specialita", tags=["Specialità"])


@router.post("", response_model=SpecialitaRead, status_code=status.HTTP_201_CREATED)
def crea_specialita(dati: SpecialitaCreate, db: Session = Depends(get_db)) -> Specialita:
    """Crea una nuova specialità. Il nome deve essere univoco."""
    if db.query(Specialita).filter(Specialita.nome == dati.nome).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Esiste già una specialità con nome '{dati.nome}'.",
        )
    specialita = Specialita(**dati.model_dump())
    db.add(specialita)
    commit_o_conflitto(
        db,
        f"Esiste già una specialità con nome '{dati.nome}'.",
    )
    db.refresh(specialita)
    return specialita


@router.get("", response_model=list[SpecialitaRead])
def elenca_specialita(db: Session = Depends(get_db)) -> list[Specialita]:
    """Restituisce l'elenco di tutte le specialità."""
    return db.query(Specialita).order_by(Specialita.nome).all()


@router.get("/{specialita_id}", response_model=SpecialitaRead)
def leggi_specialita(specialita_id: int, db: Session = Depends(get_db)) -> Specialita:
    """Restituisce una specialità per id."""
    specialita = db.get(Specialita, specialita_id)
    if specialita is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Specialità con id {specialita_id} non trovata.",
        )
    return specialita


@router.put("/{specialita_id}", response_model=SpecialitaRead)
def aggiorna_specialita(
    specialita_id: int,
    dati: SpecialitaUpdate,
    db: Session = Depends(get_db),
) -> Specialita:
    """Aggiorna i campi forniti di una specialità."""
    specialita = db.get(Specialita, specialita_id)
    if specialita is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Specialità con id {specialita_id} non trovata.",
        )
    aggiornamenti = dati.model_dump(exclude_unset=True)
    if "nome" in aggiornamenti and db.query(Specialita).filter(
        Specialita.nome == aggiornamenti["nome"],
        Specialita.id != specialita_id,
    ).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Esiste già un'altra specialità con nome "
                f"'{aggiornamenti['nome']}'."
            ),
        )
    for campo, valore in aggiornamenti.items():
        setattr(specialita, campo, valore)
    commit_o_conflitto(
        db,
        "Impossibile aggiornare la specialità: nome già utilizzato.",
    )
    db.refresh(specialita)
    return specialita


@router.delete("/{specialita_id}", status_code=status.HTTP_204_NO_CONTENT)
def elimina_specialita(specialita_id: int, db: Session = Depends(get_db)) -> None:
    """Elimina una specialità soltanto quando non è associata a medici."""
    specialita = db.get(Specialita, specialita_id)
    if specialita is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Specialità con id {specialita_id} non trovata.",
        )
    if db.query(Medico.id).filter(Medico.id_specialita == specialita_id).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Impossibile eliminare la specialità: è associata ad almeno "
                "un medico, anche se non attivo."
            ),
        )
    db.delete(specialita)
    commit_o_conflitto(
        db,
        "Impossibile eliminare la specialità perché conserva collegamenti storici.",
    )
