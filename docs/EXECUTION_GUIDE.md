# talamban_sim — Execution Guide

This guide explains how to set up the project, run SUMO simulations (fixed-time and actuated), train and evaluate the **PPO reinforcement-learning controller** at the **Cab (Talamban bottleneck) junction**, and post-process outputs for analysis.

For what each output file means, see [`GENERATED_SIMULATION_OUTPUTS_GUIDE.md`](GENERATED_SIMULATION_OUTPUTS_GUIDE.md). For actuated TraCI disconnects, see [`TROUBLESHOOTING_ACTUATED_TRACI.md`](TROUBLESHOOTING_ACTUATED_TRACI.md).

---

## 1. Prerequisites

| Component | Required version | Notes |
|:----------|:-----------------|:------|
| Python | 3.11 | Virtual environment recommended |
| SUMO | 1.26.0 | Eclipse SUMO |
| OS | Windows / Linux / macOS | Native execution only — no Docker |

### 1.1 Install SUMO

Install Eclipse SUMO 1.26.0 and set **one** of the following:

| Method | What to set | Example |
|:-------|:------------|:--------|
| Install root | `SUMO_HOME` in `config/.env` | `C:\Program Files (x86)\Eclipse\Sumo\` |
| System PATH | `sumo` / `sumo.exe` on PATH | Optional `SUMO_BINARY=sumo` |

### 1.2 Python environment

From the repository root:

```powershell
cd D:\sumo-msit-research
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
```

`requirements.txt` pins **CPU-only PyTorch** (`torch==2.5.1+cpu`) for stable-baselines3 on Windows.

### 1.3 Environment file

Copy the example and edit paths if needed:

```powershell
copy config\.env.example config\.env
```

| Variable | Default | Purpose |
|:---------|:--------|:--------|
| `SUMO_HOME` | *(unset)* | SUMO install root; used to find `bin/sumo` |
| `SUMO_BINARY` | `sumo` | CLI binary name when not using `SUMO_HOME` |
| `SUMO_GUI_BINARY` | `sumo-gui` | GUI binary for `--gui` runs |
| `SUMO_GENERATED_DIR` | `data/generated` | Default folder for run outputs |

---

## 2. Validate the environment

Always run this before your first simulation or after changing SUMO paths:

```powershell
python -m sim.runner.sim_runner --validate
```

This checks SUMO, required `sumo_assets/`, JSON configs, writable `data/` folders, and TraCI import. Exit code `0` means all checks passed.

---

## 3. Project layout (execution-relevant)

```text
config/
  corridor_config.json      # Authoritative corridor / detector / signal config
  scenarios/*.json          # Simulation time windows, seeds, demand bands
  demand/*.json             # Demand volumes per scenario
sumo_assets/
  map.net.xml               # Network for fixed + PPO runs
  map2.net.xml              # Optional; actuated runs prefer this when present
  detector.add.xml          # Study E1/E2 detectors
sim/
  runner/sim_runner.py      # Single fixed/actuated simulation
  runner/batch_runner.py    # Batch over seeds / algorithms
  train/train_ppo_cab.py    # PPO training (Cab junction)
  eval/eval_ppo_cab.py      # PPO policy rollout + KPIs
  envs/cab_junction_env.py  # Gymnasium env used during training
data/
  generated/                # Run outputs (XML, detectors, CSVs)
  models/ppo_cab/           # Trained models, checkpoints, VecNormalize stats
scripts/
  build_all_reports.py      # Regenerate CSV reports from existing XML
  exploratory/stage_for_r_analysis.py  # Stage runs for R analysis
```

---

## 4. Scenarios

Scenarios live in `config/scenarios/`. Each JSON defines the simulation clock, warmup, KPI window, demand multiplier, and default seed range.

| Scenario ID | Time band | Typical use |
|:------------|:----------|:------------|
| `base_offpeak_1` | Off-peak 1 | Low-demand baseline |
| `base_offpeak_2` | Off-peak 2 | Low-demand baseline |
| `base_normal_1` | Normal 1 (05:00–06:30) | **Default for PPO**; school-opening context |
| `base_normal_2` | Normal 2 | Midday / shoulder |
| `base_normal_3` | Normal 3 | Midday / shoulder |
| `base_peak_1` | Peak 1 | Morning-style peak |
| `base_peak_2` | Peak 2 | Afternoon-style peak |
| `scenario_combined` | Full horizon | Entire study day in one run |
| `base_normal_1_puv_scaled2x` | Normal 1 | PUV demand ×2 sensitivity |
| `base_normal_1_puv_scaled4x` | Normal 1 | PUV demand ×4 sensitivity |
| `base_normal_1_puv_scaled8x` | Normal 1 | PUV demand ×8 sensitivity |

Override the default with `--scenario <id>` on any runner or PPO command.

**Key fields in `base_normal_1.json`:**

| Field | Value (example) | Meaning |
|:------|:----------------|:--------|
| `sumo_begin` | `17701` | Simulation start (seconds) |
| `sumo_end` | `23400` | Simulation end (seconds) |
| `kpi_collection_begin` | `18001` | Warmup ends; KPIs and PPO reward start here |
| `step_length` | `0.5` | SUMO step size (seconds) |
| `seed_range_start` | `42` | First default batch seed |
| `seed_count` | `30` | Number of default batch replicates (42–71) |

---

## 5. Running simulations (fixed / actuated)

### 5.1 Single run

```powershell
# Fixed-time baseline (static net programs)
python -m sim.runner.sim_runner --scenario base_normal_1 --algorithm fixed --seed 56

# Actuated gap-out control (TraCI-driven; uses map2.net.xml when available)
python -m sim.runner.sim_runner --scenario base_normal_1 --algorithm actuated --seed 56
```

**`sim_runner` CLI flags:**

| Flag | Default | What it does |
|:-----|:--------|:-------------|
| `--scenario` | *(required)* | Scenario id, e.g. `base_normal_1` |
| `--algorithm` | *(required)* | `fixed` or `actuated` |
| `--seed` | `42` | Demand / RNG seed for this replicate |
| `--gui` | off | Launch `sumo-gui` instead of headless `sumo` |
| `--no-traci` | off | Run SUMO without TraCI — **fixed only** |
| `--port` | `8813` | TraCI remote port |
| `--demand-multiplier` | `1.0` | Extra demand scaling on top of scenario JSON |
| `--output-dir` | `data/generated` | Where run folders are written |

Each successful run creates a folder:

```text
data/generated/<scenario>_<algorithm>_<seed>_<timestamp_ms>/
```

Example: `base_normal_1_fixed_56_1780837731592`

### 5.2 Batch runs (multiple seeds / algorithms)

```powershell
# All seeds from scenario JSON (e.g. 42..71 for base_normal_1)
python -m sim.runner.batch_runner --scenario base_normal_1 --algorithm fixed

# Compare fixed vs actuated on the same seeds
python -m sim.runner.batch_runner --scenario base_normal_1 --algorithm fixed --algorithm actuated

# Explicit seed list
python -m sim.runner.batch_runner --scenario base_normal_1 --algorithm actuated --seeds 56,57,58,59,60

# Plan only (no SUMO)
python -m sim.runner.batch_runner --scenario base_peak_1 --algorithm fixed --dry-run
```

**`batch_runner` CLI flags** (inherits `sim_runner` flags above, plus):

| Flag | Default | What it does |
|:-----|:--------|:-------------|
| `--seeds` | from scenario JSON | Comma-separated list, e.g. `56,57,58` |
| `--seed-start` | `seed_range_start` in JSON | First seed when not using `--seeds` |
| `--seed-count` | `seed_count` in JSON | Number of consecutive seeds |
| `--algorithm` | `fixed` | Repeat flag for multiple algorithms |
| `--continue-on-error` | off | Keep going after a failed replicate |
| `--dry-run` | off | Print planned runs only; do not execute SUMO |
| `--manifest` | auto under `data/generated/` | Path for batch summary JSON |

---

## 6. Post-processing and evaluation reports

Reports are built **from existing run XML** — no need to re-run SUMO.

```powershell
# All standard CSVs for one run
python scripts/build_all_reports.py --run-dir data/generated/<run_id>

# Stage runs for R analysis (read-only from data/generated; writes to side_quest/r_staging/)
python scripts/exploratory/stage_for_r_analysis.py --run-dir data/generated/<run_id>
python scripts/exploratory/stage_for_r_analysis.py --all-runs
```

See [`GENERATED_SIMULATION_OUTPUTS_GUIDE.md`](GENERATED_SIMULATION_OUTPUTS_GUIDE.md) for `master_traffic_data.csv`, detector reports, and comparison tables.

---

## 7. PPO at the Cab junction (overview)

**Algorithm 3** controls **one traffic signal only**: the **Cab / Talamban bottleneck** TLS (`cluster_1111307407_323632095` in `corridor_config.json`). All other junctions keep static net timing.

| Setting | Value |
|:--------|:------|
| Controlled junction | Cab (Talamban bottleneck) — TLS resolved from `e2_cab_*` detectors |
| Other junctions | Static net programs (`FixedTimeController` monitors them) |
| Network file | `map.net.xml` (same as fixed baseline) |
| Observation space | 15-dim vector from six E2 Cab detectors (queue, occupancy, counts) |
| Action space | Continuous green target, **10–60 seconds** |
| Reward | `-Δwaiting − 0.5·Δqueue`, scaled; zero during warmup |
| Reward active from | `kpi_collection_begin` (after warmup) |
| Decision interval | Every **2.5 s** of simulation time |

**Code modules:**

| File | Used for | Entry point |
|:-----|:---------|:------------|
| `sim/envs/cab_junction_env.py` | Training (Gymnasium env) | `python -m sim.envs.cab_junction_env` |
| `sim/algorithms/ppo_cab_controller.py` | Evaluation rollouts (TraCI) | Imported by `eval_ppo_cab` |
| `sim/train/train_ppo_cab.py` | PPO training | `python -m sim.train.train_ppo_cab` |
| `sim/eval/eval_ppo_cab.py` | Policy rollout + KPIs | `python -m sim.eval.eval_ppo_cab` |

PPO run folders use algorithm label `ppo`:

```text
data/generated/<scenario>_ppo_<seed>_<timestamp_ms>/
```

Example: `base_normal_1_ppo_56_1781570802347`

---

## 8. PPO training

Training uses `CabJunctionEnv` + stable-baselines3 PPO with `VecNormalize` on observations and rewards.

### 8.1 Training presets

| Preset flag | Timesteps | When to use |
|:------------|----------:|:------------|
| `--smoke` | 500 | Dev / CI sanity check |
| `--pilot` | 200,000 | Phase 1 training (default if no preset) |
| `--full` | 500,000 | After pilot gates pass in TensorBoard |
| *(none)* | 200,000 | Same as `--pilot` |

**Gate before `--full`:** rising `ep_rew_mean` and `explained_variance > 0.1` in TensorBoard.

```powershell
# Smoke
python -m sim.train.train_ppo_cab --smoke --seed 56

# Pilot (recommended start)
python -m sim.train.train_ppo_cab --pilot --scenario base_normal_1 --seed 56 --tensorboard

# Full (after gates)
python -m sim.train.train_ppo_cab --full --scenario base_normal_1 --seed 56 --tensorboard
```

### 8.2 Training CLI flags

| Flag | Default | What it does |
|:-----|:--------|:-------------|
| `--scenario` | `base_normal_1` | Scenario id for the training env |
| `--seed` | `42` | Training RNG seed |
| `--timesteps` | `200000` | Override step count (preset flags take priority) |
| `--port` | `8814` | TraCI port for the training env |
| `--model-dir` | `data/models/ppo_cab` | Checkpoints, final model, logs |
| `--save-freq` | `20000` | Checkpoint interval in steps (`0` = disable) |
| `--tensorboard` | off | Write logs to `data/models/ppo_cab/tensorboard/` |

### 8.3 Training outputs

Default root: `data/models/ppo_cab/`

Each training invocation gets a **unique run id** (timestamp suffix) so the same `--seed` never overwrites a prior run:

```text
ppo_<scenario>_seed<seed>_<timestamp_ms>
```

| Output | Filename pattern | Example |
|:-------|:-----------------|:--------|
| Final model | `<run_id>_final.zip` | `ppo_base_normal_1_seed56_1781509512987_final.zip` |
| VecNormalize stats | `<run_id>_vecnormalize.pkl` | `ppo_base_normal_1_seed56_1781509512987_vecnormalize.pkl` |
| Checkpoints | `checkpoints/<run_id>_<N>_steps.zip` | `checkpoints/ppo_base_normal_1_seed56_1781509512987_200000_steps.zip` |
| Episode log | `logs/<run_id>/monitor.csv` | `logs/ppo_base_normal_1_seed56_1781509512987/monitor.csv` |
| TensorBoard | `tensorboard/<run_id>/` | Per-run subfolder when `--tensorboard` is set |

The CLI prints `Training run id: ...` at start — use that path for `--model` in eval.

### 8.4 Smoke-test the environment (no training)

```powershell
python -m sim.envs.cab_junction_env --scenario base_normal_1 --seed 56
```

Runs `reset → one random step → close` to verify TraCI and observation shape.

### 8.5 PyTorch on Windows

If training fails with DLL errors, reinstall CPU PyTorch:

```powershell
pip uninstall torch torchvision torchaudio -y
pip install torch==2.5.1+cpu --index-url https://download.pytorch.org/whl/cpu
```

Also install Microsoft Visual C++ Redistributable 2015–2022 (x64).

---

## 9. PPO evaluation (rollout on Cab junction)

Evaluation loads a saved `.zip` model and runs a **full SimRunner-compatible** rollout: same warmup, KPI window, detector outputs, and summary XML as fixed/actuated runs. Only the **Cab TLS** is driven by the policy.

### 9.1 Single seed

```powershell
python -m sim.eval.eval_ppo_cab `
  --model data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip `
  --scenario base_normal_1 `
  --seed 56
```

VecNormalize stats are auto-detected beside the model (`*_vecnormalize.pkl`). Pass explicitly if needed:

```powershell
python -m sim.eval.eval_ppo_cab `
  --model data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip `
  --vecnormalize data/models/ppo_cab/ppo_base_normal_1_seed56_vecnormalize.pkl `
  --seed 56
```

### 9.2 Multiple seeds (thesis replicates)

```powershell
# Comma-separated (PowerShell: one line)
python -m sim.eval.eval_ppo_cab --model data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip --seeds 56,57,58,59,60

# Repeated --seed flags
python -m sim.eval.eval_ppo_cab --model data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip --seed 56 --seed 57 --seed 58
```

### 9.3 Eval CLI flags

| Flag | Default | What it does |
|:-----|:--------|:-------------|
| `--model` | *(required)* | Path to `.zip` model (final or checkpoint) |
| `--scenario` | `base_normal_1` | Scenario id for the rollout |
| `--seed` / `--seeds` | `56` | One or more demand seeds (`--seeds 56,57,58` or repeat `--seed`) |
| `--vecnormalize` | auto-detect beside model | Path to `*_vecnormalize.pkl` from training |
| `--smoke` | off | Short KPI window (+120 s after `kpi_collection_begin`) |
| `--stochastic` | off | Stochastic policy; default is deterministic |
| `--strict-sanity` | off | Fail if mean E1 occupancy &lt; 35% |
| `--port` | `8815` | TraCI port (offset per seed in batch) |
| `--output-dir` | `data/generated` | Where run folders are written |

### 9.4 Evaluate a checkpoint (not just final model)

```powershell
python -m sim.eval.eval_ppo_cab `
  --model data/models/ppo_cab/checkpoints/ppo_base_normal_1_seed56_200000_steps.zip `
  --vecnormalize data/models/ppo_cab/ppo_base_normal_1_seed56_vecnormalize.pkl `
  --scenario base_normal_1 `
  --seeds 56,57,58
```

Checkpoints do not follow the `*_final.zip` naming convention — pass `--vecnormalize` explicitly when auto-detection fails.

---

## 10. Full PPO workflow (end to end)

Recommended sequence from zero to comparable thesis runs:

```mermaid
flowchart TD
    A[Validate environment] --> B[Smoke-test CabJunctionEnv]
    B --> C[Pilot train 200k steps]
    C --> D{TensorBoard gates OK?}
    D -->|No| C
    D -->|Yes| E[Full train 500k steps]
    E --> F[Eval on seed replicates]
    F --> G[Build reports + stage for R]
    G --> H[Compare vs fixed / actuated batches]
```

### Step-by-step commands

```powershell
# 1. Environment
python -m sim.runner.sim_runner --validate

# 2. Env smoke test
python -m sim.envs.cab_junction_env --scenario base_normal_1 --seed 56

# 3. Short training smoke
python -m sim.train.train_ppo_cab --smoke --seed 56

# 4. Pilot training (watch TensorBoard)
python -m sim.train.train_ppo_cab --pilot --scenario base_normal_1 --seed 56 --tensorboard

# 5. Full training (after pilot gates)
python -m sim.train.train_ppo_cab --full --scenario base_normal_1 --seed 56 --tensorboard

# 6. Quick eval smoke
python -m sim.eval.eval_ppo_cab --model data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip --smoke --seed 56

# 7. Full eval replicates (match fixed/actuated seed set)
python -m sim.eval.eval_ppo_cab `
  --model data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip `
  --scenario base_normal_1 `
  --seeds 56,57,58,59,60

# 8. Baseline batches for comparison (same scenario + seeds)
python -m sim.runner.batch_runner --scenario base_normal_1 --algorithm fixed --seeds 56,57,58,59,60
python -m sim.runner.batch_runner --scenario base_normal_1 --algorithm actuated --seeds 56,57,58,59,60

# 9. Reports per run
python scripts/build_all_reports.py --run-dir data/generated/<ppo_run_id>

# 10. Stage all runs for R
python scripts/exploratory/stage_for_r_analysis.py --all-runs
```

### Comparing algorithms fairly

Use the **same scenario**, **same demand seed**, and **same KPI window**:

| Algorithm | Example run folder | Who controls signals |
|:----------|:-------------------|:---------------------|
| `fixed` | `base_normal_1_fixed_56_<ts>` | All TLS — static net programs |
| `actuated` | `base_normal_1_actuated_56_<ts>` | Study TLS — gap-out via TraCI |
| `ppo` | `base_normal_1_ppo_56_<ts>` | **Cab TLS only** — PPO policy; others static |

| Phase | Simulation time | What is recorded |
|:------|:----------------|:-----------------|
| Warmup | `sumo_begin` → `kpi_collection_begin` | Vehicles load; PPO reward = 0 |
| KPI window | `kpi_collection_begin` → `sumo_end` | KPIs collected; PPO controls Cab TLS |

---

## 11. CLI quick reference

| Task | Module | Command |
|:-----|:-------|:--------|
| Validate setup | `sim.runner.sim_runner` | `python -m sim.runner.sim_runner --validate` |
| One fixed run | `sim.runner.sim_runner` | `python -m sim.runner.sim_runner --scenario <id> --algorithm fixed --seed <n>` |
| One actuated run | `sim.runner.sim_runner` | `python -m sim.runner.sim_runner --scenario <id> --algorithm actuated --seed <n>` |
| Batch runs | `sim.runner.batch_runner` | `python -m sim.runner.batch_runner --scenario <id> --algorithm fixed --seeds 56,57,58` |
| PPO smoke train | `sim.train.train_ppo_cab` | `python -m sim.train.train_ppo_cab --smoke` |
| PPO pilot train | `sim.train.train_ppo_cab` | `python -m sim.train.train_ppo_cab --pilot --seed 56 --tensorboard` |
| PPO full train | `sim.train.train_ppo_cab` | `python -m sim.train.train_ppo_cab --full --seed 56 --tensorboard` |
| PPO env test | `sim.envs.cab_junction_env` | `python -m sim.envs.cab_junction_env --seed 56` |
| PPO eval | `sim.eval.eval_ppo_cab` | `python -m sim.eval.eval_ppo_cab --model <path>.zip --seeds 56,57,58` |
| Build CSV reports | `scripts/build_all_reports.py` | `python scripts/build_all_reports.py --run-dir data/generated/<run_id>` |
| Stage for R | `scripts/exploratory/stage_for_r_analysis.py` | `python scripts/exploratory/stage_for_r_analysis.py --all-runs` |

---

## 12. Troubleshooting

| Symptom | Likely cause | Fix |
|:--------|:-------------|:----|
| SUMO not found | `SUMO_HOME` or PATH not set | Set `SUMO_HOME` in `config/.env` or add `sumo` to PATH |
| `FatalTraCIError` on actuated | TraCI disconnect mid-run | See [`TROUBLESHOOTING_ACTUATED_TRACI.md`](TROUBLESHOOTING_ACTUATED_TRACI.md); try `fixed --no-traci` to isolate network issues |
| PyTorch DLL error (Windows) | Wrong torch build or missing VC++ runtime | Reinstall CPU torch (Section 8.5); install VC++ Redistributable 2015–2022 x64 |
| VecNormalize warning on eval | `.pkl` missing or wrong path | Use the `*_vecnormalize.pkl` saved during training; pass `--vecnormalize` explicitly |
| Low occupancy sanity fail | Demand too low or wrong seed | Use `--strict-sanity` only when debugging; verify scenario and seed |
| Port already in use | Multiple runs on same port | Training `8814`, eval `8815`, sim_runner `8813` — change `--port` |

---

## 13. Related documentation

| Document | Contents |
|:---------|:---------|
| [`GENERATED_SIMULATION_OUTPUTS_GUIDE.md`](GENERATED_SIMULATION_OUTPUTS_GUIDE.md) | Output files and CSV columns |
| [`TROUBLESHOOTING_ACTUATED_TRACI.md`](TROUBLESHOOTING_ACTUATED_TRACI.md) | TraCI disconnect diagnosis |
| [`ACTUATED_FIXED_BASELINE_SPEC.md`](ACTUATED_FIXED_BASELINE_SPEC.md) | Fixed vs actuated signal logic |
| [`BOTTLENECK_JUNCTION_SIGNAL_COMPARISON.md`](BOTTLENECK_JUNCTION_SIGNAL_COMPARISON.md) | Cab junction study context |

---

*Aligned with `sim.runner.sim_runner`, `sim.runner.batch_runner`, `sim.train.train_ppo_cab`, `sim.eval.eval_ppo_cab`, and `sim.envs.cab_junction_env` as of the current repository state.*
