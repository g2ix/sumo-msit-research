#!/usr/bin/env python3
"""
Phase 0 — Run index and pairing QA (thesis statistics v1).

Read-only scan of ``data/generated/``. Writes under ``data/thesis_stats/version1/``.

Usage::

    python scripts/thesis/version1/phase0_run_index.py
    python scripts/thesis/version1/phase0_run_index.py --scenario base_normal_1 --seeds 56,57,58
    python scripts/thesis/version1/phase0_run_index.py --validate --require-n 5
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
    CORE_SCENARIOS,
    DEFAULT_OUT_ROOT,
    DEFAULT_RUNS_ROOT,
    ParsedRun,
    ValidationReport,
    discover_runs,
    parse_seed_range,
    write_csv,
)


def build_index_rows(runs: list[ParsedRun]) -> list[dict[str, Any]]:
    return [
        {
            "run_id": r.run_id,
            "run_dir": str(r.run_dir),
            "scenario_id": r.scenario_id,
            "algorithm": r.algorithm,
            "demand_seed": r.demand_seed,
            "junction_key": r.junction_key,
            "model_tag": r.model_tag,
            "timestamp_ms": r.timestamp_ms,
            "parse_style": r.parse_style,
            "has_tripinfo": int(r.has_tripinfo),
            "has_detectors": int(r.has_detectors),
            "is_complete": int(r.is_complete),
            "exclude_reason": r.exclude_reason,
        }
        for r in runs
    ]


def build_completeness_matrix(
    runs: list[ParsedRun],
    scenarios: list[str],
    expected_seeds: list[int] | None,
) -> list[dict[str, Any]]:
    counts: dict[tuple[str, str], set[int]] = defaultdict(set)
    for r in runs:
        if r.is_complete:
            counts[(r.scenario_id, r.algorithm)].add(r.demand_seed)

    rows: list[dict[str, Any]] = []
    target_n = len(expected_seeds) if expected_seeds else None
    for scenario in scenarios:
        for algo in ALGORITHMS:
            seeds_found = sorted(counts.get((scenario, algo), set()))
            row: dict[str, Any] = {
                "scenario_id": scenario,
                "algorithm": algo,
                "n_complete": len(seeds_found),
                "seeds_found": ",".join(str(s) for s in seeds_found),
            }
            if target_n is not None:
                row["n_expected"] = target_n
                row["n_missing"] = max(target_n - len(seeds_found), 0)
                missing = sorted(set(expected_seeds) - set(seeds_found))
                row["seeds_missing"] = ",".join(str(s) for s in missing)
            rows.append(row)
    return rows


def build_pairing_report(
    runs: list[ParsedRun],
    scenarios: list[str],
    expected_seeds: list[int] | None,
) -> list[dict[str, Any]]:
    by_scenario_seed: dict[tuple[str, int], dict[str, str]] = defaultdict(dict)
    for r in runs:
        if r.is_complete:
            by_scenario_seed[(r.scenario_id, r.demand_seed)][r.algorithm] = r.run_id

    seed_list = expected_seeds or sorted({r.demand_seed for r in runs})
    rows: list[dict[str, Any]] = []
    for scenario in scenarios:
        for seed in seed_list:
            algos = by_scenario_seed.get((scenario, seed), {})
            rows.append(
                {
                    "scenario_id": scenario,
                    "demand_seed": seed,
                    "has_fixed": int("fixed" in algos),
                    "has_actuated": int("actuated" in algos),
                    "has_ppo": int("ppo" in algos),
                    "is_paired_triplet": int(
                        "fixed" in algos and "actuated" in algos and "ppo" in algos
                    ),
                    "fixed_run_id": algos.get("fixed", ""),
                    "actuated_run_id": algos.get("actuated", ""),
                    "ppo_run_id": algos.get("ppo", ""),
                }
            )
    return rows


def validate_phase0(
    runs: list[ParsedRun],
    completeness: list[dict[str, Any]],
    pairing: list[dict[str, Any]],
    *,
    require_n: int | None,
    scenarios: list[str],
) -> ValidationReport:
    report = ValidationReport(phase="phase0_run_index")
    report.add("runs_discovered", len(runs) > 0, f"found {len(runs)} deduplicated complete run(s)")

    unparsed_incomplete = [r for r in runs if r.parse_style == "run_meta"]
    report.add(
        "parse_confidence",
        len(unparsed_incomplete) == 0,
        f"{len(unparsed_incomplete)} run(s) relied on run_meta fallback (prefer canonical run ids)",
    )

    dup_model_tags = {r.model_tag for r in runs if r.algorithm == "ppo" and r.model_tag}
    report.add(
        "single_ppo_model_tag",
        len(dup_model_tags) <= 1,
        f"PPO model tags seen: {sorted(dup_model_tags) or ['(none)']}",
    )

    if require_n is not None:
        short = [
            f"{row['scenario_id']}/{row['algorithm']}={row['n_complete']}/{require_n}"
            for row in completeness
            if int(row["n_complete"]) < require_n
        ]
        report.add(
            "seed_count_requirement",
            len(short) == 0,
            "all groups meet require_n" if not short else "; ".join(short[:8])
            + (" ..." if len(short) > 8 else ""),
        )

    paired = sum(int(r["is_paired_triplet"]) for r in pairing)
    report.add(
        "paired_triplets",
        paired > 0,
        f"{paired} scenario×seed row(s) have fixed+actuated+ppo",
    )

    for scenario in scenarios[:1]:
        scenario_runs = [r for r in runs if r.scenario_id == scenario]
        report.add(
            f"spot_check_scenario_{scenario}",
            len(scenario_runs) > 0,
            f"{len(scenario_runs)} indexed run(s) for spot-check",
        )

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument(
        "--scenarios",
        type=str,
        default=",".join(CORE_SCENARIOS),
        help="Comma-separated scenario ids (default: six core time-band scenarios)",
    )
    parser.add_argument("--seeds", type=str, default="", help="Optional filter e.g. 42-71 or 56,57,58")
    parser.add_argument("--algorithms", type=str, default=",".join(ALGORITHMS))
    parser.add_argument("--ppo-junction", type=str, default="cab")
    parser.add_argument("--ppo-model-tag", type=str, default="", help="e.g. seed56_final")
    parser.add_argument("--include-incomplete", action="store_true")
    parser.add_argument("--validate", action="store_true", help="Run validation checks and write report")
    parser.add_argument("--require-n", type=int, default=None, help="Fail validation if any group has fewer seeds")
    parser.add_argument("--dry-run", action="store_true", help="Print summary only; do not write CSVs")
    args = parser.parse_args(argv)

    scenarios = [s.strip() for s in args.scenarios.split(",") if s.strip()]
    algorithms = [a.strip() for a in args.algorithms.split(",") if a.strip()]
    seed_filter = parse_seed_range(args.seeds) if args.seeds else None

    runs = discover_runs(
        args.runs_root.expanduser().resolve(),
        scenarios=scenarios,
        algorithms=algorithms,
        seeds=seed_filter,
        ppo_junction=args.ppo_junction,
        ppo_model_tag=args.ppo_model_tag or None,
        include_incomplete=args.include_incomplete,
    )

    print(f"Phase 0: indexed {len(runs)} run(s) from {args.runs_root}")
    completeness = build_completeness_matrix(runs, scenarios, seed_filter)
    pairing = build_pairing_report(runs, scenarios, seed_filter)

    if args.dry_run:
        for row in completeness:
            print(
                f"  {row['scenario_id']:20} {row['algorithm']:8} "
                f"complete={row['n_complete']}"
                + (f"/{row.get('n_expected')}" if "n_expected" in row else ""),
            )
        return 0

    out = args.out_dir.expanduser().resolve()
    index_path = out / "phase0_run_index.csv"
    write_csv(
        index_path,
        build_index_rows(runs),
        [
            "run_id",
            "run_dir",
            "scenario_id",
            "algorithm",
            "demand_seed",
            "junction_key",
            "model_tag",
            "timestamp_ms",
            "parse_style",
            "has_tripinfo",
            "has_detectors",
            "is_complete",
            "exclude_reason",
        ],
    )
    write_csv(
        out / "phase0_completeness_matrix.csv",
        completeness,
        list(completeness[0].keys()) if completeness else ["scenario_id", "algorithm", "n_complete"],
    )
    write_csv(
        out / "phase0_pairing_report.csv",
        pairing,
        list(pairing[0].keys()) if pairing else ["scenario_id", "demand_seed"],
    )
    print(f"Wrote {index_path}")

    if args.validate or args.require_n is not None:
        report = validate_phase0(
            runs,
            completeness,
            pairing,
            require_n=args.require_n,
            scenarios=scenarios,
        )
        report.write(out / "phase0_validation_report.txt")
        return 0 if report.ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
