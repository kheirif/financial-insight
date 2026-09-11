# Contract schemas

These JSON Schemas describe the public Python contracts in
`src/causal_investment_engine/contracts.py` and
`src/causal_investment_engine/article_families.py`, plus explicitly documented
adapter metadata inputs.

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
