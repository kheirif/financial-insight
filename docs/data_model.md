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
`Scenario`, `Forecast`, `SourceDefinition`, and `IngestionEnvelope`) require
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
are unchanged. No migration is required; schema version 1 is unchanged.

This fix does not rewrite audit history. Older code could persist records whose
timestamps had invalid absolute ordering during a repeated hour, or scenario
sets whose contexts differed by one hour. Invalid per-record chronology can
still fail validation when read. A mismatched scenario set can still be read as
individual rows, but retrying it as a set fails the shared-context check.
Preserve any affected database for a separately designed audit/recovery process;
the fix prevents new invalid records through the contracts rather than inferring
replacement timestamps for existing rows.

## Main records

### Source and ingestion contracts (not yet persisted)

`SourceDefinition` and `IngestionEnvelope` are frozen Python dataclasses exported
from `causal_investment_engine`. They introduce no database tables or changes to
the existing `EvidenceRecord` fields. Schema migration version 1 is unchanged.
The registry and ingestion service will need a forward-only migration when they
persist these records and their links to evidence.

`SourceDefinition` describes one source-policy version:

- `source_id` is the stable source identity; `source_version_id` identifies this
  immutable policy version. A changed policy receives a new version ID and can
  link to the earlier version through `supersedes_source_version_id`.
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
  `SourceUse.RAW_STORAGE`, because the planned ingestion boundary persists raw
  versions. It grants no permission and does not default to redistribution.

These contracts perform local validation only. A disabled source, a deny-all
policy, or a policy outside its effective window is still a valid audit object.
The future registry/service must reject its use for ingestion, verify source and
parent existence and identity, enforce supersession ordering, check the pinned
policy's model availability at the ingestion cutoff, and evaluate the effective
window at ingestion time rather than publication time. It must also ensure that
the applicable policy permits every requested use before persisting raw content.
Descriptive licensing constraints are not an executable policy checker.
Hashing, deduplication, storage, and cross-record checks are not implemented by
constructing an envelope.

For example, with synthetic policy and document metadata only:

```python
from datetime import datetime, timedelta, timezone
from causal_investment_engine import (
    EvidenceStatus, IngestionEnvelope, LicenseClass, SourceDefinition,
    SourceTier, SourceType, SourceUse,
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
```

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

After a migration has reached a shared branch:

- never edit its statements;
- add a new, higher migration version;
- keep the migration transactional;
- add upgrade tests using a database at the prior version;
- preserve existing audit records and time semantics.

SQLite is the initial research-store implementation. The public contracts and repository semantics should remain portable to PostgreSQL if scale, concurrency, or operational requirements later justify it.
