# First Milestone Implementation Status

## Completed

- Repository operating instructions and scope boundaries
- Python package and continuous-integration configuration
- Immutable SQLite evidence repository
- Distinct publication, update, retrieval, and model-availability timestamps
- Point-in-time evidence and claim visibility
- Correction, confirmation, denial, and supersession lineage
- Exact-content idempotency scoped by source and canonical URI
- Independent attribution for the same content from different sources
- Append-only repository APIs
- SQLite triggers rejecting direct updates and deletes
- Immutable events, event-evidence links, and claims
- Schema foundations for causal hypotheses, scenarios, and forecasts
- Bayesian update, Brier score, scenario weighting, walk-forward split, and leakage-guard utilities
- Architecture, MVP, semiconductor causal-map, and evaluation documentation
- Unit-test and GitHub Actions coverage

## Test inventory

The direct fallback implementation defines 63 unit tests across:

- timestamp and domain validation
- point-in-time leakage prevention
- duplicate retry behavior
- evidence version history and lineage
- API and database immutability
- event and claim referential integrity
- claim-state preservation
- persistence and schema idempotency
- Bayesian updates and proper scoring
- scenario normalization and weighted values
- expanding-window evaluation splits
- point-in-time feature guards

The authoritative execution result is the latest GitHub Actions run on the pull-request head.

## Deliberate exclusions

- Live news or market-data connectors
- LLM provider integration
- Automated causal approval
- Brokerage connectivity
- Chase credentials or personal account information
- Live order placement
- Claims of profitable or proven performance

## Known limitations requiring later work

1. SQLite triggers deter ordinary mutation but are not a cryptographic audit ledger and can be removed by a privileged database operator.
2. Exact duplicate handling currently treats unchanged content from the same source and URI as an idempotent retry; metadata-only source changes may require a separate version policy.
3. The first schema is initialized in code. A production deployment should adopt numbered migration files and migration tooling before multiple environments exist.
4. Cross-process concurrency and high-volume ingestion require PostgreSQL stress testing.
5. Causal hypotheses, scenarios, and forecasts have foundational tables but need dedicated typed repositories and point-in-time APIs.
6. Historical LLM evaluation remains vulnerable to pretraining knowledge; prospective forecast logging is required.
7. No financial conclusion should be made from this storage milestone alone.

## Next ticket

Implement the source registry and immutable ingestion contracts, including source reliability metadata, document-version retrieval, retry behavior, correction detection, and point-in-time fixtures for SEC and issuer investor-relations documents. Keep external network calls behind interfaces and use deterministic fixtures in CI.
