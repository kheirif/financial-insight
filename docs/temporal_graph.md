# Claims-to-events assembly and temporal graph snapshots

This offline boundary persists **supplied interpretations and hypothesis graphs**.
It uses synthetic fixtures and makes no model, provider, or brokerage calls.
Structural checks, exact citations, and accepted reviews do not establish truth,
semantic entailment, identity authentication, causal identification, or performance.

## Event assembly

`EventAssemblyService(repository).submit(event, assembly)` calls
`append_event_assembly(event, assembly)` in one writer transaction. `EventAssembly`
is a frozen, additive contract with:

- `assembly_id` and `event_id` (one assembly per new event);
- nonempty `claim_ids`, `mention_ids`, `entity_version_ids`, and `evidence_ids`;
- `review_ids`, which may be empty;
- `information_cutoff`, `generated_at`, and `available_to_model_at`;
- `method_version`, `model_version`, `prompt_version`, `ontology_version`, and
  `data_snapshot_id`.

ID collections must be tuples of unique, nonblank UTF-8 strings and are sorted
for stable hashing. Scalar text is preserved. Aware timestamps normalize to UTC
before enforcing `information_cutoff <= generated_at <= available_to_model_at`.

Assumptions and validation rules:

1. The event is supplied explicitly. Its summary, novelty, surprise, magnitude,
   and confidence remain declared judgments; the bridge does not infer scores.
2. Every selected claim is persisted and model-visible at the assembly cutoff.
   All selected claims must agree with the event's declared type and status and
   with the assembly ontology. Conflicting statuses require separate events.
   Selection does not automatically find all related claims or articles.
3. Every claim has at least one selected **resolved** mention. Each mention must
   belong to a selected claim and use the same ontology. Ambiguous and unresolved
   inputs remain in the ledger but cannot supply assembled entity identities.
4. Entity-version pins equal the union of mention resolutions, with exactly one
   enabled version per stable identity and matching ontology. `Event.entities`
   contains those stable `entity_id` values, not names or inferred ticker strings.
5. Chosen reviews must target an exact selected claim or mention, match the
   ontology, and be model-visible at the cutoff. Adjudication basis reviews are
   followed transitively and checked at the same cutoff. Acceptance, rejection,
   and abstention remain explicit decisions; inclusion is not a consensus vote.
6. Assembly and event evidence IDs must equal the union of claim span evidence,
   mention span/basis evidence, entity evidence, and selected review/basis-review
   evidence. Every document must be model-visible at the cutoff. Extra or missing
   evidence is rejected rather than silently changing the input selection.
7. Event source timestamps summarize the cited **claim source versions**:
   earliest publication, latest retrieval, and latest non-null update (or `None`).
   These remain separate from analytical generation and model availability.
   Attribution must match one cited claim source's name and tier. It is not a
   cross-source confidence calculation or authentication of that source.
8. Event and assembly IDs and model-availability times must match. A parent event,
   when supplied, must already be visible at the assembly information cutoff;
   the existing event lineage rules also apply. Later corrections, denials, and
   confirmations use new claim/mention/event records with explicit lineage.

References pin exact versions. A selected earlier entity, mention, or review
version remains eligible after a later supersession, provided that exact version
was eligible at the cutoff. There is no fallback to a current name or implicit
latest decision. The selected review list is not a claim that every reviewer was
included, and rejected hypotheses are not automatically removed by this boundary.
Consumers must display the decisions and make any retention policy explicit.

Exact retries compare both the event payload and assembly pins and return
`AppendResult(inserted=False)`. Changed IDs/payloads fail loudly. An existing
legacy event cannot acquire assembly provenance retroactively, even if supplied
identically; new assemblies and their events are written together. A late failure
rolls back both rows, including event evidence and lineage children.

## Temporal graph snapshot

`append_temporal_graph_snapshot(snapshot)` validates and persists one
`TemporalGraphSnapshot`. It pins `snapshot_id`, `assembly_id`, nonempty `edge_ids`,
`entity_version_ids`, and `evidence_ids`, optional-empty `review_ids`, one `Horizon`,
and the same three analytical times and five provenance fields as an assembly.
Each horizon has its own snapshot; the graph check does not estimate effects or
certify that a proposed lag distribution is economically suitable for a horizon.

The assembled event must be model-visible at the graph cutoff. Each edge must
reference that exact event and have been generated by the cutoff. Existing
`CausalEdge` records use `generated_at` as availability; the new snapshot does
not invent an earlier availability or rewrite legacy edge provenance. Edge model
and data-snapshot versions remain on their immutable records; prompt, method,
and ontology versions on the new graph describe the graph assembly/check itself.

Every graph node is a stable `entity_id` mapped to one explicitly pinned enabled
entity version in the snapshot ontology. Pins cover exactly all edge endpoints,
including every assembly entity version. A downstream graph cannot silently
replace an assembled identity version. Additional intermediate/driver nodes need
persisted evidence-backed entity declarations; free-text edge names and the static
universe YAML do not automatically create authenticated registry records.

Graph reviews target selected edges, with cutoff/ontology and transitive basis
checks matching the assembly rules. Assembly claim/mention reviews remain pinned
through `assembly_id`. Graph evidence equals assembly evidence plus edge evidence,
node evidence, and selected edge-review/basis evidence. All is visible at cutoff.

`validate_temporal_graph(edges, entities)` is also available as a pure function:

- Lag bounds must be nonnegative integers (booleans/floats rejected), with maximum
  at least minimum. An interval starting at zero is potentially contemporaneous,
  even if its maximum is positive.
- The subgraph of all edges with `lag_min_days == 0` must be acyclic. A feedback
  cycle is allowed when strictly positive minimum lags break every zero-lag cycle.
- Every non-driver node must reach an `EntityType.FINANCIAL_DRIVER` through the
  full graph. Every sink must therefore be a financial driver. Disconnected
  dead ends and lagged components without a driver exit fail, including dead ends
  downstream of another driver. This is reachability, not proof that every
  possible traversal of a feedback loop eventually exits it.

Cycle and reverse-reachability traversals are iterative, with linear time in
nodes plus edges. Parallel hypotheses remain distinct. The legacy edge contract
still prohibits self-loops; multi-node lagged cycles are supported. Existing
standalone `append_causal_edge` remains a lower-level hypothesis ledger operation
and does not claim that an edge belongs to a structurally valid graph.

## Queries, persistence, and compatibility

Additive queries:

- `get_event_assembly(assembly_id, *, as_of=None)` and
  `list_event_assemblies(*, as_of=None)`;
- `get_temporal_graph_snapshot(snapshot_id, *, as_of=None)` and
  `list_temporal_graph_snapshots(*, as_of=None)`.

`as_of` is inclusive on the new record's own **model availability**. Unknown IDs
return `None`; empty lists are tuples. Invalid IDs and naive/invalid cutoffs raise
`ValueError`, even for missing records. Reads verify immutable hashes. Later
knowledge never alters a historical stored selection. New selections have new
IDs and retain their source assembly/event links.

Migration **8** adds `event_assemblies` and `temporal_graph_snapshots`, indexes,
unique event-assembly binding, scalar foreign/time checks, and append-only
update/delete/replacement guards. Migrations 1–7, their ledger entries, and all
previous audit rows/hashes are unchanged. No assemblies, graphs, or ontology
versions are inferred or backfilled. Nested JSON references, evidence closure,
semantic type/status agreement, and topology are checked by the typed repository
API, not raw SQL; SQL guards are not a substitute for that API.

The legacy event/edge/scenario/forecast writers now use the existing
`BEGIN IMMEDIATE`/savepoint helper for their full check-and-write sequence.
They preserve caller-owned transactions and roll back only their own work on an
ordinary failure. Successful nested writes do not commit the caller's work.
SQLite transaction-aborting errors and deferred lock-upgrade failures still
propagate to the caller. Domain fields and canonical hashes are unchanged.

Run `python examples/temporal_graph_assembly.py` for a file-backed replay that
allows strictly lagged feedback, rejects a contemporaneous cycle, preserves an
accepted review pin after a later rejection, and reopens historical records.
Tests additionally exercise missing/future inputs, identity/evidence mismatches,
late rollback, immutability, migration upgrade preservation, and long graphs.
Synthetic checks leave real-data labeling, causal-identification, financial
translation, and forecast-promotion gates open. No brokerage execution path exists.
