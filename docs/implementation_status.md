# Offline MVP implementation tracker

The current working completion target is a runnable offline research MVP using
synthetic fixtures and supplied data. Each scoped ticket is implemented on a
feature branch, fully validated, checked in CI, and merged before the next begins.
The original real-data release gates in `CODEX.md` and `evaluation_protocol.md`
remain required before calling the system a validated investment model.

| Step | Software scope | Status |
| --- | --- | --- |
| Audit foundation | Immutable source/evidence/event/causal/scenario/forecast records and point-in-time replay | Merged |
| Offline ingestion | Policy registry, supplied SEC/IR/regulator/government/news adapters, article relationships | Merged |
| Structured claims | Exact evidence spans, strict supplied results, extraction provenance, migration 5 | Merged in PR #9 |
| Entity registry | Versioned declarations, explicit claim mentions, ambiguity, migration 6 | Merged in PR #10 |
| Reviews and extraction | Immutable review decisions, deterministic extraction baseline, frozen synthetic evaluation and abstention, migration 7 | Implemented; 579 tests and 9 examples pass locally; CI/merge pending |
| Temporal graph | Claim-to-event assemblies, pinned entities/reviews, contemporaneous-cycle checks, lagged paths to financial drivers | Next |
| Financial translation | Versioned assumptions, scenario-specific operating/financial ranges and monitoring requirements | Pending |
| Outcome evaluation | Supplied point-in-time outcomes, baseline comparisons, calibration, controls/placebos and promotion gates | Pending |
| Integrated product | Local CLI, event/claim/graph/scenario report, audit links, end-to-end demo and release report | Pending |

## Completion evidence

Each implemented behavior needs typed input validation, meaningful tests, an
auditable synthetic example, and updated public contracts/migrations when needed.
Run compilation, the complete unit/integration suite, editable installation, and
all examples. CI covers Python 3.11, 3.12, and 3.13. Failed checks are repaired
before merging; new migrations preserve all applied versions and audit rows.

When composing the analytical pipeline, move the legacy event/edge/scenario/
forecast writers to the established transaction/savepoint helper and test late
failure rollback. Harden probability helpers for finite inputs and extreme
weights before financial translation or evaluation uses them. Keep the mutable
in-memory demonstration out of the final product path.

## Gates synthetic fixtures cannot satisfy

- Independent human labeling and inter-annotator agreement.
- Extraction precision/recall on a frozen real-data holdout.
- Source ownership/licensing authentication and external provider integration.
- Causal identification, robust measured effects, or model-training contamination control.
- Forecast improvement over frozen baselines after realistic costs and delays.
- Prospective paper operation and production operational readiness.

The software must report unmet gates explicitly and abstain from promoting a
model based solely on synthetic results. No brokerage execution, credentials,
leverage, client advice, or external messaging is part of this implementation.
