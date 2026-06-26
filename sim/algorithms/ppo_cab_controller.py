"""Algorithm 3: PPO reinforcement-learning control at the Cab (Talamban bottleneck) TLS."""

from __future__ import annotations

from sim.algorithms.ppo_cab_constants import CAB_E2_DETECTOR_ORDER
from sim.algorithms.ppo_junction_controller import JunctionPpoController
from sim.algorithms.ppo_junction_profile import get_ppo_junction_profile, resolve_tls_and_detectors
from sim.builder.config_parser import ConfigParser

# Backward-compatible aliases for Cab-only call sites.
CabPpoController = JunctionPpoController


def resolve_cab_tls_and_detectors(config_parser: ConfigParser) -> tuple[str, list[str]]:
    """Return Cab TLS id and ordered ``e2_cab_*`` detector ids from corridor config."""
    tls_id, detector_ids, profile = resolve_tls_and_detectors("cab", config_parser=config_parser)
    if tuple(detector_ids) != CAB_E2_DETECTOR_ORDER:
        raise ValueError(
            "Cab TLS detector order from corridor_config does not match ppo_cab_constants.",
        )
    _ = profile
    return tls_id, detector_ids
