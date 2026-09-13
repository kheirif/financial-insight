# Deterministic extraction baseline

`RuleBasedExtractor` classifies supplied, persisted English text one nonblank line
at a time using a frozen manifest of literal cues. Its output is a proposed
structured claim with an exact citation, or an explicit abstention. A matched
word such as `confirmed` describes the extracted wording; it does not verify
truth, independent corroboration, entity identity, or causal validity.

## API and rules

```python
from causal_investment_engine.extraction import RuleBasedExtractor

extractor = RuleBasedExtractor(repository, rules_evidence_id="persisted-rules-id")
run = extractor.extract(
    "canonical-source-evidence-id",
    information_cutoff=cutoff,
    generated_at=generated,
    available_to_model_at=available,
    data_snapshot_id="explicit-input-snapshot",
)
```

Both IDs must identify canonical persisted evidence, whose raw-content hashes
are verified when read. Source and rule evidence must be model-visible by the
cutoff. All three times are explicit aware datetimes, normalized to UTC, with
`information_cutoff <= generated_at <= available_to_model_at`. No clock, URL,
publication date, or document content supplies a missing observation time.

The [version 1 manifest](../config/extraction_rules.v1.json) is strict JSON with
exactly `schema_version`, `rule_version`, `ontology_version`, `claim_types`,
`status_cues`, and `negation_cues`. Schema version is integer `1`, excluding
booleans and floats. Type and status maps contain nonempty arrays of nonblank,
trimmed single-line literal phrases. The status keys are exactly `rumor`,
`reported`, `confirmed`, and `denied`. Negation cues are a nonempty phrase array.
Duplicate object keys, unknown fields, duplicate casefolded phrases in one list,
and non-JSON numeric constants are rejected. Manifest phrases are escaped as
literal text; they cannot provide executable code or regular-expression syntax.

Matching uses casefolded Unicode text and word boundaries around literal phrases.
It does not stem words, normalize spaces within phrases, parse HTML, join lines,
resolve pronouns, or infer dates, magnitude, confidence, novelty, or entities.
The source's declared language must be `en` or an `en-...` tag; this is a caller
declaration, not language detection. Every nonblank line has one outcome.

Blank lines are skipped. Output spans cover the full trimmed nonblank line using
zero-based Unicode codepoint offsets in the exact persisted raw content. CRLFs,
Unicode prefixes, and surrounding whitespace remain accounted for in offsets.
Claim statements equal their citation quotes. Claims and abstentions each retain
source-line order; the source offsets recover their combined order.

Abstention priority is: `unsupported_language`, `negated_language`,
`unsupported_claim_type`, `ambiguous_claim_type`, `unsupported_status`,
`ambiguous_status`, then `denial_requires_lineage`. A negation cue anywhere in the
line abstains conservatively. This finite vocabulary cannot detect every English
negation, quotation, attribution, hypothetical, or mixed statement. Cues never
override contradictory cues or promote a source's claim status semantically.

## Explicit lineage and immutable runs

`ExtractionLineage(start, claim_family_id, parent_claim_id, relation)` supplies a
family and canonical persisted parent for one trimmed line. Pass an immutable
tuple as `lineage=(...)`; starts must be unique and match exact line starts.
The relation must be an allowed claim `LineageRelation`. Denied wording requires
explicit denial lineage. Confirmation/supersession relationships retain the
existing claim-status constraints. The baseline cannot emit superseded status
from its four-status vocabulary and therefore cannot satisfy supersession lineage.

Unmatched lineage, lineage on an abstaining line, incompatible status/relation,
missing parents, wrong families, and future parents reject the submission.
No parent, family association, or correction is inferred from text or article
relationships. A later claim linked to the same family remains a new record.

`ExtractionRun` is a frozen record containing `run_id`, source `evidence_id`,
`rules_evidence_id`, normalized SHA-256 `rules_content_hash`, ordered unique
`claim_ids`, ordered `abstentions`, the three analysis times, `extractor_version`,
`ontology_version`, and `data_snapshot_id`. An `ExtractionAbstention` contains an
`EvidenceSpan` and nonblank UTF-8 `reason`. Abstention spans must be unique and
cite the run source. Claim IDs and abstentions are immutable tuples; either may
be empty, but the run must contain at least one outcome. These are typed Python
contracts; the run schema does not introduce a JSON submission API.

Run IDs hash the algorithm version, canonical source identity/content hash,
canonical rules identity/content hash, normalized times, snapshot, and sorted
explicit lineage. Claims use that digest plus the line start. Without explicit
lineage, each extraction context creates separate claim families; changing rules,
cutoff, snapshot, or times is a new extraction and does not assert continuity.
Exact inputs produce exact retries. Caller-linked families preserve their
explicit identities. Rule whitespace changes the raw manifest hash and therefore
the extraction identity.

Every claim records `model_version="deterministic-rules-v1"`,
`prompt_version="not_applicable_no_prompt"`, the manifest ontology, and an
extractor version containing the rule version and complete manifest hash.
The rule manifest is itself persisted evidence; no separate runtime registry or
external model is used. Snapshot IDs remain explicit caller declarations.

The repository's `append_extraction_run(run, claims)` checks source/rule visibility,
the rule hash, claim references/context, exact abstention spans, and atomically
persists claims and the run. A failed later reference rolls back all new rows.
`get_extraction_run(run_id, as_of=...)` and `list_extraction_runs(as_of=...)` filter
on run model availability. New migration 7 preserves existing audit tables and
adds the run ledger alongside research reviews. Existing domain contracts and
applied migrations remain unchanged. No source-use permissions are granted here.

Direct ledger submission validates supplied references and provenance; it does
not rerun cue rules or certify that arbitrary supplied claims were generated by
the extractor. `RuleBasedExtractor` enforces the manifest and line-generation
procedure. Persisting a run does not establish semantic or causal correctness.

## Frozen synthetic evaluation

The manifest and [16 labeled cases](../tests/fixtures/extraction_holdout.v1.json)
were committed together before evaluation. The runtime reads these files and
prints their exact content hashes; it never generates or rewrites expected
labels. Run `python examples/extraction_evaluation.py` normally or with `-O`.
Both must print identical checked JSON. The replay also checks retries, delayed
availability, future-input rejection, and reopening SQLite.

Type/span precision and recall compare emitted types and exact full-line spans
with the supplied gold labels. Status accuracy is conditional on matched
type/span claims. Exact-citation rate measures whether output quotes equal their
source slices. Line coverage and abstention rate use all 16 nonblank source
lines, including unsupported cases. A metric with no eligible denominator is
`null`, never an invented perfect score. These denominators remain separate.

The fixture includes vocabulary misses and a denial without supplied lineage,
so useful abstention can still reduce recall against semantic labels. It also
contains unsupported subjects, mixed types/statuses, negation, Unicode, and an
untrusted instruction. Unit tests separately cover explicitly linked denials.
No rules are tuned or labels rewritten after measuring this frozen version.

These are hand-authored synthetic checks, not an independently labeled real-data
holdout. The report sets `real_data_release_gate_met=false`. It cannot establish
extraction quality on news, causal validity, or forecast performance. There is no
external retrieval, model call, brokerage execution, or credential path.
