"""Endpoint REST per i referti.

La logica (visita esistente, stato EFFETTUATA, unicità) è in `services.referti`.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.referto import Referto
from app.schemas.referto import RefertoCreate, RefertoRead
from app.services import referti as servizio_referti

router = APIRouter(prefix="/referti", tags=["Referti"])


@router.post("", response_model=RefertoRead, status_code=status.HTTP_201_CREATED)
def crea_referto(dati: RefertoCreate, db: Session = Depends(get_db)) -> Referto:
    """Crea un referto per una visita EFFETTUATA (uno solo per visita)."""
    return servizio_referti.crea_referto(db, dati)


@router.get("", response_model=list[RefertoRead])
def elenca_referti(db: Session = Depends(get_db)) -> list[Referto]:
    """Restituisce l'elenco di tutti i referti."""
    return db.query(Referto).order_by(Referto.data_emissione.desc()).all()


@router.get("/{referto_id}", response_model=RefertoRead)
def leggi_referto(referto_id: int, db: Session = Depends(get_db)) -> Referto:
    """Restituisce un referto per id."""
    referto = db.get(Referto, referto_id)
    if referto is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Referto con id {referto_id} non trovato.",
        )
    return referto
