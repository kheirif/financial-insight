# Contract schemas

These JSON Schemas mirror the public Python contracts in
`src/causal_investment_engine/contracts.py`.

The Python dataclasses apply additional cross-field checks that JSON Schema alone
does not fully express, including timestamp ordering, SHA-256 content validation,
scenario-set probability totals, and ordered numerical ranges. Treat successful
JSON Schema validation as necessary but not sufficient before persistence.
