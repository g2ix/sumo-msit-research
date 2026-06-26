"""Unit tests for eval_ppo_junction CLI and evaluator wiring."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from sim.algorithms.ppo_junction_profile import get_ppo_junction_profile
from sim.eval.eval_ppo_junction import PpoJunctionEvaluator, _parse_args, _parse_seeds


def test_parse_args_usc2() -> None:
    args = _parse_args(
        [
            "--junction",
            "usc2",
            "--model",
            "data/models/ppo_usc2/model_final.zip",
            "--seed",
            "56",
        ],
    )
    assert args.junction == "usc2"
    assert args.scenario == "base_normal_1"
    assert _parse_seeds(args) == [56]


def test_evaluator_stores_junction_profile() -> None:
    model = Path("data/models/ppo_usc2/model_final.zip")
    evaluator = PpoJunctionEvaluator(
        "usc2",
        "base_normal_1",
        56,
        model,
    )
    profile = get_ppo_junction_profile("usc2")
    assert evaluator.junction_key == "usc2"
    assert profile.obs_dim == 11


def test_main_exits_when_model_missing() -> None:
    from sim.eval import eval_ppo_junction

    missing = Path("data/models/ppo_usc2/does_not_exist_final.zip")
    with patch.object(eval_ppo_junction, "_load_ppo_model", side_effect=FileNotFoundError("missing")):
        evaluator = PpoJunctionEvaluator("usc2", "base_normal_1", 56, missing)
        summary = evaluator.run()
    assert summary["completed"] is False
    assert summary["junction_key"] == "usc2"
    assert summary.get("error") is not None
