"""Endpoint REST di sola lettura per le statistiche della dashboard.

Le aggregazioni sono delegate a `services.statistiche`.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.statistiche import (
    ConteggioPerMedico,
    ConteggioPerPeriodo,
    ConteggioPerSpecialita,
    ConteggioPerStato,
)
from app.services import statistiche as servizio_statistiche

router = APIRouter(prefix="/statistiche", tags=["Statistiche"])


@router.get("/visite-per-specialita", response_model=list[ConteggioPerSpecialita])
def visite_per_specialita(db: Session = Depends(get_db)) -> list[ConteggioPerSpecialita]:
    """Numero di visite raggruppate per specialità."""
    return servizio_statistiche.visite_per_specialita(db)


@router.get("/visite-per-stato", response_model=list[ConteggioPerStato])
def visite_per_stato(db: Session = Depends(get_db)) -> list[ConteggioPerStato]:
    """Numero di visite raggruppate per stato."""
    return servizio_statistiche.visite_per_stato(db)


@router.get("/visite-per-medico", response_model=list[ConteggioPerMedico])
def visite_per_medico(db: Session = Depends(get_db)) -> list[ConteggioPerMedico]:
    """Numero di visite raggruppate per medico."""
    return servizio_statistiche.visite_per_medico(db)


@router.get("/visite-per-periodo", response_model=list[ConteggioPerPeriodo])
def visite_per_periodo(db: Session = Depends(get_db)) -> list[ConteggioPerPeriodo]:
    """Numero di visite raggruppate per mese (AAAA-MM)."""
    return servizio_statistiche.visite_per_periodo(db)
