"""Schemi Pydantic per l'entità Paziente."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class PazienteBase(BaseModel):
    """Campi comuni in input."""

    codice_fiscale: str = Field(..., min_length=16, max_length=16, examples=["RSSMRA85M01H501Z"])
    nome: str = Field(..., min_length=1, max_length=100)
    cognome: str = Field(..., min_length=1, max_length=100)
    data_nascita: date
    email: EmailStr
    telefono: str | None = Field(default=None, max_length=30)
    consenso_privacy: bool = False
    data_consenso: datetime | None = None


class PazienteCreate(PazienteBase):
    """Schema per la creazione di un paziente."""


class PazienteUpdate(BaseModel):
    """Schema per l'aggiornamento parziale di un paziente."""

    nome: str | None = Field(default=None, min_length=1, max_length=100)
    cognome: str | None = Field(default=None, min_length=1, max_length=100)
    data_nascita: date | None = None
    email: EmailStr | None = None
    telefono: str | None = Field(default=None, max_length=30)
    consenso_privacy: bool | None = None
    data_consenso: datetime | None = None

    @field_validator("nome", "cognome", "data_nascita", "email", "consenso_privacy")
    @classmethod
    def rifiuta_null_sui_campi_obbligatori(cls, valore):
        """Distingue un campo non inviato da un valore null non consentito."""
        if valore is None:
            raise ValueError("Il campo non può essere impostato a null.")
        return valore


class PazienteRead(PazienteBase):
    """Schema di output con identificativo e metadati."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
