"""Use the PostgreSQL 17 client inside an explicitly selected CI test container."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
from typing import Sequence


SAFE_CONTAINER = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")


class ContainerClientError(RuntimeError):
    pass


def _container() -> str:
    value = os.environ.get("SALUS_CI_POSTGRES_CONTAINER", "")
    if not SAFE_CONTAINER.fullmatch(value):
        raise ContainerClientError("explicit CI PostgreSQL container is required")
    return value


def _container_arguments(arguments: Sequence[str]) -> tuple[list[str], Path | None]:
    translated: list[str] = []
    host_file: Path | None = None
    skip_next = False
    for index, argument in enumerate(arguments):
        if skip_next:
            skip_next = False
            continue
        if argument in {"--host", "--port"}:
            skip_next = True
            continue
        if argument.startswith("--host=") or argument.startswith("--port="):
            continue
        if argument.startswith("--file="):
            host_file = Path(argument.split("=", 1)[1])
            continue
        translated.append(argument)
    return translated, host_file


def run_container_client(
    command: Sequence[str], *, env=None, capture_output=False, check=False
) -> subprocess.CompletedProcess:
    """Match subprocess.run for pg_dump/pg_restore using a guarded container."""

    if not command or Path(command[0]).name not in {"pg_dump", "pg_restore"}:
        raise ContainerClientError("only pg_dump and pg_restore are supported")
    tool = Path(command[0]).name
    arguments, output_file = _container_arguments(command[1:])
    input_file: Path | None = None
    if tool == "pg_restore":
        if not arguments:
            raise ContainerClientError("pg_restore archive path is missing")
        input_file = Path(arguments.pop())
        if not input_file.is_file():
            raise ContainerClientError("pg_restore archive is missing")
    password = (env or os.environ).get("PGPASSWORD", "")
    docker_command = [
        "docker", "exec", "-i", "-e", "PGPASSWORD", _container(), tool,
        "--host", "127.0.0.1", "--port", "5432", *arguments,
    ]
    stdin = input_file.open("rb") if input_file else None
    stdout = None
    if output_file:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        stdout = output_file.open("wb")
    try:
        result = subprocess.run(
            docker_command,
            input=None,
            stdin=stdin,
            stdout=stdout if stdout else (subprocess.PIPE if capture_output else None),
            stderr=subprocess.PIPE if capture_output else None,
            env={**os.environ, "PGPASSWORD": password},
            check=check,
        )
    finally:
        if stdin:
            stdin.close()
        if stdout:
            stdout.close()
    return result
