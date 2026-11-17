"""Fail-closed tests for the versioned V1 regression runner."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.run_v1_tests_safely import SafeV1TestError, run_v1_tests_safely


def fake_repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    (root / "tests").mkdir(parents=True)
    (root / "poliambulatorio.db").write_bytes(b"protected-v1")
    return root


def external_directory_factory(tmp_path: Path):
    @contextmanager
    def factory():
        isolated = tmp_path / "external" / "test-cwd"
        isolated.mkdir(parents=True, exist_ok=True)
        yield str(isolated)

    return factory


def test_runner_executes_pytest_only_in_external_temporary_cwd(tmp_path: Path) -> None:
    root = fake_repository(tmp_path)
    observed: dict[str, object] = {}

    def fake_process(command, *, cwd, env, check):
        observed.update(command=command, cwd=cwd, env=env, check=check)
        assert not (cwd / "poliambulatorio.db").exists()
        (cwd / "poliambulatorio.db").write_bytes(b"temporary-v1")
        return SimpleNamespace(returncode=0)

    result = run_v1_tests_safely(
        root=root,
        temporary_directory_factory=external_directory_factory(tmp_path),
        process_runner=fake_process,
    )

    assert result == 0
    assert observed["cwd"] != root
    assert str(root) in observed["env"]["PYTHONPATH"]
    assert observed["command"][2:4] == ["pytest", str(root / "tests")]


def test_temporary_directory_failure_does_not_invoke_pytest(tmp_path: Path) -> None:
    root = fake_repository(tmp_path)
    invoked = False

    def failing_factory():
        raise OSError("temporary directory unavailable")

    def forbidden_process(*_args, **_kwargs):
        nonlocal invoked
        invoked = True
        raise AssertionError("pytest must not run")

    with pytest.raises(SafeV1TestError, match="safe temporary isolation failed"):
        run_v1_tests_safely(
            root=root,
            temporary_directory_factory=failing_factory,
            process_runner=forbidden_process,
        )
    assert invoked is False


def test_real_database_hash_change_fails_without_modifying_a_database(
    tmp_path: Path,
) -> None:
    root = fake_repository(tmp_path)
    hashes = iter(("BEFORE", "AFTER"))

    with pytest.raises(SafeV1TestError, match="hash changed"):
        run_v1_tests_safely(
            root=root,
            hash_reader=lambda _path: next(hashes),
            temporary_directory_factory=external_directory_factory(tmp_path),
            process_runner=lambda *_args, **_kwargs: SimpleNamespace(returncode=0),
        )


def test_normal_run_preserves_real_database_hash_and_exit_code(tmp_path: Path) -> None:
    root = fake_repository(tmp_path)
    initial = (root / "poliambulatorio.db").read_bytes()

    result = run_v1_tests_safely(
        root=root,
        temporary_directory_factory=external_directory_factory(tmp_path),
        process_runner=lambda *_args, **_kwargs: SimpleNamespace(returncode=7),
    )

    assert result == 7
    assert (root / "poliambulatorio.db").read_bytes() == initial


def test_clean_clone_mode_allows_absent_db_but_never_repository_creation(tmp_path: Path) -> None:
    root = tmp_path / "clean-clone"
    (root / "tests").mkdir(parents=True)

    assert run_v1_tests_safely(
        root=root,
        allow_missing_protected_database=True,
        temporary_directory_factory=external_directory_factory(tmp_path),
        process_runner=lambda *_args, **_kwargs: SimpleNamespace(returncode=0),
    ) == 0

    def unsafe_process(*_args, **_kwargs):
        (root / "poliambulatorio.db").write_bytes(b"unexpected")
        return SimpleNamespace(returncode=0)

    with pytest.raises(SafeV1TestError, match="created a database"):
        run_v1_tests_safely(
            root=root,
            allow_missing_protected_database=True,
            temporary_directory_factory=external_directory_factory(tmp_path),
            process_runner=unsafe_process,
        )
