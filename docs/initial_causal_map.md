# Initial Causal Map: China Lithography Progress and Western Semiconductor Equities

## Event definition

The most investable interpretation is not "China has solved advanced chips." It is a sequence of separate milestones:

1. an operational EUV-light prototype was reported in December 2025, but it had not produced working chips;
2. domestic immersion DUV manufacturing was reported in July 2026, with limited planned initial units and remaining performance/reliability testing;
3. Chinese industry leaders continued to identify integration, EDA, materials, and other components as bottlenecks;
4. U.S. export policy remained an independent variable affecting access to NVIDIA and AMD accelerators.

These claims must remain separate because they have different probabilities, lags, and affected companies.

## Fact / inference / scenario separation

### Reported facts

- Reuters reported on December 17, 2025 that a Chinese EUV prototype was operational and generating EUV light but had not produced working chips. The report described major remaining optical challenges and a project goal of working chips by 2028, with sources calling 2030 more realistic.
- Reuters reported on July 27, 2026 that China had begun manufacturing domestic immersion DUV machines, with reported initial production of roughly five systems in 2026 and twenty in 2027. The systems were described as still lagging in performance and reliability and requiring more testing.
- Reuters reported on March 5, 2026 that industry leaders still viewed full-system integration, EDA software, silicon wafers, electronic gases, and other materials as bottlenecks.
- On January 13, 2026, the U.S. Bureau of Industry and Security said H200, MI325X, and similar semiconductor export licenses to China would be reviewed case by case under specified conditions.

### Inferences

- Moving from component research to limited DUV manufacturing is more economically meaningful than a laboratory-only announcement, but it is not proof of high-volume, high-yield leading-edge production.
- The first direct listed-equity sensitivity is likely to be ASML and semiconductor-equipment narratives; the first large fundamental effect may still be delayed because qualification, throughput, uptime, yield, EDA, materials, HBM, and advanced packaging must work together.
- NVIDIA and AMD exposure is not simply a function of lithography. It depends on Chinese accelerator performance, software ecosystems, HBM, packaging, hyperscaler demand, export policy, and the size of ex-China demand.

### Scenarios requiring calibration

**Base scenario:** Domestic DUV deployment expands gradually, supporting mature and some advanced-node production through multi-patterning, while domestic EUV remains pre-commercial. Western equipment and accelerator companies face incremental China pressure, but no abrupt global earnings break.

**Accelerated-China scenario:** DUV reliability and customer qualification improve faster than expected; EUV produces working wafers and reaches usable throughput; domestic EDA/materials/HBM/packaging constraints ease. China AI-chip supply grows materially, reducing the China addressable market for foreign accelerators and challenging selected equipment/service revenue.

**Delay scenario:** Reliability, precision optics, yield, serviceability, materials, or ecosystem integration fail to progress. Headlines cause temporary multiple compression, but fundamental estimates change little.

## Transmission graph

```text
Domestic DUV manufacturing milestone
  → domestic lithography tool availability ↑
      → imported-tool/service dependence ↓
          → ASML China DUV/service opportunity ↓ [medium lag; conditional]
      → domestic fab experimentation and capacity ↑
          → mature/advanced-node output ↑
              → Huawei/SMIC/CXMT product availability ↑
                  → China demand for NVIDIA/AMD accelerators ↓
                  → domestic memory and packaging demand ↑

Domestic EUV prototype
  → probability of eventual leading-edge self-sufficiency ↑
      → long-dated terminal-value risk for Western equipment and compute vendors ↑

But:
  precision optics + overlay + throughput + uptime + yield
  + EDA + materials + HBM + packaging + software ecosystem
  are necessary co-causes and can block the path.
```

## Exposure map

### ASML

Primary channel: erosion of the long-run China opportunity for DUV systems, service, and eventual EUV access. Immediate risk is more likely valuation/narrative than near-term EUV revenue because EUV exports to China were already restricted. Confirmation requires customer qualification, shipment volume, uptime, throughput, and process performance.

### NVIDIA

Primary channel: reduced China addressable market if domestic accelerators become sufficiently available and usable. The correct variable is not only chip-node parity; it is total system performance and developer adoption. Strong ex-China demand and software/platform advantages are counterchannels.

### AMD

Similar directional China risk, but the magnitude depends on current China revenue opportunity, product eligibility under export rules, ecosystem strength, and competitive positioning versus both NVIDIA and domestic alternatives.

### Applied Materials, Lam Research, and KLA

Potential downside through tighter controls, domestic substitution, or lower long-run China tool demand; potential offset if Chinese fabs expand capacity using tools still available to them. Each company requires product-level rather than sector-level exposure mapping.

### TSMC, Intel, and Samsung

Two-sided impact. A stronger Chinese domestic stack can create long-run competitive pressure, while geopolitical fragmentation and trusted-supply investment can support non-China capacity and subsidies.

### Micron and memory/HBM supply chain

Potential demand benefit from broader AI infrastructure, but China self-sufficiency, export controls, domestic memory expansion, and pricing cycles create opposing channels.

## First variables to monitor

- delivery and customer qualification of domestic DUV systems;
- overlay accuracy, throughput, uptime, defect rates, and yield;
- evidence of working chips from domestic EUV tools;
- domestic photoresist, optics, mask, wafer-stage, and light-source milestones;
- EDA capability at advanced nodes;
- HBM and advanced-packaging capacity;
- SMIC/Hua Hong/CXMT capex and capacity disclosures;
- Huawei accelerator benchmarks and software adoption;
- changes in U.S. and allied export-control policy;
- ASML and equipment-company China order/service commentary;
- NVIDIA/AMD China revenue, write-downs, product roadmaps, and license outcomes.

## Falsifiers

The accelerated-China thesis weakens if reported systems are not delivered, fail customer qualification, remain low-throughput, cannot achieve acceptable yields, depend materially on restricted foreign parts, or fail to integrate with domestic EDA/materials/packaging. The near-term Western-equity downside thesis weakens if company estimates and orders remain resilient and the market had already discounted the development.

## Initial action posture

**Wait for proof / re-underwrite**, not an automatic short. The event belongs on a high-priority watchlist because it can alter long-run industry structure, but a prototype or a handful of early machines does not by itself establish commercial-scale causality.
