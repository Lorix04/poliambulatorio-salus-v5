"""Schemi Pydantic per l'entità Medico."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class MedicoBase(BaseModel):
    """Campi comuni in input."""

    id_specialita: int
    nome: str = Field(..., min_length=1, max_length=100)
    cognome: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    numero_albo: str = Field(..., min_length=1, max_length=50)
    attivo: bool = True


class MedicoCreate(MedicoBase):
    """Schema per la creazione di un medico."""


class MedicoUpdate(BaseModel):
    """Schema per l'aggiornamento parziale di un medico."""

    id_specialita: int | None = None
    nome: str | None = Field(default=None, min_length=1, max_length=100)
    cognome: str | None = Field(default=None, min_length=1, max_length=100)
    email: EmailStr | None = None
    numero_albo: str | None = Field(default=None, min_length=1, max_length=50)
    attivo: bool | None = None

    @field_validator(
        "id_specialita", "nome", "cognome", "email", "numero_albo", "attivo"
    )
    @classmethod
    def rifiuta_null_sui_campi_obbligatori(cls, valore):
        """Un campo assente è ammesso; un campo obbligatorio esplicitamente null no."""
        if valore is None:
            raise ValueError("Il campo non può essere impostato a null.")
        return valore


class MedicoRead(MedicoBase):
    """Schema di output con identificativo e metadati."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
