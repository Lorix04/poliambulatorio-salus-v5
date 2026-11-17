"""Schemi Pydantic per l'entità Referto."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RefertoCreate(BaseModel):
    """Schema per la creazione di un referto.

    Se `data_emissione` non viene fornita, il service usa l'istante corrente.
    """

    id_visita: int
    diagnosi: str = Field(..., min_length=1, max_length=5000)
    data_emissione: datetime | None = None

    @field_validator("data_emissione")
    @classmethod
    def normalizza_data_emissione(cls, valore: datetime | None) -> datetime | None:
        """Uniforma le date timezone-aware al formato naive usato dal database."""
        if valore is not None and valore.tzinfo is not None:
            return valore.astimezone().replace(tzinfo=None)
        return valore


class RefertoRead(BaseModel):
    """Schema di output di un referto."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    id_visita: int
    diagnosi: str
    data_emissione: datetime
    created_at: datetime
