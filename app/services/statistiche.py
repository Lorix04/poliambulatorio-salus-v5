"""Logica di aggregazione per le statistiche della dashboard.

Tutte le funzioni eseguono query di sola lettura con raggruppamento.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.medico import Medico
from app.models.specialita import Specialita
from app.models.visita import Visita
from app.schemas.statistiche import (
    ConteggioPerMedico,
    ConteggioPerPeriodo,
    ConteggioPerSpecialita,
    ConteggioPerStato,
)


def visite_per_specialita(db: Session) -> list[ConteggioPerSpecialita]:
    """Conta le visite raggruppandole per specialità del medico."""
    righe = db.execute(
        select(Specialita.nome, func.count(Visita.id))
        .join(Medico, Medico.id_specialita == Specialita.id)
        .join(Visita, Visita.id_medico == Medico.id)
        .group_by(Specialita.id)
        .order_by(func.count(Visita.id).desc())
    ).all()
    return [ConteggioPerSpecialita(specialita=nome, totale=totale) for nome, totale in righe]


def visite_per_stato(db: Session) -> list[ConteggioPerStato]:
    """Conta le visite raggruppandole per stato."""
    righe = db.execute(
        select(Visita.stato, func.count(Visita.id)).group_by(Visita.stato)
    ).all()
    return [ConteggioPerStato(stato=stato, totale=totale) for stato, totale in righe]


def visite_per_medico(db: Session) -> list[ConteggioPerMedico]:
    """Conta le visite raggruppandole per medico."""
    righe = db.execute(
        select(
            Medico.id,
            (Medico.cognome + " " + Medico.nome).label("medico"),
            func.count(Visita.id),
        )
        .join(Visita, Visita.id_medico == Medico.id)
        .group_by(Medico.id)
        .order_by(func.count(Visita.id).desc())
    ).all()
    return [
        ConteggioPerMedico(id_medico=id_medico, medico=medico, totale=totale)
        for id_medico, medico, totale in righe
    ]


def visite_per_periodo(db: Session) -> list[ConteggioPerPeriodo]:
    """Conta le visite raggruppandole per mese (formato AAAA-MM)."""
    # strftime di SQLite estrae anno-mese dal campo datetime.
    periodo = func.strftime("%Y-%m", Visita.data_ora)
    righe = db.execute(
        select(periodo, func.count(Visita.id))
        .group_by(periodo)
        .order_by(periodo)
    ).all()
    return [ConteggioPerPeriodo(periodo=mese, totale=totale) for mese, totale in righe]
