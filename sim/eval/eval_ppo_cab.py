"""
Evaluate a trained PPO Cab-junction policy with SimRunner-compatible KPI outputs.

Thin wrapper around :mod:`sim.eval.eval_ppo_junction` with ``--junction cab``.
See ``eval_ppo_junction`` for rollout behavior and CLI flags.

Usage::

    python -m sim.eval.eval_ppo_cab \\
        --model data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip \\
        --scenario base_normal_1 \\
        --seed 56
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from sim.cli_scenarios import add_scenario_arguments, resolve_scenario_ids_from_args
from sim.eval.eval_ppo_junction import PpoJunctionEvaluator, _parse_seeds
from sim.runner.sim_runner import RunSummary
from sim.train.ppo_training_utils import vecnormalize_path_for_model

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_SCENARIO = "base_normal_1"
_JUNCTION_KEY = "cab"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate a trained PPO Cab policy (deterministic KPI rollout).",
    )
    parser.add_argument(
        "--model",
        type=Path,
        required=True,
        help="Path to stable-baselines3 .zip (final or checkpoint)",
    )
    add_scenario_arguments(parser)
    parser.add_argument(
        "--seed",
        type=int,
        action="append",
        help="Demand RNG seed (repeat for multiple runs: --seed 56 --seed 57). Default: 56",
    )
    parser.add_argument(
        "--seeds",
        type=str,
        default="",
        help="Comma-separated demand seeds (alternative to repeated --seed); e.g. 56,57,58",
    )
    parser.add_argument("--port", type=int, default=8815)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Run output root (default: data/generated)",
    )
    parser.add_argument(
        "--stochastic",
        action="store_true",
        help="Use stochastic policy actions (default: deterministic)",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Short eval window (KPI begin + 120 s) for dev/CI",
    )
    parser.add_argument(
        "--vecnormalize",
        type=Path,
        default=None,
        help="VecNormalize .pkl from training (default: auto-detect beside --model)",
    )
    parser.add_argument(
        "--strict-sanity",
        action="store_true",
        help="Mark eval failed when mean E1 occupancy is below sanity threshold",
    )
    return parser.parse_args(argv)


# Backward-compatible wrapper (Cab omits junction_key in constructor).
class PpoCabEvaluator(PpoJunctionEvaluator):
    """Evaluate a trained Cab PPO policy; alias of ``PpoJunctionEvaluator(junction_key='cab')``."""

    def __init__(
        self,
        scenario_id: str,
        seed: int,
        model_path: Path,
        **kwargs: object,
    ) -> None:
        super().__init__(
            "cab",
            scenario_id,
            seed,
            model_path,
            **kwargs,  # type: ignore[arg-type]
        )


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args(argv)
    try:
        scenario_ids = resolve_scenario_ids_from_args(args, default=_DEFAULT_SCENARIO)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2

    seeds = _parse_seeds(args)
    output_dir = args.output_dir or (_PROJECT_ROOT / "data" / "generated")

    vec_path = args.vecnormalize or vecnormalize_path_for_model(args.model.resolve())
    if vec_path.is_file():
        print(f"Using VecNormalize stats: {vec_path}", flush=True)
    else:
        print(
            f"WARNING: VecNormalize stats not found at {vec_path} — "
            "using raw observations for model.predict",
            flush=True,
        )
        vec_path = None

    results: list[RunSummary] = []
    failures = 0

    for scenario_id in scenario_ids:
        for seed in seeds:
            print(
                f"\n=== PPO eval: {scenario_id} | seed={seed} | model={args.model.name} ===",
                flush=True,
            )
            evaluator = PpoJunctionEvaluator(
                _JUNCTION_KEY,
                scenario_id,
                seed,
                args.model,
                deterministic=not args.stochastic,
                port=args.port + (seed % 100),
                output_dir=output_dir,
                smoke=args.smoke,
                vecnormalize_path=vec_path,
                strict_sanity=args.strict_sanity,
            )
            summary = evaluator.run()
            results.append(summary)
            print(
                json.dumps(
                    {
                        "scenario_id": scenario_id,
                        "run_id": summary.get("run_id"),
                        "completed": summary.get("completed"),
                        "sanity": summary.get("sanity"),
                        "mean_e1_occ_pct": summary.get("mean_e1_occ_pct_kpi_window"),
                    },
                    indent=2,
                ),
            )
            if not summary.get("completed"):
                failures += 1

    if len(results) > 1:
        print(
            json.dumps(
                {
                    "total": len(results),
                    "failures": failures,
                    "run_ids": [r.get("run_id") for r in results],
                },
                indent=2,
            ),
        )

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
