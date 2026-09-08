# Codex implementation brief

## Product definition

Financial Insight is an explainable causal investment-research engine. It converts time-stamped public evidence into versioned claims, causal hypotheses, empirical tests, calibrated scenarios, and company financial-driver implications.

It is not a direct price oracle, autonomous trader, brokerage integration, or claim of proven investment performance.

## Analytical contract

```text
source document
  -> immutable evidence version
  -> claim and entity extraction
  -> event normalization
  -> temporal causal graph
  -> historical analogs and causal tests
  -> Bayesian scenario update
  -> revenue/margin/cash-flow/valuation transmission
  -> human-reviewed research output
```

## First milestone: immutable evidence repository

Implement a SQLite repository that makes future-information leakage difficult by construction.

### Required capabilities

- Store immutable evidence versions.
- Preserve these timestamps separately:
  - `first_published_at`
  - `last_updated_at`
  - `retrieved_at`
  - `available_to_model_at`
- Query the evidence set visible at an arbitrary historical cutoff.
- Represent corrections, confirmations, denials, and supersessions as new records connected by lineage edges.
- Handle duplicate article content deterministically.
- Reject mutation through both the repository API and direct SQL.
- Apply versioned, transactional schema migrations.
- Operate without network access or third-party dependencies.

### Acceptance tests

1. Evidence first available after time **T** is absent from a query as of **T**.
2. A corrected article preserves both original and corrected versions.
3. A denial does not delete or rewrite the earlier reported claim.
4. Retrying an identical insert is idempotent.
5. Reusing an evidence ID with different content raises an immutable conflict.
6. Duplicate URL/content submitted under a new ID resolves to the existing record.
7. Direct `UPDATE` and `DELETE` statements fail at the database layer.
8. Timestamps must be timezone-aware and stored in normalized UTC form.
9. Migration application is repeatable.
10. The complete test suite passes on supported Python versions.

## Deliberately excluded from this milestone

- News or filing API clients
- LLM calls and prompt orchestration
- Embeddings and vector databases
- Knowledge-graph databases
- Market-data or brokerage integrations
- Portfolio construction and order execution
- Backtest performance claims
- Personalized investment recommendations

## Next milestone after approval

Build a source registry and ingestion boundary that:

- captures raw response bytes and source metadata;
- computes content hashes before extraction;
- records first-seen and retrieval timestamps;
- detects document changes;
- creates evidence versions without mutation;
- enforces rate limits and source-specific terms;
- uses deterministic fixtures for tests.

Do not begin that milestone in the immutable-repository pull request.
