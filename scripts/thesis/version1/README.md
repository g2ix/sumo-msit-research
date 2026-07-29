# Thesis statistics pipeline — version 1

**Official frequentist analysis** for the thesis (§4.9.2): mean, 95% CI, paired t-test / Wilcoxon over 30 seeds.

- **Read-only** on `data/generated/` — never modifies simulation runs.
- **Writes only** to `data/thesis_stats/version1/`.
- **Separate** from `side_quest/` Bayesian exploratory scripts.

---

## Phase-by-phase workflow

Run **one phase at a time**. Pass `--validate` and fix failures before the next phase.

| Phase | Script | What it does | Output | Validation |
|:-----:|--------|--------------|--------|------------|
| **0** | `phase0_run_index.py` | Scan runs, dedupe by scenario×algo×seed, pairing QA | `phase0_run_index.csv`, completeness matrix, pairing report | Parsing, seed counts, paired triplets |
| **1** | `phase1_extract_kpis.py` | Extract K1–K5 per run from XML | `phase1_kpi_per_run.csv` | Non-zero trips, finite KPIs |
| **2** | `phase2_descriptives.py` | Mean, SD, 95% CI per scenario×algorithm×KPI | `phase2_descriptives.csv` | Minimum n per group |
| **3** | `phase3_paired_tests.py` | Paired tests (RQ1/RQ2) | `phase3_paired_tests.csv` | Minimum pairs, scipy available |
| **4** | `phase4_build_outputs.py` | Markdown tables for thesis | `phase4_tables/*.md` | Tables written |
| **5** | `phase5_extract_geh_mape.py` | GEH + MAPE vs `jica_hourly_flows.csv` | `phase5_geh_mape_*.csv`, `phase5_tables/T5_geh_mape.md` | Bin counts, finite GEH |

Orchestrator: `run_thesis_statistics.py --phase N --validate`

Full end-to-end guide: [`docs/THESIS_FULL_EXECUTION_GUIDE.md`](../../../docs/THESIS_FULL_EXECUTION_GUIDE.md)

---

## Quick start (pilot: one scenario, 5 seeds)

```powershell
cd D:\sumo-msit-research

# Phase 0
python scripts/thesis/version1/phase0_run_index.py `
  --scenario base_normal_1 `
  --seeds 56,57,58,59,60 `
  --ppo-junction cab `
  --ppo-model-tag seed56_final `
  --validate

# Phase 1
python scripts/thesis/version1/phase1_extract_kpis.py --validate

# Phase 2
python scripts/thesis/version1/phase2_descriptives.py --validate --min-n 3

# Phase 3
python scripts/thesis/version1/phase3_paired_tests.py --validate --min-pairs 3

# Phase 4
python scripts/thesis/version1/phase4_build_outputs.py --validate
```

Review `data/thesis_stats/version1/phaseN_validation_report.txt` after each step.

---

## Full thesis design (30 × 3 × 6)

When all runs exist:

```powershell
python scripts/thesis/version1/run_thesis_statistics.py `
  --through 5 `
  --seeds 42-71 `
  --ppo-junction cab `
  --ppo-model-tag seed56_final `
  --junctions cab `
  --require-n 30 `
  --min-n 30 `
  --min-pairs 30 `
  --validate
```

GEH/MAPE alone (after phase 0 index exists):

```powershell
python scripts/thesis/version1/phase5_extract_geh_mape.py `
  --junctions cab `
  --seeds 1-10 `
  --validate
```

---

## Pairing rules

| Rule | Detail |
|------|--------|
| Pairing key | `(scenario_id, demand_seed)` — the seed in the run folder name before the timestamp |
| PPO eval | `…_seed56_final_ppo_60_…` → demand_seed = **60**, model = seed56_final |
| Deduplication | If duplicate scenario×algo×seed folders exist, **latest timestamp** wins |
| PPO filter | `--ppo-junction cab` and `--ppo-model-tag seed56_final` keep one policy version |

---

## KPI extraction notes

| KPI | Source | Offline method |
|-----|--------|----------------|
| K1 AVD | `tripinfo.xml` | `parse_tripinfo_kpis()` (exact) |
| K5 SF | `tripinfo.xml` | same |
| K2 QL | `detectors/e2_*.xml` | `maxJamLengthInVehicles` sampled every 60 s |
| K3 TP | `detectors/e1_*.xml` | `nVehEntered` sum / KPI window hours |
| K4 TCT | `detectors/e2_*.xml` | Queue clear events on 60 s samples |

K2–K4 offline values approximate live `KpiCollector` (document in thesis methods). Optional `kpi_summary.json` in run folders enables future cross-checks.

---

## Output layout

```text
data/thesis_stats/version1/
  phase0_run_index.csv
  phase0_completeness_matrix.csv
  phase0_pairing_report.csv
  phase0_validation_report.txt
  phase1_kpi_per_run.csv
  phase1_validation_report.txt
  phase2_descriptives.csv
  phase3_paired_tests.csv
  phase4_tables/
    T2_descriptives.md
    T3_actuated_vs_fixed.md
    T4_ppo_comparisons.md
  phase4_verdict_matrix.csv
  phase4_summary.md
  phase5_geh_mape_per_bin.csv
  phase5_geh_mape_per_run.csv
  phase5_geh_mape_summary.csv
  phase5_tables/T5_geh_mape.md
  phase5_validation_report.txt
```
