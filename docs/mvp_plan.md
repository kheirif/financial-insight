# Milestone-Based MVP Plan

## Product posture

Build a personal research and decision-support system first. Do not call it a financial adviser in the product or expose it to clients until legal and compliance requirements have been assessed.

## Milestone 0 — Research charter and frozen definitions

Deliverables:

- semiconductor universe and event taxonomy;
- node and edge ontology;
- source registry and evidence hierarchy;
- horizon definitions and target variables;
- baseline models and evaluation metrics;
- written rules for fact, inference, assumption, and scenario;
- explicit non-goals and execution prohibition.

Exit gate:

- two analysts can label the same event with acceptable agreement;
- every target has a measurable outcome and information cutoff.

## Milestone 1 — Point-in-time ingestion and event lineage

### Milestone 1A — Storage foundation

Status: **implemented**.

Delivered:

- immutable source versions with verified content hashes;
- separate publication, update, retrieval, and model-availability timestamps;
- deterministic duplicate handling;
- correction, denial, confirmation, and supersession lineage;
- point-in-time evidence and event queries;
- append-only event, causal-edge, scenario, and forecast repositories;
- automated tests proving that evidence unavailable at time T cannot appear in an as-of-T query.

### Milestone 1B — Source registry and ingestion adapters

Status: **implemented for supplied offline documents**. Source/ingestion contracts and append-only source registry
persistence with point-in-time queries are implemented. The deterministic
ingestion service now enforces explicit uses and policy validity at retrieval
and model availability, persisting immutable adapter/policy provenance with
evidence. Offline adapter interfaces and a concrete primary SEC filing adapter
are implemented, including explicit amendments and synthetic end-to-end tests.
The offline company IR adapter now handles supplied releases and explicit
revisions, with stable source/issuer/release identities and provenance.
The offline regulator/government adapter handles supplied notices and releases
with authority/jurisdiction identities, explicit revisions, and effective dates
kept separate from model availability.
Article-family exact-copy grouping, explicit syndication, and immutable
retractions are implemented with point-in-time projections. The offline news
adapter handles supplied content and revisions with explicit provider/publisher
identity, licensing provenance, and no inferred corroboration. External retrieval
remains a separate future scope. Contract construction and source registration alone do not
ingest evidence.

Deliverables:

- source registry with trust, licensing, and permitted-use metadata;
- deterministic ingestion boundary;
- offline SEC filing adapter for primary 10-K, 10-Q, 8-K, and /A documents (implemented);
- offline regulator/government adapter for supplied documents and explicit revisions (implemented);
- offline company IR adapter for supplied releases and explicit revisions (implemented);
- offline adapter for supplied licensed or permitted news (implemented);
- article-family exact-copy grouping and declared-syndication tracking (implemented).

Exit gate:

- every ingested version is reproducible and license-policy checked;
- revised content creates a linked immutable version;
- disabled or out-of-window sources cannot ingest data.

## Milestone 2 — Structured event extraction

Status: **claim storage and the supplied-result validation boundary implemented**.
Immutable structured claims retain exact evidence spans, status/type declarations,
lineage, and extractor/model/prompt/ontology/snapshot provenance. Migration 5 adds
append-only claim persistence. Typed and strict JSON batches use the same atomic
validation path. A synthetic labeled replay checks corrections, denials, later
confirmations, and delayed model availability. This is not an automated extractor
or a measured precision/recall result. A versioned entity registry and explicit
claim-mention links are now implemented, including ambiguous/unresolved states,
exact candidate lookup, and historical rename/decision replay. Immutable reviews
and adjudications are implemented. A bounded English line/cue extraction baseline
records exact citations and explicit abstentions against a committed synthetic
holdout. It establishes software behavior and known vocabulary limits; real-data
extraction evaluation, independent labels, and the original exit gate remain open.

Deliverables:

- schema-constrained event extractor;
- entity resolution to ticker/company/product/technology/policy nodes;
- event novelty and baseline comparison;
- source-confidence and corroboration features;
- human review workflow;
- manually labeled training and holdout sets.

Exit gate:

- extraction beats a deterministic baseline on the frozen holdout set;
- unsupported evidence references fail validation.

## Milestone 3 — Temporal causal graph

Status: **offline assembly and structural validation implemented**. Migration 8
pins claims, resolved mentions, entity versions, review declarations, evidence, and
analytical provenance. Horizon-specific snapshots check contemporaneous cycles and
financial-driver reachability while allowing strictly lagged feedback. See
`temporal_graph.md`. This does not satisfy empirical causal-identification gates.

Deliverables:

- graph repository;
- causal-edge proposal service;
- lag and mechanism representation;
- contradictions and falsifiers;
- graph constraints and cycle checks;
- analyst approval/rejection feedback.

Exit gate:

- every material path terminates in an operating or financial driver;
- every edge has evidence and at least one falsifier.

## Milestone 4 — Empirical validation and analog engine

Deliverables:

- historical event-family library;
- short-window event study;
- synthetic-control implementation;
- matched peer and placebo tests;
- Bayesian prior/posterior updates;
- causal-refutation report;
- confidence decomposition.

Exit gate:

- the engine distinguishes predictive association from defensible causal evidence;
- placebo and alternate-control results are visible, not hidden.

## Milestone 5 — Financial and valuation translation

Deliverables:

- company-driver templates;
- scenario-linked revenue, margin, EPS, FCF, and valuation ranges;
- consensus and priced-in comparison;
- sensitivity and break-even analysis;
- multi-horizon forecast object.

Exit gate:

- every forecast range reconciles to documented assumptions;
- no target is produced without a baseline and monitoring triggers.

## Milestone 6 — Evaluation and model promotion

Deliverables:

- expanding-window walk-forward replay;
- calibration, Brier score, log loss, rank information coefficient, drawdown, turnover, and after-cost results;
- baseline and ablation comparisons;
- model/prompt/data version registry;
- release report and failure analysis.

Exit gate:

- complexity is promoted only when it improves frozen out-of-sample results or analyst decision quality;
- leakage audits pass;
- performance is stable across more than one market regime and not dependent on a few names or events.

## Milestone 7 — Paper operation

Deliverables:

- daily event monitoring;
- weekly semiconductor brief;
- thesis tracker and alerts;
- simulated target exposures with no live orders;
- forecast-resolution workflow that records outcomes and calibration.

Exit gate:

- the team follows the process without changing rules in response to a few outcomes;
- unresolved data or model incidents prevent, rather than silently permit, recommendations.

## Milestone 8 — Optional execution and commercialization review

Only after the research engine is proven:

- legal review of investment-adviser, marketing, recordkeeping, privacy, and licensing obligations;
- broker/execution architecture review;
- suitability and risk-profile layer if serving other users;
- conflict-of-interest controls;
- execution limits, approvals, and kill switches.

Live order placement is outside the starter package.
