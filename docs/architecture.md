# Architecture

## Objective

Create an explainable investment-research system that turns time-stamped
evidence into causal hypotheses, empirically testable scenarios, financial
drivers, and monitored forecasts.

The system must preserve a reproducible answer to this question:

> What information was genuinely available to the model when this forecast was
> made?

## Analytical pipeline

1. **Evidence ingestion** — acquire primary and secondary source material while
   preserving raw provenance and availability time.
2. **Claim extraction** — separate a document into atomic claims; identify
   entities, quantities, status, and time.
3. **Verification** — distinguish rumor, report, corroboration, confirmation,
   denial, correction, and supersession.
4. **Temporal causal graph** — propose directional edges with sign, lag,
   mechanism, co-causes, evidence, uncertainty, and falsifiers.
5. **Empirical testing** — use suitable event studies, matched analogs,
   synthetic controls, difference-in-differences, placebo tests, and
   sensitivity analyses.
6. **Bayesian scenarios** — update explicit priors with new evidence and retain
   the update history.
7. **Financial translation** — map scenarios to units, price, share, margins,
   capital intensity, cash flow, discount rates, and valuation ranges.
8. **Monitoring** — publish confirmers, falsifiers, expected next evidence, and
   forecast-resolution rules.

## Current data layer

SQLite is used for the first milestone because it is local, deterministic, and
easy to test. The repository has immutable tables for:

- evidence and evidence relations;
- events and event-evidence attachments;
- causal edges and their supporting evidence;
- forecasts and their supporting evidence; and
- scenarios and their supporting evidence.

Application checks prevent a forecast from referencing evidence whose
`available_to_model_at` is after the forecast's `as_of`. Database triggers
reject updates and deletes to core research records.

## Timestamp semantics

- `first_published_at`: earliest represented publication time for that source
  version.
- `last_updated_at`: source-reported update time for that version.
- `retrieved_at`: when the ingestion process retrieved the payload.
- `available_to_model_at`: when that payload was actually usable by the model.

Backtests and event replay use `available_to_model_at`.

## Why LLMs are constrained

An LLM may extract claims, propose causal channels, identify missing variables,
and explain scenarios. It may not label a causal edge as established merely
because the narrative sounds coherent. Causal confidence must be grounded in
evidence, empirical identification, calibration, and subsequent resolution.

## Deployment boundary

The MVP produces research artifacts and watchlist signals. It does not place
orders, handle brokerage credentials, or offer personalized client advice.
