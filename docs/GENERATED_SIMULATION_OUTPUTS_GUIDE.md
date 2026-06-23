# Guide to Generated SUMO Run Outputs

This document explains **what each generated file represents**, how it relates to the **simulation setup** (scenario, time window, signal algorithm), and how to interpret results for research or review. It is intended for advisors or collaborators who need to understand the **data products** without reading the full codebase.

For how to run simulations and produce these outputs, see [`EXECUTION_GUIDE.md`](EXECUTION_GUIDE.md).

---

## 1. What constitutes one “run”?

A **run** is one execution of the SUMO microsimulation with fixed inputs:

| Aspect | Source | Notes |
|:-------|:-------|:------|
| Network | `sumo_assets/map.net.xml` | Used for **fixed** and **ppo** runs |
| Network (actuated) | `sumo_assets/map2.net.xml` | Preferred for **actuated** when present; falls back to `map.net.xml` |
| Demand & routes | `config/corridor_config.json` + `config/scenarios/<id>.json` | Built per run by `RouteBuilder` |
| Simulation clock | Scenario JSON: `sumo_begin`, `sumo_end`, `step_length` | e.g. `base_peak_1.json` |
| Randomness | Integer **seed** | Reproducible vehicle / pedestrian sampling |
| Signal logic | `fixed`, `actuated`, or `ppo` | See algorithm column below |

`SimRunner` / `eval_ppo_cab` record the network path used as `sumo_net_path` in the run summary JSON.

| Algorithm | Who controls signals | Network file |
|:----------|:---------------------|:-------------|
| `fixed` | All TLS — static net programs | `map.net.xml` |
| `actuated` | Study TLS — gap-out via TraCI | `map2.net.xml` (if present) |
| `ppo` | **Cab TLS only** — PPO policy; others static | `map.net.xml` |

### Run folder layout

Each run is stored under:

```text
data/generated/<run_id>/
```

**`run_id` naming pattern:**

```text
<scenario_id>_<algorithm>_<seed>_<timestamp_ms>
```

| Example `run_id` | Scenario | Algorithm | Seed |
|:-----------------|:---------|:----------|:-----|
| `base_peak_1_actuated_42_1777805574352` | `base_peak_1` | actuated | 42 |
| `scenario_combined_fixed_42_1777792757849` | `scenario_combined` | fixed | 42 |
| `base_normal_1_ppo_56_1781570802347` | `base_normal_1` | ppo | 56 |

The **timestamp** suffix (`<timestamp_ms>`) makes each execution unique so outputs are never overwritten.

---

## 2. Scenarios and time bands

| Scenario ID | Time band | Typical use |
|:------------|:----------|:------------|
| `base_offpeak_1` | Off-peak 1 | Low-demand window |
| `base_offpeak_2` | Off-peak 2 | Low-demand window |
| `base_normal_1` | Normal 1 (05:00–06:30) | Default PPO scenario; school-opening |
| `base_normal_2` | Normal 2 | Midday / shoulder |
| `base_normal_3` | Normal 3 | Midday / shoulder |
| `base_peak_1` | Peak 1 | Morning-style peak |
| `base_peak_2` | Peak 2 | Afternoon-style peak |
| `scenario_combined` | Full study horizon | All bands stitched in one run |

Each `base_*` scenario = **one time band’s** demand and clock window. `scenario_combined` is for face-validity or full-corridor behaviour — not the same statistical design as per-band `base_*` runs.

---

## 3. Files inside `data/generated/<run_id>/`

### 3.1 Native SUMO outputs (XML)

Written **directly by SUMO** during the run (paths set in the generated `.sumocfg`).

| File | Granularity | Contains | Best for |
|:-----|:------------|:---------|:---------|
| `summary.xml` | Per simulation step | Inserted, running, waiting, arrived, collisions, teleports; mean speed, waiting time, travel time | **Primary time series**; network-level trends |
| `tripinfo.xml` | Per completed trip | Departure, arrival, duration, waiting time, route length, vehicle type | Trip-level stats; mean travel time |
| `e1_output.xml` | Network-wide edgedata | Whole-network edge means (often **one interval** for full run) | Spatial CSVs (`e1_by_edge.csv`) |
| `e2_output.xml` | Network-wide lanedata | Whole-network lane means (same reporting as E1 export) | Spatial CSVs (`e2_by_lane.csv`) |

**Important:** `e1_output.xml` / `e2_output.xml` are **global sumocfg exports**, not the **named study detectors** in Section 3.2. Post-processing may **replicate** one network-wide mean into every time bin — see `e1_e2_aggregation` in Section 4.1.

### 3.2 Study corridor detectors (named E1 / E2)

Point and corridor locations are defined in `sumo_assets/detector.add.xml`. Each run gets a **run-scoped** copy:

| Path | Detector type | Native interval | Contains |
|:-----|:--------------|:----------------|:---------|
| `detector_run.add.xml` | Config only | — | Detector defs with `file=` pointing into this run’s folder |
| `detectors/e1_*.xml` | Induction loop (E1) | **1 s** (`period="1"`) | Flow, occupancy, speed, vehicle counts per second |
| `detectors/e2_*.xml` | Lane-area (E2) | **300 s** (`period="300"`) | Occupancy, speed, vehicle counts per 5-min block |

Use `detectors/` for **specific corridor segments** (detector ids contain `cab`, `usc`, etc.) — not whole-network means.

### 3.3 Other run artifacts

| File | Purpose |
|:-----|:--------|
| `<run_id>.sumocfg` | SUMO config: inputs, time window, step length, output paths |
| `<run_id>.rou.xml` | Vehicle flows and route definitions for this run |
| `<run_id>_demand_supplement.rou.xml` | Supplemental routes (e.g. persons), merged at execution |
| `<run_id>.sumo.log` | SUMO stderr/log — useful when TraCI disconnects |

---

## 4. CSV reports (after `scripts/build_all_reports.py`)

Regenerate from existing XML — **no need to re-run SUMO**:

```text
python scripts/build_all_reports.py --run-dir data/generated/<run_id>
```

### 4.0 Report files at a glance

| CSV file | Source XML | Time binning | Spatial scope |
|:---------|:-----------|:-------------|:--------------|
| `master_traffic_data.csv` | `summary.xml`, `tripinfo.xml`, `e1/e2_output.xml` | 900 s (15 min) default | Network-level |
| `e1_by_edge.csv` | `e1_output.xml` | Per export interval | Per edge |
| `e2_by_lane.csv` | `e2_output.xml` | Per export interval | Per lane |
| `detector_300s_bayesian_report.csv` | `detectors/e1_*.xml`, `detectors/e2_*.xml` | Re-binned to 300 s | Named study detectors |
| `detector_intervals_long.csv` | `detectors/*.xml` | Native SUMO intervals | Named study detectors |
| `global_comparison.csv` | Derived from multiple runs | One row per run | Cross-run summary |

### 4.1 `master_traffic_data.csv`

**Purpose:** Regular time bins for dashboards and congestion labelling.

**Main inputs:** `summary.xml` (binned), `tripinfo.xml` (trip counts and mean duration per bin), optional multi-interval edgedata from `e1_output.xml`.

| Column | Type | Meaning |
|:-------|:-----|:--------|
| `interval_start_s` | int | Bin start (simulation seconds) |
| `interval_end_s` | int | Bin end (simulation seconds) |
| `traffic_volume_inserted` | float | Vehicles inserted in bin (from `summary.xml`) |
| `throughput_arrived_delta` | float | Vehicles arrived in bin |
| `e1_mean_flow` | float | Network edgedata flow — see aggregation note below |
| `e1_mean_occ` | float | Network edgedata occupancy (fraction) |
| `e2_mean_flow` | float | Network lanedata flow |
| `e2_mean_occ` | float | Network lanedata occupancy (fraction) |
| `congestion_level` | string | `Low` / `Moderate` / `High` from occupancy thresholds |
| `e1_e2_aggregation` | string | How E1/E2 values were derived — see table below |
| `e1_interval_detail` | string | Parser diagnostic (e.g. missing file) |
| `e2_interval_detail` | string | Parser diagnostic |

**Congestion thresholds** (occupancy fraction = SUMO percent ÷ 100):

| Level | Occupancy range |
|:------|:----------------|
| Low | &lt; 0.10 |
| Moderate | 0.10 – 0.30 |
| High | &gt; 0.30 |

**`e1_e2_aggregation` values:**

| Value | Meaning | Interpretation caution |
|:------|:--------|:-----------------------|
| `per_interval_edgedata` | Multiple edgedata intervals aligned to bins | E1/E2 columns vary over time within the run |
| `network_mean_replicated` | Single full-run edgedata interval repeated every bin | **Common in this repo** — do not treat E1/E2 as time-varying unless SUMO output frequency is changed |

### 4.2 `e1_by_edge.csv` and `e2_by_lane.csv`

| File | One row per | Enriched with | Use case |
|:-----|:------------|:--------------|:---------|
| `e1_by_edge.csv` | Network edge | Edge type, junction ids, study detector names | Map **where** network-wide flow/occupancy sits |
| `e2_by_lane.csv` | Network lane | Lane metadata, detector overlap | Lane-level spatial breakdown |

Not the same as per-second study loops in `detectors/` — these come from global `e1_output.xml` / `e2_output.xml`.

### 4.3 `detector_300s_bayesian_report.csv`

| Property | Value |
|:---------|:------|
| Detectors included | Study E1/E2 only (`detectors/e1_*.xml`, `detectors/e2_*.xml`) |
| Bin size | **300 s** (E1 fine series averaged into 300 s bins) |
| Use case | Congestion / Bayesian-style workflows |

For **native SUMO intervals unchanged**, use `detector_intervals_long.csv` or raw XML in `detectors/`.

### 4.4 `detector_intervals_long.csv`

| Property | Value |
|:---------|:------|
| Granularity | One row per `<interval>` in each detector file |
| Re-binning | **None** — direct flatten of SUMO output |
| Interval length | Per detector `period` in `detector.add.xml` (E1: 1 s, E2: 300 s) |
| Use case | Fine-grained detector analysis; export to long-format tools |

### 4.5 `global_comparison.csv`

Written when `build_master_traffic_data.py` is run with `--runs` listing multiple run directories.

| Row type | Contents |
|:---------|:---------|
| Per-run row | Mean travel time, total collisions, total arrived, trip count, single-interval E1/E2 flag |
| `ACROSS_RUNS_MEAN` | Mean of numeric columns across listed runs (optional) |
| `ACROSS_RUNS_STD` | Std dev across listed runs (optional) |

A single-run invocation may write **one data row** only (no mean/std block).

---

## 5. Comparing algorithms or scenarios

| Comparison | Hold constant | Vary | What it isolates |
|:-----------|:--------------|:-----|:-----------------|
| Control policy | Scenario + seed | `fixed` vs `actuated` vs `ppo` | Effect of signal algorithm on same demand |
| Time of day | Algorithm + seed | Scenario (`base_peak_1` vs `base_normal_2`) | Demand / clock window effects |
| Spatial detail | Run folder | File choice | See table below |

| Analysis goal | Recommended file |
|:--------------|:-----------------|
| Corridor KPIs with full spatial + temporal detail | `detector_intervals_long.csv` or raw `detectors/*.xml` |
| Standardized 15-min network narrative | `master_traffic_data.csv` |
| Cross-run summary statistics | `global_comparison.csv` |
| Cab / USC site-specific metrics | `detectors/e2_cab_*.xml`, `detectors/e2_usc_*.xml` |

**Warmup vs KPI window:** KPI collection starts at `kpi_collection_begin` in the scenario JSON. Data before that is warmup — exclude it when comparing to thesis KPI definitions.

---

## 6. Regenerating reports without re-running SUMO

If XML outputs already exist under `data/generated/<run_id>/`, reports can be rebuilt anytime.

| Script | Primary output | Command |
|:-------|:---------------|:--------|
| All reports | Full CSV set | `python scripts/build_all_reports.py --run-dir data/generated/<run_id>` |
| Master traffic only | `master_traffic_data.csv` | `python scripts/build_master_traffic_data.py --run-dir ...` |
| Detector 300 s report | `detector_300s_bayesian_report.csv` | `python scripts/build_detector_300s_bayes_report.py --run-dir ...` |
| Detector long format | `detector_intervals_long.csv` | `python scripts/export_detector_intervals_csv.py --run-dir ...` |

---

## 7. Quick reference — all outputs

| Location | Format | Time resolution | Spatial scope | Typical use |
|:---------|:-------|:----------------|:--------------|:------------|
| `summary.xml` | XML | Per step | Network | Time series, validation |
| `tripinfo.xml` | XML | Per trip | Per vehicle | Travel time, completion rate |
| `e1_output.xml` | XML | Per export interval | Whole network (edges) | Network means; feeds `e1_by_edge.csv` |
| `e2_output.xml` | XML | Per export interval | Whole network (lanes) | Network means; feeds `e2_by_lane.csv` |
| `detectors/e1_*.xml` | XML | 1 s | Named detector | Fine-grained loop data |
| `detectors/e2_*.xml` | XML | 300 s | Named detector | Lane-area occupancy series |
| `master_traffic_data.csv` | CSV | 15 min bins | Network | Dashboards, congestion level |
| `e1_by_edge.csv` | CSV | Per export interval | Per edge | Spatial congestion map |
| `e2_by_lane.csv` | CSV | Per export interval | Per lane | Lane-level spatial breakdown |
| `detector_300s_bayesian_report.csv` | CSV | 300 s bins | Study detectors | Aggregated detector metrics |
| `detector_intervals_long.csv` | CSV | Native intervals | Study detectors | Raw interval tables |
| `global_comparison.csv` | CSV | Per run | Cross-run | Multi-run comparison |

---

## 8. Related documentation

| Document | Contents |
|:---------|:---------|
| [`EXECUTION_GUIDE.md`](EXECUTION_GUIDE.md) | How to run simulations, train PPO, and generate outputs |
| [`TROUBLESHOOTING_ACTUATED_TRACI.md`](TROUBLESHOOTING_ACTUATED_TRACI.md) | `FatalTraCIError` diagnosis; reading `<run_id>.sumo.log` |
| [`ACTUATED_FIXED_BASELINE_SPEC.md`](ACTUATED_FIXED_BASELINE_SPEC.md) | Fixed vs actuated signal logic |

---

*Aligned with `SimRunner`, `SumoCfgBuilder`, `eval_ppo_cab`, and `scripts/build_all_reports.py`. For exact column sets, refer to CSV headers and the scripts that emit them.*
