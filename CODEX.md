# Codex implementation brief

## Product boundary

This repository is an investment-research and decision-support system. It is
not a registered investment adviser, broker, execution service, or claim of
profitable future performance.

The analytical spine is:

> Event → verified claims → causal hypotheses → empirical tests → scenarios →
> company financial drivers → valuation implications → monitoring triggers

## Completed milestone: immutable point-in-time foundation

The repository implements:

- immutable SQLite evidence storage;
- source-document versioning;
- correction, denial, confirmation, supersession, and duplicate lineage;
- point-in-time reads based on `available_to_model_at`;
- immutable events and event-to-evidence attachments;
- causal-edge, forecast, and scenario persistence;
- insertion-time checks that prevent forecasts from referencing future
  evidence;
- database triggers that reject mutation even outside the repository API;
- deterministic duplicate handling; and
- leakage-oriented unit tests.

## Next milestone

Build source adapters behind an explicit interface. Start with local fixture
files and SEC EDGAR; do not add paid providers or general web scraping in the
same pull request.

Acceptance criteria:

1. Every fetched document stores source URI, source identity, retrieval time,
   publication/update times when available, content hash, and raw payload
   provenance.
2. Re-fetching unchanged content is idempotent.
3. Changed content appends a new version and a lineage relation.
4. Provider corrections do not erase the original version.
5. Rate limits, retries, user agent, and source-specific terms are respected.
6. All adapter tests use fixtures; CI must not depend on the public internet.
7. The full existing test suite remains green.

## Deferred work

Do not start these until the evidence layer and source adapters are stable:

- LLM claim extraction and entity resolution;
- temporal causal graph construction;
- synthetic controls, difference-in-differences, and event studies;
- Bayesian scenario calibration;
- earnings and valuation translation;
- portfolio construction;
- user interface;
- brokerage integration.
