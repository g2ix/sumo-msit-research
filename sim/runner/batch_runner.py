"""Batch SimRunner execution over seed replicates (terminal-friendly loop)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sim.algorithms.ppo_junction_profile import PPO_JUNCTION_KEYS
from sim.cli_scenarios import add_scenario_arguments, resolve_scenario_ids_from_args
from sim.runner.sim_runner import SimRunner, _PROJECT_ROOT, _load_scenario_dict

logger = logging.getLogger(__name__)


def _parse_seed_list(raw: str) -> list[int]:
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ValueError("empty --seeds list")
    return [int(p) for p in parts]


def resolve_seeds(
    scenario: dict[str, Any],
    *,
    seeds: list[int] | None,
    seed_start: int | None,
    seed_count: int | None,
) -> list[int]:
    if seeds is not None:
        return seeds
    start = int(seed_start if seed_start is not None else scenario.get("seed_range_start", 42))
    count = int(seed_count if seed_count is not None else scenario.get("seed_count", 1))
    if count < 1:
        raise ValueError(f"seed_count must be >= 1, got {count}")
    return list(range(start, start + count))


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run SimRunner in a loop over seeds (and optional algorithms).",
    )
    add_scenario_arguments(
        parser,
        scenario_help="Scenario id (e.g. base_normal_2); use with or instead of --scenarios",
    )
    parser.add_argument(
        "--algorithm",
        type=str,
        action="append",
        dest="algorithms",
        choices=("fixed", "actuated"),
        help="Signal algorithm (repeat for multiple, e.g. --algorithm fixed --algorithm actuated)",
    )
    parser.add_argument(
        "--seeds",
        type=str,
        default=None,
        help="Comma-separated seed list (overrides scenario seed_range_start/seed_count)",
    )
    parser.add_argument("--seed-start", type=int, default=None, help="First seed (default: scenario JSON)")
    parser.add_argument("--seed-count", type=int, default=None, help="Number of seeds (default: scenario JSON)")
    parser.add_argument(
        "--junction",
        type=str,
        default=None,
        choices=PPO_JUNCTION_KEYS,
        help="Study junction tag in run id (e.g. cab, usc2)",
    )
    parser.add_argument("--gui", action="store_true", help="Run sumo-gui for each replicate")
    parser.add_argument(
        "--no-traci",
        action="store_true",
        help="Pass through to SimRunner (fixed only)",
    )
    parser.add_argument("--port", type=int, default=8813, help="TraCI remote port")
    parser.add_argument("--demand-multiplier", type=float, default=1.0)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Keep going after a failed run instead of stopping the batch",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned runs only; do not execute SUMO",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Write batch summary JSON (default: data/generated/<scenario>_batch_<ts>.json)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    algorithms = args.algorithms or ["fixed"]

    try:
        scenario_ids = resolve_scenario_ids_from_args(args)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2

    explicit_seeds = _parse_seed_list(args.seeds) if args.seeds else None
    plan: list[tuple[str, str, int]] = []
    seeds_by_scenario: dict[str, list[int]] = {}
    for scenario_id in scenario_ids:
        scenario = _load_scenario_dict(_PROJECT_ROOT, scenario_id)
        seed_list = resolve_seeds(
            scenario,
            seeds=explicit_seeds,
            seed_start=args.seed_start,
            seed_count=args.seed_count,
        )
        seeds_by_scenario[scenario_id] = seed_list
        for algo in algorithms:
            for seed in seed_list:
                plan.append((scenario_id, algo, seed))

    total = len(plan)
    if len(scenario_ids) == 1:
        only_seeds = seeds_by_scenario[scenario_ids[0]]
        print(
            f"Batch: scenario={scenario_ids[0]} algorithms={algorithms} "
            f"seeds={only_seeds[0]}..{only_seeds[-1]} ({len(only_seeds)} seeds) "
            f"-> {total} run(s)",
            flush=True,
        )
    else:
        print(
            f"Batch: scenarios={scenario_ids} algorithms={algorithms} "
            f"-> {total} run(s)",
            flush=True,
        )

    if args.dry_run:
        for i, (sc, algo, seed) in enumerate(plan, start=1):
            print(f"  [{i}/{total}] {sc} {algo} seed={seed}", flush=True)
        return 0

    started_at = datetime.now(timezone.utc).isoformat()
    results: list[dict[str, Any]] = []
    failures = 0

    for i, (scenario_id, algorithm, seed) in enumerate(plan, start=1):
        print(f"\n=== [{i}/{total}] {scenario_id} | {algorithm} | seed={seed} ===", flush=True)
        runner = SimRunner(
            scenario_id,
            algorithm,
            seed,
            junction_key=args.junction,
            gui=args.gui,
            use_traci=not args.no_traci,
            port=args.port,
            demand_multiplier=args.demand_multiplier,
            output_dir=args.output_dir,
        )
        summary = runner.run()
        ok = bool(summary.get("completed"))
        entry = {
            "index": i,
            "scenario_id": scenario_id,
            "algorithm": algorithm,
            "seed": seed,
            "run_id": summary.get("run_id"),
            "completed": ok,
            "error": summary.get("error"),
        }
        results.append(entry)
        print(
            json.dumps(
                {"run_id": entry["run_id"], "completed": entry["completed"], "error": entry["error"]},
                indent=2,
            ),
            flush=True,
        )
        if not ok:
            failures += 1
            if not args.continue_on_error:
                print("Stopping batch (use --continue-on-error to proceed).", flush=True)
                break

    manifest_path = args.manifest
    if manifest_path is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_dir = args.output_dir or (_PROJECT_ROOT / "data" / "generated")
        label = scenario_ids[0] if len(scenario_ids) == 1 else f"multi_{len(scenario_ids)}_scenarios"
        manifest_path = out_dir / f"{label}_batch_{ts}.json"

    manifest = {
        "scenario_ids": scenario_ids,
        "algorithms": algorithms,
        "seeds_by_scenario": seeds_by_scenario,
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "total_planned": total,
        "total_executed": len(results),
        "failures": failures,
        "results": results,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nWrote manifest: {manifest_path}", flush=True)

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    raise SystemExit(main())
