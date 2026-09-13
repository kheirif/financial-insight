# Point-in-Time Data Model

## Purpose

The storage model is an audit ledger for investment research. It is intentionally append-only. A historical query should reproduce what the system knew, what it inferred, and which model/data versions were used at a specified timestamp.

## Time semantics

### Source records

- `first_published_at`: earliest source publication timestamp known to the system.
- `last_updated_at`: source-reported update timestamp for this observed version.
- `retrieved_at`: when the system actually obtained this version.
- `available_to_model_at`: earliest time this version became eligible for model use.

`available_to_model_at` must not precede `retrieved_at`. Historical replay filters on model availability, not merely publication time.

### Analytical records

Causal edges, scenarios, and forecasts store:

- `information_cutoff`: newest source information permitted in the analysis.
- `generated_at`: when the analytical object was produced.
- `model_version`: exact rules/model version.
- `data_snapshot_id`: point-in-time data snapshot identifier.

The repository rejects evidence unavailable at `information_cutoff`.

### Timestamp normalization and compatibility

All timestamp-bearing contracts (`EvidenceRecord`, `Event`, `CausalEdge`,
`Scenario`, `Forecast`, `SourceDefinition`, `IngestionEnvelope`,
`ArticleRelationship`, `ArticleRelationshipRetraction`, `ArticleFamily`, and
`StructuredClaim`, `EntityDefinition`, `ClaimMention`, `ResearchReview`, and
`ExtractionRun`, `EventAssembly`, and `TemporalGraphSnapshot`) require
timezone-aware datetime inputs and normalize them to UTC before ordering or
context comparisons. Optional timestamps remain `None` when omitted. The four
source timestamps retain their distinct meanings.

This uses actual instants across daylight-saving transitions. For example, in a
repeated hour, 01:45 at UTC-04:00 precedes 01:15 at UTC-05:00, despite the local
clock labels. A valid publication/retrieval sequence across those times is
accepted; model availability in the first occurrence cannot follow retrieval in
the second. Identical local clock labels with different `fold` values also stay
distinct when checking the context shared by a scenario set.

The legacy contracts now expose UTC datetime values rather than retaining the
caller's timezone representation. This preserves their instants and brings
construction into agreement with the existing SQLite serializer. Record fields,
JSON Schemas, UTC storage representation, and immutable hashes of valid records
are unchanged. Timestamp normalization itself required no migration. The source
registry adds migration 2 separately, without changing existing audit tables.

This fix does not rewrite audit history. Older code could persist records whose
timestamps had invalid absolute ordering during a repeated hour, or scenario
sets whose contexts differed by one hour. Invalid per-record chronology can
still fail validation when read. A mismatched scenario set can still be read as
individual rows, but retrying it as a set fails the shared-context check.
Preserve any affected database for a separately designed audit/recovery process;
the fix prevents new invalid records through the contracts rather than inferring
replacement timestamps for existing rows.

## Main records

### Source registry and ingestion contract

`SourceDefinition` and `IngestionEnvelope` are frozen Python dataclasses exported
from `causal_investment_engine`. Migration 2 persists source definitions in
`source_definitions`, including all licensing and provenance fields, a canonical
record hash, and an insertion timestamp. Migration 3 links accepted
`IngestionEnvelope` inputs to their canonical evidence, source-policy version,
adapter provenance, and requested uses in `ingestion_records`. Existing
`EvidenceRecord` fields, hashes, JSON Schemas, and evidence rows are unchanged.

`SourceDefinition` describes one source-policy version:

- `source_id` is the stable source identity; `source_version_id` identifies this
  immutable policy version. A changed policy receives a new version ID and must
  link to the latest version through `supersedes_source_version_id`.
- `source_name`, `source_type`, and `source_tier` describe the source. `is_primary`
  must agree with whether the tier is `SourceTier.PRIMARY`.
- `license_class`, `license_reference`, `allowed_uses`, and
  `redistribution_constraints` preserve the declared policy and its provenance.
  The license reference can be an internal policy identifier or a terms URL.
  Constraints are required descriptive text, including an explicit statement
  when redistribution is prohibited or unrestricted.
- At least one of `canonical_domain` and `provider` is required. These are source
  locator declarations; construction does not verify ownership or contact them.
  `cadence` is descriptive text such as `event_driven`, not a scheduler.
- `enabled` is explicit. `active_from` and optional `active_until` define the
  half-open effective window `[active_from, active_until)`. The end, if supplied,
  must be strictly later than the start.
- `retrieved_at` records when this policy version was obtained;
  `available_to_model_at` cannot precede it. These knowledge timestamps are
  independent of the effective window: a policy effective yesterday may only
  become known today. It must not become visible in yesterday's replay.

`SourceUse` distinguishes `raw_storage`, `internal_research`, and
`redistribution`. Permissions must be an immutable tuple of unique enum values;
the contract sorts them by value for deterministic serialization. An empty
`allowed_uses` tuple means no uses are permitted. **No license class grants uses
implicitly**, including `public_domain` and `synthetic`. Booleans must be actual
Python booleans, and enum fields must be enum members rather than plain strings.

The registry stores one linear chain per source. Only the first version has no
parent. A revision must reference an already-persisted parent with the same
`source_id` that has not been superseded. Its retrieval and model-availability
times cannot precede the parent's corresponding times. Equal timestamps are
allowed: lineage, rather than lexical version IDs or insertion wall-clock time,
determines revision order. Effective windows may overlap or precede observation;
they do not determine model visibility.

The new `SQLiteResearchRepository` methods are:

| Method | Behavior |
| --- | --- |
| `append_source_definition(record)` | Append a root or revision and return `AppendResult` with the source version ID. |
| `get_source_definition(source_id, as_of=...)` | Return the latest model-visible policy for that source, or `None`. |
| `get_source_version(source_version_id, as_of=...)` | Return a specific version if model-visible, including a superseded version. |
| `list_source_definitions(source_id, as_of=...)` | Return visible history in root-to-tail lineage order. |

`as_of` is an optional keyword argument and is inclusive on
`available_to_model_at`. Omitting it returns the latest stored knowledge or full
history. A future supersession cannot hide its visible parent in an earlier
query. Unknown identifiers return `None` or an empty tuple; blank/non-string
identifiers and invalid or naive cutoffs raise `ValueError`.

These are knowledge lookups, not eligibility checks. The latest policy is
returned even when it is disabled, denies all uses, has expired, or has a future
effective start. The registry does not fall back to an older permissive policy.
Callers must check eligibility separately before using source content.

Exact retries return `inserted=False`, even after that version is superseded.
Reusing a version ID with another payload, starting a second root, or branching
from an already-superseded version raises `ImmutableRecordConflict`. Unknown or
cross-source parents raise `ReferentialIntegrityError`; reversed knowledge times
raise `PointInTimeIntegrityError`.

Registry appends acquire a SQLite writer lock before checking IDs and lineage
when they own the transaction. This serializes concurrent retries and competing
revisions. Within an existing caller transaction, they use a savepoint and do
not commit the caller's work. Ordinary append failures roll back their own work.
SQLite lock-upgrade failures in caller-owned deferred transactions still require
the caller to retry the transaction; a SQLite error that automatically aborts the
entire transaction is propagated without masking the original error.

Database constraints and source-specific triggers reject multiple roots, forks,
missing/cross-source parents, reversed parent knowledge times, updates, deletes,
and replacements through `INSERT OR REPLACE`. They do not interpret free-text
license terms or substitute for constructing a validated `SourceDefinition`.

`IngestionEnvelope` describes already-retrieved content before hashing or storage:

- `evidence_id`, `source_id`, `source_version_id`, and the adapter-supplied
  `document_family_id` identify the intended evidence record and source policy.
- `adapter_name` and `adapter_version` preserve adapter provenance.
- `title`, `raw_content`, `language`, `evidence_status`, and `metadata_json` carry
  the document. Content must be nonblank UTF-8-encodable Python text; bytes and
  unpaired surrogates are rejected. Text is preserved exactly, including Unicode
  and line endings. Metadata must be a JSON string encoding an object; non-JSON
  constants such as `NaN` and `Infinity` are rejected.
- At least one of `canonical_url` and `provider_record_id` is required.
- Publication, update, retrieval, and model-availability times use the existing
  evidence ordering rules. All supplied timestamps must be timezone-aware.
- `parent_evidence_id` and `lineage_relation` must be supplied together. Self
  references are rejected, and a denied claim requires denial lineage, just as
  for `EvidenceRecord`.
- `requested_uses` explicitly declares the intended uses and must include
  `SourceUse.RAW_STORAGE`, because the ingestion boundary persists raw
  versions. It grants no permission and does not default to redistribution.

Contract construction performs local validation only. `IngestionService` checks
persisted references and permissions through the repository's atomic
`append_ingestion` operation. Descriptive licensing constraints are retained for
audit; they are not executable policy rules. Constructing an envelope alone does
not hash, deduplicate, or persist its content.

### Deterministic ingestion

`IngestionService(repository).ingest(envelope)` accepts already-retrieved text and
returns `AppendResult` with the canonical evidence ID. It performs no network
calls, clock inference, parsing, credential handling, or source discovery.

For a new input, the policy must:

- belong to the envelope's source and be model-visible by `retrieved_at`;
- be the latest visible version at both `retrieved_at` and
  `available_to_model_at`, with no fallback to an older permissive version;
- be enabled, with both times inside `[active_from, active_until)`;
- explicitly permit every requested use, including raw storage.

This is deliberately conservative: even a permissive policy revision becoming
known between retrieval and model availability causes rejection. The caller
must obtain content under a policy satisfying both endpoints; it must not alter
the actual timestamps to pass validation. Publication time and the current wall
clock never choose the policy. A future policy does not affect historical
ingestion. License classes do not grant implicit permission. Stored permissions
describe the accepted ingestion; they do not authorize later distribution or
replace any future use-time access checks.

After policy checks, the boundary hashes the exact UTF-8 content and constructs
an `EvidenceRecord`. Its source name and tier come from the pinned registry
version. Document locators, all four timestamps, language, metadata JSON text,
and explicit evidence lineage are preserved without rewriting. Adapters supply
globally stable, source-namespaced document-family IDs; the service does not infer
families from titles, URLs, or content similarity.

Each accepted input creates an immutable `ingestion_records` row containing:

- `requested_evidence_id` and `canonical_evidence_id`;
- `source_id` and `source_version_id`, linked to the immutable source policy;
- `adapter_name`, `adapter_version`, and `requested_uses_json`;
- a hash of the complete submitted envelope and an audit insertion timestamp.

Raw content and document timestamps remain in canonical evidence. The policy
reference preserves the full license declaration without copying or weakening
it. Adapter-supplied `metadata_json` cannot override these separate fields.

Exact successful retries return `inserted=False` before reevaluating policy,
including after later policy supersessions with tied knowledge timestamps. They
perform no new writes or permission grant. A duplicate under a new ID must pass
policy checks and match every envelope field except `evidence_id`, including
adapter/version, pinned policy, requested uses, and retrieval timestamps. It
returns `duplicate_of=canonical_id` and records the input ID as an immutable
alias. Reusing any accepted input ID with a changed envelope raises
`ImmutableRecordConflict`. A later re-retrieval is not an exact duplicate if its
timestamps differ; conflicting provenance is never silently merged.

Changed content in an existing family requires an explicit canonical parent ID
and lineage relation. The parent must have ingestion provenance, belong to the
same source and family, and not have later retrieval or model-availability times.
Explicit branches are permitted for evidence lineage. Updates, corrections,
denials, and confirmations preserve the original record. An unchanged
family/content pair with different claim state or lineage remains a conflict.
Cross-source relationships use the separate article-family layer described
below. Legacy evidence and families cannot acquire a license or ingestion
provenance retroactively.

`repository.get_ingestion_envelope(requested_evidence_id, as_of=...)` reconstructs
the accepted envelope, preserving an alias's submitted ID. The cutoff is
inclusive on canonical evidence model availability; insertion wall-clock time
does not determine historical visibility. Unknown IDs or legacy evidence return
`None`. Invalid IDs or cutoffs raise `ValueError`, including for missing records.
The reconstructed envelope must match its stored hash.

Missing or cross-source references raise `ReferentialIntegrityError`; future
policy or parent knowledge raises `PointInTimeIntegrityError`. Stale, disabled,
inactive, or insufficiently permissive policies raise `IngestionPolicyError`.
Conflicting identifiers, provenance, legacy adoption, and missing revision
lineage raise `ImmutableRecordConflict`.

Policy reads, deduplication, evidence/lineage writes, and ingestion provenance
share one `BEGIN IMMEDIATE` transaction. Concurrent writers therefore observe
the committed winner. Nested appends use savepoints, including the underlying
`append_evidence` operation, and ordinary failures preserve the caller's pending
work. SQLite may still reject an upgrade of a caller-owned deferred transaction
or abort an entire transaction for some errors; these errors propagate for the
caller to handle. No failed-policy content or failure log is persisted.

`append_evidence` remains a lower-level ledger API for existing foundation
clients. It does not authorize source use; source inputs should enter through
`IngestionService`. Migration 3 adds insertion guards protecting evidence and
lineage against replacement, ingestion rows against mutation, accepted aliases
against ID hijacking, and ingested roots against late lineage insertion.

### Adapter interfaces

`causal_investment_engine.adapters` exports `IngestionAdapter` and category
protocols for SEC filings, company IR, regulators/government, and news providers.
Each declares read-only `source_type`, `adapter_name`, and `adapter_version`, plus
`to_envelope(raw_content, *, metadata) -> IngestionEnvelope`. Implementations
must document their metadata format, preserve content and observed timestamps,
and supply stable identifiers. Runtime protocol checks inspect structure only;
they do not validate source categories or authorize ingestion. The concrete
`SECFilingAdapter` now implements offline normalization for primary 10-K, 10-Q,
8-K, and /A documents. Its [metadata contract](sec_filing_adapter.md) defines
stable identities, explicit amendment links, and separately retained SEC dates.
It uses existing envelope fields and `metadata_json`; no new persistence fields,
migration, or changes to existing domain-contract fields are required. External
provider retrieval remains outside these adapters.

`CompanyIRAdapter` also implements offline normalization for supplied company
releases and explicit revisions. Its [metadata contract](company_ir_adapter.md)
defines opaque caller-supplied issuer/release identities, preserved URLs, and
explicit root/parent lineage. It adds a Python export and an input JSON Schema;
generated company metadata uses the existing envelope `metadata_json` field.
No existing domain fields, persistent columns, or migrations change. These
adapters do not authenticate source ownership or resolve issuer identity.

`RegulatorGovernmentAdapter` adds offline normalization under an explicitly
configured `SourceType.REGULATOR` or `SourceType.GOVERNMENT`. Its
[metadata contract](regulator_government_adapter.md) scopes document identities
by source, authority, and jurisdiction, and requires explicit revision lineage.
An optional `effective_date` is a civil date declaration, retained in existing
envelope metadata. It supplies no publication or knowledge timestamp and never
changes `as_of` visibility. Government reference periods and statistical vintages
remain explicit provider metadata and document/version declarations. The class,
package export, and input schema are additive; no persistent columns, domain
fields, or migrations change. The current ingestion boundary checks source
policy and uses but does not cross-check an adapter's category against the
registered `source_type` or authenticate the issuing authority.

`NewsProviderAdapter` adds offline normalization for supplied news under
`SourceType.NEWS_PROVIDER`. Its [metadata contract](news_provider_adapter.md)
scopes identities by source, provider, publisher, and story. A generated provider
locator makes a public URL optional. Revision lineage and requested uses remain
explicit; attribution and syndication declarations in provider metadata neither
create article relationships nor change claim status. Separately observed
relationships use the existing article-family API and persisted basis evidence.
Provider/publisher IDs are not authenticated or cross-checked against source
policy declarations. The API and input schema are additive, with no persistent
columns, existing domain-field changes, or migrations.

For example, with synthetic policy and document metadata only:

```python
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from causal_investment_engine import (
    EvidenceStatus, IngestionEnvelope, IngestionService, LicenseClass, SourceDefinition,
    SourceTier, SourceType, SourceUse, SQLiteResearchRepository,
)

t = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
source = SourceDefinition(
    source_id="synthetic-ir",
    source_version_id="synthetic-ir-policy-v1",
    source_name="Synthetic Company IR",
    source_tier=SourceTier.PRIMARY,
    source_type=SourceType.COMPANY_IR,
    is_primary=True,
    license_class=LicenseClass.SYNTHETIC,
    allowed_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
    license_reference="synthetic-policy-v1",
    redistribution_constraints="Redistribution prohibited by this test policy.",
    cadence="event_driven",
    active_from=t,
    retrieved_at=t,
    available_to_model_at=t,
    enabled=True,
    canonical_domain="example.test",
)
envelope = IngestionEnvelope(
    evidence_id="synthetic-evidence-1",
    source_id=source.source_id,
    source_version_id=source.source_version_id,
    document_family_id="synthetic-ir:release-1",
    evidence_status=EvidenceStatus.REPORTED,
    title="Synthetic capacity release",
    raw_content="Synthetic company reports an illustrative capacity expansion.",
    first_published_at=t + timedelta(hours=1),
    retrieved_at=t + timedelta(hours=1, minutes=1),
    available_to_model_at=t + timedelta(hours=1, minutes=2),
    adapter_name="synthetic-fixture",
    adapter_version="1",
    requested_uses=(SourceUse.RAW_STORAGE, SourceUse.INTERNAL_RESEARCH),
    canonical_url="https://example.test/releases/1",
)

disabled = replace(
    source,
    source_version_id="synthetic-ir-policy-v2",
    supersedes_source_version_id=source.source_version_id,
    retrieved_at=t + timedelta(hours=2),
    available_to_model_at=t + timedelta(hours=2, minutes=1),
    enabled=False,
    allowed_uses=(),
)
with SQLiteResearchRepository() as repository:
    repository.append_source_definition(source)
    repository.append_source_definition(disabled)
    assert repository.get_source_definition(
        source.source_id, as_of=envelope.available_to_model_at
    ) == source
    assert repository.get_source_definition(source.source_id) == disabled
    assert not repository.append_source_definition(source).inserted
    assert repository.list_source_definitions(source.source_id) == (source, disabled)
    result = IngestionService(repository).ingest(envelope)
    assert result.record_id == envelope.evidence_id
    assert repository.get_ingestion_envelope(result.record_id) == envelope
    assert repository.get_evidence(result.record_id, as_of=t) is None
```

Run `python examples/deterministic_ingestion.py` for a synthetic example covering
duplicate aliases, corrections, point-in-time queries, and a disabled source.

### `evidence_records`

One immutable source version. It contains raw UTF-8 content, a verified SHA-256 hash, provenance, claim state, and time metadata.

A unique `(document_family_id, content_hash)` key prevents accidental duplicate versions. Exact duplicates with otherwise identical metadata resolve to the first canonical evidence ID. If the same family/content hash arrives with conflicting provenance or claim state, ingestion fails rather than silently merging it.

### `evidence_lineage`

Links one new evidence version to its parent with a typed relation:

- update
- correction
- denial
- confirmation
- supersession
- refinement
- translation
- syndication

The earlier record remains unchanged.

### Article-family relationships and retractions

Migration 4 adds immutable `ArticleRelationship` and
`ArticleRelationshipRetraction` persistence in `article_relationships` and
`article_relationship_retractions`. Links reference canonical persisted evidence
IDs without changing source-scoped document families, content, ingestion
provenance, or licenses. Exact raw-content equality and explicitly declared
syndication remain distinct relation types.

Each observation carries `observed_at`, `available_to_model_at`, and method/version
provenance. Referenced evidence must be model-visible by observation; availability
cannot precede observation. Syndication and withdrawals require an explicit
supporting evidence ID. Later withdrawals remain separate records, so historical
active-link queries use the withdrawal's own model-availability cutoff.

`list_article_families(as_of=...)` derives deterministic connected components from
visible evidence and active links in one read snapshot. Every visible evidence
record is included, even if it is a singleton. Components have no persistent
family ID and imply neither a verified origin nor independent corroboration.
See [the complete public API, time semantics, and limitations](article_families.md).

### Structured claims

Migration 5 adds `structured_claims` for immutable supplied statement/type/status
declarations. Each record includes exact Unicode code-point spans into canonical
persisted evidence, explicit parent/family lineage, and extractor/model/prompt/
ontology/data-snapshot provenance. Source timestamps remain on evidence records.
Claim timestamps obey `information_cutoff <= generated_at <= available_to_model_at`.
Evidence and parent claims must already be visible at the cutoff. Queries filter
on the claim's own model availability; corrections never rewrite earlier rows.

`append_claim`, atomic `append_claims`, `get_claim`, and `list_claims` are additive
repository APIs. `ClaimExtractionService` accepts typed records or strict versioned
JSON, with no external calls. The complete public contract, transaction behavior,
single-root family rules, SQL enforcement limits, and citation semantics are in
[the structured claims specification](structured_claims.md).

### Entity registry and claim mentions

Migration 6 adds `entity_definitions` and `claim_mentions`. Entity versions retain
canonical names, aliases, types, ontology versions, supporting evidence IDs,
observation times, and model availability. Each identity has one linear version
chain. Latest queries follow visible lineage even when timestamps tie; disabled
versions do not cause fallback to older aliases.

Mention records cite a persisted model-visible claim, an exact contained evidence
span, supporting evidence, and explicit candidate entity versions. Unresolved,
ambiguous, and resolved states require zero, at least two, and one candidate,
respectively. Revisions preserve the same claim/span scope and append immutable
decisions. Active queries apply supersession only from its model availability.
See [the complete entity and mention API](entity_registry.md) for reference checks,
candidate matching, pinned versions, transaction behavior, and SQL guard limits.

### Research reviews and extraction runs

Migration 7 adds `research_reviews` and `extraction_runs`. Review decisions have
linear versions within a target/reviewer/role scope, evidence references, explicit
cutoff/generation/availability times, and method/model/prompt/ontology/snapshot
provenance. Adjudications cite at least two model-visible reviews from distinct
declared reviewers of the same target. Acceptance never changes the target's
claim state or establishes causal validity. See [the review API](research_reviews.md).

Extraction runs pin canonical source and rule evidence, the exact rules hash,
generated claim IDs, and exact abstention spans with reasons. Run and claim writes
share one transaction; retries check both immutable run and claim payloads. The
literal-cue baseline preserves all three analytical timestamps and requires
explicit denial lineage. The committed fixture and rule hashes make the synthetic
evaluation reproducible; they do not authenticate independent labels or establish
real-data quality. See [the extraction baseline](extraction_baseline.md).

### `events` and `event_evidence`

An event is a point-in-time interpretation of one or more persisted evidence records. Evidence order is retained for deterministic reconstruction.

### `event_lineage`

Links event updates into a family. A report, denial, and later confirmation therefore remain separate events while sharing a traceable chain.

### `causal_edges`

Stores a falsifiable causal hypothesis: source node, target node, sign, lag range, prior/posterior probability, strength distribution, mechanism, evidence, falsifiers, and analytical provenance.

A causal edge is not proof. Statistical validation and analyst review remain separate workstreams.

### `scenarios`

Scenarios are stored as immutable sets. A set must:

- share one event, horizon, information cutoff, generated timestamp, model version, and data snapshot;
- use unique IDs and names;
- use contiguous ordinals starting at zero;
- sum to probability 1 within tolerance.

### `forecasts`

A forecast references one stored scenario and includes revenue, EPS, fair-value, and expected-return ranges, plus confidence, priced-in estimate, evidence, monitoring triggers, model version, and data snapshot.

The repository checks scenario/event/horizon/name/probability consistency before insertion.

## Append-only enforcement

Every audit table has SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers that abort mutation attempts. The application API also exposes append and query operations only.

Exact retries are idempotent through a canonical hash of the complete domain record. Reusing an identifier with a different payload raises `ImmutableRecordConflict`.

Contracts normalize verified SHA-256 content hashes to lowercase and real-valued
fields to floats, including range bounds and zero values. An integer supplied for
a real-valued field therefore has the same record hash after a SQLite round trip.

This normalization is part of the initial, unreleased foundation. Existing
experimental databases are not rewritten: rows created before normalization with
integer-valued real fields, negative zero, or uppercase content hashes may still
fail an idempotent retry or evidence deduplication. Preserve any such audit
database; it requires a separately designed compatibility upgrade before reuse.

## Migration strategy

Migrations are ordered, forward-only Python declarations in `repository/migrations.py` and are recorded in `schema_migrations`.

Each migration's statements and ledger entry run inside a SQLite savepoint, so a
failed migration rolls back its DDL as well as its data changes. Savepoints also
preserve a caller's enclosing transaction.

Migration 2 (`source_registry`) adds the `source_definitions` table, its indexes,
and its append-only/lineage guards. Migration 1 is unchanged. Upgrading a version-1
database retains its existing audit rows and hashes; it does not infer source
definitions from legacy evidence names or rewrite any evidence. No registered
sources are seeded automatically.

Migration 3 (`deterministic_ingestion`) adds the ingestion provenance table and
its indexes/guards, plus insertion guards for existing evidence and lineage.
Migrations 1 and 2 are unchanged. Upgrading a populated version-2 database keeps
all existing source and audit rows, hashes, and original migration ledger entries;
no ingestion records are backfilled. No existing domain-contract field changes.

Migration 4 (`article_family_relationships`) adds relationship and retraction
tables, indexes, and insertion/mutation guards. Migrations 1–3 and existing audit
rows, hashes, and ledger entries are unchanged. No relationships are backfilled
or inferred from legacy families. New public contracts are additive.

Migration 5 (`structured_claims`) adds claim rows with embedded immutable span
payloads, indexes, and insertion/mutation guards. Migrations 1–4 and all previous
audit rows, hashes, and migration ledger entries remain unchanged. No claims are
inferred or backfilled from old evidence or event records. Existing event,
scenario, and forecast contracts remain unchanged.

Migration 6 adds entity and mention tables, immutable payloads, indexes, and
insertion/mutation guards. Migrations 1–5 and existing audit records remain
unchanged. No identities or links are inferred or backfilled from existing
tickers, free-text claims, or the static universe configuration.

Migration 7 adds research review and extraction-run tables with immutable payloads,
reference and lineage checks, and availability indexes. Migrations 1–6 and their
existing audit records remain unchanged. No reviews, labels, or extraction runs
are backfilled from prior records.

After a migration has reached a shared branch:

- never edit its statements;
- add a new, higher migration version;
- keep the migration transactional;
- add upgrade tests using a database at the prior version;
- preserve existing audit records and time semantics.

SQLite is the initial research-store implementation. The public contracts and repository semantics should remain portable to PostgreSQL if scale, concurrency, or operational requirements later justify it.

### Event assemblies and temporal graph snapshots

Migration 8 adds immutable `EventAssembly` and `TemporalGraphSnapshot` records with
explicit reference pins, cutoff/generation/model-availability times, and method,
model, prompt, ontology, and data-snapshot provenance. Event/assembly writes are
atomic. Graphs reject contemporaneous cycles and require financial-driver paths,
while permitting strictly lagged feedback. All prior fields and hashes are unchanged.
See [the temporal graph contract](temporal_graph.md) for evidence closure, version
selection, review semantics, source-time aggregation, SQL limits, and the additive APIs.
