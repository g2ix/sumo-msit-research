#!/usr/bin/env python3
"""
Phase 3 — Paired inferential tests (RQ1 / RQ2).

Pairs runs by (scenario_id, demand_seed). Compares:
  - actuated vs fixed (RQ1)
  - ppo vs fixed (RQ2)
  - ppo vs actuated (RQ2)

Usage::

    python scripts/thesis/version1/phase3_paired_tests.py
    python scripts/thesis/version1/phase3_paired_tests.py --validate --alpha 0.05
"""

from __future__ import annotations

import argparse
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from thesis_common import (  # noqa: E402
    DEFAULT_OUT_ROOT,
    KPI_COLUMNS,
    KPI_HIGHER_IS_BETTER,
    KPI_LABELS,
    ValidationReport,
    mean_ci_95,
    read_csv,
    write_csv,
)

try:
    from scipy import stats as scipy_stats
except ImportError:  # pragma: no cover
    scipy_stats = None  # type: ignore[assignment]


COMPARISONS: tuple[tuple[str, str, str], ...] = (
    ("actuated_vs_fixed", "actuated", "fixed"),
    ("ppo_vs_fixed", "ppo", "fixed"),
    ("ppo_vs_actuated", "ppo", "actuated"),
)


def paired_test(diffs: list[float]) -> dict[str, float | str]:
    n = len(diffs)
    if n < 2:
        return {
            "n_pairs": n,
            "mean_diff": diffs[0] if n == 1 else math.nan,
            "ci_diff_low": math.nan,
            "ci_diff_high": math.nan,
            "t_stat": math.nan,
            "t_p": math.nan,
            "wilcoxon_stat": math.nan,
            "wilcoxon_p": math.nan,
            "shapiro_p_on_diffs": math.nan,
            "cohens_d": math.nan,
            "test_used": "insufficient_n",
        }

    mean_d, std_d, ci_lo, ci_hi, _ = mean_ci_95(diffs)
    cohens_d = mean_d / std_d if std_d > 0 else math.nan

    t_stat = t_p = wil_stat = wil_p = shapiro_p = math.nan
    test_used = "none"
    if scipy_stats is not None:
        t_res = scipy_stats.ttest_1samp(diffs, 0.0, nan_policy="omit")
        t_stat = float(t_res.statistic)
        t_p = float(t_res.pvalue)
        try:
            wil = scipy_stats.wilcoxon(diffs, zero_method="wilcox", alternative="two-sided")
            wil_stat = float(wil.statistic)
            wil_p = float(wil.pvalue)
        except ValueError:
            wil_stat = wil_p = math.nan
        try:
            if n >= 3:
                shapiro_p = float(scipy_stats.shapiro(diffs).pvalue)
        except ValueError:
            shapiro_p = math.nan
        test_used = "wilcoxon_primary" if (shapiro_p == shapiro_p and shapiro_p < 0.05) else "ttest_primary"

    return {
        "n_pairs": n,
        "mean_diff": mean_d,
        "ci_diff_low": ci_lo,
        "ci_diff_high": ci_hi,
        "t_stat": t_stat,
        "t_p": t_p,
        "wilcoxon_stat": wil_stat,
        "wilcoxon_p": wil_p,
        "shapiro_p_on_diffs": shapiro_p,
        "cohens_d": cohens_d,
        "test_used": test_used,
    }


def build_paired_rows(rows: list[dict[str, str]], alpha: float) -> list[dict[str, Any]]:
    by_key: dict[tuple[str, int], dict[str, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        scenario = row["scenario_id"]
        seed = int(row["demand_seed"])
        algo = row["algorithm"]
        for kpi in KPI_COLUMNS:
            by_key[(scenario, seed)][kpi][algo] = float(row[kpi])

    out: list[dict[str, Any]] = []
    scenarios = sorted({r["scenario_id"] for r in rows})
    for scenario in scenarios:
        seeds = sorted({int(r["demand_seed"]) for r in rows if r["scenario_id"] == scenario})
        for comp_name, algo_b, algo_a in COMPARISONS:
            for kpi in KPI_COLUMNS:
                diffs: list[float] = []
                for seed in seeds:
                    slot = by_key.get((scenario, seed), {})
                    kpi_slot = slot.get(kpi, {})
                    if algo_b in kpi_slot and algo_a in kpi_slot:
                        diffs.append(kpi_slot[algo_b] - kpi_slot[algo_a])
                stats = paired_test(diffs)
                higher_better = KPI_HIGHER_IS_BETTER[kpi]
                mean_diff = float(stats["mean_diff"]) if stats["mean_diff"] == stats["mean_diff"] else math.nan
                if higher_better:
                    better = algo_b if mean_diff > 0 else algo_a
                else:
                    better = algo_b if mean_diff < 0 else algo_a
                sig_t = float(stats["t_p"]) < alpha if stats["t_p"] == stats["t_p"] else False
                sig_w = float(stats["wilcoxon_p"]) < alpha if stats["wilcoxon_p"] == stats["wilcoxon_p"] else False
                out.append(
                    {
                        "scenario_id": scenario,
                        "comparison": comp_name,
                        "algo_b": algo_b,
                        "algo_a": algo_a,
                        "kpi": kpi,
                        "kpi_label": KPI_LABELS[kpi],
                        "alpha": alpha,
                        "significant_t": int(sig_t),
                        "significant_wilcoxon": int(sig_w),
                        "significant_either": int(sig_t or sig_w),
                        "better_algorithm": better if diffs else "",
                        **{k: v for k, v in stats.items()},
                    }
                )
    return out


def validate_phase3(paired: list[dict[str, Any]], min_pairs: int) -> ValidationReport:
    report = ValidationReport(phase="phase3_paired_tests")
    report.add("paired_rows", len(paired) > 0, f"{len(paired)} comparison row(s)")

    if scipy_stats is None:
        report.add("scipy_available", False, "scipy not installed — install requirements.txt")

    short = [f"{p['scenario_id']}/{p['comparison']}/{p['kpi']}" for p in paired if int(p["n_pairs"]) < min_pairs]
    report.add(
        "min_pairs",
        len(short) == 0,
        "all comparisons meet min_pairs" if not short else f"{len(short)} comparison(s) below min_pairs",
    )

    any_sig = any(int(p.get("significant_either", 0)) for p in paired)
    report.add(
        "significance_computed",
        scipy_stats is not None,
        f"at least one significant result: {any_sig}" if scipy_stats else "skipped",
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument("--kpi-csv", type=Path, default=None)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--min-pairs", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    out = args.out_dir.expanduser().resolve()
    kpi_path = args.kpi_csv or (out / "phase1_kpi_per_run.csv")
    rows = read_csv(kpi_path)
    if not rows:
        print(f"No rows in {kpi_path}. Run phase1 first.", file=sys.stderr)
        return 1

    paired = build_paired_rows(rows, alpha=args.alpha)
    if args.dry_run:
        for p in paired[:15]:
            print(
                f"  {p['scenario_id']:16} {p['comparison']:18} {p['kpi']:12} "
                f"n={p['n_pairs']} d={p['mean_diff']:.3f} p_t={p['t_p']:.4f}",
            )
        return 0

    out_path = out / "phase3_paired_tests.csv"
    fieldnames = list(paired[0].keys()) if paired else ["scenario_id", "comparison", "kpi"]
    write_csv(out_path, paired, fieldnames)
    print(f"Wrote {out_path} ({len(paired)} rows)")

    if args.validate:
        report = validate_phase3(paired, min_pairs=args.min_pairs)
        report.write(out / "phase3_validation_report.txt")
        return 0 if report.ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
