"""Modello ORM dell'entità Referto."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.visita import Visita


class Referto(Base):
    """Referto medico associato a una visita effettuata.

    Il vincolo UNIQUE su `id_visita` impone la relazione uno-a-uno:
    a ogni visita può corrispondere al massimo un referto.
    """

    __tablename__ = "referti"

    id: Mapped[int] = mapped_column(primary_key=True)
    id_visita: Mapped[int] = mapped_column(ForeignKey("visite.id"), unique=True)
    diagnosi: Mapped[str] = mapped_column(Text)
    data_emissione: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # Visita a cui il referto si riferisce.
    visita: Mapped["Visita"] = relationship(back_populates="referto")
