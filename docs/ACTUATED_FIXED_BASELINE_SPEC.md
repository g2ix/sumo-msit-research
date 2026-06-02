# Fixed vs Actuated baseline specification

Authoritative detector layout: `sumo_assets/detector.add.xml` (27 E1, 21 E2, updated 2026-05-29).  
Detector grouping: `config/corridor_config.json` → `signal_control.detector_groups`.  
Network programs: `sumo_assets/map.net.xml` → `<tlLogic>` blocks.

## Comparison goal

| Algorithm | Signal timing | Gap-out | TraCI program overlay |
|-----------|---------------|---------|------------------------|
| **1 Fixed** | `map.net.xml` `tlLogic` durations only | Off | **None** (`setProgramLogic` never called) |
| **2 Actuated** | min/max green on all phases | On all 4 study TLS | Yes (`_install_actuated_program`) |

Same net file, same demand, same seed → fair KPI comparison before PPO (Algorithm 3).

## Study traffic lights (4)

| TLS id | Label | Phases in net | Default cycle (net durations) |
|--------|-------|---------------|-------------------------------|
| `1087778564` | USC Gate 1 | 7 | 60+3+20+3+30+10+3 s |
| `cluster_1111307407_323632095` | Bottleneck / Cab / Talamban | 6 | 90+3+60+3+60+3 s |
| `cluster_1087778544_5222533060` | USC Gate 2 | 4 | 90+3+10+3 s |
| `cluster1519100521_cluster_324580480_5222533058` | USC Gate 3 | 8 | 41+3+20+3+1+18+3+1 s |

## Actuated gap-out parameters (defaults)

| Parameter | Default | Source |
|-----------|---------|--------|
| `check_interval` | 0.5 s | controller_config |
| `max_gap` | 3.0 s | controller_config |
| `min_green` | 10 s | controller_config |
| `max_green` | 60 s | controller_config |
| `queue_threshold` | 5 vehicles | controller_config (queue priority, 4-phase TLS only) |
| `corridor_overflow_halting` | 8 vehicles | e2_usc_3_d reroute threshold |

Gap-out reads **E2 halting + E1 presence** only on detectors mapped to lanes with green in the **current phase** (`REASON=GAP_DETECTOR_MAP` in logs).

## Detector groups by junction

### Bottleneck — `cluster_1111307407_323632095`

**Gap-out group A:** `e2_cab_a_left`, `e2_cab_a_right`, `e2_cab_b_left`, `e2_cab_b_right`  
**Gap-out group B:** `e2_cab_c_left`, `e2_cab_c_right`  
**E1 pairs:** `e1_cab_*` (prefix match)

### USC Gate 1 — `1087778564`

**Gap-out group A:** `e2_usc_1_a_left`, `e2_usc_1_a_right`  
**Gap-out group B:** `e2_usc_1_d_left`, `e2_usc_1_d_right`  
**KPI only E1:** `e1_usc_1_b`, `e1_usc_1_f_left`, `e1_usc_1_g_right`  
**Campus entry:** `e1_usc_1_e`, `e2_usc_1_e` (`CAMPUS_ENTRY_E1`)

### USC Gate 2 — `cluster_1087778544_5222533060`

**Gap-out group A:** `e2_usc_2_a_left`, `e2_usc_2_a_right` (1519100542, A→D)  
**Gap-out group B:** `e2_usc_2_b_left`, `e2_usc_2_b_right` (39819194#32–#34, B→C main corridor)  
**KPI only E1:** `e1_usc_2_c_right`, `e1_usc_2_d_left`

**Actuated overrides** (`detector_groups[…].actuated`):

| Field | Gate 2 value | Effect |
|-------|--------------|--------|
| `max_green` | 90 | Match fixed net phase-0 duration |
| `per_group_gap_out` | true | Gap-out per approach group on shared greens |
| `queue_priority_mode` | `gate2_main_b` | B queue → phase 0, not phase 2 |

### USC Gate 3 — `cluster1519100521_cluster_324580480_5222533058`

**Gap-out group A:** `e2_usc_3_b_left`, `e2_usc_3_b_right`  
**Gap-out group B:** `e2_usc_3_c_left`, `e2_usc_3_c_right`  
**KPI upstream:** `e2_usc_3_a`, `e1_usc_3_a`  
**KPI only:** `e1_usc_3_a_1` (no E2)  
**Overflow reroute (not gap-out):** `e2_usc_3_d`, `e1_usc_3_d` on `539763476#*` — when halting ≥ threshold, actuated reroutes vehicles on those lanes.

## E2 placement notes

- Multi-lane `lanes="..."` with `endPos=100` or `40` spans approach chains (Cab, USC 2/3). SUMO may clamp per-lane; warnings are expected.
- Single-lane E2 use `pos` + `length` upstream of stop line (USC Gate 1).

## Verification checklist

1. Fixed run: no TraCI `setProgramLogic`; all 4 TLS in `monitored_junctions` stats.
2. Actuated run: `REASON=GAP_DETECTOR_MAP` for each TLS at startup.
3. Actuated peak run: `REASON=GAP_OUT` for each TLS; no `FatalTraCIError`.
4. Compare KPIs: AVD, E2 queue, E1 throughput per junction.
