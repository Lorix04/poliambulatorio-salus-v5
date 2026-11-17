"""Pacchetto dei modelli ORM.

Importa tutte le classi così che vengano registrate su `Base.metadata`
(necessario per `create_all`) e che le relazioni con riferimenti testuali
vengano risolte correttamente.
"""

from app.models.medico import Medico
from app.models.paziente import Paziente
from app.models.referto import Referto
from app.models.specialita import Specialita
from app.models.visita import StatoVisita, Visita

__all__ = [
    "Specialita",
    "Medico",
    "Paziente",
    "Visita",
    "StatoVisita",
    "Referto",
]
