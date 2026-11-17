"""Internal-only operational metrics endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from app.v2.observability.metrics import collect_outbox_snapshot


router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    try:
        snapshot = collect_outbox_snapshot(
            request.app.state.session_factory, request.app.state.clock.now()
        )
        content = request.app.state.metrics.render(
            outbox=snapshot, pool=request.app.state.engine.pool
        )
    except Exception:
        return PlainTextResponse("metrics unavailable\n", status_code=503)
    return PlainTextResponse(
        content,
        media_type="text/plain; version=0.0.4; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )
