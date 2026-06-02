"""TraCI person (pedestrian) trace collector for investigating layer-4 demand during runs."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import traci.constants as tc_const

logger = logging.getLogger(__name__)

# Walking-area edges that frequently jam in this network (from SUMO logs / corridor notes).
_DEFAULT_JAM_EDGE_MARKERS: tuple[str, ...] = (
    "cluster_1111307407_323632095",
    "cluster_1081513963_1081513964",
    "11779840321",
)


def person_trace_enabled() -> bool:
    """True unless ``PERSON_TRACE=0|false|no``."""
    raw = (os.environ.get("PERSON_TRACE") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def person_trace_interval_sec() -> float:
    raw = (os.environ.get("PERSON_TRACE_INTERVAL_SEC") or "60").strip()
    try:
        v = float(raw)
    except ValueError:
        logger.warning("Ignoring invalid PERSON_TRACE_INTERVAL_SEC=%r; using 60.", raw)
        return 60.0
    return max(1.0, v)


def person_trace_jam_speed_mps() -> float:
    raw = (os.environ.get("PERSON_TRACE_JAM_SPEED_MPS") or "0.05").strip()
    try:
        v = float(raw)
    except ValueError:
        return 0.05
    return max(0.0, v)


@dataclass
class PersonTraceCollector:
    """
    Sample person counts/stages during a TraCI run and write JSONL + summary artifacts.

    Files (under ``output_dir``):
    - ``person_trace.jsonl`` — one sample per interval
    - ``person_trace_summary.json`` — run totals and peak concurrent counts
    """

    traci: Any
    output_dir: Path
    sample_interval_sec: float = 60.0
    jam_speed_mps: float = 0.05
    jam_edge_markers: tuple[str, ...] = _DEFAULT_JAM_EDGE_MARKERS
    person_id_prefix: str = "dp_person_"

    _last_sample_sec: int = field(default=-1, init=False)
    _samples: list[dict[str, Any]] = field(default_factory=list, init=False)
    _person_prev_stage: dict[str, int] = field(default_factory=dict, init=False)
    _cumulative: dict[str, int] = field(
        default_factory=lambda: {
            "persons_departed": 0,
            "persons_arrived": 0,
            "persons_boarded": 0,
            "persons_alighted": 0,
        },
        init=False,
    )
    _peak: dict[str, int] = field(
        default_factory=lambda: {
            "persons_running": 0,
            "persons_jammed": 0,
            "persons_on_bottleneck_walk_edges": 0,
        },
        init=False,
    )

    def __post_init__(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._jsonl_path = self.output_dir / "person_trace.jsonl"
        self._jsonl_path.write_text("", encoding="utf-8")

    def observe_step(self, sim_time: float) -> None:
        """Call once per simulation step after ``simulationStep()``."""
        self._update_depart_arrive(sim_time)
        self._update_stage_transitions(sim_time)

        sec = int(sim_time)
        interval = int(self.sample_interval_sec)
        if interval <= 0 or sec <= 0 or sec % interval != 0 or sec == self._last_sample_sec:
            return
        self._last_sample_sec = sec
        sample = self._sample(sim_time)
        self._samples.append(sample)
        with self._jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(sample, separators=(",", ":")) + "\n")

    def current_running_counts(self) -> dict[str, int]:
        """Lightweight snapshot for progress logging."""
        try:
            n_persons = len(self.traci.person.getIDList())
        except Exception:
            n_persons = 0
        try:
            n_vehicles = len(self.traci.vehicle.getIDList())
        except Exception:
            n_vehicles = 0
        return {"persons_running": n_persons, "vehicles_running": n_vehicles}

    def finalize(
        self,
        *,
        planned_persons: int | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "planned_persons_route": planned_persons,
            "cumulative": dict(self._cumulative),
            "peak_concurrent": dict(self._peak),
            "sample_interval_sec": self.sample_interval_sec,
            "sample_count": len(self._samples),
            "jam_speed_mps": self.jam_speed_mps,
            "jam_edge_markers": list(self.jam_edge_markers),
        }
        if self._samples:
            summary["first_sample_t"] = self._samples[0].get("t")
            summary["last_sample_t"] = self._samples[-1].get("t")
            summary["last_sample"] = self._samples[-1]
        if meta:
            summary["run"] = meta

        out_path = self.output_dir / "person_trace_summary.json"
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        summary["person_trace_jsonl"] = str(self._jsonl_path)
        summary["person_trace_summary"] = str(out_path)
        return summary

    def _is_person_id(self, actor_id: str) -> bool:
        return actor_id.startswith(self.person_id_prefix)

    def _update_depart_arrive(self, sim_time: float) -> None:
        try:
            for actor_id in self.traci.simulation.getDepartedIDList():
                if self._is_person_id(str(actor_id)):
                    self._cumulative["persons_departed"] += 1
            for actor_id in self.traci.simulation.getArrivedIDList():
                if self._is_person_id(str(actor_id)):
                    self._cumulative["persons_arrived"] += 1
        except Exception as e:
            logger.debug("person trace depart/arrive at t=%.1f: %s", sim_time, e)

    def _update_stage_transitions(self, sim_time: float) -> None:
        try:
            person_ids = self.traci.person.getIDList()
        except Exception:
            return
        for person_id in person_ids:
            pid = str(person_id)
            try:
                stage = self.traci.person.getStage(person_id)
                cur_type = int(stage.type)
            except Exception:
                continue
            prev_t = self._person_prev_stage.get(pid)
            if prev_t is not None and prev_t != cur_type:
                if cur_type == tc_const.STAGE_DRIVING:
                    self._cumulative["persons_boarded"] += 1
                    logger.info(
                        "REASON=PERSON_BOARDING person=%s t=%.1f stage=%s",
                        pid,
                        sim_time,
                        cur_type,
                    )
                elif prev_t == tc_const.STAGE_DRIVING:
                    self._cumulative["persons_alighted"] += 1
                    logger.info(
                        "REASON=PERSON_ALIGHTING person=%s t=%.1f stage=%s",
                        pid,
                        sim_time,
                        cur_type,
                    )
            self._person_prev_stage[pid] = cur_type

    def _sample(self, sim_time: float) -> dict[str, Any]:
        by_stage: dict[str, int] = {
            "waiting_for_depart": 0,
            "waiting": 0,
            "walking": 0,
            "driving": 0,
            "access": 0,
            "other": 0,
        }
        jammed = 0
        on_bottleneck = 0

        try:
            person_ids = self.traci.person.getIDList()
        except Exception:
            person_ids = []

        for person_id in person_ids:
            try:
                stage = self.traci.person.getStage(person_id)
                st = int(stage.type)
            except Exception:
                by_stage["other"] += 1
                continue

            if st == tc_const.STAGE_WAITING_FOR_DEPART:
                by_stage["waiting_for_depart"] += 1
            elif st == tc_const.STAGE_WAITING:
                by_stage["waiting"] += 1
            elif st == tc_const.STAGE_WALKING:
                by_stage["walking"] += 1
            elif st == tc_const.STAGE_DRIVING:
                by_stage["driving"] += 1
            elif st == tc_const.STAGE_ACCESS:
                by_stage["access"] += 1
            else:
                by_stage["other"] += 1

            if st == tc_const.STAGE_WALKING:
                try:
                    speed = float(self.traci.person.getSpeed(person_id))
                    road = str(self.traci.person.getRoadID(person_id))
                except Exception:
                    speed = -1.0
                    road = ""
                if 0.0 <= speed < self.jam_speed_mps:
                    jammed += 1
                if road and any(m in road for m in self.jam_edge_markers):
                    on_bottleneck += 1

        n_persons = len(person_ids)
        try:
            n_vehicles = len(self.traci.vehicle.getIDList())
        except Exception:
            n_vehicles = 0
        try:
            min_expected = int(self.traci.simulation.getMinExpectedNumber())
        except Exception:
            min_expected = -1

        self._peak["persons_running"] = max(self._peak["persons_running"], n_persons)
        self._peak["persons_jammed"] = max(self._peak["persons_jammed"], jammed)
        self._peak["persons_on_bottleneck_walk_edges"] = max(
            self._peak["persons_on_bottleneck_walk_edges"],
            on_bottleneck,
        )

        return {
            "t": round(sim_time, 1),
            "persons_running": n_persons,
            "vehicles_running": n_vehicles,
            "min_expected": min_expected,
            "by_stage": by_stage,
            "persons_jammed": jammed,
            "persons_on_bottleneck_walk_edges": on_bottleneck,
            "cumulative": dict(self._cumulative),
        }
