"""Unit tests for PPO eval run id helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from sim.ppo_run_naming import make_ppo_eval_run_id, model_tag_from_checkpoint_path


def test_model_tag_from_seed_only_final() -> None:
    assert (
        model_tag_from_checkpoint_path(
            Path("data/models/ppo_cab/ppo_cab_ppo_base_normal_1_seed42_final.zip"),
        )
        == "seed42_final"
    )
    assert (
        model_tag_from_checkpoint_path(
            Path("data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip"),
        )
        == "seed56_final"
    )


def test_model_tag_from_training_timestamp_final() -> None:
    assert (
        model_tag_from_checkpoint_path(
            Path(
                "data/models/ppo_usc2/"
                "ppo_usc2_base_normal_1_seed56_1782226158600_final.zip"
            ),
        )
        == "seed56_1782226158600_final"
    )


def test_model_tag_rejects_non_final() -> None:
    with pytest.raises(ValueError, match="Cannot derive model tag"):
        model_tag_from_checkpoint_path(
            Path("data/models/ppo_usc2/ppo_usc2_base_normal_1_seed56_1782226158600_100000_steps.zip"),
        )


def test_make_ppo_eval_run_id_includes_model_tag_before_eval_seed() -> None:
    cab = make_ppo_eval_run_id(
        scenario_id="base_normal_1",
        junction_key="cab",
        model_path=Path("data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip"),
        eval_seed=60,
        timestamp_ms=1782303122382,
    )
    assert cab == "base_normal_1_cab_seed56_final_ppo_60_1782303122382"

    usc2 = make_ppo_eval_run_id(
        scenario_id="base_normal_1",
        junction_key="usc2",
        model_path=Path(
            "data/models/ppo_usc2/ppo_usc2_base_normal_1_seed56_1782226158600_final.zip"
        ),
        eval_seed=56,
        timestamp_ms=1782300419446,
    )
    assert usc2 == "base_normal_1_usc2_seed56_1782226158600_final_ppo_56_1782300419446"


def test_make_ppo_eval_run_id_scaled_scenario() -> None:
    run_id = make_ppo_eval_run_id(
        scenario_id="base_normal_1_puv_scaled4x",
        junction_key="cab",
        model_path=Path("data/models/ppo_cab/ppo_base_normal_1_seed56_final.zip"),
        eval_seed=56,
        timestamp_ms=1782134758919,
    )
    assert run_id == "base_normal_1_puv_scaled4x_cab_seed56_final_ppo_56_1782134758919"
