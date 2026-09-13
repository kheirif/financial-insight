# AGENTS.md

## Mission

Build an auditable, point-in-time causal investment intelligence engine for public equities. The first domain is semiconductors and AI infrastructure.

Read these files before changing behavior:

1. `CODEX.md`
2. `docs/architecture.md`
3. `docs/data_model.md`
4. `docs/evaluation_protocol.md`
5. `docs/initial_causal_map.md`
6. `docs/mvp_plan.md`

## Non-negotiable rules

- Never introduce future information into a historical event, causal edge, scenario, forecast, or evaluation.
- Preserve `first_published_at`, `last_updated_at`, `retrieved_at`, and `available_to_model_at` as distinct concepts.
- Evidence, events, causal hypotheses, scenarios, and forecasts are immutable audit records.
- Represent corrections, denials, confirmations, and supersessions as new records linked through lineage.
- Every event, causal edge, scenario, and forecast must reference persisted evidence IDs.
- LLM output may propose a causal hypothesis; it may not establish causal validity.
- Keep immediate, tactical, fundamental, and structural horizons separate.
- Preserve model, prompt, ontology, data-snapshot, and information-cutoff provenance.
- Do not add live order placement, brokerage adapters, leverage, or credential handling.
- Do not describe backtests or model output as proven future performance.
- Never commit secrets, brokerage data, licensed source content, or personal financial records.
- Prefer typed, dependency-light, testable modules over speculative abstractions.
- Avoid unrelated refactoring in implementation pull requests.

## Repository discipline

- Work on a feature branch; do not commit directly to `main`.
- After each scoped ticket passes required local validation and CI on the tested PR head, merge it to `main` before starting the next ticket. Do not leave passing work in draft for another confirmation.
- Keep commits focused and explain schema or contract changes.
- Existing public contracts may change only when the task requires it and tests/documentation are updated in the same change.
- New persistent fields require a forward-only migration.
- Do not edit an applied migration. Add a new migration version instead.
- Database writes must be transactional.
- Exact retries should be idempotent; identifier conflicts must fail loudly.
- Query methods with an `as_of` parameter must enforce model availability, not publication time alone.

## Required validation

Run all commands before finishing:

```bash
python -m compileall -q src tests examples
PYTHONPATH=src python -m unittest discover -s tests -v
python -m pip install --no-deps --no-build-isolation -e .
python examples/point_in_time_repository.py
```

For every behavior change:

1. State assumptions.
2. Add or update tests.
3. Run the complete suite.
4. Explain migrations and public-contract changes.
5. Report unresolved risks and edge cases.
6. Confirm that no brokerage execution path was introduced.

## Current foundation

The SQLite repository, immutable evidence lineage, point-in-time queries, scenario storage, forecast storage, and mutation guards are implemented. The source registry, offline adapters, article relationships, structured claims, and versioned entity/mention layer are implemented. Immutable research reviews and adjudication preserve explicit decisions. The deterministic extraction baseline records rules provenance, exact source spans, and abstentions, with a frozen synthetic evaluation fixture.

Immutable event assemblies and horizon-specific temporal graph snapshots now pin
claims, mentions, entity versions, reviews, evidence, and analytical provenance.
Contemporaneous cycles are rejected; strictly lagged feedback must reach financial
drivers. Composed analytical writers preserve caller transactions with savepoints.

## Next scoped ticket

Implement versioned financial assumptions and scenario-specific operating/financial
ranges with monitoring requirements, following `CODEX.md` and
`docs/implementation_status.md`. Harden probability helpers for finite inputs and
extreme weights before using them in financial translation. Preserve explicit
cutoffs, immutable evidence references, horizon separation, and forward-only
migrations. Use synthetic fixtures and no external model/provider or brokerage calls.
