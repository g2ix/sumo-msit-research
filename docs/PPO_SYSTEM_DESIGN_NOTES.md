# PPO System Design Notes — talamban_sim (Cab Junction)

> **Scope:** Algorithm 3 — Proximal Policy Optimization for single-junction traffic signal control at the Cab / Talamban bottleneck TLS (`cluster_1111307407_323632095`).
>
> **Stack:** SUMO 1.26 + TraCI · Gymnasium · stable-baselines3 · PyTorch 2.5 (CPU) · custom env (not sumo-rl).

---

## Document map

| Phase | What happens | Primary modules |
|:------|:-------------|:----------------|
| **Before training** | Demand sources, MDP design, env wiring, SB3 policy init | `config/`, `sim/envs/`, `sim/builder/` |
| **During training** | Rollout → GAE → clipped PPO updates | `sim/train/train_ppo_cab.py` |
| **After training** | Deterministic eval, KPI rollouts, artifact handoff | `sim/eval/eval_ppo_cab.py` |

---

# Phase 1 — Before Training (Architecture & Pre-training)

## 1.1 Project directory structure (Cursor workspace)

```
sumo-msit-research/
├── config/
│   ├── corridor_config.json          # TLS ids, detector groups, demand (authoritative)
│   ├── demand/
│   │   └── 02_base_normal_1.json     # Volume totals for default training scenario
│   └── scenarios/
│       └── base_normal_1.json        # Default training scenario (sumo_begin/end, step_length)
├── sumo_assets/
│   └── map.net.xml                   # Network for training + eval + fixed baseline
├── sim/
│   ├── envs/
│   │   ├── junction_env.py           # TlsJunctionEnv (Gymnasium MDP)
│   │   └── cab_junction_env.py       # Cab-only alias
│   ├── algorithms/
│   │   ├── ppo_junction_controller.py  # TraCI actuation + obs/reward
│   │   ├── ppo_junction_profile.py     # Per-junction detector layout
│   │   └── ppo_cab_constants.py        # Cab E2/E1 ids, obs dim, reward scale
│   ├── train/
│   │   ├── train_ppo_cab.py          # SB3 PPO entry point
│   │   └── ppo_training_utils.py       # VecNormalize load/save, obs normalization
│   └── eval/
│       ├── eval_ppo_cab.py           # Production KPI rollout CLI
│       └── eval_ppo_junction.py      # Core evaluator (TraCI loop + KPI collector)
├── data/
│   ├── models/ppo_cab/               # Artifacts (gitignored in prod)
│   │   ├── ppo_cab_ppo_base_normal_1_seed56_final.zip
│   │   ├── ppo_cab_ppo_base_normal_1_seed56_vecnormalize.pkl
│   │   ├── checkpoints/
│   │   ├── logs/<run_id>/monitor.csv
│   │   └── tensorboard/
│   └── generated/                    # Training episode SUMO folders (ephemeral)
└── docs/
    └── PPO_SYSTEM_DESIGN_NOTES.md    # This file
```

### Pre-training checklist

```
[ ] SUMO_HOME / sumo on PATH
[ ] pip install -r requirements.txt  (+ PyTorch CPU wheel on Windows)
[ ] Scenario JSON valid (step_length, kpi_collection_begin, sumo_end)
[ ] E2 Cab detectors present in sumo_assets/detector.add.xml
[ ] Smoke: python -m sim.envs.cab_junction_env --scenario base_normal_1
[ ] Smoke: python -m sim.train.train_ppo_cab --smoke
```

---

## 1.2 Training data sources

PPO training does **not** consume a pre-built ML dataset (no CSV/Parquet of states and actions). Data is **generated online** on every `env.reset()`: SUMO microsimulation produces `(obs, action, reward)` tuples; stable-baselines3 stores them in an **in-memory rollout buffer** (2048 steps), then discards them after each PPO update.

### What is and is not persisted

| Persisted artifact | Contents | Training data? |
|:-------------------|:---------|:---------------|
| `*_final.zip` | Actor + Critic weights | Policy parameters only |
| `*_vecnormalize.pkl` | Obs/reward running mean/var | Normalization stats |
| `logs/<run_id>/monitor.csv` | Episode return, length | Aggregate metrics only |
| `data/generated/ppo_cab_<scenario>_<seed>_<ts>/` | Ephemeral `.rou.xml`, SUMO logs | Per-episode sim output (optional audit) |
| SB3 `RolloutBuffer` | `(s, a, r, log π, V, done)` | **In RAM only** — not saved to disk |

### Configuration inputs (the “dataset specification”)

Default training command uses **`base_normal_1`** and a single **`--seed`** (e.g. 56 for `ppo_cab_ppo_base_normal_1_seed56_final.zip`):

```powershell
python -m sim.train.train_ppo_cab --scenario base_normal_1 --seed 56 --pilot
```

Four config layers define what traffic enters each episode:

```
config/scenarios/base_normal_1.json     ──► clock, warmup, step_length, active_routes
config/demand/02_base_normal_1.json     ──► volume totals for time_band normal_1
config/corridor_config.json             ──► routes, PUV, TAZ, vtypes, detectors, bands
sumo_assets/map.net.xml                 ──► network geometry + static tlLogic
```

#### Scenario clock (`config/scenarios/base_normal_1.json`)

| Field | Value (default training) | Role |
|:------|-------------------------:|:-----|
| `time_band_id` | `normal_1` | 05:00–06:30 band (school opening) |
| `sumo_begin` / `sumo_end` | 17701 → 23400 | Full episode horizon (~1.6 h sim) |
| `kpi_collection_begin` | 18001 | 300 s warmup; PPO control + reward start here |
| `warmup_source_band` | `offpeak_1` | Documented warmup context (school closed) |
| `step_length` | 0.5 s | SUMO micro-step size |
| `active_routes` | 4 corridor PUV routes | Which PUV lines receive flows |
| `demand_multiplier` | 1.0 | Global scale (sensitivity scenarios use >1) |

#### Volume totals (`config/demand/02_base_normal_1.json`)

Demand JSON stem maps via `SCENARIO_ID_MAP` in `sim/builder/demand_parser.py` (`base_normal_1` → `02_base_normal_1`).

Example corridor totals over `horizon_seconds: 5400`:

| Route | Sample volumes (count / 1.5 h) |
|:------|:-------------------------------|
| `talamban_to_center` | 200 passenger, 150 motorcycle, … |
| `center_to_talamban` | 200 passenger, 150 motorcycle, … |
| `macro_composition` | Rules for TAZ micro-trip allocation |
| `pedestrians.persons_total` | 800 |
| `derived_vehicle_rules.bicycles` | ~1% of fleet |

`build_corridor_private_demand_volumes()` converts counts → **veh/h** for the scenario’s `time_band_id` and feeds `RouteBuilder`.

#### Corridor topology (`config/corridor_config.json`)

Authoritative for everything not in the demand JSON:

- Private route edges and PUV routes / stop lists per time band
- Vehicle types (referenced via `sumo_assets/vtypes.add.xml`)
- Cab E2/E1 detector IDs (observation + sanity checks)
- TAZ gates, campus flows, bottleneck VSS schedules
- Bus stop conditional logic (bs_8, bs_14) — static during training; `PuvStopManager` handles stochastic mid-block PUV stops

#### Network

Training resolves net via `sumo_net_path_for_algorithm(project_root, "fixed")` → **`map.net.xml`** (`map2.net.xml` is optional and unused when absent).

### Four demand layers → one `.rou.xml` per episode

On each `CabJunctionEnv.reset()`, `RouteBuilder.build()` + `DemandParser.build_supplement_routes_xml()` merge:

| Layer | Source | Contents |
|:------|:-------|:---------|
| **1 — Corridor private** | `flows_main_corridors` + `RouteBuilder` | Cars, motorcycles, vans, coasters on macro routes |
| **2 — TAZ micro** | `macro_composition` rules | OD trips between `taz_0` … `taz_16` |
| **3 — Bicycles** | `derived_vehicle_rules` | ~1% of total vehicles |
| **4 — Pedestrians** | `pedestrians` block | Walk + bus boarding (`include_persons=True` in supplement) |

Plus from `RouteBuilder`:

- PUV `<flow>` elements (traditional / modern / bus) on `active_routes`
- Campus / turning-movement trips from `corridor_config.turning_movement_demand`
- Copied `bus_stop.add.xml` and generated `vss.add.xml`

RNG: `numpy.random.default_rng(run_seed)` where `run_seed` = training `--seed`. Same seed → reproducible demand XML; exploration still comes from policy sampling and SUMO dynamics.

### Episode build pipeline (training)

```
train_ppo_cab --seed N
        │
        ▼
CabJunctionEnv.reset()
        │
        ├─► RouteBuilder(scenario=base_normal_1, run_seed=N)  →  *.rou.xml
        ├─► DemandParser.build_supplement_routes_xml(include_persons=True)
        ├─► SumoCfgBuilder(map.net.xml, begin/end from scenario JSON)
        └─► traci.start()  →  SUMO live microsimulation
        │
        ▼
warmup (t < kpi_collection_begin): static Cab tlLogic, reward = 0
        │
        ▼
PPO active (t ≥ kpi_collection_begin): obs/reward from JunctionPpoController
        │
        ▼
SB3 collects transitions until n_steps=2048 → PPO update → repeat
```

Implementation: `sim/envs/junction_env.py` (`_build_and_start_sumo`), `sim/builder/route_builder.py`, `sim/builder/demand_parser.py`.

### What the agent learns from (not raw JSON)

The policy never sees demand files directly — only **simulation feedback**:

| Signal | Source |
|:-------|:-------|
| Observation (15-d) | E2 queue/count at Cab, phase, elapsed green, normalized clock |
| Action | Continuous green target ∈ [10, 60] s |
| Reward | `-Δ(waiting_time) - 0.5·Δ(mean_queue)` per 2.5 s decision step |
| Stochasticity | Gaussian policy sample, SUMO car-following, PUV stochastic stops, demand depart jitter |

### Training vs evaluation data scope

| | Training | Evaluation |
|:--|:---------|:-------------|
| Scenario | **`base_normal_1` only** (default) | All core scenarios (`base_offpeak_*`, `base_normal_*`, `base_peak_*`, …) |
| Demand seed | Training `--seed` (e.g. 56) | Eval `--seeds` (e.g. 71–75) — demand RNG, not policy weights |
| Builders / network | Same pipeline, `map.net.xml` | Same |
| Policy checkpoint | Learned here | Frozen (`*_final.zip` + `*_vecnormalize.pkl`) |

**Transfer-learning design:** one traffic regime (school-opening normal band) → policy evaluated across all time bands without retraining. Document this explicitly in thesis methodology.

### Demand file index (all scenarios)

| Scenario ID | Demand JSON | Time band |
|:------------|:------------|:----------|
| `base_offpeak_1` | `01_base_offpeak_1.json` | offpeak_1 |
| `base_normal_1` | `02_base_normal_1.json` | normal_1 ← **training default** |
| `base_peak_1` | `03_base_peak_1.json` | peak_1 |
| `base_normal_2` | `04_base_normal_2.json` | normal_2 |
| `base_normal_3` | `05_base_normal_3.json` | normal_3 |
| `base_peak_2` | `06_base_peak_2.json` | peak_2 |
| `base_offpeak_2` | `07_base_offpeak_2.json` | offpeak_2 |
| `scenario_combined` | `08_scenario_combined.json` | all bands stitched |

---

## 1.3 MDP definition (Cab junction)

### Environment interface

| Gymnasium API | Implementation |
|:--------------|:---------------|
| `reset()` | Build routes, start SUMO, return raw obs (SB3 VecNormalize wraps) |
| `step(action)` | One **decision interval** (2.5 s sim time = 5 × 0.5 s micro-steps) |
| `observation_space` | `Box(0, 1, shape=(15,), float32)` |
| `action_space` | `Box(10, 60, shape=(1,), float32)` — continuous green target (seconds) |
| Episode end | `terminated` when `sim_time >= sumo_end`; no `truncated` |

### State space \( \mathcal{S} \) — 15 dimensions (Cab)

All components clipped to \([0, 1]\) before entering the policy.

| Index | Signal | Source | Normalization |
|------:|:-------|:-------|:--------------|
| 0–5 | Queue (halting) per E2 | `e2_cab_{a,b,c}_{left,right}` | ÷ `max_queue` (20) |
| 6–11 | Vehicle count per E2 | same detectors | ÷ `max_count` (30) |
| 12 | Current phase index | `trafficlight.getPhase(tls_id)` | ÷ `n_phases` |
| 13 | Elapsed green time | TraCI phase tracking | ÷ `max_green` (60) |
| 14 | Simulation clock | `(t - sumo_begin) / (sumo_end - sumo_begin)` | inherent |

**Design notes**

- Normalized obs stabilizes MLP training; raw magnitudes (queues 0–20, counts 0–30) never hit the network directly.
- Phase + elapsed green give **partial observability closure** — the agent knows where it is in the cycle without full history.
- `sim_time` feature helps non-stationary demand (time-of-day bands) without feeding wall-clock strings.

### Action space \( \mathcal{A} \) — continuous (production choice)

\[
a \in [10, 60] \subset \mathbb{R} \quad \text{(target green duration in seconds)}
\]

**Semantics** (`JunctionPpoController.apply_green_action`):

1. If current phase is **yellow/all-red** → action is a no-op (wait for SUMO phase machine).
2. If on **green** and `elapsed >= action` and `elapsed >= min_green` (10 s) → force phase switch.
3. If on **green** and below target → `setPhaseDuration` to hold green until target.
4. Hard safety: `maybe_force_switch()` forces switch at `max_green` (60 s) regardless of action.

**Why continuous (not discrete phase pick)?**

- Matches traffic-engineering knob (green extension) used in actuated controllers.
- Avoids combinatorial blow-up at multi-phase intersections.
- SB3 `MlpPolicy` outputs Gaussian mean + learned std → natural fit.

**Discrete alternative (not used):** `{switch_now, hold_5s, hold_10s, …}` — simpler but coarser; would require `Categorical` policy head.

### Reward function \( r_t \) — delta-based, non-exploitable

Per **decision step** (every 2.5 s sim time, only when `rl_active`):

\[
r_t = \frac{-\big(\Delta W_t + 0.5 \cdot \Delta Q_t\big)}{R_{\text{scale}}}
\]

| Term | Definition |
|:-----|:-----------|
| \(W_t\) | Sum of `lane.getWaitingTime` over all TLS-controlled lanes |
| \(Q_t\) | Mean E2 halting number across six Cab detectors |
| \(R_{\text{scale}}\) | 100.0 (`DEFAULT_REWARD_SCALE`) |

**Warmup guard:** \(r_t = 0\) for `sim_time < kpi_collection_begin` — static net timing during warmup; reward and PPO program install only after KPI window starts.

**Anti-exploitation properties**

| Risk | Mitigation |
|:-----|:-----------|
| Agent holds one approach forever | `max_green` forced switch; opposing phases get min green via phase cycle |
| Reward hacking idle network | Delta reward — no improvement → ~0; absolute queue penalty still via deltas |
| Starve minor approaches | `min_green` (10 s) + full phase rotation; E1 sanity check at eval (≥35% occ) |
| Scale drift | VecNormalize on rewards during training; fixed `reward_scale` in env |

---

## 1.4 Neural network architecture (stable-baselines3 `MlpPolicy`)

SB3 does **not** expose separate Actor/Critic classes — one module with shared trunk:

```
                    ┌─────────────────────────────────────┐
  obs (15,) ───────►│  Shared MLP feature extractor       │
  (VecNormalize)    │  [64, 64] tanh  (SB3 default)       │
                    └──────────────┬──────────────────────┘
                                   │
                    ┌──────────────┴──────────────┐
                    ▼                             ▼
            ┌───────────────┐             ┌───────────────┐
            │  Policy head  │             │  Value head   │
            │  (Actor π)    │             │  (Critic V)   │
            └───────┬───────┘             └───────┬───────┘
                    │                             │
         Continuous: μ(a|s), log σ               V(s)
         Sample a ~ N(μ, σ²) for rollout
```

| Component | Role | Training | Inference |
|:----------|:-----|:---------|:----------|
| Feature extractor | Shared representation | Updated | Kept (inside policy) |
| Policy head (Actor) | Gaussian μ, log_std | Updated | **μ only** (deterministic) |
| Value head (Critic) | Scalar V(s) | Updated | **Discarded** |

**Hyperparameters** (`train_ppo_cab.py`):

```python
PPO(
    "MlpPolicy",
    vec_env,
    learning_rate=3e-4,
    n_steps=2048,        # rollout horizon per update
    batch_size=64,
    gamma=0.99,
    gae_lambda=0.95,
    ent_coef=0.01,       # entropy bonus for exploration
    # SB3 defaults also apply:
    # clip_range=0.2, n_epochs=10, vf_coef=0.5, max_grad_norm=0.5
)
```

**VecNormalize wrapper** (critical for train/eval parity):

```python
VecNormalize(vec_env, norm_obs=True, norm_reward=True, clip_obs=10.0, clip_reward=10.0)
```

Saved as `*_vecnormalize.pkl` — **must** be loaded at eval to apply the same obs normalization.

---

## 1.5 Why PPO (not REINFORCE, SAC, DDPG)?

| Method | On-policy? | Sample efficiency | Stability | Fit for SUMO TLS |
|:-------|:-----------|:------------------|:----------|:-----------------|
| **REINFORCE** | Yes | Low (no baseline reuse) | High variance | Poor — one SUMO episode ≈ thousands of expensive steps |
| **PPO** | Yes | Moderate (multi-epoch on same rollout) | Clipped trust region | **Selected** — stable with continuous actions + noisy sim |
| **SAC / DDPG** | No | High | Off-policy bias | Risky — non-stationary traffic + simulator stochasticity → stale Q targets |
| **DQN** | No | — | — | Discrete-only; awkward for green seconds |

**Engineering rationale for this project**

1. **Expensive simulator** — each env step = TraCI + SUMO microsimulation; on-policy PPO reuses each rollout for 10 epochs without a replay buffer of stale transitions.
2. **Continuous green timing** — Gaussian policy + PPO clip handles bounded continuous actions cleanly.
3. **Non-stationary demand** — time-varying arrival rates; conservative policy updates (clip) avoid catastrophic forgetting mid-training.
4. **Proven baseline** — SB3 PPO is battle-tested; custom env plugs in via Gymnasium API.

---

## 1.6 Pre-training data flow (ASCII)

```
corridor_config.json ──► ConfigParser
scenario JSON        ──► sumo_begin, sumo_end, step_length, kpi_collection_begin
                              │
                              ▼
                    RouteBuilder (seeded demand)
                              │
                              ▼
                    SUMO map.net.xml + routes
                              │
         reset() ────────────►│ TraCI start
                              │
         warmup ─────────────►│ static tlLogic (all TLS)
                              │
    t >= kpi_collection_begin ►│ install_program() — Cab only
                              │
                              ▼
                    Gymnasium obs ──► VecNormalize ──► SB3 PPO
```

---

# Phase 2 — During Training (Execution Mechanics)

## 2.1 Outer training loop (SB3 `model.learn`)

```
┌──────────────────────────────────────────────────────────────────┐
│  REPEAT until total_timesteps reached:                           │
│    1. COLLECT  n_steps=2048 transitions (Rollout Phase)           │
│    2. COMPUTE  GAE advantages + returns                            │
│    3. OPTIMIZE n_epochs=10 × minibatches on clipped surrogate      │
│    4. LOG      monitor.csv / TensorBoard                           │
└──────────────────────────────────────────────────────────────────┘
```

One **SB3 env step** = one `CabJunctionEnv.step(action)` = **2.5 s simulation time** (5 × 0.5 s SUMO steps).

---

## 2.2 Rollout phase (data collection) — step by step

### Single transition lifecycle

```
1. Policy receives normalized obs s_t
2. Actor outputs (μ, σ); sample a_t ~ N(μ, σ²)     ← stochastic exploration
3. log π_old(a_t|s_t) stored in rollout buffer
4. Env applies a_t via JunctionPpoController
5. SUMO advances 5 micro-steps (TraCI simulationStep)
6. Reward r_t = compute_reward()  (delta waiting + queue)
7. Store (s_t, a_t, r_t, log π_old, V(s_t), done)
8. s_{t+1} from get_observation()
```

### Stochasticity sources

| Source | Where |
|:-------|:------|
| Policy sampling | SB3 Gaussian policy (`ent_coef=0.01` encourages spread) |
| SUMO demand RNG | RouteBuilder seed + scenario seed |
| PUV stochastic stops | `PuvStopManager` |
| Vehicle behavior | SUMO car-following / lane-change randomness |

### Rollout buffer (conceptual)

SB3 `RolloutBuffer` shape per PPO iteration:

```
n_steps = 2048
obs:          (2048, 15)
actions:      (2048, 1)
rewards:      (2048,)
dones:        (2048,)
values:       (2048,)      ← V(s) from Critic at collection time
log_probs:    (2048,)      ← log π_old(a|s)
advantages:   (2048,)      ← computed post-rollout via GAE
returns:      (2048,)      ← advantages + values
```

### Reference blueprint — env step (your code)

```python
# sim/envs/junction_env.py — simplified mental model
def step(self, action):
    self._maybe_activate_rl()  # install PPO TLS program at kpi_collection_begin

    if self._rl_active:
        ppo.apply_green_action(action)

    for _ in range(micro_steps_per_decision):  # 5 steps @ 0.5s
        if rl_active:
            ppo.maybe_force_switch()  # max_green safety
        traci.simulationStep()
        puv_stop_manager.step(...)

    reward = ppo.compute_reward() if rl_active else 0.0
    obs = ppo.get_observation()
    terminated = sim_time >= sumo_end
    return obs, reward, terminated, False, info
```

### Reference blueprint — SB3 collection (conceptual)

```python
# Inside stable_baselines3.ppo.ppo.PPO.collect_rollouts (conceptual)
for step in range(n_steps):
    with torch.no_grad():
        obs_tensor = torch.as_tensor(obs)
        actions, values, log_probs = policy(obs_tensor)

    actions_np = actions.cpu().numpy()
    new_obs, rewards, dones, infos = env.step(actions_np)

    rollout_buffer.add(obs, actions_np, rewards, dones, values, log_probs)
    obs = new_obs

    if done:
        obs, _ = env.reset()
```

---

## 2.3 Optimization phase — GAE + clipped surrogate

### Step 1 — TD residual

\[
\delta_t = r_t + \gamma V(s_{t+1}) \cdot (1 - \text{done}_t) - V(s_t)
\]

With `gamma = 0.99`.

### Step 2 — Generalized Advantage Estimation (GAE)

\[
\hat{A}_t = \sum_{l=0}^{\infty} (\gamma \lambda)^l \delta_{t+l}
\quad \text{with } \lambda = 0.95 \text{ (`gae_lambda`)}
\]

**Intuition:** λ=0 → one-step TD (low variance, high bias); λ=1 → Monte Carlo (high variance). 0.95 is the SB3 default sweet spot for long horizons (SUMO episodes span thousands of decision steps).

### Step 3 — Policy ratio

\[
r_t(\theta) = \frac{\pi_\theta(a_t \mid s_t)}{\pi_{\theta_{\text{old}}}(a_t \mid s_t)} = \exp\big(\log\pi_\theta(a_t|s_t) - \log\pi_{\theta_{\text{old}}}(a_t|s_t)\big)
\]

### Step 4 — PPO clipped surrogate (policy loss)

\[
L^{\text{CLIP}}(\theta) = \mathbb{E}_t\left[\min\left(r_t(\theta)\hat{A}_t,\; \text{clip}(r_t(\theta), 1-\epsilon, 1+\epsilon)\hat{A}_t\right)\right]
\]

With SB3 default `clip_range` \( \epsilon = 0.2 \).

**Why clipping prevents catastrophic updates**

```
If Â_t > 0 (good action):
  r_t > 1.2 → gradient zeroed — can't over-reinforce lucky samples

If Â_t < 0 (bad action):
  r_t < 0.8 → gradient zeroed — can't over-penalize and collapse policy
```

### Step 5 — Value loss + entropy bonus

\[
L^{VF} = (V_\theta(s_t) - R_t)^2 \qquad L^{ENT} = -\mathcal{H}(\pi_\theta)
\]

\[
L = -L^{\text{CLIP}} + c_1 L^{VF} - c_2 L^{ENT}
\]

SB3: `vf_coef=0.5`, `ent_coef=0.01`.

### Reference blueprint — manual PPO update (educational)

```python
import torch
import torch.nn as nn

clip_eps = 0.2
for epoch in range(n_epochs):
    for batch in rollout_buffer.get(batch_size=64):
        obs, actions, old_log_probs, advantages, returns = batch

        # Forward pass — shared trunk + both heads
        dist = policy.get_distribution(obs)
        new_log_probs = dist.log_prob(actions)
        entropy = dist.entropy().mean()
        values = policy.predict_values(obs)

        # Policy ratio
        ratio = torch.exp(new_log_probs - old_log_probs)

        # Clipped surrogate
        surr1 = ratio * advantages
        surr2 = torch.clamp(ratio, 1 - clip_eps, 1 + clip_eps) * advantages
        policy_loss = -torch.min(surr1, surr2).mean()

        value_loss = nn.functional.mse_loss(values, returns)
        loss = policy_loss + 0.5 * value_loss - 0.01 * entropy

        optimizer.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(policy.parameters(), 0.5)
        optimizer.step()
```

> **Production path:** use `model.learn()` — the above mirrors SB3 internals for learning only.

---

## 2.4 Training commands & artifacts

```powershell
# Smoke (500 steps)
python -m sim.train.train_ppo_cab --smoke

# Pilot (200k steps) — default
python -m sim.train.train_ppo_cab --scenario base_normal_1 --seed 56 --pilot

# Full (500k steps)
python -m sim.train.train_ppo_cab --scenario base_normal_1 --seed 56 --full --tensorboard
```

**Artifacts emitted**

| File | Purpose |
|:-----|:--------|
| `ppo_cab_ppo_<scenario>_seed<N>_<ts>_final.zip` | Actor + Critic weights (SB3 bundle) |
| `ppo_cab_ppo_<scenario>_seed<N>_<ts>_vecnormalize.pkl` | Obs/reward running mean/var |
| `checkpoints/<run_name>_<step>_steps.zip` | Intermediate saves |
| `logs/<run_name>/monitor.csv` | Episode reward / length |

---

## 2.5 Training velocity flowchart

```
                    ┌─────────────┐
                    │ model.learn │
                    └──────┬──────┘
                           │
         ┌─────────────────▼─────────────────┐
         │  Rollout: 2048 × env.step()       │
         │  ├─ SUMO TraCI (expensive)        │
         │  ├─ obs normalize (VecNormalize)  │
         │  └─ store log π, V, r             │
         └─────────────────┬─────────────────┘
                           │
         ┌─────────────────▼─────────────────┐
         │  GAE(γ=0.99, λ=0.95)              │
         └─────────────────┬─────────────────┘
                           │
         ┌─────────────────▼─────────────────┐
         │  10 epochs × 64-batch SGD         │
         │  (PyTorch CPU — cheap vs SUMO)    │
         └─────────────────┬─────────────────┘
                           │
                           ▼
                    next iteration
```

**Bottleneck:** SUMO simulation (~95% wall time). GPU does not help unless libsumo + batched envs (not current setup).

---

# Phase 3 — After Training (Inference & Deployment)

## 3.1 Stochastic → deterministic policy

| Mode | Action selection | When |
|:-----|:-----------------|:-----|
| **Stochastic** | Sample `a ~ N(μ(s), σ(s))` | Training rollouts (`deterministic=False`) |
| **Deterministic** | `a = μ(s)` (policy mean) | Production eval, thesis KPI runs |

SB3 API:

```python
action, _states = model.predict(obs, deterministic=True)   # production default
action, _states = model.predict(obs, deterministic=False)  # --stochastic eval flag
```

**Why deterministic in production**

- Reproducible KPI comparison across fixed / actuated / PPO on same seed.
- Exploration noise would inject variance unrelated to traffic demand.
- σ head is unused — only μ trunk matters.

---

## 3.2 Critic discard

The saved `.zip` contains both policy and value networks. At inference:

```
Loaded bundle                    Production uses
─────────────────────────────────────────────────
policy.mlp_extractor      ──►    YES (feature trunk)
policy.action_net (μ)     ──►    YES
policy.log_std            ──►    NO (deterministic)
policy.value_net          ──►    NO — discard
```

SB3 still loads the full graph; `predict()` never calls `value_net`.

---

## 3.3 Production inference pipeline

### Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  eval_ppo_cab / PpoJunctionEvaluator.run()                      │
├─────────────────────────────────────────────────────────────────┤
│  1. Load PPO.zip + VecNormalize.pkl                               │
│  2. Build SUMO (map.net.xml, same scenario + eval seed)           │
│  3. Warmup: static programs until kpi_collection_begin            │
│  4. install_program() — Cab PPO TLS logic                         │
│  5. Loop:                                                         │
│       obs_raw ← JunctionPpoController.get_observation()           │
│       obs     ← normalize_observation_for_model(obs, vec.pkl)     │
│       action  ← model.predict(obs, deterministic=True)            │
│       apply_green_action(action)                                  │
│       simulationStep × 5                                          │
│       FixedTimeController.step() — monitor other TLS (KPI only)   │
│       KpiCollector.maybe_collect()                                │
│  6. finalize tripinfo → KPI summary                               │
└─────────────────────────────────────────────────────────────────┘
```

### Inference blueprint (minimal)

```python
from pathlib import Path
from stable_baselines3 import PPO
import numpy as np

from sim.eval.eval_ppo_junction import PpoJunctionEvaluator
from sim.train.ppo_training_utils import vecnormalize_path_for_model

MODEL = Path("data/models/ppo_cab/ppo_cab_ppo_base_normal_1_seed56_final.zip")
VEC   = vecnormalize_path_for_model(MODEL)

evaluator = PpoJunctionEvaluator(
    junction_key="cab",
    scenario_id="base_peak_1",
    seed=71,                          # demand seed (not training seed)
    model_path=MODEL,
    vecnormalize_path=VEC if VEC.is_file() else None,
    deterministic=True,               # production default
    output_dir=Path("data/generated"),
)
summary = evaluator.run()
print(summary["kpi"])
```

### CLI (thesis batch eval)

```powershell
python -m sim.eval.eval_ppo_cab `
  --model data/models/ppo_cab/ppo_cab_ppo_base_normal_1_seed56_final.zip `
  --vecnormalize data/models/ppo_cab/ppo_cab_ppo_base_normal_1_seed56_vecnormalize.pkl `
  --scenarios base_offpeak_1,base_peak_1,base_normal_1 `
  --seeds 71,72,73,74,75
```

---

## 3.4 Eval sanity gate

Before trusting KPIs:

```python
# mean E1 occupancy during KPI window ≥ 35%
summary["sanity"]["passed"]  # False → phase starvation; exclude from thesis stats
```

Use `--strict-sanity` to fail the run programmatically.

---

## 3.5 Train vs eval parity matrix

| Aspect | Training (`CabJunctionEnv`) | Eval (`PpoJunctionEvaluator`) |
|:-------|:----------------------------|:------------------------------|
| Network | `map.net.xml` | `map.net.xml` |
| Controlled TLS | Cab only | Cab only |
| Other TLS | Static net | Static net (+ FixedTimeController monitor) |
| Warmup | Until `kpi_collection_begin` | Same |
| Decision interval | 2.5 s | 2.5 s |
| Obs normalization | VecNormalize online | VecNormalize.pkl offline |
| Person trace | Off | Off |
| Policy | Stochastic sample | Deterministic μ |
| Output | SB3 checkpoints | tripinfo.xml, E1/E2, KPI summary |

---

## 3.6 Deployment modes (future)

| Mode | Description |
|:-----|:------------|
| **Offline batch** | Current: `eval_ppo_cab` → `data/generated/` → thesis statistics |
| **Real-time TraCI** | Same `JunctionPpoController` loop; swap SUMO file path; add latency budget ≤ decision interval |
| **Policy-only export** | `torch.save(policy.action_net.state_dict())` — only if leaving SB3; not needed for thesis |

---

# Quick reference — key constants

```python
# sim/algorithms/ppo_cab_constants.py
CAB_OBS_DIM = 15
DEFAULT_REWARD_SCALE = 100.0
MIN_SANITY_E1_OCC_PCT = 35.0

# sim/envs/junction_env.py defaults
min_green = 10.0
max_green = 60.0
decision_interval_sec = 2.5
max_queue = 20.0
max_count = 30.0

# base_normal_1 scenario
step_length = 0.5
sumo_begin = 17701
kpi_collection_begin = 18001
sumo_end = 23400
```

---

# Related docs

- [`EXECUTION_GUIDE.md`](EXECUTION_GUIDE.md) — CLI commands
- [`GENERATED_SIMULATION_OUTPUTS_GUIDE.md`](GENERATED_SIMULATION_OUTPUTS_GUIDE.md) — KPI artifacts
- Implementation: `sim/envs/junction_env.py`, `sim/algorithms/ppo_junction_controller.py`, `sim/train/train_ppo_cab.py`, `sim/eval/eval_ppo_junction.py`
