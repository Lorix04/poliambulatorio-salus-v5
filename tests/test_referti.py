"""Test delle regole di refertazione (POST /referti)."""

from datetime import datetime, timedelta

from tests.helpers import crea_visita_effettuata, prenota


def test_referto_su_visita_effettuata(client, db_engine, base):
    """Si può creare un referto per una visita EFFETTUATA (201)."""
    visita_id = crea_visita_effettuata(client, db_engine, base)
    risposta = client.post(
        "/referti", json={"id_visita": visita_id, "diagnosi": "Esito regolare."}
    )
    assert risposta.status_code == 201
    assert risposta.json()["id_visita"] == visita_id


def test_no_doppio_referto(client, db_engine, base):
    """Non è possibile creare due referti per la stessa visita (409)."""
    visita_id = crea_visita_effettuata(client, db_engine, base)
    primo = client.post("/referti", json={"id_visita": visita_id, "diagnosi": "A"})
    assert primo.status_code == 201
    secondo = client.post("/referti", json={"id_visita": visita_id, "diagnosi": "B"})
    assert secondo.status_code == 409


def test_referto_su_visita_prenotata(client, base):
    """Non si può refertare una visita ancora PRENOTATA (409)."""
    visita_id = prenota(client, base).json()["id"]
    risposta = client.post(
        "/referti", json={"id_visita": visita_id, "diagnosi": "X"}
    )
    assert risposta.status_code == 409
    assert "effettuata" in risposta.json()["detail"].lower()


def test_referto_su_visita_inesistente(client, base):
    """Referto su una visita inesistente -> 404."""
    risposta = client.post("/referti", json={"id_visita": 9999, "diagnosi": "X"})
    assert risposta.status_code == 404


def test_referto_con_data_valida(client, db_engine, base):
    visita_id = crea_visita_effettuata(client, db_engine, base, giorni=3)
    data_visita = datetime.fromisoformat(client.get(f"/visite/{visita_id}").json()["data_ora"])
    risposta = client.post(
        "/referti",
        json={
            "id_visita": visita_id,
            "diagnosi": "Decorso regolare.",
            "data_emissione": (data_visita + timedelta(hours=2)).isoformat(),
        },
    )
    assert risposta.status_code == 201


def test_referto_non_puo_precedere_visita(client, db_engine, base):
    visita_id = crea_visita_effettuata(client, db_engine, base, giorni=3)
    data_visita = datetime.fromisoformat(client.get(f"/visite/{visita_id}").json()["data_ora"])
    risposta = client.post(
        "/referti",
        json={
            "id_visita": visita_id,
            "diagnosi": "Data non valida.",
            "data_emissione": (data_visita - timedelta(hours=1)).isoformat(),
        },
    )
    assert risposta.status_code == 422
    assert "preced" in risposta.json()["detail"].lower()


def test_referto_non_puo_avere_data_futura(client, db_engine, base):
    visita_id = crea_visita_effettuata(client, db_engine, base, giorni=3)
    risposta = client.post(
        "/referti",
        json={
            "id_visita": visita_id,
            "diagnosi": "Data non valida.",
            "data_emissione": (datetime.now() + timedelta(days=10)).isoformat(),
        },
    )
    assert risposta.status_code == 422
    assert "futur" in risposta.json()["detail"].lower()
