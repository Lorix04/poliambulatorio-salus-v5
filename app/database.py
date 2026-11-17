"""Configurazione del database SQLite e gestione delle sessioni SQLAlchemy.

Definisce l'engine, la factory delle sessioni, la classe base dichiarativa
per i modelli ORM e la dependency `get_db` usata dai router.
"""

import sqlite3
from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# Percorso del file SQLite locale (creato nella cartella di lavoro corrente).
DATABASE_URL = "sqlite:///./poliambulatorio.db"


@event.listens_for(Engine, "connect")
def _abilita_foreign_keys_sqlite(dbapi_connection, _connection_record) -> None:
    """Abilita i vincoli FK su ogni connessione SQLite, incluse quelle di test."""
    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    cursore = dbapi_connection.cursor()
    try:
        cursore.execute("PRAGMA foreign_keys = ON")
    finally:
        cursore.close()

# `check_same_thread=False` è necessario perché FastAPI può usare più thread
# mentre SQLite, di default, vincola la connessione al thread che l'ha creata.
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
)

# Factory di sessioni: ogni richiesta otterrà una propria sessione.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Classe base dichiarativa comune a tutti i modelli ORM."""


def get_db() -> Generator[Session, None, None]:
    """Dependency FastAPI: apre una sessione DB e ne garantisce la chiusura.

    Da usare con `Depends(get_db)` nei router; la sessione viene chiusa
    automaticamente al termine della richiesta, anche in caso di errore.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
