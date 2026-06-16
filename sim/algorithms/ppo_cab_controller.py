"""Algorithm 3: PPO reinforcement-learning control at the Cab (Talamban bottleneck) TLS."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from sim.algorithms.actuated_gapout import _is_green_phase_state
from sim.algorithms.ppo_cab_constants import (
    CAB_E1_DETECTOR_ORDER,
    CAB_E2_DETECTOR_ORDER,
    CAB_OBS_DIM,
    DEFAULT_REWARD_SCALE,
)
from sim.builder.config_parser import ConfigParser


def resolve_cab_tls_and_detectors(config_parser: ConfigParser) -> tuple[str, list[str]]:
    """Return Cab TLS id and ordered ``e2_cab_*`` detector ids from corridor config."""
    for tls_id, group in config_parser.get_detector_groups().items():
        e2_ids = list(group.gap_out.group_a_e2) + list(group.gap_out.group_b_e2)
        if all(det_id in e2_ids for det_id in CAB_E2_DETECTOR_ORDER):
            return tls_id, list(CAB_E2_DETECTOR_ORDER)
    raise ValueError(
        "Cab TLS with e2_cab_* detectors not found in corridor_config signal_control.detector_groups.",
    )


def _green_phase_indices(traci_mod: Any, tls_id: str) -> frozenset[int]:
    """Detect green phase indices from the active TLS program."""
    tr = traci_mod
    try:
        prog_id = tr.trafficlight.getProgram(tls_id)
        logics = tr.trafficlight.getAllProgramLogics(tls_id)
    except Exception as e:
        raise RuntimeError(
            f"Failed to read phases for junction_id={tls_id!r}: {e}",
        ) from e
    current = next((lg for lg in logics if lg.programID == prog_id), logics[0])
    greens: set[int] = set()
    for idx, phase in enumerate(current.phases):
        if _is_green_phase_state(phase.state):
            greens.add(idx)
    if not greens:
        raise RuntimeError(f"junction_id={tls_id!r}: no green phases detected in TLS program.")
    return frozenset(greens)


class CabPpoController:
    """
    TraCI controller for one Cab TLS: continuous green target in ``[min_green, max_green]`` s.

    Other junctions keep static net timing; this class only mutates the Cab program.

    Phase 0 reward: per-step ``-Δwaiting - 0.5·Δqueue`` scaled by ``reward_scale``.
    """

    def __init__(
        self,
        traci_conn: Any,
        tls_id: str,
        detector_ids: list[str],
        *,
        sumo_begin: float,
        sumo_end: float,
        kpi_collection_begin: float,
        min_green: float = 10.0,
        max_green: float = 60.0,
        max_queue: float = 20.0,
        max_count: float = 30.0,
        step_length: float = 0.5,
        decision_interval_sec: float = 2.5,
        reward_scale: float = DEFAULT_REWARD_SCALE,
    ) -> None:
        self._traci = traci_conn
        self._tls_id = str(tls_id)
        self._detector_ids = list(detector_ids)
        self._sumo_begin = float(sumo_begin)
        self._sumo_end = float(sumo_end)
        self._kpi_collection_begin = float(kpi_collection_begin)
        self._min_green = float(min_green)
        self._max_green = float(max_green)
        self._max_queue = float(max_queue)
        self._max_count = float(max_count)
        self._step_length = float(step_length)
        self._decision_interval_sec = float(decision_interval_sec)
        self._reward_scale = float(reward_scale) if reward_scale > 0 else DEFAULT_REWARD_SCALE
        self._micro_steps_per_decision = max(
            1,
            int(round(self._decision_interval_sec / self._step_length)),
        )

        self._n_phases = 0
        self._green_indices: frozenset[int] = frozenset()
        self._last_phase_index = -1
        self._green_phase_start: float = 0.0
        self._installed = False
        self._prev_waiting_sum: float = 0.0
        self._prev_mean_queue: float = 0.0
        self._reward_state_initialized = False

    @property
    def tls_id(self) -> str:
        return self._tls_id

    @property
    def detector_ids(self) -> list[str]:
        return list(self._detector_ids)

    @property
    def micro_steps_per_decision(self) -> int:
        return self._micro_steps_per_decision

    @property
    def installed(self) -> bool:
        return self._installed

    @property
    def kpi_collection_begin(self) -> float:
        return self._kpi_collection_begin

    def install_program(self) -> None:
        """Replace Cab TLS program so greens are RL-held and yellows stay short."""
        tr = self._traci
        tls_id = self._tls_id
        min_green = self._min_green
        max_green = self._max_green

        try:
            prog_id = tr.trafficlight.getProgram(tls_id)
            logics = tr.trafficlight.getAllProgramLogics(tls_id)
        except Exception as e:
            raise RuntimeError(
                f"Failed to read traffic light programs for junction_id={tls_id!r}: {e}",
            ) from e

        current = next((lg for lg in logics if lg.programID == prog_id), logics[0])
        old_phases = list(current.phases)
        if len(old_phases) < 2:
            raise RuntimeError(
                f"junction_id={tls_id!r}: default program has {len(old_phases)} phases; need at least 2.",
            )

        min_g = int(max(1, round(min_green)))
        max_g = int(max(min_g, round(max_green)))
        new_phases: list[Any] = []
        for op in old_phases:
            state = op.state
            if _is_green_phase_state(state):
                dur, min_dur, max_dur = max_g, min_g, max_g
            else:
                base = int(getattr(op, "duration", 0) or 0)
                if base <= 0:
                    base = 3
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
            tr.trafficlight.setProgramLogic(tls_id, new_logic)
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.setProgramLogic failed for junction_id={tls_id!r}: {e}",
            ) from e

        self._green_indices = _green_phase_indices(tr, tls_id)
        try:
            prog_id = tr.trafficlight.getProgram(tls_id)
            logics = tr.trafficlight.getAllProgramLogics(tls_id)
            current = next((lg for lg in logics if lg.programID == prog_id), logics[0])
            self._n_phases = len(current.phases)
        except Exception as e:
            raise RuntimeError(
                f"Failed to read phase count for junction_id={tls_id!r}: {e}",
            ) from e

        sim_time = float(tr.simulation.getTime())
        phase = int(tr.trafficlight.getPhase(tls_id))
        self._last_phase_index = phase
        self._green_phase_start = sim_time if phase in self._green_indices else 0.0
        self._installed = True
        self.reset_reward_state()

    def reset_reward_state(self) -> None:
        """Snapshot waiting/queue levels for delta reward on the next step."""
        self._prev_waiting_sum = self.waiting_time_sum()
        self._prev_mean_queue = self.mean_queue()
        self._reward_state_initialized = True

    def sync_phase_tracking(self) -> None:
        """Refresh phase tracking from current TraCI state (call after each ``simulationStep``)."""
        self._update_phase_tracking(float(self._traci.simulation.getTime()))

    def _current_phase(self) -> int:
        try:
            return int(self._traci.trafficlight.getPhase(self._tls_id))
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.getPhase failed for junction_id={self._tls_id!r}: {e}",
            ) from e

    def _update_phase_tracking(self, sim_time: float) -> None:
        phase = self._current_phase()
        if phase != self._last_phase_index:
            if phase in self._green_indices:
                self._green_phase_start = sim_time
            self._last_phase_index = phase

    def _elapsed_green(self, sim_time: float) -> float:
        phase = self._current_phase()
        if phase not in self._green_indices:
            return 0.0
        return max(0.0, sim_time - self._green_phase_start)

    def _read_detector_halting(self, det_id: str) -> float:
        try:
            return float(self._traci.lanearea.getLastStepHaltingNumber(det_id))
        except Exception as e:
            raise RuntimeError(
                f"lanearea.getLastStepHaltingNumber failed for detector_id={det_id!r}: {e}",
            ) from e

    def _read_detector_count(self, det_id: str) -> float:
        try:
            return float(self._traci.lanearea.getLastStepVehicleNumber(det_id))
        except Exception as e:
            raise RuntimeError(
                f"lanearea.getLastStepVehicleNumber failed for detector_id={det_id!r}: {e}",
            ) from e

    def _normalize_obs_component(self, value: float, scale: float) -> float:
        if scale <= 0:
            return 0.0
        return float(np.clip(value / scale, 0.0, 1.0))

    def _normalized_sim_time(self, sim_time: float) -> float:
        span = max(self._sumo_end - self._sumo_begin, 1.0)
        return float(np.clip((sim_time - self._sumo_begin) / span, 0.0, 1.0))

    def get_observation(self) -> np.ndarray:
        sim_time = float(self._traci.simulation.getTime())
        phase = self._current_phase()
        elapsed = self._elapsed_green(sim_time)
        n_phases = max(1, self._n_phases if self._installed else max(phase + 1, 6))

        parts: list[float] = []
        for det_id in self._detector_ids:
            parts.append(self._normalize_obs_component(self._read_detector_halting(det_id), self._max_queue))
        for det_id in self._detector_ids:
            parts.append(self._normalize_obs_component(self._read_detector_count(det_id), self._max_count))
        parts.append(self._normalize_obs_component(float(phase), float(n_phases)))
        parts.append(self._normalize_obs_component(elapsed, self._max_green))
        parts.append(self._normalized_sim_time(sim_time))

        obs = np.asarray(parts, dtype=np.float32)
        if obs.shape != (CAB_OBS_DIM,):
            raise RuntimeError(f"Observation shape mismatch: expected ({CAB_OBS_DIM},), got {obs.shape}")
        return obs

    def mean_e1_occupancy_pct(self) -> float:
        """Mean E1 loop occupancy (%) across ``e1_cab_*`` detectors."""
        occs: list[float] = []
        for det_id in CAB_E1_DETECTOR_ORDER:
            try:
                occs.append(float(self._traci.inductionloop.getLastStepOccupancy(det_id)) * 100.0)
            except Exception as e:
                raise RuntimeError(
                    f"inductionloop.getLastStepOccupancy failed for detector_id={det_id!r}: {e}",
                ) from e
        return float(sum(occs) / len(occs))

    def maybe_force_switch(self) -> bool:
        """Force phase switch when max green exceeded; return True if switched."""
        sim_time = float(self._traci.simulation.getTime())
        phase = self._current_phase()
        if phase not in self._green_indices:
            return False
        elapsed = self._elapsed_green(sim_time)
        if elapsed < self._max_green:
            return False
        return self._switch_phase()

    def _switch_phase(self) -> bool:
        phase = self._current_phase()
        next_phase = (phase + 1) % max(1, self._n_phases)
        try:
            self._traci.trafficlight.setPhase(self._tls_id, next_phase)
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.setPhase failed for junction_id={self._tls_id!r}, "
                f"phase_index={next_phase}: {e}",
            ) from e
        sim_time = float(self._traci.simulation.getTime())
        self._update_phase_tracking(sim_time)
        return True

    def apply_green_action(self, action: np.ndarray) -> dict[str, Any]:
        """Apply continuous green target; no-op on yellow phases."""
        raw_target = float(np.asarray(action, dtype=np.float32).reshape(-1)[0])
        target = float(np.clip(raw_target, self._min_green, self._max_green))
        sim_time = float(self._traci.simulation.getTime())
        phase = self._current_phase()
        elapsed = self._elapsed_green(sim_time)

        info: dict[str, Any] = {
            "raw_action_sec": raw_target,
            "target_green_sec": target,
            "action_clamped": raw_target != target,
            "phase_index": phase,
            "elapsed_green_sec": elapsed,
            "action_applied": False,
            "switched": False,
            "switch_forced": False,
            "on_yellow": phase not in self._green_indices,
        }

        if phase not in self._green_indices:
            return info

        force = elapsed >= self._max_green
        should_switch = force or (elapsed >= target and elapsed >= self._min_green)
        if should_switch:
            info["action_applied"] = True
            info["switched"] = self._switch_phase()
            info["switch_forced"] = force
            return info

        remaining = max(target - elapsed, self._step_length)
        try:
            self._traci.trafficlight.setPhaseDuration(self._tls_id, int(math.ceil(remaining)))
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.setPhaseDuration failed for junction_id={self._tls_id!r}: {e}",
            ) from e
        info["action_applied"] = True
        info["phase_duration_set_sec"] = float(remaining)
        return info

    def waiting_time_sum(self) -> float:
        try:
            lanes = self._traci.trafficlight.getControlledLanes(self._tls_id)
        except Exception as e:
            raise RuntimeError(
                f"trafficlight.getControlledLanes failed for junction_id={self._tls_id!r}: {e}",
            ) from e
        total = 0.0
        for lane_id in lanes:
            try:
                total += float(self._traci.lane.getWaitingTime(lane_id))
            except Exception as e:
                raise RuntimeError(
                    f"lane.getWaitingTime failed for lane_id={lane_id!r}: {e}",
                ) from e
        return total

    def mean_queue(self) -> float:
        queues = [self._read_detector_halting(det_id) for det_id in self._detector_ids]
        return float(sum(queues) / len(queues))

    def compute_reward(self) -> float:
        """Per-step reward from increments in waiting time and mean queue (Phase 0)."""
        if not self._reward_state_initialized:
            self.reset_reward_state()
            return 0.0

        wait = self.waiting_time_sum()
        queue = self.mean_queue()
        delta_wait = wait - self._prev_waiting_sum
        delta_queue = queue - self._prev_mean_queue
        self._prev_waiting_sum = wait
        self._prev_mean_queue = queue

        raw = -(delta_wait + 0.5 * delta_queue)
        return float(raw / self._reward_scale)
