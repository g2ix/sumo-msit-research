"""Algorithm 1 baseline: fixed pre-timed signal control."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from sim.algorithms.base_controller import BaseController, ControllerResult
from sim.algorithms.tls_constants import TLS_IDS_USE_NET_PROGRAM
from sim.builder.config_parser import ConfigParser

logger = logging.getLogger(__name__)


class FixedTimeController(BaseController):
    """
    FixedTimeController is the Algorithm 1 baseline. It runs a fixed pre-timed cycle
    on monitored junctions (detector-discovered TLS, explicit tls attrs, optional extras)
    minus signal_control.adaptive_tls_junction_ids except person_demand.bottleneck_junction.id.
    It does NOT:
    - Switch bs_8/bs_14 stops at runtime (uses static XML stop definitions only)
    - Adjust timing based on detector readings
    - Respond to pedestrian crossings dynamically
    This is intentional — it represents current fixed-signal operation for comparison.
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
        cfg = dict(controller_config or {})
        self._cycle_ns_green = float(cfg.get("cycle_ns_green", 40))
        self._cycle_ew_green = float(cfg.get("cycle_ew_green", 40))
        self._cycle_amber = float(cfg.get("cycle_amber", 5))

        self._prev_phase: dict[str, int] = {}
        self._phase_start_sim_time: dict[str, float] = {}
        self._junction_e1: dict[str, list[str]] = {}
        self._junction_e2: dict[str, list[str]] = {}
        self._last_interval_vehicle_sum: dict[str, int] = {}

    def on_start(self) -> None:
        try:
            explicit_tls, detector_lanes, det_kind = self._parse_detector_add_xml(self._detector_add_path)
        except Exception as e:
            raise RuntimeError(
                f"Failed to parse detector additional file {self._detector_add_path}: {e}",
            ) from e

        try:
            root = self._config_parser.load()
            bj = root.person_demand.bottleneck_junction
            bottleneck_tls = str(bj["id"])
        except Exception as e:
            raise RuntimeError(
                "Failed to read person_demand.bottleneck_junction.id from corridor_config: "
                f"{e}",
            ) from e

        tls_from_detectors = self._tls_ids_covering_detector_lanes(detector_lanes)
        all_tls = set(self._traci.trafficlight.getIDList())
        extra = set(self.get_junction_ids())
        monitored = (explicit_tls | tls_from_detectors | {bottleneck_tls} | extra) & all_tls
        # Algorithm 1: do not apply fixed-time programs to USC extension signals (algorithms 2/3 only).
        for ex in self._config_parser.get_fixed_time_tls_exclusions():
            monitored.discard(ex)
        unknown = ({bottleneck_tls} | explicit_tls | tls_from_detectors | extra) - all_tls
        if unknown:
            logger.warning(
                "Skipping TLS ids not present in the loaded network: %s",
                sorted(unknown),
            )

        self._junction_ids.clear()
        self._junction_ids.extend(sorted(monitored))
        self._last_interval_vehicle_sum.clear()

        if not self._junction_ids:
            raise RuntimeError(
                "FixedTimeController.on_start: no monitored traffic lights after discovery.",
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
            if jid in TLS_IDS_USE_NET_PROGRAM:
                continue
            self._install_four_phase_program(jid)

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
        self._stats["cycle_ns_green"] = self._cycle_ns_green
        self._stats["cycle_ew_green"] = self._cycle_ew_green
        self._stats["cycle_amber"] = self._cycle_amber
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

            vpa = self._vehicles_per_approach(jid)
            ql = self._queue_lengths(jid)
            wt = self._waiting_times_controlled(jid)
            tput = self._throughput_delta(jid)

            results.append(
                ControllerResult(
                    sim_time=sim_time,
                    junction_id=jid,
                    current_phase=phase,
                    phase_duration=phase_duration,
                    vehicles_per_approach=vpa,
                    queue_lengths=ql,
                    waiting_times=wt,
                    throughput_delta=tput,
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

    def _tls_ids_covering_detector_lanes(
        self,
        detector_lanes: dict[str, set[str]],
    ) -> set[str]:
        out: set[str] = set()
        all_lane_union: set[str] = set()
        for ls in detector_lanes.values():
            all_lane_union |= ls
        for tls_id in self._traci.trafficlight.getIDList():
            try:
                controlled = set(self._traci.trafficlight.getControlledLanes(tls_id))
            except Exception as e:
                raise RuntimeError(
                    f"trafficlight.getControlledLanes failed for junction_id={tls_id!r}: {e}",
                ) from e
            if controlled & all_lane_union:
                out.add(tls_id)
        return out

    def _install_four_phase_program(self, junction_id: str) -> None:
        """Replace TLS program with four phases (NS green, amber, EW green, amber). Writes TraCI."""
        tr = self._traci

        try:
            prog_id = tr.trafficlight.getProgram(junction_id)
            logics = tr.trafficlight.getAllProgramLogics(junction_id)
        except Exception as e:
            raise RuntimeError(
                f"Failed to read traffic light programs for junction_id={junction_id!r}: {e}",
            ) from e

        current = next((lg for lg in logics if lg.programID == prog_id), logics[0])
        old_phases = list(current.phases)
        if len(old_phases) < 4:
            raise RuntimeError(
                f"junction_id={junction_id!r}: default program has {len(old_phases)} phases; "
                "need at least 4 for fixed NS/amber/EW/amber template.",
            )

        durations = [
            self._cycle_ns_green,
            self._cycle_amber,
            self._cycle_ew_green,
            self._cycle_amber,
        ]
        new_phases: list[Any] = []
        for i in range(4):
            op = old_phases[i]
            dur = int(durations[i])
            new_phases.append(
                tr.trafficlight.Phase(
                    dur,
                    op.state,
                    minDur=dur,
                    maxDur=dur,
                    next=op.next,
                    name=getattr(op, "name", "") or "",
                    earlyTarget=getattr(op, "earlyTarget", "") or "",
                ),
            )

        new_logic = tr.trafficlight.Logic(
            current.programID,
            current.type,
            0,
            new_phases,
            subParameter=current.subParameter,
        )
        try:
            tr.trafficlight.setProgramLogic(junction_id, new_logic)
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.setProgramLogic failed for junction_id={junction_id!r}: {e}",
            ) from e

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
