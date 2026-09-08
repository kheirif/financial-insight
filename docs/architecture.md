# Architecture

## Purpose

Build an auditable AI research analyst that can explain how a new event may
transmit through an industry, company financial statements, valuation, and
portfolio risk. The system must separate facts, hypotheses, assumptions, and
scenarios.

## Layers

1. **Point-in-time evidence**
   - raw source identity;
   - publication/update/retrieval/model-availability timestamps;
   - content hash;
   - immutable versions and provenance.

2. **Claims and events**
   - rumor, reported, corroborated, confirmed, denied, superseded;
   - entity resolution;
   - event time versus detection time;
   - evidence references.

3. **Temporal causal graph**
   - mechanism, sign, lag range, prior/posterior probability;
   - necessary co-causes;
   - contradictory evidence;
   - explicit falsifiers.

4. **Empirical validation**
   - factor-adjusted event studies;
   - synthetic controls;
   - difference-in-differences;
   - historical analogs;
   - placebo dates and securities;
   - refutation and hidden-confounder checks.

5. **Bayesian scenarios**
   - explicit priors;
   - evidence likelihoods;
   - normalized scenario probabilities;
   - calibration and abstention.

6. **Financial translation**
   - units, price, share, revenue, margin, capex, free cash flow;
   - discount rate and valuation multiple;
   - ranges rather than false precision.

7. **Decision support**
   - what changed;
   - what appears priced;
   - what requires proof;
   - monitoring triggers and falsifiers;
   - no automated execution in the MVP.

## Time horizons

- immediate: 1-5 trading days;
- tactical: 1-12 weeks;
- fundamental: 1-8 quarters;
- structural: 2-5 years.

A forecast must name exactly one horizon. Evidence may affect horizons
differently.

## Why SQLite first

SQLite gives deterministic tests, transactions, foreign keys, and database
triggers without operating infrastructure. It is suitable for the first
single-process milestone. PostgreSQL should replace it before concurrent
production ingestion.
