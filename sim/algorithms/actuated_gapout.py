"""Actuated gap-out TLS controller with corridor traffic, bus-stop, and TAZ scheduling."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import traci.constants as tc_const

from sim.algorithms.base_controller import BaseController, ControllerResult
from sim.algorithms.tls_constants import TLS_IDS_USE_NET_PROGRAM
from sim.builder.config_parser import ConfigParser, TrafficControl

logger = logging.getLogger(__name__)

# Aggregate E2 ids only (no per-vtype splits) per monitored area.
MONITORED_E2_BY_AREA: dict[str, list[str]] = {
    "usc_gate": [
        "e2_usc_1_a_left",
        "e2_usc_1_a_right",
        "e2_usc_1_d_left",
        "e2_usc_1_d_right",
    ],
    "cabangcalan": [
        "e2_cab_a_left",
        "e2_cab_a_right",
        "e2_cab_b_left",
        "e2_cab_b_right",
    ],
    "talamban_entry": [
        "e2_cab_c_left",
        "e2_cab_c_right",
    ],
}

# E2 induction-loop id for campus entry counting (taz_4 arrivals proxy).
CAMPUS_ENTRY_E1 = "e1_usc_1_e"

# SUMO link-state chars that grant vehicle right-of-way (see SUMO signal docs).
_VEHICLE_GREEN_CHARS = frozenset("gGsSuU")


def _e2_to_e1(det_id: str) -> str:
    if det_id.startswith("e2_"):
        return "e1_" + det_id[3:]
    return det_id


def _is_vehicle_green_char(ch: str) -> bool:
    return ch in _VEHICLE_GREEN_CHARS


def _is_green_phase_state(state: str) -> bool:
    """True for vehicle green phases; false for amber/clearance (contains y/Y)."""
    if any(c in "yY" for c in state):
        return False
    return any(_is_vehicle_green_char(c) for c in state)


@dataclass
class _ApproachGroup:
    """Two opposing approach bundles (e.g. NS vs EW) for one TLS."""

    e2_ids: list[str]
    e1_ids: list[str]


@dataclass
class _SiteRuntime:
    tls_id: str
    area_keys: list[str]
    group_a: _ApproachGroup
    group_b: _ApproachGroup
    priority_group: int | None = None
    gap_empty_since: float | None = None
    phase_enter_sim_time: float = 0.0
    prev_phase: int = -1
    last_gap_eval_time: float = -1.0
    gap_out_enabled: bool = True
    num_phases: int = 4
    green_phase_indices: frozenset[int] = field(default_factory=frozenset)
    gap_e2_by_phase: dict[int, list[str]] = field(default_factory=dict)
    gap_e1_by_phase: dict[int, list[str]] = field(default_factory=dict)


@dataclass
class _ScheduledEvent:
    sim_time: float
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)


class ActuatedGapOutController(BaseController):
    """
    Gap-out actuation on aggregate E2 + E1 detectors, plus scheduled TraCI corridor rules.

    Monitored TLS are discovered from ``detector.add.xml`` lanes for the fixed aggregate E2 sets.
    Per-vtype E2 detectors are never used for gap-out.

    Gap-out uses E2/E1 on lanes that actually have green in the current signal phase
    (not a fixed phase-index → approach-group mapping).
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
        self._max_gap = float(cfg.get("max_gap", 3.0))
        self._queue_threshold = int(cfg.get("queue_threshold", 5))
        self._min_green = float(cfg.get("min_green", 10.0))
        self._max_green = float(cfg.get("max_green", 60.0))
        self._check_interval = float(cfg.get("check_interval", 0.5))
        self._amber_duration = float(cfg.get("amber_duration", 5.0))
        self._overflow_threshold = int(cfg.get("overflow_threshold", 3))
        self._overflow_check_interval = float(cfg.get("overflow_check_interval", 30.0))

        self._extra_junction_filter = set(self.get_junction_ids())
        self._sites: dict[str, _SiteRuntime] = {}
        self._detector_lane_map: dict[str, set[str]] = {}
        self._junction_e1_lists: dict[str, list[str]] = {}
        self._junction_e2_lists: dict[str, list[str]] = {}
        self._last_interval_vehicle_sum: dict[str, int] = {}

        self._scheduled: list[_ScheduledEvent] = []
        self._lane_snapshots: dict[str, tuple[list[str], list[str]]] = {}
        self._events_cursor: int = 0

        self._school_window: tuple[int, int] = (21600, 72000)
        self._bs8_id = "bs_8"
        self._bs14_id = "bs_14"
        self._bs8_active = False
        self._last_overflow_check: float = -1.0

        self._taz_modes: dict[str, str] = {}
        self._campus_entry_count: int = 0
        self._campus_balance_logged: bool = False
        self._e1_campus_prev_interval: int | None = None

    def on_start(self) -> None:
        try:
            explicit_tls, detector_lanes, det_kind = self._parse_detector_add_xml(self._detector_add_path)
            self._detector_lane_map = detector_lanes
        except Exception as e:
            raise RuntimeError(
                f"Failed to parse detector additional file {self._detector_add_path}: {e}",
            ) from e

        root = self._config_parser.load()
        try:
            bj = root.person_demand.bottleneck_junction
            bottleneck_tls = str(bj["id"])
        except Exception as e:
            raise RuntimeError(
                "Failed to read person_demand.bottleneck_junction.id from corridor_config: "
                f"{e}",
            ) from e

        # School / bus-stop windows from config (authoritative).
        try:
            aw = root.person_demand.school_person_demand.get("active_window") or {}
            self._school_window = (int(aw["start"]), int(aw["end"]))
        except Exception as e:
            logger.warning("school_person_demand.active_window missing; using 21600–72000: %s", e)

        bs8 = root.bus_stops.get(self._bs8_id)
        if bs8 is not None and bs8.overflow_threshold is not None:
            self._overflow_threshold = int(bs8.overflow_threshold)

        area_tls: dict[str, str] = {}
        for area, e2_list in MONITORED_E2_BY_AREA.items():
            lanes: set[str] = set()
            for e2 in e2_list:
                lanes |= set(detector_lanes.get(e2, set()))
            if not lanes:
                logger.warning("No lanes in detector map for area=%s; skipping TLS resolve", area)
                continue
            tls_id = self._resolve_tls_for_lanes(lanes)
            if tls_id is None:
                logger.warning("No TLS covers all lanes for area=%s lanes=%s", area, sorted(lanes))
                continue
            area_tls[area] = tls_id

        tls_to_areas: dict[str, list[str]] = {}
        for area, tls_id in area_tls.items():
            tls_to_areas.setdefault(tls_id, []).append(area)

        monitored_tls = set(tls_to_areas.keys())
        monitored_tls |= explicit_tls & set(self._traci.trafficlight.getIDList())
        monitored_tls.add(bottleneck_tls)
        monitored_tls |= self._extra_junction_filter
        all_tls = set(self._traci.trafficlight.getIDList())
        monitored = monitored_tls & all_tls
        unknown = monitored_tls - all_tls
        if unknown:
            logger.warning(
                "Skipping TLS ids not present in the loaded network: %s",
                sorted(unknown),
            )

        self._junction_ids.clear()
        self._junction_ids.extend(sorted(monitored))
        if not self._junction_ids:
            raise RuntimeError("ActuatedGapOutController.on_start: no TLS after discovery.")

        self._junction_e1_lists = {j: [] for j in self._junction_ids}
        self._junction_e2_lists = {j: [] for j in self._junction_ids}
        for det_id, lanes in detector_lanes.items():
            kind = det_kind.get(det_id, "")
            if kind not in ("e1", "e2"):
                continue
            if det_id.startswith("e2_") and any(
                det_id.endswith(s) for s in ("_car", "_moto", "_puv", "_bike")
            ):
                continue
            for jid in self._junction_ids:
                try:
                    controlled = set(self._traci.trafficlight.getControlledLanes(jid))
                except Exception as e:
                    logger.error(
                        "REASON=TLS_LANE_QUERY_FAIL junction_id=%r err=%s",
                        jid,
                        e,
                    )
                    raise RuntimeError(
                        f"trafficlight.getControlledLanes failed for junction_id={jid!r}: {e}",
                    ) from e
                if lanes & controlled:
                    if kind == "e1":
                        self._junction_e1_lists[jid].append(det_id)
                    else:
                        self._junction_e2_lists[jid].append(det_id)

        self._sites.clear()
        for tls_id, areas in sorted(tls_to_areas.items(), key=lambda x: x[0]):
            g_a_e2: list[str] = []
            g_b_e2: list[str] = []
            for a in areas:
                e2s = MONITORED_E2_BY_AREA[a]
                half = len(e2s) // 2
                if half == 0:
                    g_a_e2.extend(e2s[:1])
                    g_b_e2.extend(e2s[1:])
                else:
                    g_a_e2.extend(e2s[:half])
                    g_b_e2.extend(e2s[half:])
            g_a = _ApproachGroup(
                e2_ids=g_a_e2,
                e1_ids=[_e2_to_e1(x) for x in g_a_e2],
            )
            g_b = _ApproachGroup(
                e2_ids=g_b_e2,
                e1_ids=[_e2_to_e1(x) for x in g_b_e2],
            )
            try:
                ph = int(self._traci.trafficlight.getPhase(tls_id))
            except Exception as e:
                raise RuntimeError(f"trafficlight.getPhase failed for {tls_id!r}: {e}") from e
            use_net = tls_id in TLS_IDS_USE_NET_PROGRAM
            self._sites[tls_id] = _SiteRuntime(
                tls_id=tls_id,
                area_keys=areas,
                group_a=g_a,
                group_b=g_b,
                prev_phase=ph,
                phase_enter_sim_time=0.0,
                gap_out_enabled=not use_net,
            )
            if not use_net:
                self._install_actuated_program(tls_id)

        try:
            t0 = float(self._traci.simulation.getTime())
        except Exception:
            t0 = 0.0
        for site in self._sites.values():
            try:
                ph = int(self._traci.trafficlight.getPhase(site.tls_id))
            except Exception as e:
                raise RuntimeError(
                    f"trafficlight.getPhase failed for {site.tls_id!r}: {e}",
                ) from e
            site.prev_phase = ph
            site.phase_enter_sim_time = t0

        for site in self._sites.values():
            if site.gap_out_enabled:
                self._build_phase_gap_detector_maps(site)

        # TLS in the adaptive list (or bottleneck) but not covered by MONITORED_E2_BY_AREA: still
        # install the 4-phase actuated program; skip detector gap-out until E2 grouping exists.
        for jid in self._junction_ids:
            if jid in self._sites:
                continue
            use_net = jid in TLS_IDS_USE_NET_PROGRAM
            if not use_net:
                try:
                    self._install_actuated_program(jid)
                except RuntimeError as e:
                    # Some TLS programs in the net may have fewer than 4 phases (e.g., 3-phase
                    # static programs). Gap-out requires the 4-phase template; skip instead of
                    # failing the whole run.
                    logger.warning("Skipping actuated template install for tls=%r: %s", jid, e)
            try:
                ph = int(self._traci.trafficlight.getPhase(jid))
            except Exception as e:
                raise RuntimeError(f"trafficlight.getPhase failed for {jid!r}: {e}") from e
            empty_a = _ApproachGroup([], [])
            empty_b = _ApproachGroup([], [])
            self._sites[jid] = _SiteRuntime(
                tls_id=jid,
                area_keys=[],
                group_a=empty_a,
                group_b=empty_b,
                prev_phase=ph,
                phase_enter_sim_time=t0,
                gap_out_enabled=False,
            )

        self._build_schedules()
        self._snapshot_traffic_control_lanes()
        self._init_taz_modes()
        self._last_interval_vehicle_sum.clear()
        self._e1_campus_prev_interval = None
        self._campus_entry_count = 0
        self._campus_balance_logged = False

        self._stats.update(
            {
                "monitored_junctions": list(self._junction_ids),
                "actuated_sites": list(self._sites.keys()),
                "max_gap": self._max_gap,
                "queue_threshold": self._queue_threshold,
                "min_green": self._min_green,
                "max_green": self._max_green,
                "check_interval": self._check_interval,
                "phase_changes": 0,
                "gap_outs": 0,
            },
        )

    def on_end(self) -> None:
        self._last_interval_vehicle_sum.clear()
        self._scheduled.clear()
        self._sites.clear()

    def step(self, sim_time: float) -> list[ControllerResult]:
        self._dispatch_scheduled(sim_time)
        if self._should_run_gap_eval(sim_time):
            self._run_gap_out_and_priority(sim_time)
        self._maybe_count_campus_entries(sim_time)
        self._maybe_bus_overflow(sim_time)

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

            site = self._sites.get(jid)
            phase_changed = site is not None and phase != site.prev_phase
            if phase_changed:
                prev = site.prev_phase
                new_phase = phase
                if jid in TLS_IDS_USE_NET_PROGRAM:
                    phase = new_phase
                    logger.info(
                        "REASON=PHASE_CHANGE sim_time=%s junction_id=%s prev_phase=%s new_phase=%s",
                        sim_time,
                        jid,
                        prev,
                        phase,
                    )
                    site.prev_phase = phase
                    site.phase_enter_sim_time = sim_time
                    site.gap_empty_since = None
                    self._stats["phase_changes"] = int(self._stats.get("phase_changes", 0)) + 1
                    try:
                        phase = int(self._traci.trafficlight.getPhase(jid))
                        phase_duration = float(self._traci.trafficlight.getPhaseDuration(jid))
                    except Exception as e:
                        raise RuntimeError(
                            f"trafficlight phase re-read failed for junction_id={jid!r}: {e}",
                        ) from e
                else:
                    # Queue-priority "skip-to-other-green" is only valid for the legacy 4-phase
                    # actuated template (0 green, 1 amber, 2 green, 3 amber). On multi-phase
                    # network programs (e.g., 7-phase at 1087778564), forcing setPhase(0/2)
                    # can skip protected turns and scramble the intended sequence.
                    if site.num_phases == 4:
                        if prev == 3 and new_phase == 0 and site.priority_group == 1:
                            try:
                                self._traci.trafficlight.setPhase(jid, 2)
                                new_phase = 2
                            except Exception as e:
                                logger.warning(
                                    "REASON=QUEUE_PRIORITY_APPLY_FAIL junction_id=%r err=%s",
                                    jid,
                                    e,
                                )
                            else:
                                logger.info(
                                    "REASON=QUEUE_PRIORITY_APPLY junction_id=%s "
                                    "skipped_NS_green served_EW_first",
                                    jid,
                                )
                                site.priority_group = None
                        elif prev == 1 and new_phase == 2 and site.priority_group == 0:
                            try:
                                self._traci.trafficlight.setPhase(jid, 0)
                                new_phase = 0
                            except Exception as e:
                                logger.warning(
                                    "REASON=QUEUE_PRIORITY_APPLY_FAIL junction_id=%r err=%s",
                                    jid,
                                    e,
                                )
                            else:
                                logger.info(
                                    "REASON=QUEUE_PRIORITY_APPLY junction_id=%s "
                                    "skipped_EW_green served_NS_first",
                                    jid,
                                )
                                site.priority_group = None
                    else:
                        # Do not attempt phase jumps on multi-phase programs.
                        site.priority_group = None
                    phase = new_phase
                    logger.info(
                        "REASON=PHASE_CHANGE sim_time=%s junction_id=%s prev_phase=%s new_phase=%s",
                        sim_time,
                        jid,
                        prev,
                        phase,
                    )
                    site.prev_phase = phase
                    site.phase_enter_sim_time = sim_time
                    site.gap_empty_since = None
                    self._stats["phase_changes"] = int(self._stats.get("phase_changes", 0)) + 1
                    try:
                        phase = int(self._traci.trafficlight.getPhase(jid))
                        phase_duration = float(self._traci.trafficlight.getPhaseDuration(jid))
                    except Exception as e:
                        raise RuntimeError(
                            f"trafficlight phase re-read failed for junction_id={jid!r}: {e}",
                        ) from e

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

    # --- gap-out core ---

    def _should_run_gap_eval(self, sim_time: float) -> bool:
        if not any(s.gap_out_enabled for s in self._sites.values()):
            return False
        # Use first gap-enabled site timer — all share check_interval cadence.
        any_site = next(s for s in self._sites.values() if s.gap_out_enabled)
        last = any_site.last_gap_eval_time
        if last < 0 or sim_time - last >= self._check_interval:
            for s in self._sites.values():
                if s.gap_out_enabled:
                    s.last_gap_eval_time = sim_time
            return True
        return False

    def _group_for_index(self, site: _SiteRuntime, idx: int) -> _ApproachGroup:
        return site.group_a if idx == 0 else site.group_b

    def _group_queue_and_presence(self, site: _SiteRuntime, gidx: int) -> tuple[float, bool]:
        g = self._group_for_index(site, gidx)
        queue = 0.0
        present = False
        for e2 in g.e2_ids:
            try:
                q = float(self._traci.lanearea.getLastStepHaltingNumber(e2))
            except Exception as e:
                logger.warning("REASON=E2_HALTING_FAIL detector=%r err=%s", e2, e)
                q = 0.0
            queue += q
            if q > 0:
                present = True
        for e1 in g.e1_ids:
            try:
                n = int(self._traci.inductionloop.getLastStepVehicleNumber(e1))
            except Exception as e:
                logger.warning("REASON=E1_COUNT_FAIL detector=%r err=%s", e1, e)
                n = 0
            if n > 0:
                present = True
        return queue, present

    def _monitor_e2_pool(self, site: _SiteRuntime) -> list[str]:
        """Aggregate E2 ids from both approach groups (MONITORED_E2_BY_AREA only)."""
        return list(dict.fromkeys(site.group_a.e2_ids + site.group_b.e2_ids))

    def _green_lanes_for_phase_state(self, tls_id: str, state: str) -> set[str]:
        """Incoming lanes with green in this phase (link index aligns with state string)."""
        try:
            links = self._traci.trafficlight.getControlledLinks(tls_id)
        except Exception as e:
            logger.warning("REASON=CONTROLLED_LINKS_FAIL tls=%r err=%s", tls_id, e)
            return set()
        green: set[str] = set()
        for i, ch in enumerate(state):
            if not _is_vehicle_green_char(ch):
                continue
            if i >= len(links):
                continue
            for triple in links[i]:
                from_lane = triple[0] if triple else ""
                if from_lane:
                    green.add(str(from_lane))
        return green

    def _build_phase_gap_detector_maps(self, site: _SiteRuntime) -> None:
        """
        Map each program phase to E2/E1 detectors on lanes that have green in that phase.

        Fixes junctions (e.g. 1087778564) where phase 0 serves 39819194#28 but the old
        phase-index → group-A mapping only watched -39819194#29.
        """
        tr = self._traci
        try:
            prog_id = tr.trafficlight.getProgram(site.tls_id)
            logics = tr.trafficlight.getAllProgramLogics(site.tls_id)
            logic = next((lg for lg in logics if lg.programID == prog_id), logics[0])
        except Exception as e:
            logger.warning("REASON=GAP_DETECTOR_MAP_FAIL tls=%r err=%s", site.tls_id, e)
            return

        e2_pool = self._monitor_e2_pool(site)
        e1_mapped = [_e2_to_e1(x) for x in e2_pool]
        junction_e1 = list(self._junction_e1_lists.get(site.tls_id, []))

        gap_e2: dict[int, list[str]] = {}
        gap_e1: dict[int, list[str]] = {}
        green_indices: set[int] = set()

        for pidx, ph in enumerate(logic.phases):
            state = ph.state
            if not _is_green_phase_state(state):
                gap_e2[pidx] = []
                gap_e1[pidx] = []
                continue

            green_indices.add(pidx)
            green_lanes = self._green_lanes_for_phase_state(site.tls_id, state)

            phase_e2 = [
                did
                for did in e2_pool
                if self._detector_lane_map.get(did, set()) & green_lanes
            ]
            phase_e1: list[str] = []
            seen: set[str] = set()
            for did in e1_mapped + junction_e1:
                if did in seen:
                    continue
                if self._detector_lane_map.get(did, set()) & green_lanes:
                    phase_e1.append(did)
                    seen.add(did)

            gap_e2[pidx] = phase_e2
            gap_e1[pidx] = phase_e1
            logger.info(
                "REASON=GAP_DETECTOR_MAP tls=%s phase=%s green_lanes=%s e2=%s e1=%s",
                site.tls_id,
                pidx,
                sorted(green_lanes),
                phase_e2,
                phase_e1,
            )

        site.num_phases = len(logic.phases)
        site.gap_e2_by_phase = gap_e2
        site.gap_e1_by_phase = gap_e1
        site.green_phase_indices = frozenset(green_indices)

    def _presence_and_queue_for_detectors(
        self,
        e2_ids: list[str],
        e1_ids: list[str],
    ) -> tuple[float, bool]:
        """Halting + occupancy on E2, point presence on E1."""
        queue = 0.0
        present = False
        for e2 in e2_ids:
            try:
                q = float(self._traci.lanearea.getLastStepHaltingNumber(e2))
                vn = int(self._traci.lanearea.getLastStepVehicleNumber(e2))
            except Exception as e:
                logger.warning("REASON=E2_READ_FAIL detector=%r err=%s", e2, e)
                q, vn = 0.0, 0
            queue += q
            if q > 0 or vn > 0:
                present = True
        for e1 in e1_ids:
            try:
                n = int(self._traci.inductionloop.getLastStepVehicleNumber(e1))
            except Exception as e:
                logger.warning("REASON=E1_COUNT_FAIL detector=%r err=%s", e1, e)
                n = 0
            if n > 0:
                present = True
        return queue, present

    def _next_phase_after_green(self, site: _SiteRuntime, phase: int) -> int:
        """Advance to the following phase (typically amber)."""
        n = max(site.num_phases, 1)
        nxt = phase + 1
        return 0 if nxt >= n else nxt

    def _run_gap_out_and_priority(self, sim_time: float) -> None:
        for site in self._sites.values():
            if not site.gap_out_enabled:
                continue
            try:
                phase = int(self._traci.trafficlight.getPhase(site.tls_id))
            except Exception as e:
                logger.warning("REASON=GAP_PHASE_READ_FAIL tls=%r err=%s", site.tls_id, e)
                continue

            q_a, _ = self._group_queue_and_presence(site, 0)
            q_b, _ = self._group_queue_and_presence(site, 1)
            if q_a >= float(self._queue_threshold):
                site.priority_group = 0
                logger.info(
                    "REASON=QUEUE_PRIORITY tls=%s group=0 queue=%s threshold=%s",
                    site.tls_id,
                    q_a,
                    self._queue_threshold,
                )
            if q_b >= float(self._queue_threshold):
                site.priority_group = 1
                logger.info(
                    "REASON=QUEUE_PRIORITY tls=%s group=1 queue=%s threshold=%s",
                    site.tls_id,
                    q_b,
                    self._queue_threshold,
                )

            if phase not in site.green_phase_indices:
                continue

            gap_e2 = site.gap_e2_by_phase.get(phase, [])
            gap_e1 = site.gap_e1_by_phase.get(phase, [])
            if not gap_e2 and not gap_e1:
                continue

            green_t = sim_time - site.phase_enter_sim_time
            if green_t < self._min_green:
                logger.debug(
                    "REASON=MIN_GREEN_HOLD tls=%s phase=%s elapsed=%.2f",
                    site.tls_id,
                    phase,
                    green_t,
                )
                site.gap_empty_since = None
                continue

            if green_t >= self._max_green:
                next_phase = self._next_phase_after_green(site, phase)
                try:
                    self._traci.trafficlight.setPhase(site.tls_id, next_phase)
                except Exception as e:
                    logger.warning("REASON=MAX_GREEN_PHASE_FAIL tls=%r err=%s", site.tls_id, e)
                    continue
                logger.info(
                    "REASON=MAX_GREEN tls=%s phase=%s elapsed=%.2f -> phase=%s",
                    site.tls_id,
                    phase,
                    green_t,
                    next_phase,
                )
                site.gap_empty_since = None
                continue

            _, present = self._presence_and_queue_for_detectors(gap_e2, gap_e1)
            if present:
                site.gap_empty_since = None
            else:
                if site.gap_empty_since is None:
                    site.gap_empty_since = sim_time
                elif sim_time - site.gap_empty_since >= self._max_gap:
                    next_phase = self._next_phase_after_green(site, phase)
                    try:
                        self._traci.trafficlight.setPhase(site.tls_id, next_phase)
                    except Exception as e:
                        logger.warning("REASON=GAP_OUT_PHASE_FAIL tls=%r err=%s", site.tls_id, e)
                        continue
                    logger.info(
                        "REASON=GAP_OUT tls=%s phase=%s empty_for=%.2f -> phase=%s",
                        site.tls_id,
                        phase,
                        sim_time - float(site.gap_empty_since),
                        next_phase,
                    )
                    site.gap_empty_since = None
                    self._stats["gap_outs"] = int(self._stats.get("gap_outs", 0)) + 1

    # --- campus entry counting ---

    def _maybe_count_campus_entries(self, sim_time: float) -> None:
        root = self._config_parser.load()
        t4 = root.taz_state_machine.get("taz_4")
        if t4 is None or not t4.campus_balance:
            return
        cb = t4.campus_balance
        if not bool(cb.get("enabled", False)):
            return
        cw = cb.get("count_entries_window") or {}
        start = int(cw.get("start", 23401))
        end = int(cw.get("end", 30600))
        if sim_time < start or sim_time > end:
            return
        try:
            cur = int(self._traci.inductionloop.getIntervalVehicleNumber(CAMPUS_ENTRY_E1))
        except Exception as e:
            logger.warning("REASON=CAMPUS_ENTRY_INTERVAL_FAIL err=%s", e)
            return
        prev = self._e1_campus_prev_interval
        self._e1_campus_prev_interval = cur
        if prev is not None:
            self._campus_entry_count += max(0, cur - prev)

    # --- bus stops ---

    def _maybe_bus_overflow(self, sim_time: float) -> None:
        if not self._bs8_active:
            return
        if self._last_overflow_check < 0:
            self._last_overflow_check = sim_time
        if sim_time - self._last_overflow_check < self._overflow_check_interval:
            return
        self._last_overflow_check = sim_time
        try:
            n = int(self._traci.busstop.getVehicleCount(self._bs8_id))
        except Exception as e:
            logger.warning("REASON=BS8_COUNT_FAIL err=%s", e)
            return
        if n < self._overflow_threshold:
            return
        try:
            if self._traci.simulation.getMinExpectedNumber() <= 0:
                return
        except Exception:
            pass
        try:
            vids = list(self._traci.busstop.getVehicleIDs(self._bs8_id))
        except Exception as e:
            logger.warning("REASON=BS8_VEHICLES_FAIL err=%s", e)
            return
        overflow = max(0, n - (self._overflow_threshold - 1))
        moved = 0
        for vid in vids[-overflow:]:
            if self._redirect_vehicle_stop_to_bs14(str(vid)):
                moved += 1
        if moved:
            logger.info(
                "REASON=BS14_OVERFLOW bs_14 overflow: bs_8 queue=%s, t=%s redirected=%s",
                n,
                sim_time,
                moved,
            )

    def _redirect_vehicle_stop_to_bs14(self, vid: str) -> bool:
        try:
            stops = self._traci.vehicle.getStops(vid)
        except Exception as e:
            logger.warning("REASON=GET_STOPS_FAIL vid=%r err=%s", vid, e)
            return False
        for i, st in enumerate(stops):
            stop_id = getattr(st, "busStop", "") or ""
            if stop_id == self._bs8_id:
                try:
                    self._traci.vehicle.replaceStop(
                        vid,
                        i,
                        self._bs14_id,
                        pos=0.0,
                        laneIndex=0,
                        duration=60.0,
                        flags=tc_const.STOP_BUS_STOP,
                    )
                except Exception as e:
                    logger.warning("REASON=REPLACE_STOP_FAIL vid=%r err=%s", vid, e)
                    return False
                return True
        return False

    def _deactivate_bs8_reroute(self) -> None:
        try:
            if self._traci.simulation.getMinExpectedNumber() <= 0:
                return
        except Exception:
            pass
        try:
            vids = list(self._traci.vehicle.getIDList())
        except Exception as e:
            logger.warning("REASON=VEH_LIST_FAIL err=%s", e)
            return
        for vid in vids:
            if self._redirect_vehicle_stop_to_bs14(str(vid)):
                try:
                    self._traci.vehicle.rerouteTraveltime(str(vid))
                except Exception as e:
                    logger.warning("REASON=REROUTE_FAIL vid=%r err=%s", vid, e)

    # --- schedules (traffic controls, TAZ, bus) ---

    def _build_schedules(self) -> None:
        ev: list[_ScheduledEvent] = []
        for name, tc in self._config_parser.get_traffic_controls().items():
            ev.append(
                _ScheduledEvent(
                    float(tc.active_start),
                    "traffic_control_on",
                    {"id": name, "tc": tc},
                ),
            )
            ev.append(
                _ScheduledEvent(
                    float(tc.active_end),
                    "traffic_control_off",
                    {"id": name, "tc": tc},
                ),
            )

        for taz_id, entry in self._config_parser.get_taz_state_machine().items():
            for tr in entry.transitions:
                at_s = tr.get("at_second")
                mode = tr.get("mode")
                if at_s is None or mode is None:
                    continue
                ev.append(
                    _ScheduledEvent(
                        float(at_s),
                        "taz_transition",
                        {"taz": taz_id, "mode": str(mode), "notes": tr.get("notes", "")},
                    ),
                )

        t4 = self._config_parser.load().taz_state_machine.get("taz_4")
        if t4 and t4.campus_balance and bool(t4.campus_balance.get("enabled", False)):
            gw = t4.campus_balance.get("generate_exits_window") or {}
            gen_at = float(gw.get("start", 57601))
            ev.append(
                _ScheduledEvent(
                    gen_at,
                    "campus_balance_log",
                    {"ratio": float(t4.campus_balance.get("exit_ratio", 0.85))},
                ),
            )

        ev.append(_ScheduledEvent(float(self._school_window[0]), "bs8_on", {}))
        ev.append(_ScheduledEvent(float(self._school_window[1]), "bs8_off", {}))

        ev.sort(key=lambda e: (e.sim_time, e.kind))
        self._scheduled = ev
        self._events_cursor = 0

    def _dispatch_scheduled(self, sim_time: float) -> None:
        while self._events_cursor < len(self._scheduled):
            ev = self._scheduled[self._events_cursor]
            if ev.sim_time > sim_time:
                break
            self._events_cursor += 1
            if ev.kind == "traffic_control_on":
                tc_id = str(ev.payload.get("id", ""))
                self._log_traffic_control_activation(tc_id, ev.sim_time, active=True)
                self._apply_traffic_control(ev.payload["tc"], active=True)
            elif ev.kind == "traffic_control_off":
                tc_id = str(ev.payload.get("id", ""))
                self._log_traffic_control_activation(tc_id, ev.sim_time, active=False)
                self._apply_traffic_control(ev.payload["tc"], active=False)
            elif ev.kind == "taz_transition":
                tid = str(ev.payload["taz"])
                mode = str(ev.payload["mode"])
                self._taz_modes[tid] = mode
                logger.info(
                    "REASON=TAZ_MODE taz=%s mode=%s notes=%r",
                    tid,
                    mode,
                    ev.payload.get("notes"),
                )
            elif ev.kind == "campus_balance_log":
                if self._campus_balance_logged:
                    continue
                ratio = float(ev.payload.get("ratio", 0.85))
                exits = int(round(self._campus_entry_count * ratio))
                logger.info(
                    "REASON=CAMPUS_BALANCE campus_balance: %s entries recorded, generating %s exits",
                    self._campus_entry_count,
                    exits,
                )
                self._stats["campus_balance_entries"] = self._campus_entry_count
                self._stats["campus_balance_exits_planned"] = exits
                self._campus_balance_logged = True
            elif ev.kind == "bs8_on":
                self._bs8_active = True
                logger.info("REASON=BS8_ON bs_8 activated — school hours begin")
            elif ev.kind == "bs8_off":
                self._bs8_active = False
                self._deactivate_bs8_reroute()
                logger.info("REASON=BS8_OFF bs_8 deactivated — school hours end")

    def _init_taz_modes(self) -> None:
        self._taz_modes.clear()
        for taz_id, entry in self._config_parser.get_taz_state_machine().items():
            self._taz_modes[taz_id] = str(entry.default_mode)
        transitions_at_zero = [
            e
            for e in self._scheduled
            if e.kind == "taz_transition" and e.sim_time == 0.0
        ]
        for e in transitions_at_zero:
            self._taz_modes[str(e.payload["taz"])] = str(e.payload["mode"])

    def _snapshot_traffic_control_lanes(self) -> None:
        self._lane_snapshots.clear()
        for tc in self._config_parser.get_traffic_controls().values():
            lid = self._lane_id_for_traffic_control(tc)
            if lid is None:
                continue
            try:
                allowed = list(self._traci.lane.getAllowed(lid))
                disallowed = list(self._traci.lane.getDisallowed(lid))
            except Exception as e:
                logger.warning("REASON=LANE_SNAPSHOT_FAIL lane=%r err=%s", lid, e)
                continue
            self._lane_snapshots[lid] = (allowed, disallowed)

    def _lane_id_for_traffic_control(self, tc: TrafficControl) -> str | None:
        if tc.type == "lane_access":
            if tc.edge is None or tc.lane_index is None:
                return None
            return f"{tc.edge}_{tc.lane_index}"
        if tc.type == "turn_restriction":
            raw = tc.edge_to_blocked or ""
            if "_" in raw and raw.rsplit("_", 1)[-1].isdigit():
                return raw
            return None
        return None

    def _vclasses_for_vtypes(self, vtype_ids: list[str] | None) -> list[str]:
        if not vtype_ids:
            return []
        root = self._config_parser.load()
        out: list[str] = []
        for vid in vtype_ids:
            vt = root.vehicle_types.get(vid)
            if vt is None:
                logger.warning("REASON=VTYPE_UNKNOWN id=%r", vid)
                continue
            vc = str(vt.vclass)
            if vc not in out:
                out.append(vc)
        return out

    def _log_traffic_control_activation(self, tc_id: str, t: float, *, active: bool) -> None:
        if tc_id == "usc_right_turn_only_peak2" and active:
            logger.info(
                "REASON=TC_USC_RIGHT_TURN USC right-turn restriction activated at t=%s",
                int(t),
            )
        elif tc_id == "usc_right_turn_only_peak2" and not active:
            logger.info(
                "REASON=TC_USC_RIGHT_TURN_RESTORE USC right-turn restriction ended at t=%s",
                int(t),
            )

    def _apply_traffic_control(self, tc: TrafficControl, *, active: bool) -> None:
        lid = self._lane_id_for_traffic_control(tc)
        if lid is None:
            logger.warning("REASON=TC_SKIP no_lane traffic_control=%r", tc)
            return
        snap = self._lane_snapshots.get(lid)
        if not active:
            if snap is None:
                return
            a, d = snap
            try:
                self._traci.lane.setAllowed(lid, a)
                self._traci.lane.setDisallowed(lid, d)
            except Exception as e:
                logger.warning("REASON=TC_RESTORE_FAIL lane=%r err=%s", lid, e)
                return
            logger.info("REASON=TC_END desc=%s lane=%s", tc.description, lid)
            return

        if tc.type == "turn_restriction":
            classes = self._vclasses_for_vtypes(list(tc.enforce_vtypes or []))
            try:
                # TraCI setAllowed([]) means “allow all classes” in SUMO 1.26 — use setDisallowed
                # for enforce_vtypes (mapped to SUMO vClass strings) to approximate the restriction.
                self._traci.lane.setDisallowed(lid, classes)
            except Exception as e:
                logger.warning("REASON=TC_TURN_FAIL lane=%r err=%s", lid, e)
                return
            logger.info(
                "REASON=TC_TURN_START lane=%s disallowed_vclasses=%s",
                lid,
                classes,
            )
            return

        if tc.type == "lane_access":
            classes = self._vclasses_for_vtypes(list(tc.allowed_vtypes or []))
            try:
                self._traci.lane.setAllowed(lid, classes)
            except Exception as e:
                logger.warning("REASON=TC_LANE_ACCESS_FAIL lane=%r err=%s", lid, e)
                return
            logger.info("REASON=TC_LANE_START lane=%s allowed_vclasses=%s", lid, classes)

    # --- detector / TLS helpers (from FixedTime pattern) ---

    def _parse_detector_add_xml(
        self,
        path: Path,
    ) -> tuple[set[str], dict[str, set[str]], dict[str, str]]:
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

    def _resolve_tls_for_lanes(self, lanes: set[str]) -> str | None:
        best: str | None = None
        best_score = -1
        try:
            tls_list = list(self._traci.trafficlight.getIDList())
        except Exception as e:
            logger.error("REASON=TLS_LIST_FAIL err=%s", e)
            return None
        for tls_id in tls_list:
            try:
                controlled = set(self._traci.trafficlight.getControlledLanes(tls_id))
            except Exception as e:
                logger.warning("REASON=TLS_CONTROLLED_FAIL tls=%r err=%s", tls_id, e)
                continue
            if lanes <= controlled:
                return tls_id
            score = len(lanes & controlled)
            if score > best_score:
                best_score = score
                best = tls_id
        return best

    def _install_actuated_program(self, junction_id: str) -> None:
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
        if len(old_phases) < 2:
            raise RuntimeError(
                f"junction_id={junction_id!r}: default program has {len(old_phases)} phases; "
                "need at least 2.",
            )

        min_g = int(max(1, round(self._min_green)))
        max_g = int(max(min_g, round(self._max_green)))
        amber = int(max(1, round(self._amber_duration)))
        new_phases: list[Any] = []
        for op in old_phases:
            state = op.state
            if _is_green_phase_state(state):
                dur, min_dur, max_dur = max_g, min_g, max_g
            else:
                base = int(getattr(op, "duration", 0) or 0)
                if base <= 0:
                    base = amber
                dur = min_dur = max_dur = base
            new_phases.append(
                tr.trafficlight.Phase(
                    dur,
                    state,
                    minDur=min_dur,
                    maxDur=max_dur,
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
        try:
            tr.trafficlight.setPhaseDuration(junction_id, int(max_g))
        except Exception as e:
            logger.warning("REASON=SET_PHASE_DURATION_FAIL junction=%r err=%s", junction_id, e)

    def _vehicles_per_approach(self, junction_id: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for det_id in self._junction_e1_lists.get(junction_id, []):
            try:
                out[det_id] = int(self._traci.inductionloop.getLastStepVehicleNumber(det_id))
            except Exception as e:
                raise RuntimeError(
                    f"inductionloop.getLastStepVehicleNumber failed for detector_id={det_id!r}: {e}",
                ) from e
        return out

    def _queue_lengths(self, junction_id: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for det_id in self._junction_e2_lists.get(junction_id, []):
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
        cur = 0
        for det_id in self._junction_e1_lists.get(junction_id, []):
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
    print(ActuatedGapOutController.__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
