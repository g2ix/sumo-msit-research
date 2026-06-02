# Troubleshooting: Actuated + TraCI (Headless or GUI)

Actuated control **always uses TraCI** in this project: Python drives traffic lights, lane permissions, and bus-stop logic each simulation step. **Fixed-time** can run with or without TraCI (`--no-traci`).

---

## 0. “Could not build output file … `<run_id>/<run_id>/detectors/` … (No such file or directory)”

The run-scoped `detector_run.add.xml` must use detector paths **relative to the folder that contains that XML** (i.e. `detectors/e1_….xml`), not `run_id/detectors/…`. Otherwise SUMO nests the run id twice and fails while loading additionals. This is fixed in `SumoCfgBuilder.materialize_run_scoped_detector_additional`; regenerate sumocfg by re-running the simulation.

---

## 1. What “error” usually means

### `FatalTraCIError: Connection closed by SUMO`

TraCI is a TCP connection to the SUMO process. This error means **SUMO stopped** (exit, crash, or internal abort) while Python was still calling `simulationStep()` or other TraCI APIs.

**It is not a PowerShell bug** and not specific to “GUI vs no-GUI” by itself: both modes can hit this if SUMO dies.

**What to do first:** open the run’s SUMO log (written next to other generated files):

```text
data/generated/<run_id>.sumo.log
```

The runner now passes **`--log`** to SUMO for **all TraCI runs** (headless and GUI), so the tail of that file usually shows the **last SUMO error** before the disconnect.

---

## 2. Common causes (headless actuated)

| Cause | What you might see |
|--------|---------------------|
| **SUMO fatal / assertion** | Last lines in `<run_id>.sumo.log` mention error, invalid state, or XML. |
| **TLS / program mismatch** | Actuated installs min/max on all net phases; multi-phase TLS (4–8 phases) is supported. See `docs/ACTUATED_FIXED_BASELINE_SPEC.md`. |
| **Missing detector_groups** | `corridor_config.json` → `signal_control.detector_groups` must list all study TLS ids. |
| **TraCI API on missing object** | Detector ids must exist in run-scoped `detector_run.add.xml`. |
| **Out of memory / process killed** | Abrupt disconnect with little in the log; check OS / long horizons (`scenario_combined`). |
| **Port in use** | Rare: `traci.start` fails immediately if the TraCI port is taken (change `--port`). |

---

## 3. Normal end vs abnormal disconnect

The runner treats a disconnect **near** `sumo_end` as a possible normal end (SUMO may close TraCI slightly before the Python loop notices `sumo_end`). If disconnect happens **long before** `sumo_end`, `completed` is set false and `error` / `traci_fatal` are recorded — treat that as a **failed run** until the log explains it.

---

## 4. Workarounds for comparison runs

- **Demand + network only, no TraCI control:**  
  `python -m sim.runner.sim_runner --scenario <id> --algorithm fixed --no-traci`  
  (Only **`fixed`** supports `--no-traci` today.)

- **Isolate TLS:** run **`fixed`** with TraCI vs **`actuated`** with the same seed and scenario to see whether the failure is actuation-specific.

---

## 5. Related warnings (not always fatal)

SUMO may print **warnings** (e.g. missing green phase in a cluster `tlLogic`, E2 `endPos` adjusted, persons jammed). Those alone do not explain `FatalTraCIError`; the **`.sumo.log` tail** does.

---

*If you attach `<run_id>.sumo.log` (last ~80 lines) to an issue, that is usually enough to pinpoint the SUMO-side reason.*
