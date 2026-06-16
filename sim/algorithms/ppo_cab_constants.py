"""Shared constants for Cab junction PPO training and evaluation."""

from __future__ import annotations

CAB_E2_DETECTOR_ORDER: tuple[str, ...] = (
    "e2_cab_a_left",
    "e2_cab_a_right",
    "e2_cab_b_left",
    "e2_cab_b_right",
    "e2_cab_c_left",
    "e2_cab_c_right",
)

CAB_E1_DETECTOR_ORDER: tuple[str, ...] = (
    "e1_cab_a_left",
    "e1_cab_a_right",
    "e1_cab_b_left",
    "e1_cab_b_right",
    "e1_cab_c_left",
    "e1_cab_c_right",
)

CAB_OBS_DIM: int = 15
DEFAULT_REWARD_SCALE: float = 100.0
MIN_SANITY_E1_OCC_PCT: float = 35.0
