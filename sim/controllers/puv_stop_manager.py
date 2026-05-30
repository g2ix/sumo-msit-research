"""Mid-block stop-anywhere behavior for eligible PUV types (TraCI), independent of signal control."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path
from typing import Any

import numpy as np

from sim.builder.config_parser import ConfigParser

logger = logging.getLogger(__name__)

# Always excluded from stochastic mid-block stops (regardless of JSON).
_PUV_BUS_EXCLUSION: frozenset[str] = frozenset({"puv_bus", "puv_bus_inner"})


def _stable_rng_seed(vehicle_id: str, step: int) -> int:
    """Deterministic 64-bit seed for numpy Generator (reproducible across runs)."""
    h = hashlib.sha256(f"{vehicle_id}:{step}".encode()).digest()
    return int.from_bytes(h[:8], "little", signed=False)


class PuvStopManager:
    """
    Stop-anywhere mechanism for eligible PUV types via ``traci.vehicle.setStop``.

    Not a traffic-signal controller — intended to run alongside any ``BaseController``
    implementation each simulation step.
    """

    def __init__(
        self,
        traci_conn: Any,
        config_parser: ConfigParser,
        stochastic_config: dict[str, Any],
    ) -> None:
        """
        Parameters
        ----------
        traci_conn
            The TraCI module (``import traci``) after ``traci.start`` / ``traci.init``.
        config_parser
            Parsed corridor config (retained for callers; optional future use).
        stochastic_config
            Typically ``config_parser.get_stochastic_stop_config()`` from
            ``config/stochastic_stops.json``.
        """
        self._traci = traci_conn
        self._config_parser = config_parser
        self._cfg = dict(stochastic_config)
        self._enabled: bool = bool(self._cfg.get("enabled", True))

        self._check_interval: int = int(self._cfg.get("check_interval_steps", 10))
        self._eligible: frozenset[str] = frozenset(
            str(x) for x in (self._cfg.get("eligible_vtypes") or [])
        )
        self._excluded: frozenset[str] = frozenset(
            str(x) for x in (self._cfg.get("excluded_vtypes") or [])
        ) | _PUV_BUS_EXCLUSION

        dur = self._cfg.get("stop_duration_range_seconds", [5, 15])
        if isinstance(dur, (list, tuple)) and len(dur) >= 2:
            self._dur_lo = float(dur[0])
            self._dur_hi = float(dur[1])
        else:
            self._dur_lo, self._dur_hi = 5.0, 15.0

        self._min_speed: float = float(self._cfg.get("min_speed_to_be_eligible_ms", 2.0))
        self._min_dist_junction: float = float(self._cfg.get("min_distance_from_junction_m", 20.0))
        self._min_dist_between: float = float(self._cfg.get("min_distance_between_stops_m", 80.0))
        self._cooldown_bus: float = float(self._cfg.get("cooldown_after_busstop_seconds", 30.0))

        bl = self._cfg.get("edge_blacklist", [])
        self._edge_blacklist: frozenset[str] = frozenset(str(x) for x in bl) if isinstance(bl, list) else frozenset()

        self._per_vtype: dict[str, Any] = {}
        pv = self._cfg.get("per_vtype_overrides")
        if isinstance(pv, dict):
            self._per_vtype = {str(k): v for k, v in pv.items()}

        self._min_ahead_m: float = float(self._cfg.get("min_stop_ahead_m", 8.0))

        bm = self._cfg.get("band_multipliers")
        self._band_mult: dict[str, float] = {}
        if isinstance(bm, dict):
            self._band_mult = {str(k): float(v) for k, v in bm.items()}

        self._step_counter: int = 0
        self._last_stop_position: dict[str, tuple[str, float]] = {}
        self._last_busstop_departure: dict[str, float] = {}
        self._stop_event_log: list[dict[str, Any]] = []
        self._vehicle_midblock_stop_count: dict[str, int] = {}
        self._vehicles_at_bus_stop: set[str] = set()
        # After a failed setStop, suppress retries for this vehicle (avoids TraCI stderr spam).
        self._stop_retry_after: dict[str, float] = {}
        self._stop_retry_cooldown_s: float = float(
            self._cfg.get("stop_retry_cooldown_seconds", 45.0)
        )

    @staticmethod
    def _vclass_may_use_lane(
        traci_mod: Any,
        lane_id: str,
        vclass: str,
    ) -> bool:
        """
        Return False if the lane's allow/disallow rules exclude vClass.
        An empty getAllowed() tuple means all vClasses are allowed.
        """
        try:
            allowed: tuple = tuple(traci_mod.lane.getAllowed(lane_id))
            disallowed: tuple = tuple(traci_mod.lane.getDisallowed(lane_id))
        except Exception:
            return True
        if vclass in disallowed:
            return False
        if len(allowed) > 0 and vclass not in allowed:
            return False
        return True

    @property
    def config_parser(self) -> ConfigParser:
        """Corridor config parser passed at construction."""
        return self._config_parser

    def step(self, sim_time: float, current_band_id: str) -> list[dict[str, Any]]:
        """
        Evaluate stochastic mid-block stops for eligible vehicles.

        Returns new stop-event dicts created during this call (also appended to the run log).
        """
        self._step_counter += 1
        if not self._enabled:
            return []
        if self._check_interval <= 0:
            return []
        if self._step_counter % self._check_interval != 0:
            return []

        new_events: list[dict[str, Any]] = []

        try:
            vehicle_ids = list(self._traci.vehicle.getIDList())
        except Exception as e:
            logger.warning("TraCI vehicle.getIDList failed: %s", e)
            return []

        band_mult = float(self._band_mult.get(current_band_id, 1.0))

        for vid in vehicle_ids:
            evt = self._try_stochastic_stop_for_vehicle(
                vid,
                sim_time,
                current_band_id,
                band_mult,
            )
            if evt is not None:
                self._stop_event_log.append(evt)
                new_events.append(evt)

        return new_events

    def observe_bus_stop_departures(self, sim_time: float) -> None:
        """
        Detect vehicles leaving an official ``busStop`` stop and reset stochastic cooldown.

        Call once per simulation step after ``simulationStep`` (alongside ``step``).
        """
        try:
            vehicle_ids = list(self._traci.vehicle.getIDList())
        except Exception as e:
            logger.debug("TraCI vehicle.getIDList (bus-stop observe): %s", e)
            return

        currently_at_bus: set[str] = set()
        for vid in vehicle_ids:
            try:
                stops = self._traci.vehicle.getStops(vid)
            except Exception:
                continue
            if not stops:
                continue
            for st in stops:
                bus_id = getattr(st, "busStop", "") or ""
                if bus_id and bool(getattr(st, "stopped", False)):
                    currently_at_bus.add(str(vid))
                    break

        for vid in self._vehicles_at_bus_stop - currently_at_bus:
            self.on_vehicle_depart_busstop(vid, sim_time)
        self._vehicles_at_bus_stop = currently_at_bus

    def _try_stochastic_stop_for_vehicle(
        self,
        vid: str,
        sim_time: float,
        current_band_id: str,
        band_mult: float,
    ) -> dict[str, Any] | None:
        """Evaluate one vehicle; return event dict if a new stop was scheduled."""
        try:
            vtype = str(self._traci.vehicle.getTypeID(vid))
        except Exception as e:
            logger.warning("TraCI vehicle.getTypeID(%r): %s", vid, e)
            return None

        if vtype in _PUV_BUS_EXCLUSION or vtype in self._excluded:
            return None
        if vtype not in self._eligible:
            return None

        retry_after = self._stop_retry_after.get(vid)
        if retry_after is not None and sim_time < retry_after:
            return None

        try:
            speed = float(self._traci.vehicle.getSpeed(vid))
        except Exception as e:
            logger.warning("TraCI vehicle.getSpeed(%r): %s", vid, e)
            return None

        try:
            stopped = bool(self._traci.vehicle.isStopped(vid))
        except Exception:
            stopped = speed < 0.01

        if stopped or speed < self._min_speed:
            return None

        try:
            road_id = str(self._traci.vehicle.getRoadID(vid))
        except Exception as e:
            logger.warning("TraCI vehicle.getRoadID(%r): %s", vid, e)
            return None

        # Short internal / junction edges: setStop is rejected (too little length to brake).
        if not road_id or road_id.startswith(":"):
            return None

        if road_id in self._edge_blacklist:
            return None

        try:
            lane_id = str(self._traci.vehicle.getLaneID(vid))
            lane_index = int(self._traci.vehicle.getLaneIndex(vid))
            lane_pos = float(self._traci.vehicle.getLanePosition(vid))
            lane_len = float(self._traci.lane.getLength(lane_id))
        except Exception as e:
            logger.warning("TraCI lane/position for %r: %s", vid, e)
            return None

        try:
            vclass = str(self._traci.vehicletype.getVehicleClass(vtype))
        except Exception:
            vclass = "passenger"

        if not self._vclass_may_use_lane(self._traci, lane_id, vclass):
            return None

        try:
            decel = float(self._traci.vehicle.getDecel(vid))
        except Exception:
            decel = 4.5
        decel = max(decel, 0.3)
        # Stop must be *ahead* of the vehicle so SUMO can decelerate (set at current pos → "too close to brake").
        brake_ahead = (speed * speed) / (2.0 * decel) + 3.0
        ahead = max(self._min_ahead_m, brake_ahead)
        stop_pos = float(lane_pos) + float(ahead)

        dist_to_end = lane_len - stop_pos
        if dist_to_end < self._min_dist_junction:
            return None

        last = self._last_stop_position.get(vid)
        if last is not None:
            last_edge, last_pos = last
            if last_edge == road_id:
                if abs(stop_pos - last_pos) < self._min_dist_between:
                    return None

        last_dep = self._last_busstop_departure.get(vid)
        if last_dep is not None and (sim_time - last_dep) < self._cooldown_bus:
            return None

        override = self._per_vtype.get(vtype)
        if isinstance(override, dict) and "probability" in override:
            base_p = float(override["probability"])
        else:
            base_p = 0.5

        adjusted_p = max(0.0, min(1.0, base_p * band_mult))

        rng = np.random.default_rng(_stable_rng_seed(vid, self._step_counter))
        if float(rng.random()) >= adjusted_p:
            return None

        dur_rng = np.random.default_rng(_stable_rng_seed(f"{vid}|dur", self._step_counter))
        duration = float(dur_rng.uniform(self._dur_lo, self._dur_hi))

        try:
            self._traci.vehicle.setStop(
                vid,
                road_id,
                stop_pos,
                lane_index,
                duration,
            )
        except Exception as e:
            logger.debug(
                "TraCI vehicle.setStop(%r, edge=%r, laneIndex=%s, pos=%s): %s",
                vid,
                road_id,
                lane_index,
                stop_pos,
                e,
            )
            self._stop_retry_after[vid] = sim_time + self._stop_retry_cooldown_s
            return None

        self._stop_retry_after.pop(vid, None)
        self._last_stop_position[vid] = (road_id, stop_pos)
        self._vehicle_midblock_stop_count[vid] = self._vehicle_midblock_stop_count.get(vid, 0) + 1

        event: dict[str, Any] = {
            "vehicle_id": vid,
            "edge": road_id,
            "pos": stop_pos,
            "duration": duration,
            "sim_time": sim_time,
            "band_id": current_band_id,
            "vtype": vtype,
        }
        logger.info("PuvStopManager stop event: %s", event)
        return event

    def get_stop_log(self) -> list[dict[str, Any]]:
        """All mid-block stop events recorded this run (for SF KPI)."""
        return list(self._stop_event_log)

    def get_vehicle_stop_count(self, vehicle_id: str) -> int:
        """Number of mid-block stops triggered for this vehicle by this manager."""
        return int(self._vehicle_midblock_stop_count.get(vehicle_id, 0))

    def on_vehicle_depart_busstop(self, vehicle_id: str, sim_time: float) -> None:
        """
        Notify that ``vehicle_id`` departed a scheduled bus stop (official stop).

        Resets the bus-stop cooldown timer for stochastic mid-block stops.
        """
        self._last_busstop_departure[str(vehicle_id)] = float(sim_time)


def _cli() -> int:
    p = argparse.ArgumentParser(
        description="PuvStopManager — print stochastic_stops.json summary (no TraCI).",
    )
    p.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to corridor_config.json (default: project config/corridor_config.json)",
    )
    args = p.parse_args()
    root = Path(__file__).resolve().parent.parent.parent
    cp = ConfigParser(config_path=args.config, project_root=root)
    try:
        sc = cp.get_stochastic_stop_config()
    except ValueError as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print("stochastic_stops.json (effective keys):")
    print(json.dumps({k: v for k, v in sc.items() if not str(k).startswith("_")}, indent=2))
    print("puv_bus exclusion enforced:", sorted(_PUV_BUS_EXCLUSION))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
