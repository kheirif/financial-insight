# Financial Insight

Financial Insight is an **auditable, news-driven causal investment research engine** for public equities. The initial domain is semiconductors and AI infrastructure.

The system is designed to turn time-stamped evidence into explicit, testable investment reasoning:

> source version → claim state → event lineage → causal hypotheses → scenarios → company drivers → forecast ranges → monitoring triggers

It is not an autonomous trading bot, and it does not treat an LLM-generated explanation as proof of causality.

## Current status

The foundation milestone is implemented:

- immutable source-evidence records with SHA-256 verification;
- separate publication, update, retrieval, and model-availability timestamps;
- deterministic duplicate handling within a document family;
- correction, denial, confirmation, and supersession lineage;
- point-in-time evidence and event queries;
- append-only events, causal hypotheses, scenario sets, and forecasts;
- database-level triggers that reject updates and deletes;
- referential checks preventing analytical records from citing future evidence;
- SQLite migrations and persistence tests;
- GitHub Actions coverage for Python 3.11, 3.12, and 3.13.

The project remains a research and engineering prototype. It has not established live predictive performance and does not submit brokerage orders.

The source registry now persists immutable `SourceDefinition` policy versions
with licensing/use declarations, supersession lineage, and point-in-time queries.
`IngestionService` accepts an `IngestionEnvelope`, checks the pinned policy and
explicit uses, and atomically persists evidence plus adapter/licensing provenance.
Exact duplicates return a canonical evidence ID; corrections retain lineage.
The offline `SECFilingAdapter` normalizes supplied primary 10-K, 10-Q, and 8-K
documents and their amendments using explicit timestamps and lineage. See its
[metadata contract and example](docs/sec_filing_adapter.md). The offline
`CompanyIRAdapter` handles supplied company releases and linked revisions; see
its [metadata contract](docs/company_ir_adapter.md). `RegulatorGovernmentAdapter`
handles supplied notices and government releases with authority/jurisdiction
identities and explicit revisions. It preserves effective dates independently of
model availability; see its [metadata contract](docs/regulator_government_adapter.md).
`NewsProviderAdapter` handles supplied news with provider/publisher/story identities
and explicit revisions, including feeds without public URLs. Attribution remains
a declaration until an explicit article relationship is recorded; see its
[metadata contract](docs/news_provider_adapter.md). See [the registry
API and synthetic example](docs/data_model.md#source-registry-and-ingestion-contract).

Article-family queries now group evidence through immutable exact-copy and
declared-syndication relationships. Later discoveries and retractions affect
projections from their model-availability time onward. Source records and licensing
remain separate. See the [article-family API](docs/article_families.md).

`ClaimExtractionService` now validates supplied structured claims with exact
evidence spans, immutable correction/denial lineage, and explicit extraction
provenance. Whole batches persist atomically and remain hidden until each claim's
model availability. See the [claim contract and synthetic replay](docs/structured_claims.md).
These checks validate citations and audit behavior; automated extraction and
semantic verification remain future work.

The [entity registry](docs/entity_registry.md) keeps evidence-backed names and
aliases in immutable versions. Exact name matching returns candidates; explicit
claim-mention records preserve unresolved, ambiguous, and resolved decisions.
Renames and later decisions retain their own model-availability cutoffs.

[Research reviews](docs/research_reviews.md) preserve explicit decisions and
adjudication without changing claim status. The [deterministic extraction
baseline](docs/extraction_baseline.md) reads persisted cue rules, produces exact
source citations, and records abstentions for unsupported text. Its frozen
synthetic evaluation exposes vocabulary and lineage limits separately from the
real-data release gates.

## Design principles

### Point-in-time integrity

A historical replay must only see information that the system could actually access at that time. Every evidence record therefore keeps these timestamps separately:

- `first_published_at`
- `last_updated_at`
- `retrieved_at`
- `available_to_model_at`

All analytical objects also preserve `generated_at`, `information_cutoff`, `model_version`, and `data_snapshot_id`.

Contracts normalize timezone-aware datetimes to UTC before comparing them, so
repeated daylight-saving hours cannot reverse timestamp order or conflate
distinct instants. Valid records keep their existing stored hashes. See
[timestamp compatibility](docs/data_model.md#timestamp-normalization-and-compatibility)
for the treatment of records persisted by earlier versions.

### Append-only evidence

Corrections and denials are new records. They never overwrite the earlier report. SQLite triggers enforce append-only behavior even if code bypasses the repository API.

### Bounded LLM role

LLMs may extract claims, resolve entities, propose causal links, identify counterarguments, and write explanations. They may not establish causal validity, invent unavailable evidence, or place trades.

### Multi-horizon reasoning

Immediate price reaction, tactical drift, fundamental estimate revisions, and structural change require separate targets and assumptions:

- 1–5 trading days
- 1–12 weeks
- 1–8 quarters
- 2–5 years

## Repository layout

```text
.github/workflows/ci.yml                 Continuous integration
AGENTS.md                               Persistent instructions for Codex
CODEX.md                                Build roadmap and engineering guardrails
config/semiconductor_universe.yaml      Initial domain ontology and issuer universe
docs/                                   Architecture, data model, research, and validation
examples/                               Illustrative event and repository usage
schemas/                                JSON Schemas for public contracts
src/causal_investment_engine/           Python package
  contracts.py                          Immutable domain contracts
  ingestion.py                          Deterministic source-policy boundary
  adapters.py                           Offline adapter interfaces
  sec_filings.py                        Concrete offline SEC filing adapter
  company_ir.py                         Concrete offline company release adapter
  regulator_government.py               Offline notices and government release adapter
  news.py                               Offline supplied-news adapter
  article_families.py                    Immutable relationships and exact-copy grouping
  claims.py                              Structured claims and supplied JSON boundary
  entities.py                            Versioned entities and explicit mention decisions
  reviews.py                             Immutable review and adjudication declarations
  extraction.py                          Versioned literal-cue baseline and abstentions
  repository/                           SQLite storage, migrations, and errors
  scoring.py                            Transparent Bayesian/scenario utilities
  validation.py                         Calibration and walk-forward utilities
tests/                                  Contract, repository, and scoring tests
```

## Quick start

Python 3.11 or later is required.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install "setuptools>=68"
python -m pip install --no-deps --no-build-isolation -e .
python -m unittest discover -s tests -v
```

Run the example:

```bash
python examples/point_in_time_repository.py
python examples/deterministic_ingestion.py
python examples/sec_filing_ingestion.py
python examples/article_family_clustering.py
python examples/system_walkthrough.py
python examples/structured_claim_extraction.py
python examples/entity_resolution.py
python examples/research_reviews.py
python examples/extraction_evaluation.py
```

The [system walkthrough](examples/system_walkthrough.py) prints reproducible JSON
results from a temporary SQLite database, including a four-update event replay,
integrity checks, evidence IDs, and 12 stored forecast fixtures across four
horizons. Later regulator notices and statistical revisions demonstrate that
effective dates do not change the information available to earlier forecasts.
Later news and a separately observed syndication declaration demonstrate source
dependence without automatically changing claim status.
Its probabilities and financial ranges are hand-authored synthetic
inputs. It exercises integration and auditability; it does not evaluate investment
performance. See [the system validation guide](docs/system_validation.md).

## Minimal usage

This example uses the lower-level evidence ledger API. For source ingestion with
permission checks, use `IngestionService`; see the
[synthetic ingestion example](examples/deterministic_ingestion.py).

```python
from datetime import datetime, timedelta, timezone

from causal_investment_engine import (
    EvidenceRecord,
    EvidenceStatus,
    SourceTier,
    SQLiteResearchRepository,
)

utc = timezone.utc
published = datetime(2026, 9, 8, 16, 0, tzinfo=utc)
retrieved = published + timedelta(minutes=2)
content = "A source reports a new semiconductor manufacturing milestone."

evidence = EvidenceRecord(
    evidence_id="evidence-2026-09-08-001",
    document_family_id="source-story-001",
    source_name="Example source",
    source_tier=SourceTier.HIGH_TRUST_NEWS,
    evidence_status=EvidenceStatus.REPORTED,
    title="Reported manufacturing milestone",
    raw_content=content,
    content_hash=EvidenceRecord.sha256(content),
    first_published_at=published,
    retrieved_at=retrieved,
    available_to_model_at=retrieved,
)

with SQLiteResearchRepository("financial_insight.sqlite3") as repository:
    repository.append_evidence(evidence)
    visible = repository.list_evidence(as_of=retrieved)
```

## Integrity guarantees in the current implementation

The repository rejects:

- naive datetimes;
- model-availability timestamps earlier than retrieval;
- content hashes that do not match raw content;
- denied claims without explicit denial lineage;
- records that reuse an identifier with a different immutable payload;
- competing source-policy roots, branched supersessions, and invalid source lineage;
- stale, disabled, inactive, or insufficiently permissive policies at ingestion;
- ingestion duplicates with conflicting adapter, licensing, or timestamp provenance;
- event, edge, scenario, or forecast references to unknown evidence;
- references to evidence unavailable at the stated information cutoff;
- forecasts that reference an inconsistent or future scenario;
- direct SQL updates or deletes against audit tables.

Exact retries are idempotent. If the same document-family/content pair arrives under a second identifier with identical provenance and state, the repository returns the existing canonical evidence ID. Conflicting metadata for the same family/content pair is rejected rather than silently collapsed.

## Near-term roadmap

1. Immutable event assembly from structured claims and mentions.
2. Temporal graph validation with pinned entities and reviews.
3. Financial-driver and scenario translation.
4. Historical event replay, controls, placebos, and causal refutation.
5. Observed-outcome evaluation, calibration, and promotion gates.
6. Event cards, thesis tracking, and weekly research briefs.
7. Prospective paper evaluation before any capital-allocation use.

See `docs/mvp_plan.md` for milestone detail and `CODEX.md` for the next implementation ticket.
The [implementation tracker](docs/implementation_status.md) separates remaining
offline software work from real-data release and promotion gates.

## Safety and compliance boundary

Do not commit brokerage credentials, account identifiers, paid data, personal transaction exports, or production secrets. Use synthetic fixtures in tests.

The system is for investment research and decision support. Historical simulations and model forecasts are not proof of future returns. Live trading, personalized advice to third parties, and performance marketing remain out of scope pending separate legal, compliance, security, and validation work.

Claims-to-events assembly and temporal graph snapshots are implemented for supplied
offline inputs. They pin immutable research versions at explicit cutoffs, reject
contemporaneous cycles, allow strictly lagged feedback, and check paths to financial
drivers. Review acceptance preserves hypotheses without establishing causality. See
[the contract](docs/temporal_graph.md) and run
`python examples/temporal_graph_assembly.py` for a synthetic replay. Migration 8
preserves existing audit records; financial translation and real-data gates remain open.
