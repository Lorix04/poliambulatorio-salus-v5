"""Schemi Pydantic per l'entità Visita."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.visita import StatoVisita


class VisitaCreate(BaseModel):
    """Schema per la prenotazione di una visita.

    Nota: la validazione "data nel futuro" e il controllo di conflitto slot
    sono logica di business e vengono eseguiti nel service, non qui.
    """

    id_paziente: int
    id_medico: int
    data_ora: datetime = Field(..., examples=["2026-07-15T10:30:00"])
    motivo: str | None = Field(default=None, max_length=2000)

    @field_validator("data_ora")
    @classmethod
    def normalizza_data_ora(cls, valore: datetime) -> datetime:
        """Converte eventuali datetime con timezone in datetime "naive".

        Il database memorizza datetime senza fuso orario: uniformiamo
        l'input per evitare confronti tra valori aware e naive.
        """
        if valore.tzinfo is not None:
            valore = valore.astimezone().replace(tzinfo=None)
        return valore


class VisitaRead(BaseModel):
    """Schema di output di una visita."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    id_paziente: int
    id_medico: int
    data_ora: datetime
    stato: StatoVisita
    motivo: str | None
    created_at: datetime
