"""Private filesystem adapter. Keys and display names are server generated."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
import struct
import uuid
import zlib

MAX_BYTES = 10 * 1024 * 1024
REPOSITORY = Path(__file__).resolve().parents[3]
KEY = re.compile(r"(development|test|demo|production_like)/[0-9a-f]{32}/[0-9a-f]{32}\.(pdf|png|jpg)")


class StorageError(RuntimeError):
    """Deliberately carries no path, filename or bytes."""


@dataclass(frozen=True)
class StoredFile:
    key: str
    size: int
    sha256: str
    mime: str
    extension: str


def detect_content(data: bytes, filename: str, declared_mime: str) -> tuple[str, str]:
    if not data or len(data) > MAX_BYTES:
        raise StorageError("Invalid document size")
    if not filename or Path(filename).name != filename or any(c in filename for c in '/\\:\x00\r\n'):
        raise StorageError("Invalid display filename")
    extension = Path(filename).suffix.lower()
    mime = None
    if data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF"):
        if any(marker in data.lower() for marker in (b"/javascript", b"/launch", b"/embeddedfile", b"<script", b"/openaction")):
            raise StorageError("Active document content is not permitted")
        mime = "application/pdf"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        offset, first, ended = 8, True, False
        while offset + 12 <= len(data):
            size = struct.unpack(">I", data[offset:offset+4])[0]
            kind = data[offset+4:offset+8]
            end = offset + 12 + size
            if end > len(data) or size > MAX_BYTES:
                raise StorageError("Invalid PNG structure")
            chunk = data[offset+8:offset+8+size]
            crc = struct.unpack(">I", data[offset+8+size:end])[0]
            if zlib.crc32(kind + chunk) & 0xffffffff != crc or (first and (kind != b"IHDR" or size != 13)):
                raise StorageError("Invalid PNG structure")
            first = False
            offset = end
            if kind == b"IEND":
                ended = size == 0 and offset == len(data)
                break
        if not ended:
            raise StorageError("Invalid PNG structure")
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        if b"<script" in data.lower() or b"%PDF-" in data:
            raise StorageError("Mixed document formats")
        mime = "image/jpeg"
    expected = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
    if mime is None or expected.get(extension) != mime or declared_mime != mime:
        raise StorageError("Document format mismatch")
    return mime, "jpg" if mime == "image/jpeg" else extension[1:]


class PrivateDocumentStorage:
    def __init__(self, root: Path, environment: str):
        candidate = root.absolute()
        if candidate.resolve().is_relative_to(REPOSITORY) or any(part.lower() in {"frontend", "static", "public", "wwwroot", "htdocs"} for part in candidate.resolve().parts):
            raise StorageError("Document storage must be private")
        self.root = candidate.resolve()
        self.environment = environment
        if environment not in {"development", "test", "demo", "production_like"}:
            raise StorageError("Invalid storage environment")
        self._check_path(candidate)
        self.root.mkdir(mode=0o700, parents=False, exist_ok=True)
        self._check_path(self.root)
        if os.name != "nt" and self.root.stat().st_mode & 0o077:
            raise StorageError("Private directory permissions are required")

    def _check_path(self, path):
        for component in (path, *path.parents):
            if component.exists() and (component.is_symlink() or getattr(component, "is_junction", lambda: False)()):
                raise StorageError("Redirected storage path is not permitted")

    def path(self, key):
        if not KEY.fullmatch(key) or not key.startswith(self.environment + "/"):
            raise StorageError("Invalid storage key")
        path = self.root / key
        self._check_path(path)
        if not path.resolve().is_relative_to(self.root):
            raise StorageError("Invalid storage path")
        return path

    def store(self, data, filename, declared_mime, organization_public_id):
        mime, extension = detect_content(data, filename, declared_mime)
        key = f"{self.environment}/{organization_public_id.hex}/{uuid.uuid4().hex}.{extension}"
        target = self.path(key)
        target.parent.parent.mkdir(mode=0o700, exist_ok=True)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        self._check_path(target)
        temporary = target.parent / (uuid.uuid4().hex + ".tmp")
        created = False
        try:
            with temporary.open("xb") as stream:
                created = True
                if os.name != "nt": os.chmod(temporary, 0o600)
                stream.write(data); stream.flush(); os.fsync(stream.fileno())
            # link is atomic and refuses replacement of a preexisting target.
            os.link(temporary, target)
        finally:
            if created:
                temporary.unlink(missing_ok=True)
        return StoredFile(key, len(data), hashlib.sha256(data).hexdigest(), mime, extension)

    def read(self, stored):
        path = self.path(stored.key)
        try:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(path, flags), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != stored.size:
                    raise StorageError("Document integrity check failed")
                data = stream.read(MAX_BYTES + 1)
            if len(data) != stored.size or hashlib.sha256(data).hexdigest() != stored.sha256:
                raise StorageError("Document integrity check failed")
            return data
        except OSError:
            raise StorageError("Document unavailable") from None

    def remove_owned(self, stored):
        path = self.path(stored.key)
        # Never delete a file that has been replaced or modified externally.
        self.read(stored)
        path.unlink()

    def probe(self):
        self._check_path(self.root)
        probe = self.root / (".probe-" + uuid.uuid4().hex)
        created = False
        try:
            with probe.open("xb") as stream:
                created = True
                stream.write(b"salus-storage-probe")
            return probe.read_bytes() == b"salus-storage-probe"
        finally:
            if created: probe.unlink(missing_ok=True)
