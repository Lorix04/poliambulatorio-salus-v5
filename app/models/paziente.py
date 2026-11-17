"""Modello ORM dell'entità Paziente."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Date, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.visita import Visita


class Paziente(Base):
    """Paziente del poliambulatorio.

    Un paziente può prenotare molte visite (relazione uno-a-molti).
    """

    __tablename__ = "pazienti"

    id: Mapped[int] = mapped_column(primary_key=True)
    codice_fiscale: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    nome: Mapped[str] = mapped_column(String(100))
    cognome: Mapped[str] = mapped_column(String(100))
    data_nascita: Mapped[date] = mapped_column(Date)
    email: Mapped[str] = mapped_column(String(255))
    telefono: Mapped[str | None] = mapped_column(String(30), nullable=True)
    consenso_privacy: Mapped[bool] = mapped_column(Boolean, default=False)
    data_consenso: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # Visite prenotate dal paziente.
    visite: Mapped[list["Visita"]] = relationship(back_populates="paziente")
