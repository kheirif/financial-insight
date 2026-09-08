# Evaluation protocol

## Purpose

The engine must be evaluated as an information system, a causal-reasoning
system, and a probabilistic forecasting system. A persuasive narrative or an
attractive backtest is not sufficient.

## Point-in-time requirements

Every historical forecast must be reproducible from records satisfying:

```text
available_to_model_at <= forecast.as_of
```

The replay environment must pin:

- dataset snapshot;
- model and tokenizer version;
- prompt or extraction template;
- code commit;
- feature definitions;
- entity mappings; and
- evaluation window.

Revised data, article corrections, later filings, and outcome labels are
prohibited unless they were available by the forecast cutoff.

## Split design

Use expanding walk-forward evaluation rather than random train/test splits.
Apply an embargo when examples or outcomes overlap in time. Keep the final
period untouched until model and threshold choices are frozen.

## Extraction metrics

Measure:

- entity-resolution precision and recall;
- event classification;
- claim-status accuracy;
- quantitative-field accuracy;
- citation/evidence alignment;
- correction and denial detection; and
- timestamp extraction and normalization.

## Causal metrics

Measure:

- expert-reviewed edge precision;
- sign accuracy;
- lag-interval accuracy;
- calibration of edge probabilities;
- robustness across controls;
- placebo-event and placebo-security results;
- refutation-test results; and
- sensitivity to hidden confounding.

## Forecast metrics

At minimum report:

- Brier score and log loss;
- reliability/calibration diagrams;
- expected calibration error;
- directional accuracy;
- rank information coefficient where appropriate;
- coverage and accuracy of abstentions;
- performance by horizon, event class, source class, and confidence bucket;
- turnover, latency, spread, and slippage assumptions for any simulated
  portfolio; and
- maximum drawdown and longest underperformance period.

## LLM historical-knowledge contamination

A modern model may know the eventual outcome of historical events from
pretraining. Mitigations include:

- separate extraction from forecasting;
- use point-in-time structured features for the forecast layer;
- mask entity names and dates in diagnostic tests;
- compare with simple non-LLM baselines;
- emphasize prospective forecasts generated after deployment; and
- never treat retrospective LLM accuracy as equivalent to live evidence.

## Promotion standard

No component may be promoted to capital-allocation support until it beats a
pre-registered baseline out of sample, remains calibrated, survives leakage
audits, and has a documented failure policy. No historical result proves future
profitability.
