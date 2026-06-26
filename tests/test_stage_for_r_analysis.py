"""Tests for R staging scenario id parsing."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.exploratory.stage_for_r_analysis import scenario_id_from_run


def test_scenario_id_from_junction_sim_ppo_runs() -> None:
    assert (
        scenario_id_from_run("base_normal_1_cab_seed56_final_ppo_60_1782303122382")
        == "base_normal_1"
    )
    assert (
        scenario_id_from_run(
            "base_normal_1_usc2_seed56_1782226158600_final_ppo_60_1782303122382",
        )
        == "base_normal_1"
    )


def test_scenario_id_from_junction_sim_actuated_runs() -> None:
    assert (
        scenario_id_from_run("base_normal_1_puv_scaled2x_cab_actuated_56_1780848860423")
        == "base_normal_1_puv_scaled2x"
    )
    assert (
        scenario_id_from_run("base_normal_1_puv_scaled2x_usc2_actuated_56_1780848860423")
        == "base_normal_1_puv_scaled2x"
    )


def test_scenario_id_from_junction_ppo_training_rollouts() -> None:
    assert scenario_id_from_run("ppo_cab_base_normal_1_56_1781509512987") == "ppo_cab_base_normal_1"
    assert scenario_id_from_run("ppo_usc2_base_normal_1_56_1782226161496") == "ppo_usc2_base_normal_1"


def test_scenario_id_from_legacy_runs() -> None:
    assert scenario_id_from_run("base_normal_1_ppo_60_1782303122382") == "base_normal_1"
    assert scenario_id_from_run("base_normal_1_puv_scaled2x_actuated_56_1780848860423") == (
        "base_normal_1_puv_scaled2x"
    )


def test_scenario_id_prefers_run_meta_json(tmp_path: Path) -> None:
    run_dir = tmp_path / "base_normal_1_cab_seed56_final_ppo_60_1782303122382"
    run_dir.mkdir()
    meta = {
        "junction_key": "cab",
        "scenario_id": "base_normal_1",
        "staging_scenario_id": "base_normal_1",
    }
    (run_dir / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert scenario_id_from_run(run_dir.name, run_dir) == "base_normal_1"
