"""PPO junction profiles for the four study TLS (Algorithm 3, one policy per junction)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from sim.algorithms.ppo_cab_constants import (
    CAB_E1_DETECTOR_ORDER,
    CAB_E2_DETECTOR_ORDER,
    DEFAULT_REWARD_SCALE,
    MIN_SANITY_E1_OCC_PCT,
)
from sim.builder.config_parser import ConfigParser

PPO_JUNCTION_KEYS: Final[tuple[str, ...]] = ("cab", "usc1", "usc2", "usc3")

_PROFILE_TLS_BY_KEY: Final[dict[str, str]] = {
    "cab": "cluster_1111307407_323632095",
    "usc1": "1087778564",
    "usc2": "cluster_1087778544_5222533060",
    "usc3": "cluster1519100521_cluster_324580480_5222533058",
}

_PROFILE_LABEL_BY_KEY: Final[dict[str, str]] = {
    "cab": "Bottleneck / Cabangcalan / Talamban",
    "usc1": "USC Gate 1",
    "usc2": "USC Gate 2",
    "usc3": "USC Gate 3",
}

# Implementation order aligned with study rollout (Cab done → Gate 2 → Gate 1 → Gate 3).
PPO_JUNCTION_IMPLEMENTATION_ORDER: Final[tuple[str, ...]] = ("cab", "usc2", "usc1", "usc3")


@dataclass(frozen=True)
class PpoJunctionProfile:
    """Detector layout and metadata for single-junction PPO training/eval."""

    key: str
    tls_id: str
    label: str
    e2_detector_order: tuple[str, ...]
    e1_sanity_order: tuple[str, ...]
    reward_scale: float = DEFAULT_REWARD_SCALE
    min_sanity_e1_occ_pct: float = MIN_SANITY_E1_OCC_PCT

    @property
    def obs_dim(self) -> int:
        """``2 * n_e2 + phase + elapsed_green + sim_time``."""
        return 2 * len(self.e2_detector_order) + 3

    @property
    def model_dir_name(self) -> str:
        return f"ppo_{self.key}"


def e1_detector_id_for_e2(e2_id: str) -> str:
    """Map gap-out E2 id to paired E1 loop (``e2_*`` → ``e1_*``)."""
    if not e2_id.startswith("e2_"):
        raise ValueError(f"Expected e2 detector id, got {e2_id!r}")
    return f"e1_{e2_id[3:]}"


def get_ppo_junction_profile(
    junction_key: str,
    *,
    config_parser: ConfigParser | None = None,
) -> PpoJunctionProfile:
    """
    Return the PPO profile for a study junction.

    ``cab`` uses fixed detector order from ``ppo_cab_constants``; other keys read
    ``signal_control.detector_groups`` gap-out E2 lists from corridor config.
    """
    key = str(junction_key).strip().lower()
    if key not in _PROFILE_TLS_BY_KEY:
        valid = ", ".join(PPO_JUNCTION_KEYS)
        raise ValueError(f"Unknown PPO junction key {junction_key!r}; use one of: {valid}")

    tls_id = _PROFILE_TLS_BY_KEY[key]
    label = _PROFILE_LABEL_BY_KEY[key]

    if key == "cab":
        e2_order = CAB_E2_DETECTOR_ORDER
        e1_order = CAB_E1_DETECTOR_ORDER
    else:
        parser = config_parser or ConfigParser()
        groups = parser.get_detector_groups()
        if tls_id not in groups:
            raise ValueError(
                f"No detector_groups entry for tls_id={tls_id!r} (junction {key!r}) "
                "in corridor_config.json signal_control.detector_groups.",
            )
        group = groups[tls_id]
        e2_list = list(group.gap_out.group_a_e2) + list(group.gap_out.group_b_e2)
        if not e2_list:
            raise ValueError(f"Junction {key!r} ({tls_id!r}) has no gap-out E2 detectors configured.")
        e2_order = tuple(e2_list)
        e1_order = tuple(e1_detector_id_for_e2(e2) for e2 in e2_order)

    return PpoJunctionProfile(
        key=key,
        tls_id=tls_id,
        label=label,
        e2_detector_order=e2_order,
        e1_sanity_order=e1_order,
    )


def resolve_tls_and_detectors(
    junction_key: str,
    *,
    config_parser: ConfigParser | None = None,
) -> tuple[str, list[str], PpoJunctionProfile]:
    """Return ``(tls_id, e2_detector_ids, profile)`` for a junction key."""
    profile = get_ppo_junction_profile(junction_key, config_parser=config_parser)
    return profile.tls_id, list(profile.e2_detector_order), profile
