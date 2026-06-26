"""Unit tests for PPO junction profiles (four study TLS)."""

from __future__ import annotations

from sim.algorithms.ppo_cab_constants import CAB_E2_DETECTOR_ORDER, CAB_OBS_DIM
from sim.algorithms.ppo_junction_profile import (
    PPO_JUNCTION_IMPLEMENTATION_ORDER,
    PPO_JUNCTION_KEYS,
    e1_detector_id_for_e2,
    get_ppo_junction_profile,
)


def test_cab_profile_matches_phase0_constants() -> None:
    profile = get_ppo_junction_profile("cab")
    assert profile.tls_id == "cluster_1111307407_323632095"
    assert profile.e2_detector_order == CAB_E2_DETECTOR_ORDER
    assert profile.obs_dim == CAB_OBS_DIM


def test_usc2_profile_has_four_e2_detectors() -> None:
    profile = get_ppo_junction_profile("usc2")
    assert profile.key == "usc2"
    assert profile.tls_id == "cluster_1087778544_5222533060"
    assert len(profile.e2_detector_order) == 4
    assert profile.obs_dim == 11
    assert profile.e1_sanity_order == tuple(
        e1_detector_id_for_e2(e2) for e2 in profile.e2_detector_order
    )


def test_all_study_junctions_registered() -> None:
    assert set(PPO_JUNCTION_KEYS) == {"cab", "usc1", "usc2", "usc3"}
    for key in PPO_JUNCTION_KEYS:
        profile = get_ppo_junction_profile(key)
        assert profile.obs_dim == 2 * len(profile.e2_detector_order) + 3
        assert len(profile.e1_sanity_order) == len(profile.e2_detector_order)


def test_implementation_order_starts_with_cab_then_usc2() -> None:
    assert PPO_JUNCTION_IMPLEMENTATION_ORDER[0] == "cab"
    assert PPO_JUNCTION_IMPLEMENTATION_ORDER[1] == "usc2"
