#!/usr/bin/env python3
"""
Build a long-format ``detector_300s_bayesian_report.csv`` from SUMO per-detector
output files in ``output/`` (e1 = induction loop, e2 = lane area), aligned to
300 s bins for Bayesian / congestion analysis.

- e1 / e2 files with 300 s reporting are read as-is.
- e1 files with 1 s period are aggregated to 300 s (mean flow/occupancy/speed;
  sum of nVehContrib, nVehEntered).

Optionally merges binned ``summary.xml`` (per-interval network stress + efficiency).

Congestion_Level: Low / Moderate / High from occupancy **fraction** (SUMO % / 100)
with thresholds 0.1 and 0.3 (e2 uses meanOccupancy; e1 uses occupancy).
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any


BIN_S = 300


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


def congestion_level(occ_frac: float) -> str:
    if math.isnan(occ_frac):
        return "Unknown"
    if occ_frac < 0.1:
        return "Low"
    if occ_frac <= 0.3:
        return "Moderate"
    return "High"


def parse_summary_to_300s(summary_path: Path) -> dict[int, dict[str, float]]:
    """Map interval_index -> summary aggregates for 300s bins."""
    tree = ET.parse(summary_path)
    root = tree.getroot()
    steps: list[dict[str, Any]] = []
    for el in root.iter("step"):
        t = _f(el.get("time"))
        if math.isnan(t):
            continue
        steps.append(
            {
                "time": t,
                "inserted": _i(el.get("inserted")),
                "arrived": _i(el.get("arrived")),
                "collisions": _i(el.get("collisions")),
                "teleports": _i(el.get("teleports")),
                "meanSpeedRelative": _f(el.get("meanSpeedRelative")),
                "meanWaitingTime": _f(el.get("meanWaitingTime")),
            }
        )
    steps.sort(key=lambda r: r["time"])
    if not steps:
        return {}
    by_bin: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for s in steps:
        bi = int(s["time"] // BIN_S)
        by_bin[bi].append(s)
    out: dict[int, dict[str, float]] = {}
    for bi, bin_steps in by_bin.items():
        if not bin_steps:
            continue
        first, last = bin_steps[0], bin_steps[-1]
        msp = [x["meanSpeedRelative"] for x in bin_steps if 0 <= x["meanSpeedRelative"] <= 1.5]
        mwt = [x["meanWaitingTime"] for x in bin_steps if x["meanWaitingTime"] >= 0]
        out[bi] = {
            "traffic_volume_inserted_delta": float(
                last["inserted"] - first["inserted"]
            ),
            "throughput_arrived_delta": float(last["arrived"] - first["arrived"]),
            "collisions_delta": float(last["collisions"] - first["collisions"]),
            "teleports_delta": float(last["teleports"] - first["teleports"]),
            "network_mean_speed_relative": (
                statistics.fmean(msp) if msp else float("nan")
            ),
            "network_mean_waiting_time": (
                statistics.fmean(mwt) if mwt else float("nan")
            ),
        }
    return out


def _interval_bucket(begin: float) -> int:
    return int(begin // BIN_S)


def _process_e1_path(path: Path) -> list[dict[str, Any]]:
    det_id = path.stem
    rows_out: list[dict[str, Any]] = []
    root = ET.parse(path).getroot()
    ivs: list[ET.Element] = list(root.iter("interval"))
    if not ivs:
        return rows_out
    w0 = _f(ivs[0].get("begin"))
    w1 = _f(ivs[0].get("end"))
    width = w1 - w0 if not math.isnan(w0) and not math.isnan(w1) else 0.0
    if width < 5 and len(ivs) > 1000:
        # 1 s (or very fine) — aggregate to 300 s
        buckets: dict[
            int, list[dict[str, Any]]
        ] = defaultdict(list)
        for el in ivs:
            b = _f(el.get("begin"))
            if math.isnan(b):
                continue
            bi = _interval_bucket(b)
            flow = _f(el.get("flow"))
            occ = _f(el.get("occupancy"))
            spd = _f(el.get("speed"))
            buckets[bi].append(
                {
                    "flow": flow,
                    "occ": occ,
                    "spd": spd,
                    "nvc": _i(el.get("nVehContrib")),
                    "nve": _i(el.get("nVehEntered")),
                }
            )
        for bi, xs in sorted(buckets.items()):
            t0 = bi * BIN_S
            t1 = t0 + BIN_S
            flows = [a["flow"] for a in xs if not math.isnan(a["flow"])]
            occs = [a["occ"] for a in xs if not math.isnan(a["occ"])]
            spds = [a["spd"] for a in xs if not math.isnan(a["spd"]) and a["spd"] >= 0]
            nvc = sum(a["nvc"] for a in xs)
            nve = sum(a["nve"] for a in xs)
            fmean = statistics.fmean(flows) if flows else float("nan")
            omean = statistics.fmean(occs) if occs else float("nan")
            smean = statistics.fmean(spds) if spds else float("nan")
            occ_f = omean / 100.0 if not math.isnan(omean) else float("nan")
            rows_out.append(
                {
                    "detector_id": det_id,
                    "detector_class": "e1_induction",
                    "interval_index": bi,
                    "interval_start_s": float(t0),
                    "interval_end_s": float(t1),
                    "e1_aggregated_from_1s": 1.0,
                    "e1_flow": fmean,
                    "e1_occupancy_pct": omean,
                    "e1_occupancy_fraction": occ_f,
                    "e1_speed": smean,
                    "e1_nVehContrib_sum": float(nvc),
                    "e1_nVehEntered_sum": float(nve),
                }
            )
    else:
        for el in ivs:
            b0 = _f(el.get("begin"))
            b1 = _f(el.get("end"))
            if math.isnan(b0):
                continue
            bi = _interval_bucket(b0)
            omean = _f(el.get("occupancy"))
            occ_f = omean / 100.0 if not math.isnan(omean) else float("nan")
            fmean = _f(el.get("flow"))
            smean = _f(el.get("speed"))
            if not math.isnan(smean) and smean < 0:
                smean = float("nan")
            rows_out.append(
                {
                    "detector_id": det_id,
                    "detector_class": "e1_induction",
                    "interval_index": bi,
                    "interval_start_s": b0,
                    "interval_end_s": b1
                    if not math.isnan(b1)
                    else b0 + BIN_S,
                    "e1_aggregated_from_1s": 0.0,
                    "e1_flow": fmean,
                    "e1_occupancy_pct": omean,
                    "e1_occupancy_fraction": occ_f,
                    "e1_speed": smean,
                    "e1_nVehContrib_sum": float(_i(el.get("nVehContrib"))),
                    "e1_nVehEntered_sum": float(_i(el.get("nVehEntered"))),
                }
            )
    return rows_out


def _process_e2_path(path: Path) -> list[dict[str, Any]]:
    det_id = path.stem
    rows: list[dict[str, Any]] = []
    root = ET.parse(path).getroot()
    for el in root.iter("interval"):
        b0 = _f(el.get("begin"))
        b1 = _f(el.get("end"))
        if math.isnan(b0):
            continue
        bi = _interval_bucket(b0)
        mocc = _f(el.get("meanOccupancy"))
        mocc_f = mocc / 100.0 if not math.isnan(mocc) else float("nan")
        rows.append(
            {
                "detector_id": det_id,
                "detector_class": "e2_lane_area",
                "interval_index": bi,
                "interval_start_s": b0,
                "interval_end_s": b1 if not math.isnan(b1) else b0 + BIN_S,
                "e2_mean_occupancy_pct": mocc,
                "e2_max_occupancy_pct": _f(el.get("maxOccupancy")),
                "e2_mean_occupancy_fraction": mocc_f,
                "e2_mean_speed": _f(el.get("meanSpeed")),
                "e2_mean_time_loss": _f(el.get("meanTimeLoss")),
                "e2_nVeh_entered": float(_i(el.get("nVehEntered"))),
                "e2_nVeh_left": float(_i(el.get("nVehLeft"))),
                "e2_max_jam_vehicles": _f(el.get("maxJamLengthInVehicles")),
                "e2_mean_vehicle_number": _f(el.get("meanVehicleNumber")),
            }
        )
    return rows


def _zone_tag(did: str) -> str:
    if "cab" in did:
        return "cab"
    if "usc" in did:
        return "usc"
    return "other"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--detector-dir",
        type=Path,
        default=Path("output"),
        help="Folder with e1_*.xml and e2_*.xml (default: output/)",
    )
    p.add_argument(
        "--run-id",
        type=str,
        default="",
        help="Scenario folder name, e.g. scenario_combined_fixed_42_1777507174760",
    )
    p.add_argument(
        "--out-csv",
        type=Path,
        default=None,
        help="Output CSV (default: data/generated/<run-id>/detector_300s_bayesian_report.csv)",
    )
    p.add_argument(
        "--summary-xml",
        type=Path,
        default=None,
        help="Optional summary.xml to merge binned network metrics (same 300s bins).",
    )
    args = p.parse_args()
    ddir: Path = args.detector_dir.expanduser().resolve()
    run_id = args.run_id.strip()
    if not run_id and args.summary_xml:
        # derive from path
        pth = args.summary_xml.resolve()
        if pth.name == "summary.xml":
            run_id = pth.parent.name
    if not run_id:
        run_id = "unknown_run"

    out = args.out_csv
    if out is None:
        out = (
            Path("data/generated")
            / run_id
            / "detector_300s_bayesian_report.csv"
        )
    out = out.expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    e1_files = sorted(ddir.glob("e1_*.xml"))
    e2_files = sorted(ddir.glob("e2_*.xml"))
    all_rows: list[dict[str, Any]] = []

    for f in e1_files:
        try:
            for r in _process_e1_path(f):
                r["run_id"] = run_id
                r["corridor_zone"] = _zone_tag(r["detector_id"])
                occf = r.get("e1_occupancy_fraction", float("nan"))
                r["congestion_level"] = congestion_level(
                    occf
                    if not math.isnan(occf)
                    else float("nan")
                )
                r["congestion_source"] = "e1_occupancy"
                for k in (
                    "e2_mean_occupancy_fraction",
                    "e2_mean_speed",
                    "e2_nVeh_entered",
                ):
                    r[k] = ""
                all_rows.append(r)
        except (ET.ParseError, OSError) as e:
            print(f"Skip e1 {f.name}: {e}")

    for f in e2_files:
        try:
            for r in _process_e2_path(f):
                r["run_id"] = run_id
                r["corridor_zone"] = _zone_tag(r["detector_id"])
                occf = r.get("e2_mean_occupancy_fraction", float("nan"))
                r["congestion_level"] = congestion_level(occf)
                r["congestion_source"] = "e2_meanOccupancy"
                for k in (
                    "e1_aggregated_from_1s",
                    "e1_flow",
                    "e1_occupancy_pct",
                    "e1_occupancy_fraction",
                    "e1_speed",
                    "e1_nVehContrib_sum",
                    "e1_nVehEntered_sum",
                ):
                    r[k] = ""
                all_rows.append(r)
        except (ET.ParseError, OSError) as e:
            print(f"Skip e2 {f.name}: {e}")

    summary_by_bin: dict[int, dict[str, float]] = {}
    sxml = args.summary_xml
    if sxml is not None and sxml.is_file():
        summary_by_bin = parse_summary_to_300s(sxml.expanduser().resolve())
    else:
        cand = out.parent / "summary.xml"
        if cand.is_file():
            print(f"Using {cand} for summary join")
            summary_by_bin = parse_summary_to_300s(cand)

    fieldnames = [
        "run_id",
        "detector_id",
        "detector_class",
        "corridor_zone",
        "interval_index",
        "interval_start_s",
        "interval_end_s",
        "e1_aggregated_from_1s",
        "e1_flow",
        "e1_occupancy_pct",
        "e1_occupancy_fraction",
        "e1_speed",
        "e1_nVehContrib_sum",
        "e1_nVehEntered_sum",
        "e2_mean_occupancy_pct",
        "e2_max_occupancy_pct",
        "e2_mean_occupancy_fraction",
        "e2_mean_speed",
        "e2_mean_time_loss",
        "e2_nVeh_entered",
        "e2_nVeh_left",
        "e2_max_jam_vehicles",
        "e2_mean_vehicle_number",
        "congestion_level",
        "congestion_source",
        "summary_traffic_volume_inserted_delta",
        "summary_throughput_arrived_delta",
        "summary_collisions_delta",
        "summary_teleports_delta",
        "summary_network_mean_speed_relative",
        "summary_network_mean_waiting_time",
    ]

    with out.open("w", newline="", encoding="utf-8") as fp:
        w = csv.DictWriter(fp, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in sorted(
            all_rows, key=lambda x: (x["interval_index"], x["detector_class"], x["detector_id"])
        ):
            bi = int(r["interval_index"])
            s = summary_by_bin.get(bi, {})
            r["summary_traffic_volume_inserted_delta"] = s.get(
                "traffic_volume_inserted_delta", ""
            )
            r["summary_throughput_arrived_delta"] = s.get("throughput_arrived_delta", "")
            r["summary_collisions_delta"] = s.get("collisions_delta", "")
            r["summary_teleports_delta"] = s.get("teleports_delta", "")
            v = s.get("network_mean_speed_relative", float("nan"))
            r["summary_network_mean_speed_relative"] = v if not math.isnan(v) else ""
            v2 = s.get("network_mean_waiting_time", float("nan"))
            r["summary_network_mean_waiting_time"] = v2 if not math.isnan(v2) else ""
            w.writerow(r)

    print(
        f"Wrote {out} ({len(all_rows)} rows from {len(e1_files)} e1 + {len(e2_files)} e2 files)"
    )


if __name__ == "__main__":
    main()
