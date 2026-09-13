# Immutable research reviews and adjudication

`ResearchReview` records an explicit accept, reject, or abstain decision about a
persisted claim, claim mention, or causal hypothesis. `ReviewService` validates
and appends supplied decisions atomically. A review never changes its target's
claim status, identity mapping, or causal validity.

The public exports are `ResearchReview`, `ReviewTargetType`, `ReviewDecision`,
`ReviewRole`, and `ReviewService`. Migration 7 adds review persistence alongside
the deterministic extraction-run ledger. Existing audit contracts and rows are
unchanged.

## Assumptions and limits

- Reviewer identities, rationale, decisions, method/model/prompt versions,
  ontology, and snapshot provenance are supplied declarations.
- Every target and supporting reference is already persisted or appears earlier
  in the same supported atomic submission. Its knowledge must be available by
  the review cutoff.
- Distinct reviewer IDs do not authenticate people, establish independence, or
  make model agreement independent evidence. No reviewer credential handling or
  communication channel is added.
- An accepted causal hypothesis remains a hypothesis. Reviews do not perform
  causal identification, validate financial forecasts, or estimate performance.
- The replay uses synthetic manual labels only. There are no external model or
  provider calls, brokerage adapters, or live execution paths.

## Review contract

`ResearchReview` is a frozen dataclass:

| Field | Meaning |
| --- | --- |
| `review_id` | Immutable identity of this complete review record. |
| `target_type` | `ReviewTargetType.CLAIM`, `.MENTION`, or `.CAUSAL_EDGE`. |
| `target_id` | Exact persisted target ID within that target type. |
| `decision` | `ReviewDecision.ACCEPT`, `.REJECT`, or `.ABSTAIN`. |
| `reviewer_id` | Declared reviewer identity; not authenticated by the ledger. |
| `role` | `ReviewRole.REVIEW` or `.ADJUDICATION`. |
| `rationale` | Explicit explanation, including for an abstention. |
| `evidence_ids` | Nonempty tuple of unique canonical persisted basis evidence IDs. |
| `information_cutoff` | Latest knowledge permitted for this decision. |
| `generated_at` | Declared review-generation time. |
| `available_to_model_at` | Earliest model-use time for this review; controls historical visibility. |
| `method_version` | Explicit version of the review procedure. |
| `model_version`, `prompt_version` | Declared versions, or explicit no-model/no-prompt markers for manual review. |
| `ontology_version`, `data_snapshot_id` | Declared review context provenance. |
| `basis_review_ids` | Optional tuple of adjudication basis IDs; defaults to empty. |
| `supersedes_review_id` | Optional previous current review under the same scope; defaults to `None`. |

All text is nonblank, UTF-8-encodable, and preserved exactly. Identifier tuples
require unique strings and are sorted lexically. Python constructors require
enum members and immutable tuples. All three timestamps require timezones,
normalize to UTC, and satisfy
`information_cutoff <= generated_at <= available_to_model_at`.
Source publication, update, retrieval, and availability remain separate evidence
fields; review timestamps do not replace them.

Self-supersession and including the current review ID among its own basis IDs
are rejected. Empty rationale and missing provenance are invalid even when the
decision is abstain. Absence of any visible review can be displayed as pending;
`pending` is not a stored `ReviewDecision` value.

## Targets, evidence, and adjudication

The repository verifies the exact target under the supplied type. Claims and
mentions use their own `available_to_model_at` timestamps. Existing causal edges
have no separate model-availability field, so their review-target visibility uses
`generated_at`. A target unavailable by the review's `information_cutoff` is
rejected regardless of when its source was first published.

Every basis evidence ID must be canonical, persisted, and model-visible by the
cutoff. Evidence contract reconstruction also checks the stored content hash.
An ingestion alias cannot substitute for the canonical ID returned by ingestion.
Review rationale is not parsed or checked for semantic entailment.

An ordinary `REVIEW` must have no `basis_review_ids`. An `ADJUDICATION` requires
at least two distinct basis review IDs, all targeting the same exact
`(target_type, target_id)`, visible by the cutoff, and collectively representing
at least two distinct declared reviewer IDs. Two revisions by the same reviewer
do not meet that reviewer-count requirement. Supporting evidence is still
required for the adjudication itself.

The adjudication result is explicitly supplied. The service does not vote,
weight source confidence, calculate agreement, select a winning decision, or
require that the result match a majority. A documented abstention remains a
valid decision. Basis references can include previously superseded review
versions: they pin precisely what the adjudication used. Later revisions of a
basis review never rewrite an existing adjudication.

Provenance strings do not authenticate a model, prompt, ontology, or snapshot,
nor do they prove the absence of unreferenced future knowledge in supplied prose.

## Scope, revisions, and active history

A review scope is `(target_type, target_id, reviewer_id, role)`. Each scope has
one root and one linear revision chain. A new version must supersede its current
unsuperseded parent, preserve all four scope values, and have a cutoff at or
after the parent's model availability. Another root, self-reference, or fork is
rejected. A new target version or different reviewer/role starts a separate scope.

Revisions may change decisions, rationale, evidence, and provenance. Earlier
records remain immutable and individually readable. An ordinary reviewer may
later reject a claim they previously accepted without erasing that acceptance.

`active_only=True` selects one visible tail per review scope. A revision takes
effect only from its own `available_to_model_at`; future revisions cannot hide
earlier decisions in an earlier query. Active status is a review-history
projection, not approval to use or publish a target. Several conflicting reviews
and an adjudication can all be active because their scopes differ. There is no
automatic final target decision.

## Submission and queries

```python
service = ReviewService(repository)
results = service.submit((first_review, second_review, adjudication))
visible = repository.list_reviews(
    target_type=ReviewTargetType.CLAIM,
    target_id=claim_id,
    as_of=information_cutoff,
    active_only=True,
)
```

Construct the typed records with explicit timestamps and references first.
Submission requires a nonempty tuple with unique review IDs. A newly submitted
parent or adjudication basis review must precede its dependent review. Target
claims, mentions, edges, and evidence must already be persisted.

The complete batch is transactional. If a later review has an invalid or future
reference, earlier new reviews in that batch roll back and the prior active
tails remain intact. Exact retries return `inserted=False`, including after
later supersessions. Reusing an ID with changed rationale, provenance, references,
or other canonical content fails loudly.

| API | Behavior |
| --- | --- |
| `append_review(record)` | Validate and append one root or current-version revision. |
| `append_reviews(records)` | Append a nonempty typed tuple atomically, with unique IDs and dependencies first. |
| `get_review(review_id, as_of=...)` | Read a specific visible audit record, including a superseded one. |
| `list_reviews(target_type=None, target_id=None, as_of=None, active_only=False)` | Read visible history or active tails with optional target filters. |

Query filters are keyword-only. `target_id` requires `target_type`, so identifiers
from different target namespaces cannot be mixed. A type-only filter reads all
reviews of that target type. Lists sort by availability, generation time, then
review ID; lineage determines active tails even when timestamps tie.
`as_of` is timezone-aware and inclusive on review availability. Omitting it
returns all stored knowledge. Unknown IDs return `None` or empty tuples; invalid
identifiers, naive timestamps, non-enum target types, and nonboolean
`active_only` values fail even for missing records.

Missing/cross-target references, cross-scope parents, and insufficient distinct
adjudication reviewers raise `ReferentialIntegrityError`. Future targets,
evidence, basis reviews, or parents raise `PointInTimeIntegrityError`. Conflicting
IDs, multiple roots, or forks raise `ImmutableRecordConflict`. Local contract
or input-shape errors raise `ValueError`.

There is no review JSON parser in this ticket. The
[research review schema](../schemas/research_review.schema.json) describes the
serialized typed contract. Clients explicitly construct enums, tuples, and aware
datetimes. External validators should enable `date-time` format checks; Python
and repository validation remain authoritative for UTF-8, chronology, identity
and reference constraints. Schema defaults are annotations, not inserted values.

## Migration and audit boundary

Migration 7 adds `research_reviews` and `extraction_runs`, with canonical record
hashes, insertion timestamps, query indexes, and mutation/replacement guards.
Review root/successor uniqueness, same-scope parents, and relational time/reference
constraints protect the append-only review ledger. Migrations 1–6, existing
records, and prior hashes remain unchanged; no review or run is backfilled.

The extraction-run table separately seals a deterministic run's source, rules
evidence and content hash, ordered output claim IDs, abstention spans/reasons,
and shared knowledge/provenance context. Its
[serialized contract](../schemas/extraction_run.schema.json) requires at least
one output claim or abstention. Run and generated claims are persisted atomically;
there is no automatic review acceptance of generated claims. [Synthetic baseline
evaluation](extraction_baseline.md) is software validation, not a real-data extraction or investment
performance release gate.

Writes use the repository's writer transaction and nested savepoints. Ordinary
failures roll back their operation without committing a caller-owned transaction;
SQLite lock-upgrade failures may require caller retry. Reads reconstruct frozen
contracts and verify stored hashes. Exact citations and references nested in
JSON arrays are checked by the Python append API. Direct SQL insertion is
unsupported and does not perform the full application validation.

Neither review nor extraction records grant new licensing permissions. Source
policy and ingestion provenance remain intact, and no brokerage path is added.

## Synthetic review replay

```bash
python examples/research_reviews.py
python -O examples/research_reviews.py
```

Both runs produce identical checked JSON. A synthetic claim begins without a
review, receives explicit accept and reject decisions from two declared reviewers,
and receives a third reviewer's adjudicated abstention citing those exact reviews.
A later reviewer revision changes the active tail only from its own availability.
The replay checks unchanged target status, historical basis pins, atomic
future-evidence rejection, retries, and database reopen. It measures neither
reviewer agreement nor real-data extraction quality.
