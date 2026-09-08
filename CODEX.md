# Codex implementation guide

## Product boundary

This repository is an investment-research and decision-support system. It is
not a registered investment adviser, broker, execution engine, or promise of
future returns.

## Current milestone

The first milestone is the integrity foundation:

1. immutable evidence storage;
2. explicit source and article-version lineage;
3. point-in-time queries based on `available_to_model_at`;
4. immutable events, causal edges, scenario sets, and forecasts;
5. database enforcement against update and delete operations;
6. tests proving that information unavailable at time T cannot enter an
   analysis as of T.

## Next ticket

Implement a deterministic source registry and ingestion boundary:

- source identity and reliability classes;
- raw-document snapshots and content hashes;
- idempotent adapters;
- rate-limit and retry policy;
- article-version detection;
- ingestion audit records;
- synthetic fixtures only in automated tests.

Do not add an LLM provider, market-data vendor, user interface, or broker API
until the ingestion boundary and point-in-time replay tests are complete.
