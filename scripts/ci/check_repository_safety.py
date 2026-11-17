"""Reject tracked local data and unmistakable credential material."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
SECRET_MARKERS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bghp_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
)


class RepositorySafetyError(RuntimeError):
    pass


def check_paths(root: Path, relative_paths: list[str]) -> None:
    for relative in relative_paths:
        normalized = relative.replace("\\", "/")
        name = Path(normalized).name
        if (
            name == ".env"
            or (name.startswith(".env.") and name != ".env.example")
            or normalized.startswith(".venv")
            or name.lower().endswith((".db", ".sqlite", ".sqlite3", ".dump"))
        ):
            raise RepositorySafetyError(f"forbidden tracked artifact: {normalized}")
        path = root / relative
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if any(pattern.search(content) for pattern in SECRET_MARKERS):
            raise RepositorySafetyError(f"credential marker found in {normalized}")


def tracked_paths(root: Path = ROOT) -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True
    )
    return [item.decode("utf-8") for item in result.stdout.split(b"\0") if item]


def main() -> int:
    try:
        paths = tracked_paths()
        check_paths(ROOT, paths)
    except (RepositorySafetyError, subprocess.CalledProcessError) as exc:
        print(f"repository safety failed: {exc}", file=sys.stderr)
        return 1
    print(f"Checked {len(paths)} tracked paths; no local database or credential marker found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
