# Development Guide

## Environment

Use Python 3.11 or later.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install "setuptools>=68"
python -m pip install --no-deps --no-build-isolation -e .
```

Setuptools is the build backend declared in `pyproject.toml`. Install it in the
virtual environment before using `--no-build-isolation`; fresh Python environments
may not include it. No runtime third-party dependency is currently required.

## Validation commands

```bash
python -m compileall -q src tests examples
PYTHONPATH=src python -m unittest discover -s tests -v
python -m pip install --no-deps --no-build-isolation -e .
python examples/point_in_time_repository.py
python examples/deterministic_ingestion.py
python examples/sec_filing_ingestion.py
python examples/article_family_clustering.py
python examples/system_walkthrough.py
```

GitHub Actions runs the same core checks on Python 3.11, 3.12, and 3.13.
The system walkthrough emits JSON from synthetic fixtures; see
[system validation](system_validation.md) for interpretation and saved results.

## Branch workflow

1. Create one feature branch per bounded ticket.
2. Read `AGENTS.md` and the relevant design documents.
3. Add tests before or alongside behavior.
4. Run the complete suite.
5. Open a draft pull request with assumptions, schema changes, tests, and unresolved risks.
6. Do not merge until CI is green and the causal/financial assumptions have also been reviewed.

## Adding a migration

1. Add a new `Migration` entry with a version higher than every existing version.
2. Never alter a migration already applied outside a disposable local database.
3. Use additive schema changes where possible.
4. Preserve append-only triggers; a migration that must transform data should explicitly control and restore them.
5. Add a test that opens a database at the previous schema version and upgrades it.

## Testing philosophy

Repository tests should cover both application behavior and database invariants:

- point-in-time visibility;
- exact retry idempotency;
- conflicting immutable IDs;
- future-evidence rejection;
- correction/denial lineage;
- raw SQL mutation rejection;
- persistence across reopen;
- scenario and forecast referential consistency.

Use synthetic source text and synthetic financial values. Do not commit licensed articles, personal portfolios, or credentials.
