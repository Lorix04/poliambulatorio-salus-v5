"""Bound multipart bytes before Starlette spools uploaded files."""
from starlette.responses import JSONResponse
from app.v2.documents.storage import MAX_BYTES

class UploadLimitExceeded(Exception):
    pass

class DocumentUploadLimit:
    def __init__(self, app): self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != "/api/v2/documents" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        limit = MAX_BYTES + 65536  # bounded multipart field/header overhead
        total = 0
        async def bounded_receive():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > limit: raise UploadLimitExceeded()
            return message
        try:
            await self.app(scope, bounded_receive, send)
        except UploadLimitExceeded:
            response = JSONResponse({"code":"PAYLOAD_TOO_LARGE","message":"Document exceeds the size limit","details":{"max_bytes":MAX_BYTES}}, status_code=413)
            await response(scope, receive, send)
