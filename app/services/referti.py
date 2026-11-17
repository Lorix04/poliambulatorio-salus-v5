"""Logica di business dei referti.

Un referto può essere emesso solo per una visita EFFETTUATA e una sola volta
per visita (vincolo UNIQUE sul DB, gestito qui in modo esplicito).
"""

from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.referto import Referto
from app.models.visita import StatoVisita, Visita
from app.schemas.referto import RefertoCreate
from app.services.transazioni import commit_o_conflitto


def crea_referto(db: Session, dati: RefertoCreate) -> Referto:
    """Crea un referto per una visita effettuata.

    Solleva:
        404 se la visita non esiste;
        409 se la visita non è EFFETTUATA o ha già un referto.
    """
    # 1. La visita deve esistere.
    visita = db.get(Visita, dati.id_visita)
    if visita is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Visita con id {dati.id_visita} non trovata.",
        )

    # 2. La visita deve essere in stato EFFETTUATA.
    if visita.stato is not StatoVisita.EFFETTUATA:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Impossibile refertare: la visita deve essere in stato EFFETTUATA "
                f"(stato attuale: {visita.stato.value})."
            ),
        )

    # 3. Una sola refertazione per visita (controllo esplicito oltre al vincolo DB).
    if visita.referto is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La visita ha già un referto associato.",
        )

    # 4. La data deve essere coerente con la visita e non può essere futura.
    adesso = datetime.now()
    data_emissione = dati.data_emissione or adesso
    if data_emissione < visita.data_ora:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="La data di emissione non può precedere la data della visita.",
        )
    if data_emissione > adesso:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="La data di emissione del referto non può essere futura.",
        )

    referto = Referto(
        id_visita=dati.id_visita,
        diagnosi=dati.diagnosi,
        data_emissione=data_emissione,
    )
    db.add(referto)
    commit_o_conflitto(
        db,
        "Impossibile creare il referto: la visita ha già un referto associato.",
    )
    db.refresh(referto)
    return referto
