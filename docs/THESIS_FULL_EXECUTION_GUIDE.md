# Thesis full execution guide

End-to-end workflow: environment setup → simulations → PPO training/eval → per-run reports → **official thesis statistics (v1)** → optional exploratory R analysis.

Related docs:

| Doc | Purpose |
|-----|---------|
| [`EXECUTION_GUIDE.md`](EXECUTION_GUIDE.md) | Day-to-day sim + PPO commands |
| [`GENERATED_SIMULATION_OUTPUTS_GUIDE.md`](GENERATED_SIMULATION_OUTPUTS_GUIDE.md) | Output file meanings |
| [`scripts/thesis/version1/README.md`](../scripts/thesis/version1/README.md) | Phase-by-phase stats pipeline |

---

## 1. Prerequisites

```powershell
cd D:\sumo-msit-research
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
copy config\.env.example config\.env
python -m sim.runner.sim_runner --validate
```

| Component | Version |
|-----------|---------|
| Python | 3.11 |
| SUMO | 1.26.0 |
| PyTorch | CPU build (see `requirements.txt`) |

---

## 2. Study design (what you are running)

### 2.1 Core thesis matrix

| Dimension | Values |
|-----------|--------|
| **Scenarios** (6 time bands) | `base_offpeak_1`, `base_offpeak_2`, `base_normal_1`, `base_normal_2`, `base_normal_3`, `base_peak_1`, `base_peak_2` |
| **Algorithms** | `fixed`, `actuated`, `ppo` |
| **Seeds** | 30 per combo (default `42–71` from scenario JSON) |
| **Total** | 7 × 3 × 30 = **630** if all seven bands; thesis text often cites **6 × 3 × 30 = 540** — align with your adviser which bands are in Chapter IV |

### 2.2 KPIs (Table 7)

| ID | Name | Lower is better? |
|----|------|------------------|
| K1 | Average vehicle delay (AVD) | Yes |
| K2 | Queue length (QL) | Yes |
| K3 | Throughput (TP, veh/hr) | No |
| K4 | Traffic clearance time (TCT) | Yes |
| K5 | Stop frequency (SF) | Yes |

### 2.3 Fair comparison rules

1. Same **scenario JSON** (clock + KPI window).
2. Same **demand seed** across fixed / actuated / PPO eval.
3. PPO uses **one trained policy** (e.g. `seed56_final`) for all eval seeds.
4. PPO controls **one junction** (default **Cab**); document in thesis.

---

## 3. Running simulations (fixed / actuated)

### 3.1 Single run

```powershell
# Legacy run id (no junction tag)
python -m sim.runner.sim_runner --scenario base_peak_1 --algorithm fixed --seed 56
python -m sim.runner.sim_runner --scenario base_peak_1 --algorithm actuated --seed 56

# Junction-tagged run id (recommended for multi-junction studies)
python -m sim.runner.sim_runner --scenario base_peak_1 --algorithm fixed --seed 56 --junction cab
python -m sim.runner.sim_runner --scenario base_peak_1 --algorithm actuated --seed 56 --junction cab
```

### 3.2 Batch — one scenario, 30 seeds, both baselines

```powershell
python -m sim.runner.batch_runner `
  --scenario base_peak_1 `
  --algorithm fixed `
  --algorithm actuated `
  --seeds 42-71 `
  --junction cab `
  --continue-on-error
```

### 3.3 Batch — all core scenarios (plan first)

```powershell
$scenarios = @(
  "base_offpeak_1","base_offpeak_2","base_normal_1",
  "base_normal_2","base_normal_3","base_peak_1","base_peak_2"
)
foreach ($s in $scenarios) {
  python -m sim.runner.batch_runner --scenario $s --algorithm fixed --algorithm actuated --dry-run
}
```

Remove `--dry-run` when ready. Run **one scenario at a time** if disk/time constrained.

### 3.4 Sensitivity scenarios (PUV scaling)

```powershell
python -m sim.runner.batch_runner --scenario base_normal_1_puv_scaled2x --algorithm fixed --algorithm actuated --seeds 56-60
python -m sim.runner.batch_runner --scenario base_normal_1_puv_scaled4x --algorithm fixed --algorithm actuated --seeds 56-60
python -m sim.runner.batch_runner --scenario base_normal_1_puv_scaled8x --algorithm fixed --algorithm actuated --seeds 56-60
```

These are **not** in the default thesis v1 scenario list; add `--scenarios` explicitly if included in your chapter.

### 3.5 Full-day scenario (face validity)

```powershell
python -m sim.runner.sim_runner --scenario scenario_combined --algorithm fixed --seed 56 --gui
```

Use for SUMO-GUI / video comparison — **not** the 30-seed inferential design.

---

## 4. PPO training

### 4.1 Cab junction (primary)

```powershell
python -m sim.envs.cab_junction_env --scenario base_normal_1 --seed 56
python -m sim.train.train_ppo_cab --smoke --seed 56
python -m sim.train.train_ppo_cab --pilot --scenario base_normal_1 --seed 56 --tensorboard
python -m sim.train.train_ppo_cab --full --scenario base_normal_1 --seed 56 --tensorboard
```

Artifacts: `data/models/ppo_cab/ppo_*_seed56_*_final.zip` and matching `*_vecnormalize.pkl`.

### 4.2 Other junctions (USC1 / USC2 / USC3)

```powershell
python -m sim.train.train_ppo_junction --junction usc2 --pilot --scenario base_normal_1 --seed 56 --tensorboard
python -m sim.train.train_ppo_junction --junction usc1 --pilot --scenario base_normal_1 --seed 56 --tensorboard
```

Models under `data/models/ppo_usc2/`, `data/models/ppo_usc1/`, etc.

---

## 5. PPO evaluation (thesis rollouts)

Must match **same seeds** as fixed/actuated batches.

### 5.1 Cab policy

```powershell
python -m sim.eval.eval_ppo_cab `
  --model data/models/ppo_cab/ppo_cab_ppo_base_normal_1_seed56_final.zip `
  --scenario base_peak_1 `
  --seeds 42-71 `
  --junction cab
```

Run id pattern: `base_peak_1_cab_seed56_final_ppo_<eval_seed>_<ts>`.

### 5.2 USC2 / USC1 policies

```powershell
python -m sim.eval.eval_ppo_junction `
  --junction usc2 `
  --model data/models/ppo_usc2/ppo_usc2_ppo_base_normal_1_seed56_1782226158600_final.zip `
  --scenario base_peak_1 `
  --seeds 42-71
```

Adjust `--model` to your actual checkpoint path (printed at end of training).

### 5.3 One scenario × 5 seeds (pilot)

```powershell
python -m sim.eval.eval_ppo_cab `
  --model data/models/ppo_cab/ppo_cab_ppo_base_normal_1_seed56_final.zip `
  --scenario base_normal_1 `
  --seeds 56,57,58,59,60
```

---

## 6. Per-run CSV reports (optional, non-thesis)

Does **not** replace thesis stats. Useful for spatial/detector exploration.

```powershell
python scripts/build_all_reports.py --run-dir data/generated/<run_id>
```

Writes `master_traffic_data.csv`, `detector_300s_bayesian_report.csv`, etc. **into** the run folder.

---

## 7. Official thesis statistics (version 1)

**Location:** `scripts/thesis/version1/`  
**Output:** `data/thesis_stats/version1/`  
**Read-only** on `data/generated/`.

### 7.1 Step-by-step (recommended)

#### Phase 0 — Index and pairing

```powershell
python scripts/thesis/version1/phase0_run_index.py `
  --scenarios base_normal_1 `
  --seeds 56,57,58,59,60 `
  --ppo-junction cab `
  --ppo-model-tag seed56_final `
  --validate
```

**What it does:** Finds run folders, dedupes by scenario×algorithm×seed, builds pairing matrix.

**Verify before Phase 1:**

- Open `phase0_completeness_matrix.csv` — each algorithm should show `n_complete` = expected seed count.
- Open `phase0_pairing_report.csv` — `is_paired_triplet=1` for each seed.
- Read `phase0_validation_report.txt` — all `PASS`.

---

#### Phase 1 — KPI extraction

```powershell
python scripts/thesis/version1/phase1_extract_kpis.py --validate
```

**What it does:** One row per run with K1–K5 from `tripinfo.xml` + `detectors/`.

**Verify:**

- `trip_count` > 0 for all rows.
- Spot-check one run: compare `k1_avd` to manual mean of `waitingTime` in `tripinfo.xml` (KPI window).
- `phase1_validation_report.txt` — all `PASS`.

---

#### Phase 2 — Descriptives

```powershell
python scripts/thesis/version1/phase2_descriptives.py --validate --min-n 5
```

**What it does:** Mean, SD, 95% CI per scenario×algorithm×KPI.

**Verify:**

- Pick one cell; confirm mean matches Excel `AVERAGE()` over seeds in `phase1_kpi_per_run.csv`.

---

#### Phase 3 — Paired tests

```powershell
python scripts/thesis/version1/phase3_paired_tests.py --validate --min-pairs 5
```

**What it does:** RQ1 (actuated vs fixed), RQ2 (ppo vs fixed, ppo vs actuated).

**Verify:**

- `n_pairs` matches number of paired seeds.
- Review `better_algorithm` direction makes sense for delay/throughput.

---

#### Phase 4 — Tables

```powershell
python scripts/thesis/version1/phase4_build_outputs.py --validate
```

**What it does:** Markdown tables in `phase4_tables/` for thesis paste-up.

---

### 7.2 Full orchestrator (all phases)

```powershell
python scripts/thesis/version1/run_thesis_statistics.py `
  --through 4 `
  --seeds 42-71 `
  --ppo-junction cab `
  --ppo-model-tag seed56_final `
  --require-n 30 `
  --validate
```

### 7.3 Variations

| Goal | Flags |
|------|-------|
| One scenario only | `--scenarios base_peak_1` on phase 0 / orchestrator |
| Pilot seeds | `--seeds 56,57,58,59,60` |
| USC2 PPO instead of Cab | `--ppo-junction usc2` + matching `--ppo-model-tag` |
| Include PUV sensitivity | `--scenarios base_normal_1_puv_scaled2x,...` |
| Dry-run index only | `phase0_run_index.py --dry-run` |
| Incomplete runs visible | `phase0_run_index.py --include-incomplete` |

---

## 8. Exploratory analysis (optional, not thesis inferential)

```powershell
python scripts/exploratory/stage_for_r_analysis.py --all-runs
Rscript side_quest/AnalysisRcode_adapted.R
Rscript side_quest/AnalysisRcode_perjunction.R
Rscript side_quest/AnalysisRcode_talamban_bottleneck.R
```

See [`BAYESIAN_EXPLORATORY_ANALYSIS.md`](BAYESIAN_EXPLORATORY_ANALYSIS.md).

---

## 9. Future work (not yet automated)

| Item | Status |
|------|--------|
| V1 GEH vs JICA | `phase5_extract_geh_mape.py` (needs `data/validation/jica_hourly_flows.csv`) |
| V2 MAPE | Same as V1 (phase 5) |
| V3 Video manual counts | Field data + script TBD |
| V5 Face validity checklist | Qualitative; use `scenario_combined` + GUI |
| `kpi_summary.json` per run | Optional runner enhancement for audit |

---

## 10. Recommended execution order

```mermaid
flowchart TD
    A[Validate environment] --> B[Batch fixed + actuated per scenario]
    B --> C[Train PPO once per junction policy]
    C --> D[Eval PPO on same seeds]
    D --> E[Optional build_all_reports per run]
    E --> F[Thesis stats phase 0]
    F --> G{Validation PASS?}
    G -->|No| B
    G -->|Yes| H[Phase 1 KPI extract]
    H --> I[Phase 2 descriptives]
    I --> J[Phase 3 paired tests]
    J --> K[Phase 4 tables]
    K --> L[Optional R exploratory]
```

---

## 11. Troubleshooting

| Symptom | Check |
|---------|-------|
| Phase 0 finds 0 runs | `--runs-root` points to `data/generated`; folders have `tripinfo.xml` + `detectors/` |
| PPO runs missing from index | `--ppo-model-tag` must match eval run ids; try without filter to see tags |
| Unpaired seeds | Re-run missing algorithm for that seed |
| Phase 1 trip_count=0 | Wrong KPI window or failed sim — check `summary.xml` |
| Phase 3 low n_pairs | Incomplete batch — see `phase0_completeness_matrix.csv` |

---

## 12. CLI quick reference

| Task | Command |
|------|---------|
| Validate SUMO | `python -m sim.runner.sim_runner --validate` |
| Fixed/actuated batch | `python -m sim.runner.batch_runner --scenario <id> --algorithm fixed --algorithm actuated` |
| PPO train Cab | `python -m sim.train.train_ppo_cab --pilot --seed 56 --tensorboard` |
| PPO eval | `python -m sim.eval.eval_ppo_cab --model <path>.zip --scenario <id> --seeds 42-71` |
| Per-run CSVs | `python scripts/build_all_reports.py --run-dir data/generated/<run_id>` |
| Thesis phase 0 | `python scripts/thesis/version1/phase0_run_index.py --validate` |
| Thesis all phases | `python scripts/thesis/version1/run_thesis_statistics.py --through 4 --validate` |
