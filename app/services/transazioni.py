"""Utilità condivise per commit applicativi sicuri."""

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def commit_o_conflitto(db: Session, messaggio: str) -> None:
    """Esegue il commit e traduce un vincolo DB in 409 dopo il rollback."""
    try:
        db.commit()
    except IntegrityError as errore:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=messaggio,
        ) from errore
