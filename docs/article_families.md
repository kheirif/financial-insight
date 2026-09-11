# Article families and syndication tracking

Article families expose recorded dependence between persisted evidence versions.
They help downstream research avoid counting copies of one report as independent
corroboration. Relationships and retractions are immutable audit records; a family
is a derived connected component at an explicit information cutoff.

This boundary accepts already-persisted evidence. It performs no retrieval,
source discovery, semantic matching, claim extraction, LLM calls, or brokerage
execution. It does not assign causal validity, confidence, or financial meaning.
All examples use synthetic content and explicit source permissions.

## Two different family concepts

`EvidenceRecord.document_family_id` remains the adapter's stable identity for a
document and its revisions. Existing evidence deduplication and revision lineage
continue to use that identity. Article clustering does not rewrite it, change an
evidence ID, merge raw records, or add implicit edges between revisions.

An `ArticleFamily` groups canonical persisted evidence IDs through active article
relationships at `as_of`. It can cross sources and document-family IDs. The same
stored records can form different components at different cutoffs as links become
available or are retracted. There is no persistent article-family identifier.

Use the canonical `AppendResult.record_id` returned by ingestion, including when
ingestion reports a duplicate. Accepted duplicate input IDs are ingestion aliases,
not additional persisted evidence nodes, and are not accepted as relationship
endpoints or declaration references.

## Immutable relationship contract

`ArticleRelationship`, `ArticleRelationshipRetraction`, `ArticleFamily`,
`ArticleRelationType`, and `ArticleFamilyService` are exported from
`causal_investment_engine`. The record contracts are frozen dataclasses.

`ArticleRelationship` has these fields:

| Field | Meaning |
| --- | --- |
| `relationship_id` | Immutable identity for this recorded observation. |
| `evidence_id` | One persisted endpoint; for declared syndication, the derived article. |
| `related_evidence_id` | The other persisted endpoint; for declared syndication, the declared origin. |
| `relation_type` | `ArticleRelationType.EXACT_COPY` (`"exact_copy"`) or `ArticleRelationType.DECLARED_SYNDICATION` (`"declared_syndication"`). |
| `observed_at` | Explicit time when this relationship was observed. |
| `available_to_model_at` | Explicit time when the relationship became eligible for model use. |
| `method` | Nonblank name of the process or declaration interpretation producing the relationship. |
| `method_version` | Nonblank version of that process. |
| `basis_evidence_id` | Persisted declaration supporting syndication; required for declared syndication, optional for exact copies. |

Endpoints must be distinct. Exact-copy endpoints are normalized into lexical ID
order because equality is symmetric. Declared-syndication endpoints retain their
direction: `evidence_id` derives from `related_evidence_id`. Python enum fields
take enum members rather than plain strings.

An exact-copy relationship requires equality of both the stored content hash and
the exact raw string. Whitespace, HTML markup, Unicode representation, and line
endings are not normalized. Equality does not establish which source originated
the text, whether a use was licensed, or whether the reporting is true.

A declared-syndication relationship can connect different text. Its declaration
must be identified explicitly by a persisted evidence reference. That reference
can be one of the endpoints or another record. The repository checks
that the reference exists and was available; it does not parse or authenticate
the assertion in its content. An attribution is auditable evidence of a declared
relationship, not a verified origin claim. The caller must select appropriate
evidence and record the interpretation method and version.

## Observation time and model visibility

All relationship and retraction timestamps require timezone-aware datetimes and
normalize to UTC. `available_to_model_at` cannot precede `observed_at`. Both
endpoint records and any supplied basis evidence must already be model-visible
by `observed_at`. Publication alone is insufficient.

Queries with `as_of` include records at the inclusive boundary
`available_to_model_at <= as_of`. A relationship observed on Monday but only
available on Tuesday cannot group Monday's evidence. A later declaration or
retraction does not rewrite an earlier projection. The four source timestamps
remain unchanged; relation-observation time and relation availability are
additional concepts, not substitutes for source publication or retrieval.

The caller supplies these times explicitly. The implementation cannot prove the
historical truth of caller-supplied observation times. SQLite insertion time is
an audit timestamp and is not used to infer model availability. Point-in-time
results therefore rely on honest, retained observation provenance.

## Retractions preserve the original observation

`ArticleRelationshipRetraction` records a withdrawal without deleting or editing
the relationship. Every field is required:

| Field | Meaning |
| --- | --- |
| `retraction_id` | Immutable identity for the retraction. |
| `relationship_id` | Existing relationship being withdrawn. |
| `observed_at` | Time the withdrawal was observed, at or after the relationship's model availability. |
| `available_to_model_at` | Time the withdrawal became eligible for model use, at or after its observation. |
| `reason` | Nonblank explanation of the withdrawal. |
| `method` | Process that interpreted the withdrawal. |
| `method_version` | Version of that process. |
| `basis_evidence_id` | Persisted supporting evidence, model-visible by the withdrawal's observation time. |

Each relationship can have one retraction, including a stored withdrawal whose
availability is still in the future. An exact retry is idempotent; a second
retraction for the same relationship conflicts. Once the retraction is visible,
the edge is omitted from active queries and family projections. The original
relationship remains available in audit queries, including by ID. A retraction
does not revise the endpoints, their source policies, their claim status, or
their evidence lineage.

Removing an edge can split a component, but only if no other active path still
connects its endpoints. A retraction does not prohibit a later independently
recorded relationship with a new ID and explicit observation provenance. There
is no implicit restoration or automatic interpretation of correction text.
Retrying the original relationship ID remains an idempotent audit retry and does
not reactivate the withdrawn edge.

## Repository API

The additions to `SQLiteResearchRepository` are:

| Method | Behavior |
| --- | --- |
| `append_article_relationship(record)` | Validate references, chronology, and relation semantics; append or return an idempotent `AppendResult`. |
| `append_article_relationships(records)` | Append an immutable tuple of relationships atomically, returning results in input order. |
| `append_article_relationship_retraction(record)` | Append an evidence-backed withdrawal, preserving the relationship. |
| `get_article_relationship(relationship_id, as_of=None)` | Return an available relationship by ID, even if retracted; unknown or not-yet-visible IDs return `None`. |
| `list_article_relationships(as_of=None, active_only=False, relation_type=None)` | Return visible relationship history; `active_only=True` excludes relationships with a visible retraction. |
| `list_article_relationship_retractions(relationship_id=None, as_of=None)` | Return visible withdrawals, optionally restricted to one relationship. |
| `list_article_families(*, as_of, relation_type=None)` | Derive all visible connected components using active relationships of the selected type, or both types by default. |

The query filters other than the leading lookup ID are keyword arguments.
Omitting `as_of` on audit lookups means all stored knowledge; family projections
require an explicit, aware `as_of` and do not infer the present time. Invalid or
naive timestamps are rejected. A `relation_type` filter requires the corresponding
enum member. Relationship and retraction lists are ordered by model availability
and then their respective IDs.

Each returned frozen `ArticleFamily` contains `as_of`, sorted `evidence_ids`, and
sorted `relationship_ids`. Families have deterministic ordering. Every visible
evidence record belongs to a component, including singletons with no relationship
IDs. A declaration or retraction's basis evidence is a reference, not an implicit
member of the endpoint component; it appears as its own singleton unless it also
has an explicit endpoint relationship.

Both relation types contribute undirected connections for component membership.
Syndication direction remains intact in the stored relationship and can be read
through the audit API. Filtering by `relation_type` recomputes components using
only that type; it can split a mixed-type family. Evidence and active-edge reads
share one SQLite snapshot, so a concurrent append cannot mix two database states
within one projection. Connectedness expresses the recorded dependence paths,
not transitive proof of common authorship, identical
content across every pair, or one originating publication.

Missing canonical evidence or relationship references raise
`ReferentialIntegrityError`; references unavailable at observation raise
`PointInTimeIntegrityError`. Reusing an identifier with a changed record or
retracting an already-retracted relationship raises `ImmutableRecordConflict`.
Constructing invalid local fields or appending a claimed exact copy with unequal
content raises `ValueError`. Exact retries preserve the original payload and do
not create new audit observations.

## Deterministic exact-copy service

The optional service records exact-copy relationships among an explicitly chosen
tuple of unique canonical evidence IDs:

```python
results = ArticleFamilyService(repository).record_exact_copies(
    (first_canonical_id, second_canonical_id),
    observed_at=observation_time,
    available_to_model_at=eligibility_time,
)
```

The service loads the specified evidence, checks visibility at observation, and
groups equal content hashes and exact raw strings. Within each matching group it
sorts evidence IDs and links the lexical minimum to each other member. This star
uses `n - 1` edges for `n` copies rather than recording every pair. Each edge has
`method="exact-content"` and `method_version="1"`; generated IDs hash the
canonical endpoint pair, explicit times, and method provenance.

The same IDs and timestamps in another input order produce the same edges and
idempotent results. Empty and singleton input tuples are accepted and add no
edges; every selected ID must still exist and be visible at observation, even
when no match is found. Singleton content groups add no edges. The service does not
search unselected evidence, infer timestamps, or infer declared syndication from
matching text. Different selected subsets or observation times can produce
additional auditable edges; this is not a global once-only deduplication process.
Callers should replay the original inputs and timestamps for exact retries.

Generated edges are appended as one atomic batch. If validation or insertion of
any edge fails, no edge from that batch is committed. The repository uses a
writer transaction when it owns the transaction and savepoints inside a caller's
transaction; ordinary append failures preserve unrelated caller work. SQLite
lock or transaction-abort errors can still require the caller to retry its
transaction.

## Persistence, permissions, and scope

Forward-only migration 4 adds the append-only `article_relationships` and
`article_relationship_retractions` tables, indexes, reference checks, and mutation
guards. Migrations 1–3 and their ledger entries remain unchanged. Upgrades preserve
existing evidence, source policies, ingestion aliases, lineage, and hashes without
backfilling any inferred article relationships.

The existing evidence and ingestion contracts are unchanged. Raw content stays
with each canonical evidence record, while its source policy and accepted uses
remain accessible through ingestion provenance. An article family does not
inherit a member's license, grant access to another member's content, or permit
redistribution. Clustering does not reevaluate or broaden ingestion permissions;
future use-time authorization remains separate.

This implementation covers exact textual copies and explicitly declared
syndication only. It does not merge similar reports, detect paraphrases, infer
origin from publication times, propagate evidence revision lineage, choose a
representative article, or calculate independence weights. Its in-process
connected-component projection scans the visible evidence and relationships;
incremental indexing and large-scale clustering remain future work.

Run `python examples/article_family_clustering.py` for synthetic source
registration and ingestion, delayed exact-copy discovery, explicit syndication,
and a later attribution withdrawal. The example verifies both the resulting
split and preservation of the earlier family projection.
