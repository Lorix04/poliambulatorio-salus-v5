"""Funzioni di supporto ai test (date e creazione visite)."""

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.models.visita import StatoVisita, Visita


def iso_futuro(giorni: int = 1, ora: int = 10, minuto: int = 0) -> str:
    """Restituisce un datetime ISO sicuramente nel futuro."""
    d = (datetime.now() + timedelta(days=giorni)).replace(
        hour=ora, minute=minuto, second=0, microsecond=0
    )
    return d.isoformat()


def iso_passato(giorni: int = 1, ora: int = 10) -> str:
    """Restituisce un datetime ISO nel passato."""
    d = (datetime.now() - timedelta(days=giorni)).replace(
        hour=ora, minute=0, second=0, microsecond=0
    )
    return d.isoformat()


def prenota(client, base, data_ora: str | None = None, motivo: str = "Controllo"):
    """Prenota una visita (paziente e medico attivo di base) e ritorna la risposta."""
    payload = {
        "id_paziente": base["paziente"],
        "id_medico": base["medico_attivo"],
        "data_ora": data_ora or iso_futuro(),
        "motivo": motivo,
    }
    return client.post("/visite", json=payload)


def crea_visita_prenotata_passata(db_engine, base, giorni: int = 2) -> int:
    """Inserisce una visita PRENOTATA chiaramente passata nel DB temporaneo."""
    data_ora = (datetime.now() - timedelta(days=giorni)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )
    with Session(db_engine) as db:
        visita = Visita(
            id_paziente=base["paziente"],
            id_medico=base["medico_attivo"],
            data_ora=data_ora,
            stato=StatoVisita.PRENOTATA,
            motivo="Controllo passato",
        )
        db.add(visita)
        db.commit()
        db.refresh(visita)
        return visita.id


def crea_visita_effettuata(client, db_engine, base, giorni: int = 2) -> int:
    """Crea nel DB temporaneo una visita passata e la porta a EFFETTUATA."""
    visita_id = crea_visita_prenotata_passata(db_engine, base, giorni=giorni)
    client.patch(f"/visite/{visita_id}/effettua")
    return visita_id
