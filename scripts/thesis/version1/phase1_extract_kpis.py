#!/usr/bin/env python3
"""
Phase 1 — Extract Table 7 KPIs per run (offline, read-only).

Reads ``phase0_run_index.csv`` (or scans runs directly). Reuses ``parse_tripinfo_kpis``
for K1/K5 and reconstructs K2/K3/K4 from ``detectors/*.xml``.

Usage::

    python scripts/thesis/version1/phase1_extract_kpis.py
    python scripts/thesis/version1/phase1_extract_kpis.py --validate
    python scripts/thesis/version1/phase1_extract_kpis.py --scenario base_normal_1 --seeds 56,57,58
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SCRIPT_DIR.parents[3]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from thesis_common import (  # noqa: E402
    CORE_SCENARIOS,
    DEFAULT_OUT_ROOT,
    DEFAULT_RUNS_ROOT,
    KPI_COLUMNS,
    ValidationReport,
    discover_runs,
    extract_offline_detector_kpis,
    load_scenario_dict,
    parse_seed_range,
    read_csv,
    write_csv,
)

from sim.collectors.kpi_collector import parse_tripinfo_kpis  # noqa: E402


def extract_run_kpis(run_dir: Path, scenario_id: str) -> dict[str, Any]:
    scenario = load_scenario_dict(scenario_id)
    kpi_begin = float(scenario.get("kpi_collection_begin", scenario.get("sumo_begin", 0)))
    kpi_end = float(scenario.get("kpi_collection_end", scenario.get("sumo_end", kpi_begin)))

    tripinfo_path = run_dir / "tripinfo.xml"
    trip = parse_tripinfo_kpis(tripinfo_path, kpi_begin, kpi_end)
    det = extract_offline_detector_kpis(run_dir, kpi_begin=kpi_begin, kpi_end=kpi_end)

    kpi_summary_path = run_dir / "kpi_summary.json"
    live_summary: dict[str, Any] = {}
    if kpi_summary_path.is_file():
        try:
            live_summary = json.loads(kpi_summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            live_summary = {}

    return {
        "kpi_window_begin": kpi_begin,
        "kpi_window_end": kpi_end,
        "k1_avd": float(trip.get("avd_mean", 0.0)),
        "k1_avd_std": float(trip.get("avd_std", 0.0)),
        "k5_sf_mean": float(trip.get("sf_mean", 0.0)),
        "k5_sf_std": float(trip.get("sf_std", 0.0)),
        "trip_count": int(trip.get("trip_count", 0)),
        "mean_trip_duration": float(trip.get("mean_duration", 0.0)),
        "k2_ql_mean": float(det["k2_ql_mean"]),
        "k3_tp_per_hour": float(det["k3_tp_per_hour"]),
        "k4_tct_mean": float(det["k4_tct_mean"]),
        "tp_total": int(det["tp_total"]),
        "tct_event_count": int(det["tct_event_count"]),
        "kpi_sample_count": int(det["kpi_sample_count"]),
        "has_live_kpi_summary": int(bool(live_summary)),
    }


def validate_phase1(rows: list[dict[str, Any]]) -> ValidationReport:
    report = ValidationReport(phase="phase1_extract_kpis")
    report.add("rows_extracted", len(rows) > 0, f"{len(rows)} KPI row(s)")

    zero_trips = sum(1 for r in rows if int(r.get("trip_count", 0)) == 0)
    report.add(
        "tripinfo_nonempty",
        zero_trips == 0,
        f"{zero_trips} run(s) with trip_count=0 in KPI window",
    )

    for kpi in KPI_COLUMNS:
        vals = [float(r[kpi]) for r in rows if r.get(kpi) not in ("", None)]
        finite = [v for v in vals if v == v]  # exclude nan
        report.add(
            f"{kpi}_finite",
            len(finite) == len(vals) and len(vals) > 0,
            f"{len(finite)}/{len(vals)} finite values",
        )

    live = sum(int(r.get("has_live_kpi_summary", 0)) for r in rows)
    if live:
        report.add(
            "live_kpi_summary_available",
            True,
            f"{live} run(s) have kpi_summary.json for cross-check",
        )

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument("--index-csv", type=Path, default=None, help="Default: <out-dir>/phase0_run_index.csv")
    parser.add_argument("--scenarios", type=str, default="")
    parser.add_argument("--seeds", type=str, default="")
    parser.add_argument("--ppo-junction", type=str, default="cab")
    parser.add_argument("--ppo-model-tag", type=str, default="")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    out = args.out_dir.expanduser().resolve()
    index_path = args.index_csv or (out / "phase0_run_index.csv")

    runs_meta: list[dict[str, str]] = []
    if index_path.is_file():
        runs_meta = read_csv(index_path)
        runs_meta = [r for r in runs_meta if r.get("is_complete") == "1"]

    if not runs_meta:
        scenarios = (
            [s.strip() for s in args.scenarios.split(",") if s.strip()]
            if args.scenarios
            else list(CORE_SCENARIOS)
        )
        seed_filter = parse_seed_range(args.seeds) if args.seeds else None
        discovered = discover_runs(
            args.runs_root.expanduser().resolve(),
            scenarios=scenarios,
            seeds=seed_filter,
            ppo_junction=args.ppo_junction,
            ppo_model_tag=args.ppo_model_tag or None,
        )
        runs_meta = [
            {
                "run_id": r.run_id,
                "run_dir": str(r.run_dir),
                "scenario_id": r.scenario_id,
                "algorithm": r.algorithm,
                "demand_seed": str(r.demand_seed),
                "junction_key": r.junction_key,
                "model_tag": r.model_tag,
            }
            for r in discovered
        ]

    rows: list[dict[str, Any]] = []
    for meta in runs_meta:
        run_dir = Path(meta["run_dir"])
        kpis = extract_run_kpis(run_dir, meta["scenario_id"])
        row = {
            "run_id": meta["run_id"],
            "scenario_id": meta["scenario_id"],
            "algorithm": meta["algorithm"],
            "demand_seed": int(meta["demand_seed"]),
            "junction_key": meta.get("junction_key", ""),
            "model_tag": meta.get("model_tag", ""),
            **kpis,
        }
        rows.append(row)
        if args.dry_run:
            print(
                f"  {row['run_id']}: AVD={row['k1_avd']:.2f} QL={row['k2_ql_mean']:.2f} "
                f"TP/hr={row['k3_tp_per_hour']:.0f} TCT={row['k4_tct_mean']:.1f} SF={row['k5_sf_mean']:.2f}",
            )

    if args.dry_run:
        print(f"Phase 1 dry-run: {len(rows)} run(s)")
        return 0

    out_path = out / "phase1_kpi_per_run.csv"
    fieldnames = [
        "run_id",
        "scenario_id",
        "algorithm",
        "demand_seed",
        "junction_key",
        "model_tag",
        "kpi_window_begin",
        "kpi_window_end",
        *KPI_COLUMNS,
        "k1_avd_std",
        "k5_sf_std",
        "trip_count",
        "mean_trip_duration",
        "tp_total",
        "tct_event_count",
        "kpi_sample_count",
        "has_live_kpi_summary",
    ]
    write_csv(out_path, rows, fieldnames)
    print(f"Wrote {out_path} ({len(rows)} rows)")

    if args.validate:
        report = validate_phase1(rows)
        report.write(out / "phase1_validation_report.txt")
        return 0 if report.ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
