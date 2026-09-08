# Financial Insight

Financial Insight is an auditable, point-in-time foundation for a causal
investment-research engine. It is designed to answer questions such as:

> What was known at a particular time, which claims changed afterward, what
> causal channels were hypothesized, and which evidence a forecast actually
> used?

The current milestone is deliberately narrow. It provides immutable evidence
storage, document lineage, point-in-time queries, events, causal hypotheses,
forecasts, scenarios, and leakage controls. It does **not** ingest live news,
recommend trades, connect to a broker, or claim validated investment
performance.

## Why point-in-time integrity comes first

Historical research is invalid when a model can see a correction, revised
economic release, later filing, or outcome that was unavailable when the
forecast would have been made. Each evidence record therefore preserves four
separate timestamps:

- `first_published_at`
- `last_updated_at`
- `retrieved_at`
- `available_to_model_at`

Historical queries use `available_to_model_at`, not the most convenient
timestamp.

Corrections and denials are appended as new records linked to the earlier
record. SQLite triggers reject updates and deletes to research records, even
when SQL is executed outside the Python repository API.

## Quick start

Python 3.11 or later is required.

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
python examples/point_in_time_demo.py
```

## Package layout

```text
src/financial_insight/
  models.py       Typed domain records and timestamp validation
  repository.py   SQLite append-only repository and point-in-time reads
  schema.sql      Version 1 database schema and immutability triggers
  evaluation.py   Leakage-safe walk-forward splits and forecast metrics
  bayes.py        Small, explicit Bayesian update utilities

tests/
  test_models.py
  test_repository.py
  test_evaluation.py
  test_bayes.py
```

Architecture, validation rules, and the implementation roadmap are in `docs/`.

## Research and regulatory boundary

This software is for research and decision support. It does not provide
personalized financial advice, submit orders, or establish that any strategy
will be profitable. Historical simulations and calibrated forecasts can fail,
including for reasons not represented in the causal graph.
