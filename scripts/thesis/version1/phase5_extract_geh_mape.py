#!/usr/bin/env python3
"""
Phase 5 — GEH and MAPE calibration (V1 / V2).

Compares simulated E1 hourly flows (veh/hr) from each complete run against
observed flows in ``data/validation/jica_hourly_flows.csv``.

Outputs under ``data/thesis_stats/version1/``:
  - phase5_geh_mape_per_bin.csv   (one row per run × detector × hour bin)
  - phase5_geh_mape_per_run.csv   (mean GEH / MAPE per run)
  - phase5_geh_mape_summary.csv   (mean across seeds by scenario × algorithm)
  - phase5_tables/T5_geh_mape.md  (thesis paste-up)

Usage::

    python scripts/thesis/version1/phase5_extract_geh_mape.py --validate
    python scripts/thesis/version1/phase5_extract_geh_mape.py --junctions cab --validate
    python scripts/thesis/version1/phase5_extract_geh_mape.py --scenarios base_peak_1 --seeds 1-10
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
    ALGORITHMS,
    CORE_SCENARIOS,
    DEFAULT_JICA_FLOWS,
    DEFAULT_OUT_ROOT,
    DEFAULT_RUNS_ROOT,
    GEH_GOOD,
    MAPE_ACCEPTABLE,
    MAPE_EXCELLENT,
    ValidationReport,
    discover_runs,
    extract_e1_hourly_flows,
    geh_band_label,
    geh_statistic,
    load_observed_flow_bins,
    mape_percent,
    mean_ci_95,
    parse_seed_range,
    read_csv,
    write_csv,
)


PER_BIN_FIELDS = [
    "run_id",
    "scenario_id",
    "algorithm",
    "demand_seed",
    "junction_key",
    "detector_id",
    "hour_label",
    "hour_start_sec",
    "hour_end_sec",
    "bin_hours",
    "sim_flow_vehph",
    "observed_flow_vehph",
    "geh",
    "geh_band",
    "abs_pct_error",
    "observed_data_source",
]

PER_RUN_FIELDS = [
    "run_id",
    "scenario_id",
    "algorithm",
    "demand_seed",
    "junction_key",
    "model_tag",
    "n_bins",
    "n_bins_obs_positive",
    "geh_mean",
    "geh_median",
    "geh_good_pct",
    "geh_investigate_pct",
    "geh_unacceptable_pct",
    "mape_pct",
    "mape_band",
    "pass_geh_mean_lt5",
    "pass_mape_lt10",
]

SUMMARY_FIELDS = [
    "scenario_id",
    "algorithm",
    "n_runs",
    "geh_mean",
    "geh_std",
    "geh_ci_low",
    "geh_ci_high",
    "geh_good_pct_mean",
    "mape_mean",
    "mape_std",
    "mape_ci_low",
    "mape_ci_high",
    "pass_geh_rate",
    "pass_mape_rate",
]


def _mape_band(mape: float) -> str:
    if math.isnan(mape):
        return "undefined"
    if mape < MAPE_EXCELLENT:
        return "excellent"
    if mape < MAPE_ACCEPTABLE:
        return "acceptable"
    return "poor"


def _median(vals: list[float]) -> float:
    if not vals:
        return math.nan
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    if n % 2:
        return float(s[mid])
    return float((s[mid - 1] + s[mid]) / 2.0)


def load_runs_meta(
    out_dir: Path,
    runs_root: Path,
    *,
    scenarios: list[str],
    seeds: list[int] | None,
    ppo_junction: str,
    ppo_model_tag: str,
) -> list[dict[str, str]]:
    index_path = out_dir / "phase0_run_index.csv"
    if index_path.is_file():
        rows = [r for r in read_csv(index_path) if r.get("is_complete") == "1"]
        if scenarios:
            rows = [r for r in rows if r["scenario_id"] in scenarios]
        if seeds is not None:
            seed_set = set(seeds)
            rows = [r for r in rows if int(r["demand_seed"]) in seed_set]
        if rows:
            return rows
        print(
            f"Phase 5: phase0 index matched 0 runs for filter; "
            f"falling back to discover_runs under {runs_root}",
            flush=True,
        )

    discovered = discover_runs(
        runs_root,
        scenarios=scenarios,
        seeds=seeds,
        ppo_junction=ppo_junction,
        ppo_model_tag=ppo_model_tag or None,
    )
    return [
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


def compute_for_run(
    meta: dict[str, str],
    observed_by_scenario: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    scenario_id = meta["scenario_id"]
    obs_rows = observed_by_scenario.get(scenario_id, [])
    if not obs_rows:
        return [], None

    bins = [
        (
            o["detector_id"],
            int(o["hour_start_sec"]),
            int(o["hour_end_sec"]),
            float(o["bin_hours"]),
        )
        for o in obs_rows
    ]
    sim_flows = extract_e1_hourly_flows(Path(meta["run_dir"]), bins)

    per_bin: list[dict[str, Any]] = []
    gehs: list[float] = []
    sims: list[float] = []
    obss: list[float] = []

    for o in obs_rows:
        key = (o["detector_id"], int(o["hour_start_sec"]), int(o["hour_end_sec"]))
        sim = float(sim_flows.get(key, 0.0))
        obs = float(o["observed_flow_vehph"])
        geh = geh_statistic(sim, obs)
        ape = abs(obs - sim) / abs(obs) * 100.0 if obs > 0 else math.nan
        gehs.append(geh)
        sims.append(sim)
        obss.append(obs)
        per_bin.append(
            {
                "run_id": meta["run_id"],
                "scenario_id": scenario_id,
                "algorithm": meta["algorithm"],
                "demand_seed": int(meta["demand_seed"]),
                "junction_key": o.get("junction_key", meta.get("junction_key", "")),
                "detector_id": o["detector_id"],
                "hour_label": o.get("hour_label", ""),
                "hour_start_sec": int(o["hour_start_sec"]),
                "hour_end_sec": int(o["hour_end_sec"]),
                "bin_hours": float(o["bin_hours"]),
                "sim_flow_vehph": round(sim, 4),
                "observed_flow_vehph": round(obs, 4),
                "geh": round(geh, 4),
                "geh_band": geh_band_label(geh),
                "abs_pct_error": "" if math.isnan(ape) else round(ape, 4),
                "observed_data_source": o.get("data_source", ""),
            }
        )

    mape = mape_percent(sims, obss)
    n_pos = sum(1 for o in obss if o > 0)
    n = len(gehs)
    good = sum(1 for g in gehs if g < GEH_GOOD)
    invest = sum(1 for g in gehs if GEH_GOOD <= g < 10.0)
    bad = sum(1 for g in gehs if g >= 10.0)
    geh_mean = float(statistics_fmean(gehs)) if gehs else math.nan

    per_run = {
        "run_id": meta["run_id"],
        "scenario_id": scenario_id,
        "algorithm": meta["algorithm"],
        "demand_seed": int(meta["demand_seed"]),
        "junction_key": meta.get("junction_key", ""),
        "model_tag": meta.get("model_tag", ""),
        "n_bins": n,
        "n_bins_obs_positive": n_pos,
        "geh_mean": round(geh_mean, 4) if geh_mean == geh_mean else "",
        "geh_median": round(_median(gehs), 4) if gehs else "",
        "geh_good_pct": round(100.0 * good / n, 2) if n else "",
        "geh_investigate_pct": round(100.0 * invest / n, 2) if n else "",
        "geh_unacceptable_pct": round(100.0 * bad / n, 2) if n else "",
        "mape_pct": round(mape, 4) if mape == mape else "",
        "mape_band": _mape_band(mape),
        "pass_geh_mean_lt5": int(geh_mean == geh_mean and geh_mean < GEH_GOOD),
        "pass_mape_lt10": int(mape == mape and mape < MAPE_EXCELLENT),
    }
    return per_bin, per_run


def statistics_fmean(vals: list[float]) -> float:
    import statistics as stats

    return float(stats.fmean(vals))


def build_summary(per_run: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in per_run:
        buckets[(row["scenario_id"], row["algorithm"])].append(row)

    out: list[dict[str, Any]] = []
    for (scenario, algo), rows in sorted(buckets.items()):
        gehs = [float(r["geh_mean"]) for r in rows if r.get("geh_mean") not in ("", None)]
        mapes = [float(r["mape_pct"]) for r in rows if r.get("mape_pct") not in ("", None)]
        good_pcts = [float(r["geh_good_pct"]) for r in rows if r.get("geh_good_pct") not in ("", None)]
        g_mean, g_std, g_lo, g_hi, n = mean_ci_95(gehs)
        m_mean, m_std, m_lo, m_hi, _ = mean_ci_95(mapes)
        out.append(
            {
                "scenario_id": scenario,
                "algorithm": algo,
                "n_runs": n,
                "geh_mean": round(g_mean, 4) if g_mean == g_mean else "",
                "geh_std": round(g_std, 4) if g_std == g_std else "",
                "geh_ci_low": round(g_lo, 4) if g_lo == g_lo else "",
                "geh_ci_high": round(g_hi, 4) if g_hi == g_hi else "",
                "geh_good_pct_mean": round(statistics_fmean(good_pcts), 2) if good_pcts else "",
                "mape_mean": round(m_mean, 4) if m_mean == m_mean else "",
                "mape_std": round(m_std, 4) if m_std == m_std else "",
                "mape_ci_low": round(m_lo, 4) if m_lo == m_lo else "",
                "mape_ci_high": round(m_hi, 4) if m_hi == m_hi else "",
                "pass_geh_rate": round(
                    100.0 * sum(int(r["pass_geh_mean_lt5"]) for r in rows) / len(rows),
                    1,
                )
                if rows
                else "",
                "pass_mape_rate": round(
                    100.0 * sum(int(r["pass_mape_lt10"]) for r in rows) / len(rows),
                    1,
                )
                if rows
                else "",
            }
        )
    return out


def write_markdown_table(summary: list[dict[str, Any]], path: Path) -> None:
    headers = [
        "Scenario",
        "Algorithm",
        "n",
        "Mean GEH",
        "95% CI GEH",
        "GEH<5 % bins",
        "Mean MAPE %",
        "95% CI MAPE",
        "Pass GEH %",
        "Pass MAPE %",
    ]
    lines = [
        "# Table T5 — GEH and MAPE calibration (V1 / V2)",
        "",
        "Simulated E1 hourly flow (veh/hr) vs observed (`jica_hourly_flows.csv`).",
        "",
        f"Acceptance: mean GEH < {GEH_GOOD:.1f}; MAPE < {MAPE_EXCELLENT:.0f}% (excellent).",
        "",
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for s in summary:
        try:
            geh = float(s["geh_mean"])
            glo = float(s["geh_ci_low"])
            ghi = float(s["geh_ci_high"])
            mape = float(s["mape_mean"])
            mlo = float(s["mape_ci_low"])
            mhi = float(s["mape_ci_high"])
            geh_s = f"{geh:.3f}"
            geh_ci = f"[{glo:.3f}, {ghi:.3f}]"
            mape_s = f"{mape:.2f}"
            mape_ci = f"[{mlo:.2f}, {mhi:.2f}]"
        except (TypeError, ValueError):
            geh_s = geh_ci = mape_s = mape_ci = ""
        lines.append(
            "| "
            + " | ".join(
                [
                    str(s["scenario_id"]),
                    str(s["algorithm"]),
                    str(s["n_runs"]),
                    geh_s,
                    geh_ci,
                    str(s.get("geh_good_pct_mean", "")),
                    mape_s,
                    mape_ci,
                    str(s.get("pass_geh_rate", "")),
                    str(s.get("pass_mape_rate", "")),
                ]
            )
            + " |"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def validate_phase5(
    per_bin: list[dict[str, Any]],
    per_run: list[dict[str, Any]],
    summary: list[dict[str, Any]],
    *,
    min_bins: int,
) -> ValidationReport:
    report = ValidationReport(phase="phase5_extract_geh_mape")
    report.add("per_bin_rows", len(per_bin) > 0, f"{len(per_bin)} bin row(s)")
    report.add("per_run_rows", len(per_run) > 0, f"{len(per_run)} run row(s)")
    report.add("summary_rows", len(summary) > 0, f"{len(summary)} scenario×algo row(s)")

    short = [r["run_id"] for r in per_run if int(r.get("n_bins", 0)) < min_bins]
    report.add(
        "min_bins_per_run",
        len(short) == 0,
        "all runs meet min_bins" if not short else f"{len(short)} run(s) below min_bins={min_bins}",
    )

    finite_geh = sum(1 for r in per_run if r.get("geh_mean") not in ("", None))
    report.add("geh_finite", finite_geh == len(per_run) and len(per_run) > 0, f"{finite_geh}/{len(per_run)} finite geh_mean")

    for algo in ALGORITHMS:
        n = sum(1 for r in per_run if r["algorithm"] == algo)
        report.add(f"algorithm_{algo}_present", n > 0, f"{n} run(s)")

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument("--jica-flows", type=Path, default=DEFAULT_JICA_FLOWS)
    parser.add_argument("--scenarios", type=str, default=",".join(CORE_SCENARIOS))
    parser.add_argument("--seeds", type=str, default="")
    parser.add_argument("--junctions", type=str, default="", help="e.g. cab or cab,usc3 (default: all in CSV)")
    parser.add_argument("--ppo-junction", type=str, default="cab")
    parser.add_argument("--ppo-model-tag", type=str, default="")
    parser.add_argument("--min-bins", type=int, default=1)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    out = args.out_dir.expanduser().resolve()
    scenarios = [s.strip() for s in args.scenarios.split(",") if s.strip()]
    seed_filter = parse_seed_range(args.seeds) if args.seeds else None
    junctions = [j.strip() for j in args.junctions.split(",") if j.strip()] or None

    jica_path = args.jica_flows.expanduser().resolve()
    if not jica_path.is_file():
        print(f"Observed flows not found: {jica_path}", file=sys.stderr)
        return 2

    observed = load_observed_flow_bins(jica_path, scenarios=scenarios, junctions=junctions)
    if not observed:
        print("No observed flow rows with non-empty observed_flow_vehph.", file=sys.stderr)
        return 2

    by_scenario: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for o in observed:
        by_scenario[o["scenario_id"]].append(o)
    print(
        f"Phase 5: {len(observed)} observed bin(s) across {len(by_scenario)} scenario(s) "
        f"from {jica_path.name}"
    )

    runs_meta = load_runs_meta(
        out,
        args.runs_root.expanduser().resolve(),
        scenarios=scenarios,
        seeds=seed_filter,
        ppo_junction=args.ppo_junction,
        ppo_model_tag=args.ppo_model_tag,
    )
    print(f"Phase 5: {len(runs_meta)} complete run(s) to score")

    all_bins: list[dict[str, Any]] = []
    all_runs: list[dict[str, Any]] = []
    for i, meta in enumerate(runs_meta, start=1):
        if i == 1 or i % 20 == 0 or i == len(runs_meta):
            print(f"  [{i}/{len(runs_meta)}] {meta['run_id']}", flush=True)
        bins, run_row = compute_for_run(meta, by_scenario)
        all_bins.extend(bins)
        if run_row is not None:
            all_runs.append(run_row)
            if args.dry_run:
                print(
                    f"    GEH={run_row['geh_mean']} MAPE={run_row['mape_pct']}% "
                    f"bins={run_row['n_bins']}"
                )

    if args.dry_run:
        print(f"Phase 5 dry-run: {len(all_bins)} bin rows, {len(all_runs)} run rows")
        return 0

    summary = build_summary(all_runs)
    write_csv(out / "phase5_geh_mape_per_bin.csv", all_bins, PER_BIN_FIELDS)
    write_csv(out / "phase5_geh_mape_per_run.csv", all_runs, PER_RUN_FIELDS)
    write_csv(out / "phase5_geh_mape_summary.csv", summary, SUMMARY_FIELDS)
    table_dir = out / "phase5_tables"
    write_markdown_table(summary, table_dir / "T5_geh_mape.md")
    print(f"Wrote phase5 CSVs + {table_dir / 'T5_geh_mape.md'} ({len(all_runs)} runs)")

    if args.validate:
        report = validate_phase5(all_bins, all_runs, summary, min_bins=args.min_bins)
        report.write(out / "phase5_validation_report.txt")
        return 0 if report.ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
