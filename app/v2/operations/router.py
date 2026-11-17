"""Public, non-sensitive health and readiness endpoints."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.v2.operations.readiness import probe_readiness

router = APIRouter(tags=["Operations"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ALIVE"}


@router.get("/ready", response_model=None)
def ready(request: Request):
    result = probe_readiness(request.app.state.settings)
    storage = request.app.state.document_storage
    try:
        result.checks["document_storage"] = bool(storage and storage.probe())
    except Exception:
        result.checks["document_storage"] = False
    if all(result.checks.values()):
        return {"status": "READY", "checks": result.checks}
    return JSONResponse(
        status_code=503,
        content={
            "code": "NOT_READY",
            "message": "The service is not ready.",
            "details": {"checks": result.checks},
        },
    )
