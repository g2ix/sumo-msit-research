"""Gymnasium environments for reinforcement-learning signal control."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sim.envs.cab_junction_env import CabJunctionEnv

__all__ = ["CabJunctionEnv"]


def __getattr__(name: str) -> type:
    if name == "CabJunctionEnv":
        from sim.envs.cab_junction_env import CabJunctionEnv

        return CabJunctionEnv
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
