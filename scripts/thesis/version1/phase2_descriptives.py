#!/usr/bin/env python3
"""
Phase 2 — Descriptive statistics (mean, SD, 95% CI) across seeds.

Reads ``phase1_kpi_per_run.csv``. Groups by (scenario_id, algorithm).

Usage::

    python scripts/thesis/version1/phase2_descriptives.py
    python scripts/thesis/version1/phase2_descriptives.py --validate --min-n 3
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from thesis_common import (  # noqa: E402
    ALGORITHMS,
    DEFAULT_OUT_ROOT,
    KPI_COLUMNS,
    KPI_LABELS,
    ValidationReport,
    mean_ci_95,
    read_csv,
    write_csv,
)


def build_descriptives(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for row in rows:
        scenario = row["scenario_id"]
        algo = row["algorithm"]
        for kpi in KPI_COLUMNS:
            try:
                val = float(row[kpi])
            except (TypeError, ValueError):
                continue
            buckets[(scenario, algo, kpi)].append(val)

    out: list[dict[str, Any]] = []
    for (scenario, algo, kpi), vals in sorted(buckets.items()):
        mean, std, ci_lo, ci_hi, n = mean_ci_95(vals)
        out.append(
            {
                "scenario_id": scenario,
                "algorithm": algo,
                "kpi": kpi,
                "kpi_label": KPI_LABELS[kpi],
                "n": n,
                "mean": mean,
                "std": std,
                "ci_low": ci_lo,
                "ci_high": ci_hi,
            }
        )
    return out


def validate_phase2(desc: list[dict[str, Any]], min_n: int) -> ValidationReport:
    report = ValidationReport(phase="phase2_descriptives")
    report.add("descriptive_rows", len(desc) > 0, f"{len(desc)} group×KPI row(s)")

    short = [f"{d['scenario_id']}/{d['algorithm']}/{d['kpi']}=n{d['n']}" for d in desc if int(d["n"]) < min_n]
    report.add(
        "min_sample_size",
        len(short) == 0,
        "all groups meet min_n" if not short else "; ".join(short[:6]) + (" ..." if len(short) > 6 else ""),
    )

    for algo in ALGORITHMS:
        n_algo = sum(1 for d in desc if d["algorithm"] == algo)
        report.add(f"algorithm_{algo}_present", n_algo > 0, f"{n_algo} KPI group row(s)")

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument("--kpi-csv", type=Path, default=None)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--min-n", type=int, default=2, help="Validation: minimum seeds per group")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    out = args.out_dir.expanduser().resolve()
    kpi_path = args.kpi_csv or (out / "phase1_kpi_per_run.csv")
    rows = read_csv(kpi_path)
    if not rows:
        print(f"No rows in {kpi_path}. Run phase1 first.", file=sys.stderr)
        return 1

    desc = build_descriptives(rows)
    if args.dry_run:
        for d in desc[:12]:
            print(
                f"  {d['scenario_id']:18} {d['algorithm']:8} {d['kpi']:14} "
                f"n={d['n']} mean={d['mean']:.3f} [{d['ci_low']:.3f}, {d['ci_high']:.3f}]",
            )
        print(f"Phase 2 dry-run: {len(desc)} row(s)")
        return 0

    out_path = out / "phase2_descriptives.csv"
    write_csv(
        out_path,
        desc,
        ["scenario_id", "algorithm", "kpi", "kpi_label", "n", "mean", "std", "ci_low", "ci_high"],
    )
    print(f"Wrote {out_path} ({len(desc)} rows)")

    if args.validate:
        report = validate_phase2(desc, min_n=args.min_n)
        report.write(out / "phase2_validation_report.txt")
        return 0 if report.ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
