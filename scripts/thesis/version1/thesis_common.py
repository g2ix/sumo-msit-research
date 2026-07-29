"""Shared helpers for thesis statistics pipeline (version 1). Read-only on run data."""

from __future__ import annotations

import csv
import json
import math
import re
import statistics
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_RUNS_ROOT = PROJECT_ROOT / "data" / "generated"
DEFAULT_OUT_ROOT = PROJECT_ROOT / "data" / "thesis_stats" / "version1"
SCENARIOS_DIR = PROJECT_ROOT / "config" / "scenarios"
DETECTOR_ADD = PROJECT_ROOT / "sumo_assets" / "detector.add.xml"

CORE_SCENARIOS: tuple[str, ...] = (
    "base_offpeak_1",
    "base_offpeak_2",
    "base_normal_1",
    "base_normal_2",
    "base_normal_3",
    "base_peak_1",
    "base_peak_2",
)

SENSITIVITY_SCENARIOS: tuple[str, ...] = (
    "base_normal_1_puv_scaled2x",
    "base_normal_1_puv_scaled4x",
    "base_normal_1_puv_scaled8x",
)

ALL_THESIS_SCENARIOS: tuple[str, ...] = CORE_SCENARIOS + SENSITIVITY_SCENARIOS

ALGORITHMS: tuple[str, ...] = ("fixed", "actuated", "ppo")
JUNCTION_KEYS: tuple[str, ...] = ("cab", "usc1", "usc2", "usc3")

KPI_COLUMNS: tuple[str, ...] = (
    "k1_avd",
    "k2_ql_mean",
    "k3_tp_per_hour",
    "k4_tct_mean",
    "k5_sf_mean",
)

KPI_LABELS: dict[str, str] = {
    "k1_avd": "K1 Average Vehicle Delay (s)",
    "k2_ql_mean": "K2 Queue Length (veh)",
    "k3_tp_per_hour": "K3 Throughput (veh/hr)",
    "k4_tct_mean": "K4 Traffic Clearance Time (s)",
    "k5_sf_mean": "K5 Stop Frequency (stops/trip)",
}

# Lower is better except throughput.
KPI_HIGHER_IS_BETTER: dict[str, bool] = {
    "k1_avd": False,
    "k2_ql_mean": False,
    "k3_tp_per_hour": True,
    "k4_tct_mean": False,
    "k5_sf_mean": False,
}

_JUNCTION_TAG = r"(?:cab|usc1|usc2|usc3)"
_PPO_MODEL_TAG = r"seed\d+(?:_\d+)?_final"
_PPO_EVAL_RE = re.compile(
    rf"^(?P<scenario>.+)_(?P<junction>{_JUNCTION_TAG})_(?P<model_tag>{_PPO_MODEL_TAG})_ppo_(?P<seed>\d+)_(?P<ts>\d+)$",
)
_JUNCTION_ALGO_RE = re.compile(
    rf"^(?P<scenario>.+)_(?P<junction>{_JUNCTION_TAG})_(?P<algo>fixed|actuated|ppo)_(?P<seed>\d+)_(?P<ts>\d+)$",
)
_LEGACY_ALGO_RE = re.compile(
    r"^(?P<scenario>.+)_(?P<algo>fixed|actuated|ppo)_(?P<seed>\d+)_(?P<ts>\d+)$",
)
_TRAINING_RUN_RE = re.compile(r"^ppo_(?:cab|usc1|usc2|usc3)_")


@dataclass(frozen=True)
class ParsedRun:
    run_id: str
    run_dir: Path
    scenario_id: str
    algorithm: str
    demand_seed: int
    junction_key: str
    model_tag: str
    timestamp_ms: int
    parse_style: str
    has_tripinfo: bool
    has_detectors: bool
    has_run_meta: bool
    is_complete: bool
    exclude_reason: str = ""


@dataclass
class ValidationReport:
    phase: str
    checks: list[dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, passed: bool, detail: str) -> None:
        self.checks.append({"name": name, "passed": passed, "detail": detail})

    @property
    def ok(self) -> bool:
        return all(c["passed"] for c in self.checks)

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"Phase validation: {self.phase}", f"Overall: {'PASS' if self.ok else 'FAIL'}", ""]
        for c in self.checks:
            status = "PASS" if c["passed"] else "FAIL"
            lines.append(f"[{status}] {c['name']}: {c['detail']}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("\n".join(lines))


def load_scenario_ids() -> list[str]:
    ids = sorted(p.stem for p in SCENARIOS_DIR.glob("*.json"))
    return ids


def load_scenario_dict(scenario_id: str) -> dict[str, Any]:
    path = SCENARIOS_DIR / f"{scenario_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Scenario not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def parse_seed_range(spec: str) -> list[int]:
    """Parse ``42-71``, ``56,57,58``, or mixed ``1-10,31-40,56-60`` into ints."""
    spec = spec.strip()
    if not spec:
        return []
    seeds: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            seeds.extend(range(int(a.strip()), int(b.strip()) + 1))
        else:
            seeds.append(int(part))
    # Preserve order, drop duplicates
    seen: set[int] = set()
    out: list[int] = []
    for s in seeds:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def match_scenario_prefix(run_id: str, scenario_ids: Iterable[str]) -> str | None:
    for sid in sorted(scenario_ids, key=len, reverse=True):
        if run_id == sid or run_id.startswith(sid + "_"):
            return sid
    return None


def parse_run_id(run_id: str, run_dir: Path, scenario_ids: list[str]) -> ParsedRun | None:
    """Parse a run folder name into thesis metadata. Returns None for non-sim folders."""
    if _TRAINING_RUN_RE.match(run_id):
        return None

    meta: dict[str, Any] = {}
    meta_path = run_dir / "run_meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}

    scenario_from_meta = str(meta.get("staging_scenario_id") or meta.get("scenario_id") or "")
    junction_from_meta = str(meta.get("junction_key") or "")

    m = _PPO_EVAL_RE.match(run_id)
    if m:
        scenario_id = scenario_from_meta or m.group("scenario")
        return _finalize_parsed(
            run_id,
            run_dir,
            scenario_id=scenario_id,
            algorithm="ppo",
            demand_seed=int(m.group("seed")),
            junction_key=m.group("junction"),
            model_tag=m.group("model_tag"),
            timestamp_ms=int(m.group("ts")),
            parse_style="ppo_eval",
        )

    m = _JUNCTION_ALGO_RE.match(run_id)
    if m:
        scenario_id = scenario_from_meta or m.group("scenario")
        return _finalize_parsed(
            run_id,
            run_dir,
            scenario_id=scenario_id,
            algorithm=m.group("algo"),
            demand_seed=int(m.group("seed")),
            junction_key=m.group("junction"),
            model_tag="",
            timestamp_ms=int(m.group("ts")),
            parse_style="junction_tagged",
        )

    m = _LEGACY_ALGO_RE.match(run_id)
    if m:
        scenario_id = scenario_from_meta or m.group("scenario")
        return _finalize_parsed(
            run_id,
            run_dir,
            scenario_id=scenario_id,
            algorithm=m.group("algo"),
            demand_seed=int(m.group("seed")),
            junction_key=junction_from_meta or "legacy",
            model_tag="",
            timestamp_ms=int(m.group("ts")),
            parse_style="legacy",
        )

    # Fallback: longest scenario prefix + run_meta
    prefix = match_scenario_prefix(run_id, scenario_ids)
    if prefix and meta:
        algo = str(meta.get("algorithm", "")).lower()
        if algo in ALGORITHMS:
            return _finalize_parsed(
                run_id,
                run_dir,
                scenario_id=prefix,
                algorithm=algo,
                demand_seed=int(meta.get("seed", -1)),
                junction_key=junction_from_meta or "unknown",
                model_tag=str(meta.get("model_tag", "")),
                timestamp_ms=0,
                parse_style="run_meta",
            )
    return None


def _finalize_parsed(
    run_id: str,
    run_dir: Path,
    *,
    scenario_id: str,
    algorithm: str,
    demand_seed: int,
    junction_key: str,
    model_tag: str,
    timestamp_ms: int,
    parse_style: str,
) -> ParsedRun:
    has_tripinfo = (run_dir / "tripinfo.xml").is_file()
    has_detectors = (run_dir / "detectors").is_dir() and any((run_dir / "detectors").glob("e*.xml"))
    has_run_meta = (run_dir / "run_meta.json").is_file()
    is_complete = has_tripinfo and has_detectors
    exclude = ""
    if not has_tripinfo:
        exclude = "missing_tripinfo"
    elif not has_detectors:
        exclude = "missing_detectors"
    return ParsedRun(
        run_id=run_id,
        run_dir=run_dir,
        scenario_id=scenario_id,
        algorithm=algorithm,
        demand_seed=demand_seed,
        junction_key=junction_key,
        model_tag=model_tag,
        timestamp_ms=timestamp_ms,
        parse_style=parse_style,
        has_tripinfo=has_tripinfo,
        has_detectors=has_detectors,
        has_run_meta=has_run_meta,
        is_complete=is_complete,
        exclude_reason=exclude,
    )


def discover_runs(
    runs_root: Path,
    *,
    scenarios: Iterable[str] | None = None,
    algorithms: Iterable[str] | None = None,
    seeds: Iterable[int] | None = None,
    ppo_junction: str | None = None,
    ppo_model_tag: str | None = None,
    include_incomplete: bool = False,
) -> list[ParsedRun]:
    scenario_ids = load_scenario_ids()
    scenario_set = set(scenarios) if scenarios else None
    algo_set = set(algorithms) if algorithms else None
    seed_set = set(seeds) if seeds else None
    ppo_junction_l = ppo_junction.strip().lower() if ppo_junction else None
    model_tag_filter = ppo_model_tag.strip() if ppo_model_tag else None

    by_key: dict[tuple[str, str, int, str], ParsedRun] = {}
    if not runs_root.is_dir():
        return []

    for child in sorted(runs_root.iterdir()):
        if not child.is_dir():
            continue
        parsed = parse_run_id(child.name, child, scenario_ids)
        if parsed is None:
            continue
        if scenario_set and parsed.scenario_id not in scenario_set:
            continue
        if algo_set and parsed.algorithm not in algo_set:
            continue
        if seed_set and parsed.demand_seed not in seed_set:
            continue
        if parsed.algorithm == "ppo":
            if ppo_junction_l and parsed.junction_key != ppo_junction_l:
                continue
            if model_tag_filter and parsed.model_tag != model_tag_filter:
                continue
        if not include_incomplete and not parsed.is_complete:
            continue

        dedupe_key = (parsed.scenario_id, parsed.algorithm, parsed.demand_seed, parsed.junction_key)
        existing = by_key.get(dedupe_key)
        if existing is None or parsed.timestamp_ms >= existing.timestamp_ms:
            by_key[dedupe_key] = parsed

    return sorted(by_key.values(), key=lambda r: (r.scenario_id, r.algorithm, r.demand_seed))


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def mean_ci_95(values: list[float]) -> tuple[float, float, float, float, int]:
    """Return mean, std, ci_low, ci_high, n."""
    n = len(values)
    if n == 0:
        return (math.nan, math.nan, math.nan, math.nan, 0)
    if n == 1:
        return (values[0], 0.0, values[0], values[0], 1)
    mean = statistics.fmean(values)
    std = statistics.stdev(values)
    try:
        from scipy import stats as scipy_stats

        sem = std / math.sqrt(n)
        t_crit = float(scipy_stats.t.ppf(0.975, n - 1))
        half = t_crit * sem
        return (mean, std, mean - half, mean + half, n)
    except ImportError:
        sem = std / math.sqrt(n)
        half = 1.96 * sem
        return (mean, std, mean - half, mean + half, n)


def _local_tag(el: ET.Element) -> str:
    t = el.tag
    return t.rsplit("}", 1)[-1] if "}" in t else t


def _f_attr(x: str | None) -> float:
    if x is None or x == "":
        return math.nan
    try:
        return float(x)
    except ValueError:
        return math.nan


def _i_attr(x: str | None) -> int:
    if x is None or x == "":
        return 0
    try:
        return int(float(x))
    except ValueError:
        return 0


def extract_offline_detector_kpis(
    run_dir: Path,
    *,
    kpi_begin: float,
    kpi_end: float,
    detector_add: Path = DETECTOR_ADD,
    sample_interval_sec: float = 60.0,
) -> dict[str, float | int]:
    """
    Reconstruct K2/K3/K4 from ``detectors/*.xml`` (offline, read-only).

    Uses ``maxJamLengthInVehicles`` on E2 as queue proxy and ``nVehEntered`` on E1 for
    throughput. Sampling interval matches ``KpiCollector`` (default 60 s).
    """
    from sim.collectors.kpi_collector import load_detector_inventory

    e1_ids, e2_ids = load_detector_inventory(detector_add)
    det_dir = run_dir / "detectors"
    if not det_dir.is_dir():
        return {
            "k2_ql_mean": math.nan,
            "k3_tp_per_hour": math.nan,
            "k4_tct_mean": math.nan,
            "tp_total": 0,
            "tct_event_count": 0,
            "kpi_sample_count": 0,
        }

    e2_intervals: dict[str, list[tuple[float, float, float]]] = {}
    for det_id in e2_ids:
        path = det_dir / f"{det_id}.xml"
        if not path.is_file():
            continue
        rows: list[tuple[float, float, float]] = []
        for _ev, el in ET.iterparse(path, events=("end",)):
            if _local_tag(el) != "interval":
                continue
            begin = _f_attr(el.get("begin"))
            end = _f_attr(el.get("end"))
            if math.isnan(begin) or begin >= kpi_end or end <= kpi_begin:
                el.clear()
                continue
            jam = _f_attr(el.get("maxJamLengthInVehicles"))
            if math.isnan(jam):
                jam = 0.0
            rows.append((begin, end, jam))
            el.clear()
        e2_intervals[det_id] = rows

    def queue_at(det_id: str, t: float) -> float:
        for begin, end, jam in e2_intervals.get(det_id, []):
            if begin <= t < end:
                return jam
        return 0.0

    ql_samples: list[float] = []
    tct_events: list[float] = []
    e2_state: dict[str, tuple[bool, float | None]] = {d: (False, None) for d in e2_ids}

    t = kpi_begin
    while t <= kpi_end:
        sec = int(t)
        if sec > 0 and sec % int(sample_interval_sec) == 0:
            ql_vals = [queue_at(d, t) for d in e2_ids]
            ql_mean = statistics.fmean(ql_vals) if ql_vals else 0.0
            ql_samples.append(ql_mean)
            for det_id, ql in zip(e2_ids, ql_vals, strict=True):
                queued, onset = e2_state[det_id]
                if not queued and ql > 0:
                    e2_state[det_id] = (True, t)
                elif queued and ql <= 0 and onset is not None:
                    tct_events.append(t - onset)
                    e2_state[det_id] = (False, None)
        t += sample_interval_sec

    tp_entered = 0
    for det_id in e1_ids:
        path = det_dir / f"{det_id}.xml"
        if not path.is_file():
            continue
        for _ev, el in ET.iterparse(path, events=("end",)):
            if _local_tag(el) != "interval":
                continue
            begin = _f_attr(el.get("begin"))
            if math.isnan(begin) or begin < kpi_begin or begin >= kpi_end:
                el.clear()
                continue
            tp_entered += _i_attr(el.get("nVehEntered"))
            el.clear()

    window_hours = max((kpi_end - kpi_begin) / 3600.0, 1e-9)
    return {
        "k2_ql_mean": float(statistics.fmean(ql_samples)) if ql_samples else 0.0,
        "k3_tp_per_hour": float(tp_entered / window_hours),
        "k4_tct_mean": float(statistics.fmean(tct_events)) if tct_events else 0.0,
        "tp_total": int(tp_entered),
        "tct_event_count": len(tct_events),
        "kpi_sample_count": len(ql_samples),
    }


# ---------------------------------------------------------------------------
# GEH / MAPE calibration helpers (V1 / V2)
# ---------------------------------------------------------------------------

DEFAULT_JICA_FLOWS = PROJECT_ROOT / "data" / "validation" / "jica_hourly_flows.csv"
GEH_GOOD = 5.0
GEH_INVESTIGATE = 10.0
MAPE_EXCELLENT = 10.0
MAPE_ACCEPTABLE = 20.0


def geh_statistic(simulated_vehph: float, observed_vehph: float) -> float:
    """
    Geoffrey E. Havers statistic.

    GEH = sqrt( 2 * (M - C)^2 / (M + C) ) with M=simulated, C=observed (veh/hr).
    Returns 0.0 when both flows are zero.
    """
    m = float(simulated_vehph)
    c = float(observed_vehph)
    denom = m + c
    if denom <= 0.0:
        return 0.0
    return math.sqrt(2.0 * (m - c) ** 2 / denom)


def mape_percent(simulated_values: list[float], observed_values: list[float]) -> float:
    """
    Mean Absolute Percentage Error (%) over bins with observed > 0.

    MAPE = (1/n) * Σ |A - F| / |A| * 100  with A=observed, F=simulated.
    Returns nan if no valid bins.
    """
    pcts: list[float] = []
    for sim, obs in zip(simulated_values, observed_values, strict=True):
        if obs <= 0.0:
            continue
        pcts.append(abs(obs - sim) / abs(obs) * 100.0)
    if not pcts:
        return math.nan
    return float(statistics.fmean(pcts))


def geh_band_label(geh: float) -> str:
    if geh < GEH_GOOD:
        return "good"
    if geh < GEH_INVESTIGATE:
        return "investigate"
    return "unacceptable"


def extract_e1_hourly_flows(
    run_dir: Path,
    bins: list[tuple[str, int, int, float]],
    *,
    detector_ids: Iterable[str] | None = None,
) -> dict[tuple[str, int, int], float]:
    """
    Sum ``nVehEntered`` into hour bins and return veh/hr.

    ``bins`` entries are ``(detector_id, hour_start_sec, hour_end_sec, bin_hours)``.
    Only detectors present in ``bins`` (and optionally filtered by ``detector_ids``)
    are parsed.
    """
    by_det: dict[str, list[tuple[int, int, float]]] = defaultdict(list)
    for det_id, start, end, hours in bins:
        if detector_ids is not None and det_id not in detector_ids:
            continue
        by_det[det_id].append((start, end, hours))

    counts: dict[tuple[str, int, int], int] = defaultdict(int)
    det_dir = run_dir / "detectors"
    if not det_dir.is_dir():
        return {}

    for det_id, det_bins in by_det.items():
        path = det_dir / f"{det_id}.xml"
        if not path.is_file():
            continue
        # Precompute for fast membership
        bin_keys = [(s, e) for s, e, _ in det_bins]
        min_start = min(s for s, _, _ in det_bins)
        max_end = max(e for _, e, _ in det_bins)
        for _ev, el in ET.iterparse(path, events=("end",)):
            if _local_tag(el) != "interval":
                continue
            begin = _f_attr(el.get("begin"))
            if math.isnan(begin) or begin < min_start or begin >= max_end:
                el.clear()
                continue
            n = _i_attr(el.get("nVehEntered"))
            if n:
                for s, e in bin_keys:
                    if s <= begin < e:
                        counts[(det_id, s, e)] += n
                        break
            el.clear()

    out: dict[tuple[str, int, int], float] = {}
    for det_id, det_bins in by_det.items():
        for start, end, hours in det_bins:
            veh = counts.get((det_id, start, end), 0)
            out[(det_id, start, end)] = float(veh) / max(hours, 1e-9)
    return out


def load_observed_flow_bins(
    jica_csv: Path,
    *,
    scenarios: Iterable[str] | None = None,
    junctions: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Load observed veh/hr bins from ``jica_hourly_flows.csv`` (non-empty only)."""
    rows = read_csv(jica_csv)
    scenario_set = set(scenarios) if scenarios else None
    junction_set = set(junctions) if junctions else None
    out: list[dict[str, Any]] = []
    for r in rows:
        obs_raw = str(r.get("observed_flow_vehph", "")).strip()
        if not obs_raw:
            continue
        scenario_id = r["scenario_id"]
        if scenario_set is not None and scenario_id not in scenario_set:
            continue
        junction_key = r.get("junction_key", "")
        if junction_set is not None and junction_key not in junction_set:
            continue
        try:
            obs = float(obs_raw)
            start = int(r["hour_start_sec"])
            end = int(r["hour_end_sec"])
            hours = float(r.get("bin_hours") or ((end - start) / 3600.0))
        except (TypeError, ValueError, KeyError):
            continue
        out.append(
            {
                "scenario_id": scenario_id,
                "junction_key": junction_key,
                "detector_id": r["detector_id"],
                "hour_label": r.get("hour_label", ""),
                "hour_start_sec": start,
                "hour_end_sec": end,
                "bin_hours": hours,
                "observed_flow_vehph": obs,
                "data_source": r.get("data_source", ""),
            }
        )
    return out
