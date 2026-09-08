# AGENTS.md

## Mission

Build an auditable, point-in-time causal investment intelligence engine. The
initial domain is public-equity research for semiconductors and AI
infrastructure.

Read `CODEX.md`, `README.md`, and `docs/architecture.md` before changing
behavior.

## Non-negotiable rules

- Never introduce future information into a historical forecast.
- Preserve immutable evidence and complete correction/confirmation/denial
  lineage.
- Keep publication, update, retrieval, and model-availability timestamps
  distinct.
- Every event, causal edge, scenario set, and forecast must reference evidence.
- LLM output may propose hypotheses; it does not establish causality.
- Keep immediate, tactical, fundamental, and structural horizons separate.
- Do not add brokerage-order submission, live trading, leverage, or credentials.
- Do not claim investment performance without a preregistered, point-in-time,
  after-cost evaluation.
- Prefer typed, testable modules over speculative abstractions.
- Avoid unrelated refactoring.

## Required completion steps

1. State assumptions.
2. Add or update tests.
3. Run `python -m unittest discover -s tests -v`.
4. Run `pytest`.
5. Explain schema or API changes.
6. Report unresolved risks.
7. Prepare a reviewable pull request; do not merge it automatically.
