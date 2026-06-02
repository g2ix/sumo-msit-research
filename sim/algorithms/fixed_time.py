"""Algorithm 1 baseline: fixed pre-timed signal control."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from sim.algorithms.base_controller import BaseController, ControllerResult
from sim.builder.config_parser import ConfigParser

logger = logging.getLogger(__name__)


class FixedTimeController(BaseController):
    """
    FixedTimeController is the Algorithm 1 baseline.

    All study TLS in ``signal_control.detector_groups`` run **only** the static
    ``tlLogic`` programs from ``map.net.xml``. This controller never calls
    ``trafficlight.setProgramLogic`` or ``setPhase`` for timing.

    It monitors E1/E2 detectors for KPI collection only. It does NOT:
    - Switch bs_8/bs_14 stops at runtime
    - Adjust timing from detector readings
    - Respond to pedestrian crossings dynamically
    """

    def __init__(
        self,
        traci_conn: Any,
        config_parser: ConfigParser,
        junction_ids: list[str] | None = None,
        controller_config: dict[str, Any] | None = None,
        *,
        detector_add_path: Path | None = None,
        project_root: Path | None = None,
    ) -> None:
        super().__init__(traci_conn, config_parser, list(junction_ids or []))
        self._project_root = project_root or Path(__file__).resolve().parent.parent.parent
        self._detector_add_path = detector_add_path or (
            self._project_root / "sumo_assets" / "detector.add.xml"
        )

        self._prev_phase: dict[str, int] = {}
        self._phase_start_sim_time: dict[str, float] = {}
        self._junction_e1: dict[str, list[str]] = {}
        self._junction_e2: dict[str, list[str]] = {}
        self._last_interval_vehicle_sum: dict[str, int] = {}

    def on_start(self) -> None:
        try:
            _, detector_lanes, det_kind = self._parse_detector_add_xml(self._detector_add_path)
        except Exception as e:
            raise RuntimeError(
                f"Failed to parse detector additional file {self._detector_add_path}: {e}",
            ) from e

        study_tls = self._config_parser.get_study_tls_junction_ids()
        all_tls = set(self._traci.trafficlight.getIDList())
        extra = set(self.get_junction_ids())
        monitored = sorted((set(study_tls) | extra) & all_tls)
        missing = (set(study_tls) | extra) - all_tls
        if missing:
            logger.warning(
                "Skipping TLS ids not present in the loaded network: %s",
                sorted(missing),
            )

        self._junction_ids.clear()
        self._junction_ids.extend(monitored)
        self._last_interval_vehicle_sum.clear()

        if not self._junction_ids:
            raise RuntimeError(
                "FixedTimeController.on_start: no study traffic lights in the loaded network.",
            )

        self._junction_e1 = {j: [] for j in self._junction_ids}
        self._junction_e2 = {j: [] for j in self._junction_ids}
        for det_id, lanes in detector_lanes.items():
            kind = det_kind[det_id]
            for jid in self._junction_ids:
                try:
                    controlled = set(self._traci.trafficlight.getControlledLanes(jid))
                except Exception as e:
                    raise RuntimeError(
                        f"trafficlight.getControlledLanes failed for junction_id={jid!r}: {e}",
                    ) from e
                if lanes & controlled:
                    if kind == "e1":
                        self._junction_e1[jid].append(det_id)
                    else:
                        self._junction_e2[jid].append(det_id)

        for jid in self._junction_ids:
            try:
                ph = int(self._traci.trafficlight.getPhase(jid))
            except Exception as e:
                raise RuntimeError(
                    f"trafficlight.getPhase failed for junction_id={jid!r}: {e}",
                ) from e
            self._prev_phase[jid] = ph
            self._phase_start_sim_time[jid] = 0.0

        self._stats["monitored_junctions"] = list(self._junction_ids)
        self._stats["net_program_only"] = True
        self._stats["phase_changes"] = 0

    def on_end(self) -> None:
        self._last_interval_vehicle_sum.clear()

    def step(self, sim_time: float) -> list[ControllerResult]:
        results: list[ControllerResult] = []
        for jid in self._junction_ids:
            try:
                phase = int(self._traci.trafficlight.getPhase(jid))
            except Exception as e:
                raise RuntimeError(
                    f"trafficlight.getPhase failed for junction_id={jid!r}: {e}",
                ) from e
            try:
                phase_duration = float(self._traci.trafficlight.getPhaseDuration(jid))
            except Exception as e:
                raise RuntimeError(
                    f"trafficlight.getPhaseDuration failed for junction_id={jid!r}: {e}",
                ) from e

            prev = self._prev_phase.get(jid, phase)
            if phase != prev:
                elapsed = sim_time - self._phase_start_sim_time.get(jid, sim_time)
                logger.info(
                    "phase_change sim_time=%s junction_id=%s prev_phase=%s new_phase=%s "
                    "elapsed_duration=%s",
                    sim_time,
                    jid,
                    prev,
                    phase,
                    elapsed,
                )
                self._prev_phase[jid] = phase
                self._phase_start_sim_time[jid] = sim_time
                self._stats["phase_changes"] = int(self._stats.get("phase_changes", 0)) + 1

            results.append(
                ControllerResult(
                    sim_time=sim_time,
                    junction_id=jid,
                    current_phase=phase,
                    phase_duration=phase_duration,
                    vehicles_per_approach=self._vehicles_per_approach(jid),
                    queue_lengths=self._queue_lengths(jid),
                    waiting_times=self._waiting_times_controlled(jid),
                    throughput_delta=self._throughput_delta(jid),
                ),
            )
        return results

    def _parse_detector_add_xml(
        self,
        path: Path,
    ) -> tuple[set[str], dict[str, set[str]], dict[str, str]]:
        """Parse detector.add.xml: optional tls attrs, detector id -> lanes, e1/e2 kind."""
        if not path.is_file():
            raise FileNotFoundError(path)
        tree = ET.parse(path)
        root_el = tree.getroot()
        explicit_tls: set[str] = set()
        detector_lanes: dict[str, set[str]] = {}
        det_kind: dict[str, str] = {}

        for elem in root_el.iter():
            j = elem.get("junction") or elem.get("tl") or elem.get("trafficLight")
            if j:
                explicit_tls.add(str(j))

            tag = elem.tag.split("}")[-1]
            if tag == "inductionLoop":
                did = elem.get("id")
                lane = elem.get("lane")
                if did and lane:
                    detector_lanes[did] = {lane}
                    det_kind[did] = "e1"
            elif tag == "laneAreaDetector":
                did = elem.get("id")
                if not did:
                    continue
                lanes: set[str] = set()
                lane_one = elem.get("lane")
                lanes_raw = elem.get("lanes")
                if lane_one:
                    lanes.add(lane_one)
                if lanes_raw:
                    lanes.update(lanes_raw.split())
                if lanes:
                    detector_lanes[did] = lanes
                    det_kind[did] = "e2"

        return explicit_tls, detector_lanes, det_kind

    def _vehicles_per_approach(self, junction_id: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for det_id in self._junction_e1.get(junction_id, []):
            try:
                out[det_id] = int(self._traci.inductionloop.getLastStepVehicleNumber(det_id))
            except Exception as e:
                raise RuntimeError(
                    f"inductionloop.getLastStepVehicleNumber failed for detector_id={det_id!r}: {e}",
                ) from e
        return out

    def _queue_lengths(self, junction_id: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for det_id in self._junction_e2.get(junction_id, []):
            try:
                out[det_id] = float(self._traci.lanearea.getLastStepHaltingNumber(det_id))
            except Exception as e:
                raise RuntimeError(
                    f"lanearea.getLastStepHaltingNumber failed for detector_id={det_id!r}: {e}",
                ) from e
        return out

    def _waiting_times_controlled(self, junction_id: str) -> dict[str, float]:
        out: dict[str, float] = {}
        try:
            lanes = self._traci.trafficlight.getControlledLanes(junction_id)
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.getControlledLanes failed for junction_id={junction_id!r}: {e}",
            ) from e
        for lane_id in lanes:
            try:
                out[lane_id] = float(self._traci.lane.getWaitingTime(lane_id))
            except Exception as e:
                raise RuntimeError(
                    f"lane.getWaitingTime failed for lane_id={lane_id!r}: {e}",
                ) from e
        return out

    def _throughput_delta(self, junction_id: str) -> int:
        """Vehicles passed E1 loops since last step (``getIntervalVehicleNumber`` delta)."""
        cur = 0
        for det_id in self._junction_e1.get(junction_id, []):
            try:
                cur += int(self._traci.inductionloop.getIntervalVehicleNumber(det_id))
            except Exception as e:
                raise RuntimeError(
                    f"inductionloop.getIntervalVehicleNumber failed for "
                    f"detector_id={det_id!r}: {e}",
                ) from e
        prev = self._last_interval_vehicle_sum.get(junction_id)
        self._last_interval_vehicle_sum[junction_id] = cur
        if prev is None:
            return 0
        return int(cur - prev)


def _cli() -> int:
    print(FixedTimeController.__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
