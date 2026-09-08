# Research and Source Basis

This starter design draws on the following evidence categories.

## News interpretation and return prediction

- Alejandro Lopez-Lira and Yuehua Tang, *Can ChatGPT Forecast Stock Price Movements? Return Predictability and Large Language Models*. The research reports out-of-sample predictive content in LLM interpretations of news. This supports using LLMs as information-extraction and feature-generation tools, not as proof of future profitability.
- Yangru Chen, Bryan Kelly, and Dacheng Xiu, *Expected Returns and Large Language Models*. The work studies contextualized news representations across markets and languages.

## Causal and graph-based financial modeling

- *CausalStock: Deep End-to-end Causal Discovery for News-driven Stock Movement Prediction* combines a denoised news encoder, lag-dependent temporal causal discovery, and a functional causal model. Its reported benchmark gains are useful research evidence, but they do not by themselves establish production profitability.
- *FinCARE: Financial Causal Analysis with Reasoning and Evidence* combines statistical causal discovery, a financial knowledge graph extracted from SEC filings, and LLM hypothesis generation. The paper also emphasizes that LLMs alone can behave associatively rather than causally.
- Paul Goldsmith-Pinkham and Tianshu Lyu, *Causal Inference in Financial Event Studies*, warns that misspecified factor models can bias causal estimates, especially over long horizons or volatile periods, and proposes synthetic-control alternatives.
- PyWhy/DoWhy and EconML provide open-source tooling for explicit causal assumptions, effect estimation, and refutation.

## Primary and public data sources

- SEC EDGAR APIs: real-time submissions and XBRL financial facts, with no API key required for the public data endpoints.
- FRED/ALFRED: macroeconomic series and historical vintages, necessary to avoid revised-data leakage.
- BLS and BEA APIs: official labor and national-account data.
- USPTO Open Data Portal/PatentsView: patent applications, grants, assignees, and research-ready patent datasets.
- GDELT: broad global news discovery and multilingual monitoring. It is useful for recall and narrative tracking, but source-level validation remains necessary.
- Company investor-relations sites, regulator releases, court documents, and official policy publications.

## Current semiconductor example sources

- Reuters, December 17, 2025: reported Chinese EUV prototype, operational light generation, no working chips, remaining optical challenges, and 2028/2030 milestone discussion.
- Reuters, March 5, 2026: reported continued bottlenecks in lithography integration, EDA, and materials.
- Reuters, July 27, 2026: reported domestic immersion DUV manufacturing, limited initial production, and remaining reliability/performance testing.
- Reuters, August 20, 2026: NVIDIA denial of a reported China-specific LPU roadmap, illustrating why claim state and contradiction tracking are mandatory.
- U.S. Bureau of Industry and Security, January 13, 2026: case-by-case license review policy for H200, MI325X, and similar chips under stated conditions.

## Regulatory posture

The SEC states that robo-advisers are registered investment advisers subject to Advisers Act fiduciary obligations. The starter system should therefore remain a personal decision-support tool until legal and compliance review is completed for any client-facing or personalized-advice use. Performance and AI-capability claims must be accurate, reproducible, and not misleading.

## Source URLs

- https://arxiv.org/abs/2304.07619
- https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4416687
- https://arxiv.org/html/2411.06391v1
- https://arxiv.org/html/2510.20221v1
- https://arxiv.org/html/2511.15123v1
- https://www.pywhy.org/
- https://www.sec.gov/search-filings/edgar-application-programming-interfaces
- https://fred.stlouisfed.org/docs/api/fred/
- https://data.uspto.gov/apis
- https://www.gdeltproject.org/data.html
- https://www.reuters.com/world/china/how-china-built-its-manhattan-project-rival-west-ai-chips-2025-12-17/
- https://www.reuters.com/world/china/chinas-top-chip-bosses-urge-supportive-policies-create-chinas-asml-2026-03-05/
- https://www.reuters.com/world/china/china-begins-making-homegrown-duv-chipmaking-tools-information-reports-2026-07-27/
- https://www.reuters.com/world/china/nvidia-ship-ai-chip-china-by-year-end-information-reports-2026-08-20/
- https://www.bis.gov/press-release/department-commerce-revises-license-review-policy-semiconductors-exported-china
- https://www.sec.gov/newsroom/press-releases/2017-52
