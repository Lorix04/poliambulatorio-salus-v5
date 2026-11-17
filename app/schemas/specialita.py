"""Schemi Pydantic per l'entità Specialita."""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SpecialitaBase(BaseModel):
    """Campi comuni in input."""

    nome: str = Field(..., min_length=2, max_length=100, examples=["Cardiologia"])
    descrizione: str | None = Field(default=None, max_length=2000)


class SpecialitaCreate(SpecialitaBase):
    """Schema per la creazione di una specialità."""


class SpecialitaUpdate(BaseModel):
    """Schema per l'aggiornamento parziale di una specialità."""

    nome: str | None = Field(default=None, min_length=2, max_length=100)
    descrizione: str | None = Field(default=None, max_length=2000)

    @field_validator("nome")
    @classmethod
    def rifiuta_nome_null(cls, valore):
        """Il nome può essere assente in un update parziale, ma non null."""
        if valore is None:
            raise ValueError("Il nome non può essere impostato a null.")
        return valore


class SpecialitaRead(SpecialitaBase):
    """Schema di output con identificativo."""

    model_config = ConfigDict(from_attributes=True)

    id: int
