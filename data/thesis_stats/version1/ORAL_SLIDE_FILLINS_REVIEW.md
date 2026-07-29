# Oral Progress Report — Slide fill-ins (for review)

**Source deck:** `Sabandal_MSIT_Oral_Progress_Report.pptx`  
**Numbers:** n = 30 seeds · Cab E1 for GEH/MAPE · Fixed-time for calibration  
**Generated from:** `data/thesis_stats/version1/phase5_*` and `phase4_tables/T2_*`

---

## Slide 8 — Data-Scarce Demand Basis (wording tweak)

**Title (keep):** Data-Scarce Demand Basis — JICA + 15-Minute Manual Counts

**Body bullets (replace / refine):**

- Constraint: no rich continuous sensor archive for the corridor.
- Volume / modal basis: JICA (2021) PCU-oriented corridor total (**35,100 PCU/day** ≈ **35,188 veh/day**).
- Local calibration templates: 15-minute vehicle counts by scenario / time band (class mix: car 45%, moto 35%, jeepney 12%, bus 5%, bicycle 3%).
- Synthetic scenarios in SUMO: off-peak / normal / peak bands for controlled tests.

**Validation Path (keep structure, refine labels):**

- **GEH:** simulated vs JICA-anchored / count-template flows (target GEH &lt; 5)
- **MAPE:** relative volume error (target MAPE &lt; 10% excellent; 10–20% acceptable)
- **Face validity:** SUMO-GUI visual audit of Cebu-like behavior
- **Multi-run KPI statistics** for algorithm comparison (n = 30 matched seeds)

**Pipeline (keep):**  
JICA + 15-min Templates → Demand Model → SUMO Runs → GEH / MAPE → Algorithm KPIs

---

## Slide 13 — Model Credibility (GEH & MAPE) — FILL TABLE

**Title (keep):** Results — Model Credibility (GEH & MAPE)

**Bullets (paste):**

- Demand grounded in **JICA (2021) corridor volume** + **15-minute count templates by time band**.
- **Fixed-time** GEH vs anchored flows: within acceptance (**GEH &lt; 5**) across aggregated bands.
- MAPE: **excellent** off-peak / normal (&lt; 10%); **acceptable** at peak (10–20%) under synthetic calibration.
- Face validity: mixed-traffic behavior (lane change, PUV stopping) visually consistent with Cebu observations.

**Table (replace [Insert] cells):**

| Time Band | GEH (target &lt; 5) | MAPE (target &lt; 10%) |
|-----------|-------------------:|----------------------:|
| Off-peak  | **0.44**            | **5.4%**               |
| Normal    | **0.62**            | **3.5%**               |
| Peak      | **3.03**            | **16.2%**              |

**Footnote under table:**  
*Fixed-time baseline · n = 30 seeds · Cab E1 detectors · Off-peak = avg(offpeak_1, offpeak_2); Normal = avg(normal_1–3); Peak = avg(peak_1, peak_2).*

**Closing line (keep / strengthen):**  
The simulation is credible enough under data scarcity to support algorithm comparison.

**Optional spoken note (not on slide):**  
These are Synthetic Data Verification targets anchored to JICA PCU totals, not independent field loop archives.

---

## Slide 14 — KPI Comparison — FILL TABLE (showcase band)

**Title (keep):** Results — Fixed vs Actuated vs PPO (KPIs)

**Recommended showcase for oral:** `base_normal_1` (school-opening / PPO clear win)

**Subtitle add:**  
Showcase band: **normal_1** · n = **30** matched seeds · warmup excluded

**Table (paste):**

| KPI | Fixed | Actuated | PPO |
|-----|------:|---------:|----:|
| K1 Avg. Vehicle Delay (s) ↓ | **51.0** | 58.2 | **27.2** |
| K3 Throughput (veh/hr) ↑ | 6,556 | 6,425 | **6,581** |
| K5 Stop Frequency (stops/trip) ↓ | 2.48 | 2.70 | **2.36** |

*(K2 / K4 negligible in this band — omit on slide or note “≈ 0”.)*

**Evaluation Protocol (keep):**

- Matched seeds / scenarios across algorithms
- Warmup period excluded from KPI window
- Table 7–style comparative statistics (full 7 bands in written report)

**Bottom claim (REPLACE current PPO-always-wins line):**

> Results are **band-dependent**: in **normal_1**, PPO cuts delay ≈ **47%** vs Fixed (51 → 27 s, p &lt; 0.001). At **AM peak**, Fixed leads on delay and throughput. Full paired tests for all bands are in the report.

---

### Alternate Slide 14 table (if you prefer AM peak honesty)

**Subtitle:** Showcase band: **peak_1** (AM rush) · n = 30

| KPI | Fixed | Actuated | PPO |
|-----|------:|---------:|----:|
| K1 Avg. Vehicle Delay (s) ↓ | **891** | 940 | 1,095 |
| K3 Throughput (veh/hr) ↑ | **9,498** | 8,340 | 8,091 |

---

## Slide 16 — Conclusions (refine 1 bullet)

**Replace:**

~~Verified model credibility with GEH & MAPE against JICA + 15-min counts.~~

**With:**

- Verified model credibility with **GEH & MAPE** under a **JICA-anchored Synthetic Data Verification** protocol (fixed-time: GEH &lt; 5 all aggregated bands; MAPE excellent off-peak/normal).

**Keep other bullets;** update Next Steps if needed:

- ~~Expand seed/scenario coverage~~ → **Done: 30 seeds × 7 bands × 3 algorithms**
- Documentation / paper polishing
- Future: physical pilot remains out of current scope

---

## Quick copy block — Slide 13 numbers only

```
Off-peak | GEH 0.44 | MAPE 5.4%
Normal   | GEH 0.62 | MAPE 3.5%
Peak     | GEH 3.03 | MAPE 16.2%
```

## Quick copy block — Slide 14 (normal_1) only

```
K1 Delay (s):     Fixed 51.0 | Actuated 58.2 | PPO 27.2
K3 Throughput:    Fixed 6556 | Actuated 6425 | PPO 6581
K5 Stops/trip:    Fixed 2.48 | Actuated 2.70 | PPO 2.36
```

---

## Review checklist

- [ ] Slide 13 table filled with Off-peak / Normal / Peak aggregates above  
- [ ] Slide 14 uses **one** showcase band (normal_1 recommended)  
- [ ] Bottom of Slide 14 says **band-dependent**, not “PPO always wins”  
- [ ] Slide 8 / 16 say **templates / Synthetic Data Verification**, not independent field loops (unless you filmed)  
- [ ] Footnote **n = 30** on results slides  

After you edit the PPTX, delete this review file if you do not want it in the repo.

---

# Bayesian / exploratory figures (professor request)

**Where they fit in the deck:** Expand **Slide 11** (Exploratory Bayesian / R) into **2–3 slides**, or insert new slides **after Slide 11**, **before Results (Slide 12)**.

**Important framing (say on every Bayesian slide):**

> Exploratory side analysis — **does NOT replace** official ranking.  
> Official = **GEH/MAPE** (credibility) + **KPI paired tests** (controllers).  
> Bayesian / R plots help explain **congestion structure** (PUV load & time band → high queue occupancy).

---

## Recommended figures (pick these)

### A) Increasing PUV (sensitivity) — Cab bottleneck

**Folder:** `side_quest/r_staging/analysis_talamban_bottleneck/`

| Priority | File | What it shows |
|:--------:|------|----------------|
| **1 (must)** | `TB_10_bn_high_e2_by_scale.png` | BN: P(high E2 queue) rises as PUV scale ↑ |
| **2 (must)** | `TB_02_e2_occupancy_by_scale.png` | E2 occupancy distribution: 1x → 2x → 4x → 8x |
| **3** | `TB_07_mean_occ_bar.png` | Mean E1/E2 occupancy vs PUV scale |
| **4** | `TB_06_puj_vs_e2_occ.png` | More PUJ departures ↔ higher E2 occupancy |
| Optional | `TB_DAG_bottleneck.png` | Learned DAG at Cab (structure sketch) |

### B) All time bands — Cab bottleneck

**Folder:** `side_quest/r_staging/analysis_talamban_timeband/`

| Priority | File | What it shows |
|:--------:|------|----------------|
| **1 (must)** | `TT_10_bn_high_e2_by_timeband.png` | BN: P(high E2) by band (peaks ≈ 1.0) |
| **2 (must)** | `TT_07_mean_occ_bar.png` or `TT_02_e2_occupancy_by_timeband.png` | Occupancy across all 7 bands |
| **3** | `TT_08_e2_by_signal.png` | E2 occupancy × band × signal (fixed/actuated/PPO) |
| **4** | `TT_06_puj_vs_e2_occ.png` | PUJ vs queue, colored by time band |
| Optional | `TT_DAG_timeband.png` | DAG for time-band model |

**Copy images into the PPTX from those folders** (or link Insert → Pictures).

---

## NEW Slide 11A — Increasing PUV (paste-ready)

**Section header:** 研究內容 · RESEARCH CONTENT  
**Title:** Exploratory Bayesian Insight — Increasing PUV Load

**Left / bullets:**

- Sensitivity scenarios: **1x → 2x → 4x → 8x** PUV on `base_normal_1` at **Cab bottleneck**.
- As PUV share rises, **E2 queue occupancy** and **PUJ stop activity** increase.
- Bayesian Network (exploratory): probability of **high E2 occupancy** rises sharply with PUV scale.

**Numbers to say / annotate on chart:**

| PUV scale | Mean E2 occ. | P(high E2) ≈ |
|-----------|-------------:|-------------:|
| 1x baseline | **17%** | **0.18** |
| 2x | **19%** | **0.61** |
| 4x | **27%** | **0.86** |
| 8x | **31%** | **0.70*** |

\*8x may saturate / spill differently (flow drops; still high congestion).

**Figures on slide:** `TB_10_bn_high_e2_by_scale.png` + `TB_02_e2_occupancy_by_scale.png`

**Closing line:**

> Heterogeneous PUV load is a **first-order driver of Cab queue risk** — supports why mixed-traffic fidelity matters before comparing signals.

**Spoken (20 sec):**  
“When we scale PUVs from 1x to 4x, the Bayesian estimate of high queue occupancy at Cab jumps from about 18% to 86%. So jeepney intensity is not a side detail — it shapes congestion at the study bottleneck.”

---

## NEW Slide 11B — All time bands (paste-ready)

**Title:** Exploratory Bayesian Insight — Congestion Across All Time Bands

**Bullets:**

- Same Cab bottleneck, **all 7 study bands** (off-peak → peak).
- Occupancy and BN **P(high E2)** track demand: low at night, extreme at AM/PM peak.
- Controllers still compared later with **KPIs**; this slide shows **when** the corridor is stressed.

**Numbers (annotate):**

| Time band | Mean E2 occ. | P(high E2) ≈ |
|-----------|-------------:|-------------:|
| Off-peak 1 | **8%** | **0.03** |
| Off-peak 2 | **4%** | **≈ 0** |
| Normal 1 | **17%** | **0.02** |
| Normal 2 | **34%** | **0.68** |
| Normal 3 | **28%** | **0.23** |
| Peak 1 (AM) | **55%** | **0.99** |
| Peak 2 (PM) | **57%** | **1.00** |

**Figures on slide:** `TT_10_bn_high_e2_by_timeband.png` + `TT_07_mean_occ_bar.png`

**Closing line:**

> Peak bands are near-certain high-queue regimes at Cab — algorithm KPIs must be read **by band**, not as one global winner.

**Spoken (20 sec):**  
“Across all bands, the Bayesian high-queue probability is near zero off-peak, but about 99% in AM and PM peak. That matches the KPI story: peaks are the hard regime.”

---

## Update existing Slide 11 (shorten + point forward)

**Keep title:** Exploratory Bayesian / R Analysis

**Replace body with:**

- Side track — **not** part of official algorithm ranking.
- Built for professor-oriented BN/R workflows (bnlearn + ggplot).
- Shows structure: **PUV intensity** and **time band** → high occupancy risk at Cab.
- **Next two slides:** (A) increasing PUV sensitivity · (B) all time bands.
- Official ranking remains: **GEH/MAPE** + **KPI paired comparison**.

---

## Optional Slide 11C (only if time) — DAG

**Title:** Learned dependency sketch (Cab)

**Figure:** `TB_DAG_bottleneck.png` or `TT_DAG_timeband.png`

**One sentence:**  
Exploratory structure learning links PUJ / stop activity and occupancy nodes; used for interpretation, not for controller ranking.

---

## What NOT to claim on Bayesian slides

- Do **not** say BN “proves” PPO or actuated is better.
- Do **not** merge BN probabilities into GEH/MAPE tables.
- Do **not** present PUV 8x as a trained PPO case (scaled runs are mainly fixed/actuated sensitivity).

---

## Image paths (absolute)

```
D:\sumo-msit-research\side_quest\r_staging\analysis_talamban_bottleneck\TB_10_bn_high_e2_by_scale.png
D:\sumo-msit-research\side_quest\r_staging\analysis_talamban_bottleneck\TB_02_e2_occupancy_by_scale.png
D:\sumo-msit-research\side_quest\r_staging\analysis_talamban_timeband\TT_10_bn_high_e2_by_timeband.png
D:\sumo-msit-research\side_quest\r_staging\analysis_talamban_timeband\TT_07_mean_occ_bar.png
```

