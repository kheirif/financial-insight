# System validation

The executable `examples/system_walkthrough.py` exercises the current system
using synthetic semiconductor company releases, a supplied SEC filing, regulator
notices, government statistical releases, and supplied news. It creates a
temporary SQLite database, checks ingestion and research
records, closes it, and verifies the records after reopening. It prints
deterministic JSON and removes its temporary database. Checks remain active
under `python -O`.

## Run the complete validation

Activate the repository virtual environment first (`source .venv/bin/activate`)
if `python` is not otherwise on your path. After installing the build backend,
run:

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
```

To save the walkthrough output locally:

```bash
mkdir -p artifacts
python examples/system_walkthrough.py > artifacts/system_results.json
```

The `artifacts/` directory is ignored by Git. Automated tests also execute the
walkthrough normally and under optimization and compare the JSON output.
CI runs the full suite and all examples across Python 3.11, 3.12, and 3.13.

## Expected integration results

| Persisted or derived result | Count |
| --- | ---: |
| Source policies | 6 |
| Evidence records | 13 |
| Linked events | 4 |
| Article families at the final cutoff | 11 |
| Explicit causal hypotheses | 1 |
| Separate horizon scenario sets | 4 |
| Scenarios | 12 |
| Forecast records | 12 |

The four company releases share one explicit revision lineage. A supplied SEC
filing repeats the first release's raw text; an observed exact-copy relationship
connects those two evidence records. That relationship does not establish origin
or independent corroboration. Source-specific evidence, policies, and licensing
provenance remain distinct. Two regulator notices and two government statistical
versions arrive later and remain singleton article families; revision lineage
does not itself declare exact-copy or syndication relationships.

All fixture times below are on January 1, 2026, in UTC. Every update retains its
own publication, retrieval, and availability timestamps. `last_updated_at`
remains absent for separately published releases; the revised observation of
the government statistical document retains an explicit source-update time.

| Information cutoff | Visible events | Latest claim status | Visible evidence |
| --- | --- | --- | ---: |
| 10:00 | Report | Reported | 1 |
| 11:00 | Report, denial | Denied | 3 |
| 12:00 | Report, denial, correction | Reported, with correction lineage | 4 |
| 13:00 | Report, denial, correction, confirmation | Confirmed | 5 |

Evidence count includes the SEC copy from 10:02 onward. The exact-copy
relationship becomes visible at 10:04. Later updates never erase earlier
claims. The analyst fixtures use a 13:00 information cutoff; the hypothesis,
scenario sets, and forecasts become visible at 13:01, 13:02, and 13:03 respectively.

The extended replay then ingests a regulator notice at 14:00 declaring a future
effective date of February 1, and a correction at 15:00 declaring a retroactive
effective date of December 31, 2025. Both are visible from their own model
availability, regardless of the declared effective date. A government statistical
release for reference period December 2025 arrives at 16:00, followed by an
explicit revised observation at 17:00. Neither the past reference period nor the
effective date makes this later information eligible for the 13:00 forecasts.
The JSON includes `public_document_replay` with accepted source-policy and date
declarations. All earlier timeline counts and stored forecasts are rechecked
after these later documents are ingested.
The replay then ingests a news report at 18:00, a republished account at 19:00,
a correction of the first story at 20:00, and an attribution note at 21:00.
These provider-supplied inputs have no public URL. Their attribution metadata
creates no relationship automatically. A separate `ArticleRelationship` cites
the persisted attribution note and becomes model-visible at 22:00. The linked
stories remain `reported`, and their provenance and source permissions remain
distinct. The JSON includes `news_replay` and `news_syndication`.

The top-level `ledger_as_of` is 22:00 for final record counts; each analytical
record retains its separate 13:00 information cutoff.

The walkthrough checks exact retries, immutable identifier conflicts,
future-evidence rejection, disallowed-use rejection before storage, SQL mutation
guards, forecast/scenario horizon consistency, effective-date separation,
government revision chronology, provider-only news inputs, explicit syndication
without automatic corroboration, and persistence across reopening.
The broader suite also covers source-policy expiry and supersession, failed
transaction rollback, concurrency, migration upgrades, amendment lineage,
syndication/retraction history, and timestamp normalization across daylight-saving
transitions.

## Interpretation and boundaries

`examples/research_reviews.py` exercises two supplied reviews, explicit
adjudication, later review versions, and historical visibility without changing
the target claim. `examples/extraction_evaluation.py` evaluates a bounded
deterministic extractor against a frozen 16-case synthetic fixture. Rules and
labels were committed before evaluation; reports include content hashes,
abstentions, coverage, citation checks, and separate precision/recall and status
metrics. These fixtures include unsupported cases and deliberate vocabulary
misses. They do not satisfy the independent real-data holdout or promotion gates.

`examples/entity_resolution.py` adds a separate synthetic replay for explicit
entity declarations, shared-alias ambiguity, supplied mention decisions, later
renames/disabling, model-availability cutoffs, retries, and database reopening.
It uses migration 6 and the same immutable claim/evidence foundation. Candidate
matches do not authenticate identity or create a resolution automatically.

The separate `examples/structured_claim_extraction.py` replay exercises supplied
structured claims through ingestion, exact citation checks, JSON submission,
immutable report/denial/correction/confirmation lineage, delayed visibility,
atomic rejection, and persistence across reopening. It uses synthetic labeled
inputs and prints deterministic JSON normally and under `python -O`. This is
validation of the supplied-result boundary, not an extraction accuracy benchmark.
Its claim records preserve dedicated extractor/model/prompt/ontology/snapshot
fields. Migration 5 adds claim storage without modifying the existing system
walkthrough's evidence, events, scenarios, forecasts, or expected counts.

These results validate software integration and audit behavior. Event labels,
confidence scores, causal parameters, scenario probabilities, and forecast
ranges are manually supplied test values. The zero revenue/EPS/fair-value ranges
are placeholder inputs required by the existing forecast contract. None is a
measured or estimated investment result. No outcome dataset, calibrated model,
backtest, extraction evaluation, or prospective return series is used.

Every stored analytical fixture cites persisted evidence and carries a model
version, data snapshot, generation time, and information cutoff. The input IR
metadata and report declare the synthetic ontology and absence of an LLM prompt;
dedicated prompt/ontology fields on those older analytical contracts and a full
version registry remain future work. Structured claim records carry these
provenance fields explicitly.

The adapters trust supplied issuer, authority, jurisdiction, provider, publisher, and document
identities. The ingestion service does not cross-check adapter categories against
registered source categories. URL syntax checks do not verify ownership; identical content with changed
provenance still conflicts under the existing ingestion contract. A company
statement does not by itself validate a causal hypothesis. Extractors, entity
resolution, empirical causal validation, financial
estimation, and predictive evaluation remain future milestones.

The company IR, regulator/government, and news changes add Python adapters/exports and
input JSON Schemas. They use existing envelope metadata and ingestion persistence, so there are no
new persistent fields, migration versions, or changes to existing audit records.
No external retrieval, credentials, or brokerage execution path is introduced.
