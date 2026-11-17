"""Regressioni su foreign key e politiche di eliminazione."""

from tests.helpers import crea_visita_effettuata


def test_sqlite_foreign_keys_attive(db_engine):
    with db_engine.connect() as connessione:
        valore = connessione.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
    assert valore == 1


def test_elimina_paziente_senza_visite(client, base):
    risposta = client.delete(f"/pazienti/{base['paziente']}")
    assert risposta.status_code == 204
    assert client.get(f"/pazienti/{base['paziente']}").status_code == 404


def test_non_elimina_paziente_con_storico(client, db_engine, base):
    visita_id = crea_visita_effettuata(client, db_engine, base)
    referto = client.post(
        "/referti", json={"id_visita": visita_id, "diagnosi": "Storico clinico"}
    ).json()
    risposta = client.delete(f"/pazienti/{base['paziente']}")
    assert risposta.status_code == 409
    assert "storico" in risposta.json()["detail"].lower()
    assert client.get(f"/pazienti/{base['paziente']}").status_code == 200
    assert client.get(f"/visite/{visita_id}").status_code == 200
    assert client.get(f"/referti/{referto['id']}").status_code == 200


def test_elimina_specialita_senza_medici(client, base):
    specialita = client.post(
        "/specialita", json={"nome": "Neurologia", "descrizione": None}
    ).json()
    risposta = client.delete(f"/specialita/{specialita['id']}")
    assert risposta.status_code == 204
    assert client.get(f"/specialita/{specialita['id']}").status_code == 404


def test_non_elimina_specialita_associata_e_non_cascata(client, db_engine, base):
    visita_id = crea_visita_effettuata(client, db_engine, base)
    referto = client.post(
        "/referti", json={"id_visita": visita_id, "diagnosi": "Storico clinico"}
    ).json()
    risposta = client.delete(f"/specialita/{base['specialita']}")
    assert risposta.status_code == 409
    assert "medic" in risposta.json()["detail"].lower()
    assert client.get(f"/specialita/{base['specialita']}").status_code == 200
    assert client.get(f"/medici/{base['medico_attivo']}").status_code == 200
    assert client.get(f"/medici/{base['medico_inattivo']}").status_code == 200
    assert client.get(f"/visite/{visita_id}").status_code == 200
    assert client.get(f"/referti/{referto['id']}").status_code == 200


def test_non_elimina_specialita_con_solo_medico_inattivo(client, base):
    specialita = client.post(
        "/specialita", json={"nome": "Radiologia", "descrizione": None}
    ).json()
    medico = client.post(
        "/medici",
        json={
            "id_specialita": specialita["id"],
            "nome": "Anna",
            "cognome": "Blu",
            "email": "anna.blu@example.com",
            "numero_albo": "RA2001",
            "attivo": False,
        },
    ).json()
    risposta = client.delete(f"/specialita/{specialita['id']}")
    assert risposta.status_code == 409
    assert client.get(f"/medici/{medico['id']}").status_code == 200
