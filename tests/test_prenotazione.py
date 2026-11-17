"""Test della logica di prenotazione visita (POST /visite)."""

from tests.helpers import iso_futuro, iso_passato, prenota


def test_prenotazione_valida(client, base):
    """Una prenotazione valida crea la visita in stato PRENOTATA (201)."""
    risposta = prenota(client, base, data_ora=iso_futuro(giorni=2, ora=9))
    assert risposta.status_code == 201
    corpo = risposta.json()
    assert corpo["stato"] == "PRENOTATA"
    assert corpo["id_paziente"] == base["paziente"]
    assert corpo["id_medico"] == base["medico_attivo"]


def test_conflitto_slot(client, base):
    """Due visite sovrapposte per lo stesso medico danno conflitto (409)."""
    quando = iso_futuro(giorni=2, ora=11)
    assert prenota(client, base, data_ora=quando).status_code == 201
    # Stesso medico, stessa ora -> sovrapposizione.
    seconda = prenota(client, base, data_ora=quando)
    assert seconda.status_code == 409
    assert "slot" in seconda.json()["detail"].lower()


def test_slot_adiacente_non_in_conflitto(client, base):
    """Due visite distanti 30 minuti (durata standard) non si sovrappongono."""
    assert prenota(client, base, data_ora=iso_futuro(giorni=2, ora=11, minuto=0)).status_code == 201
    # 30 minuti dopo: nessuna sovrapposizione, deve essere accettata.
    adiacente = prenota(client, base, data_ora=iso_futuro(giorni=2, ora=11, minuto=30))
    assert adiacente.status_code == 201


def test_data_nel_passato(client, base):
    """Una data/ora nel passato viene rifiutata (422)."""
    risposta = prenota(client, base, data_ora=iso_passato(giorni=1))
    assert risposta.status_code == 422


def test_medico_non_attivo(client, base):
    """Non si può prenotare con un medico non attivo (409)."""
    payload = {
        "id_paziente": base["paziente"],
        "id_medico": base["medico_inattivo"],
        "data_ora": iso_futuro(giorni=2, ora=12),
    }
    risposta = client.post("/visite", json=payload)
    assert risposta.status_code == 409
    assert "attivo" in risposta.json()["detail"].lower()


def test_paziente_inesistente(client, base):
    """Paziente inesistente -> 404."""
    payload = {
        "id_paziente": 9999,
        "id_medico": base["medico_attivo"],
        "data_ora": iso_futuro(giorni=2, ora=13),
    }
    assert client.post("/visite", json=payload).status_code == 404


def test_medico_inesistente(client, base):
    """Medico inesistente -> 404."""
    payload = {
        "id_paziente": base["paziente"],
        "id_medico": 9999,
        "data_ora": iso_futuro(giorni=2, ora=14),
    }
    assert client.post("/visite", json=payload).status_code == 404
