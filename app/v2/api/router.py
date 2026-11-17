"""Technical root for the versioned V2 API namespace."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/v2", tags=["Platform V2"])


@router.get("")
def api_v2_root() -> dict[str, dict[str, str]]:
    return {"data": {"name": "Salus API", "version": "v2"}}
