# Financial Insight

Financial Insight is an auditable, point-in-time research platform for turning public evidence into testable causal investment hypotheses.

The project is deliberately **not** a headline-sentiment trading bot. Its analytical spine is:

```text
evidence -> versioned claims -> causal hypotheses -> empirical tests
         -> probability updates -> financial drivers -> scenarios
```

## Current milestone

This branch implements the first foundation: an immutable SQLite evidence repository with:

- separate publication, update, retrieval, and model-availability timestamps;
- point-in-time queries that exclude evidence unavailable at the requested cutoff;
- append-only article versions and claim-state changes;
- explicit correction, confirmation, denial, and supersession lineage;
- deterministic duplicate handling;
- database triggers that reject direct updates and deletes;
- migrations and tests for the storage contract.

No brokerage integration, order submission, live trading, or performance claim is included.

## Quick start

Python 3.11 or newer is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
python -m unittest discover -s tests -v
python examples/point_in_time_demo.py
```

## Minimal example

```python
from datetime import datetime, timezone
from financial_insight import EvidenceRecord, EvidenceStatus
from financial_insight.storage import SQLiteEvidenceRepository

repo = SQLiteEvidenceRepository(":memory:")
repo.add_evidence(
    EvidenceRecord.create(
        evidence_id="example-v1",
        canonical_url="https://example.com/report",
        source_name="Example Source",
        title="Prototype announced",
        body="A prototype was announced; commercial yield was not demonstrated.",
        claim_status=EvidenceStatus.REPORTED,
        first_published_at=datetime(2026, 1, 5, 12, tzinfo=timezone.utc),
        last_updated_at=datetime(2026, 1, 5, 12, tzinfo=timezone.utc),
        retrieved_at=datetime(2026, 1, 5, 12, 5, tzinfo=timezone.utc),
        available_to_model_at=datetime(2026, 1, 5, 12, 5, tzinfo=timezone.utc),
    )
)

visible = repo.list_evidence_as_of(
    datetime(2026, 1, 5, 12, 6, tzinfo=timezone.utc)
)
assert len(visible) == 1
```

## Repository map

- `AGENTS.md` — persistent engineering rules for coding agents.
- `CODEX.md` — implementation brief and milestone acceptance criteria.
- `docs/architecture.md` — system boundaries and target architecture.
- `docs/evaluation_protocol.md` — leakage-safe research evaluation.
- `docs/initial_causal_map.md` — first semiconductor example.
- `src/financial_insight/` — typed domain and repository implementation.
- `tests/` — unit and integrity tests.

## Research posture

LLMs may extract claims and propose causal hypotheses. They may not establish causality. Causal claims must be tested with point-in-time data, suitable controls, refutation tests, and prospective evaluation. Outputs are research support, not personalized investment advice.

## Status

The codebase is an engineering and research prototype. It has not demonstrated live trading profitability and should not be represented as doing so.
