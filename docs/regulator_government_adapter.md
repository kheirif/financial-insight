# Offline regulator/government adapter

`RegulatorGovernmentAdapter` converts supplied regulator or government document
text and explicit metadata into an immutable `IngestionEnvelope`. It preserves
nonblank UTF-8-encodable Python text exactly, including HTML, Unicode, and line
endings. It performs no retrieval, content parsing, authority resolution, source
authentication, legal interpretation, or inference of dates and claim status.

The class is exported from `causal_investment_engine` and
`causal_investment_engine.regulator_government`:

```python
from causal_investment_engine import RegulatorGovernmentAdapter, SourceType

adapter = RegulatorGovernmentAdapter(source_type=SourceType.REGULATOR)
envelope = adapter.to_envelope(raw_content, metadata=metadata)
```

Construction requires an explicit `SourceType.REGULATOR` or
`SourceType.GOVERNMENT` enum member; strings and other categories are rejected.
The adapter is a frozen dataclass with slots. Its read-only declarations are the
selected `source_type`, `adapter_name = "regulator-government"`, and
`adapter_version = "1"`. There is no default category, and input metadata cannot
override it.

Source registration and ingestion remain separate operations. `IngestionService`
checks the pinned source policy, explicit permissions, chronology, and persisted
parents before writing content. Neither a government URL, a document type, nor
the adapter category grants storage or redistribution permission. License class
does not imply allowed uses, including when a policy declares `public_domain`.

## Input metadata

`metadata` must be a mapping containing only the keys below. Unknown keys are
rejected, including overrides of generated IDs, adapter declarations, source
tier, or licensing. Text values must be UTF-8-encodable. The
[JSON input schema](../schemas/regulator_government_metadata.schema.json)
describes the JSON-compatible form. Python also accepts aware `datetime` objects,
corresponding enum members, and lists or tuples for requested uses.

| Required key | Accepted value |
| --- | --- |
| `source_id` | Nonblank registered source ID, retained exactly. |
| `source_version_id` | Nonblank ID pinning an immutable source-policy version. |
| `authority_id` | Opaque nonblank authority ID, retained exactly. |
| `jurisdiction` | Opaque nonblank jurisdiction ID, retained exactly; no country-code lookup or normalization. |
| `document_id` | Opaque nonblank document ID, retained exactly. |
| `document_type` | Nonblank descriptive type, retained exactly; for example a caller-declared rule, notice, or statistics release. No type establishes legal status. |
| `canonical_url` | Absolute HTTP or HTTPS URL with a nonempty parsed hostname, valid port if present, and no credentials, literal whitespace, or C0/C1 controls. Retained exactly. |
| `title` | Nonblank string, retained exactly. |
| `evidence_status` | Explicit `rumor`, `reported`, `corroborated`, `confirmed`, `denied`, or `superseded`; Python also accepts `EvidenceStatus` members. |
| `first_published_at` | Explicit aware timestamp for first publication of this document. |
| `retrieved_at` | Explicit aware timestamp for retrieval of this observed version. |
| `available_to_model_at` | Explicit aware timestamp for this version's model availability. |
| `requested_uses` | Unique `raw_storage`, `internal_research`, and/or `redistribution` values, including `raw_storage`; Python also accepts `SourceUse` members. |

| Optional key | Behavior |
| --- | --- |
| `document_version` | Positive Python integer, default `1`; booleans, floats, and `None` are rejected. A caller-managed observation label. |
| `root_document_id` | Opaque nonblank family-root document ID. Defaults to current `document_id`; explicit `None` is rejected. |
| `parent_evidence_id` | Nonblank persisted canonical parent ID, supplied with `lineage_relation`; omitted or paired `None` values mean no parent. |
| `lineage_relation` | Explicit `update`, `correction`, `denial`, `confirmation`, `supersession`, `refinement`, `translation`, or `syndication`; Python also accepts `LineageRelation` members. Supplied with the parent, or `None`. |
| `last_updated_at` | Aware source-update timestamp or `None`; omitted means `None`. |
| `effective_date` | Valid calendar date string in exactly `YYYY-MM-DD` form, or `None`; omitted means `None`. Date and datetime objects are rejected. Retained separately from all observation timestamps. |
| `language` | Nonblank string, default `"en"`; `None` is rejected. |
| `metadata_json` | JSON string encoding an object, default `"{}"`; `None`, arrays, and non-JSON constants such as `NaN` are rejected. Its exact string is retained in generated metadata. |

Identities and document types are case-sensitive opaque strings. The adapter
does not trim, case-fold, Unicode-normalize, or derive them from titles, URLs, or
content. The caller must establish stable source, authority, jurisdiction, and
document identities. The URL is a locator declaration: validation does not
verify that the host matches a registered domain, belongs to an authority, or
exists. URL spelling, case, escaping, query strings, and fragments are retained
and participate in immutable envelope provenance.

## Observation timestamps and effective dates

Timestamp strings must include an explicit UTC offset, such as
`2026-01-02T12:00:00Z` or `2026-01-02T07:00:00-05:00`. Python accepts aware ISO
8601 strings through `datetime.fromisoformat`; JSON Schema uses the narrower
`date-time` format. Times normalize to UTC before comparison. Publication must
be at or before retrieval, and model availability must be at or after retrieval.
An update time, when supplied, must fall between publication and retrieval.

`effective_date` is a civil date supplied by the caller. The adapter retains it
as a string in generated metadata without assigning a timezone or midnight
timestamp. It never replaces publication, update, retrieval, or model availability
and does not gate evidence visibility. A declared effective date may precede or
follow publication: neither retroactive knowledge nor delayed knowledge follows
from it. The adapter does not determine when a rule applies, whether it is final,
or whether a later document changes its legal effect. Dates embedded in content,
URLs, document IDs, or provider metadata supply no implicit timestamp.

For government statistical releases, a reference period belongs in the supplied
`metadata_json`; it is not an observation time. Each newly published vintage or
revised observation needs explicit document/version identifiers and lineage.
The adapter preserves those declarations without extracting figures, replacing
an earlier vintage, or inferring when the reference-period data became known.

## Document identity and explicit lineage

An initial document has `document_version = 1`, uses its own document ID as its
family root, and cannot have a parent. A revised observation of the same document
uses `document_version > 1` and an explicit parent and relation. A separate
correcting, denying, confirming, or superseding document can use a new
`document_id` and version `1`, but must supply the earlier `root_document_id`,
parent evidence ID, and relationship. A different root always requires a parent
and relationship. The root belongs to the same authority/jurisdiction namespace.

Version labels need not increase by one. The adapter does not parse the parent's
ID, infer revision semantics from text or document type, or resolve supersession
automatically. A denial requires `evidence_status = "denied"` and
`lineage_relation = "denial"` together under the existing envelope contract.
Other statuses and relationships remain caller declarations.

Let each `part` below be `urllib.parse.quote(value, safe="")` for the corresponding
source, authority, jurisdiction, document, and root identifiers. The adapter
derives:

```text
document_family_id = reggov:{sourcepart}:{authoritypart}:{jurisdictionpart}:{rootpart}
evidence_id        = reggov:{sourcepart}:{authoritypart}:{jurisdictionpart}:{documentpart}:v{document_version}
provider_record_id = reggov:{authoritypart}:{jurisdictionpart}:{documentpart}
```

Escaping each component separately distinguishes delimiter characters within
opaque identifiers. IDs do not depend on content, URL, effective date, policy
version, source category, or the current clock. Changing an accepted envelope
while keeping its evidence ID causes an immutable-record conflict at ingestion.

The parent can be any earlier canonical ingested evidence in the same source
and family, subject to existing chronology checks; it need not be the root.
The adapter checks local structure. The ingestion boundary verifies persisted
source/policy/parent references and family agreement. A parent from a different
source, authority, jurisdiction, or root family fails there. Cross-source links
belong in the article-family layer. No audit record is overwritten.

New observation labels do not bypass duplicate checks. Unchanged content within
one family with changed timestamps, claim state, version metadata, or other
provenance conflicts. Exact retries preserve the submitted content, metadata,
and timestamps and return the accepted evidence ID without new writes.

## Generated metadata and provenance

The existing envelope's `metadata_json` contains:

```text
{
  "regulator_government": {
    "source_type": <selected SourceType value string>,
    "authority_id": <exact authority ID>,
    "jurisdiction": <exact jurisdiction ID>,
    "document_id": <exact current document ID>,
    "document_type": <exact descriptive document type>,
    "root_document_id": <exact family-root document ID>,
    "document_version": <positive observation version>,
    "effective_date": <explicit YYYY-MM-DD string or null>
  },
  "provider_metadata_json": <exact supplied metadata_json string>
}
```

The outer object uses sorted keys, compact separators, and preserved Unicode.
Provider metadata remains an exact nested string, including whitespace and key
order; it cannot override generated fields. Existing envelope fields retain
the URL, four timestamps, explicit evidence lineage, and requested uses. Existing
ingestion provenance retains the adapter version, pinned source policy, accepted
uses, and complete envelope hash. Source-policy records retain licensing and
redistribution declarations.

The selected adapter category is a provenance declaration. The existing
ingestion service does not cross-check that declaration against the pinned
source policy's `source_type`; callers must select a matching adapter category
and source policy. No source identity or ownership is authenticated. The adapter
introduces an additive Python API and input schema without changing existing
domain-contract fields, persistent columns, applied migrations, or stored audit
records. No brokerage execution path is introduced.

## Synthetic example

All content and identities below are synthetic:

```python
from causal_investment_engine import RegulatorGovernmentAdapter, SourceType

adapter = RegulatorGovernmentAdapter(SourceType.REGULATOR)
metadata = {
    "source_id": "synthetic-regulator",
    "source_version_id": "synthetic-regulator-policy-v1",
    "authority_id": "synthetic-authority",
    "jurisdiction": "synthetic-jurisdiction",
    "document_id": "illustrative-notice",
    "document_type": "notice",
    "canonical_url": "https://example.test/notices/illustrative",
    "title": "Synthetic notice",
    "evidence_status": "reported",
    "first_published_at": "2026-01-02T12:00:00Z",
    "retrieved_at": "2026-01-02T12:01:00Z",
    "available_to_model_at": "2026-01-02T12:02:00Z",
    "effective_date": "2026-02-01",
    "requested_uses": ["raw_storage", "internal_research"],
    "metadata_json": '{ "fixture": true }',
}
original = adapter.to_envelope("Synthetic authority publishes a notice.", metadata=metadata)
correction = adapter.to_envelope(
    "Synthetic authority corrects its notice.",
    metadata={
        **metadata,
        "document_version": 2,
        "parent_evidence_id": original.evidence_id,
        "lineage_relation": "correction",
        "last_updated_at": "2026-01-03T12:00:00Z",
        "retrieved_at": "2026-01-03T12:01:00Z",
        "available_to_model_at": "2026-01-03T12:02:00Z",
    },
)
assert correction.document_family_id == original.document_family_id
assert correction.first_published_at == original.first_published_at
```

Constructing envelopes does not persist evidence. Register a policy explicitly
allowing the requested uses, then ingest the original before the correction.
Run `python examples/system_walkthrough.py` for a complete offline synthetic
replay through SEC, company IR, regulator, and government ingestion, explicit
revisions, and point-in-time queries, together with manually supplied analytical
records across four horizons and rejection of later evidence at earlier cutoffs.

## Schema and runtime checks

JSON Schema rejects unknown keys and checks basic types, enum values, URL shape,
explicit uses, parent/relation pairing, version-dependent parent requirements,
and denial status/lineage agreement. Version `1` with a parent requires an
explicit root key. Defaults are annotations; validators do not insert them.
Enable format validation for calendar dates and timestamp strings.

Python additionally checks root/current equality, valid calendar dates, parsed
URL hostname and port, timestamp ordering, non-self parents, Python integer
types, UTF-8 text, and the embedded JSON object. Schema validation cannot compare
root/current values, inspect persisted records, or establish source authenticity
or permission. The [ingestion boundary](data_model.md#deterministic-ingestion)
supplies persisted permission, lineage, conflict, and transactional checks.
