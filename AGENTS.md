# Salus repository guidance

Before V2 work, read `docs/v2/README.md`, `docs/v2/roadmap.md`,
`docs/v2/decisions.md`, and `docs/v2/traceability-matrix.md`.

- Treat V1, its SQLite database, backup, frontend, and `seed.py` as protected.
- Run V1 backend tests only through
  `.venv\Scripts\python.exe scripts/run_v1_tests_safely.py`; direct legacy
  pytest from the repository root is unsafe.
- Never run `seed.py` casually.
- Mutative V2 tests require the complete test-database guard.
- Work on one explicitly authorized roadmap phase at a time.
- Never push unless the user explicitly authorizes it.
