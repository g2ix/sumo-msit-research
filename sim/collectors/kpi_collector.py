"""
Thesis Table 7 KPI collector — live TraCI (QL, TP, TCT) + post-run tripinfo (AVD, SF).

K1 AVD and K5 SF use tripinfo.xml (waitingTime, waitingCount) within the KPI window.
K2 QL, K3 TP, K4 TCT use study detectors from sumo_assets/detector.add.xml.
"""

from __future__ import annotations

import argparse
import logging
import re
import statistics
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

from sim.controllers.puv_stop_manager import PuvStopManager

logger = logging.getLogger(__name__)

_TRIPINFO_OPEN = re.compile(r"<tripinfo\s+([^>]+)/?>", re.IGNORECASE)
_ATTR_FLOAT = re.compile(r'(\w+)="([^"]*)"')


class TraCILike(Protocol):
    """Minimal TraCI surface used by KpiCollector."""

    def simulation(self) -> Any: ...
    def lanearea(self) -> Any: ...
    def inductionloop(self) -> Any: ...
    def vehicle(self) -> Any: ...


@dataclass
class KpiSnapshot:
    """One sampled interval within the KPI collection window."""

    sim_time: float
    band_id: str
    ql_per_detector: dict[str, float]
    ql_mean: float
    ql_max: float
    tp_per_detector: dict[str, int]
    tp_total_interval: int
    tct_active_count: int
    vehicle_count: int
    in_kpi_window: bool = True


@dataclass
class _E2QueueState:
    queued: bool = False
    onset_time: float | None = None


def load_detector_inventory(detector_xml: Path) -> tuple[list[str], list[str]]:
    """
    Return (e1_ids, e2_ids) from an active detector.add.xml.

    Parses only uncommented XML elements (commented per-vtype E2 blocks are ignored).
    """
    tree = ET.parse(detector_xml)
    root = tree.getroot()
    e1_ids = sorted(
        el.get("id", "")
        for el in root.findall(".//inductionLoop")
        if el.get("id")
    )
    e2_ids = sorted(
        el.get("id", "")
        for el in root.findall(".//laneAreaDetector")
        if el.get("id")
    )
    if not e1_ids or not e2_ids:
        raise ValueError(f"No active detectors found in {detector_xml}")
    return e1_ids, e2_ids


def _parse_tripinfo_attrs(blob: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in _ATTR_FLOAT.finditer(blob)}


def parse_tripinfo_kpis(
    tripinfo_path: Path,
    collection_start: float,
    collection_end: float,
) -> dict[str, float | int]:
    """K1 AVD and K5 SF from tripinfo for trips departing in [start, end)."""
    text = tripinfo_path.read_text(encoding="utf-8", errors="replace")
    waits: list[float] = []
    stops: list[float] = []
    durs: list[float] = []
    for m in _TRIPINFO_OPEN.finditer(text):
        attrs = _parse_tripinfo_attrs(m.group(1))
        try:
            depart = float(attrs.get("depart", 0))
        except (TypeError, ValueError):
            continue
        if depart < collection_start or depart >= collection_end:
            continue
        try:
            waits.append(float(attrs.get("waitingTime", 0)))
            stops.append(float(attrs.get("waitingCount", 0)))
            durs.append(float(attrs.get("duration", 0)))
        except (TypeError, ValueError):
            continue
    n = len(waits)
    if n == 0:
        return {
            "trip_count": 0,
            "avd_mean": 0.0,
            "avd_std": 0.0,
            "sf_mean": 0.0,
            "sf_std": 0.0,
            "mean_duration": 0.0,
        }
    return {
        "trip_count": n,
        "avd_mean": float(statistics.mean(waits)),
        "avd_std": float(statistics.stdev(waits)) if n > 1 else 0.0,
        "sf_mean": float(statistics.mean(stops)),
        "sf_std": float(statistics.stdev(stops)) if n > 1 else 0.0,
        "mean_duration": float(statistics.mean(durs)),
    }


class KpiCollector:
    """Collect corridor KPIs with warmup exclusion and thesis-aligned tripinfo metrics."""

    def __init__(
        self,
        traci_module: TraCILike,
        collection_start: float,
        collection_end: float,
        detector_xml: Path,
        *,
        sample_interval_sec: float = 60.0,
        puv_stop_manager: PuvStopManager | None = None,
    ) -> None:
        self._traci = traci_module
        self._collection_start = float(collection_start)
        self._collection_end = float(collection_end)
        self._sample_interval = float(sample_interval_sec)
        self._puv_stop_manager = puv_stop_manager

        e1_ids, e2_ids = load_detector_inventory(detector_xml)
        self._e1_ids = e1_ids
        self._e2_ids = e2_ids

        self._snapshots: list[KpiSnapshot] = []
        self._warmup_snapshots: list[KpiSnapshot] = []
        self._e2_state: dict[str, _E2QueueState] = {d: _E2QueueState() for d in e2_ids}
        self._tct_events: list[dict[str, float | str]] = []
        self._last_sample_sec: int = -1

        self._tripinfo_kpis: dict[str, float | int] = {
            "trip_count": 0,
            "avd_mean": 0.0,
            "avd_std": 0.0,
            "sf_mean": 0.0,
            "sf_std": 0.0,
            "mean_duration": 0.0,
        }
        self._puv_midblock_stops: int = 0

    @property
    def e1_ids(self) -> list[str]:
        return list(self._e1_ids)

    @property
    def e2_ids(self) -> list[str]:
        return list(self._e2_ids)

    def maybe_collect(self, sim_time: float, band_id: str) -> None:
        """Sample KPIs at most once per sample_interval within the collection window."""
        t = float(sim_time)
        sec = int(t)
        if sec <= 0 or sec % int(self._sample_interval) != 0:
            return
        if sec == self._last_sample_sec:
            return
        self._last_sample_sec = sec

        snapshot = self._sample(t, band_id)
        if t < self._collection_start:
            self._warmup_snapshots.append(snapshot)
            return
        if t > self._collection_end:
            return
        self._snapshots.append(snapshot)

    def _sample(self, sim_time: float, band_id: str) -> KpiSnapshot:
        ql_per: dict[str, float] = {}
        for det_id in self._e2_ids:
            try:
                ql = float(self._traci.lanearea.getLastStepHaltingNumber(det_id))
            except Exception as e:
                logger.warning("lanearea.getLastStepHaltingNumber(%s): %s", det_id, e)
                ql = 0.0
            ql_per[det_id] = ql
            self._update_tct(det_id, ql, sim_time)

        ql_vals = list(ql_per.values())
        ql_mean = float(statistics.mean(ql_vals)) if ql_vals else 0.0
        ql_max = float(max(ql_vals)) if ql_vals else 0.0

        tp_per: dict[str, int] = {}
        tp_total = 0
        for det_id in self._e1_ids:
            try:
                n = int(self._traci.inductionloop.getLastStepVehicleNumber(det_id))
            except Exception as e:
                logger.warning("inductionloop.getLastStepVehicleNumber(%s): %s", det_id, e)
                n = 0
            tp_per[det_id] = n
            tp_total += n

        tct_active = sum(1 for st in self._e2_state.values() if st.queued)
        vehicle_count = self._running_vehicle_count()

        in_window = self._collection_start <= sim_time <= self._collection_end
        return KpiSnapshot(
            sim_time=sim_time,
            band_id=band_id,
            ql_per_detector=ql_per,
            ql_mean=ql_mean,
            ql_max=ql_max,
            tp_per_detector=tp_per,
            tp_total_interval=tp_total,
            tct_active_count=tct_active,
            vehicle_count=vehicle_count,
            in_kpi_window=in_window,
        )

    def _running_vehicle_count(self) -> int:
        try:
            if int(self._traci.simulation.getMinExpectedNumber()) <= 0:
                return 0
            return len(self._traci.vehicle.getIDList())
        except Exception as e:
            logger.warning("vehicle count query failed: %s", e)
            return 0

    def _update_tct(self, det_id: str, ql: float, sim_time: float) -> None:
        if sim_time < self._collection_start or sim_time > self._collection_end:
            return
        st = self._e2_state[det_id]
        if not st.queued and ql > 0:
            st.queued = True
            st.onset_time = sim_time
        elif st.queued and ql <= 0 and st.onset_time is not None:
            duration = sim_time - st.onset_time
            self._tct_events.append(
                {
                    "detector_id": det_id,
                    "onset_time": st.onset_time,
                    "clear_time": sim_time,
                    "duration_s": duration,
                },
            )
            st.queued = False
            st.onset_time = None

    def finalize_from_tripinfo(self, tripinfo_path: Path) -> None:
        """Parse tripinfo for K1 AVD and K5 SF (thesis Table 7)."""
        if not tripinfo_path.is_file():
            logger.warning("tripinfo missing for KPI finalize: %s", tripinfo_path)
            return
        self._tripinfo_kpis = parse_tripinfo_kpis(
            tripinfo_path,
            self._collection_start,
            self._collection_end,
        )
        if self._puv_stop_manager is not None:
            self._puv_midblock_stops = len(self._puv_stop_manager.get_stop_log())

    def to_dataframe(self) -> pd.DataFrame:
        """Per-interval KPI samples (warmup excluded)."""
        if not self._snapshots:
            return pd.DataFrame(
                columns=[
                    "sim_time",
                    "band_id",
                    "ql_mean",
                    "ql_max",
                    "tp_total_interval",
                    "tct_active_count",
                    "vehicle_count",
                ],
            )
        rows = [
            {
                "sim_time": s.sim_time,
                "band_id": s.band_id,
                "ql_mean": s.ql_mean,
                "ql_max": s.ql_max,
                "tp_total_interval": s.tp_total_interval,
                "tct_active_count": s.tct_active_count,
                "vehicle_count": s.vehicle_count,
            }
            for s in self._snapshots
        ]
        df = pd.DataFrame(rows)
        return df.set_index("sim_time")

    def get_kpi_summary(self) -> dict[str, float | int]:
        """Run-level KPI summary for OutputWriter / master_results.csv."""
        ql_means = [s.ql_mean for s in self._snapshots]
        ql_maxs = [s.ql_max for s in self._snapshots]
        tp_intervals = [s.tp_total_interval for s in self._snapshots]
        veh_counts = [s.vehicle_count for s in self._snapshots]

        tct_durations = [float(e["duration_s"]) for e in self._tct_events]

        def _mean_std(vals: list[float]) -> tuple[float, float]:
            if not vals:
                return 0.0, 0.0
            return float(statistics.mean(vals)), (
                float(statistics.stdev(vals)) if len(vals) > 1 else 0.0
            )

        ql_mean, ql_std = _mean_std(ql_means)
        ql_max_mean, _ = _mean_std(ql_maxs)
        tp_mean_interval, _ = _mean_std([float(v) for v in tp_intervals])
        veh_mean, _ = _mean_std([float(v) for v in veh_counts])

        return {
            "avd_mean": float(self._tripinfo_kpis.get("avd_mean", 0.0)),
            "avd_std": float(self._tripinfo_kpis.get("avd_std", 0.0)),
            "ql_mean": ql_mean,
            "ql_std": ql_std,
            "ql_max_mean": ql_max_mean,
            "tp_mean_per_interval": tp_mean_interval,
            "tp_total": int(sum(tp_intervals)),
            "tct_mean": float(statistics.mean(tct_durations)) if tct_durations else 0.0,
            "tct_event_count": len(tct_durations),
            "sf_mean": float(self._tripinfo_kpis.get("sf_mean", 0.0)),
            "sf_std": float(self._tripinfo_kpis.get("sf_std", 0.0)),
            "trip_count": int(self._tripinfo_kpis.get("trip_count", 0)),
            "mean_duration": float(self._tripinfo_kpis.get("mean_duration", 0.0)),
            "vehicle_count_mean": veh_mean,
            "puv_midblock_stops": self._puv_midblock_stops,
            "kpi_sample_count": len(self._snapshots),
        }

    def get_warmup_summary(self) -> dict[str, Any]:
        return {
            "warmup_sample_count": len(self._warmup_snapshots),
            "collection_start": self._collection_start,
            "collection_end": self._collection_end,
        }

    def get_tct_events(self) -> list[dict[str, float | str]]:
        return list(self._tct_events)


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test tripinfo KPI parsing.")
    parser.add_argument("--tripinfo", type=Path, required=True)
    parser.add_argument("--kpi-begin", type=float, required=True)
    parser.add_argument("--kpi-end", type=float, required=True)
    args = parser.parse_args(argv)
    result = parse_tripinfo_kpis(args.tripinfo, args.kpi_begin, args.kpi_end)
    print(result)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(_cli())
