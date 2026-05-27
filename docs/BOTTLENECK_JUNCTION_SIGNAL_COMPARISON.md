# Bottleneck cluster `cluster_1111307407_323632095` — Spec vs current implementation

This note compares **your three static phases** (each **2 minutes** in the real world, applied to **vehicle conflict logic only** — other logic keeps its own timing) with what **`map.net.xml` / `map2.net.xml`** and the **Python controllers** actually do today.

**Maps:** For this junction, `map.net.xml` and `map2.net.xml` contain the **same** `<tlLogic id="cluster_1111307407_323632095">` block (same phases and `state` strings). Differences between maps, if any, are elsewhere on the network.

---

## 1. Geometry you referenced (incoming lanes at the cluster)

From the junction definition in the net, **incoming vehicle lanes** (in link-index order used by SUMO) are:

| Index (approx.) | Lane id | Edge role (plain language) |
|-----------------|---------|------------------------------|
| 0–2 | `-32744073_0` … `_2` | Approach toward the cluster (one direction on `-32744073`) |
| 3–5 | `-39819194#2_0` … `_2` | Approach `-39819194#2` into the cluster |
| 6 | `95910756#1_0` | Side / service approach |
| 7–9 | `1472049211#12_0` … `_2` | Approach `1472049211#12` into the cluster |

Pedestrian **walking areas** and **crossings** (`:..._w0`, `_w1`, `_w2`, `_c0`, …) also appear in the junction; each character in a `tlLogic` `state` string corresponds to one **link** in SUMO’s internal ordering (not always “one character per edge” only).

Your wording uses **edges** and sometimes **lanes** (e.g. `1472049211#12_1`, `-39819194#2_2`). Below we interpret that as **which approaches get green vs red** in each of your three phases.

---

## 2. Your intended static logic (3 × 2 min)

| Phase | Duration (your spec) | “Go” (green / permitted) | “Stop” (hold red) |
|-------|------------------------|---------------------------|---------------------|
| **1** | 2 min | `1472049211#12_1` → `39819194#2`; `-39819194#2` → `-39819194#0`; `-39819194#2` → `32744073` | `1472049211#12_2`, `-32744073` (interpreted as holding those approaches / lanes) |
| **2** | 2 min | `-32744073` → `-39819194#0`; `-32744073` → `39819194#2`; `-39819194#2_1` → `32744073` | `1472049211#12`, `-39819194#2_2` |
| **3** | 2 min | `1472049211#12` → `39819194#2`; `1472049211#12` → `32744073`; `-32744073_1` → `-39819194#0` | `-39819194#2`, `-32744073_2` |

**Intent in words:** a **three-ring** rotation of the main corridor arms (`1472049211#12`, `-39819194#2`, `-32744073`) with **120 s** of steady green time per ring, while explicitly **blocking** conflicting arms each phase.

**Note:** “Use flow but not the timing for other logic” is understood here as: **only this junction’s vehicle phase split** follows the 3×120 s design; **elsewhere** (e.g. `PuvStopManager`, TAZ / traffic-control schedules, other TLS) **unchanged**. Implementing that split still requires encoding a valid **`state` string** per phase in SUMO (or TraCI `setRedYellowGreenState`), consistent with the junction’s **link index** order.

---

## 3. What the network file defines today (`tlLogic`)

`cluster_1111307407_323632095` uses an **8-phase** program (not 3), with **type `actuated`** in XML and **per-phase** `duration` plus **minDur/maxDur** on several vehicle greens:

```16617:16625:d:\sumo-msit-research\sumo_assets\map.net.xml
    <tlLogic id="cluster_1111307407_323632095" type="actuated" programID="0" offset="0">
        <phase duration="33" state="rrrrgGGrrrrrGGGgrrrGrr" minDur="5" maxDur="50"/>
        <phase duration="5"  state="rrrrgGGrrrrrGGGgrrrrrr"/>
        <phase duration="3"  state="rrrryyyrrrrryyyyrrrrrr"/>
        <phase duration="32" state="gGggrrrgGGggrrrrrrrrGG" minDur="5" maxDur="50"/>
        <phase duration="5"  state="gGggrrrgGGggrrrrrrrrrr"/>
        <phase duration="3"  state="yyggrrryyyggrrrrrrrrrr"/>
        <phase duration="6"  state="rrGGrrrrrrGGrrrrrrrrrr" minDur="5" maxDur="50"/>
        <phase duration="3"  state="rryyrrrrrryyrrrrrrrrrr"/>
    </tlLogic>
```

So the **authoritative conflict matrix** is in these **`state`** strings (after SUMO’s link ordering). **Nominal** cycle pieces are roughly **33 + 5 + 3 + 32 + 5 + 3 + 6 + 3 = 90 s** of *default* durations in the file, **not** 3×120 s, and there are **amber/yellow** transitions as separate short phases.

---

## 4. What the Python “static” (fixed) and actuated controllers actually do

Both **`FixedTimeController`** and **`ActuatedGapOutController`** call the same style of installer: they read **`getAllProgramLogics`**, then build a **new** `Logic` that keeps only the **first four** original phases’ **`state`** strings and **replaces durations** (and, for actuated, **minDur/maxDur** for gap-out).

```246:271:d:\sumo-msit-research\sim\algorithms\fixed_time.py
    def _install_four_phase_program(self, junction_id: str) -> None:
        """Replace TLS program with four phases (NS green, amber, EW green, amber). Writes TraCI."""
        ...
        old_phases = list(current.phases)
        if len(old_phases) < 4:
            raise RuntimeError(
                f"junction_id={junction_id!r}: default program has {len(old_phases)} phases; "
                "need at least 4 for fixed NS/amber/EW/amber template.",
            )

        durations = [
            self._cycle_ns_green,
            self._cycle_amber,
            self._cycle_ew_green,
            self._cycle_amber,
        ]
        new_phases: list[Any] = []
        for i in range(4):
            op = old_phases[i]
            dur = int(durations[i])
            new_phases.append(
                tr.trafficlight.Phase(
                    dur,
                    op.state,
                    ...
                ),
            )
```

**Implications for this cluster:**

| Topic | Your 3-phase × 120 s spec | Current code + net |
|--------|---------------------------|----------------------|
| **Number of vehicle rings** | 3 main phases | **4** template slots (NS green, amber, EW green, amber) using **only net phases 0–3** |
| **Phases 4–7 from `tlLogic`** | N/A | **Not used** after TraCI installs the 4-phase program |
| **Green time** | 120 s × 3 | Fixed default **40 s** + **5 s** amber + **40 s** + **5 s** (`cycle_ns_green`, `cycle_amber`, …) unless overridden in controller config |
| **Conflict / who moves** | Your explicit “Go / Stop” lists | Whatever **SUMO encoded** in `state` for phases **0–3** only (not the full 8-phase pattern) |
| **Actuated timing** | You said keep other logic timing | **Gap-out** still changes **how long** those 4 states can run (within min/max); it does **not** switch to your 3-phase ring |

`ActuatedGapOutController` uses the **same first-four `state` slices** but sets **min/max green** from its own parameters (`_min_green`, `_max_green`, `_amber_duration`, …) for gap-out behavior on monitored detectors where configured.

---

## 5. Side-by-side summary

| Dimension | Your specification | Current repo behavior |
|-----------|---------------------|------------------------|
| **Structure** | 3 vehicle phases, 120 s each | **4** phases from **first 4** net states; default **40/5/40/5** s (fixed) or min/max/actuation (actuated) |
| **Map file** | Same logical junction on `map2` / `map` | **`tlLogic` identical** for this id in both `map.net.xml` and `map2.net.xml` today |
| **Flows / demand** | Unchanged | **Unchanged** by signal logic; routing uses whichever net the run loads |
| **Other timed logic** | Unchanged | **Unchanged** — controllers do not alter demand JSON, TAZ schedules, or `PuvStopManager` timing |

---

## 6. If you want the repository to match your 3 × 120 s design

You must **either**:

1. **Edit the network** in netedit (or regenerate net): define a **`tlLogic`** with **three** long phases whose **`state`** strings encode exactly your “Go / Stop” movements (and pedestrian links where required), **or**
2. **Extend `FixedTimeController`** (and optionally actuated) with a **junction-specific branch** for `cluster_1111307407_323632095` that calls `setRedYellowGreenState` / a dedicated `Logic` with **three** phases at **120 s**, built from a config table — still derived from SUMO link indices, not free-text edges only.

Until then, **runs use the truncated 4-phase TraCI overlay** on top of the net’s **first four** original `state` patterns, **not** your three-phase plan.

---

*If you want, the next step is to decode each `state` character to movement (link index ↔ incoming lane) in a small table — that requires dumping `trafficlight.getControlledLinks` for this TLS via a one-off TraCI script.*
