"""Fixture condivise per i test.

I test girano su un database SQLite **in memoria**, completamente separato da
quello reale (`poliambulatorio.db`): la dependency `get_db` dell'app viene
sovrascritta per usare una sessione legata all'engine di test. In questo modo i
test non leggono né modificano i dati reali.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  registra i modelli su Base.metadata
from app.database import Base, get_db
from app.main import app


@pytest.fixture
def db_engine():
    """Crea un engine SQLite in memoria con tabelle pulite per ogni test.

    `StaticPool` + `check_same_thread=False` fanno sì che il database in memoria
    sia condiviso da tutte le connessioni aperte durante il test (altrimenti
    ogni connessione vedrebbe un DB vuoto e separato).
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture
def client(db_engine):
    """Client di test FastAPI con `get_db` sovrascritta sull'engine in memoria."""
    TestingSessionLocal = sessionmaker(
        bind=db_engine, autoflush=False, autocommit=False
    )

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def base(client):
    """Popola i dati minimi (specialità, medici, paziente) e ne restituisce gli id.

    Crea un medico attivo e uno non attivo per coprire i relativi scenari.
    """
    specialita = client.post(
        "/specialita", json={"nome": "Cardiologia", "descrizione": "Cuore"}
    ).json()

    medico_attivo = client.post(
        "/medici",
        json={
            "id_specialita": specialita["id"],
            "nome": "Marco",
            "cognome": "Rossi",
            "email": "marco.rossi@poliambulatorio.it",
            "numero_albo": "CA1001",
            "attivo": True,
        },
    ).json()

    medico_inattivo = client.post(
        "/medici",
        json={
            "id_specialita": specialita["id"],
            "nome": "Sara",
            "cognome": "Gallo",
            "email": "sara.gallo@poliambulatorio.it",
            "numero_albo": "PE4001",
            "attivo": False,
        },
    ).json()

    paziente = client.post(
        "/pazienti",
        json={
            "codice_fiscale": "RSSMRA85M01H501Z",
            "nome": "Mario",
            "cognome": "Russo",
            "data_nascita": "1985-08-01",
            "email": "mario.russo@email.it",
            "telefono": "3331112233",
            "consenso_privacy": True,
        },
    ).json()

    return {
        "specialita": specialita["id"],
        "medico_attivo": medico_attivo["id"],
        "medico_inattivo": medico_inattivo["id"],
        "paziente": paziente["id"],
    }
