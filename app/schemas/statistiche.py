"""Schemi Pydantic per le risposte degli endpoint di statistica."""

from pydantic import BaseModel

from app.models.visita import StatoVisita


class ConteggioPerSpecialita(BaseModel):
    """Numero di visite raggruppate per specialità."""

    specialita: str
    totale: int


class ConteggioPerStato(BaseModel):
    """Numero di visite raggruppate per stato."""

    stato: StatoVisita
    totale: int


class ConteggioPerMedico(BaseModel):
    """Numero di visite raggruppate per medico."""

    id_medico: int
    medico: str
    totale: int


class ConteggioPerPeriodo(BaseModel):
    """Numero di visite raggruppate per mese (formato AAAA-MM)."""

    periodo: str
    totale: int
