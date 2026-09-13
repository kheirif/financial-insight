# Contract schemas

These JSON Schemas describe the public Python contracts in
`src/causal_investment_engine/contracts.py` and
`src/causal_investment_engine/article_families.py`, plus explicitly documented
adapter metadata inputs.

`research_review.schema.json` and `extraction_run.schema.json` describe immutable
review and extraction-run records added by migration 7. These are typed Python
APIs; callers convert enum/datetime values and tuples explicitly. Python and the
repository additionally check provenance, target/basis availability, review
lineage, rules hashes, exact source citations, and atomic claim/run persistence.
Review acceptance does not change target status. See the [review contract](../docs/research_reviews.md)
and [baseline extraction contract](../docs/extraction_baseline.md).

`entity_definition.schema.json` and `claim_mention.schema.json` describe the
typed entity and mention contracts added by migration 6. Convert JSON enum and
timestamp strings to Python members/aware datetimes and arrays to tuples before
construction; this ticket introduces no JSON ingestion parser for these records.
Python additionally validates strict types, UTC chronology, candidate counts,
exact evidence spans, persisted references, and linear version/decision lineage.
See [the entity registry specification](../docs/entity_registry.md).

`structured_claim.schema.json` describes the immutable claim record and its
exact evidence spans. `claim_extraction_result.schema.json` wraps one or more
claims in a version-1 JSON submission for `ClaimExtractionService.submit_json`.
The service rejects duplicate JSON keys, unknown fields, non-JSON numeric
constants, and duplicate claim IDs. Enable `date-time` format validation in a
JSON Schema validator. Python additionally checks exact integer types, Unicode
quote lengths, UTF-8 text, chronology, and self references; persistence checks
canonical evidence, exact slices, model visibility, and claim-family lineage.
Migration 5 adds storage without changing old domain schemas. See
[the structured claim specification](../docs/structured_claims.md).

The Python dataclasses apply additional cross-field checks that JSON Schema alone
does not fully express, including timestamp ordering, SHA-256 content validation,
scenario-set probability totals, and ordered numerical ranges. Treat successful
JSON Schema validation as necessary but not sufficient before persistence.

All Python contracts normalize timezone-aware datetime inputs to UTC before
checking ordering or shared context. JSON Schema continues to accept datetime
strings with explicit offsets; the stored UTC representation is unchanged.

`source_definition.schema.json` and `ingestion_envelope.schema.json` describe the
source and ingestion contracts. Source definitions are persisted by migration 2;
migration 3 links accepted envelopes to canonical evidence and immutable
policy/adapter provenance without changing these contract schemas. In addition to the checks above,
Python validates effective-window ordering, policy observation timestamps,
UTF-8 encodability, JSON-object metadata, and self references. JSON arrays for
permitted/requested uses must become tuples of `SourceUse` members when creating
Python contracts; other enum and datetime fields likewise require conversion.
Permission order is canonicalized by the Python contracts. The repository
validates source-policy lineage and model availability. `IngestionService` checks
persisted source and evidence references, active windows, and explicit requested
uses before storage. Neither schema nor contract construction grants ingestion
permission; descriptive license terms are retained, not interpreted automatically.

`sec_filing_metadata.schema.json` describes the JSON metadata input to
`SECFilingAdapter.to_envelope`, with raw content passed separately. It rejects
unknown keys and describes supported forms, CIK/accession/document shapes,
explicit requested uses, and amendment/version-dependent lineage requirements.
Python inputs may also use aware `datetime` objects, enum members, and tuples
for requested uses. Enable format validation for JSON dates and timestamps.

The adapter performs additional checks that the schema cannot express, including
normalized root/current identity comparisons, timestamp ordering, non-self
parent IDs, exact Python integer types, UTF-8 content, and embedded provider JSON.
Optional root fields must be supplied together as non-null strings; omitted
roots default to the current filing only for unamended forms. See the
[complete adapter metadata specification](../docs/sec_filing_adapter.md).
This schema introduces no persistent columns, migration, or changes to the
existing domain-contract schemas; generated SEC metadata fits within the
existing envelope's `metadata_json` field.

`company_ir_metadata.schema.json` describes the JSON metadata accepted by
`CompanyIRAdapter.to_envelope`, with raw content passed separately. It requires
explicit source-policy, opaque issuer/release identities, a supplied HTTP(S)
locator, observation times, status, and uses. It rejects unknown keys and checks
parent/relation pairing, version-dependent parent requirements, and denial
status/lineage agreement. Python also accepts aware datetimes, enum members,
and requested-use tuples. Enable format validation for JSON timestamps.

Python additionally checks root/current identity comparisons, parsed URL
hostname and port, timestamp ordering, non-self parents, exact integer types,
UTF-8 text, and embedded provider JSON. A schema-valid input alone neither
authenticates a release nor grants storage permission. This additive adapter
uses existing envelope fields and metadata without new migrations or changes
to existing domain-contract schemas. See the
[company IR metadata specification](../docs/company_ir_adapter.md).

`article_relationship.schema.json` and
`article_relationship_retraction.schema.json` describe the immutable article
relationship and withdrawal contracts persisted by migration 4. They reject
unknown fields and require explicit observation times, model-availability times,
and method provenance. Declared syndication requires a non-null
`basis_evidence_id`; exact-copy relationships may omit it or supply `null`.
Retraction fields, including the supporting evidence reference, are all required.

Convert JSON enum values to `ArticleRelationType` and timestamp strings to aware
datetimes before constructing the Python contracts. Enable JSON Schema
`date-time` format checks for valid timestamps with explicit offsets. Python
enforces distinct endpoints, UTF-8 text, and observation/availability ordering,
and canonicalizes exact-copy endpoints into lexical ID order while preserving
declared-syndication direction. The repository validates canonical persisted IDs,
evidence visibility at observation, exact hash and raw-content equality, and
retraction chronology and uniqueness. Schemas cannot compare those field values
or inspect stored references. A declaration can cite an endpoint or another
persisted record; the repository does not authenticate its content.

These are additive contracts: existing evidence, source, and ingestion schemas
remain unchanged. The derived `ArticleFamily` projection has no persistent ID
or dedicated schema; it is reconstructed at an explicit cutoff from visible
evidence and active links. No schema or relationship grants permission to use
another source's content. See the [article-family API](../docs/article_families.md)
for point-in-time behavior, retractions, transactions, and limitations.

`regulator_government_metadata.schema.json` describes JSON metadata accepted by
`RegulatorGovernmentAdapter.to_envelope`, with raw content passed separately.
The adapter category is a required `SourceType.REGULATOR` or
`SourceType.GOVERNMENT` constructor argument and cannot appear as an input
metadata key. Explicit source-policy, authority, jurisdiction, document identity,
document type, URL, status, observation times, and uses are required. Unknown
keys, unpaired parent/relation fields, invalid version-dependent lineage, and
inconsistent denial status/lineage are rejected.

An optional `effective_date` retains an explicit `YYYY-MM-DD` civil date or null;
it never determines evidence visibility or substitutes for an observation
timestamp. Enable format validation for calendar dates and timestamps. Python
also accepts aware datetime objects, enum members, and requested-use tuples,
and checks root/current comparisons, parsed URL hostname and port, chronology,
non-self parents, exact integer types, UTF-8 text, and embedded provider JSON.

This additive adapter stores generated metadata in existing envelope fields;
no new persistent columns, migrations, or existing domain-contract schema
changes are introduced. Neither validation nor the selected category grants
permission, authenticates an authority, or determines legal applicability. The
existing ingestion boundary checks pinned source-policy permissions but does
not cross-check its source category against the adapter declaration. See the
[regulator/government metadata specification](../docs/regulator_government_adapter.md).

`news_provider_metadata.schema.json` describes JSON metadata accepted by
`NewsProviderAdapter.to_envelope`, with raw content passed separately. It requires
explicit source policy, opaque provider/publisher/story identities, status,
publication/retrieval/model-availability times, and requested uses. A supplied
HTTP(S) URL is optional because the adapter generates a provider locator. Unknown
keys, unpaired parent/relation fields, invalid version-dependent lineage, and
inconsistent denial status/lineage are rejected.

Python also accepts aware datetimes, enum members, and requested-use tuples.
Enable format validation for JSON timestamps. Python additionally checks
root/current comparisons, parsed URL hostname and port, chronology, non-self
parents, exact integer types, UTF-8 text, and embedded provider JSON. A
schema-valid declaration does not establish publisher identity, permission,
independent corroboration, or a persisted article relationship. Attribution stays
in exact provider metadata; article dependence requires separately recorded
relationships with explicit evidence and observation provenance.

This additive adapter uses existing envelope fields without migrations or changes
to existing domain-contract schemas. The current ingestion boundary checks
pinned permissions but does not authenticate provider/publisher declarations or
cross-check the adapter category and provider identity against the source policy.
See the [news metadata specification](../docs/news_provider_adapter.md).

- `event_assembly.schema.json` and `temporal_graph_snapshot.schema.json` describe
  additive immutable input selections and analytical provenance. Persisted references,
  exact evidence closure, chronology, and topology require repository validation.
  See `docs/temporal_graph.md`; no existing schemas or audit contracts change.
