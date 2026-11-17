"""Modello ORM dell'entità Visita e relativo enum di stato."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Enum, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.medico import Medico
    from app.models.paziente import Paziente
    from app.models.referto import Referto


class StatoVisita(str, enum.Enum):
    """Stati ammessi per una visita (macchina a stati)."""

    PRENOTATA = "PRENOTATA"
    EFFETTUATA = "EFFETTUATA"
    ANNULLATA = "ANNULLATA"


class Visita(Base):
    """Visita prenotata da un paziente presso un medico.

    Ha uno stato gestito da una macchina a stati esplicita e può generare
    al massimo un referto (relazione uno-a-uno).
    """

    __tablename__ = "visite"

    id: Mapped[int] = mapped_column(primary_key=True)
    id_paziente: Mapped[int] = mapped_column(ForeignKey("pazienti.id"))
    id_medico: Mapped[int] = mapped_column(ForeignKey("medici.id"))
    data_ora: Mapped[datetime] = mapped_column(DateTime, index=True)
    stato: Mapped[StatoVisita] = mapped_column(
        Enum(StatoVisita),
        default=StatoVisita.PRENOTATA,
    )
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # Relazioni
    paziente: Mapped["Paziente"] = relationship(back_populates="visite")
    medico: Mapped["Medico"] = relationship(back_populates="visite")
    referto: Mapped["Referto | None"] = relationship(
        back_populates="visita",
        uselist=False,
        cascade="all, delete-orphan",
    )
