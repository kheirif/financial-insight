# MVP plan

## Milestone 1 — completed in this branch

Immutable, point-in-time storage:

- evidence records and source versions;
- correction/denial/confirmation lineage;
- events and attachments;
- causal hypotheses, forecasts, and scenarios;
- database-level immutability;
- deterministic duplicate behavior;
- timestamp-leakage tests; and
- CI.

## Milestone 2 — source adapters

Implement a small adapter contract and fixture-based ingestion. Begin with
local documents and a primary-source filing adapter. Preserve raw provenance,
rate-limit behavior, user agent, retrieval timestamps, and content hashes.

## Milestone 3 — claims and entities

Extract atomic claims; resolve issuers, products, technologies, countries,
suppliers, customers, financial line items, and dates. Require evidence spans
and confidence. Build an adjudication queue for low-confidence results.

## Milestone 4 — temporal causal graph

Represent:

- source and destination variables;
- sign and lag distribution;
- mechanism;
- necessary co-causes and blocking variables;
- prior and posterior confidence;
- supporting and contradictory evidence; and
- falsification conditions.

## Milestone 5 — empirical research harness

Add factor-adjusted event studies, matched analogs, synthetic controls,
difference-in-differences, placebo tests, and robustness reporting. Each method
must state its identification assumptions.

## Milestone 6 — scenarios and financial drivers

Translate approved causal channels into scenarios and issuer line items:
volume, price, market share, revenue, gross margin, operating expense, capital
expenditure, free cash flow, discount rate, and valuation range.

## Milestone 7 — prospective evaluation

Run the system in paper mode. Freeze forecasts before outcomes, resolve them
using pre-declared rules, measure calibration, and maintain a permanent failure
log.

## Milestone 8 — research interface

Create a human-review workflow showing facts, inferences, assumptions,
scenarios, sources, contradictions, and what would change the view. Keep
brokerage execution out of scope.
