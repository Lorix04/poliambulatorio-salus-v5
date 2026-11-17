"""Punto di ingresso dell'applicazione FastAPI del poliambulatorio.

Configura i metadati per Swagger, crea le tabelle del database e include
tutti i router REST.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import models  # noqa: F401  registra i modelli su Base.metadata
from app.database import Base, engine
from app.routers import (
    medici,
    pazienti,
    referti,
    specialita,
    statistiche,
    visite,
)

# Crea le tabelle se non esistono (per un progetto reale si userebbe Alembic).
Base.metadata.create_all(bind=engine)

# Metadati dei tag: ordinano e descrivono i gruppi di endpoint in Swagger.
tags_metadata = [
    {"name": "Specialità", "description": "Anagrafica delle specialità mediche."},
    {"name": "Medici", "description": "Anagrafica dei medici e relativo stato."},
    {"name": "Pazienti", "description": "Anagrafica dei pazienti."},
    {
        "name": "Visite",
        "description": "Prenotazione e gestione del ciclo di vita delle visite.",
    },
    {"name": "Referti", "description": "Refertazione delle visite effettuate."},
    {"name": "Statistiche", "description": "Aggregazioni di sola lettura per la dashboard."},
]

app = FastAPI(
    title="Poliambulatorio – API",
    description=(
        "Backend per la gestione di un poliambulatorio privato: anagrafiche, "
        "prenotazione visite con controllo conflitti, macchina a stati delle "
        "visite, refertazione e statistiche.\n\n"
        "Progetto universitario – traccia PW 16 (settore sanitario)."
    ),
    version="1.0.0",
    openapi_tags=tags_metadata,
)

# CORS: il frontend è servito su un'altra porta (es. http://127.0.0.1:8080),
# quindi il browser effettua richieste cross-origin. Abilitiamo le origini
# locali usate in sviluppo per consentire le fetch dal frontend.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8080",
        "http://localhost:8080",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Inclusione dei router (un modulo per risorsa).
app.include_router(specialita.router)
app.include_router(medici.router)
app.include_router(pazienti.router)
app.include_router(visite.router)
app.include_router(referti.router)
app.include_router(statistiche.router)


@app.get("/", tags=["Stato servizio"])
def root() -> dict[str, str]:
    """Endpoint di cortesia: indica che l'API è attiva e dove trovare i docs."""
    return {"messaggio": "API Poliambulatorio attiva", "documentazione": "/docs"}
