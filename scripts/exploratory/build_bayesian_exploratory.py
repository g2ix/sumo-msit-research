#!/usr/bin/env python3
"""
EXPLORATORY (side-quest) pre-processor for Bayesian / probabilistic-graphical-model
experiments. **Not part of the thesis statistical design** (which is frequentist:
means, 95% CI, paired t-tests over 30 seeds at 15-minute bins). This script is
read-only post-processing over *existing* run outputs and writes only new
``bayes_*`` CSVs, so it cannot change any simulation, config, route, or controller
behaviour, and it does not touch the existing analysis pipeline.

It supersedes the (technically unsound) original request in three ways:

1. It reads the **named study detectors** under ``<run>/detectors/`` (the ones the
   ``signal_control`` mapping actually refers to), not the network-wide
   ``e1_output.xml`` / ``e2_output.xml`` (which are full-run meandata and may be empty).
2. It respects each detector's **native period** (E1 = 1 s, E2 = 300 s). Binning is
   configurable but defaults to 300 s so E2 is never fabricated into sub-300 s bins.
   When ``--bin-seconds`` < the E2 native period, a per-row warning flag is set.
3. It maps every detector to its **junction label + functional group**
   (``group_a_e2``, ``group_b_e2``, ``kpi_only_e1``, ``kpi_upstream``,
   ``campus_entry``, ``overflow_reroute`` …) from ``config/corridor_config.json``.

Outputs per run (written into the run folder unless ``--out-dir`` is given):
  - ``bayes_junction_group_stats.csv``  : binned occupancy / speed / counts per
        junction × functional group × detector class (Bayesian observation nodes).
  - ``bayes_demand_vs_actual.csv``      : intended vehicles (from .rou.xml) vs
        completed trips (tripinfo.xml) per vehicle type / category.
  - ``bayes_network_summary.csv``       : one row per run; network backlog /
        unrealized-demand totals from summary.xml (loaded/inserted/discarded).
  - ``bayes_network_timeseries.csv``    : binned network state from summary.xml
        (running, waiting, halting, backlog, throughput) — gridlock-state series.

Combined cross-run CSVs (for multi-scenario Bayesian inputs) are written to the
common output root when more than one run is processed.

Demand / vehicle-class note: vehicles are classified by their SUMO ``type`` /
``vType`` attribute (e.g. ``puv_traditional``, ``veh_passenger``), NOT by id, because
this study's ``run_id`` itself contains the substring ``_puv_`` and would cause false
positives if ids were pattern-matched.

Usage::

    # single run
    python scripts/exploratory/build_bayesian_exploratory.py \
        --run-dir data/generated/<run_id>

    # all runs that have summary.xml + detectors/
    python scripts/exploratory/build_bayesian_exploratory.py --all-runs

    # custom bin width (E1/summary only respect this; E2 stays at its native period)
    python scripts/exploratory/build_bayesian_exploratory.py \
        --run-dir data/generated/<run_id> --bin-seconds 300
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


DEFAULT_BIN_S = 300
# SUMO occupancy is emitted in percent; congestion thresholds are fractions.
CONGESTION_LOW = 0.1
CONGESTION_HIGH = 0.3


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def _f(x: str | None) -> float:
    if x is None or x == "":
        return math.nan
    try:
        return float(x)
    except ValueError:
        return math.nan


def _i(x: str | None) -> int:
    if x is None or x == "":
        return 0
    try:
        return int(float(x))
    except ValueError:
        return 0


def _local_tag(el: ET.Element) -> str:
    t = el.tag
    return t.rsplit("}", 1)[-1] if "}" in t else t


def _mean(values: Iterable[float]) -> float:
    xs = [v for v in values if not math.isnan(v)]
    return statistics.fmean(xs) if xs else math.nan


def congestion_level(occ_frac: float) -> str:
    if math.isnan(occ_frac):
        return "Unknown"
    if occ_frac < CONGESTION_LOW:
        return "Low"
    if occ_frac <= CONGESTION_HIGH:
        return "Moderate"
    return "High"


def _csv_num(v: float) -> Any:
    """Empty string for NaN so downstream tools see explicit missing values."""
    if isinstance(v, float) and math.isnan(v):
        return ""
    return v


# --------------------------------------------------------------------------- #
# detector -> junction / functional-group mapping (from corridor_config.json)
# --------------------------------------------------------------------------- #
# Keys under each junction's detector_groups entry that list detector ids. ``gap_out``
# is a nested dict of {group_name: [ids]} and is flattened to those group names.
_GROUP_LIST_KEYS = (
    "kpi_only_e1",
    "kpi_only",
    "kpi_upstream",
    "campus_entry",
    "overflow_reroute",
)


def load_detector_mapping(
    config_path: Path,
) -> dict[str, dict[str, str]]:
    """
    Return ``{detector_id: {junction_id, junction_label, functional_group}}`` from
    ``signal_control.detector_groups`` in corridor_config.json.
    """
    data = json.loads(config_path.read_text(encoding="utf-8"))
    sc = data.get("signal_control", {})
    groups = sc.get("detector_groups", {})
    out: dict[str, dict[str, str]] = {}
    for junction_id, jspec in groups.items():
        if not isinstance(jspec, dict):
            continue
        label = str(jspec.get("label", junction_id))

        def _assign(det_id: str, functional_group: str) -> None:
            if not det_id:
                return
            # First mapping wins; record collisions defensively.
            if det_id in out and out[det_id]["functional_group"] != functional_group:
                out[det_id]["functional_group"] += f"|{functional_group}"
                return
            out[det_id] = {
                "junction_id": junction_id,
                "junction_label": label,
                "functional_group": functional_group,
            }

        gap_out = jspec.get("gap_out", {})
        if isinstance(gap_out, dict):
            for gname, ids in gap_out.items():
                if isinstance(ids, list):
                    for det_id in ids:
                        _assign(str(det_id), gname)

        for key in _GROUP_LIST_KEYS:
            ids = jspec.get(key)
            if isinstance(ids, list):
                for det_id in ids:
                    _assign(str(det_id), key)
    return out


def _detector_class(det_id: str) -> str:
    if det_id.startswith("e1_"):
        return "e1_induction"
    if det_id.startswith("e2_"):
        return "e2_lane_area"
    return "unknown"


# --------------------------------------------------------------------------- #
# detector XML parsing -> per (detector, bin) aggregates
# --------------------------------------------------------------------------- #
def _bin_index(begin: float, bin_s: int) -> int:
    return int(begin // bin_s)


def aggregate_e1_file(path: Path, bin_s: int) -> dict[int, dict[str, Any]]:
    """E1 induction loop (native 1 s). Aggregate to bins of ``bin_s``."""
    buckets: dict[int, dict[str, list[float] | float]] = defaultdict(
        lambda: {"occ": [], "spd": [], "veh": 0.0, "ent": 0.0, "n": 0.0}
    )
    try:
        for _ev, el in ET.iterparse(path, events=("end",)):
            if _local_tag(el) != "interval":
                continue
            b = _f(el.get("begin"))
            if math.isnan(b):
                el.clear()
                continue
            bi = _bin_index(b, bin_s)
            slot = buckets[bi]
            occ = _f(el.get("occupancy"))
            spd = _f(el.get("speed"))
            if not math.isnan(occ):
                slot["occ"].append(occ)  # type: ignore[union-attr]
            if not math.isnan(spd) and spd >= 0:  # speed = -1 when no vehicle
                slot["spd"].append(spd)  # type: ignore[union-attr]
            slot["veh"] = float(slot["veh"]) + _i(el.get("nVehContrib"))
            slot["ent"] = float(slot["ent"]) + _i(el.get("nVehEntered"))
            slot["n"] = float(slot["n"]) + 1.0
            el.clear()
    except ET.ParseError:
        return {}
    out: dict[int, dict[str, Any]] = {}
    for bi, slot in buckets.items():
        occs = slot["occ"]  # type: ignore[assignment]
        spds = slot["spd"]  # type: ignore[assignment]
        out[bi] = {
            "occupancy_pct_mean": _mean(occs),
            "speed_mps_mean": _mean(spds),
            "veh_count_sum": float(slot["veh"]),
            "veh_entered_sum": float(slot["ent"]),
            "jam_vehicles_max": math.nan,
            "time_loss_mean": math.nan,
            "native_intervals": int(slot["n"]),
            "native_period_s": 1,
        }
    return out


def aggregate_e2_file(path: Path, bin_s: int) -> tuple[dict[int, dict[str, Any]], float]:
    """
    E2 lane-area detector (native 300 s). Each native interval is assigned to the bin
    containing its ``begin``. Returns (per-bin aggregates, detected_native_period_s).
    """
    by_bin: dict[int, list[dict[str, float]]] = defaultdict(list)
    native_period = math.nan
    try:
        for _ev, el in ET.iterparse(path, events=("end",)):
            if _local_tag(el) != "interval":
                continue
            b = _f(el.get("begin"))
            e = _f(el.get("end"))
            if math.isnan(b):
                el.clear()
                continue
            if math.isnan(native_period) and not math.isnan(e):
                native_period = e - b
            bi = _bin_index(b, bin_s)
            spd = _f(el.get("meanSpeed"))
            tl = _f(el.get("meanTimeLoss"))  # SUMO emits -1 when no vehicle was seen
            by_bin[bi].append(
                {
                    "occ": _f(el.get("meanOccupancy")),
                    "spd": spd if (not math.isnan(spd) and spd >= 0) else math.nan,
                    "veh": float(_i(el.get("nVehSeen"))),
                    "ent": float(_i(el.get("nVehEntered"))),
                    "jam": _f(el.get("maxJamLengthInVehicles")),
                    "tl": tl if (not math.isnan(tl) and tl >= 0) else math.nan,
                }
            )
            el.clear()
    except ET.ParseError:
        return {}, native_period
    out: dict[int, dict[str, Any]] = {}
    for bi, rows in by_bin.items():
        out[bi] = {
            "occupancy_pct_mean": _mean(r["occ"] for r in rows),
            "speed_mps_mean": _mean(r["spd"] for r in rows),
            "veh_count_sum": float(sum(r["veh"] for r in rows)),
            "veh_entered_sum": float(sum(r["ent"] for r in rows)),
            "jam_vehicles_max": max(
                (r["jam"] for r in rows if not math.isnan(r["jam"])), default=math.nan
            ),
            "time_loss_mean": _mean(r["tl"] for r in rows),
            "native_intervals": len(rows),
            "native_period_s": int(native_period) if not math.isnan(native_period) else "",
        }
    return out, native_period


# --------------------------------------------------------------------------- #
# junction-group stats
# --------------------------------------------------------------------------- #
def build_junction_group_rows(
    run_dir: Path,
    run_id: str,
    mapping: dict[str, dict[str, str]],
    bin_s: int,
    speed_fill: str,
) -> list[dict[str, Any]]:
    det_dir = run_dir / "detectors"
    if not det_dir.is_dir():
        return []

    # group_key = (junction_id, junction_label, functional_group, detector_class)
    # value: per-bin list of per-detector aggregate dicts
    grouped: dict[tuple[str, str, str, str], dict[int, list[dict[str, Any]]]] = (
        defaultdict(lambda: defaultdict(list))
    )

    for path in sorted(det_dir.glob("e1_*.xml")) + sorted(det_dir.glob("e2_*.xml")):
        det_id = path.stem
        det_class = _detector_class(det_id)
        m = mapping.get(
            det_id,
            {
                "junction_id": "UNMAPPED",
                "junction_label": "Unmapped detector",
                "functional_group": "unmapped",
            },
        )
        gk = (
            m["junction_id"],
            m["junction_label"],
            m["functional_group"],
            det_class,
        )
        if det_class == "e1_induction":
            per_bin = aggregate_e1_file(path, bin_s)
        elif det_class == "e2_lane_area":
            per_bin, _np = aggregate_e2_file(path, bin_s)
        else:
            continue
        for bi, agg in per_bin.items():
            agg = dict(agg)
            agg["detector_id"] = det_id
            grouped[gk][bi].append(agg)

    rows: list[dict[str, Any]] = []
    for (jid, jlabel, fgroup, dclass), per_bin in grouped.items():
        for bi, det_aggs in sorted(per_bin.items()):
            occ_pct = _mean(a["occupancy_pct_mean"] for a in det_aggs)
            spd = _mean(a["speed_mps_mean"] for a in det_aggs)
            occ_frac = occ_pct / 100.0 if not math.isnan(occ_pct) else math.nan
            native_period = next(
                (a["native_period_s"] for a in det_aggs if a.get("native_period_s")), ""
            )
            e2_subbin_warn = (
                1
                if (dclass == "e2_lane_area" and isinstance(native_period, int) and bin_s < native_period)
                else 0
            )
            if math.isnan(spd):
                spd_out: Any = "" if speed_fill == "nan" else 0.0
            else:
                spd_out = spd
            rows.append(
                {
                    "run_id": run_id,
                    "junction_id": jid,
                    "junction_label": jlabel,
                    "functional_group": fgroup,
                    "detector_class": dclass,
                    "n_detectors": len(det_aggs),
                    "bin_seconds": bin_s,
                    "interval_index": bi,
                    "interval_start_s": float(bi * bin_s),
                    "interval_end_s": float((bi + 1) * bin_s),
                    "occupancy_pct_mean": _csv_num(occ_pct),
                    "occupancy_fraction_mean": _csv_num(occ_frac),
                    "speed_mps_mean": spd_out,
                    "veh_count_sum": float(sum(a["veh_count_sum"] for a in det_aggs)),
                    "veh_entered_sum": float(sum(a["veh_entered_sum"] for a in det_aggs)),
                    "jam_vehicles_max": _csv_num(
                        max(
                            (
                                a["jam_vehicles_max"]
                                for a in det_aggs
                                if not (isinstance(a["jam_vehicles_max"], float) and math.isnan(a["jam_vehicles_max"]))
                            ),
                            default=math.nan,
                        )
                    ),
                    "time_loss_mean": _csv_num(_mean(a["time_loss_mean"] for a in det_aggs)),
                    "congestion_level": congestion_level(occ_frac),
                    "e2_native_period_s": native_period,
                    "e2_subbin_warning": e2_subbin_warn,
                    "speed_fill_policy": speed_fill,
                }
            )
    rows.sort(
        key=lambda r: (r["interval_index"], r["junction_id"], r["functional_group"], r["detector_class"])
    )
    return rows


JUNCTION_GROUP_FIELDS = [
    "run_id",
    "junction_id",
    "junction_label",
    "functional_group",
    "detector_class",
    "n_detectors",
    "bin_seconds",
    "interval_index",
    "interval_start_s",
    "interval_end_s",
    "occupancy_pct_mean",
    "occupancy_fraction_mean",
    "speed_mps_mean",
    "veh_count_sum",
    "veh_entered_sum",
    "jam_vehicles_max",
    "time_loss_mean",
    "congestion_level",
    "e2_native_period_s",
    "e2_subbin_warning",
    "speed_fill_policy",
]


# --------------------------------------------------------------------------- #
# demand (intended) vs actual (completed)
# --------------------------------------------------------------------------- #
def _vehicle_category(vtype: str, vid: str) -> str:
    t = (vtype or "").lower()
    if t.startswith("puv"):
        return "puv"
    if t.startswith("veh_") or t.startswith("priv"):
        return "campus" if "_campus_" in vid else "private"
    if "bike" in t or "bicycle" in t:
        return "bicycle"
    return "other"


def parse_intended_demand(rou_paths: list[Path]) -> dict[tuple[str, str], dict[str, float]]:
    """
    Intended vehicles per (category, vtype) from .rou.xml input(s).
    - ``<flow vehsPerHour>`` / ``<flow number>`` -> expected vehicle count.
    - ``<vehicle>``                              -> 1 each (explicit PUV departures).
    """
    out: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: {"intended_vehicles": 0.0, "n_flows": 0.0, "n_explicit_vehicles": 0.0}
    )
    for rou in rou_paths:
        if not rou.is_file():
            continue
        try:
            root = ET.parse(rou).getroot()
        except ET.ParseError:
            continue
        for el in root.iter():
            tag = _local_tag(el)
            if tag == "flow":
                vid = el.get("id") or ""
                vtype = el.get("type") or el.get("vType") or "unknown"
                cat = _vehicle_category(vtype, vid)
                key = (cat, vtype)
                number = el.get("number")
                if number is not None:
                    n = float(_i(number))
                else:
                    vph = _f(el.get("vehsPerHour"))
                    if math.isnan(vph):
                        vph = _f(el.get("perHour"))
                    begin = _f(el.get("begin"))
                    end = _f(el.get("end"))
                    dur_h = (end - begin) / 3600.0 if (not math.isnan(begin) and not math.isnan(end)) else math.nan
                    n = vph * dur_h if (not math.isnan(vph) and not math.isnan(dur_h)) else 0.0
                out[key]["intended_vehicles"] += n
                out[key]["n_flows"] += 1.0
            elif tag == "vehicle":
                vid = el.get("id") or ""
                vtype = el.get("type") or el.get("vType") or "unknown"
                cat = _vehicle_category(vtype, vid)
                key = (cat, vtype)
                out[key]["intended_vehicles"] += 1.0
                out[key]["n_explicit_vehicles"] += 1.0
    return out


def parse_completed_trips(tripinfo_path: Path) -> dict[tuple[str, str], dict[str, float]]:
    """Completed trips + mean duration per (category, vtype) from tripinfo.xml."""
    acc: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: {"completed_trips": 0.0, "dur_sum": 0.0}
    )
    if not tripinfo_path.is_file():
        return acc
    try:
        for _ev, el in ET.iterparse(tripinfo_path, events=("end",)):
            if _local_tag(el) != "tripinfo":
                continue
            vid = el.get("id") or ""
            vtype = el.get("vType") or el.get("type") or "unknown"
            cat = _vehicle_category(vtype, vid)
            key = (cat, vtype)
            acc[key]["completed_trips"] += 1.0
            dur = _f(el.get("duration"))
            if not math.isnan(dur):
                acc[key]["dur_sum"] += dur
            el.clear()
    except ET.ParseError:
        pass
    return acc


def build_demand_vs_actual_rows(
    run_id: str,
    intended: dict[tuple[str, str], dict[str, float]],
    completed: dict[tuple[str, str], dict[str, float]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    keys = set(intended) | set(completed)
    for cat, vtype in sorted(keys):
        intd = intended.get((cat, vtype), {})
        comp = completed.get((cat, vtype), {})
        intended_veh = float(intd.get("intended_vehicles", 0.0))
        completed_trips = float(comp.get("completed_trips", 0.0))
        dur_sum = float(comp.get("dur_sum", 0.0))
        rate = (completed_trips / intended_veh) if intended_veh > 0 else math.nan
        rows.append(
            {
                "run_id": run_id,
                "category": cat,
                "vtype": vtype,
                "intended_vehicles": round(intended_veh, 4),
                "n_flows": int(intd.get("n_flows", 0.0)),
                "n_explicit_vehicles": int(intd.get("n_explicit_vehicles", 0.0)),
                "completed_trips": int(completed_trips),
                "completion_rate": _csv_num(rate),
                "mean_trip_duration_s": _csv_num(
                    (dur_sum / completed_trips) if completed_trips > 0 else math.nan
                ),
            }
        )
    return rows


DEMAND_FIELDS = [
    "run_id",
    "category",
    "vtype",
    "intended_vehicles",
    "n_flows",
    "n_explicit_vehicles",
    "completed_trips",
    "completion_rate",
    "mean_trip_duration_s",
]


# --------------------------------------------------------------------------- #
# summary.xml -> network backlog + binned gridlock-state series
# --------------------------------------------------------------------------- #
def parse_summary_steps(summary_path: Path) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    if not summary_path.is_file():
        return steps
    try:
        for _ev, el in ET.iterparse(summary_path, events=("end",)):
            if _local_tag(el) != "step":
                continue
            t = _f(el.get("time"))
            if math.isnan(t):
                el.clear()
                continue
            steps.append(
                {
                    "time": t,
                    "loaded": _i(el.get("loaded")),
                    "inserted": _i(el.get("inserted")),
                    "running": _i(el.get("running")),
                    "waiting": _i(el.get("waiting")),
                    "halting": _i(el.get("halting")),
                    "arrived": _i(el.get("arrived")),
                    "ended": _i(el.get("ended")),
                    "discarded": _i(el.get("discarded")),
                    "collisions": _i(el.get("collisions")),
                    "teleports": _i(el.get("teleports")),
                    "meanSpeedRelative": _f(el.get("meanSpeedRelative")),
                    "meanWaitingTime": _f(el.get("meanWaitingTime")),
                }
            )
            el.clear()
    except ET.ParseError:
        pass
    steps.sort(key=lambda r: r["time"])
    return steps


def build_network_summary_row(run_id: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    if not steps:
        return {"run_id": run_id}
    last = steps[-1]
    loaded = last["loaded"]
    inserted = last["inserted"]
    discarded = last["discarded"]
    # Vehicles loaded but never inserted (held at origin) + actively discarded =
    # the network's unrealized demand. A cleaner gridlock signal than the original
    # "intended - (departed + running)" which double-counted running vehicles.
    backlog_not_inserted = max(0, loaded - inserted)
    unrealized_pct = (backlog_not_inserted / loaded * 100.0) if loaded > 0 else math.nan
    return {
        "run_id": run_id,
        "sim_end_time_s": last["time"],
        "loaded_total": loaded,
        "inserted_total": inserted,
        "discarded_total": discarded,
        "arrived_total": last["arrived"],
        "running_at_end": last["running"],
        "waiting_at_end": last["waiting"],
        "backlog_not_inserted": backlog_not_inserted,
        "unrealized_demand_pct": _csv_num(unrealized_pct),
        "collisions_total": last["collisions"],
        "teleports_total": last["teleports"],
    }


NETWORK_SUMMARY_FIELDS = [
    "run_id",
    "sim_end_time_s",
    "loaded_total",
    "inserted_total",
    "discarded_total",
    "arrived_total",
    "running_at_end",
    "waiting_at_end",
    "backlog_not_inserted",
    "unrealized_demand_pct",
    "collisions_total",
    "teleports_total",
]


def build_network_timeseries_rows(
    run_id: str, steps: list[dict[str, Any]], bin_s: int
) -> list[dict[str, Any]]:
    if not steps:
        return []
    by_bin: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for s in steps:
        by_bin[_bin_index(s["time"], bin_s)].append(s)
    rows: list[dict[str, Any]] = []
    for bi, bsteps in sorted(by_bin.items()):
        first, last = bsteps[0], bsteps[-1]
        rows.append(
            {
                "run_id": run_id,
                "bin_seconds": bin_s,
                "interval_index": bi,
                "interval_start_s": float(bi * bin_s),
                "interval_end_s": float((bi + 1) * bin_s),
                "inserted_delta": last["inserted"] - first["inserted"],
                "arrived_delta": last["arrived"] - first["arrived"],
                "mean_running": _mean(float(s["running"]) for s in bsteps),
                "mean_waiting": _mean(float(s["waiting"]) for s in bsteps),
                "mean_halting": _mean(float(s["halting"]) for s in bsteps),
                "backlog_not_inserted_end": max(0, last["loaded"] - last["inserted"]),
                "mean_speed_relative": _mean(
                    s["meanSpeedRelative"]
                    for s in bsteps
                    if 0 <= s["meanSpeedRelative"] <= 1.5
                ),
                "mean_waiting_time_s": _mean(
                    s["meanWaitingTime"] for s in bsteps if s["meanWaitingTime"] >= 0
                ),
                "collisions_delta": last["collisions"] - first["collisions"],
                "teleports_delta": last["teleports"] - first["teleports"],
            }
        )
    # NaN -> "" for CSV friendliness
    for r in rows:
        for k, v in list(r.items()):
            r[k] = _csv_num(v) if isinstance(v, float) else v
    return rows


NETWORK_TS_FIELDS = [
    "run_id",
    "bin_seconds",
    "interval_index",
    "interval_start_s",
    "interval_end_s",
    "inserted_delta",
    "arrived_delta",
    "mean_running",
    "mean_waiting",
    "mean_halting",
    "backlog_not_inserted_end",
    "mean_speed_relative",
    "mean_waiting_time_s",
    "collisions_delta",
    "teleports_delta",
]


# --------------------------------------------------------------------------- #
# orchestration
# --------------------------------------------------------------------------- #
def _write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _find_rou_files(run_dir: Path, run_id: str) -> list[Path]:
    gen = run_dir.parent
    paths = [
        gen / f"{run_id}.rou.xml",
        gen / f"{run_id}_demand_supplement.rou.xml",
    ]
    return [p for p in paths if p.is_file()]


def process_run(
    run_dir: Path,
    config_path: Path,
    bin_s: int,
    speed_fill: str,
    out_dir: Path | None,
) -> dict[str, list[dict[str, Any]]]:
    run_dir = run_dir.resolve()
    run_id = run_dir.name
    out = (out_dir or run_dir).resolve()

    mapping = load_detector_mapping(config_path)

    jg_rows = build_junction_group_rows(run_dir, run_id, mapping, bin_s, speed_fill)

    rou_paths = _find_rou_files(run_dir, run_id)
    intended = parse_intended_demand(rou_paths)
    completed = parse_completed_trips(run_dir / "tripinfo.xml")
    dem_rows = build_demand_vs_actual_rows(run_id, intended, completed)

    steps = parse_summary_steps(run_dir / "summary.xml")
    net_summary = build_network_summary_row(run_id, steps)
    net_ts = build_network_timeseries_rows(run_id, steps, bin_s)

    _write_csv(out / "bayes_junction_group_stats.csv", JUNCTION_GROUP_FIELDS, jg_rows)
    _write_csv(out / "bayes_demand_vs_actual.csv", DEMAND_FIELDS, dem_rows)
    _write_csv(out / "bayes_network_summary.csv", NETWORK_SUMMARY_FIELDS, [net_summary] if net_summary.get("loaded_total") is not None or len(net_summary) > 1 else [])
    _write_csv(out / "bayes_network_timeseries.csv", NETWORK_TS_FIELDS, net_ts)

    print(
        f"[{run_id}] junction_group={len(jg_rows)} rows, demand={len(dem_rows)} rows, "
        f"network_ts={len(net_ts)} bins -> {out}"
    )
    return {
        "junction_group": jg_rows,
        "demand": dem_rows,
        "network_summary": [net_summary] if len(net_summary) > 1 else [],
        "network_ts": net_ts,
    }


def _autodetect_runs(gen_dir: Path) -> list[Path]:
    runs: list[Path] = []
    if not gen_dir.is_dir():
        return runs
    for child in sorted(gen_dir.iterdir()):
        if child.is_dir() and (child / "summary.xml").is_file() and (child / "detectors").is_dir():
            runs.append(child)
    return runs


def main() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run-dir", type=Path, nargs="*", default=None, help="Run folder(s) under data/generated/.")
    p.add_argument("--all-runs", action="store_true", help="Process every run under data/generated/ with summary.xml + detectors/.")
    p.add_argument("--config", type=Path, default=repo_root / "config" / "corridor_config.json", help="corridor_config.json (signal_control mapping).")
    p.add_argument("--bin-seconds", type=int, default=DEFAULT_BIN_S, help=f"Bin width (default {DEFAULT_BIN_S}). E2 keeps its native 300 s period; smaller bins flag e2_subbin_warning.")
    p.add_argument("--speed-fill", choices=["nan", "zero"], default="nan", help="How to fill mean speed when no vehicle was observed (default nan -> empty cell).")
    p.add_argument("--out-dir", type=Path, default=None, help="Override per-run output dir (default: the run folder).")
    p.add_argument("--combined-out", type=Path, default=repo_root / "data" / "generated" / "bayes_exploratory", help="Folder for combined cross-run CSVs (default: data/generated/bayes_exploratory).")
    args = p.parse_args()

    if args.bin_seconds <= 0:
        raise SystemExit("--bin-seconds must be > 0")

    runs: list[Path] = []
    if args.all_runs:
        runs = _autodetect_runs((repo_root / "data" / "generated"))
    if args.run_dir:
        runs += [r for r in args.run_dir]
    # de-dup preserving order
    seen: set[str] = set()
    uniq: list[Path] = []
    for r in runs:
        rs = str(r.resolve())
        if rs not in seen:
            seen.add(rs)
            uniq.append(r)
    runs = uniq

    if not runs:
        raise SystemExit("No runs to process. Pass --run-dir <folder> or --all-runs.")

    combined: dict[str, list[dict[str, Any]]] = {
        "junction_group": [],
        "demand": [],
        "network_summary": [],
        "network_ts": [],
    }
    for run_dir in runs:
        rd = run_dir.expanduser()
        if not rd.is_dir():
            print(f"Skip (not a directory): {rd}")
            continue
        res = process_run(rd, args.config, args.bin_seconds, args.speed_fill, args.out_dir)
        for k in combined:
            combined[k].extend(res[k])

    if len(runs) > 1:
        co = args.combined_out.expanduser().resolve()
        _write_csv(co / "bayes_junction_group_stats_all.csv", JUNCTION_GROUP_FIELDS, combined["junction_group"])
        _write_csv(co / "bayes_demand_vs_actual_all.csv", DEMAND_FIELDS, combined["demand"])
        _write_csv(co / "bayes_network_summary_all.csv", NETWORK_SUMMARY_FIELDS, combined["network_summary"])
        _write_csv(co / "bayes_network_timeseries_all.csv", NETWORK_TS_FIELDS, combined["network_ts"])
        print(f"Wrote combined cross-run CSVs -> {co}")


if __name__ == "__main__":
    main()
