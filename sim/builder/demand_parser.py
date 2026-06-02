"""Parse demand JSON and emit SUMO traffic layers (flows, TAZ trips, bicycles, persons)."""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

import numpy as np

from sim.builder.config_parser import (
    ORDERED_BAND_IDS,
    ConfigParser,
    PrivateCorridorRoute,
)
from sim.builder.route_builder import dedupe_consecutive_edges

# scenario_id (short) -> demand JSON stem (without .json)
SCENARIO_ID_MAP: dict[str, str] = {
    "base_offpeak_1": "01_base_offpeak_1",
    "base_normal_1": "02_base_normal_1",
    "base_peak_1": "03_base_peak_1",
    "base_normal_2": "04_base_normal_2",
    "base_normal_3": "05_base_normal_3",
    "base_peak_2": "06_base_peak_2",
    "base_offpeak_2": "07_base_offpeak_2",
    "scenario_combined": "08_scenario_combined",
}

_BAND_SCENARIO_MAP: dict[str, str] = {
    "offpeak_1": "base_offpeak_1",
    "normal_1": "base_normal_1",
    "peak_1": "base_peak_1",
    "normal_2": "base_normal_2",
    "normal_3": "base_normal_3",
    "peak_2": "base_peak_2",
    "offpeak_2": "base_offpeak_2",
}

LandUseTag = Literal["residential", "work", "school"]


def _import_sumolib() -> Any:
    sumo_home = os.environ.get("SUMO_HOME", "").strip()
    if not sumo_home:
        raise ValueError("SUMO_HOME must be set to resolve private corridor shortest paths.")
    tools = Path(sumo_home).expanduser() / "tools"
    if not tools.is_dir():
        raise ValueError(f"SUMO tools directory not found: {tools}")
    path_str = str(tools)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
    import sumolib  # type: ignore[import-untyped]

    return sumolib


def _sanitize_xml_id(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]", "_", value)


def _lane_to_edge(lane_id: str) -> str:
    """Strip lane index suffix from SUMO lane id (e.g. ``1472049211#3_1`` → ``1472049211#3``)."""
    if "_" not in lane_id:
        return lane_id
    head, tail = lane_id.rsplit("_", 1)
    if tail.isdigit():
        return head
    return lane_id


def load_scenario_json(project_root: Path, scenario_id: str) -> dict[str, Any] | None:
    """Load ``config/scenarios/{scenario_id}.json`` when present."""
    path = project_root / "config" / "scenarios" / f"{scenario_id}.json"
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Invalid scenario JSON {path}: {e}") from e
    if not isinstance(raw, dict):
        raise ValueError(f"Scenario file must be a JSON object: {path}")
    return raw


def resolve_demand_stem(project_root: Path, scenario_id: str) -> str:
    """
  Resolve demand JSON stem (filename without ``.json``).

  Order: ``demand_stem`` in scenario JSON → ``SCENARIO_ID_MAP`` → stem equals ``scenario_id``.
  """
    scen = load_scenario_json(project_root, scenario_id)
    if scen is not None:
        raw_stem = scen.get("demand_stem")
        if raw_stem is not None and str(raw_stem).strip():
            stem = str(raw_stem).strip()
            if stem.endswith(".json"):
                stem = stem[:-5]
            return stem
    if scenario_id in SCENARIO_ID_MAP:
        return SCENARIO_ID_MAP[scenario_id]
    if scenario_id in SCENARIO_ID_MAP.values():
        return scenario_id
    raise ValueError(
        f"Unknown scenario_id {scenario_id!r}. Set demand_stem in "
        f"config/scenarios/{scenario_id}.json, add to SCENARIO_ID_MAP, or use a "
        f"mapped stem like '01_base_offpeak_1'.",
    )


def _resolve_demand_stem(scenario_id: str, project_root: Path | None = None) -> str:
    root = project_root or Path(__file__).resolve().parent.parent.parent
    return resolve_demand_stem(root, scenario_id)


def load_puv_frequency_multipliers(
    project_root: Path,
    scenario_id: str,
) -> tuple[float, dict[str, float]]:
    """
    ``(global_multiplier, per_band_multipliers)`` from scenario JSON.

  Effective PUV scale for a band is ``global * per_band.get(band_id, 1.0)``.
  """
    scen = load_scenario_json(project_root, scenario_id)
    global_m = 1.0
    by_band: dict[str, float] = {}
    if scen is None:
        return global_m, by_band
    if "puv_frequency_multiplier" in scen:
        try:
            global_m = float(scen["puv_frequency_multiplier"])
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"Invalid puv_frequency_multiplier in config/scenarios/{scenario_id}.json",
            ) from e
    raw_bb = scen.get("puv_frequency_multiplier_by_band")
    if raw_bb is not None:
        if not isinstance(raw_bb, dict):
            raise ValueError(
                f"puv_frequency_multiplier_by_band must be an object in "
                f"config/scenarios/{scenario_id}.json",
            )
        for band_id, mult in raw_bb.items():
            try:
                by_band[str(band_id)] = float(mult)
            except (TypeError, ValueError) as e:
                raise ValueError(
                    f"Invalid PUV multiplier for band {band_id!r} in "
                    f"config/scenarios/{scenario_id}.json",
                ) from e
    return global_m, by_band


def puv_frequency_scale(
    global_multiplier: float,
    by_band: dict[str, float],
    band_id: str,
) -> float:
    return float(global_multiplier) * float(by_band.get(band_id, 1.0))


def scenario_has_demand_json(project_root: Path, scenario_id: str) -> bool:
    """True when demand JSON exists for this scenario (map, demand_stem, or stem id)."""
    try:
        stem = resolve_demand_stem(project_root, scenario_id)
    except ValueError:
        return False
    path = project_root / "config" / "demand" / f"{stem}.json"
    return path.is_file()


def _load_demand_json(project_root: Path, stem: str) -> dict[str, Any]:
    path = project_root / "config" / "demand" / f"{stem}.json"
    if not path.is_file():
        raise ValueError(f"Demand file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Cannot read demand JSON {path}: {e}") from e
    if not isinstance(raw, dict):
        raise ValueError(f"Expected object in {path}")
    return raw


def _load_scenario_time_window(project_root: Path, scenario_id: str) -> tuple[float, float]:
    """``(sumo_begin, sumo_end)`` from ``config/scenarios/{scenario_id}.json`` when present."""
    path = project_root / "config" / "scenarios" / f"{scenario_id}.json"
    if not path.is_file():
        return (0.0, 82800.0)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return (0.0, 82800.0)
    if not isinstance(data, dict):
        return (0.0, 82800.0)
    try:
        return (
            float(data.get("sumo_begin", 0)),
            float(data.get("sumo_end", 82800)),
        )
    except (TypeError, ValueError):
        return (0.0, 82800.0)


def build_corridor_private_demand_volumes(project_root: Path, scenario_id: str) -> dict[str, Any]:
    """
    Map ``config/demand/{stem}.json`` ``flows_main_corridors`` to RouteBuilder
    ``demand_volumes['corridor_private']`` for the scenario's ``time_band_id``.

    Stored values are **raw veh/h** (counts / horizon hours, or JSON ``volumes_by_band``).
    :class:`sim.builder.route_builder.RouteBuilder` applies ``demand_multiplier`` once.
    """
    cp = ConfigParser(project_root=project_root)
    corridor_private: dict[str, dict[str, dict[str, float]]] = {}

    def _ingest_flows_for_band(raw: dict[str, Any], band_id: str) -> None:
        horizon = int(raw.get("horizon_seconds", 0))
        if horizon <= 0:
            raise ValueError("demand JSON horizon_seconds must be positive")
        hours = horizon / 3600.0
        flows = raw.get("flows_main_corridors")
        if not isinstance(flows, dict):
            raise ValueError("demand JSON missing flows_main_corridors object")
        for corridor_id, vdict in flows.items():
            if not isinstance(vdict, dict):
                continue
            pr = _get_corridor_route_by_corridor_id(cp, str(corridor_id))
            priv_id = pr.id
            for vtype, raw_count in vdict.items():
                vt = str(vtype)
                try:
                    n = float(raw_count)
                except (TypeError, ValueError):
                    continue
                if n <= 0:
                    continue
                # Store raw veh/h; RouteBuilder applies scenario demand_multiplier once.
                vph = n / hours
                corridor_private.setdefault(priv_id, {}).setdefault(band_id, {})[vt] = vph

    if scenario_id == "scenario_combined":
        # Stitch combined from per-band base scenarios instead of using all-day aggregate only.
        for band_id in ORDERED_BAND_IDS:
            sid = _BAND_SCENARIO_MAP.get(band_id)
            if sid is None:
                continue
            raw_band = _load_demand_json(project_root, resolve_demand_stem(project_root, sid))
            _ingest_flows_for_band(raw_band, band_id)
    else:
        stem = resolve_demand_stem(project_root, scenario_id)
        raw = _load_demand_json(project_root, stem)
        scen = project_root / "config" / "scenarios" / f"{scenario_id}.json"
        time_band_id = "peak_1"
        if scen.is_file():
            try:
                sd = json.loads(scen.read_text(encoding="utf-8"))
                if isinstance(sd, dict) and sd.get("time_band_id"):
                    time_band_id = str(sd["time_band_id"])
            except (OSError, json.JSONDecodeError):
                pass
        _ingest_flows_for_band(raw, time_band_id)

    for pr in cp.get_corridor_routes():
        ds = pr.demand_source or {}
        if not isinstance(ds, dict) or ds.get("type") != "volumes_by_band":
            continue
        vb = ds.get("volumes_by_band")
        if not isinstance(vb, dict):
            continue
        priv_id = pr.id
        for band_id, vdict in vb.items():
            if not isinstance(vdict, dict):
                continue
            bkey = str(band_id)
            for vt, raw_vph in vdict.items():
                vts = str(vt)
                try:
                    vph = float(raw_vph)
                except (TypeError, ValueError):
                    continue
                if vph <= 0:
                    continue
                corridor_private.setdefault(priv_id, {}).setdefault(bkey, {})[vts] = vph

    return {"corridor_private": corridor_private}


def _strip_xml_declaration(s: str) -> str:
    t = s.strip()
    if t.startswith("<?xml"):
        return t.split("?>", 1)[-1].strip()
    return t


_TIMED_ROUTE_TAGS = frozenset({"flow", "vehicle", "trip", "person"})


def _local_tag(el: ET.Element) -> str:
    t = el.tag
    return t.rsplit("}", 1)[-1] if "}" in t else t


def _sort_routes_children_by_depart(root: ET.Element) -> None:
    """SUMO requires ``*.rou.xml`` children with ``depart`` / ``begin`` in non-decreasing time order."""
    children = list(root)
    fixed: list[tuple[int, ET.Element]] = []
    timed: list[tuple[int, ET.Element]] = []
    for i, ch in enumerate(children):
        if _local_tag(ch) in _TIMED_ROUTE_TAGS:
            timed.append((i, ch))
        else:
            fixed.append((i, ch))

    def time_key(el: ET.Element) -> float:
        tag = _local_tag(el)
        attr = "begin" if tag == "flow" else "depart"
        raw = el.get(attr) or "0"
        if raw == "triggered":
            return -1.0
        try:
            return float(raw)
        except ValueError:
            return 0.0

    timed.sort(key=lambda ic: (time_key(ic[1]), ic[0]))
    ordered = [el for _, el in sorted(fixed)] + [el for _, el in timed]
    for ch in children:
        root.remove(ch)
    for ch in ordered:
        root.append(ch)


def _merge_route_xml_fragments(fragments: list[str]) -> str:
    """Concatenate ``<routes>`` children from multiple XML strings into one ``<routes>`` root."""
    root = ET.Element(
        "routes",
        {
            "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "xsi:noNamespaceSchemaLocation": "http://sumo.dlr.de/xsd/routes_file.xsd",
        },
    )
    for frag in fragments:
        if not frag.strip():
            continue
        el = ET.fromstring(_strip_xml_declaration(frag))
        for child in list(el):
            root.append(child)
    _sort_routes_children_by_depart(root)
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


def _prefix_route_xml_ids(xml_str: str, prefix: str) -> str:
    """
    Prefix XML ``id`` attributes and keep intra-file ``route=...`` references consistent.
    Used when stitching per-band fragments to avoid duplicate ids.
    """
    root = ET.fromstring(_strip_xml_declaration(xml_str))
    id_map: dict[str, str] = {}
    for el in root.iter():
        old = el.get("id")
        if old:
            new = _sanitize_xml_id(f"{prefix}{old}")
            id_map[old] = new
            el.set("id", new)
    for el in root.iter():
        route_ref = el.get("route")
        if route_ref and route_ref in id_map:
            el.set("route", id_map[route_ref])
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


def _load_scenario_demand_multiplier(project_root: Path, scenario_id: str) -> float:
    """``demand_multiplier`` from ``config/scenarios/{scenario_id}.json`` when present."""
    path = project_root / "config" / "scenarios" / f"{scenario_id}.json"
    if not path.is_file():
        return 1.0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 1.0
    if not isinstance(data, dict):
        return 1.0
    try:
        return float(data.get("demand_multiplier", 1.0))
    except (TypeError, ValueError):
        return 1.0


def _taz_land_use(taz_id: str) -> LandUseTag:
    """Primary land-use tag for macro-composition filtering (from taz_state_machine labels)."""
    if taz_id in ("taz_3", "taz_4", "taz_5"):
        return "school"
    if taz_id in ("taz_7", "taz_15"):
        return "work"
    return "residential"


def _taz_entries_from_demand(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Map taz id -> entry dict (``id``, optional ``active_bands``)."""
    out: dict[str, dict[str, Any]] = {}
    tz = raw.get("taz_zones")
    if not isinstance(tz, list):
        return out
    for item in tz:
        if not isinstance(item, dict) or "id" not in item:
            continue
        tid = str(item["id"])
        out[tid] = item
    return out


def _school_taz_active(taz_id: str, taz_entries: Mapping[str, dict[str, Any]]) -> bool:
    """False when ``active_bands`` is ``[]`` (school TAZs inactive for this scenario)."""
    entry = taz_entries.get(taz_id)
    if entry is None:
        return True
    if "active_bands" not in entry:
        return True
    ab = entry.get("active_bands")
    if isinstance(ab, list) and len(ab) == 0:
        return False
    return True


def _shortest_path_edges(from_edge: str, to_edge: str, *, net_path: Path) -> list[str]:
    sumolib = _import_sumolib()
    net = sumolib.net.readNet(str(net_path))
    ef = net.getEdge(from_edge)
    et = net.getEdge(to_edge)
    path, _cost = net.getShortestPath(ef, et)
    if not path:
        raise ValueError(
            f"No shortest path from edge {from_edge!r} to {to_edge!r} in {net_path}",
        )
    return dedupe_consecutive_edges([e.getID() for e in path], None)


def _edges_for_private_corridor_route(
    pr: PrivateCorridorRoute,
    *,
    net_path: Path,
) -> list[str]:
    """Edges for supplement / bike layers: fixed list or shortest path (same as route_builder)."""
    if pr.routing == "fixed_edges":
        if not pr.edges:
            raise ValueError(f"Private route {pr.id!r} requires edges for fixed_edges routing.")
        return dedupe_consecutive_edges(list(pr.edges), None)
    if pr.routing == "edge" and pr.from_edge and pr.to_edge:
        return _shortest_path_edges(pr.from_edge, pr.to_edge, net_path=net_path)
    raise ValueError(
        f"Private route {pr.id!r}: cannot resolve edges for routing {pr.routing!r}.",
    )


def _shortest_pedestrian_path_edges(
    from_edge: str,
    to_edge: str,
    *,
    net_path: Path,
) -> list[str] | None:
    """Shortest path for ``vClass=pedestrian`` (sidewalks, crossings, walking areas).

    Vehicle-only shortest paths are often valid for cars but yield "Disconnected walk"
    in SUMO when used in ``<walk edges="..."/>`` because consecutive edges must be
    linked in the pedestrian network. Requires ``withPedestrianConnections`` when
    loading the net so junction links are available to the router.
    """
    sumolib = _import_sumolib()
    net = sumolib.net.readNet(str(net_path), withPedestrianConnections=True)
    ef = net.getEdge(from_edge)
    et = net.getEdge(to_edge)
    path, _cost = net.getShortestPath(ef, et, vClass="pedestrian")
    if not path:
        return None
    return dedupe_consecutive_edges([e.getID() for e in path], None)


def _get_corridor_route_by_corridor_id(
    cp: ConfigParser,
    corridor_id: str,
) -> PrivateCorridorRoute:
    for pr in cp.get_corridor_routes():
        ds = pr.demand_source or {}
        if isinstance(ds, dict) and ds.get("type") == "flows_main_corridors":
            if ds.get("corridor_id") == corridor_id:
                return pr
    raise ValueError(f"No corridor_main route with demand_source.corridor_id={corridor_id!r}")


def _get_taz_micro_split(cp: ConfigParser) -> tuple[float, float]:
    root = cp.load()
    pr = root.private_routes or {}
    taz_micro = pr.get("taz_micro") if isinstance(pr, dict) else None
    if not isinstance(taz_micro, dict):
        return (0.526, 0.474)
    ds = taz_micro.get("demand_source")
    if not isinstance(ds, dict):
        return (0.526, 0.474)
    vr = ds.get("vtype_split_ratio")
    if not isinstance(vr, dict):
        return (0.526, 0.474)
    try:
        p = float(vr.get("veh_passenger", 0.526))
        m = float(vr.get("veh_motorcycle", 0.474))
        s = p + m
        if s <= 0:
            return (0.526, 0.474)
        return (p / s, m / s)
    except (TypeError, ValueError):
        return (0.526, 0.474)


def _collect_puv_boarding_stop_ids(cp: ConfigParser) -> list[str]:
    """Bus stops used on active PUV routes (plus school boarding stops)."""
    ids: set[str] = set()
    for route_id in cp.get_active_puv_route_ids():
        for band_id in ORDERED_BAND_IDS:
            try:
                ids.update(cp.get_stops_for_band(route_id, band_id))
            except ValueError:
                continue
    pd_raw = cp.get_person_demand()
    pd_dict = pd_raw.model_dump() if hasattr(pd_raw, "model_dump") else {}
    school = pd_dict.get("school_person_demand")
    if isinstance(school, dict):
        for key in ("boarding_stop_school_hours", "boarding_stop_offhours"):
            sid = school.get(key)
            if sid:
                ids.add(str(sid))
    return sorted(ids)


def _bus_stop_boarding_settings(
    ped: dict[str, Any],
    cp: ConfigParser,
) -> tuple[bool, float, tuple[float, float], list[str]]:
    """
    Resolve bus-stop boarding layer-4 settings.

    Precedence: ``pedestrians`` demand JSON overrides ``person_demand.bus_stop_boarding``.
    """
    bsb = cp.get_bus_stop_boarding_config()
    enabled = bool(ped.get("boarding_enabled", bsb.get("enabled", False)))
    try:
        frac = float(ped.get("boarding_fraction", bsb.get("boarding_fraction", 1.0)))
    except (TypeError, ValueError):
        frac = 1.0
    frac = max(0.0, min(1.0, frac))

    wait = ped.get("wait_duration_seconds", bsb.get("wait_duration_seconds", [45, 180]))
    if isinstance(wait, (list, tuple)) and len(wait) >= 2:
        wait_range = (float(wait[0]), float(wait[1]))
    else:
        wait_range = (45.0, 180.0)

    override = ped.get("eligible_stop_ids", bsb.get("eligible_stop_ids"))
    if isinstance(override, list) and override:
        stop_ids = [str(x) for x in override]
    else:
        stop_ids = _collect_puv_boarding_stop_ids(cp)
    return enabled, frac, wait_range, stop_ids


def _spread_person_departs(
    n_persons: int,
    flow_begin: float,
    flow_end: float,
    rng: np.random.Generator,
    jitter_frac: float,
    *,
    min_gap_sec: float = 0.01,
) -> list[float]:
    """
    Evenly spread person depart times across ``[flow_begin, flow_end]``, strictly increasing.

    Uses one slot per person (~``window / n`` seconds apart). Collisions after jitter are
    resolved with ``min_gap_sec`` (typically 0.01 s), not large fixed steps that would push
    most actors past ``flow_end``.
    """
    n = int(n_persons)
    if n <= 0:
        return []
    lo = float(flow_begin)
    hi = float(flow_end)
    window = hi - lo
    if window <= 0:
        return [lo] * n

    slot = window / n
    jit_half = max(0.0, float(jitter_frac) * slot / 2.0)
    departs: list[float] = []
    for i in range(n):
        center = lo + (i + 0.5) * slot
        if jit_half > 0:
            center += float(rng.uniform(-jit_half, jit_half))
        departs.append(float(np.clip(center, lo, hi)))

    departs.sort()
    gap = min(max(min_gap_sec, 1e-3), window / max(n, 1))
    for i in range(1, n):
        if departs[i] <= departs[i - 1]:
            departs[i] = min(hi, departs[i - 1] + gap)

    overflow = departs[-1] - hi
    if overflow > 0 and n > 1 and departs[-1] > departs[0]:
        span = departs[-1] - departs[0]
        usable = max(window - gap, gap)
        scale = usable / span if span > 0 else 1.0
        departs = [lo + (d - departs[0]) * scale for d in departs]
        for i in range(1, n):
            if departs[i] <= departs[i - 1]:
                departs[i] = min(hi, departs[i - 1] + gap)

    return departs


def _enforce_increasing_person_departs(
    pending: list[tuple[float, list[str], str | None, float | None]],
    flow_end: float,
    *,
    min_gap_sec: float = 0.01,
) -> list[tuple[float, list[str], str | None, float | None]]:
    """Final pass: strictly increasing departs with a small gap, clamped to ``flow_end``."""
    if not pending:
        return pending
    hi = float(flow_end)
    gap = max(min_gap_sec, 1e-3)
    out: list[tuple[float, list[str], str | None, float | None]] = []
    last = -1.0
    for depart, chain, bus_stop_id, wait_s in pending:
        d = float(depart)
        if d <= last:
            d = last + gap
        if d > hi:
            d = hi
        if out and d <= last:
            d = min(hi, last + gap)
        out.append((d, chain, bus_stop_id, wait_s))
        last = d
    return out


def _stochastic_round_to_int(
    value: float,
    rng: np.random.Generator,
) -> int:
    lo = math.floor(value)
    hi = math.ceil(value)
    if hi == lo:
        return lo
    frac = value - lo
    return hi if rng.random() < frac else lo


def _stochastic_round_vector(
    values: Sequence[float],
    target_sum: float,
    rng: np.random.Generator,
) -> list[int]:
    """Round floats to ints while keeping sum close to ``target_sum``."""
    raw = [_stochastic_round_to_int(v, rng) for v in values]
    diff = int(round(target_sum)) - sum(raw)
    if diff == 0:
        return raw
    idx = list(range(len(raw)))
    rng.shuffle(idx)
    for i in range(abs(diff)):
        j = idx[i % len(idx)]
        raw[j] += 1 if diff > 0 else -1
    return raw


@dataclass
class DemandResult:
    """Four demand layers as XML fragments plus aggregate counts."""

    corridor_flows_xml: str
    taz_micro_xml: str
    bicycle_flows_xml: str
    persons_xml: str
    summary: dict[str, Any] = field(default_factory=dict)


class DemandParser:
    """
    Load ``config/demand/{mapped}.json`` and emit SUMO-compatible XML fragments.

    Parameters
    ----------
    project_root
        Project root (parent of ``config/``).
    """

    def __init__(self, project_root: Path | None = None) -> None:
        self._project_root = project_root or Path(__file__).resolve().parent.parent.parent
        self._cp = ConfigParser(project_root=self._project_root)

    def parse(
        self,
        scenario_id: str,
        run_seed: int,
        demand_multiplier: float = 1.0,
        *,
        sumo_net_path: Path | None = None,
    ) -> DemandResult:
        routing_net = (
            sumo_net_path.expanduser().resolve()
            if sumo_net_path is not None
            else (self._project_root / "sumo_assets" / "map.net.xml").resolve()
        )
        stem = resolve_demand_stem(self._project_root, scenario_id)
        raw = _load_demand_json(self._project_root, stem)
        file_m = _load_scenario_demand_multiplier(self._project_root, scenario_id)
        effective_mult = float(demand_multiplier) * file_m

        horizon = int(raw.get("horizon_seconds", 0))
        if horizon <= 0:
            raise ValueError("demand JSON horizon_seconds must be positive")

        rng = np.random.default_rng(run_seed)

        flows_block = raw.get("flows_main_corridors")
        if not isinstance(flows_block, dict):
            raise ValueError("demand JSON missing flows_main_corridors object")

        layer1_xml, layer1_counts = self._layer1_corridor_flows(
            flows_block,
            horizon,
            run_seed,
            effective_mult,
            rng,
            routing_net,
        )

        macro = raw.get("macro_composition")
        taz_entries = _taz_entries_from_demand(raw)
        layer2_xml, layer2_counts = self._layer2_taz_micro(
            macro if isinstance(macro, dict) else {},
            0.0,
            float(horizon),
            run_seed,
            taz_entries,
            rng,
        )

        drv = raw.get("derived_vehicle_rules")
        layer3_xml, layer3_counts = self._layer3_bicycles(
            drv if isinstance(drv, dict) else {},
            layer1_counts,
            layer2_counts,
            0.0,
            float(horizon),
            run_seed,
            flows_block,
            rng,
            routing_net,
        )

        ped = raw.get("pedestrians")
        layer4_xml, layer4_counts = self._layer4_persons(
            ped if isinstance(ped, dict) else {},
            0.0,
            float(horizon),
            run_seed,
            taz_entries,
            rng,
            routing_net,
        )

        summary = {
            "layer1_corridor": dict(layer1_counts),
            "layer2_taz_micro": dict(layer2_counts),
            "layer3_bicycle": dict(layer3_counts),
            "layer4_pedestrians": dict(layer4_counts),
        }

        return DemandResult(
            corridor_flows_xml=layer1_xml,
            taz_micro_xml=layer2_xml,
            bicycle_flows_xml=layer3_xml,
            persons_xml=layer4_xml,
            summary=summary,
        )

    def build_supplement_routes_xml(
        self,
        scenario_id: str,
        run_seed: int,
        *,
        include_persons: bool = False,
        demand_multiplier: float = 1.0,
        sumo_net_path: Path | None = None,
    ) -> str | None:
        """
        Emit TAZ micro and bicycle layers (and optionally pedestrians) without main-corridor duplicate.

        Scales demand JSON totals from ``horizon_seconds`` to the scenario's
        ``sumo_end - sumo_begin`` so vehicle counts match the isolated run window.

        ``include_persons`` defaults to False: ``personTrip`` edges from demand layer 4
        are not guaranteed to be connected for ``modes=public`` until intermodal routing is wired.
        """
        if not scenario_has_demand_json(self._project_root, scenario_id):
            return None
        routing_net = (
            sumo_net_path.expanduser().resolve()
            if sumo_net_path is not None
            else (self._project_root / "sumo_assets" / "map.net.xml").resolve()
        )
        file_m = _load_scenario_demand_multiplier(self._project_root, scenario_id)
        effective_mult = float(file_m) * float(demand_multiplier)
        rng = np.random.default_rng(run_seed)
        fragments: list[str] = []

        if scenario_id == "scenario_combined":
            # True full-day stitch: compose from the 7 base demand files band-by-band.
            for band_id in ORDERED_BAND_IDS:
                sid = _BAND_SCENARIO_MAP.get(band_id)
                if sid is None:
                    continue
                raw = _load_demand_json(self._project_root, resolve_demand_stem(self._project_root, sid))
                horizon = int(raw.get("horizon_seconds", 0))
                if horizon <= 0:
                    raise ValueError("demand JSON horizon_seconds must be positive")

                tb = self._cp.get_time_band(band_id)
                sumo_begin = float(tb.begin)
                sumo_end = float(tb.end)
                effective = float(sumo_end) - float(sumo_begin)
                scale = effective / float(horizon) if horizon > 0 else 1.0

                flows_block = raw.get("flows_main_corridors")
                if not isinstance(flows_block, dict):
                    raise ValueError("demand JSON missing flows_main_corridors object")

                _, l1_counts = self._layer1_corridor_flows(
                    flows_block,
                    horizon,
                    run_seed,
                    effective_mult,
                    rng,
                    routing_net,
                )
                l1_scaled = {k: int(round(v * scale)) for k, v in l1_counts.items()}

                macro = raw.get("macro_composition")
                if isinstance(macro, dict):
                    macro = copy.deepcopy(macro)
                    bt = macro.get("base_private_total")
                    if isinstance(bt, dict) and "private_total" in bt:
                        try:
                            bt["private_total"] = float(bt["private_total"]) * scale
                        except (TypeError, ValueError):
                            pass
                else:
                    macro = {}

                taz_entries = _taz_entries_from_demand(raw)
                l2_xml, l2_counts = self._layer2_taz_micro(
                    macro,
                    sumo_begin,
                    sumo_end,
                    run_seed,
                    taz_entries,
                    rng,
                )
                fragments.append(_prefix_route_xml_ids(l2_xml, f"{band_id}_"))

                drv = raw.get("derived_vehicle_rules")
                l3_xml, _l3 = self._layer3_bicycles(
                    drv if isinstance(drv, dict) else {},
                    l1_scaled,
                    l2_counts,
                    sumo_begin,
                    sumo_end,
                    run_seed,
                    flows_block,
                    rng,
                    routing_net,
                )
                fragments.append(_prefix_route_xml_ids(l3_xml, f"{band_id}_"))

                if include_persons:
                    ped = raw.get("pedestrians")
                    if isinstance(ped, dict):
                        ped = copy.deepcopy(ped)
                        try:
                            pt = int(ped.get("persons_total", 0))
                            ped["persons_total"] = int(round(pt * scale))
                        except (TypeError, ValueError):
                            pass
                    else:
                        ped = {}

                    l4_xml, _l4 = self._layer4_persons(
                        ped,
                        sumo_begin,
                        sumo_end,
                        run_seed,
                        taz_entries,
                        rng,
                        routing_net,
                    )
                    fragments.append(_prefix_route_xml_ids(l4_xml, f"{band_id}_"))

            return _merge_route_xml_fragments(fragments)

        stem = resolve_demand_stem(self._project_root, scenario_id)
        raw = _load_demand_json(self._project_root, stem)
        horizon = int(raw.get("horizon_seconds", 0))
        if horizon <= 0:
            raise ValueError("demand JSON horizon_seconds must be positive")

        sumo_begin, sumo_end = _load_scenario_time_window(self._project_root, scenario_id)
        effective = float(sumo_end) - float(sumo_begin)
        scale = effective / float(horizon) if horizon > 0 else 1.0

        flows_block = raw.get("flows_main_corridors")
        if not isinstance(flows_block, dict):
            raise ValueError("demand JSON missing flows_main_corridors object")

        _, l1_counts = self._layer1_corridor_flows(
            flows_block,
            horizon,
            run_seed,
            effective_mult,
            rng,
            routing_net,
        )
        l1_scaled = {k: int(round(v * scale)) for k, v in l1_counts.items()}

        macro = raw.get("macro_composition")
        if isinstance(macro, dict):
            macro = copy.deepcopy(macro)
            bt = macro.get("base_private_total")
            if isinstance(bt, dict) and "private_total" in bt:
                try:
                    bt["private_total"] = float(bt["private_total"]) * scale
                except (TypeError, ValueError):
                    pass
        else:
            macro = {}

        taz_entries = _taz_entries_from_demand(raw)
        l2_xml, l2_counts = self._layer2_taz_micro(
            macro,
            sumo_begin,
            sumo_end,
            run_seed,
            taz_entries,
            rng,
        )
        fragments.append(l2_xml)

        drv = raw.get("derived_vehicle_rules")
        l3_xml, _l3 = self._layer3_bicycles(
            drv if isinstance(drv, dict) else {},
            l1_scaled,
            l2_counts,
            sumo_begin,
            sumo_end,
            run_seed,
            flows_block,
            rng,
            routing_net,
        )
        fragments.append(l3_xml)

        if include_persons:
            ped = raw.get("pedestrians")
            if isinstance(ped, dict):
                ped = copy.deepcopy(ped)
                try:
                    pt = int(ped.get("persons_total", 0))
                    ped["persons_total"] = int(round(pt * scale))
                except (TypeError, ValueError):
                    pass
            else:
                ped = {}

            l4_xml, _l4 = self._layer4_persons(
                ped,
                sumo_begin,
                sumo_end,
                run_seed,
                taz_entries,
                rng,
                routing_net,
            )
            fragments.append(l4_xml)

        return _merge_route_xml_fragments(fragments)

    def get_total_vehicles_by_type(self, scenario_id: str) -> dict[str, int]:
        """Total motor-vehicle counts by vtype (layers 1–3).

        Deterministic: uses demand JSON volumes × scenario ``demand_multiplier``,
        macro O-D splits without corridor-flow jitter, and bicycle percent of motor
        total. May differ slightly from :meth:`parse` summaries where layer 1 applies
        ±10% veh/hr jitter.
        """
        stem = resolve_demand_stem(self._project_root, scenario_id)
        raw = _load_demand_json(self._project_root, stem)
        file_m = _load_scenario_demand_multiplier(self._project_root, scenario_id)
        taz_entries = _taz_entries_from_demand(raw)
        agg: dict[str, int] = {}

        flows = raw.get("flows_main_corridors")
        if isinstance(flows, dict):
            for _cid, vdict in flows.items():
                if not isinstance(vdict, dict):
                    continue
                for vt, n in vdict.items():
                    try:
                        ni = int(round(float(n) * file_m))
                    except (TypeError, ValueError):
                        continue
                    if ni <= 0:
                        continue
                    vts = str(vt)
                    agg[vts] = agg.get(vts, 0) + ni

        macro = raw.get("macro_composition")
        if isinstance(macro, dict):
            l2 = self._macro_layer2_counts_only(macro, taz_entries)
            for vt, n in l2.items():
                agg[vt] = agg.get(vt, 0) + int(n)

        drv = raw.get("derived_vehicle_rules")
        pct_b = 0.0
        if isinstance(drv, dict) and isinstance(drv.get("bicycles"), dict):
            try:
                pct_b = float(drv["bicycles"].get("percent_of_total_vehicles", 0))
            except (TypeError, ValueError):
                pct_b = 0.0
        motor = sum(n for k, n in agg.items() if k != "veh_bicycle")
        n_bike = int(round(motor * pct_b / 100.0))
        if n_bike > 0:
            agg["veh_bicycle"] = agg.get("veh_bicycle", 0) + n_bike

        return dict(sorted(agg.items()))

    def get_expected_pcu_load(self, scenario_id: str) -> float:
        """Expected passenger-car units from layers 1–3 using ``vehicle_types[*].pcu``."""
        counts = self.get_total_vehicles_by_type(scenario_id)
        root = self._cp.load()
        total = 0.0
        for vt, n in counts.items():
            if vt not in root.vehicle_types:
                continue
            total += float(n) * float(root.vehicle_types[vt].pcu)
        return total

    def _layer1_corridor_flows(
        self,
        flows_block: dict[str, Any],
        horizon: int,
        run_seed: int,
        demand_mult: float,
        rng: np.random.Generator,
        routing_net: Path,
    ) -> tuple[str, dict[str, int]]:
        root_el = ET.Element(
            "routes",
            {
                "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                "xsi:noNamespaceSchemaLocation": "http://sumo.dlr.de/xsd/routes_file.xsd",
            },
        )
        counts: dict[str, int] = {}
        hours = horizon / 3600.0

        for corridor_id, vdict in flows_block.items():
            if not isinstance(vdict, dict):
                continue
            pr = _get_corridor_route_by_corridor_id(self._cp, str(corridor_id))
            try:
                edges = _edges_for_private_corridor_route(pr, net_path=routing_net)
            except ValueError as e:
                raise ValueError(f"Corridor {corridor_id!r}: {e}") from e
            rid = _sanitize_xml_id(f"dp_route_{corridor_id}")
            ET.SubElement(root_el, "route", {"id": rid, "edges": " ".join(edges)})

            for vtype, raw_count in vdict.items():
                vt = str(vtype)
                try:
                    n_total = float(raw_count)
                except (TypeError, ValueError):
                    continue
                if n_total <= 0:
                    continue
                base_vph = (n_total / hours) * demand_mult
                jitter = float(rng.uniform(0.9, 1.1))
                vph = max(0.0, base_vph * jitter)
                fid = _sanitize_xml_id(f"dp_l1_{corridor_id}_{vt}_{run_seed}")
                ET.SubElement(
                    root_el,
                    "flow",
                    {
                        "id": fid,
                        "type": vt,
                        "route": rid,
                        "begin": "0",
                        "end": str(horizon),
                        "vehsPerHour": f"{vph:.6f}".rstrip("0").rstrip("."),
                    },
                )
                n_int = int(round(n_total * demand_mult * jitter))
                counts[vt] = counts.get(vt, 0) + n_int

        ET.indent(root_el, space="  ")
        xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
            root_el,
            encoding="unicode",
        )
        return xml_str, counts

    def _macro_layer2_counts_only(
        self,
        macro: dict[str, Any],
        taz_entries: Mapping[str, dict[str, Any]],
    ) -> dict[str, int]:
        """Deterministic passenger/motorcycle counts from macro rules (matches layer-2 allocation)."""
        od = self._macro_od_triples(macro, taz_entries)
        counts: dict[str, int] = {"veh_passenger": 0, "veh_motorcycle": 0}
        for _f, _t, npv, nmv in od:
            counts["veh_passenger"] += int(round(npv))
            counts["veh_motorcycle"] += int(round(nmv))
        return {k: v for k, v in counts.items() if v > 0}

    def _macro_od_triples(
        self,
        macro: dict[str, Any],
        taz_entries: Mapping[str, dict[str, Any]],
    ) -> list[tuple[str, str, float, float]]:
        """Return ``(from_taz, to_taz, n_passenger_float, n_motorcycle_float)`` per O-D."""
        base = macro.get("base_private_total")
        if not isinstance(base, dict):
            return []
        try:
            private_total = float(base.get("private_total", 0))
        except (TypeError, ValueError):
            return []
        if private_total <= 0:
            return []

        rules = macro.get("rules")
        if not isinstance(rules, list):
            rules = []

        p_share, m_share = _get_taz_micro_split(self._cp)
        cp = self._cp

        talamban_taz = set(cp.get_taz_ids_for_zone("talamban"))
        center_taz = set(cp.get_taz_ids_for_zone("center"))
        mandaue_taz = set(cp.get_taz_ids_for_zone("mandaue"))

        def effective_taz_set(ids: set[str]) -> set[str]:
            out: set[str] = set()
            for tid in ids:
                if tid in ("taz_3", "taz_4", "taz_5") and not _school_taz_active(tid, taz_entries):
                    continue
                out.add(tid)
            return out

        talamban_taz_e = effective_taz_set(talamban_taz)
        center_taz_e = effective_taz_set(center_taz)
        mandaue_taz_e = effective_taz_set(mandaue_taz)
        all_taz = effective_taz_set(set().union(*[talamban_taz, center_taz, mandaue_taz]))

        def taz_list_for_tag(
            pool: Sequence[str],
            tag: LandUseTag,
        ) -> list[str]:
            out: list[str] = []
            for tid in pool:
                if _taz_land_use(tid) != tag:
                    continue
                if tag == "school" and not _school_taz_active(tid, taz_entries):
                    continue
                out.append(tid)
            return out

        triples: list[tuple[str, str, float, float]] = []

        def split_pairs_uniform(
            sources: list[str],
            dests: list[str],
            total_pass: float,
            total_moto: float,
        ) -> None:
            pairs = [(s, d) for s in sources for d in dests]
            if not pairs or (total_pass <= 0 and total_moto <= 0):
                return
            n_pair = len(pairs)
            for s, d in pairs:
                triples.append((s, d, total_pass / n_pair, total_moto / n_pair))

        def apply_to_rule(
            sources: list[str],
            dest_pool: list[str],
            tw: dict[str, Any],
            rule_veh: float,
        ) -> None:
            for tag in ("residential", "work", "school"):
                try:
                    pct_t = float(tw.get(tag, 0))
                except (TypeError, ValueError):
                    pct_t = 0.0
                if pct_t <= 0:
                    continue
                sub = rule_veh * (pct_t / 100.0)
                dests = taz_list_for_tag(dest_pool, tag)  # type: ignore[arg-type]
                if not sources or not dests:
                    continue
                split_pairs_uniform(
                    sources,
                    dests,
                    sub * p_share,
                    sub * m_share,
                )

        def apply_from_rule(
            src_pool: list[str],
            dests: list[str],
            fw: dict[str, Any],
            rule_veh: float,
        ) -> None:
            for tag in ("residential", "work", "school"):
                try:
                    pct_t = float(fw.get(tag, 0))
                except (TypeError, ValueError):
                    pct_t = 0.0
                if pct_t <= 0:
                    continue
                sub = rule_veh * (pct_t / 100.0)
                sources = taz_list_for_tag(src_pool, tag)  # type: ignore[arg-type]
                if not sources or not dests:
                    continue
                split_pairs_uniform(
                    sources,
                    dests,
                    sub * p_share,
                    sub * m_share,
                )

        for rule in rules:
            if not isinstance(rule, dict):
                continue
            rid = str(rule.get("id", ""))
            try:
                pct = float(rule.get("percent_of_private_total", 0))
            except (TypeError, ValueError):
                pct = 0.0
            rule_veh = private_total * pct / 100.0
            if rule_veh <= 0:
                continue

            if rid == "talamban_to_other_taz":
                tw = rule.get("to")
                if not isinstance(tw, dict):
                    continue
                sources = list(talamban_taz_e)
                dest_pool = [t for t in all_taz if t not in talamban_taz]
                apply_to_rule(sources, dest_pool, tw, rule_veh)
            elif rid == "mandaue_to_other_taz":
                tw = rule.get("to")
                if not isinstance(tw, dict):
                    continue
                sources = list(mandaue_taz_e)
                dest_pool = [t for t in all_taz if t not in mandaue_taz]
                apply_to_rule(sources, dest_pool, tw, rule_veh)
            elif rid == "center_to_other_taz":
                tw = rule.get("to")
                if not isinstance(tw, dict):
                    continue
                sources = list(center_taz_e)
                dest_pool = [t for t in all_taz if t not in center_taz]
                apply_to_rule(sources, dest_pool, tw, rule_veh)
            elif rid in ("taz_to_talamban", "taz_to_center", "taz_to_mandaue"):
                fw = rule.get("from")
                if not isinstance(fw, dict):
                    continue
                if rid == "taz_to_talamban":
                    dests = list(talamban_taz_e)
                    src_pool = [t for t in all_taz if t not in talamban_taz]
                elif rid == "taz_to_center":
                    dests = list(center_taz_e)
                    src_pool = [t for t in all_taz if t not in center_taz]
                else:
                    dests = list(mandaue_taz_e)
                    src_pool = [t for t in all_taz if t not in mandaue_taz]
                apply_from_rule(src_pool, dests, fw, rule_veh)
            elif rid == "taz_to_taz":
                taz_list = sorted(all_taz)
                pairs: list[tuple[str, str]] = []
                for a in taz_list:
                    for b in taz_list:
                        if a != b:
                            pairs.append((a, b))
                if not pairs:
                    continue
                n_pair = len(pairs)
                rp = rule_veh * p_share
                rm = rule_veh * m_share
                for s, d in pairs:
                    triples.append((s, d, rp / n_pair, rm / n_pair))

        return triples

    def _layer2_taz_micro(
        self,
        macro: dict[str, Any],
        flow_begin: float,
        flow_end: float,
        run_seed: int,
        taz_entries: Mapping[str, dict[str, Any]],
        _rng: np.random.Generator,
    ) -> tuple[str, dict[str, int]]:
        hours = (float(flow_end) - float(flow_begin)) / 3600.0
        if hours <= 0:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
                {},
            )
        base = macro.get("base_private_total")
        if not isinstance(base, dict):
            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
                {},
            )
        try:
            private_total = float(base.get("private_total", 0))
        except (TypeError, ValueError):
            private_total = 0.0
        if private_total <= 0:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
                {},
            )

        round_meta = macro.get("rounding")
        seed_m = 42
        if isinstance(round_meta, dict) and "seed" in round_meta:
            try:
                seed_m = int(round_meta["seed"])
            except (TypeError, ValueError):
                seed_m = 42
        rng_r = np.random.default_rng(run_seed + seed_m % (2**31))

        triples = self._macro_od_triples(macro, taz_entries)

        flows_el = ET.Element(
            "routes",
            {
                "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                "xsi:noNamespaceSchemaLocation": "http://sumo.dlr.de/xsd/routes_file.xsd",
            },
        )
        counts: dict[str, int] = {}
        flow_idx = 0

        for from_taz, to_taz, npv, nmv in triples:
            int_p = _stochastic_round_vector([npv, nmv], npv + nmv, rng_r)
            n_pass_i, n_moto_i = int(int_p[0]), int(int_p[1])
            if n_pass_i < 0:
                n_pass_i = 0
            if n_moto_i < 0:
                n_moto_i = 0

            for vt, n in (("veh_passenger", float(n_pass_i)), ("veh_motorcycle", float(n_moto_i))):
                if n <= 0:
                    continue
                vph = (n / hours) if hours > 0 else 0.0
                fid = _sanitize_xml_id(f"dp_l2_{flow_idx}_{vt}_{from_taz}_{to_taz}")
                flow_idx += 1
                ET.SubElement(
                    flows_el,
                    "flow",
                    {
                        "id": fid,
                        "type": vt,
                        "fromTaz": from_taz,
                        "toTaz": to_taz,
                        "begin": str(flow_begin),
                        "end": str(flow_end),
                        "vehsPerHour": f"{vph:.6f}".rstrip("0").rstrip("."),
                    },
                )
                counts[vt] = counts.get(vt, 0) + int(n)

        ET.indent(flows_el, space="  ")
        xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
            flows_el,
            encoding="unicode",
        )
        return xml_str, counts

    def _layer3_bicycles(
        self,
        derived: dict[str, Any],
        layer1: dict[str, int],
        layer2: dict[str, int],
        flow_begin: float,
        flow_end: float,
        run_seed: int,
        flows_block: dict[str, Any],
        rng: np.random.Generator,
        routing_net: Path,
    ) -> tuple[str, dict[str, int]]:
        bike_rule = derived.get("bicycles")
        if not isinstance(bike_rule, dict):
            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
                {},
            )
        try:
            pct = float(bike_rule.get("percent_of_total_vehicles", 0))
        except (TypeError, ValueError):
            pct = 0.0

        motor_total = 0
        for d in (layer1, layer2):
            for vt, n in d.items():
                if vt == "veh_bicycle":
                    continue
                motor_total += int(n)

        n_bike = int(round(motor_total * pct / 100.0))
        if n_bike <= 0:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
                {},
            )

        corridors = [c for c in flows_block if isinstance(flows_block.get(c), dict)]
        if not corridors:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
                {},
            )

        weights = rng.random(len(corridors))
        weights = weights / weights.sum()
        alloc = rng.multinomial(n_bike, weights)

        root_el = ET.Element(
            "routes",
            {
                "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                "xsi:noNamespaceSchemaLocation": "http://sumo.dlr.de/xsd/routes_file.xsd",
            },
        )
        hours = (float(flow_end) - float(flow_begin)) / 3600.0

        for i, corridor_id in enumerate(corridors):
            ni = int(alloc[i])
            if ni <= 0:
                continue
            pr = _get_corridor_route_by_corridor_id(self._cp, str(corridor_id))
            try:
                edges = _edges_for_private_corridor_route(pr, net_path=routing_net)
            except ValueError:
                continue
            rid = _sanitize_xml_id(f"dp_bike_route_{corridor_id}")
            ET.SubElement(root_el, "route", {"id": rid, "edges": " ".join(edges)})
            vph = (ni / hours) if hours > 0 else 0.0
            fid = _sanitize_xml_id(f"dp_l3_bike_{corridor_id}_{run_seed}")
            ET.SubElement(
                root_el,
                "flow",
                {
                    "id": fid,
                    "type": "veh_bicycle",
                    "route": rid,
                    "begin": str(flow_begin),
                    "end": str(flow_end),
                    "vehsPerHour": f"{vph:.6f}".rstrip("0").rstrip("."),
                },
            )

        ET.indent(root_el, space="  ")
        xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
            root_el,
            encoding="unicode",
        )
        return xml_str, {"veh_bicycle": n_bike}

    def _layer4_persons(
        self,
        ped: dict[str, Any],
        flow_begin: float,
        flow_end: float,
        run_seed: int,
        taz_entries: Mapping[str, dict[str, Any]],
        rng: np.random.Generator,
        routing_net: Path,
    ) -> tuple[str, dict[str, int]]:
        try:
            n_persons = int(ped.get("persons_total", 0))
        except (TypeError, ValueError):
            n_persons = 0
        if n_persons <= 0:
            return (
                '<?xml version="1.0" encoding="UTF-8"?>\n<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
                {"persons": 0},
            )

        jitter_frac = float(ped.get("depart_jitter_fraction", 0.15))
        boarding_enabled, boarding_frac, wait_range, boarding_stop_ids = _bus_stop_boarding_settings(
            ped,
            self._cp,
        )
        n_boarding = int(round(n_persons * boarding_frac)) if boarding_enabled else 0
        n_boarding = min(n_boarding, n_persons)
        n_walk = n_persons - n_boarding

        pd = self._cp.get_person_demand()
        tmap = pd.taz_to_stop_mapping
        if not isinstance(tmap, dict):
            tmap = {}
        school = pd.school_person_demand
        if not isinstance(school, dict):
            school = {}

        aw = school.get("active_window", {})
        s_start = int(aw.get("start", 21600)) if isinstance(aw, dict) else 21600
        s_end = int(aw.get("end", 72000)) if isinstance(aw, dict) else 72000

        ap = school.get("arrival_peak", {})
        dp = school.get("dismissal_peak", {})
        arr_s = int(ap.get("start", 23401)) if isinstance(ap, dict) else 23401
        arr_e = int(ap.get("end", 30600)) if isinstance(ap, dict) else 30600
        dis_s = int(dp.get("start", 57601)) if isinstance(dp, dict) else 57601
        dis_e = int(dp.get("end", 68400)) if isinstance(dp, dict) else 68400

        root_el = ET.Element(
            "routes",
            {
                "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                "xsi:noNamespaceSchemaLocation": "http://sumo.dlr.de/xsd/routes_file.xsd",
            },
        )

        school_taz = frozenset({"taz_3", "taz_4", "taz_5"})
        all_taz = [f"taz_{i}" for i in range(17)]

        def boarding_stop_for_time(t: float) -> str:
            if s_start <= t <= s_end:
                return str(school.get("boarding_stop_school_hours", "bs_8"))
            return str(school.get("boarding_stop_offhours", "bs_14"))

        def edge_for_stop(stop_id: str) -> str:
            bs = self._cp.get_bus_stop(stop_id)
            # corridor_config stores ``edge`` and ``lane`` index separately
            if getattr(bs, "edge", None):
                return str(bs.edge)
            return _lane_to_edge(str(bs.lane))

        walk_path_cache: dict[tuple[str, str], list[str] | None] = {}

        def walk_edge_chain(fe: str, te: str) -> list[str] | None:
            key = (fe, te)
            if key not in walk_path_cache:
                walk_path_cache[key] = _shortest_pedestrian_path_edges(
                    fe,
                    te,
                    net_path=routing_net,
                )
            return walk_path_cache[key]

        def resolve_walk(
            origin: str,
            dest: str,
            depart_in: float,
        ) -> tuple[float, list[str]] | None:
            """Map O/D TAZ to stop edges and return (depart, edge chain) if a walk exists."""
            depart = float(depart_in)
            origin = str(origin)
            dest = str(dest)
            school_active = _school_taz_active("taz_3", taz_entries)
            if school_active and (origin in school_taz or dest in school_taz):
                win_lo = max(float(flow_begin), float(s_start))
                win_hi = min(float(flow_end), float(s_end))
                if win_hi > win_lo:
                    if depart < win_lo or depart > win_hi:
                        depart = float(rng.uniform(win_lo, win_hi))

            if school_active and (origin in school_taz or dest in school_taz):
                if arr_s <= depart <= arr_e:
                    dest = str(school.get("alighting_destination_arrival", "taz_4"))
                elif dis_s <= depart <= dis_e:
                    al = school.get("alighting_destination_dismissal")
                    if isinstance(al, list) and al:
                        dest = str(rng.choice(al))
                    else:
                        dest = "taz_5"

            o_stop = str(tmap.get(origin, "bs_0"))
            d_stop = str(tmap.get(dest, "bs_0"))
            b_stop = boarding_stop_for_time(depart)
            if school_active and (origin in school_taz or dest in school_taz):
                if s_start <= depart <= s_end:
                    o_stop = b_stop

            from_edge = edge_for_stop(o_stop)
            to_edge = edge_for_stop(d_stop)

            if from_edge == to_edge:
                return None

            chain = walk_edge_chain(from_edge, to_edge)
            if not chain:
                return None
            return (depart, chain)

        # Random O–D often maps to the same stop edge or an unreachable pedestrian
        # component; resample and then fall back to an exhaustive search so
        # ``persons_total`` is honored whenever at least one valid walk exists.
        _max_random_od_tries = 80

        person_departs = _spread_person_departs(
            n_persons,
            float(flow_begin),
            float(flow_end),
            rng,
            jitter_frac,
        )

        pending_walk: list[tuple[float, list[str]]] = []
        pending_board: list[tuple[float, list[str], str, float]] = []

        for i in range(n_boarding):
            if not boarding_stop_ids:
                break
            depart = person_departs[i] if i < len(person_departs) else float(flow_begin)
            got_board: tuple[float, list[str], str, float] | None = None
            for _ in range(_max_random_od_tries):
                origin = str(rng.choice(all_taz))
                target_stop = str(rng.choice(boarding_stop_ids))
                o_stop = str(tmap.get(origin, "bs_0"))
                from_edge = edge_for_stop(o_stop)
                to_edge = edge_for_stop(target_stop)
                if from_edge == to_edge:
                    continue
                chain = walk_edge_chain(from_edge, to_edge)
                if not chain:
                    continue
                wait_s = float(rng.uniform(wait_range[0], wait_range[1]))
                got_board = (depart, chain, target_stop, wait_s)
                break
            if got_board is None:
                for origin in all_taz:
                    for target_stop in boarding_stop_ids:
                        o_stop = str(tmap.get(origin, "bs_0"))
                        from_edge = edge_for_stop(o_stop)
                        to_edge = edge_for_stop(target_stop)
                        if from_edge == to_edge:
                            continue
                        chain = walk_edge_chain(from_edge, to_edge)
                        if not chain:
                            continue
                        wait_s = float(rng.uniform(wait_range[0], wait_range[1]))
                        got_board = (depart, chain, target_stop, wait_s)
                        break
                    if got_board is not None:
                        break
            if got_board is not None:
                pending_board.append(got_board)
            else:
                warnings.warn(
                    f"layer4 boarding person {i + 1}/{n_boarding}: no pedestrian path to stop; skipped",
                    stacklevel=1,
                )

        for i in range(n_walk):
            idx = n_boarding + i
            depart = person_departs[idx] if idx < len(person_departs) else float(flow_end)

            got: tuple[float, list[str]] | None = None
            for _ in range(_max_random_od_tries):
                o = str(rng.choice(all_taz))
                d = str(rng.choice([t for t in all_taz if t != o]))
                got = resolve_walk(o, d, depart)
                if got is not None:
                    break

            if got is None:
                for o in all_taz:
                    for d in all_taz:
                        if o == d:
                            continue
                        got = resolve_walk(o, d, depart)
                        if got is not None:
                            break
                    if got is not None:
                        break

            if got is not None:
                pending_walk.append(got)
            else:
                warnings.warn(
                    f"layer4 walk person {i + 1}/{n_walk}: no pedestrian path; "
                    "check TAZ→stop mapping and pedestrian connectivity.",
                    stacklevel=1,
                )

        pending: list[tuple[float, list[str], str | None, float | None]] = [
            (d, chain, None, None) for d, chain in pending_walk
        ] + [
            (d, chain, stop_id, wait_s) for d, chain, stop_id, wait_s in pending_board
        ]
        pending.sort(key=lambda t: (t[0], t[1][0] if t[1] else ""))
        pending = _enforce_increasing_person_departs(pending, float(flow_end))

        n_board_emitted = 0
        for idx, (depart, chain, bus_stop_id, wait_s) in enumerate(pending):
            d_str = f"{depart:.2f}".rstrip("0").rstrip(".")
            pid = _sanitize_xml_id(f"dp_person_{idx}_{run_seed}")
            person_el = ET.SubElement(root_el, "person", {"id": pid, "depart": d_str})
            ET.SubElement(person_el, "walk", {"edges": " ".join(chain)})
            if bus_stop_id and wait_s is not None:
                ET.SubElement(
                    person_el,
                    "stop",
                    {
                        "busStop": bus_stop_id,
                        "duration": f"{wait_s:.2f}".rstrip("0").rstrip("."),
                    },
                )
                n_board_emitted += 1

        emitted = len(pending)

        ET.indent(root_el, space="  ")
        xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
            root_el,
            encoding="unicode",
        )
        return xml_str, {
            "persons": emitted,
            "persons_boarding": n_board_emitted,
            "persons_walk_only": emitted - n_board_emitted,
        }


def _cli() -> int:
    parser = argparse.ArgumentParser(description="DemandParser — emit demand layers from demand JSON.")
    parser.add_argument("--scenario", type=str, required=True, help="Scenario id (e.g. base_peak_1)")
    parser.add_argument("--seed", type=int, default=42, help="Run seed")
    parser.add_argument("--summary", action="store_true", help="Print summary dict only")
    args = parser.parse_args()

    dp = DemandParser()
    try:
        res = dp.parse(args.scenario, run_seed=args.seed, demand_multiplier=1.0)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    if args.summary:
        print(json.dumps(res.summary, indent=2))
        print("total_by_type:", json.dumps(dp.get_total_vehicles_by_type(args.scenario), indent=2))
        print("expected_pcu_load:", dp.get_expected_pcu_load(args.scenario))
        return 0

    print(res.corridor_flows_xml[:500], "...\n")
    print("layers OK; use --summary for counts")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
