#!/usr/bin/env python3
"""
Flatten per-run study detector XML (E1 / E2) into one long-form CSV — **one row per
SUMO ``<interval>``** with no binning or averaging (unlike
``build_detector_300s_bayes_report.py``).

Expects detector outputs under ``<run-dir>/detectors/`` (written there when using
``SimRunner`` / ``SumoCfgBuilder`` after run-scoped ``detector_run.add.xml``).

Example::

    python scripts/export_detector_intervals_csv.py --run-dir data/generated/my_run_id
"""

from __future__ import annotations

import argparse
import csv
import xml.etree.ElementTree as ET
from pathlib import Path


def _interval_rows(xml_path: Path, run_id: str) -> tuple[list[str], list[dict[str, str]]]:
    stem = xml_path.stem
    det_class = "e1_induction" if stem.startswith("e1_") else "e2_lane_area"
    root = ET.parse(xml_path).getroot()
    rows: list[dict[str, str]] = []
    keys_acc: set[str] = set()
    for i, el in enumerate(root.iter("interval")):
        d = {k: str(v) for k, v in el.attrib.items()}
        d["run_id"] = run_id
        d["source_xml"] = xml_path.name
        d["detector_stem"] = stem
        d["detector_class"] = det_class
        d["interval_row"] = str(i)
        rows.append(d)
        keys_acc |= d.keys()
    return sorted(keys_acc), rows


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="Run folder (contains detectors/*.xml from SUMO)",
    )
    p.add_argument(
        "--out-csv",
        type=Path,
        default=None,
        help="Output path (default: <run-dir>/detector_intervals_long.csv)",
    )
    args = p.parse_args()
    run_dir = args.run_dir.expanduser().resolve()
    det_dir = run_dir / "detectors"
    if not det_dir.is_dir():
        raise SystemExit(
            f"No detectors/ under {run_dir}. Run a simulation with the current "
            "SumoCfgBuilder (run-scoped detector_run.add.xml).",
        )
    run_id = run_dir.name
    xml_files = sorted(det_dir.glob("e1_*.xml")) + sorted(det_dir.glob("e2_*.xml"))
    if not xml_files:
        raise SystemExit(f"No e1_*.xml or e2_*.xml under {det_dir}")

    all_keys: set[str] = set()
    per_file: list[tuple[list[str], list[dict[str, str]]]] = []
    for xp in xml_files:
        cols, rows = _interval_rows(xp, run_id)
        all_keys |= set(cols)
        per_file.append((cols, rows))

    fieldnames = sorted(all_keys)
    out = args.out_csv or (run_dir / "detector_intervals_long.csv")
    out = out.expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for _, rows in per_file:
            for r in rows:
                row = {k: r.get(k, "") for k in fieldnames}
                w.writerow(row)
    print(f"Wrote {out} ({sum(len(r) for _, r in per_file)} rows)")


if __name__ == "__main__":
    main()
