"""Modello ORM dell'entità Specialita."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.medico import Medico


class Specialita(Base):
    """Specialità medica del poliambulatorio (es. Cardiologia).

    Una specialità comprende molti medici (relazione uno-a-molti).
    """

    __tablename__ = "specialita"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    descrizione: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Medici appartenenti a questa specialità.
    medici: Mapped[list["Medico"]] = relationship(back_populates="specialita")
