"""Regressioni su aggiornamenti parziali, unicità e transazioni."""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def _medico(client, medico_id):
    risposta = client.get(f"/medici/{medico_id}")
    assert risposta.status_code == 200
    return risposta.json()


def test_email_altro_medico_restituisce_409_senza_modifiche(client, base):
    altro = _medico(client, base["medico_inattivo"])
    prima = _medico(client, base["medico_attivo"])
    risposta = client.put(
        f"/medici/{base['medico_attivo']}",
        json={"nome": "Nome da non salvare", "email": altro["email"]},
    )
    assert risposta.status_code == 409
    assert "email" in risposta.json()["detail"].lower()
    dopo = _medico(client, base["medico_attivo"])
    assert dopo["nome"] == prima["nome"]
    assert dopo["email"] == prima["email"]


def test_numero_albo_altro_medico_restituisce_409_senza_modifiche(client, base):
    altro = _medico(client, base["medico_inattivo"])
    prima = _medico(client, base["medico_attivo"])
    risposta = client.put(
        f"/medici/{base['medico_attivo']}",
        json={"cognome": "Cognome da non salvare", "numero_albo": altro["numero_albo"]},
    )
    assert risposta.status_code == 409
    assert "albo" in risposta.json()["detail"].lower()
    dopo = _medico(client, base["medico_attivo"])
    assert dopo["cognome"] == prima["cognome"]
    assert dopo["numero_albo"] == prima["numero_albo"]


def test_medico_puo_mantenere_email_e_numero_albo(client, base):
    prima = _medico(client, base["medico_attivo"])
    risposta = client.put(
        f"/medici/{base['medico_attivo']}",
        json={"email": prima["email"], "numero_albo": prima["numero_albo"]},
    )
    assert risposta.status_code == 200


def test_aggiornamento_parziale_medico_resta_valido(client, base):
    prima = _medico(client, base["medico_attivo"])
    risposta = client.put(
        f"/medici/{base['medico_attivo']}", json={"nome": "Marcello"}
    )
    assert risposta.status_code == 200
    assert risposta.json()["nome"] == "Marcello"
    assert risposta.json()["email"] == prima["email"]


def test_null_su_campo_obbligatorio_medico_restituisce_422(client, base):
    prima = _medico(client, base["medico_attivo"])
    risposta = client.put(
        f"/medici/{base['medico_attivo']}", json={"email": None}
    )
    assert risposta.status_code == 422
    assert _medico(client, base["medico_attivo"])["email"] == prima["email"]


def test_nome_altra_specialita_restituisce_409_senza_modifiche(client, base):
    seconda = client.post(
        "/specialita", json={"nome": "Dermatologia", "descrizione": "Pelle"}
    ).json()
    risposta = client.put(
        f"/specialita/{seconda['id']}",
        json={"nome": "Cardiologia", "descrizione": "Da non salvare"},
    )
    assert risposta.status_code == 409
    assert "nome" in risposta.json()["detail"].lower()
    dopo = client.get(f"/specialita/{seconda['id']}").json()
    assert dopo["nome"] == "Dermatologia"
    assert dopo["descrizione"] == "Pelle"


def test_specialita_puo_mantenere_il_proprio_nome(client, base):
    risposta = client.put(
        f"/specialita/{base['specialita']}",
        json={"nome": "Cardiologia", "descrizione": "Descrizione aggiornata"},
    )
    assert risposta.status_code == 200
    assert risposta.json()["descrizione"] == "Descrizione aggiornata"


def test_null_sul_nome_specialita_restituisce_422(client, base):
    risposta = client.put(
        f"/specialita/{base['specialita']}", json={"nome": None}
    )
    assert risposta.status_code == 422


def test_integrity_error_medico_esegue_rollback(client, base, monkeypatch):
    rollback_eseguito = False
    rollback_originale = Session.rollback

    def commit_fallisce(self):
        raise IntegrityError("UPDATE medici", {}, Exception("vincolo"))

    def rollback_tracciato(self):
        nonlocal rollback_eseguito
        rollback_eseguito = True
        return rollback_originale(self)

    monkeypatch.setattr(Session, "commit", commit_fallisce)
    monkeypatch.setattr(Session, "rollback", rollback_tracciato)
    risposta = client.put(
        f"/medici/{base['medico_attivo']}", json={"nome": "Non salvato"}
    )
    assert risposta.status_code == 409
    assert rollback_eseguito is True


def test_integrity_error_specialita_esegue_rollback(client, base, monkeypatch):
    rollback_eseguito = False
    rollback_originale = Session.rollback

    def commit_fallisce(self):
        raise IntegrityError("UPDATE specialita", {}, Exception("vincolo"))

    def rollback_tracciato(self):
        nonlocal rollback_eseguito
        rollback_eseguito = True
        return rollback_originale(self)

    monkeypatch.setattr(Session, "commit", commit_fallisce)
    monkeypatch.setattr(Session, "rollback", rollback_tracciato)
    risposta = client.put(
        f"/specialita/{base['specialita']}", json={"descrizione": "Non salvata"}
    )
    assert risposta.status_code == 409
    assert rollback_eseguito is True
