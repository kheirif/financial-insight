# Offline news provider adapter

`NewsProviderAdapter` converts already-supplied permitted news text and explicit
metadata into an immutable `IngestionEnvelope`. Nonblank UTF-8-encodable Python
text is preserved exactly, including HTML, Unicode, and line endings. The adapter
does not retrieve content, parse claims or attribution, resolve entities,
authenticate a publisher, or infer claim status, timestamps, or independent
corroboration.

The class is exported from `causal_investment_engine` and
`causal_investment_engine.news`:

```python
adapter = NewsProviderAdapter()
envelope = adapter.to_envelope(raw_content, metadata=metadata)
```

Its fixed declarations are `source_type = SourceType.NEWS_PROVIDER`,
`adapter_name = "news-provider"`, and `adapter_version = "1"`. Source registration
and ingestion are separate operations. `IngestionService` checks the pinned
source policy, explicit uses, chronology, and persisted revision references
before storing content. A provider ID, public URL, attribution, or license class
does not grant storage, research, or redistribution permission.

## Input metadata

`metadata` must be a mapping containing only the keys below. Unknown keys are
rejected, including overrides of generated IDs, adapter declarations, source
tier, or licensing. Text values must be UTF-8-encodable. The
[JSON input schema](../schemas/news_provider_metadata.schema.json) describes
JSON-compatible metadata. Python also accepts aware `datetime` objects,
corresponding enum members, and lists or tuples for requested uses.

| Required key | Accepted value |
| --- | --- |
| `source_id` | Nonblank registered source ID, retained exactly. |
| `source_version_id` | Nonblank ID pinning an immutable source-policy version. |
| `provider_id` | Opaque nonblank ID of the distributing provider, supplied by the caller and retained exactly. |
| `publisher_id` | Opaque nonblank publishing-outlet ID, supplied by the caller and retained exactly. It need not equal `provider_id` and does not establish the originating reporter. |
| `story_id` | Opaque nonblank story ID within the provider/publisher namespace, supplied by the caller and retained exactly. |
| `title` | Nonblank string, retained exactly. |
| `evidence_status` | Explicit `rumor`, `reported`, `corroborated`, `confirmed`, `denied`, or `superseded`; Python also accepts `EvidenceStatus` members. The adapter never derives or upgrades status. |
| `first_published_at` | Explicit aware timestamp for first publication of this story. |
| `retrieved_at` | Explicit aware timestamp for retrieval of this observed version. |
| `available_to_model_at` | Explicit aware timestamp for this version's model availability. |
| `requested_uses` | Unique `raw_storage`, `internal_research`, and/or `redistribution` values, including `raw_storage`; Python also accepts `SourceUse` members. |

| Optional key | Behavior |
| --- | --- |
| `canonical_url` | Absolute HTTP(S) URL with a nonempty parsed hostname, valid port if present, and no credentials, literal whitespace, or C0/C1 controls. Retained exactly; omitted or `None` means no URL. |
| `document_version` | Positive Python integer, default `1`; booleans, floats, and `None` are rejected. A caller-managed observation label. |
| `root_story_id` | Opaque nonblank family-root story ID. Defaults to current `story_id`; explicit `None` is rejected. |
| `parent_evidence_id` | Nonblank persisted canonical parent ID, supplied with `lineage_relation`; omitted or paired `None` values mean no parent. |
| `lineage_relation` | Explicit `update`, `correction`, `denial`, `confirmation`, `supersession`, `refinement`, `translation`, or `syndication`; Python also accepts `LineageRelation` members. Supplied with the parent, or `None`. |
| `last_updated_at` | Aware source-update timestamp or `None`; omitted means `None`. |
| `language` | Nonblank string, default `"en"`; `None` is rejected. |
| `metadata_json` | JSON string encoding an object, default `"{}"`; `None`, arrays, and non-JSON constants such as `NaN` are rejected. The exact string is retained in generated metadata. |

Source, provider, publisher, and story identities are case-sensitive opaque
strings. They are never trimmed, case-folded, Unicode-normalized, or inferred
from URLs, titles, or content. The caller must establish stable identities. A
provider delivering several publishers can retain the publisher namespace even
when different outlets reuse a story identifier. If the provider is also the
publishing outlet, the caller may supply the same ID for both roles.

The generated provider locator permits ingestion of supplied news without a
public URL. A supplied URL is only a locator declaration: validation does not
verify its existence, ownership, registered domain, or licensing. URL spelling,
case, escaping, query strings, and fragments are retained and participate in
immutable envelope provenance. No URL is contacted.

Timestamp strings require an explicit UTC offset, such as
`2026-01-02T12:00:00Z` or `2026-01-02T07:00:00-05:00`. Python accepts aware ISO
8601 strings through `datetime.fromisoformat`; JSON Schema uses the narrower
`date-time` format. Times normalize to UTC before comparison. Publication must
be at or before retrieval; model availability must be at or after retrieval.
An update time, when supplied, must fall between publication and retrieval.
Dates in content, attribution, provider metadata, or identifiers never supply
an implicit timestamp. A later correction retaining the original publication
time still becomes visible only at its own model-availability time.

## Story identity and explicit lineage

An initial story has `document_version = 1`, uses its own story ID as the family
root, and cannot have a parent. A revised observation of the same story uses
`document_version > 1` with an explicit parent and relation. A separate
correcting, denying, confirming, or superseding story can use a new `story_id`
and version `1`, but must explicitly supply the earlier `root_story_id`, parent
evidence ID, and relation. A different root always requires a parent and
relation. The root belongs to the same source/provider/publisher namespace.

Version labels need not increase by one. The adapter does not parse a parent
ID, detect correction text, choose a parent, or infer relationships. A denied
status requires denial lineage, and denial lineage requires denied status,
under the existing envelope contract. Other statuses and relationships remain
explicit caller declarations.

Let each `part` below be `urllib.parse.quote(value, safe="")` for the corresponding
source, provider, publisher, story, and root identifiers. The adapter derives:

```text
document_family_id = news:{sourcepart}:{providerpart}:{publisherpart}:{rootpart}
evidence_id        = news:{sourcepart}:{providerpart}:{publisherpart}:{storypart}:v{document_version}
provider_record_id = news:{providerpart}:{publisherpart}:{storypart}
```

Escaping each component separately keeps delimiters inside opaque identifiers
distinct. IDs do not depend on content, URL, policy version, title, or current
clock. The exact provider, publisher, and story identifiers remain available in
generated metadata in addition to the namespaced locator.

The parent may be any earlier canonical ingested evidence in the same source
and family, subject to existing chronology checks; it need not be the root.
The ingestion boundary establishes that source, policy, and parent references
exist and agree. Different source, provider, publisher, or root namespaces
cannot share revision lineage through this adapter. Use cross-source article
relationships for recorded article dependence and event lineage for subsequent
claim interpretations; neither is created by the news adapter.

An exact retry retains all original submitted content, metadata, and timestamps
and returns the accepted evidence ID without new writes. Changed payloads under
an accepted ID conflict. New version labels do not bypass strict deduplication:
unchanged content within one document family with changed timestamps, status,
version metadata, or other provenance also conflicts. A genuine content
revision creates a new immutable evidence record linked to its parent.

## Provider provenance and article dependence

The existing envelope's `metadata_json` contains:

```text
{
  "news_provider": {
    "provider_id": <exact provider ID>,
    "publisher_id": <exact publisher ID>,
    "story_id": <exact current story ID>,
    "root_story_id": <exact family-root story ID>,
    "document_version": <positive observation version>
  },
  "provider_metadata_json": <exact supplied metadata_json string>
}
```

The outer object uses sorted keys, compact separators, and preserved Unicode.
Provider metadata remains an exact nested string, including whitespace and key
order, and cannot override generated fields. It can retain supplied bylines,
attribution text, original provider identifiers, syndication declarations,
license notices, or other provider provenance without interpreting those values.

Provider/publisher IDs and attribution are declarations, not authenticated
ownership or origin. The existing ingestion service does not match `provider_id`
against the policy's descriptive `provider` field or cross-check the adapter
category against the policy's `source_type`. Callers must choose matching
source policies and adapter categories and retain their identity provenance.

Ingestion preserves the pinned policy, adapter/version, explicit uses, and full
envelope hash. Licensing references, allowed uses, and redistribution constraints
remain in immutable source-policy records. A permission-like string inside
provider metadata cannot override those permissions. Neither exact copying nor
attribution transfers a source's license to another story. Accepted ingestion
permissions do not authorize a later distribution or replace future use-time
access checks.

Repeated, attributed, and syndicated stories receive no automatic status
promotion, confidence boost, or independent-evidence count. Separate namespaces
retain separate evidence records even when their raw content matches. Ingestion
alone creates no `ArticleRelationship`, and an isolated article-family component
does not prove independent reporting.

To record a supplied syndication declaration, first ingest both stories and
then append an explicit `ArticleRelationship` with
`ArticleRelationType.DECLARED_SYNDICATION`, canonical persisted endpoints, a
persisted `basis_evidence_id`, method/version, and explicit observation and
model-availability times. Use `AppendResult.record_id` as the canonical ID,
including for duplicate ingestion inputs. The declaration evidence may be an
endpoint or a separate record. All references must be visible by observation.
The repository validates references and chronology; it does not authenticate
the assertion. Exact copies may instead be explicitly passed to
`ArticleFamilyService`. Neither operation is performed by this adapter. See the
[article-family contract](article_families.md) for dependence, retractions, and
point-in-time projections.

## Synthetic example

All content and identities below are synthetic:

```python
from causal_investment_engine import NewsProviderAdapter

adapter = NewsProviderAdapter()
metadata = {
    "source_id": "synthetic-news",
    "source_version_id": "synthetic-news-policy-v1",
    "provider_id": "synthetic-provider",
    "publisher_id": "synthetic-outlet",
    "story_id": "capacity-report",
    "title": "Synthetic capacity report",
    "evidence_status": "reported",
    "first_published_at": "2026-01-02T12:00:00Z",
    "retrieved_at": "2026-01-02T12:01:00Z",
    "available_to_model_at": "2026-01-02T12:02:00Z",
    "requested_uses": ["raw_storage", "internal_research"],
    "metadata_json": '{ "fixture": true, "byline": "Synthetic reporter" }',
}
original = adapter.to_envelope("Synthetic outlet reports capacity expansion.", metadata=metadata)
correction = adapter.to_envelope(
    "Synthetic outlet corrects the reported capacity figure.",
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
assert original.canonical_url is None
assert correction.document_family_id == original.document_family_id
assert correction.first_published_at == original.first_published_at
```

Constructing envelopes does not persist evidence. Register an immutable source
policy explicitly allowing every requested use, then ingest the original before
the correction. All supplied content must be permitted under the pinned policy;
the adapter neither obtains a license nor infers one from public accessibility.

Run `python examples/system_walkthrough.py` for the synthetic integration replay
through the offline adapters, immutable revisions, explicit article dependence,
and horizon-specific analytical records. Its analytical values are manual test
fixtures, not a validated forecasting model.

## Schema, persistence, and scope

JSON Schema rejects unknown keys and checks basic types, enum values, optional
URL shape, explicit uses, parent/relation pairing, version-dependent parent
requirements, and denial status/lineage agreement. Version `1` with a parent
requires an explicit root key. Defaults are annotations, not inserted values.
Enable format validation for timestamp strings.

Python additionally checks root/current equality, parsed URL hostname and port,
timestamp ordering, non-self parents, exact integer types, UTF-8 text, and the
embedded JSON object. JSON Schema cannot compare root/current fields, inspect
persisted references, or establish permission. The existing ingestion boundary
supplies transactional persistence, permission, lineage, and conflict checks.

This adapter adds a Python API, package export, and metadata input schema.
Generated metadata uses the existing envelope field. No persistent columns,
domain-contract fields, existing schemas, or applied migrations change. No
external provider calls, credentials, LLM extraction, brokerage execution, or
predictive-performance claim is introduced.
