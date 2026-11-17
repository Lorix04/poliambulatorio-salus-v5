"""Endpoint REST per le visite: prenotazione, lettura e transizioni di stato.

I router restano sottili: la logica di business risiede in `services.visite`.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.visita import StatoVisita, Visita
from app.schemas.visita import VisitaCreate, VisitaRead
from app.services import visite as servizio_visite

router = APIRouter(prefix="/visite", tags=["Visite"])


@router.post("", response_model=VisitaRead, status_code=status.HTTP_201_CREATED)
def prenota_visita(dati: VisitaCreate, db: Session = Depends(get_db)) -> Visita:
    """Prenota una visita applicando validazioni e controllo conflitto slot."""
    return servizio_visite.crea_visita(db, dati)


@router.get("", response_model=list[VisitaRead])
def elenca_visite(
    stato: StatoVisita | None = None,
    db: Session = Depends(get_db),
) -> list[Visita]:
    """Restituisce le visite, opzionalmente filtrate per stato."""
    query = db.query(Visita)
    if stato is not None:
        query = query.filter(Visita.stato == stato)
    return query.order_by(Visita.data_ora).all()


@router.get("/{visita_id}", response_model=VisitaRead)
def leggi_visita(visita_id: int, db: Session = Depends(get_db)) -> Visita:
    """Restituisce una visita per id."""
    visita = db.get(Visita, visita_id)
    if visita is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Visita con id {visita_id} non trovata.",
        )
    return visita


@router.patch("/{visita_id}/effettua", response_model=VisitaRead)
def effettua_visita(visita_id: int, db: Session = Depends(get_db)) -> Visita:
    """Segna la visita come EFFETTUATA (solo da PRENOTATA)."""
    return servizio_visite.effettua_visita(db, visita_id)


@router.patch("/{visita_id}/annulla", response_model=VisitaRead)
def annulla_visita(visita_id: int, db: Session = Depends(get_db)) -> Visita:
    """Annulla la visita (solo da PRENOTATA)."""
    return servizio_visite.annulla_visita(db, visita_id)
