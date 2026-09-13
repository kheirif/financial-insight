# Entity registry and explicit claim mentions

The entity layer stores versioned identity declarations and explicit decisions
about exact mentions in persisted claims. `EntityResolutionService.candidates`
finds exact declared-name matches at a historical cutoff; a caller separately
submits an unresolved, ambiguous, or resolved decision with evidence.

The public exports are `EntityType`, `EntityDefinition`, `MentionStatus`,
`ClaimMention`, and `EntityResolutionService`. Migration 6 adds entity and mention
tables. Existing claim, evidence, event, causal-edge, scenario, and forecast
contracts are unchanged.

## Assumptions and scope

- Entity identities, types, names, aliases, ontology versions, observation times,
  and eligibility are supplied declarations backed by persisted evidence.
- A name or ticker may refer to multiple entities. Matching one declared alias
  does not authenticate an identity, establish a security-to-issuer mapping,
  or justify automatically selecting a candidate.
- A `resolved` mention records an explicit decision. Citation and reference
  validation do not prove that the evidence semantically supports that decision.
- All examples are hand-authored synthetic fixtures. No external provider,
  model, fuzzy matching, ticker lookup, brokerage adapter, live execution, or
  investment-performance measurement is added.

## Entity declarations

`EntityDefinition` is a frozen dataclass:

| Field | Meaning |
| --- | --- |
| `entity_id` | Stable, explicit identity independent of the current name or alias. |
| `entity_version_id` | Immutable identity of this complete declaration. |
| `entity_type` | `EntityType`: `issuer`, `security`, `private_company`, `government`, `product`, `technology`, `policy`, `geography`, or `financial_driver`. |
| `canonical_name` | Supplied display name. It is not an authenticated identifier. |
| `aliases` | Immutable tuple of unique alternate names; may be empty or shared by other entities. |
| `ontology_version` | Explicit ontology provenance; no external ontology is loaded. |
| `evidence_ids` | Nonempty tuple of unique canonical persisted supporting evidence IDs. |
| `observed_at` | Declared observation time for this registry assertion. |
| `available_to_model_at` | Earliest model-use time for this version. |
| `enabled` | Explicit boolean eligibility for candidate discovery and references to this version. |
| `supersedes_entity_version_id` | Optional prior current version; `None` for the single root. |

Text is nonblank, UTF-8-encodable, and preserved exactly. Aliases and evidence IDs
must arrive as tuples with unique values; Python sorts them lexically for
deterministic serialization. It does not trim whitespace or change case.
`enabled` requires a boolean, and the type requires an `EntityType` member.
Datetimes require timezones and normalize to UTC before validating
`observed_at <= available_to_model_at`.

Insertion verifies that each evidence ID is canonical, persisted, and
model-visible by `observed_at`, including the source record's content hash.
Publication time alone never makes evidence eligible. Entity observation and
availability do not replace any of the source's four timestamps.

Each entity has one linear version chain. A revision must reference the current
unsuperseded parent, retain its `entity_id` and `entity_type`, and have observation
and availability times no earlier than the parent's corresponding times.
Equal times are permitted; explicit lineage determines the order. Names,
aliases, ontology, evidence, and enabled state can change in a new record.
Self-supersession, another root, and branching are rejected.

A rename never edits historical names. Disabling an entity appends a disabled
version; it does not delete the identity or hide an earlier version from a
historical lookup. Names and aliases are never inferred from the prior version:
explicitly retain an old alias if it should remain eligible for current matching.

## Claim-mention decisions

`ClaimMention` is a frozen dataclass:

| Field | Meaning |
| --- | --- |
| `mention_id` | Immutable identity of this exact decision. |
| `claim_id` | Canonical persisted claim containing the cited mention. |
| `span` | One `EvidenceSpan` within a cited span of that claim. |
| `status` | `MentionStatus.UNRESOLVED`, `.AMBIGUOUS`, or `.RESOLVED`. |
| `entity_version_ids` | Explicit pinned candidate versions: zero, at least two, or exactly one respectively. |
| `basis_evidence_ids` | Nonempty tuple of unique canonical supporting evidence IDs, including for unresolved decisions. |
| `information_cutoff` | Latest knowledge permitted for this decision. |
| `generated_at` | Declared decision-generation time. |
| `available_to_model_at` | Earliest model-use time for the decision. |
| `method`, `method_version` | Declared decision procedure and version, including a manual-label procedure. |
| `ontology_version` | Resolution ontology shared by every referenced entity version. |
| `data_snapshot_id` | Explicit resolution input snapshot provenance. |
| `supersedes_mention_id` | Optional previous current decision for this exact scope. |

Identifier tuples require unique nonblank UTF-8 text and are sorted lexically.
Candidate IDs must additionally refer to distinct entity identities: two versions
of one entity cannot create an ambiguous decision. All three datetimes are aware,
normalize to UTC, and satisfy
`information_cutoff <= generated_at <= available_to_model_at`.

The mention uses the same exact zero-based Unicode codepoint offsets as
[structured claim citations](structured_claims.md). The span must be wholly
contained within one cited span of the referenced claim, with the same canonical
evidence ID, and its quote must equal the exact persisted raw-text slice. A quote
elsewhere in the document or spanning two separated claim citations is invalid.
Offsets do not address the claim's statement string or a normalized document.

By `information_cutoff`, the following must all be model-visible:

- the referenced claim;
- the exact source evidence and every supporting basis record;
- every pinned entity version;
- any superseded parent mention.

Each candidate version must be enabled in that exact declaration and match the
mention's ontology version. The claim's extraction ontology may differ from the
resolution ontology; both remain persisted. Basis records may overlap the
claim's source evidence. The boundary checks their presence and availability,
not semantic support for the supplied identity.

An older enabled entity version may be pinned even after a newer version exists,
including after a later rename or disable. This preserves an explicit audited
decision; references are not silently retargeted. Candidate discovery uses the
latest visible version, as described below. Name equality is not a requirement
for a supplied decision: contextual resolution remains the caller's declaration,
with explicit basis evidence and provenance.

### Decision history and active state

A mention scope is `(claim_id, evidence_id, start, end)`. Only one root is
permitted for that exact scope. Revisions must reference the current unsuperseded
decision and preserve its claim and complete `EvidenceSpan`. The parent must be
visible by the new decision's cutoff. There is no branching in mention history.

Unresolved, ambiguous, resolved, and any later revised decisions remain separate
rows. All three statuses can appear as a root or revision when candidate counts
agree. The boundary does not force a progression to resolved, and later evidence
may support a new unresolved or ambiguous decision.

`active_only=True` selects the visible tail of each scope, considering only
supersessions available by the requested cutoff. A future resolution cannot hide
an earlier ambiguous decision in an earlier replay. Here, active means current
in the mention's own history; it does not revalidate the latest entity registry
state or certify identity. An entity disable does not automatically supersede a
mention. A revised claim has a different mention scope and requires its own
explicit decision records.

## Candidate discovery and submission

```python
service = EntityResolutionService(repository)
candidates = service.candidates(
    "ACME", as_of=information_cutoff, ontology_version="synthetic-entity-ontology-v1"
)
```

The service first selects one latest visible version per entity. It then retains
enabled versions under the requested ontology whose canonical name or declared
alias exactly equals the supplied text. Matching is case-sensitive and preserves
whitespace and Unicode. There is no fuzzy matching, normalization, scoring,
confidence estimate, ticker inference, or implicit alias expansion.

A disabled latest version, removed alias, or new ontology version never causes
fallback to an older permissive declaration. An earlier `as_of` still returns
the versions that were visible then. Zero, one, or several candidates are lookup
results only; the service never creates a mention or selects its status.

`service.submit(records)` accepts a nonempty tuple of `ClaimMention` records with
unique mention IDs, returning `AppendResult` values in submission order. Newly
submitted parents must precede their children. The whole batch is transactional;
a later invalid citation or future reference rolls back earlier new decisions
and leaves the prior active tail intact.

There is no JSON ingestion API in this ticket. These schemas describe serialized
typed contracts:

- [Entity definition](../schemas/entity_definition.schema.json)
- [Claim mention](../schemas/claim_mention.schema.json)

Clients explicitly construct enum members, tuples, aware datetimes, and
`EvidenceSpan` objects before calling the Python API. An external JSON Schema
validator should enable `date-time` format checks and resolve the local span
schema. Python and repository checks remain authoritative for exact integer
offsets, UTF-8 encodability, chronology, persisted references, entity identity
uniqueness, and span containment. Schema validation alone is not authorization
to persist a record.

## Repository API

| Method | Behavior |
| --- | --- |
| `append_entity_definition(record)` | Append one validated root or current-version revision. |
| `get_entity_version(entity_version_id, as_of=...)` | Read a specific model-visible version, including a superseded version. |
| `get_entity(entity_id, as_of=...)` | Read the latest visible version, including a disabled one. |
| `list_entity_versions(entity_id=None, as_of=None)` | Read full visible history, grouping entities by ID and following each chain from root to tail. |
| `list_entities(as_of=None)` | Read one latest visible version per identity, sorted by entity ID; include disabled versions. |
| `append_claim_mention(record)` | Validate and append one explicit decision. |
| `append_claim_mentions(records)` | Append a nonempty tuple atomically; require unique IDs and parents before children. |
| `get_claim_mention(mention_id, as_of=...)` | Read a specific visible audit decision, including a superseded decision. |
| `list_claim_mentions(claim_id=None, as_of=None, active_only=False)` | Read history or visible active tails, optionally restricted to one claim. |

Every `as_of` is inclusive on model availability and requires an aware datetime.
Omitting it reads all stored knowledge. Mention lists sort by availability,
generation time, then mention ID; active-tail selection uses lineage even when
timestamps tie. Invalid identifiers, naive timestamps, and nonboolean
`active_only` values fail even for missing records. Unknown identifiers return
`None` or an empty tuple.

Exact retries return `inserted=False`, including after later supersessions.
Reusing an ID with changed canonical content, creating another root, or forking
an existing chain raises `ImmutableRecordConflict`. Missing/alias references,
invalid containment or quote, cross-scope parents, disabled candidates, duplicate
entity identities, and ontology mismatches raise `ReferentialIntegrityError`.
Future evidence, claims, candidate versions, or parents, and reversed entity
knowledge times raise `PointInTimeIntegrityError`. Local contract failures raise
`ValueError`.

## Migration, audit boundary, and replay

Migration 6 adds `entity_definitions` and `claim_mentions`, their indexes,
immutable hashes, audit insertion timestamps, root and linear-supersession
guards, parent reference/time checks, and update/delete/replacement protection.
Ordered identifier arrays use existing JSON serialization. Migrations 1–5,
existing audit rows, and prior hashes are unchanged. No entities or mention
decisions are backfilled from names, tickers, events, or claims.

Writes use the repository's writer transaction and nested savepoints. Ordinary
failure rolls back the operation without committing a caller-owned transaction;
SQLite lock-upgrade failures may still require caller retry. Reads reconstruct
the immutable contract and verify its stored canonical hash. SQL guards enforce
the supported relational audit constraints. Exact citation checks and references
inside JSON arrays are validated by the Python append API; raw SQL insertion is
unsupported and does not run those checks.

The layer does not grant new licensing permissions, authenticate ontology or
snapshot manifests, or validate the semantic quality of a decision. Existing
source policy and ingestion provenance remain intact.

Run the synthetic replay:

```bash
python examples/entity_resolution.py
python -O examples/entity_resolution.py
```

Both runs produce identical checked JSON. Two synthetic issuers share `ACME`;
one mention remains explicitly unresolved, then ambiguous, then resolved with
persisted clarification evidence. Later entity rename and disable records change
current candidates while earlier names and pinned mention versions remain
auditable. The example also checks delayed mention visibility, atomic future-basis
rejection, retries, and persistence after reopening SQLite. These fixtures are
acceptance checks, not measured entity-resolution accuracy or investment results.
