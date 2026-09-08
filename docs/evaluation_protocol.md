# Leakage-Safe Evaluation Protocol

## Why ordinary backtests are insufficient

A historical news backtest can look excellent for the wrong reasons:

- the model was pretrained on later outcomes;
- revised macro data replaced the original releases;
- article corrections were visible before their historical time;
- a current constituent universe excluded failed or delisted firms;
- the same story was counted many times as independent evidence;
- parameters or prompts were tuned on the test period;
- transaction costs, spreads, taxes, and latency were omitted.

## Evaluation layers

### Layer A — Information extraction

Measure:

- entity-link precision/recall;
- event-type precision/recall;
- claim-status accuracy;
- evidence citation correctness;
- time-to-impact extraction error;
- contradiction and denial detection;
- inter-annotator agreement.

### Layer B — Causal graph quality

Measure:

- approved-edge precision/recall against expert labels;
- orientation accuracy;
- lag-bucket accuracy;
- calibration of edge posterior probabilities;
- refutation pass/fail rate;
- sensitivity to alternate controls and hidden-confounding assumptions.

### Layer C — Forecast quality

Use horizon-appropriate targets:

- market reaction: abnormal return and realized volatility;
- tactical: residual return or estimate revision over the chosen window;
- fundamental: revenue/EPS/FCF revision and realized operating metrics;
- structural: milestone completion, capacity, share, and long-horizon valuation outcomes.

Report:

- Brier score and log loss;
- calibration curve and expected calibration error;
- directional accuracy with class balance;
- rank information coefficient;
- economic value after spreads, slippage, and turnover;
- maximum drawdown and worst event clusters;
- coverage and abstention rate.

## Mandatory baselines

- base rate/no-news;
- market and sector factor model;
- simple sentiment;
- momentum;
- analyst-consensus revision;
- event-taxonomy logistic or tree model;
- historical-analog average.

## Walk-forward design

1. Freeze the ontology, prompt, model version, feature definitions, and hyperparameters before each test block.
2. Train only on information available before the test block.
3. Replay documents in actual availability order.
4. Use original macro vintages and original filing/news versions.
5. Price trades no earlier than the first realistically executable time.
6. Keep a final untouched holdout period.
7. Publish every attempted model, including failures, to reduce researcher degrees of freedom.

## LLM pretraining contamination controls

Historical replay with a modern frontier model is not a clean out-of-sample test because the model may know later events. Use several controls:

- test extraction separately from investment reasoning;
- use a frozen model with a documented information cutoff before the test window where possible;
- restrict the LLM to structured extraction and calculate forecasts with models trained only on point-in-time features;
- run entity/date masking stress tests;
- compare against a small locally frozen model;
- place the greatest weight on live forward paper results.

## Promotion gates

A model is promoted only when:

- it beats the relevant simple baseline on frozen out-of-sample data;
- probability calibration improves, not merely hit rate;
- gains survive realistic costs and execution delay;
- results are not concentrated in a few securities or events;
- ablations show which components add value;
- the model can abstain when evidence is insufficient;
- all outputs are reproducible from versioned inputs.
