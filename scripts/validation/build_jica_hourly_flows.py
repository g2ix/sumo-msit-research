#!/usr/bin/env python3
"""
Build ``data/validation/jica_hourly_flows.csv`` for GEH/MAPE calibration.

Creates one row per (scenario × calibration E1 detector × clock-aligned hour bin
within the scenario KPI window). Observed flows start empty unless supplied via
``--video-counts`` or ``--fill-demand-proxy``.

Usage::

    python scripts/validation/build_jica_hourly_flows.py
    python scripts/validation/build_jica_hourly_flows.py --validate
    python scripts/validation/build_jica_hourly_flows.py --video-counts data/validation/video_counts.csv
    python scripts/validation/build_jica_hourly_flows.py --fill-demand-proxy --validate
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from sim.builder.demand_parser import SCENARIO_ID_MAP, DemandParser  # noqa: E402

DEFAULT_OUT = _PROJECT_ROOT / "data" / "validation" / "jica_hourly_flows.csv"
DEFAULT_CALIB = _PROJECT_ROOT / "config" / "validation" / "calibration_detectors.json"
DEFAULT_VIDEO_TEMPLATE = _PROJECT_ROOT / "data" / "validation" / "video_counts_template.csv"
SCENARIOS_DIR = _PROJECT_ROOT / "config" / "scenarios"

CORE_SCENARIOS: tuple[str, ...] = (
    "base_offpeak_1",
    "base_offpeak_2",
    "base_normal_1",
    "base_normal_2",
    "base_normal_3",
    "base_peak_1",
    "base_peak_2",
)

CSV_FIELDS: tuple[str, ...] = (
    "row_id",
    "scenario_id",
    "time_band_id",
    "junction_key",
    "junction_label",
    "detector_id",
    "approach",
    "hour_label",
    "hour_start_sec",
    "hour_end_sec",
    "bin_hours",
    "flow_unit",
    "observed_flow_vehph",
    "data_source",
    "source_reference",
    "notes",
)


@dataclass(frozen=True)
class HourBin:
    start_sec: int
    end_sec: int

    @property
    def bin_hours(self) -> float:
        return max((self.end_sec - self.start_sec) / 3600.0, 1e-9)

    @property
    def hour_label(self) -> str:
        return f"{_sec_to_hhmm(self.start_sec)}-{_sec_to_hhmm(self.end_sec)}"


def _sec_to_hhmm(sec: int) -> str:
    sec = max(sec, 0) % 86400
    h, rem = divmod(sec, 3600)
    m, _ = divmod(rem, 60)
    return f"{h:02d}:{m:02d}"


def iter_clock_hour_bins(kpi_begin: float, kpi_end: float) -> list[HourBin]:
    """Split [kpi_begin, kpi_end) into clock-aligned sub-hour bins."""
    begin = int(math.floor(kpi_begin))
    end = int(math.ceil(kpi_end))
    if end <= begin:
        return []

    bins: list[HourBin] = []
    t = begin
    while t < end:
        next_boundary = ((t // 3600) + 1) * 3600
        bin_end = min(next_boundary, end)
        if bin_end > t:
            bins.append(HourBin(start_sec=t, end_sec=bin_end))
        t = bin_end
    return bins


def load_scenario(scenario_id: str) -> dict[str, Any]:
    path = SCENARIOS_DIR / f"{scenario_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Scenario not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_calibration_detectors(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return list(raw.get("sites", []))


def count_demand_vehicles(demand_stem: str) -> int:
    demand_path = _PROJECT_ROOT / "config" / "demand" / f"{demand_stem}.json"
    if not demand_path.is_file():
        return 0
    data = json.loads(demand_path.read_text(encoding="utf-8"))
    total = 0
    flows = data.get("flows_main_corridors", {})
    if isinstance(flows, dict):
        for corridor in flows.values():
            if isinstance(corridor, dict):
                for n in corridor.values():
                    try:
                        total += int(n)
                    except (TypeError, ValueError):
                        continue
    macro = data.get("macro_composition")
    if isinstance(macro, dict):
        for block in macro.values():
            if isinstance(block, dict):
                for n in block.values():
                    try:
                        total += int(n)
                    except (TypeError, ValueError):
                        continue
    return total


def demand_proxy_vehph(scenario_id: str, bin_hours: float) -> float | None:
    """
    Rough corridor-average veh/hr from demand JSON totals.

    Divided equally across all calibration detectors — **not** detector-specific.
    Mark rows ``data_source=demand_proxy``; replace with JICA/video before thesis.
    """
    stem = SCENARIO_ID_MAP.get(scenario_id)
    if not stem:
        return None
    scenario = load_scenario(scenario_id)
    kpi_begin = float(scenario.get("kpi_collection_begin", 0))
    kpi_end = float(scenario.get("kpi_collection_end", kpi_begin))
    window_hours = max((kpi_end - kpi_begin) / 3600.0, 1e-9)
    total_veh = count_demand_vehicles(stem)
    if total_veh <= 0:
        return None
    corridor_vph = total_veh / window_hours
    n_detectors = sum(len(site.get("detectors", [])) for site in load_calibration_detectors(DEFAULT_CALIB))
    if n_detectors <= 0:
        return None
    return corridor_vph / n_detectors


def build_skeleton_rows(
    scenarios: Iterable[str],
    calibration_path: Path,
    *,
    fill_demand_proxy: bool = False,
) -> list[dict[str, str]]:
    sites = load_calibration_detectors(calibration_path)
    rows: list[dict[str, str]] = []

    for scenario_id in scenarios:
        scenario = load_scenario(scenario_id)
        time_band_id = str(scenario.get("time_band_id", ""))
        kpi_begin = float(scenario.get("kpi_collection_begin", scenario.get("sumo_begin", 0)))
        kpi_end = float(scenario.get("kpi_collection_end", scenario.get("sumo_end", kpi_begin)))
        bins = iter_clock_hour_bins(kpi_begin, kpi_end)

        for site in sites:
            junction_key = str(site.get("junction_key", ""))
            junction_label = str(site.get("label", junction_key))
            for det in site.get("detectors", []):
                detector_id = str(det.get("detector_id", ""))
                approach = str(det.get("approach", ""))
                for b in bins:
                    row_id = f"{scenario_id}_{detector_id}_{b.start_sec}_{b.end_sec}"
                    observed = ""
                    data_source = "pending_jica"
                    source_ref = ""
                    notes = "Replace observed_flow_vehph with JICA report or video manual count."
                    if fill_demand_proxy:
                        proxy = demand_proxy_vehph(scenario_id, b.bin_hours)
                        if proxy is not None:
                            observed = f"{proxy:.2f}"
                            data_source = "demand_proxy"
                            source_ref = f"config/demand/{SCENARIO_ID_MAP.get(scenario_id, '')}.json"
                            notes = (
                                "INTERIM ONLY: equal-split corridor demand proxy. "
                                "Replace with JICA or video before final thesis calibration."
                            )
                    rows.append(
                        {
                            "row_id": row_id,
                            "scenario_id": scenario_id,
                            "time_band_id": time_band_id,
                            "junction_key": junction_key,
                            "junction_label": junction_label,
                            "detector_id": detector_id,
                            "approach": approach,
                            "hour_label": b.hour_label,
                            "hour_start_sec": str(b.start_sec),
                            "hour_end_sec": str(b.end_sec),
                            "bin_hours": f"{b.bin_hours:.6f}",
                            "flow_unit": "vehph",
                            "observed_flow_vehph": observed,
                            "data_source": data_source,
                            "source_reference": source_ref,
                            "notes": notes,
                        }
                    )
    return rows


def load_video_counts(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def apply_video_counts(rows: list[dict[str, str]], video_rows: list[dict[str, str]]) -> int:
    """
    Merge video manual counts into skeleton rows.

    Video CSV must include: scenario_id, detector_id, hour_start_sec, hour_end_sec,
    total_veh (count in interval). Converts to veh/hr using bin duration.
    """
    index: dict[tuple[str, str, str, str], dict[str, str]] = {}
    for row in rows:
        key = (
            row["scenario_id"],
            row["detector_id"],
            row["hour_start_sec"],
            row["hour_end_sec"],
        )
        index[key] = row

    updated = 0
    for v in video_rows:
        scenario_id = v.get("scenario_id", "").strip()
        detector_id = v.get("detector_id", "").strip()
        start = v.get("hour_start_sec", v.get("interval_start_sec", "")).strip()
        end = v.get("hour_end_sec", v.get("interval_end_sec", "")).strip()
        if not (scenario_id and detector_id and start and end):
            continue
        key = (scenario_id, detector_id, start, end)
        target = index.get(key)
        if target is None:
            continue
        try:
            total_veh = float(v.get("total_veh", "") or v.get("vehicle_count", ""))
            bin_hours = float(target["bin_hours"])
        except (TypeError, ValueError):
            continue
        target["observed_flow_vehph"] = f"{total_veh / bin_hours:.2f}"
        target["data_source"] = "video_manual"
        target["source_reference"] = v.get("source_reference", v.get("counter_id", "video_counts.csv"))
        target["notes"] = v.get("notes", "From field video manual count.")
        updated += 1
    return updated


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(CSV_FIELDS))
        writer.writeheader()
        writer.writerows(rows)


def write_video_template(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = [
        "scenario_id",
        "detector_id",
        "junction_key",
        "hour_start_sec",
        "hour_end_sec",
        "hour_label",
        "veh_passenger",
        "veh_motorcycle",
        "puv_traditional",
        "puv_modern",
        "puv_bus",
        "veh_bicycle",
        "veh_coaster",
        "veh_cargo_van",
        "total_veh",
        "counter_id",
        "source_reference",
        "notes",
    ]
    example = {
        "scenario_id": "base_peak_1",
        "detector_id": "e1_cab_a_left",
        "junction_key": "cab",
        "hour_start_sec": "25200",
        "hour_end_sec": "28800",
        "hour_label": "07:00-08:00",
        "veh_passenger": "",
        "veh_motorcycle": "",
        "puv_traditional": "",
        "puv_modern": "",
        "puv_bus": "",
        "veh_bicycle": "",
        "veh_coaster": "",
        "veh_cargo_van": "",
        "total_veh": "",
        "counter_id": "field_video_cab_2026-03-15",
        "source_reference": "USC Talamban gate video, 15-min intervals aggregated",
        "notes": "Fill class counts or total_veh only",
    }
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        writer.writerow(example)


def validate_rows(rows: list[dict[str, str]]) -> bool:
    ok = True
    if not rows:
        print("[FAIL] no rows generated", file=sys.stderr)
        return False

    scenarios = {r["scenario_id"] for r in rows}
    missing_obs = sum(1 for r in rows if not str(r.get("observed_flow_vehph", "")).strip())
    print(f"[{'PASS' if len(scenarios) == len(CORE_SCENARIOS) else 'FAIL'}] scenarios: {len(scenarios)}/{len(CORE_SCENARIOS)}")
    print(f"[INFO] rows: {len(rows)}")
    print(f"[INFO] pending observed flow: {missing_obs} row(s)")
    for scenario_id in CORE_SCENARIOS:
        n = sum(1 for r in rows if r["scenario_id"] == scenario_id)
        print(f"  {scenario_id}: {n} row(s)")
    if missing_obs == len(rows):
        print("[WARN] All observed_flow_vehph empty — add JICA or video counts before GEH/MAPE phase.")
    return ok


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--calibration-config", type=Path, default=DEFAULT_CALIB)
    parser.add_argument(
        "--scenarios",
        type=str,
        default=",".join(CORE_SCENARIOS),
        help="Comma-separated scenario ids (default: seven core bands)",
    )
    parser.add_argument(
        "--video-counts",
        type=Path,
        default=None,
        help="Optional video manual-count CSV to merge into observed_flow_vehph",
    )
    parser.add_argument(
        "--fill-demand-proxy",
        action="store_true",
        help="Fill interim observed flows from demand JSON (not for final thesis)",
    )
    parser.add_argument(
        "--write-video-template",
        action="store_true",
        help=f"Also write {DEFAULT_VIDEO_TEMPLATE.name}",
    )
    parser.add_argument("--validate", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    scenarios = [s.strip() for s in args.scenarios.split(",") if s.strip()]

    rows = build_skeleton_rows(
        scenarios,
        args.calibration_config.expanduser().resolve(),
        fill_demand_proxy=args.fill_demand_proxy,
    )

    if args.video_counts is not None:
        video_path = args.video_counts.expanduser().resolve()
        if not video_path.is_file():
            print(f"Video counts file not found: {video_path}", file=sys.stderr)
            return 2
        n = apply_video_counts(rows, load_video_counts(video_path))
        print(f"Merged {n} video count row(s) from {video_path}")

    out_path = args.out.expanduser().resolve()
    write_csv(out_path, rows)
    print(f"Wrote {out_path} ({len(rows)} rows)")

    if args.write_video_template or not DEFAULT_VIDEO_TEMPLATE.is_file():
        write_video_template(DEFAULT_VIDEO_TEMPLATE)
        print(f"Wrote {DEFAULT_VIDEO_TEMPLATE}")

    if args.validate:
        return 0 if validate_rows(rows) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
