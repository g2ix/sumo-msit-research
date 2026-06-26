"""Unit tests for Cab PPO Phase 0 reward and sanity helpers."""

from __future__ import annotations

from unittest.mock import MagicMock

from sim.algorithms.ppo_cab_constants import CAB_E2_DETECTOR_ORDER, CAB_OBS_DIM
from sim.algorithms.ppo_cab_controller import CabPpoController
from sim.algorithms.ppo_junction_profile import get_ppo_junction_profile
from sim.ppo_run_naming import (
    make_sim_run_id,
    make_training_env_run_id,
    make_training_run_id,
    staging_scenario_id_for_junction_ppo,
)
from sim.train.ppo_training_utils import check_eval_sanity


def _make_controller(traci: MagicMock) -> CabPpoController:
    return CabPpoController(
        traci,
        "tls_test",
        list(CAB_E2_DETECTOR_ORDER),
        profile=get_ppo_junction_profile("cab"),
        sumo_begin=17_701.0,
        sumo_end=23_400.0,
        kpi_collection_begin=18_001.0,
        reward_scale=100.0,
    )


def test_make_training_run_id_includes_junction_and_timestamp() -> None:
    run_id = make_training_run_id(
        scenario_id="base_normal_1",
        seed=56,
        junction_key="cab",
        timestamp_ms=1781509512987,
    )
    assert run_id == "ppo_cab_base_normal_1_seed56_1781509512987"


def test_make_training_env_run_id_distinct_per_junction() -> None:
    cab = make_training_env_run_id(
        scenario_id="base_normal_1",
        seed=56,
        junction_key="cab",
        timestamp_ms=1781509512987,
    )
    usc2 = make_training_env_run_id(
        scenario_id="base_normal_1",
        seed=56,
        junction_key="usc2",
        timestamp_ms=1781509512987,
    )
    assert cab == "ppo_cab_base_normal_1_56_1781509512987"
    assert usc2 == "ppo_usc2_base_normal_1_56_1781509512987"
    assert cab != usc2


def test_make_sim_run_id_includes_junction_before_algorithm() -> None:
    cab = make_sim_run_id(
        scenario_id="base_normal_1",
        algorithm="actuated",
        seed=60,
        junction_key="cab",
        timestamp_ms=1782303122382,
    )
    usc2 = make_sim_run_id(
        scenario_id="base_normal_1",
        algorithm="fixed",
        seed=60,
        junction_key="usc2",
        timestamp_ms=1782303122382,
    )
    assert cab == "base_normal_1_cab_actuated_60_1782303122382"
    assert usc2 == "base_normal_1_usc2_fixed_60_1782303122382"


def test_make_sim_run_id_scaled_actuated() -> None:
    run_id = make_sim_run_id(
        scenario_id="base_normal_1_puv_scaled2x",
        algorithm="actuated",
        seed=56,
        junction_key="cab",
        timestamp_ms=1780848860423,
    )
    assert run_id == "base_normal_1_puv_scaled2x_cab_actuated_56_1780848860423"


def test_staging_scenario_id_for_junction_ppo() -> None:
    assert staging_scenario_id_for_junction_ppo("base_normal_1", "cab") == "ppo_cab_base_normal_1"
    assert staging_scenario_id_for_junction_ppo("base_normal_1", "usc2") == "ppo_usc2_base_normal_1"


def test_compute_reward_uses_delta_not_level() -> None:
    traci = MagicMock()
    traci.simulation.getTime.return_value = 18_000.0
    traci.trafficlight.getPhase.return_value = 0
    traci.trafficlight.getControlledLanes.return_value = ["lane_a"]
    traci.lane.getWaitingTime.return_value = 100.0
    traci.lanearea.getLastStepHaltingNumber.return_value = 4.0
    traci.lanearea.getLastStepVehicleNumber.return_value = 6.0

    ctrl = _make_controller(traci)
    ctrl.reset_reward_state()

    traci.lane.getWaitingTime.return_value = 110.0
    traci.lanearea.getLastStepHaltingNumber.return_value = 5.0
    r1 = ctrl.compute_reward()
    assert r1 == -(10.0 + 0.5 * 1.0) / 100.0

    traci.lane.getWaitingTime.return_value = 110.0
    traci.lanearea.getLastStepHaltingNumber.return_value = 5.0
    r2 = ctrl.compute_reward()
    assert r2 == 0.0


def test_observation_dim_includes_sim_time() -> None:
    traci = MagicMock()
    traci.simulation.getTime.return_value = 20_000.0
    traci.trafficlight.getPhase.return_value = 2
    traci.lanearea.getLastStepHaltingNumber.return_value = 1.0
    traci.lanearea.getLastStepVehicleNumber.return_value = 2.0

    ctrl = _make_controller(traci)
    obs = ctrl.get_observation()
    assert obs.shape == (CAB_OBS_DIM,)
    assert 0.0 <= float(obs[-1]) <= 1.0


def test_check_eval_sanity_flags_low_occupancy() -> None:
    result = check_eval_sanity(0.5, min_e1_occ_pct=2.0)
    assert result["passed"] is False
