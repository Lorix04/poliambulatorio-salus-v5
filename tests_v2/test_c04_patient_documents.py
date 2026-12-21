"""C04 D6 (C04-F35 / PAT-SEC-02.6): the document summary carries the safe metadata the Patient UI shows (generic file
name, detected type, size) and never storage or integrity internals. Pure test, no database."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.v2.documents.service import DocumentService


def test_document_summary_exposes_only_safe_display_metadata() -> None:
    row = SimpleNamespace(public_id=uuid4(), kind="CLINICAL", category="REPORT", status="AVAILABLE", version=1,
                          display_filename="document.pdf", detected_mime="application/pdf", declared_mime="text/plain",
                          byte_size=2048, sha256="a" * 64, storage_key="org/secret/key", uploader_user_id=7,
                          organization_id=3, extension="pdf", legal_hold=False,
                          created_at=datetime(2026, 12, 20, 18, 15, 4, tzinfo=timezone.utc))
    summary = DocumentService.summary(row)
    assert (summary["file_name"], summary["mime_type"], summary["size_bytes"]) == ("document.pdf", "application/pdf", 2048)
    # C11 D-FIG-54 (owner decision 2026-12-20): the upload time tells two attachments apart (every stored name is generic)
    assert summary["created_at"] == "2026-12-20T18:15:04+00:00"
    assert set(summary) == {"public_id", "kind", "category", "status", "version", "file_name", "mime_type", "size_bytes", "created_at"}
