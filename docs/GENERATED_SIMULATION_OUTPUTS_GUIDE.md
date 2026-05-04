# Guide to Generated SUMO Run Outputs

This document explains **what each generated file represents**, how it relates to the **simulation setup** (scenario, time window, signal algorithm), and how to interpret results for research or review. It is intended for advisors or collaborators who need to understand the **data products** without reading the full codebase.

---

## 1. What constitutes one “run”?

A **run** is one execution of the SUMO microsimulation with a fixed:

| Aspect | Where it comes from |
|--------|---------------------|
| **Network** | `sumo_assets/map.net.xml` for **fixed** runs; `sumo_assets/map2.net.xml` for **actuated** runs (when present). `SimRunner` records the path used as `sumo_net_path` in the run summary JSON. |
| **Demand and routes** | Built from `config/corridor_config.json` and scenario JSON under `config/scenarios/` |
| **Simulation clock** | `sumo_begin`, `sumo_end`, `step_length` in the scenario file (e.g. `base_peak_1.json`) |
| **Randomness** | Integer **seed** (reproducible vehicle / pedestrian sampling) |
| **Signal logic** | **`fixed`** (fixed-time programs in the network) vs **`actuated`** (TraCI-driven adaptive logic in this repo) |

Each run is stored under:

```text
data/generated/<run_id>/
```

**Run folder name (`run_id`)** usually encodes:

```text
<scenario_id>_<algorithm>_<seed>_<timestamp_ms>
```

**Examples:**

- `base_peak_1_actuated_42_1777805574352` — morning peak band, actuated control, seed 42.  
- `scenario_combined_fixed_42_1777792757849` — full-day combined scenario, fixed-time, seed 42.

The **timestamp** suffix makes each execution unique so outputs are never overwritten by the next run.

---

## 2. Scenarios and “time bands”

| Pattern | Meaning |
|---------|---------|
| `base_offpeak_1`, `base_offpeak_2` | Off-peak windows (different times of day) |
| `base_normal_1`, `base_normal_2`, `base_normal_3` | Midday / shoulder-type windows |
| `base_peak_1`, `base_peak_2` | Peak windows (AM / PM style split in config) |
| `scenario_combined` | **Entire study horizon** in one continuous simulation (all bands stitched; see that scenario’s `notes` in JSON) |

Each `base_*` scenario corresponds to **one time band’s** demand and clock window. The **combined** scenario is for face-validity or full-corridor behavior, not necessarily the same statistical design as the per-band base runs.

---

## 3. Files inside `data/generated/<run_id>/`

### 3.1 Native SUMO outputs (XML)

These are written **directly by SUMO** during the run (paths set in the generated `.sumocfg`).

| File | Role |
|------|------|
| **`summary.xml`** | One **`<step>`** per simulation step (or aggregated step, depending on SUMO settings): network-level counts (inserted, running, waiting, arrived, collisions, teleports), mean speed relative to speed limit, mean waiting time, mean travel time, etc. **Primary time series** for post-processing. |
| **`tripinfo.xml`** | One **`<tripinfo>`** per completed vehicle trip: departure time, arrival time, duration, waiting time, route length, vehicle type, etc. Used for **trip-level** statistics and mean travel time over all trips. |
| **`e1_output.xml`** | **Network-wide edgedata** (SUMO “E1-style” export in this project: edgedata / meandata). Often a **single interval over the full run** unless the simulation is configured for shorter edgedata intervals. |
| **`e2_output.xml`** | **Network-wide lanedata** (lane-level means over the same reporting structure as E1 export). |

**Important distinction:** `e1_output.xml` / `e2_output.xml` here are **global exports from the sumocfg**, not the same as the **named study detectors** in the next section. The post-processing script labels this situation when it **replicates** one network-wide mean into every time bin (see `e1_e2_aggregation` in Section 4).

### 3.2 Study corridor detectors (named E1 / E2)

For **point and corridor study locations**, the project uses **`sumo_assets/detector.add.xml`** (induction loops and lane-area detectors). For each run, the build step emits a **run-scoped** copy:

| Path | Role |
|------|------|
| **`detector_run.add.xml`** | Same detector definitions as the template, but each detector’s **`file=`** attribute points under **this run’s** folder so outputs are not shared across runs. |
| **`detectors/e1_*.xml`** | **Induction loop** outputs: typically **one `<interval>` per second** (`period="1"` in the template) with flow, occupancy, speed, vehicle counts, etc. **Raw, not re-binned** by our tools. |
| **`detectors/e2_*.xml`** | **Lane-area detector** outputs: in the current template, **`period="300"`** seconds is common, so each `<interval>` is a **five-minute** SUMO reporting block (native to the detector definition, not an extra average added by our CSV scripts). |

These files are the right place to look for **specific corridor segments** (naming such as `cab`, `usc` in the detector id) rather than whole-network means.

### 3.3 Other artifacts in `data/generated/`

| Artifact | Role |
|----------|------|
| **`<run_id>.sumocfg`** | SUMO configuration for that run (inputs, time, step length, output paths). |
| **`<run_id>.rou.xml`** | Vehicle flows and related route definitions for that run. |
| **`<run_id>_demand_supplement.rou.xml`** | Supplemental routes (e.g. persons) when used, merged into the main route file for execution. |

---

## 4. CSV reports (after `scripts/build_all_reports.py`)

Running:

```text
python scripts/build_all_reports.py --run-dir data/generated/<run_id>
```

regenerates analysis CSVs **from the XML already in that folder**. Typical outputs:

### 4.1 `master_traffic_data.csv`

**Purpose:** Regular **time bins** (default **900 s = 15 minutes**) for quick dashboards and congestion labeling.

**Main inputs:** `summary.xml` (binned), `tripinfo.xml` (trip counts and mean duration per bin), and optionally multi-interval edgedata if present in `e1_output.xml`.

**Notable columns:**

| Column | Meaning |
|--------|---------|
| `interval_start_s` / `interval_end_s` | Simulation time window for that row (seconds). |
| `traffic_volume_inserted` / `throughput_arrived_delta` | Vehicles inserted / arrived (from summary), expressed per bin as implemented in the script. |
| `e1_mean_flow`, `e1_mean_occ` | From edgedata when **multiple** edgedata intervals exist; otherwise **one network mean repeated** every bin (see below). |
| `e2_mean_flow`, `e2_mean_occ` | Same logic for lanedata. |
| `congestion_level` | **Low / Moderate / High** from occupancy **fraction** (SUMO percent divided by 100), thresholds **0.1** and **0.3**. |
| `e1_e2_aggregation` | **`per_interval_edgedata`** if edgedata had several intervals aligned to bins; **`network_mean_replicated`** if the run only had a **single** full-simulation edgedata interval (common in this repo). |
| `e1_interval_detail`, `e2_interval_detail` | Short diagnostic strings from parsing (e.g. missing file). |

If `e1_e2_aggregation` is `network_mean_replicated`, **do not** interpret E1/E2 columns as varying over time within the run unless you change SUMO’s edgedata/lanedata output frequency.

### 4.2 `e1_by_edge.csv` and `e2_by_lane.csv`

**Purpose:** **Spatial disaggregation** of the **network** edgedata/lanedata in `e1_output.xml` / `e2_output.xml`: one row per **edge** or per **lane**, enriched with network metadata (edge type, junction ids, optional study detector names that touch that edge/lane).

**Use case:** Maps or tables of **which parts of the network** carried flow or occupancy in the export interval—not the same as the per-second study loops in `detectors/`.

### 4.3 `detector_300s_bayesian_report.csv`

**Purpose:** **Study detectors only** (`detectors/e1_*.xml`, `detectors/e2_*.xml`), aligned to **300 s** bins for congestion / Bayesian-style workflows.

**Caveat:** Fine (e.g. 1 s) E1 series are **averaged** into 300 s bins in this script. For **every native SUMO interval unchanged**, use `detector_intervals_long.csv` or the raw XML in `detectors/`.

### 4.4 `detector_intervals_long.csv`

**Purpose:** **One row per `<interval>`** in each study detector file under `detectors/`, with attributes as columns. **No 300 s re-binning**—this is a direct flattening of SUMO’s own reporting intervals (subject to each detector’s `period` in `detector.add.xml`).

**Use case:** Fine-grained analysis of specific detector locations, or exporting to tools that expect long-format event or interval data.

### 4.5 `data/generated/global_comparison.csv`

**Purpose:** When `build_master_traffic_data.py` is run with **`--runs` listing multiple run directories**, it appends one **summary row per run** (mean travel time from tripinfo, total collisions, total arrived, trip count, flag for single-interval E1/E2). Optional trailing rows **`ACROSS_RUNS_MEAN`** and **`ACROSS_RUNS_STD`** summarize numeric columns across those runs.

A single-run invocation may still write this file with **one data row** (plus no mean/std block if only one run).

---

## 5. How this supports comparing algorithms or scenarios

- **Same seed + same scenario**, different **`algorithm`** (`fixed` vs `actuated`): isolates the effect of the control policy for that demand slice.  
- **Same algorithm**, different **scenario** (`base_peak_1` vs `base_normal_2`): isolates **time-of-day demand** and clock window.  
- **`detector_intervals_long.csv`** or raw **`detectors/*.xml`**: strongest **spatial and temporal detail** for corridor KPIs.  
- **`master_traffic_data.csv`**: best for **standardized time bins** and network-level narrative, with the caveat about **`network_mean_replicated`** for E1/E2.

---

## 6. Regenerating reports without re-running SUMO

If XML outputs already exist under `data/generated/<run_id>/`, reports can be rebuilt anytime:

```text
python scripts/build_all_reports.py --run-dir data/generated/<run_id>
```

Individual pieces can also be run separately (see `scripts/build_master_traffic_data.py`, `scripts/build_detector_300s_bayes_report.py`, `scripts/export_detector_intervals_csv.py`).

---

## 7. Quick reference table

| Location | Content type | Typical use |
|----------|----------------|-------------|
| `summary.xml` | Per-step network state | Time series, validation |
| `tripinfo.xml` | Per-trip outcomes | Travel time, completion |
| `e1_output.xml`, `e2_output.xml` | Network edgedata/lanedata | Whole-network means; spatial CSVs |
| `detectors/e1_*.xml`, `e2_*.xml` | Named detectors | Corridor / site-specific series |
| `master_traffic_data.csv` | Binned dashboard | Trends, congestion level |
| `e1_by_edge.csv`, `e2_by_lane.csv` | Spatial network export | Where congestion sits on the graph |
| `detector_300s_bayesian_report.csv` | Study detectors, 300 s | Aggregated detector metrics |
| `detector_intervals_long.csv` | Study detectors, native intervals | Raw interval-level tables |
| `global_comparison.csv` | Cross-run rollups | Compare multiple runs at a glance |

---

For **actuated TraCI disconnects** (`FatalTraCIError`) and how to read `data/generated/<run_id>.sumo.log`, see `docs/TROUBLESHOOTING_ACTUATED_TRACI.md`.

*Document version aligned with the repository’s `SimRunner`, `SumoCfgBuilder`, and `scripts/build_all_reports.py` workflow. For exact column sets, refer to the CSV headers and the scripts that emit them.*
