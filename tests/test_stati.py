"""Test della macchina a stati delle visite (PATCH effettua/annulla)."""

from tests.helpers import crea_visita_prenotata_passata, iso_futuro, prenota


def test_effettua_visita_passata_da_prenotata(client, db_engine, base):
    """Una visita passata PRENOTATA può diventare EFFETTUATA."""
    visita_id = crea_visita_prenotata_passata(db_engine, base)
    risposta = client.patch(f"/visite/{visita_id}/effettua")
    assert risposta.status_code == 200
    assert risposta.json()["stato"] == "EFFETTUATA"


def test_non_effettua_visita_futura(client, base):
    """Una visita futura non può essere segnata come EFFETTUATA."""
    visita_id = prenota(client, base, data_ora=iso_futuro(giorni=10)).json()["id"]
    risposta = client.patch(f"/visite/{visita_id}/effettua")
    assert risposta.status_code == 409
    assert "futur" in risposta.json()["detail"].lower()
    assert client.get(f"/visite/{visita_id}").json()["stato"] == "PRENOTATA"


def test_annulla_da_prenotata(client, base):
    """PRENOTATA -> ANNULLATA è una transizione valida (200)."""
    visita_id = prenota(client, base).json()["id"]
    risposta = client.patch(f"/visite/{visita_id}/annulla")
    assert risposta.status_code == 200
    assert risposta.json()["stato"] == "ANNULLATA"


def test_effettua_due_volte(client, db_engine, base):
    """Effettuare una visita già EFFETTUATA è una transizione non valida (409)."""
    visita_id = crea_visita_prenotata_passata(db_engine, base)
    assert client.patch(f"/visite/{visita_id}/effettua").status_code == 200
    assert client.patch(f"/visite/{visita_id}/effettua").status_code == 409


def test_annulla_visita_effettuata(client, db_engine, base):
    """Annullare una visita EFFETTUATA non è consentito (409)."""
    visita_id = crea_visita_prenotata_passata(db_engine, base)
    client.patch(f"/visite/{visita_id}/effettua")
    assert client.patch(f"/visite/{visita_id}/annulla").status_code == 409


def test_effettua_visita_annullata(client, base):
    """Effettuare una visita ANNULLATA non è consentito (409)."""
    visita_id = prenota(client, base).json()["id"]
    client.patch(f"/visite/{visita_id}/annulla")
    assert client.patch(f"/visite/{visita_id}/effettua").status_code == 409


def test_transizione_visita_inesistente(client, base):
    """Transizione su una visita inesistente -> 404."""
    assert client.patch("/visite/9999/effettua").status_code == 404
