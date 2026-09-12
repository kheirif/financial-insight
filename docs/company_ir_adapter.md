# Offline company IR adapter

`CompanyIRAdapter` converts supplied company release text and explicit metadata
into an immutable `IngestionEnvelope`. It preserves nonblank UTF-8-encodable
Python text exactly, including HTML, Unicode, and line endings. It does not
retrieve URLs, discover releases, parse content, resolve entities, authenticate
company statements, or infer claim status or dates.

The class is exported from `causal_investment_engine` and
`causal_investment_engine.company_ir`:

```python
adapter = CompanyIRAdapter()
envelope = adapter.to_envelope(raw_content, metadata=metadata)
```

Its fixed declarations are `source_type = SourceType.COMPANY_IR`,
`adapter_name = "company-ir"`, and `adapter_version = "1"`. Source registration
and ingestion are separate operations. `IngestionService` checks the pinned
source policy, explicit permissions, chronology, and persisted parents before
writing content. A company URL or adapter declaration supplies no storage or
redistribution permission and does not validate the content's claims.

## Input metadata

`metadata` must be a mapping containing only the keys below. Unknown keys are
rejected, including attempted overrides of generated IDs, adapter declarations,
source tier, or licensing. Every text value must be UTF-8-encodable. The
[JSON input schema](../schemas/company_ir_metadata.schema.json) describes the
JSON-compatible form. Python also accepts aware `datetime` objects, corresponding
enum members, and lists or tuples for requested uses.

| Required key | Accepted value |
| --- | --- |
| `source_id` | Nonblank registered source ID, retained exactly. |
| `source_version_id` | Nonblank ID pinning an immutable source-policy version. |
| `issuer_id` | Opaque nonblank issuer ID supplied by the caller, retained exactly. No ticker lookup or entity resolution occurs. |
| `release_id` | Opaque nonblank release ID supplied by the caller, retained exactly. |
| `canonical_url` | Absolute HTTP or HTTPS URL with a nonempty parsed hostname, valid port if present, and no credentials, literal whitespace, or C0/C1 controls. Retained exactly. |
| `title` | Nonblank string, retained exactly. |
| `evidence_status` | Explicit `rumor`, `reported`, `corroborated`, `confirmed`, `denied`, or `superseded`; Python also accepts `EvidenceStatus` members. |
| `first_published_at` | Explicit aware timestamp for first publication of this release. |
| `retrieved_at` | Explicit aware timestamp for retrieval of this observed version. |
| `available_to_model_at` | Explicit aware timestamp for this version's model availability. |
| `requested_uses` | Unique `raw_storage`, `internal_research`, and/or `redistribution` values, including `raw_storage`; Python also accepts `SourceUse` members. |

| Optional key | Behavior |
| --- | --- |
| `document_version` | Positive Python integer, default `1`; booleans, floats, and `None` are rejected. This is a caller-managed observation label. |
| `root_release_id` | Opaque nonblank family-root release ID. Defaults to current `release_id`; explicit `None` is rejected. |
| `parent_evidence_id` | Nonblank persisted canonical parent ID, supplied with `lineage_relation`; omitted or paired `None` values mean no parent. |
| `lineage_relation` | Explicit `update`, `correction`, `denial`, `confirmation`, `supersession`, `refinement`, `translation`, or `syndication`; Python also accepts `LineageRelation` members. Supplied with the parent, or `None`. |
| `last_updated_at` | Aware source-update timestamp or `None`; omitted means `None`. |
| `language` | Nonblank string, default `"en"`; `None` is rejected. |
| `metadata_json` | JSON string encoding an object, default `"{}"`; `None`, arrays, and non-JSON constants such as `NaN` are rejected. The exact string is retained in generated metadata. |

Identifiers are case-sensitive opaque strings. The adapter does not trim,
case-fold, Unicode-normalize, or infer them from the URL or title. The caller
must establish stable source, issuer, and release identities before ingestion.
The URL is a caller-supplied locator: validation does not confirm that its host
matches the registered domain, belongs to the issuer, or exists. No URL is
contacted. URL spelling, case, escaping, query strings, and fragments are retained
as supplied and participate in immutable envelope provenance.

Timestamp strings must carry an explicit UTC offset, such as
`2026-01-02T12:00:00Z` or `2026-01-02T07:00:00-05:00`. Python accepts aware ISO
8601 strings through `datetime.fromisoformat`; JSON Schema uses the narrower
`date-time` format. Dates in release content or URLs never supply an implicit
timestamp. Times normalize to UTC before comparison. Publication must be at or
before retrieval; model availability must be at or after retrieval. An update
time, when supplied, must fall between publication and retrieval.

## Release identity and lineage

An initial release has `document_version = 1`, uses its own release ID as the
family root, and cannot have a parent. An updated observation of the same release
uses `document_version > 1` with an explicit parent and relation. A separate
correcting, denying, or confirming release can use a new `release_id` and version
`1`, but must explicitly identify the earlier `root_release_id`, parent evidence,
and relationship. A different root always requires that parent and relationship.

The version label need not be one greater than the parent's label. The adapter
does not parse a parent ID, infer the appropriate relationship, or check content
for a correction. A denial requires `evidence_status = "denied"` and
`lineage_relation = "denial"` together, as in the existing envelope contract.
Other relationships and statuses remain explicit caller declarations.

Let each `part` below be `urllib.parse.quote(value, safe="")` for the corresponding
source, issuer, release, and root identifiers. The adapter derives:

```text
document_family_id = ir:{sourcepart}:{issuerpart}:{rootpart}
evidence_id        = ir:{sourcepart}:{issuerpart}:{releasepart}:v{document_version}
provider_record_id = ir:{issuerpart}:{releasepart}
```

Escaping each component separately keeps delimiters inside opaque identifiers
distinct. The IDs do not depend on URL, content hash, policy version, or current
clock. Changing an accepted envelope while retaining its evidence ID raises an
immutable-record conflict during ingestion.

The parent may be any earlier canonical ingested evidence in the same source
and family, subject to the existing chronology checks; it need not be the root.
The adapter validates local structure only. The ingestion boundary establishes
that the referenced source, policy, parent, and family exist and agree. A parent
from a different source, issuer-scoped family, or root family is rejected there.
Cross-source relationships belong in the article-family layer.

New version labels do not bypass strict duplicate checks. Unchanged content in
the same family with different timestamps, claim state, version metadata, or
other provenance conflicts. An exact retry preserves the original submitted
content, metadata, and timestamps and returns the accepted evidence ID.

## Generated envelope metadata

The existing envelope's `metadata_json` contains this object:

```text
{
  "company_ir": {
    "issuer_id": <exact issuer ID>,
    "release_id": <exact current release ID>,
    "document_version": <positive observation version>,
    "root_release_id": <exact family-root release ID>
  },
  "provider_metadata_json": <exact supplied metadata_json string>
}
```

The outer object uses sorted keys, compact separators, and preserved Unicode.
Provider metadata remains an exact nested string, including whitespace and key
order, and cannot override generated fields. The canonical URL and all four
timestamps use existing envelope fields. Existing ingestion provenance retains
the adapter version, pinned source policy, permissions, and complete envelope
hash. This is an additive adapter API and input schema; there are no new domain
fields, persistent columns, migrations, or changes to existing contract schemas.

## Synthetic example

All content and identifiers in this example are synthetic:

```python
from causal_investment_engine import CompanyIRAdapter

adapter = CompanyIRAdapter()
metadata = {
    "source_id": "synthetic-ir",
    "source_version_id": "synthetic-ir-policy-v1",
    "issuer_id": "synthetic-chipmaker",
    "release_id": "capacity-release",
    "canonical_url": "https://example.test/releases/capacity",
    "title": "Synthetic capacity release",
    "evidence_status": "reported",
    "first_published_at": "2026-01-02T12:00:00Z",
    "retrieved_at": "2026-01-02T12:01:00Z",
    "available_to_model_at": "2026-01-02T12:02:00Z",
    "requested_uses": ["raw_storage", "internal_research"],
    "metadata_json": '{ "fixture": true }',
}
original = adapter.to_envelope("Synthetic company announces capacity.", metadata=metadata)
correction = adapter.to_envelope(
    "Synthetic company corrects its capacity announcement.",
    metadata={
        **metadata,
        "release_id": "capacity-correction",
        "root_release_id": metadata["release_id"],
        "canonical_url": "https://example.test/releases/capacity-correction",
        "parent_evidence_id": original.evidence_id,
        "lineage_relation": "correction",
        "first_published_at": "2026-01-03T12:00:00Z",
        "retrieved_at": "2026-01-03T12:01:00Z",
        "available_to_model_at": "2026-01-03T12:02:00Z",
    },
)
assert original.evidence_id == "ir:synthetic-ir:synthetic-chipmaker:capacity-release:v1"
assert correction.document_family_id == original.document_family_id
```

Constructing envelopes does not persist evidence. Register a policy that
explicitly allows the requested uses and ingest the original before its
correction. Run `python examples/system_walkthrough.py` for a complete synthetic
source registration, ingestion, retry, revision, and point-in-time demonstration
that continues through event, scenario, and forecast persistence.

## Schema and runtime validation

JSON Schema checks keys, basic types, enum values, explicit uses, URL shape,
parent/relation pairing, version-dependent parent requirements, and denial
status/lineage agreement. At version `1`, a parent requires an explicit root key.
Defaults are annotations; schema validators do not insert them. Enable format
checks to validate JSON timestamp strings.

Python additionally compares root/current IDs, validates the parsed URL hostname
and port, checks timestamp ordering and non-self parents, rejects Python floats
and booleans as versions, and validates UTF-8 text and the embedded JSON object.
Schema validation cannot compare root/current values or inspect stored policy
and evidence records. Successful schema validation is therefore insufficient
to construct or ingest an envelope. The
[ingestion boundary](data_model.md#deterministic-ingestion) supplies persisted
permission, lineage, conflict, and transactional checks.
