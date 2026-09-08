# Target Architecture

## Product definition

The product is an **AI research analyst with causal discipline**, not a headline sentiment bot. It should answer five separate questions:

1. What exactly happened, and how reliable is the claim?
2. What changed relative to the market's prior expectation?
3. Through which mechanisms could the event affect companies and financial statements?
4. What evidence supports or falsifies each mechanism?
5. What range of outcomes is implied at each horizon, and what appears priced in already?

## Logical flow

```text
Sources
  ↓
Immutable document and timestamp layer
  ↓
Claim extraction, deduplication, correction/denial tracking
  ↓
Entity resolution and event taxonomy
  ↓
Temporal knowledge graph
  ↓
LLM-generated causal hypotheses + domain constraints
  ↓
Statistical validation / counterfactual estimation / historical analogs
  ↓
Bayesian scenario engine
  ↓
Financial-driver model and valuation translation
  ↓
Risk, portfolio constraints, and human approval
  ↓
Event cards, thesis tracker, weekly brief, and optional paper-trade targets
```

## 1. Source and time-integrity layer

Every document requires:

- source identifier and license class;
- original URL or provider ID;
- first publication time;
- every observed update time;
- retrieval time;
- earliest time the model could have accessed it;
- raw content hash;
- language and translation lineage;
- article family and syndication cluster;
- correction, denial, and supersession links.

The system must answer a point-in-time query: **"What did we know as of timestamp T?"**

## 2. Evidence hierarchy

- **Primary:** filings, company releases, regulator rules, government statistics, patent records, court documents.
- **High-trust reporting:** licensed wire or established financial news source.
- **Specialist:** trade publication, technical teardown, industry analyst.
- **Aggregator:** secondary summary or repost.
- **Social:** lead-generation only until corroborated.

Source tier is not sufficient by itself. A primary company statement can still be promotional; a high-trust report can rely on anonymous sources; multiple stories may repeat one original claim. Evidence dependence must be modeled.

## 3. Event and claim layer

An article can contain multiple claims; one event can span many articles. The unit of analysis is therefore the **claim/event**, not the document.

Required event dimensions:

- event family and subtype;
- affected entities, products, technologies, geographies, and policies;
- claim status: rumor/reported/corroborated/confirmed/denied/superseded;
- novelty and surprise versus prior baseline;
- magnitude and affected capacity/revenue/market share where measurable;
- commercial readiness stage;
- estimated time-to-impact distribution;
- source agreement and contradiction set.

## 4. Temporal knowledge graph

### Node classes

- issuer and security;
- private company and government entity;
- product and technology;
- supplier, customer, fab, geography, and policy;
- operating driver: units, ASP, share, capacity, yield, cost, capex;
- financial line item: revenue, gross margin, opex, EPS, FCF;
- valuation driver: multiple, discount rate, terminal growth;
- observable confirmation signal.

### Edge attributes

- direction and sign;
- mechanism text;
- minimum/maximum or distribution of lag;
- strength distribution or elasticity;
- prior and posterior probability;
- directness: first/second/third order;
- evidence and contradiction IDs;
- assumptions and falsifiers;
- model and analyst provenance.

A graph edge is a **hypothesis until validated**.

## 5. Reasoning and causal analysis

Use a hybrid approach:

- LLM: structured extraction, hypothesis generation, analog retrieval, counterargument generation, and explanation.
- Knowledge graph: industry constraints, known supply-chain links, and financial statement mappings.
- Statistical discovery: PC/GES/NOTEARS or temporal functional causal models as candidate generators, not unquestioned truth.
- Effect estimation: synthetic controls, matched controls, difference-in-differences, instrumental variables where defensible, and short-window event studies.
- Refutation: placebo dates, placebo securities, alternate control sets, sensitivity to hidden confounding, and negative controls.

## 6. Multi-horizon forecast layer

Do not collapse horizons:

- **1–5 days:** abnormal return, volatility, positioning, and narrative repricing.
- **1–12 weeks:** post-event drift, revisions, follow-on evidence, and tactical catalysts.
- **1–8 quarters:** units, pricing, share, capacity, cost, margins, and consensus estimate changes.
- **2–5 years:** technology substitution, market structure, policy regime, and terminal economics.

Each horizon gets its own target, baseline, model, confidence, and evaluation.

## 7. Financial translation

Every causal path must terminate in a measurable driver:

```text
technology milestone
→ qualified tool availability
→ fab capacity/yield
→ supplier or competitor units and pricing
→ issuer revenue/gross margin/capex
→ EPS/FCF
→ valuation and expected return range
```

Separate:

- business impact;
- consensus estimate impact;
- valuation multiple impact;
- market-positioning impact.

## 8. Scenario engine

For each event, maintain mutually exclusive scenarios with probabilities that sum to one. Update probabilities with evidence likelihood ratios, while discounting correlated evidence. Store every update.

A forecast should contain a distribution or range, not a single target. It should show how much of the range is due to event uncertainty, causal uncertainty, financial-model uncertainty, and valuation uncertainty.

## 9. Agent responsibilities

Use agents only where judgment is useful; keep deterministic services deterministic.

- **Source verifier:** provenance, corroboration, corrections, and claim state.
- **Event extractor:** structured event fields and entity links.
- **Causal mapper:** proposed mechanisms and lags.
- **Sector analyst:** domain constraints and financial-driver mapping.
- **Quant validator:** counterfactuals, analogs, and refutation tests.
- **Valuation analyst:** scenario-to-financial translation.
- **Skeptic:** strongest alternative explanation and falsifiers.
- **Risk analyst:** concentration, factor overlap, liquidity, and action constraints.
- **Adjudicator:** reconciles conflicts and produces calibrated output.

Multi-agent agreement is not independent evidence. Agents that share the same model and context can hallucinate together.

## 10. Storage and services

Pragmatic MVP:

- SQLite currently provides the append-only research ledger and point-in-time queries; migrate to PostgreSQL only when concurrency, scale, or operations justify it;
- retain raw UTF-8 source versions in the ledger initially, with object storage as a later option for large licensed documents;
- use relational node/edge tables first; add a graph database only when traversal complexity justifies it;
- vector index for evidence retrieval, with lexical search and a reranker;
- Python services for ingestion, causal analysis, valuation, and evaluation;
- a batch/workflow orchestrator with idempotent jobs;
- internal UI for event cards and graph review.

## 11. Security and governance

- no credentials in prompts or source text;
- source allowlists and content sanitation;
- prompt-injection isolation for untrusted documents;
- human review for high-impact outputs;
- immutable audit logs;
- model/prompt/data versioning;
- access controls for licensed content;
- no live execution in the MVP.
