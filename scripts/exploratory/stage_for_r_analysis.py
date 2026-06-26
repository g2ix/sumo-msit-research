#!/usr/bin/env python3
"""
Staging adapter that makes the professor's ``side_quest/AnalysisRcode.R`` runnable on
this repo's runs **without touching the source data**.

Isolation guarantee:
  - It only READS from ``data/generated/`` (run folders, detectors, .rou.xml).
  - It only WRITES under a separate staging root (default ``side_quest/r_staging/``).
  - It never modifies, moves, or deletes anything under ``data/generated/`` or ``config/``.

For every run (folder with ``summary.xml`` + ``detectors/``) it derives the scenario id
from the run name and writes a scenario/run layout the R script understands:

    side_quest/r_staging/
      <scenario_id>/
        <run_id>/
          detector_bayes_300s.csv   # interval_start_s, e1_flow, e1_speed,
                                     #   e1_occupancy_pct, e2_occupancy_pct, e2_speed, ...
          puj_stops.csv             # vehicle_id, depart_time, total_stop_duration
      manifest.csv                  # scenario, run, rou_xml (abs), detector_csv (abs),
                                     #   puj_csv (abs)  -> consumed by AnalysisRcode_adapted.R

The detector CSV is one row per (study detector, 300 s bin). The R script re-bins these to
its own 15-minute window and averages, exactly as it does for the professor's data. ``e1_flow``
is derived as ``veh_count_sum * 3600 / bin_seconds`` (E1 induction loops do not emit a
per-bin flow once aggregated).

Usage::

    python scripts/exploratory/stage_for_r_analysis.py --all-runs
    python scripts/exploratory/stage_for_r_analysis.py --run-dir data/generated/<run_id>
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

# Reuse the read-only aggregation + mapping already validated in the sibling module.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_bayesian_exploratory import (  # noqa: E402
    aggregate_e1_file,
    aggregate_e2_file,
    load_detector_mapping,
    _detector_class,
    _local_tag,
    _f,
)


DETECTOR_BIN_S = 300
_JUNCTION_TAG = r"(?:cab|usc1|usc2|usc3)"
_PPO_MODEL_TAG = r"seed\d+(?:_\d+)?_final"
_ALGO_RE = re.compile(
    rf"_{_JUNCTION_TAG}_(?:{_PPO_MODEL_TAG}_)?(fixed|actuated|ppo)_(\d+)_(\d+)$",
)
_LEGACY_ALGO_RE = re.compile(r"_(fixed|actuated|ppo)_(\d+)_(\d+)$")
_SEED_TS_RE = re.compile(r"_(\d+)_(\d+)$")


def scenario_id_from_run(run_id: str, run_dir: Path | None = None) -> str:
    """
    Derive staging scenario id from run folder name (and optional ``run_meta.json``).

    Simulation runs: ``<scenario>_<junction>_<algo>_<seed>_<ts>``,
    PPO eval: ``<scenario>_<junction>_<model_tag>_ppo_<eval_seed>_<ts>``,
    or legacy ``<scenario>_<algo>_<seed>_<ts>``. Training episode folders:
    ``ppo_<junction>_<scenario>_<seed>_<ts>``.
    """
    if run_dir is not None:
        meta_path = run_dir / "run_meta.json"
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                staging_id = meta.get("staging_scenario_id")
                if staging_id:
                    return str(staging_id)
            except (OSError, json.JSONDecodeError, TypeError):
                pass

    m = _ALGO_RE.search(run_id)
    if m:
        return run_id[: m.start()]
    m_legacy = _LEGACY_ALGO_RE.search(run_id)
    if m_legacy:
        return run_id[: m_legacy.start()]
    m2 = _SEED_TS_RE.search(run_id)
    if m2:
        return run_id[: m2.start()]
    return run_id


def extract_puj_stops(rou_path: Path) -> list[dict[str, Any]]:
    """PUJ = ``<vehicle>`` elements that contain ``<stop>`` children (matches the R script)."""
    rows: list[dict[str, Any]] = []
    if not rou_path.is_file():
        return rows
    try:
        root = ET.parse(rou_path).getroot()
    except ET.ParseError:
        return rows
    for el in root.iter():
        if _local_tag(el) != "vehicle":
            continue
        stops = [c for c in el if _local_tag(c) == "stop"]
        if not stops:
            continue
        total = 0.0
        for s in stops:
            d = _f(s.get("duration"))
            if not math.isnan(d):
                total += d
        rows.append(
            {
                "vehicle_id": el.get("id") or "",
                "depart_time": _f(el.get("depart")),
                "total_stop_duration": total,
            }
        )
    return rows


def build_detector_rows(
    run_dir: Path,
    run_id: str,
    scenario_id: str,
    mapping: dict[str, dict[str, str]],
    bin_s: int,
) -> list[dict[str, Any]]:
    det_dir = run_dir / "detectors"
    rows: list[dict[str, Any]] = []
    if not det_dir.is_dir():
        return rows
    for path in sorted(det_dir.glob("e1_*.xml")) + sorted(det_dir.glob("e2_*.xml")):
        det_id = path.stem
        dclass = _detector_class(det_id)
        m = mapping.get(
            det_id,
            {"junction_id": "UNMAPPED", "junction_label": "Unmapped detector", "functional_group": "unmapped"},
        )
        if dclass == "e1_induction":
            per_bin = aggregate_e1_file(path, bin_s)
        elif dclass == "e2_lane_area":
            per_bin, _np = aggregate_e2_file(path, bin_s)
        else:
            continue
        for bi, agg in sorted(per_bin.items()):
            occ = agg["occupancy_pct_mean"]
            spd = agg["speed_mps_mean"]
            veh = float(agg["veh_count_sum"])
            row = {
                "scenario": scenario_id,
                "run_id": run_id,
                "detector_id": det_id,
                "detector_class": dclass,
                "junction_id": m["junction_id"],
                "junction_label": m["junction_label"],
                "functional_group": m["functional_group"],
                "interval_index": bi,
                "interval_start_s": float(bi * bin_s),
                "interval_end_s": float((bi + 1) * bin_s),
                "e1_flow": "",
                "e1_speed": "",
                "e1_occupancy_pct": "",
                "e2_occupancy_pct": "",
                "e2_speed": "",
                "veh_count": veh,
            }
            if dclass == "e1_induction":
                row["e1_flow"] = veh * 3600.0 / bin_s
                row["e1_speed"] = "" if math.isnan(spd) else spd
                row["e1_occupancy_pct"] = "" if math.isnan(occ) else occ
            else:
                row["e2_occupancy_pct"] = "" if math.isnan(occ) else occ
                row["e2_speed"] = "" if math.isnan(spd) else spd
            rows.append(row)
    rows.sort(key=lambda r: (r["interval_index"], r["detector_class"], r["detector_id"]))
    return rows


DETECTOR_FIELDS = [
    "scenario",
    "run_id",
    "detector_id",
    "detector_class",
    "junction_id",
    "junction_label",
    "functional_group",
    "interval_index",
    "interval_start_s",
    "interval_end_s",
    "e1_flow",
    "e1_speed",
    "e1_occupancy_pct",
    "e2_occupancy_pct",
    "e2_speed",
    "veh_count",
]
PUJ_FIELDS = ["vehicle_id", "depart_time", "total_stop_duration"]
MANIFEST_FIELDS = ["scenario", "run", "rou_xml", "detector_csv", "puj_csv"]


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _autodetect_runs(gen_dir: Path) -> list[Path]:
    out: list[Path] = []
    if not gen_dir.is_dir():
        return out
    for child in sorted(gen_dir.iterdir()):
        if child.is_dir() and (child / "summary.xml").is_file() and (child / "detectors").is_dir():
            out.append(child)
    return out


def stage_run(
    run_dir: Path,
    gen_dir: Path,
    staging_root: Path,
    mapping: dict[str, dict[str, str]],
    bin_s: int,
) -> dict[str, Any] | None:
    run_dir = run_dir.resolve()
    run_id = run_dir.name
    scenario_id = scenario_id_from_run(run_id, run_dir)
    rou_xml = (gen_dir / f"{run_id}.rou.xml").resolve()

    det_rows = build_detector_rows(run_dir, run_id, scenario_id, mapping, bin_s)
    if not det_rows:
        print(f"Skip {run_id}: no detector rows (missing detectors/ ?)")
        return None
    puj_rows = extract_puj_stops(rou_xml)

    run_out = staging_root / scenario_id / run_id
    det_csv = run_out / "detector_bayes_300s.csv"
    puj_csv = run_out / "puj_stops.csv"
    _write_csv(det_csv, DETECTOR_FIELDS, det_rows)
    _write_csv(puj_csv, PUJ_FIELDS, puj_rows)

    print(f"[{scenario_id}/{run_id}] detector_rows={len(det_rows)} puj_vehicles={len(puj_rows)}")
    return {
        "scenario": scenario_id,
        "run": run_id,
        "rou_xml": str(rou_xml),
        "detector_csv": str(det_csv.resolve()),
        "puj_csv": str(puj_csv.resolve()),
    }


def main() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--source", type=Path, default=repo_root / "data" / "generated", help="Read-only source root (default: data/generated).")
    p.add_argument("--staging", type=Path, default=repo_root / "side_quest" / "r_staging", help="Output staging root (default: side_quest/r_staging).")
    p.add_argument("--config", type=Path, default=repo_root / "config" / "corridor_config.json", help="corridor_config.json for the detector->junction mapping.")
    p.add_argument("--run-dir", type=Path, nargs="*", default=None, help="Specific run folder(s) to stage.")
    p.add_argument("--all-runs", action="store_true", help="Stage every run under --source with summary.xml + detectors/.")
    p.add_argument("--bin-seconds", type=int, default=DETECTOR_BIN_S, help=f"Detector pre-bin width (default {DETECTOR_BIN_S}; R re-bins to 900).")
    args = p.parse_args()

    gen_dir = args.source.expanduser().resolve()
    staging_root = args.staging.expanduser().resolve()

    # Safety: never allow staging to live inside the source data tree.
    if staging_root == gen_dir or gen_dir in staging_root.parents:
        raise SystemExit(
            f"Refusing to write staging inside the source data tree.\n  source={gen_dir}\n  staging={staging_root}"
        )

    mapping = load_detector_mapping(args.config.expanduser().resolve())

    runs: list[Path] = []
    if args.all_runs:
        runs = _autodetect_runs(gen_dir)
    if args.run_dir:
        runs += list(args.run_dir)
    seen: set[str] = set()
    uniq: list[Path] = []
    for r in runs:
        rs = str(r.expanduser().resolve())
        if rs not in seen:
            seen.add(rs)
            uniq.append(r.expanduser())
    runs = uniq
    if not runs:
        raise SystemExit("No runs to stage. Pass --all-runs or --run-dir <folder>.")

    manifest: list[dict[str, Any]] = []
    for run_dir in runs:
        if not run_dir.is_dir():
            print(f"Skip (not a directory): {run_dir}")
            continue
        entry = stage_run(run_dir, gen_dir, staging_root, mapping, args.bin_seconds)
        if entry:
            manifest.append(entry)

    if not manifest:
        raise SystemExit("Nothing staged (no runs produced detector rows).")

    _write_csv(staging_root / "manifest.csv", MANIFEST_FIELDS, manifest)
    scenarios = sorted({m["scenario"] for m in manifest})
    print(
        f"\nStaged {len(manifest)} run(s) across {len(scenarios)} scenario(s) -> {staging_root}\n"
        f"  scenarios: {', '.join(scenarios)}\n"
        f"  manifest:  {staging_root / 'manifest.csv'}\n"
        f"Next: open side_quest/AnalysisRcode_adapted.R, set staging_root if needed, and run it."
    )


if __name__ == "__main__":
    main()
