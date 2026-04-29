"""Abstract traffic-signal controller with shared TraCI helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from sim.builder.config_parser import ConfigParser


@dataclass
class ControllerResult:
    """Per-step controller telemetry for one junction (or aggregate row)."""

    sim_time: float
    junction_id: str
    current_phase: int
    phase_duration: float
    vehicles_per_approach: dict[str, int]
    queue_lengths: dict[str, float]
    waiting_times: dict[str, float]
    throughput_delta: int


class BaseController(ABC):
    """
    Base class for TLS / corridor controllers.

    Parameters
    ----------
    traci_conn
        Injected TraCI module (same API as ``import traci``), not imported here.
    config_parser
        Shared corridor configuration accessor.
    junction_ids
        Traffic-light / junction ids this controller manages.
    """

    def __init__(
        self,
        traci_conn: Any,
        config_parser: ConfigParser,
        junction_ids: list[str],
    ) -> None:
        self._traci = traci_conn
        self._config_parser = config_parser
        self._junction_ids = list(junction_ids)
        self._stats: dict[str, Any] = {}

    @abstractmethod
    def step(self, sim_time: float) -> list[ControllerResult]:
        """Advance controller for one simulation step; return per-junction results."""

    @abstractmethod
    def on_start(self) -> None:
        """Called once after TraCI is connected, before the first ``step``."""

    @abstractmethod
    def on_end(self) -> None:
        """Called when the simulation run ends."""

    def get_stats(self) -> dict[str, Any]:
        """Arbitrary aggregate stats; subclasses may populate ``_stats``."""
        return dict(self._stats)

    def get_junction_ids(self) -> list[str]:
        return list(self._junction_ids)

    def _get_phase_duration(self, junction_id: str) -> float:
        try:
            return float(self._traci.trafficlight.getPhaseDuration(junction_id))
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.getPhaseDuration failed for junction_id={junction_id!r}: {e}",
            ) from e

    def _set_phase(self, junction_id: str, phase_index: int) -> None:
        try:
            self._traci.trafficlight.setPhase(junction_id, phase_index)
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.setPhase failed for junction_id={junction_id!r}, "
                f"phase_index={phase_index}: {e}",
            ) from e

    def _get_detector_count(self, detector_id: str) -> int:
        try:
            return int(self._traci.inductionloop.getLastStepVehicleNumber(detector_id))
        except Exception as e:
            raise RuntimeError(
                f"inductionloop.getLastStepVehicleNumber failed for detector_id={detector_id!r}: {e}",
            ) from e

    def _get_queue_length(self, detector_id: str) -> float:
        try:
            return float(self._traci.lanearea.getLastStepHaltingNumber(detector_id))
        except Exception as e:
            raise RuntimeError(
                f"lanearea.getLastStepHaltingNumber failed for detector_id={detector_id!r}: {e}",
            ) from e


def _cli() -> int:
    """Standalone smoke check: module imports; ``BaseController`` is abstract."""
    _ = (ControllerResult, BaseController)
    print("OK: BaseController / ControllerResult importable (subclass BaseController to run).")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
