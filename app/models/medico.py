"""Modello ORM dell'entità Medico."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.specialita import Specialita
    from app.models.visita import Visita


class Medico(Base):
    """Medico del poliambulatorio, associato a una specialità.

    Un medico appartiene a una sola specialità ed effettua molte visite.
    """

    __tablename__ = "medici"

    id: Mapped[int] = mapped_column(primary_key=True)
    id_specialita: Mapped[int] = mapped_column(ForeignKey("specialita.id"))
    nome: Mapped[str] = mapped_column(String(100))
    cognome: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    numero_albo: Mapped[str] = mapped_column(String(50), unique=True)
    attivo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # Relazioni
    specialita: Mapped["Specialita"] = relationship(back_populates="medici")
    visite: Mapped[list["Visita"]] = relationship(back_populates="medico")
