# Exploratory Bayesian Pre-processing (Side Quest)

**Status: exploratory / optional. NOT part of the thesis statistical design.**

The thesis methodology (see `docs/Thesis Proposal Document.md`, §statistical analysis)
is **frequentist**: per-KPI mean + 95% confidence intervals across 30 seeds, paired
t-tests / Wilcoxon, at **15-minute** aggregation, over 30 × 3 × 6 = 540 runs. There is
**no Bayesian Network** in that design.

This side analysis exists only to hand a professor "data that *can* be processed for
Bayesian inference" (probabilistic graphical models, gridlock-state nodes, etc.). It is
fully decoupled from the study:

- **Read-only.** It parses existing run outputs and writes only new `bayes_*` CSVs.
- It does **not** modify SUMO, configs, route building, controllers, or any existing
  analysis script (`build_master_traffic_data.py`, `build_detector_300s_bayes_report.py`, …).
- Running it cannot change simulation results or invalidate any study run.

Script: `scripts/exploratory/build_bayesian_exploratory.py` (stdlib only — no pandas/SUMO deps).

---

## How to run

```text
# one run
python scripts/exploratory/build_bayesian_exploratory.py --run-dir data/generated/<run_id>

# every run that already has summary.xml + detectors/
python scripts/exploratory/build_bayesian_exploratory.py --all-runs

# options
--bin-seconds 300     # default 300 (see E2 caveat below)
--speed-fill nan|zero # how to fill mean speed when no vehicle seen (default nan = empty)
--out-dir <dir>       # override per-run output location
--combined-out <dir>  # cross-run CSV folder (default: data/generated/bayes_exploratory)
```

It uses the **current existing data only**. No re-run of SUMO is required.

---

## Outputs (per run, in the run folder)

| File | One row per | Purpose (Bayesian framing) |
|------|-------------|----------------------------|
| `bayes_junction_group_stats.csv` | junction × functional group × detector class × time bin | Observation nodes: occupancy, speed, counts, jam, congestion level at each controlled junction. |
| `bayes_demand_vs_actual.csv` | vehicle category × type | Latent-vs-observed demand: intended vehicles (from `.rou.xml`) vs completed trips (tripinfo). |
| `bayes_network_summary.csv` | run | Network unrealized-demand totals (loaded / inserted / discarded). |
| `bayes_network_timeseries.csv` | time bin | Gridlock-state series: running, waiting, halting, backlog, throughput, mean speed. |

When more than one run is processed, combined `*_all.csv` versions are written to
`data/generated/bayes_exploratory/` for cross-scenario modelling.

### Functional-group mapping
Detectors are mapped to junction label + functional group from
`config/corridor_config.json → signal_control.detector_groups`
(`group_a_e2`, `group_b_e2`, `kpi_only_e1`, `kpi_only`, `kpi_upstream`,
`campus_entry`, `overflow_reroute`). Detectors not referenced there are grouped under
`UNMAPPED / unmapped` (see caveat 2).

### Unrealized-demand definition (corrected)
Rather than the original `intended − (departed + running)` (which double-counts running
vehicles), this uses SUMO's own accounting from `summary.xml`:
`backlog_not_inserted = loaded − inserted`, plus `discarded`. That is the set of vehicles
the network could not admit — the cleaner gridlock signal.

---

## Known limitations with the CURRENT data (no fix applied yet)

These are **on hold** by request. The script handles them safely today (flags / explicit
missing values), but the underlying data could be richer in future runs.

1. **E2 detectors are 300 s native — 30 s bins are not real for E2.**
   E1 induction loops are `period="1"` and `summary.xml` is 0.5 s, so they aggregate to
   any bin. E2 lane-area detectors are `period="300"`, so a bin smaller than 300 s cannot
   represent genuine sub-interval variation. Default `--bin-seconds` is therefore 300; if
   you force a smaller bin, the `e2_subbin_warning` column is set to 1 on E2 rows.

2. **18 E1 detectors are unmapped.** `signal_control` references E2 (and only a few named
   E1) detectors, so these physically-present E1 loops fall into `UNMAPPED`:
   `e1_cab_a_left/right`, `e1_cab_b_left/right`, `e1_cab_c_left/right`,
   `e1_usc_1_a_left/right`, `e1_usc_1_d_left/right`,
   `e1_usc_2_a_left/right`, `e1_usc_2_b_left/right`,
   `e1_usc_3_b_left/right`, `e1_usc_3_c_left/right`.

3. **`e1_output.xml` / `e2_output.xml` are not used.** Those are full-run network
   `edgedata-output` / `lanedata-output` exports (single interval, sometimes empty). The
   script intentionally reads the named study detectors under `detectors/` instead.

4. **Intended demand from `<flow>` assumes uniform `vehsPerHour` over the band.** PUVs are
   explicit `<vehicle>` departures (counted exactly); private/campus `<flow>` intended
   counts are `vehsPerHour × band_hours`.

---

## Suggested fixes for FUTURE runs (NOT applied now — on hold)

Apply these only when you next regenerate runs and decide the side analysis is worth it.

### Fix A — finer E2 resolution (enables true sub-300 s bins)
In `sumo_assets/detector.add.xml`, lower the E2 `period` on `laneAreaDetector` entries,
e.g. `period="60"` or `period="30"`. Trade-off: larger detector XML and more noise per
interval. Keep E1 at `period="1"`. After this, `--bin-seconds 30`/`60` becomes meaningful
for E2 and `e2_subbin_warning` will clear.

### Fix B — map the remaining E1 detectors
In `config/corridor_config.json → signal_control.detector_groups`, add the 18 unmapped
E1 ids (listed above) to each junction, e.g. under a new `kpi_only_e1` list (purely a
labelling/analysis change — it does not alter gap-out control unless you also wire them
into the actuated logic). This makes every detector resolve to a junction/group instead
of `UNMAPPED`.

### Fix C — time-resolved network meandata
In `sim/builder/sumocfg_builder.py` (currently lines ~281–282):

```python
ET.SubElement(out_el, "edgedata-output", {"value": f"{rel_run}/e1_output.xml"})
ET.SubElement(out_el, "lanedata-output", {"value": f"{rel_run}/e2_output.xml"})
```

These emit a single full-run interval. To get binned network-wide flow/occupancy, instead
add an additional file defining `<edgeData>` / `<laneData>` with an explicit `freq` (e.g.
`freq="300"`). Then `e1_output.xml` / `e2_output.xml` carry per-interval network data that
a future version of this script could fold in.

### Fix D — free-flow speed fill (optional)
The current `--speed-fill` supports `nan` (empty) and `zero`. A true "free-flow speed"
fill needs per-detector lane speed limits read from `sumo_assets/map.net.xml`; that net
lookup is a future enhancement, intentionally left out to keep this script dependency-free.

---

---

## Running the professor's R Bayesian-network analysis (`side_quest/AnalysisRcode.R`)

The professor's R script is the **modeling layer** (EDA + Gaussian/discrete Bayesian
networks + probabilistic inference). It does not read SUMO XML directly — it expects a
scenario/run folder layout with a per-run detector CSV and PUJ stop data. Two helpers wire
it to this repo **without touching `data/generated`**:

### Step 1 — stage the data (Python, read-only on the source)
```text
python scripts/exploratory/stage_for_r_analysis.py --all-runs
```
- Reads only `data/generated/` + `config/corridor_config.json`; writes only under
  `side_quest/r_staging/` (refuses to write inside the source tree).
- Produces, per run: `detector_bayes_300s.csv` (with `interval_start_s`, `e1_flow`,
  `e1_speed`, `e1_occupancy_pct`, `e2_occupancy_pct`, …) and `puj_stops.csv`
  (`vehicle_id`, `depart_time`, `total_stop_duration`), plus a top-level `manifest.csv`.
- Scenario id is derived from the run name (e.g.
  `base_normal_1_puv_scaled2x_fixed_100_…` → `base_normal_1_puv_scaled2x`).

### Step 2 — run the adapted R (original `AnalysisRcode.R` left untouched)
Use `side_quest/AnalysisRcode_adapted.R`. It reads `manifest.csv`, keeps the professor's
EDA / DAG / global-BN / inference logic, and writes all figures + CSVs to
`side_quest/r_staging/analysis_results_v2/`.

```r
# edit staging_root at the top if your repo path differs, then:
Rscript side_quest/AnalysisRcode_adapted.R
```

Required R packages (not installed yet on this machine):
```r
install.packages(c("dplyr","tidyr","ggplot2","patchwork","bnlearn"))
```

### What differs from the original R
- Data source: a `manifest.csv` of staged CSVs instead of a hard-coded
  `D:/MC_AIDS/.../Data_Generated` scenario-folder tree.
- PUJ stops are pre-extracted to CSV (no per-run `xml2` re-parsing).
- Minor robustness only (kept faithful otherwise): `unique()` on quantile breaks to avoid
  "breaks are not unique" when many bins have zero stop duration, zero-variance columns
  dropped before `hc()`, and `tryCatch` around structure learning.

### Caveats for interpretation
- Occupancy fed to the BN is the **network-wide mean of E1 (induction-loop) occupancy**
  per 15-min bin (the R script averages across all detector rows). It is not junction-
  specific; for per-junction occupancy use `bayes_junction_group_stats.csv` instead.
- PUV departures span the whole day while each base run covers one band window, so only
  bins inside a run's window carry both occupancy and PUJ counts.

---

*This document, `scripts/exploratory/build_bayesian_exploratory.py`,
`scripts/exploratory/stage_for_r_analysis.py`, and `side_quest/AnalysisRcode_adapted.R`
are an optional side analysis. Nothing here is required for, or affects, the main thesis
pipeline or the data under `data/generated/`.*
