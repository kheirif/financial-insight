# Repository instructions

## Mission

Build an auditable, point-in-time causal investment research engine. The first
domain is semiconductor and AI-infrastructure public equities.

Read `CODEX.md`, `docs/architecture.md`, and
`docs/evaluation_protocol.md` before changing system behavior.

## Non-negotiable rules

- Never introduce future information into a historical forecast.
- Raw evidence and its lineage are append-only.
- Keep `first_published_at`, `last_updated_at`, `retrieved_at`, and
  `available_to_model_at` distinct.
- Represent corrections, confirmations, denials, and supersessions as new
  evidence and relations. Never rewrite history.
- Every causal edge and forecast must identify its supporting evidence.
- LLM output may propose hypotheses; it does not prove causality.
- Keep immediate, tactical, fundamental, and structural horizons separate.
- Do not add live order submission, brokerage credentials, or autonomous
  trading.
- Never claim that a backtest proves future profitability.
- Prefer typed, explicit, testable modules over speculative abstractions.
- Do not silently change public contracts or schemas.

## Development commands

Install locally:

```bash
python -m pip install -e .
```

Run all tests:

```bash
python -m unittest discover -s tests -v
```

Run the demonstration:

```bash
python examples/point_in_time_demo.py
```

## Change requirements

For every implementation task:

1. State assumptions.
2. Add or update tests.
3. Run the full test suite.
4. Explain schema or public API changes.
5. Report unresolved risks and edge cases.
6. Avoid unrelated refactoring.
7. Open a reviewable pull request; do not merge directly into `main`.
