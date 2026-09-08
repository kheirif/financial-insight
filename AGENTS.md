# AGENTS.md

## Mission

Build an auditable, point-in-time causal investment research engine. The initial domain is semiconductor and AI-infrastructure public equities.

Read these documents before changing behavior:

- `CODEX.md`
- `docs/architecture.md`
- `docs/evaluation_protocol.md`
- `docs/initial_causal_map.md`
- `docs/mvp_plan.md`

## Non-negotiable rules

- Never introduce future information into a historical forecast or replay.
- Preserve immutable evidence and complete version/claim lineage.
- Keep `first_published_at`, `last_updated_at`, `retrieved_at`, and `available_to_model_at` semantically distinct.
- Every consequential claim and causal edge must be traceable to evidence IDs.
- LLM output may propose hypotheses; it may not establish causality.
- Keep market-reaction, tactical, fundamental, and structural horizons separate.
- Do not add brokerage-order submission, live trading, leverage, or autonomous execution.
- Do not commit credentials, private portfolio data, paid-vendor data, or secrets.
- Prefer typed, testable modules and explicit contracts over speculative abstractions.
- Do not silently change schemas or public APIs.

## Development commands

Install and run the complete test suite:

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

Run the example:

```bash
python examples/point_in_time_demo.py
```

## Change requirements

For every implementation task:

1. State assumptions.
2. Add or update tests.
3. Run the complete test suite.
4. Explain schema or API changes.
5. Report unresolved risks and edge cases.
6. Avoid unrelated refactoring.

## Storage invariants

- Evidence rows and lineage rows are append-only.
- Corrections, confirmations, denials, and supersessions are new evidence records plus explicit relations.
- Point-in-time reads filter on `available_to_model_at`, not publication time.
- An evidence ID may be retried idempotently only with an identical canonical payload.
- A canonical URL and content hash identify duplicate content deterministically.
- Database-level guards must reject `UPDATE` and `DELETE`, including direct SQL outside the repository API.
