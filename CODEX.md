# Codex Build Instructions

## Mission

Build a causal investment intelligence engine for public equities. Start with semiconductors. The system must turn point-in-time news and primary-source disclosures into auditable scenarios and financial-driver implications. It must not treat LLM prose as causal identification and must not place live trades.

## Current implementation status

### Foundation milestone — implemented

- Immutable `EvidenceRecord` contract with verified SHA-256 content hashes.
- Publication, update, retrieval, and model-availability timestamps.
- Deterministic duplicate handling within a document family.
- Evidence and event lineage for corrections, denials, confirmations, and supersessions.
- Append-only SQLite repositories for evidence, events, causal edges, scenario sets, and forecasts.
- Database triggers preventing update/delete mutations.
- Point-in-time queries and future-evidence rejection.
- Forward-only schema migration runner.
- Unit and integration tests plus GitHub Actions CI.

The foundation is not a validated investment model. No external source retrieval, LLM extraction, empirical causal estimator, valuation engine, or live performance claim exists yet.

### Source registry and deterministic ingestion boundary — implemented

Immutable `SourceDefinition` and `IngestionEnvelope` contracts now cover source
policy versions, explicit permitted/requested uses, adapter provenance, timestamp
validation, and revision references. Python contracts and matching JSON Schemas
are documented in `docs/data_model.md`. Migration 2 adds append-only source-policy
persistence, linear supersession lineage, idempotent retries, and point-in-time
source/history queries. The deterministic ingestion service checks pinned source
policies before raw storage, preserves linked revisions, and returns canonical
evidence IDs for exact duplicates. Migration 3 persists immutable ingestion
provenance and duplicate input IDs without changing existing evidence records.
Adapter interfaces cover SEC, company IR, regulator/government, and news sources;
no external provider connector is implemented.

### Offline SEC filing adapter — implemented

`SECFilingAdapter` normalizes supplied primary 10-K, 10-Q, and 8-K documents and
their amendments into ingestion envelopes. It assigns deterministic document and
family identifiers, preserves explicit observation times, and requires explicit
amendment lineage. The accepted metadata format and scope are documented in
`docs/sec_filing_adapter.md`; `examples/sec_filing_ingestion.py` exercises the
complete path with synthetic content. No retrieval or content parser is added.

### Article families and syndication tracking — implemented

Immutable `ArticleRelationship` records distinguish verified exact raw-content
equality from explicitly declared syndication backed by persisted evidence.
Relationships and retractions carry their own observation and model-availability
times. Migration 4 adds append-only persistence without changing evidence or
source-policy records. `ArticleFamilyService` records deterministic exact-copy
links; point-in-time family queries derive visible connected components,
including singletons. See `docs/article_families.md` and the synthetic
`examples/article_family_clustering.py`. No semantic matching, origin inference,
independence weighting, or content-use permission is inferred.

### Offline company IR adapter — implemented

`CompanyIRAdapter` normalizes supplied company releases and explicit revisions
into ingestion envelopes. Source, issuer, release, and observation-version
identities are caller declarations; URLs and release text are preserved. New
releases can link to an explicit family root, and same-release revisions require
a new version and parent. See `docs/company_ir_adapter.md` for the metadata
contract and `examples/system_walkthrough.py` for a synthetic integration replay
through both adapters, events, a causal hypothesis, and four horizon-specific
scenario/forecast sets. Analytical values in that walkthrough are manual fixtures.
No entity resolution, retrieval, extraction, or new persistence fields are added.

### Offline regulator/government adapter — implemented

`RegulatorGovernmentAdapter` normalizes supplied notices and government releases
under an explicit regulator or government category. Stable source, authority,
jurisdiction, and document identities preserve linked revisions and statistical
vintages. An optional effective civil date remains separate from publication,
update, retrieval, and model availability; neither a future-effective notice nor
a retroactive correction changes historical visibility. See
`docs/regulator_government_adapter.md`. The synthetic system walkthrough includes
both categories and verifies that later revisions cannot enter earlier forecasts.
No retrieval, legal interpretation, category authentication, or migration is added.

### Offline news adapter — implemented

`NewsProviderAdapter` normalizes supplied news content with explicit provider,
publisher, story, and observation-version identities. A provider locator supports
inputs without a public URL. Corrections and denials require explicit lineage;
attribution metadata does not create article relationships or corroborated claim
status. The existing article-family API records separately observed syndication
with persisted basis evidence. See `docs/news_provider_adapter.md` and the
extended system walkthrough. Licensing remains governed by pinned source policies.
No content retrieval, source authentication, extraction, or migration is added.

### Structured claims and supplied extraction boundary — implemented

`StructuredClaim` stores supplied statement/type/status declarations with exact
`EvidenceSpan` citations, explicit claim lineage, and extractor/model/prompt/
ontology/snapshot provenance. `ClaimExtractionService` validates typed batches or
strict versioned JSON and persists the whole submission transactionally.
Migration 5 adds immutable claim storage. Evidence and parent claims must be
visible at the information cutoff; the new claim remains hidden until its own
model availability. See `docs/structured_claims.md` and the synthetic labeled
`examples/structured_claim_extraction.py`. Citation checks establish exact text
locations, not semantic entailment, extraction accuracy, or causal validity.
No model or provider calls are made, and existing audit rows are unchanged.

### Versioned entities and explicit claim mentions — implemented

`EntityDefinition` stores evidence-backed identity/name/alias declarations with
linear versions and separate observation/model-availability times. `ClaimMention`
records explicit unresolved, ambiguous, or resolved decisions over exact cited
claim spans. Migration 6 adds immutable entity and mention persistence. Candidate
discovery uses exact names/aliases in the latest visible enabled definitions; it
never chooses an identity automatically. See `docs/entity_registry.md` and
`examples/entity_resolution.py`. Later renames, disabled versions, and mention
decisions preserve historical queries. Existing claims and evidence are unchanged.

### Research reviews and deterministic extraction — implemented

`ResearchReview` records explicit accept/reject/abstain decisions and adjudications
over persisted claims, mentions, or causal edges. Review versions preserve their
target, reviewer/role scope, supporting evidence, and model/prompt/ontology/snapshot
provenance; later decisions do not overwrite targets. `RuleBasedExtractor` applies
persisted, versioned literal cue rules to exact nonblank English source lines,
recording claims or explicit abstentions in an atomic `ExtractionRun`.
Migration 7 adds review and extraction-run storage. The committed synthetic
holdout reports precision, recall, citation correctness, status accuracy, and
coverage; it is not independent real-data evidence of model quality. See
`docs/research_reviews.md`, `docs/extraction_baseline.md`, and their examples.

## Mandatory design rules

### 1. Point-in-time integrity

- Persist `first_published_at`, `last_updated_at`, `retrieved_at`, and `available_to_model_at` separately.
- Never use a correction, filing, estimate, macro revision, transcript, or price unavailable at forecast time.
- Preserve raw source versions, content hashes, model versions, and data-snapshot identifiers.

### 2. Claim state, not article sentiment

- Model claims as `rumor`, `reported`, `corroborated`, `confirmed`, `denied`, or `superseded`.
- A denial or correction creates a new record; history is never overwritten.

### 3. Bounded LLM role

- LLMs may extract structured fields, link entities, propose causal edges, identify counterarguments, and draft explanations.
- LLMs may not assign final causal validity, invent evidence, or execute trades.
- Every generated claim and causal edge must cite persisted evidence IDs.

### 4. Causal validity is earned

- Test edges with historical analogs, synthetic controls, difference-in-differences when applicable, placebo tests, and refutation tests.
- Distinguish predictive directionality from identified causality.

### 5. Multi-horizon separation

- Use different targets and models for immediate market reaction, tactical drift, fundamental revisions, and structural change.
- Do not use one probability or price target across all horizons.

### 6. Benchmark everything

- Compare against no-news, sentiment-only, momentum, sector-factor, and analyst-consensus baselines.
- Do not promote a complex model unless it improves frozen out-of-sample calibration or decision utility after realistic costs.

### 7. Human approval

- Produce research outputs and, only in a separately approved future phase, paper target exposures.
- Keep brokerage execution disabled.

### 8. Auditability

- Version prompts, models, data snapshots, ontologies, source rules, and forecast logic.
- Every forecast must be reproducible from immutable inputs.

## Recommended implementation order

### Workstream A — Foundation

Status: **implemented**.

Remaining foundation work should be limited to defects, migration hardening, concurrency tests, and a later PostgreSQL adapter if justified by scale.

All timestamp-bearing contracts normalize aware datetimes to UTC before
ordering or context comparisons, including repeated daylight-saving hours.
Valid records retain their existing serialized hashes and SQLite representation.
Existing audit rows are not rewritten; see `docs/data_model.md` for compatibility
and handling of invalid records that older versions may have persisted.

### Workstream B — Event intelligence

- Source registry with trust tier, license class, redistribution constraints, cadence, and primary/secondary designation.
- Deterministic ingestion boundary that emits immutable source versions.
- Article-family clustering and syndication tracking.
- Structured claim extraction with schema validation.
- Entity resolution for issuers, tickers, products, technologies, suppliers, customers, geographies, and regulators.
- Human-labeling workflow and adjudication metadata.

### Workstream C — Temporal causal graph

- Load the semiconductor ontology in `config/semiconductor_universe.yaml`.
- Store sign, lag distribution, strength distribution, prior, posterior, evidence, contradictions, and falsifiers.
- Add cycle checks for contemporaneous DAG slices while allowing lagged temporal relationships.

### Workstream D — Empirical validation

- Replay events with exact information cutoffs.
- Add synthetic-control and factor-adjusted event-study baselines.
- Add placebo dates, placebo securities, sensitivity analysis, and refutation tests.
- Add calibration and abstention reports.

### Workstream E — Financial translation

- Map causal nodes to units, ASP, market share, gross margin, operating expense, capex, EPS, FCF, valuation multiple, and discount rate.
- Produce scenario ranges, never unsupported point estimates.
- Add a priced-in module using pre-event action, consensus revisions, valuation, and options-implied moves where licensed data is available.

### Workstream F — Product surface

- Build event cards, causal graph views, scenario tables, thesis tracking, and a weekly research brief.
- Require visible fact/inference/scenario labels.
- Require evidence, contradictions, and falsifiers before action posture is displayed.

## Source registry and ingestion boundary — completed ticket

Implemented scope:

1. Add immutable `SourceDefinition` and `IngestionEnvelope` contracts. **Implemented.**
2. Persist source definitions with trust tier, source type, license class, allowed uses, cadence, canonical domain/provider, and active dates. **Implemented, including point-in-time queries and source-policy lineage.**
3. Add a deterministic ingestion service (**implemented**) that:
   - accepts already-retrieved UTF-8 content and metadata;
   - computes the content hash;
   - assigns a stable document-family key supplied by an adapter;
   - appends an `EvidenceRecord` through the existing repository;
   - returns the canonical evidence ID for exact duplicates;
   - never makes network calls itself.
4. Add explicit adapter interfaces for future SEC, company IR, regulator, and news-provider connectors. **Implemented; concrete connectors remain future work.**
5. Use synthetic fixtures only.
6. Add migrations, round-trip tests, idempotency tests, license-policy tests, and timestamp-leakage tests.
7. Do not add an LLM, vector database, UI, scheduler, paid provider, or brokerage integration.

### Acceptance criteria

- A registered source can be retrieved point-in-time by source ID.
- An ingestion envelope cannot claim availability before retrieval.
- Disabled or out-of-window sources cannot ingest evidence.
- Disallowed storage/redistribution policies fail before raw content is persisted.
- Replaying the same source version is idempotent.
- A revised source version creates a new evidence record linked to the prior version.
- The complete existing suite remains green.

The ingestion policy rule and public API are documented in `docs/data_model.md`.
The pinned policy must be latest, enabled, and active at both retrieval and model
availability. Every requested use must be explicitly allowed. Exact accepted
retries do not write new content or grant new permissions. The lower-level
`append_evidence` API remains available for foundation clients and does not check
source policy.

The concrete offline adapters, `SECFilingAdapter`, `CompanyIRAdapter`,
`RegulatorGovernmentAdapter`, and `NewsProviderAdapter`, and the deterministic
article-family relationship layer use synthetic fixtures. Structured claim
storage and validation of supplied extraction results are also implemented.
The versioned entity registry and explicit claim-mention links are implemented.
Research reviews and a deterministic extraction baseline are implemented with
point-in-time provenance, explicit abstentions, and frozen synthetic fixtures.
Claims and mentions now connect to immutable event assemblies and temporal graph
snapshots with pinned entities, reviews, explicit cutoffs, and financial-driver
paths. Migration 8 preserves earlier audit records. Composed legacy analytical
writers use the transaction/savepoint pattern. Review acceptance keeps a hypothesis;
it does not identify causality. See `docs/temporal_graph.md`.
Next work adds versioned financial assumptions and scenario-specific driver ranges,
after hardening probability helpers for finite inputs and extreme weights.
Follow `docs/implementation_status.md` for the
remaining offline MVP sequence. Real-data extraction and forecast promotion gates
remain separate from synthetic software checks. External model calls require a
separately scoped change. External
retrieval requires its own scoped change; do not add provider calls to the
completed boundary, offline adapter, or article-family tickets.

## Definition of done for the first usable release

- Replays at least one complete semiconductor event family with no timestamp leakage.
- Event extraction meets an agreed precision/recall gate on a manually labeled frozen holdout set.
- Forecast probabilities outperform a base-rate benchmark on calibration in a frozen holdout or prospective paper period.
- Every displayed conclusion is traceable to evidence IDs and model/data versions.
- A report, denial, correction, and confirmation remain distinct updates in one lineage.
- No component can submit a brokerage order.

## Commands

```bash
python -m compileall -q src tests examples
PYTHONPATH=src python -m unittest discover -s tests -v
python -m pip install --no-deps --no-build-isolation -e .
python examples/point_in_time_repository.py
python examples/deterministic_ingestion.py
python examples/sec_filing_ingestion.py
python examples/article_family_clustering.py
python examples/system_walkthrough.py
python examples/structured_claim_extraction.py
python examples/entity_resolution.py
python examples/research_reviews.py
python examples/extraction_evaluation.py
python examples/temporal_graph_assembly.py
```
