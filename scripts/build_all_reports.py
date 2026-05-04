#!/usr/bin/env python3
"""
One-shot wrapper to generate all CSVs needed for analysis:

- Per-run 15-min master:            master_traffic_data.csv
- Per-run spatial exports:          e1_by_edge.csv, e2_by_lane.csv
- Per-run detector 300s report:     detector_300s_bayesian_report.csv
- Per-run raw detector intervals:   detector_intervals_long.csv (no averaging)

This script invokes:
  - scripts/build_master_traffic_data.py
  - scripts/build_detector_300s_bayes_report.py
  - scripts/export_detector_intervals_csv.py (when ``<run-dir>/detectors/`` exists)
using the current Python interpreter.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def _run(cmd: list[str]) -> None:
    print(" ".join([f'"{c}"' if " " in c else c for c in cmd]))
    subprocess.run(cmd, check=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="Run directory containing summary.xml, tripinfo.xml, e1_output.xml, e2_output.xml",
    )
    p.add_argument(
        "--run-id",
        type=str,
        default="",
        help="Run id (defaults to run-dir folder name)",
    )
    p.add_argument(
        "--detector-dir",
        type=Path,
        default=None,
        help="Detector XML folder (default: <run-dir>/detectors if present, else output/)",
    )
    p.add_argument(
        "--bin-seconds",
        type=int,
        default=900,
        help="Master traffic bin width (default 900s = 15 min)",
    )
    p.add_argument(
        "--net",
        type=Path,
        default=Path("sumo_assets/map.net.xml"),
        help="SUMO net.xml for labels (default: sumo_assets/map.net.xml)",
    )
    p.add_argument(
        "--detector-add",
        type=Path,
        default=Path("sumo_assets/detector.add.xml"),
        help="detector.add.xml to map lanes to detector ids (default: sumo_assets/detector.add.xml)",
    )
    p.add_argument(
        "--comparison-out",
        type=Path,
        default=Path("data/generated/global_comparison.csv"),
        help="global_comparison.csv output path",
    )
    args = p.parse_args()

    run_dir = args.run_dir.expanduser().resolve()
    run_id = (args.run_id or run_dir.name).strip()
    repo_root = Path(__file__).resolve().parents[1]
    run_det = run_dir / "detectors"
    if args.detector_dir is None:
        det_dir = run_det if run_det.is_dir() else (repo_root / "output").resolve()
    else:
        det_dir = args.detector_dir.expanduser().resolve()
    net = args.net.expanduser().resolve()
    det_add = args.detector_add.expanduser().resolve()
    comparison_out = args.comparison_out.expanduser().resolve()
    master_script = repo_root / "scripts" / "build_master_traffic_data.py"
    detector_script = repo_root / "scripts" / "build_detector_300s_bayes_report.py"

    _run(
        [
            sys.executable,
            str(master_script),
            "--runs",
            str(run_dir),
            "--bin-seconds",
            str(args.bin_seconds),
            "--net",
            str(net),
            "--detector-add",
            str(det_add),
            "--comparison-out",
            str(comparison_out),
        ]
    )

    _run(
        [
            sys.executable,
            str(detector_script),
            "--run-id",
            run_id,
            "--detector-dir",
            str(det_dir),
            "--summary-xml",
            str(run_dir / "summary.xml"),
        ]
    )

    export_intervals = repo_root / "scripts" / "export_detector_intervals_csv.py"
    if run_det.is_dir():
        _run(
            [
                sys.executable,
                str(export_intervals),
                "--run-dir",
                str(run_dir),
            ]
        )


if __name__ == "__main__":
    main()

