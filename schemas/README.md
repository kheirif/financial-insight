# Contract schemas

These JSON Schemas mirror the public Python contracts in
`src/causal_investment_engine/contracts.py`.

The Python dataclasses apply additional cross-field checks that JSON Schema alone
does not fully express, including timestamp ordering, SHA-256 content validation,
scenario-set probability totals, and ordered numerical ranges. Treat successful
JSON Schema validation as necessary but not sufficient before persistence.

All Python contracts normalize timezone-aware datetime inputs to UTC before
checking ordering or shared context. JSON Schema continues to accept datetime
strings with explicit offsets; the stored UTC representation is unchanged.

`source_definition.schema.json` and `ingestion_envelope.schema.json` describe the
source and ingestion contracts. Source definitions are persisted by migration 2;
envelopes remain in memory. In addition to the checks above,
Python validates effective-window ordering, policy observation timestamps,
UTF-8 encodability, JSON-object metadata, and self references. JSON arrays for
permitted/requested uses must become tuples of `SourceUse` members when creating
Python contracts; other enum and datetime fields likewise require conversion.
Permission order is canonicalized by the Python contracts. The repository
validates source-policy lineage and model availability. Neither schema nor
contract construction verifies an envelope's source references, licensing terms,
or whether a source permits ingestion; those are future service responsibilities.
