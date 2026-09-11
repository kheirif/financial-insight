# Offline SEC filing adapter

`SECFilingAdapter` converts already-retrieved primary filing text and explicit
metadata into an immutable `IngestionEnvelope`. It supports `10-K`, `10-Q`,
`8-K`, `10-K/A`, `10-Q/A`, and `8-K/A`. The content is a nonblank, UTF-8-encodable
Python string containing the primary document's text or HTML. The adapter
preserves it exactly; it does not parse HTML, extract claims or XBRL facts,
discover documents, or fetch a URL.

The class is exported from `causal_investment_engine` and
`causal_investment_engine.sec_filings`. Its interface is:

```python
adapter = SECFilingAdapter()
envelope = adapter.to_envelope(raw_content, metadata=metadata)
```

Its fixed declarations are `source_type = SourceType.SEC_FILING`,
`adapter_name = "sec-filing"`, and `adapter_version = "1"`. Source registration
and ingestion remain separate operations. `IngestionService` verifies the
pinned policy, permitted uses, availability, and persisted parent references
before storing content. The adapter's source type and SEC archive URL grant no
storage or redistribution permission.

## Input metadata

`metadata` is a mapping with the keys below. Unknown keys are rejected. Callers
cannot supply `evidence_id`, `document_family_id`, `provider_record_id`,
`canonical_url`, adapter declarations, source tier, or license fields as
overrides. Metadata text must also be UTF-8-encodable. The registered source
policy supplies source trust and licensing.

The [JSON input schema](../schemas/sec_filing_metadata.schema.json) describes
JSON-compatible metadata. In Python, timestamp fields also accept aware
`datetime` objects; enum fields accept their corresponding enum members; and
`requested_uses` accepts a list or tuple. Plain JSON represents those values as
strings and arrays. Numeric identifiers and `document_version` require Python
integers, excluding booleans and floats, when passed directly.

| Required key | Accepted value and normalization |
| --- | --- |
| `source_id` | Nonblank string identifying the registered source. |
| `source_version_id` | Nonblank string pinning an immutable source-policy version. |
| `cik` | Integer from 1 through 9,999,999,999, or a string of 1–10 ASCII digits representing a positive number. Normalized to ten digits with leading zeros. |
| `accession_number` | String of 18 ASCII digits or the dashed `0000000000-00-000000` shape. Normalized to the dashed shape. |
| `primary_document` | ASCII basename matching `[A-Za-z0-9][A-Za-z0-9._-]*`, with no `..` substring. Paths, percent escapes, query strings, and fragments are rejected. |
| `form` | Exactly `10-K`, `10-Q`, `8-K`, or the corresponding `/A` value. |
| `title` | Nonblank string, retained as supplied. |
| `evidence_status` | `rumor`, `reported`, `corroborated`, `confirmed`, `denied`, or `superseded`; an `EvidenceStatus` member is also accepted in Python. |
| `first_published_at` | Explicit aware timestamp for the first publication of this document. |
| `retrieved_at` | Explicit aware timestamp for retrieval of this observed version. |
| `available_to_model_at` | Explicit aware timestamp for this version's model availability. |
| `requested_uses` | Unique `raw_storage`, `internal_research`, and/or `redistribution` values, including `raw_storage`; `SourceUse` members are also accepted in Python. |

| Optional key | Behavior |
| --- | --- |
| `last_updated_at` | Aware source-update timestamp or `None`; omitted means `None`. |
| `language` | Nonblank string, default `"en"`; `None` is rejected. |
| `metadata_json` | A JSON string encoding an object, default `"{}"`; `None` and non-JSON constants such as `NaN` are rejected. The exact string is preserved inside the generated metadata. |
| `document_version` | Positive Python integer, default `1`; booleans, floats, and `None` are rejected. This is the caller's observation version for this primary document. |
| `root_accession_number` | Family-root accession with the same syntax as `accession_number`; must be supplied with `root_primary_document`. Explicit `None` is rejected. |
| `root_primary_document` | Family-root primary document with the same basename rules; must be supplied with `root_accession_number`. Explicit `None` is rejected. |
| `parent_evidence_id` | Nonblank persisted parent ID, supplied with `lineage_relation`; paired `None` values mean no parent. |
| `lineage_relation` | `update`, `correction`, `denial`, `confirmation`, `supersession`, `refinement`, `translation`, or `syndication`; a `LineageRelation` member is also accepted in Python. Supplied with the parent, or `None`. |
| `filing_date` | Valid calendar date string in `YYYY-MM-DD` form, or `None`; omitted means `None`. It is retained as SEC metadata. |
| `acceptance_datetime` | Aware timestamp or `None`; omitted means `None`. It is retained separately as SEC metadata and cannot follow retrieval. |

Date-time strings must carry an explicit UTC offset, such as
`2026-01-02T12:00:00Z` or `2026-01-02T07:00:00-05:00`. The Python adapter accepts
aware ISO 8601 strings through `datetime.fromisoformat`; the JSON Schema uses
the narrower `date-time` format. Neither a filing date nor a timezone-free SEC
header value supplies an implicit publication, retrieval, or availability time.
In particular, `acceptance_datetime` must arrive with its timezone already
correctly resolved, including any daylight-saving ambiguity. Do not label a raw
SEC acceptance value as UTC without establishing its actual timezone.

The existing envelope checks require publication at or before retrieval,
model availability at or after retrieval, and any update time between
publication and retrieval. Acceptance is checked against retrieval separately;
it does not replace any of those four timestamps. SEC acceptance and public
dissemination can occur at different times, so deriving model availability from
acceptance would lose the required distinction. See the SEC's
[filing-status guidance](https://www.sec.gov/submit-filings/filer-support-resources/how-do-i-guides/determine-status-my-filing).

## Filing identity and lineage

The canonical ten-digit CIK follows the representation described by the
[SEC submissions API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces).
The accession prefix is not required to equal this CIK: the prefix can identify
a filing agent rather than the subject company. See the SEC's
[login CIK explanation](https://www.sec.gov/submit-filings/filer-support-resources/how-do-i-guides/understand-select-set-default-login-cik).
These format checks do not verify that a filing or company exists.

For an unamended form, omitted root keys default to the current accession and
primary document. If supplied, both root values must equal the corresponding
normalized current values. An unamended `document_version = 1` cannot have a
parent. Any `document_version > 1` requires an explicit parent and relation.
The version is a caller-managed positive label. The adapter does not require it
to be one greater than the parent's version or parse the parent ID to establish
numeric succession.

An `/A` form always requires both root keys, a parent, and a lineage relation.
Its root accession must differ from its current accession. The adapter does not
infer claim status, correction, or supersession merely from `/A`; the caller
must state the relationship. A denied claim requires denial lineage, and denial
lineage requires `evidence_status = "denied"`, as in `IngestionEnvelope`.

The root keys determine family identity. The parent identifies the earlier
evidence version being linked and need not be the first version in the family.
Adapter validation does not establish that the parent exists or belongs to the
declared family; the ingestion boundary verifies those persisted references.
The caller asserts the SEC association. The repository checks the persisted
source, family, and chronology; verification of SEC form agreement or the
company named in the document content is outside this boundary.

Let `sourcepart = urllib.parse.quote(source_id, safe="")`, `cik` be the normalized
ten-digit CIK, `acc` the normalized current accession, `doc` the primary document,
and `rootacc`/`rootdoc` the normalized family-root values. The adapter derives:

```text
document_family_id = sec:{sourcepart}:{cik}:{rootacc}:{rootdoc}
evidence_id        = sec:{sourcepart}:{cik}:{acc}:{doc}:v{document_version}
provider_record_id = sec:{cik}:{acc}:{doc}
canonical_url     = https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_without_dashes}/{doc}
```

The archive URL follows the SEC's documented accession-directory layout in
[Accessing EDGAR Data](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data).
It is constructed locally and never contacted by this adapter.

These IDs depend on explicit filing identity and observation version. They do
not depend on the raw-content hash, pinned policy version, or current clock.
Changing the resulting envelope payload while retaining an accepted evidence
ID raises an immutable-record conflict during ingestion.

For a changed second observation of the same primary document, explicitly use
`document_version = 2`, retain the family root, and supply the first evidence ID
with the appropriate lineage relation. A new version number does not relax
deduplication: unchanged family/content with a different retrieval timestamp or
other provenance still conflicts under the current strict ingestion rules.
Exact retries preserve the accepted payload and timestamps.

## Generated envelope metadata

The adapter places SEC-specific fields inside the existing `metadata_json`
string. Its object has this shape:

```text
{
  "sec": {
    "cik": <normalized ten-digit CIK>,
    "accession_number": <normalized current accession>,
    "primary_document": <current basename>,
    "form": <explicit form>,
    "document_version": <positive observation version>,
    "root_accession_number": <normalized root accession>,
    "root_primary_document": <root basename>,
    "filing_date": <supplied date or null>,
    "acceptance_datetime": <UTC ISO timestamp or null>
  },
  "provider_metadata_json": <exact caller metadata_json string>
}
```

The outer object is serialized with sorted keys, compact separators, and Unicode
preserved. Acceptance is serialized in UTC with microsecond precision, such as
`2026-01-02T11:59:00.000000+00:00`. Provider metadata remains an exact nested
string, including its whitespace and key order, so it cannot override the
adapter-generated `sec` object. No new domain fields, persistent columns, or
migration are introduced; the existing ingestion provenance and envelope hash
cover the generated metadata.

## Synthetic example

All identifiers and content below are synthetic. The generated archive URL is
an illustrative locator, not a retrieved filing.

```python
from causal_investment_engine import SECFilingAdapter

adapter = SECFilingAdapter()
metadata = {
    "source_id": "synthetic-sec",
    "source_version_id": "synthetic-sec-policy-v1",
    "cik": 42,
    "accession_number": "0000000001-26-000001",
    "primary_document": "synthetic-10q.htm",
    "form": "10-Q",
    "title": "Synthetic quarterly filing",
    "evidence_status": "reported",
    "first_published_at": "2026-01-02T12:00:00Z",
    "retrieved_at": "2026-01-02T12:01:00Z",
    "available_to_model_at": "2026-01-02T12:02:00Z",
    "requested_uses": ["raw_storage", "internal_research"],
    "filing_date": "2026-01-02",
    "acceptance_datetime": "2026-01-02T11:59:00Z",
    "metadata_json": '{ "fixture": true }',
}
original = adapter.to_envelope(
    "<html><body>Synthetic quarterly disclosure.</body></html>",
    metadata=metadata,
)
assert original.evidence_id == (
    "sec:synthetic-sec:0000000042:0000000001-26-000001:synthetic-10q.htm:v1"
)

amendment_metadata = {
    **metadata,
    "accession_number": "0000000001-26-000002",
    "primary_document": "synthetic-10qa.htm",
    "form": "10-Q/A",
    "title": "Synthetic amended quarterly filing",
    "root_accession_number": metadata["accession_number"],
    "root_primary_document": metadata["primary_document"],
    "parent_evidence_id": original.evidence_id,
    "lineage_relation": "correction",
    "first_published_at": "2026-01-03T12:00:00Z",
    "retrieved_at": "2026-01-03T12:01:00Z",
    "available_to_model_at": "2026-01-03T12:02:00Z",
    "filing_date": "2026-01-03",
    "acceptance_datetime": "2026-01-03T11:59:00Z",
}
amendment = adapter.to_envelope(
    "<html><body>Synthetic corrected quarterly disclosure.</body></html>",
    metadata=amendment_metadata,
)
assert amendment.document_family_id == original.document_family_id
assert amendment.evidence_id != original.evidence_id
```

Constructing these envelopes does not persist them. Register an explicit source
policy and ingest the original before the amendment to establish the parent
reference. The permissions and chronology checks in
[the ingestion boundary](data_model.md#deterministic-ingestion) still apply.
Run `python examples/sec_filing_ingestion.py` for a complete synthetic source
registration, exact retry, and linked-amendment ingestion example.

## Schema and runtime validation

JSON Schema checks the supplied keys, basic types, supported forms and enums,
identifier shapes, required pairs, and amendment/version-dependent parent
requirements. Enable the validator's format checks for calendar dates and
date-time strings. Schema defaults are annotations, not inserted values.

The Python adapter remains authoritative for timestamp ordering, normalized
root/current equality or inequality, non-self parent references, exact Python
integer types, embedded metadata JSON validity, and UTF-8 encodability. JSON
Schema cannot compare these field values after normalization. A schema-valid
input is therefore not sufficient to construct or ingest an envelope. Ingestion
adds the persisted policy, permission, lineage, and conflict checks described
above.
