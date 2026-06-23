"""Unit tests for Cab PPO Phase 0 reward and sanity helpers."""

from __future__ import annotations

from unittest.mock import MagicMock

from sim.algorithms.ppo_cab_constants import CAB_E2_DETECTOR_ORDER, CAB_OBS_DIM
from sim.algorithms.ppo_cab_controller import CabPpoController
from sim.train.ppo_training_utils import check_eval_sanity, make_training_run_id


def _make_controller(traci: MagicMock) -> CabPpoController:
    return CabPpoController(
        traci,
        "tls_test",
        list(CAB_E2_DETECTOR_ORDER),
        sumo_begin=17_701.0,
        sumo_end=23_400.0,
        kpi_collection_begin=18_001.0,
        reward_scale=100.0,
    )


def test_make_training_run_id_includes_timestamp() -> None:
    run_id = make_training_run_id(
        scenario_id="base_normal_1",
        seed=56,
        timestamp_ms=1781509512987,
    )
    assert run_id == "ppo_base_normal_1_seed56_1781509512987"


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


def test_eval_sanity_flags_low_e1() -> None:
    ok = check_eval_sanity(48.0)
    bad = check_eval_sanity(20.0)
    assert ok["passed"] is True
    assert bad["passed"] is False
    assert bad["reason"] is not None
