"""Simulation algorithms (e.g. traffic-signal controllers)."""

from __future__ import annotations

from typing import Any

__all__ = ["ActuatedGapOutController", "BaseController", "ControllerResult", "FixedTimeController"]


def __getattr__(name: str) -> Any:
    if name == "BaseController":
        from sim.algorithms.base_controller import BaseController as _BC

        return _BC
    if name == "ControllerResult":
        from sim.algorithms.base_controller import ControllerResult as _CR

        return _CR
    if name == "FixedTimeController":
        from sim.algorithms.fixed_time import FixedTimeController as _FT

        return _FT
    if name == "ActuatedGapOutController":
        from sim.algorithms.actuated_gapout import ActuatedGapOutController as _AG

        return _AG
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
