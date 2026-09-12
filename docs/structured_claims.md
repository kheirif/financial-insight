# Structured claims and supplied extraction results

`ClaimExtractionService` accepts already-supplied structured claim results,
validates their exact citations and point-in-time references, and persists them
as immutable audit records. It does not run a model, extract claims from text,
or determine whether a statement is true. All examples use hand-authored,
synthetic labels.

The public exports are `EvidenceSpan`, `StructuredClaim`, and
`ClaimExtractionService`. Migration 5 adds claim persistence; existing evidence,
event, article-family, causal-edge, scenario, and forecast contracts are unchanged.

## Assumptions and scope

- Source content is already persisted under a canonical evidence ID. Normal
  source ingestion should use the existing licensed ingestion boundary.
- The caller supplies stable claim and family IDs, claim type, statement, status,
  exact citations, timestamps, and extraction provenance.
- A quote matching persisted content proves its location. It does not prove
  semantic support for the statement, establish independent corroboration,
  resolve an entity, or validate a causal hypothesis.
- Claim families and revisions are explicit declarations. No text matching,
  clustering, source-tier rule, article relationship, or model agreement creates
  or upgrades claim status automatically.
- There are no external model/provider calls, credentials, brokerage adapters,
  live orders, or investment-performance estimates.

## Evidence spans

`EvidenceSpan(evidence_id, start, end, quote)` is a frozen dataclass. Its offsets
are zero-based Unicode codepoint positions into the exact persisted
`EvidenceRecord.raw_content`, using the half-open interval `[start, end)`.
For Python text this is exactly `raw_content[start:end]`.

Offsets are neither UTF-8 byte positions nor JavaScript UTF-16 code units. Do not
normalize whitespace, Unicode, line endings, or markup before assigning them.
For example, with `raw_content = "🧪 A synthetic claim."`, the quoted `"A"`
occupies `[2, 3)`: the emoji counts as one Python codepoint. A decomposed Unicode
character can occupy more than one position; grapheme clusters are not the unit.

Construction requires:

- nonblank, UTF-8-encodable `evidence_id` and `quote` strings;
- actual integer offsets, excluding booleans and floats;
- `0 <= start < end` and `len(quote) == end - start`.

Repository insertion additionally requires the canonical evidence record to
exist, validates its content hash through the evidence contract, checks model
availability by the claim's `information_cutoff`, and verifies that `end` is in
bounds and the exact slice equals `quote`. An ingestion alias is not a canonical
evidence reference; use the `record_id` returned by successful ingestion.

A claim contains a nonempty tuple of distinct spans. Different spans from the
same evidence record are allowed; overlapping spans are not rejected merely for
overlapping. Span order is preserved. The read-only `evidence_ids` property derives
unique IDs in first-citation order, avoiding an independently supplied list that
could disagree with the actual citations. `evidence_ids` is not an input field.

## Claim contract

`StructuredClaim` is a frozen dataclass with these required fields:

| Field | Meaning |
| --- | --- |
| `claim_id` | Immutable identity for this exact claim record. |
| `claim_family_id` | Explicit family identity shared by one root and its linked revisions or branches. |
| `claim_type` | Caller-supplied claim label under the declared ontology version. No ontology lookup occurs. |
| `statement` | Supplied interpretation; it need not be identical to a quote. Semantic entailment is not validated. |
| `status` | An `EvidenceStatus` member: `rumor`, `reported`, `corroborated`, `confirmed`, `denied`, or `superseded`. |
| `spans` | Nonempty immutable tuple of distinct `EvidenceSpan` records. |
| `information_cutoff` | Latest source and parent-claim knowledge permitted in the extraction result. |
| `generated_at` | Declared time the extraction result was produced. |
| `available_to_model_at` | Declared earliest model-use time for the claim; controls historical visibility. |
| `extractor_version` | Version of the supplied extraction procedure, including a manual-label procedure. |
| `model_version` | Declared model version, or an explicit no-model marker for manual labels. |
| `prompt_version` | Declared prompt version, or an explicit no-prompt marker. |
| `ontology_version` | Declared claim ontology version. |
| `data_snapshot_id` | Declared input snapshot identity. |

Text fields must be nonblank UTF-8-encodable strings; they are retained exactly.
Python constructors require enum members rather than arbitrary strings.
All three datetimes must be timezone-aware and are normalized to UTC before
checking `information_cutoff <= generated_at <= available_to_model_at`.
The source record retains its separate publication, update, retrieval, and
availability timestamps. None is inferred from claim-generation time.

Provenance values are immutable declarations. The boundary does not authenticate
a model, prompt, ontology, or snapshot manifest, inspect model pretraining, or
prove that no unreferenced future knowledge influenced supplied prose.

### Lineage

The optional `parent_claim_id` and `lineage_relation` default to `None` and must
be provided together. Self-parent references are rejected. Allowed relations are
`update`, `correction`, `denial`, `confirmation`, `supersession`, and `refinement`.
Evidence-level `translation` and `syndication` are not claim-lineage relations.

- A family has exactly one root. Adding another root to the same family fails.
- A revision or branch references an existing claim in the same family, visible
  by the child's `information_cutoff`. A parent earlier in the same atomic
  submission counts as existing once its insertion succeeds.
- Multiple children may reference one parent. The boundary preserves explicit
  branches and does not choose a winning interpretation.
- `denied` status and `denial` lineage must occur together, so a denied record
  requires a parent. A `confirmation` relation requires `confirmed` status;
  a `supersession` relation requires `superseded` status. The latter two rules
  do not forbid a supplied root with those statuses.

Later corrections, denials, confirmations, or supersessions never mutate or hide
earlier records. There is no automatic latest-status projection, and a list's
last item is not an adjudicated truth. Claim lineage is separate from evidence
and event lineage; submitting a claim does not create or revise an event.

## Deterministic submission boundary

`ClaimExtractionService(repository).submit(records)` accepts a nonempty tuple of
`StructuredClaim` values with unique claim IDs. It returns a tuple of
`AppendResult` values in submission order. New records return `inserted=True`;
exact retries return `inserted=False`. Changing any field, including provenance,
under an existing claim ID raises `ImmutableRecordConflict`.

`submit_json(payload_json)` accepts a UTF-8-encodable JSON string with exactly
two top-level fields:

```json
{
  "schema_version": "1",
  "claims": [
    {
      "claim_id": "claim-report",
      "claim_family_id": "synthetic-chipco:packaging-qualification",
      "claim_type": "capacity_qualification",
      "statement": "Synthetic issuer reports customer qualification of a 100-unit packaging line.",
      "status": "reported",
      "spans": [
        {
          "evidence_id": "ir:synthetic-claim-ir:synthetic-chipco:report:v1",
          "start": 22,
          "end": 99,
          "quote": "Synthetic issuer reports customer qualification of a 100-unit packaging line."
        }
      ],
      "information_cutoff": "2026-01-01T10:00:00+00:00",
      "generated_at": "2026-01-01T10:02:00+00:00",
      "available_to_model_at": "2026-01-01T10:05:00+00:00",
      "extractor_version": "manual-synthetic-labels-v1",
      "model_version": "not_applicable_no_model",
      "prompt_version": "not_applicable_no_prompt",
      "ontology_version": "synthetic-claim-ontology-v1",
      "data_snapshot_id": "synthetic-claim-walkthrough-v1"
    }
  ]
}
```

The quoted example uses the exact raw prefix `"🧪 Synthetic release — "` from the
[runnable fixture](../examples/structured_claim_extraction.py). The evidence must
be ingested first; passing JSON alone cannot create a source record.

The JSON boundary parses every claim before writing. It rejects duplicate
object keys at every level, `NaN` and infinities, unknown or missing fields,
invalid enum strings, malformed/naive timestamps, empty submissions, and repeated
claim IDs. Offsets such as `true` or `2.0` fail even when numerically comparable
to an integer. Optional parent/relation fields may be omitted or explicitly null.
No other field receives an inferred default.

Use the local JSON Schemas for transport shape:

- [Structured claim](../schemas/structured_claim.schema.json)
- [Supplied extraction result](../schemas/claim_extraction_result.schema.json)

Enable `date-time` format checking when using an external schema validator and
resolve the claim schema locally. Python validation is authoritative for exact
integer types, UTF-8 encodability, cross-field ordering, span lengths, references,
and transactional checks. JSON Schema validation alone cannot detect duplicate
object keys after parsing or prove citation validity.

The submission is one atomic unit. Put newly submitted parents before their
children. A later invalid citation, reference, lineage, or identifier conflict
rolls back all earlier new claims in that submission. The boundary neither saves
failed extraction payloads nor infers that a batch is complete or accurate.

## Repository API and migration

| API | Behavior |
| --- | --- |
| `append_claim(record)` | Verify and append one claim; return an `AppendResult`. |
| `append_claims(records)` | Append a nonempty tuple in one transaction; require unique IDs and parents before children. Empty submissions are rejected. |
| `get_claim(claim_id, as_of=...)` | Return that immutable record when model-visible; otherwise `None`. |
| `list_claims(claim_family_id=None, as_of=None)` | Return visible history across all families or one explicit family. |

List filters are keyword-only. Results are ordered by `available_to_model_at`,
then `generated_at`, then `claim_id`; tied timestamps do not imply a lineage
ranking. `as_of` is inclusive on claim availability, is timezone-aware, and is
normalized to UTC. Omitting it returns all stored knowledge. Unknown IDs or
families return `None` or an empty tuple; invalid identifiers or cutoffs fail
even when no matching row exists.

Missing/alias evidence IDs, mismatched spans, and missing/cross-family parents
raise `ReferentialIntegrityError`. Evidence or parents unavailable by the cutoff
raise `PointInTimeIntegrityError`. Reused IDs with changed payloads and second
family roots raise `ImmutableRecordConflict`. Local contract and JSON shape
errors raise `ValueError`.

Migration 5, `structured_claims`, adds one append-only table containing claim
fields, ordered spans as JSON, a canonical record hash, and an audit insertion
timestamp. It adds family/availability/parent indexes, a unique root-per-family
index, parent-reference and chronology checks, and update/delete/replacement
guards. Migrations 1–4 and existing audit rows and hashes are unchanged. No claims
are backfilled or inferred from existing evidence or events.

Claim writes use the repository's writer transaction and nested savepoints, so
ordinary failures roll back their own work without committing an enclosing
caller transaction. SQLite lock-upgrade failures in caller-owned deferred
transactions still require caller retry. Claim reads reconstruct the frozen
contract and verify the stored record hash.

SQL guards protect audit immutability, family roots, and parent chronology. Exact
citation checking and canonical evidence validation are enforced by the Python
append API; direct SQL insertion is unsupported and does not run these checks.
The claim layer does not grant content-use permission or add a use-time licensing
gate. Existing source policy and ingestion provenance remain intact; later access
and redistribution authorization need their own policy enforcement.

## Synthetic replay and limits

Run:

```bash
python examples/structured_claim_extraction.py
python -O examples/structured_claim_extraction.py
```

Both runs must produce identical JSON. The replay checks four source versions,
four linked claims, Unicode spans, delayed claim availability, idempotent JSON
and typed retries, atomic future-evidence and mismatched-span rejection,
provenance conflicts, and persistence after reopening SQLite. Report, denial,
correction, and confirmation remain separate rows. The existing full-system
walkthrough continues to exercise events and the four forecast horizons.

These labels are acceptance fixtures, not an independent labeled holdout.
Extraction precision/recall, entity resolution, semantic support, human
adjudication, source independence, causal validity, and forecast performance
remain separate work. Nothing here creates a brokerage execution path.
