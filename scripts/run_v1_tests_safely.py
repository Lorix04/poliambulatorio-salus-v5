"""Run the legacy V1 pytest suite without exposing the repository SQLite DB."""

from __future__ import annotations

import argparse
import hashlib
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Protocol


class ProcessResult(Protocol):
    returncode: int


class SafeV1TestError(RuntimeError):
    """Raised when V1 test isolation or database integrity cannot be guaranteed."""


HashReader = Callable[[Path], str]
TemporaryDirectoryFactory = Callable[[], AbstractContextManager[str]]
ProcessRunner = Callable[..., ProcessResult]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def repository_root() -> Path:
    return Path(__file__).resolve().parents[1]


def run_v1_tests_safely(
    *,
    root: Path | None = None,
    python_executable: str | None = None,
    hash_reader: HashReader = sha256_file,
    temporary_directory_factory: TemporaryDirectoryFactory | None = None,
    process_runner: ProcessRunner = subprocess.run,
    allow_missing_protected_database: bool = False,
) -> int:
    """Run V1 tests in an external temporary cwd and verify the real DB hash."""

    repo_root = (root or repository_root()).resolve()
    real_database = repo_root / "poliambulatorio.db"
    database_existed = real_database.is_file()
    if not database_existed and not allow_missing_protected_database:
        raise SafeV1TestError("Protected V1 database was not found")

    before = hash_reader(real_database) if database_existed else None
    factory = temporary_directory_factory or (
        lambda: tempfile.TemporaryDirectory(prefix="salus-v1-tests-")
    )
    exit_code: int | None = None
    execution_error: Exception | None = None

    try:
        with factory() as temporary_name:
            temporary_root = Path(temporary_name).resolve()
            if temporary_root == repo_root or repo_root in temporary_root.parents:
                raise SafeV1TestError(
                    "Temporary V1 test directory must be outside the repository"
                )
            if not temporary_root.is_dir():
                raise SafeV1TestError("Temporary V1 test directory was not created")

            environment = os.environ.copy()
            existing_pythonpath = environment.get("PYTHONPATH")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (str(repo_root), existing_pythonpath) if part
            )
            environment["PYTHONDONTWRITEBYTECODE"] = "1"

            command = [
                python_executable or sys.executable,
                "-m",
                "pytest",
                str(repo_root / "tests"),
                "-q",
                "-p",
                "no:cacheprovider",
            ]
            completed = process_runner(
                command,
                cwd=temporary_root,
                env=environment,
                check=False,
            )
            exit_code = completed.returncode
    except SafeV1TestError as exc:
        execution_error = exc
    except Exception as exc:
        execution_error = SafeV1TestError(
            "V1 tests were not run because safe temporary isolation failed"
        )

    if database_existed:
        if not real_database.is_file():
            raise SafeV1TestError("Protected V1 database disappeared during the regression suite")
        after = hash_reader(real_database)
    else:
        if real_database.exists():
            raise SafeV1TestError("V1 regression suite created a database inside the repository")
        after = None
    if before != after:
        raise SafeV1TestError(
            "Protected V1 database hash changed while running the regression suite"
        )
    if execution_error is not None:
        raise execution_error
    if exit_code is None:
        raise SafeV1TestError("V1 pytest process was not invoked")
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--allow-missing-protected-db",
        action="store_true",
        help="CI-only mode for clean clones where the ignored V1 database is absent",
    )
    args = parser.parse_args()
    try:
        exit_code = run_v1_tests_safely(
            allow_missing_protected_database=args.allow_missing_protected_db
        )
    except SafeV1TestError as exc:
        print(f"SAFE V1 TEST RUNNER REFUSED: {exc}", file=sys.stderr)
        return 2
    if exit_code == 0:
        print("Protected V1 database SHA-256 unchanged; temporary test data removed.")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
