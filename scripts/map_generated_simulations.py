#!/usr/bin/env python3
"""
Map simulations under ``data/generated/`` by scenario, algorithm, and seed.

Read-only: never modifies run folders. Parses run directory names (and optional
``run_meta.json``) using the same rules as the thesis statistics pipeline.

Usage::

    python scripts/map_generated_simulations.py
    python scripts/map_generated_simulations.py --format table
    python scripts/map_generated_simulations.py --format csv --output-dir data/generated/_inventory
    python scripts/map_generated_simulations.py --scenario base_normal_1 --seed 56-60
    python scripts/map_generated_simulations.py --dedupe none --include-incomplete
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_THESIS_COMMON = PROJECT_ROOT / "scripts" / "thesis" / "version1"
if str(_THESIS_COMMON) not in sys.path:
    sys.path.insert(0, str(_THESIS_COMMON))

from thesis_common import (  # noqa: E402
    ALGORITHMS,
    ParsedRun,
    discover_runs,
    load_scenario_ids,
    parse_run_id,
    parse_seed_range,
    write_csv,
)

DEFAULT_RUNS_ROOT = PROJECT_ROOT / "data" / "generated"


def discover_all_runs(
    runs_root: Path,
    *,
    scenarios: set[str] | None = None,
    algorithms: set[str] | None = None,
    seeds: set[int] | None = None,
    include_incomplete: bool = False,
    dedupe: str = "latest",
) -> tuple[list[ParsedRun], list[str]]:
    """
    Scan ``runs_root`` and return parsed runs plus unparsed directory names.

    ``dedupe``:
      - ``latest``: one run per (scenario, algorithm, seed, junction_key), newest timestamp
      - ``none``: keep every matching directory
    """
    if not runs_root.is_dir():
        return [], []

    scenario_ids = load_scenario_ids()
    parsed_all: list[ParsedRun] = []
    unparsed: list[str] = []

    for child in sorted(runs_root.iterdir()):
        if not child.is_dir():
            continue
        parsed = parse_run_id(child.name, child, scenario_ids)
        if parsed is None:
            unparsed.append(child.name)
            continue
        if scenarios and parsed.scenario_id not in scenarios:
            continue
        if algorithms and parsed.algorithm not in algorithms:
            continue
        if seeds and parsed.demand_seed not in seeds:
            continue
        if not include_incomplete and not parsed.is_complete:
            continue
        parsed_all.append(parsed)

    if dedupe == "none":
        return (
            sorted(
                parsed_all,
                key=lambda r: (r.scenario_id, r.algorithm, r.demand_seed, r.timestamp_ms),
            ),
            unparsed,
        )

    by_key: dict[tuple[str, str, int, str], ParsedRun] = {}
    for run in parsed_all:
        key = (run.scenario_id, run.algorithm, run.demand_seed, run.junction_key)
        existing = by_key.get(key)
        if existing is None or run.timestamp_ms >= existing.timestamp_ms:
            by_key[key] = run

    runs = sorted(
        by_key.values(),
        key=lambda r: (r.scenario_id, r.algorithm, r.demand_seed),
    )
    return runs, unparsed


def build_flat_rows(runs: list[ParsedRun]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, int, str], list[ParsedRun]] = defaultdict(list)
    for run in runs:
        key = (run.scenario_id, run.algorithm, run.demand_seed, run.junction_key)
        grouped[key].append(run)

    rows: list[dict[str, Any]] = []
    for (scenario_id, algorithm, seed, junction_key), group in sorted(grouped.items()):
        group_sorted = sorted(group, key=lambda r: r.timestamp_ms, reverse=True)
        latest = group_sorted[0]
        rows.append(
            {
                "scenario_id": scenario_id,
                "algorithm": algorithm,
                "demand_seed": seed,
                "junction_key": junction_key,
                "model_tag": latest.model_tag,
                "n_runs": len(group_sorted),
                "latest_run_id": latest.run_id,
                "latest_timestamp_ms": latest.timestamp_ms,
                "is_complete": int(latest.is_complete),
                "run_ids": ";".join(r.run_id for r in group_sorted),
            }
        )
    return rows


def build_coverage_matrix(
    runs: list[ParsedRun],
    scenario_order: list[str],
) -> list[dict[str, Any]]:
    seeds_by_cell: dict[tuple[str, str], set[int]] = defaultdict(set)
    for run in runs:
        if run.is_complete:
            seeds_by_cell[(run.scenario_id, run.algorithm)].add(run.demand_seed)

    rows: list[dict[str, Any]] = []
    for scenario_id in scenario_order:
        for algorithm in ALGORITHMS:
            found = sorted(seeds_by_cell.get((scenario_id, algorithm), set()))
            rows.append(
                {
                    "scenario_id": scenario_id,
                    "algorithm": algorithm,
                    "n_seeds": len(found),
                    "seeds": ",".join(str(s) for s in found),
                }
            )
    return rows


def build_nested_map(runs: list[ParsedRun]) -> dict[str, dict[str, dict[str, list[str]]]]:
    nested: dict[str, dict[str, dict[str, list[str]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for run in sorted(runs, key=lambda r: (r.scenario_id, r.algorithm, r.demand_seed, r.timestamp_ms)):
        seed_key = str(run.demand_seed)
        nested[run.scenario_id][run.algorithm][seed_key].append(run.run_id)
    return {s: {a: dict(seeds) for a, seeds in algos.items()} for s, algos in nested.items()}


def print_table(
    runs: list[ParsedRun],
    *,
    runs_root: Path,
    scenario_order: list[str],
    unparsed: list[str],
) -> None:
    coverage = build_coverage_matrix(runs, scenario_order)
    print(f"Runs root: {runs_root}")
    print(f"Parsed runs: {len(runs)}  |  Complete: {sum(1 for r in runs if r.is_complete)}")
    if unparsed:
        print(f"Unparsed folders (skipped): {len(unparsed)}")
        for name in unparsed[:8]:
            print(f"  - {name}")
        if len(unparsed) > 8:
            print(f"  ... and {len(unparsed) - 8} more")

    print()
    header = f"{'scenario':<28} {'fixed':>8} {'actuated':>10} {'ppo':>8}"
    print(header)
    print("-" * len(header))
    for scenario_id in scenario_order:
        counts = {algo: 0 for algo in ALGORITHMS}
        for row in coverage:
            if row["scenario_id"] == scenario_id:
                counts[row["algorithm"]] = int(row["n_seeds"])
        print(
            f"{scenario_id:<28} {counts['fixed']:>8} {counts['actuated']:>10} {counts['ppo']:>8}"
        )

    scenarios_seen = sorted({r.scenario_id for r in runs})
    extra = [s for s in scenarios_seen if s not in scenario_order]
    if extra:
        print()
        print("Additional scenarios (not in default order):")
        for scenario_id in extra:
            counts = {algo: 0 for algo in ALGORITHMS}
            for row in coverage:
                if row["scenario_id"] == scenario_id:
                    counts[row["algorithm"]] = int(row["n_seeds"])
            print(
                f"{scenario_id:<28} {counts['fixed']:>8} {counts['actuated']:>10} {counts['ppo']:>8}"
            )


def write_outputs(
    runs: list[ParsedRun],
    *,
    runs_root: Path,
    out_dir: Path,
    scenario_order: list[str],
    unparsed: list[str],
    fmt: str,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    flat_rows = build_flat_rows(runs)
    coverage = build_coverage_matrix(runs, scenario_order)

    if fmt in ("csv", "all"):
        write_csv(
            out_dir / "simulation_map.csv",
            flat_rows,
            [
                "scenario_id",
                "algorithm",
                "demand_seed",
                "junction_key",
                "model_tag",
                "n_runs",
                "latest_run_id",
                "latest_timestamp_ms",
                "is_complete",
                "run_ids",
            ],
        )
        write_csv(
            out_dir / "simulation_coverage.csv",
            coverage,
            ["scenario_id", "algorithm", "n_seeds", "seeds"],
        )
        index_rows = [
            {
                **{k: v for k, v in asdict(r).items() if k != "run_dir"},
                "run_dir": str(r.run_dir),
            }
            for r in runs
        ]
        write_csv(
            out_dir / "simulation_run_index.csv",
            index_rows,
            list(index_rows[0].keys()) if index_rows else ["run_id"],
        )
        if unparsed:
            write_csv(
                out_dir / "simulation_unparsed_folders.csv",
                [{"folder_name": name} for name in unparsed],
                ["folder_name"],
            )
        print(f"Wrote CSVs under {out_dir}")

    if fmt in ("json", "all"):
        payload = {
            "runs_root": str(runs_root),
            "n_runs": len(runs),
            "n_complete": sum(1 for r in runs if r.is_complete),
            "unparsed_folders": unparsed,
            "coverage": coverage,
            "map": build_nested_map(runs),
            "runs": [
                {**{k: v for k, v in asdict(r).items() if k != "run_dir"}, "run_dir": str(r.run_dir)}
                for r in runs
            ],
        }
        json_path = out_dir / "simulation_map.json"
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Wrote {json_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runs-root",
        type=Path,
        default=DEFAULT_RUNS_ROOT,
        help="Directory to scan (default: data/generated)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Write CSV/JSON here (default: <runs-root>/_inventory when exporting files)",
    )
    parser.add_argument(
        "--format",
        choices=("table", "csv", "json", "all"),
        default="table",
        help="Console table only, or export CSV/JSON (default: table)",
    )
    parser.add_argument(
        "--scenario",
        "--scenarios",
        dest="scenarios",
        type=str,
        default="",
        help="Comma-separated scenario filter (default: all found)",
    )
    parser.add_argument(
        "--algorithm",
        "--algorithms",
        dest="algorithms",
        type=str,
        default="",
        help=f"Comma-separated algorithm filter (default: {','.join(ALGORITHMS)})",
    )
    parser.add_argument(
        "--seed",
        "--seeds",
        dest="seeds",
        type=str,
        default="",
        help="Seed filter, e.g. 56-60 or 56,57,58",
    )
    parser.add_argument(
        "--dedupe",
        choices=("latest", "none"),
        default="latest",
        help="Keep latest run per scenario×algorithm×seed, or list all folders",
    )
    parser.add_argument(
        "--include-incomplete",
        action="store_true",
        help="Include runs missing tripinfo.xml or detectors/",
    )
    args = parser.parse_args(argv)

    runs_root = args.runs_root.expanduser().resolve()
    scenario_filter = (
        {s.strip() for s in args.scenarios.split(",") if s.strip()} if args.scenarios else None
    )
    algo_filter = (
        {a.strip() for a in args.algorithms.split(",") if a.strip()} if args.algorithms else None
    )
    seed_filter = set(parse_seed_range(args.seeds)) if args.seeds else None

    runs, unparsed = discover_all_runs(
        runs_root,
        scenarios=scenario_filter,
        algorithms=algo_filter,
        seeds=seed_filter,
        include_incomplete=args.include_incomplete,
        dedupe=args.dedupe,
    )

    scenario_order = load_scenario_ids()
    if scenario_filter:
        scenario_order = [s for s in scenario_order if s in scenario_filter]

    if args.format == "table":
        print_table(
            runs,
            runs_root=runs_root,
            scenario_order=scenario_order,
            unparsed=unparsed,
        )
    else:
        out_dir = (
            args.output_dir.expanduser().resolve()
            if args.output_dir
            else runs_root / "_inventory"
        )
        write_outputs(
            runs,
            runs_root=runs_root,
            out_dir=out_dir,
            scenario_order=scenario_order,
            unparsed=unparsed,
            fmt=args.format,
        )
        if args.format == "all":
            print_table(
                runs,
                runs_root=runs_root,
                scenario_order=scenario_order,
                unparsed=unparsed,
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
