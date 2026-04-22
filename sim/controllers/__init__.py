"""Simulation controllers (non-signal logic that runs alongside TraCI)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sim.controllers.puv_stop_manager import PuvStopManager

__all__ = ["PuvStopManager"]


def __getattr__(name: str) -> Any:
    if name == "PuvStopManager":
        from sim.controllers.puv_stop_manager import PuvStopManager

        return PuvStopManager
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
