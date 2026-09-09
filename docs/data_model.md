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

## Main records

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
