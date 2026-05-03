#!/usr/bin/env python3
"""
Build master_traffic_data.csv (15-minute bins) and global_comparison.csv from
SUMO outputs under data/generated/<run>/.

Inputs per run folder:
  - summary.xml   (per-step metrics; primary time series)
  - tripinfo.xml  (per-trip depart/duration for bin-level trip stats)
  - e1_output.xml (edgedata / meandata — network flow & occupancy)
  - e2_output.xml (lanedata / meandata)

Also writes long-form **e1_by_edge.csv** and **e2_by_lane.csv** in each run folder
(one row per edge / per lane). With ``--net`` (default ``sumo_assets/map.net.xml``), adds
**edge / lane display fields**: ``edge_type`` (e.g. highway.secondary), optional
``edge_name`` (when the net has OSM / imported names), ``from_junction_id``,
``to_junction_id``, ``edge_label``, and for e2 ``lane_index`` and ``lane_label``.

With ``--detector-add`` (default ``sumo_assets/detector.add.xml``), adds study detector
**names** from the additional file: ``e1_study_induction_ids`` (``inductionLoop`` ids
covering that edge) and ``e2_study_lanedetector_id`` (``laneAreaDetector`` for that
lane). Use ``--no-study-detectors`` to skip. Use ``--no-net-labels`` to skip the net.
Spatial outputs are disabled with ``--no-e1-e2-spatial``.

Note: If edgedata/lanedata are emitted as a single interval spanning the full
simulation (default in this repo's sumocfg), E1/E2 flow and occupancy are the
same network-wide mean in every 15-minute row; column ``e1_e2_aggregation`` flags
this. For true 15-minute detector series, configure SUMO to write shorter
edgedata/lanedata intervals (e.g. ``freq="900"``).

Occupancy from SUMO is in percent; this script stores ``e1_mean_occ`` and
``e2_mean_occ`` as **fractions** (percent / 100) so ``congestion_level`` matches
0.1 / 0.3 thresholds.
"""

from __future__ import annotations

import argparse
import csv
import math
import re
import statistics
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable


DEFAULT_INTERVAL_S = 900
DEFAULT_NET = Path("sumo_assets/map.net.xml")
DEFAULT_DETECTOR_ADD = Path("sumo_assets/detector.add.xml")

# SUMO edgedata/lanedata ``occupancy`` is emitted in percent (0–100 scale); thresholds
# for Congestion_Level are interpreted as fractions (0–1).
_STEP_TAG_RE = re.compile(r"<step\s+([^>]+)/>", re.IGNORECASE)
_TRIPINFO_TAG_RE = re.compile(r"<tripinfo\s+([^>]+)/>", re.IGNORECASE)


def _safe_float(x: str | None, default: float = math.nan) -> float:
    if x is None or x == "":
        return default
    try:
        return float(x)
    except ValueError:
        return default


def _safe_int(x: str | None, default: int = 0) -> int:
    if x is None or x == "":
        return default
    try:
        return int(float(x))
    except ValueError:
        return default


def _parse_step_attr_block(attrs: str) -> dict[str, Any] | None:
    """Parse flattened attributes from a <step .../> opening tag (no nested quotes)."""
    pairs = re.findall(r'(\w+)="([^"]*)"', attrs)
    if not pairs:
        return None
    d = dict(pairs)
    t = _safe_float(d.get("time"))
    if math.isnan(t):
        return None
    return {
        "time": t,
        "inserted": _safe_int(d.get("inserted")),
        "running": _safe_int(d.get("running")),
        "waiting": _safe_int(d.get("waiting")),
        "arrived": _safe_int(d.get("arrived")),
        "ended": _safe_int(d.get("ended")),
        "collisions": _safe_int(d.get("collisions")),
        "teleports": _safe_int(d.get("teleports")),
        "meanSpeedRelative": _safe_float(d.get("meanSpeedRelative")),
        "meanWaitingTime": _safe_float(d.get("meanWaitingTime")),
        "meanTravelTime": _safe_float(d.get("meanTravelTime")),
    }


def parse_summary_steps(summary_path: Path) -> list[dict[str, Any]]:
    """Parse <step> rows from summary.xml (time in seconds). Tolerates truncated XML."""
    try:
        tree = ET.parse(summary_path)
        root = tree.getroot()
        steps: list[dict[str, Any]] = []
        for el in root.iter("step"):
            t = _safe_float(el.get("time"))
            if math.isnan(t):
                continue
            steps.append(
                {
                    "time": t,
                    "inserted": _safe_int(el.get("inserted")),
                    "running": _safe_int(el.get("running")),
                    "waiting": _safe_int(el.get("waiting")),
                    "arrived": _safe_int(el.get("arrived")),
                    "ended": _safe_int(el.get("ended")),
                    "collisions": _safe_int(el.get("collisions")),
                    "teleports": _safe_int(el.get("teleports")),
                    "meanSpeedRelative": _safe_float(el.get("meanSpeedRelative")),
                    "meanWaitingTime": _safe_float(el.get("meanWaitingTime")),
                    "meanTravelTime": _safe_float(el.get("meanTravelTime")),
                }
            )
        steps.sort(key=lambda r: r["time"])
        return steps
    except ET.ParseError:
        pass
    text = summary_path.read_text(encoding="utf-8", errors="replace")
    steps = []
    for m in _STEP_TAG_RE.finditer(text):
        row = _parse_step_attr_block(m.group(1))
        if row:
            steps.append(row)
    steps.sort(key=lambda r: r["time"])
    return steps


def _mean_valid(values: Iterable[float], invalid: tuple[float, ...] = (-1.0,)) -> float:
    xs = [v for v in values if not math.isnan(v) and v not in invalid]
    if not xs:
        return math.nan
    return statistics.fmean(xs)


def aggregate_summary_bins(
    steps: list[dict[str, Any]], bin_s: int, sim_end_s: float | None
) -> list[dict[str, Any]]:
    if not steps:
        return []
    t_max = steps[-1]["time"]
    if sim_end_s is not None and sim_end_s > t_max:
        t_max = sim_end_s
    n_bins = max(1, int(math.ceil((t_max + 1e-6) / bin_s)))
    rows: list[dict[str, Any]] = []
    for i in range(n_bins):
        t0 = i * bin_s
        t1 = (i + 1) * bin_s
        in_bin = [s for s in steps if t0 <= s["time"] < t1]
        if not in_bin:
            rows.append(
                {
                    "interval_index": i,
                    "interval_start_s": t0,
                    "interval_end_s": t1,
                    "traffic_volume_inserted": 0,
                    "throughput_arrived_delta": 0,
                    "mean_speed_relative": math.nan,
                    "mean_waiting_time": math.nan,
                    "collisions_delta": 0,
                    "teleports_delta": 0,
                }
            )
            continue
        first, last = in_bin[0], in_bin[-1]
        rows.append(
            {
                "interval_index": i,
                "interval_start_s": t0,
                "interval_end_s": t1,
                "traffic_volume_inserted": last["inserted"] - first["inserted"],
                "throughput_arrived_delta": last["arrived"] - first["arrived"],
                "mean_speed_relative": _mean_valid(
                    s["meanSpeedRelative"] for s in in_bin
                ),
                "mean_waiting_time": _mean_valid(
                    s["meanWaitingTime"] for s in in_bin
                ),
                "collisions_delta": last["collisions"] - first["collisions"],
                "teleports_delta": last["teleports"] - first["teleports"],
            }
        )
    return rows


def _sumo_occupancy_to_fraction(raw: float) -> float:
    """SUMO reports lane/edge occupancy in percent; convert to 0–1 fraction."""
    if math.isnan(raw):
        return raw
    return raw / 100.0


def _iter_meandata_edges_and_lanes(interval_el: ET.Element):
    """Edgedata uses ``<edge .../>``; lanedata nests ``<lane .../>`` under ``<edge>``."""
    for child in interval_el:
        if child.tag == "edge":
            lanes = child.findall("lane")
            if lanes:
                yield from lanes
            else:
                yield child
        elif child.tag == "lane":
            yield child


def _network_mean_flow_occ_from_meandata(root: ET.Element) -> tuple[float, float, str]:
    """
    Walk meandata/edgedata or lanedata: average ``flow`` and occupancy as **fraction**
    (SUMO occupancy percent / 100).
    Returns (mean_flow, mean_occ_fraction, aggregation_note).
    """
    flows: list[float] = []
    occs: list[float] = []
    intervals = list(root.iter("interval"))
    for iv in intervals:
        for el in _iter_meandata_edges_and_lanes(iv):
            f = _safe_float(el.get("flow"))
            o = _safe_float(el.get("occupancy"))
            if not math.isnan(f):
                flows.append(f)
            if not math.isnan(o):
                occs.append(_sumo_occupancy_to_fraction(o))
    mf = statistics.fmean(flows) if flows else math.nan
    mo = statistics.fmean(occs) if occs else math.nan
    if len(intervals) == 1:
        b0 = _safe_float(intervals[0].get("begin"))
        b1 = _safe_float(intervals[0].get("end"))
        span = b1 - b0 if not math.isnan(b0) and not math.isnan(b1) else math.nan
        note = f"single_interval_span_s={span:.0f}" if not math.isnan(span) else "single_interval"
    else:
        note = f"multi_interval_n={len(intervals)}"
    return mf, mo, note


def _parse_meandata_root(path: Path) -> ET.Element | None:
    try:
        return ET.parse(path).getroot()
    except ET.ParseError:
        return None


_NET_CACHE: dict[str, tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]] = {}
_DETECTOR_LANE_CACHE: dict[str, tuple[dict[str, str], dict[str, str]]] = {}


def load_study_detector_lane_maps(
    detector_add_path: Path | None,
) -> tuple[dict[str, str], dict[str, str]]:
    """
    From ``detector.add.xml``: map lane id → named ``inductionLoop`` id (study e1) and
    lane id → ``laneAreaDetector`` id (study e2). These are the human-chosen detector
    names (e.g. ``e1_cab_a_left``, ``e2_usc_1_a_left``), not the network meandata files.
    """
    if detector_add_path is None or not detector_add_path.is_file():
        return {}, {}
    key = str(detector_add_path.resolve())
    if key in _DETECTOR_LANE_CACHE:
        return _DETECTOR_LANE_CACHE[key]
    e1_lane_to_id: dict[str, str] = {}
    e2_lane_to_id: dict[str, str] = {}
    for _ev, el in ET.iterparse(detector_add_path, events=("end",)):
        if el.tag == "inductionLoop":
            did, ln = el.get("id") or "", (el.get("lane") or "").strip()
            if did and ln and ln not in e1_lane_to_id:
                e1_lane_to_id[ln] = did
        elif el.tag == "laneAreaDetector":
            did = el.get("id") or ""
            if not did:
                el.clear()
                continue
            lanes: list[str] = []
            if el.get("lane"):
                lanes.append((el.get("lane") or "").strip())
            for part in (el.get("lanes") or "").split():
                t = part.strip()
                if t:
                    lanes.append(t)
            for ln in lanes:
                if not ln:
                    continue
                if ln not in e2_lane_to_id:
                    e2_lane_to_id[ln] = did
                elif e2_lane_to_id[ln] != did:
                    e2_lane_to_id[ln] = f"{e2_lane_to_id[ln]}; {did}"
        el.clear()
    _DETECTOR_LANE_CACHE[key] = (e1_lane_to_id, e2_lane_to_id)
    return e1_lane_to_id, e2_lane_to_id


def e1_study_induction_ids_for_edge(edge_id: str, e1_lane_to_id: dict[str, str]) -> str:
    """All inductionLoop ids whose ``lane`` lies on this edge (lane id = edge + '_i')."""
    if not edge_id or not e1_lane_to_id:
        return ""
    prefix = edge_id + "_"
    found = {d for ln, d in e1_lane_to_id.items() if ln == edge_id or ln.startswith(prefix)}
    return "; ".join(sorted(found)) if found else ""


def _split_sumo_lane_id(lane_id: str) -> tuple[str, str]:
    """
    Sumo lane id is usually ``<edgeId>_<laneIndex>`` (index is the last ``_`` segment).
    Return (base_edge_id, index_str) or (lane_id, "") if not parsed.
    """
    if not lane_id or "_" not in lane_id:
        return (lane_id, "")
    base, tail = lane_id.rsplit("_", 1)
    if tail == "" or not tail.lstrip("-").isdigit():
        return (lane_id, "")
    return (base, tail)


def load_sumo_net_edge_lane(
    net_path: Path,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """
    Parse SUMO ``.net.xml`` for edge / lane display metadata.
    Fills ``name`` (often empty if OSM name was not imported), ``type``, ``from``, ``to``.
    """
    key = str(net_path.resolve())
    if key in _NET_CACHE:
        return _NET_CACHE[key]
    edge_meta: dict[str, dict[str, str]] = {}
    lane_meta: dict[str, dict[str, str]] = {}
    for _ev, elem in ET.iterparse(net_path, events=("end",)):
        if elem.tag != "edge":
            elem.clear()
            continue
        eid = elem.get("id")
        if not eid:
            elem.clear()
            continue
        edge_meta[eid] = {
            "name": (elem.get("name") or "").strip(),
            "type": (elem.get("type") or "").strip(),
            "from_junction": (elem.get("from") or "").strip(),
            "to_junction": (elem.get("to") or "").strip(),
        }
        for lanel in elem.findall("lane"):
            lid = lanel.get("id")
            if lid:
                lane_meta[lid] = {
                    "parent_edge_id": eid,
                    "index": (lanel.get("index") or "").strip(),
                }
        elem.clear()
    _NET_CACHE[key] = (edge_meta, lane_meta)
    return edge_meta, lane_meta


def _get_net_or_empty(net_path: Path | None) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    if net_path is None or not net_path.is_file():
        return {}, {}
    return load_sumo_net_edge_lane(net_path)


def _edge_label(eid: str, em: dict[str, str]) -> str:
    n = em.get("name", "")
    if n:
        return n
    t = em.get("type", "")
    fr, to = em.get("from_junction", ""), em.get("to_junction", "")
    if t and fr and to:
        return f"{t} | {fr} → {to}"
    if t and fr and not to:
        return f"{t} | from {fr}"
    if t:
        return t
    return eid


def _lane_label(
    lid: str,
    lane_index: str,
    eid: str,
    em: dict[str, str],
) -> str:
    el = _edge_label(eid, em)
    if lane_index != "":
        return f"Lane {lane_index} — {el}"
    return f"{lid} — {el}"


def enrich_e1_rows(
    rows: list[dict[str, Any]],
    edge_m: dict[str, dict[str, str]],
    e1_lane_to_study_id: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    e1m = e1_lane_to_study_id or {}
    for r in rows:
        eid = str(r.get("edge_id", ""))
        em = edge_m.get(eid, {})
        r["edge_name"] = em.get("name", "")
        r["edge_type"] = em.get("type", "")
        r["from_junction_id"] = em.get("from_junction", "")
        r["to_junction_id"] = em.get("to_junction", "")
        r["edge_label"] = _edge_label(eid, em)
        r["e1_study_induction_ids"] = e1_study_induction_ids_for_edge(eid, e1m)
    return rows


def enrich_e2_rows(
    rows: list[dict[str, Any]],
    edge_m: dict[str, dict[str, str]],
    lane_m: dict[str, dict[str, str]],
    e2_lane_to_study_id: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    e2m = e2_lane_to_study_id or {}
    for r in rows:
        lid = str(r.get("lane_id", ""))
        peid = str(r.get("parent_edge_id", ""))
        lm = lane_m.get(lid, {})
        edge_id = peid or lm.get("parent_edge_id", "")
        lidx = lm.get("index", "")
        if not lidx and lid:
            _b, t = _split_sumo_lane_id(lid)
            lidx = t
        r["lane_index"] = lidx
        em = edge_m.get(edge_id, {}) if edge_id else {}
        r["edge_name"] = em.get("name", "")
        r["edge_type"] = em.get("type", "")
        r["from_junction_id"] = em.get("from_junction", "")
        r["to_junction_id"] = em.get("to_junction", "")
        r["edge_label"] = _edge_label(edge_id, em) if edge_id else ""
        r["lane_label"] = _lane_label(lid, lidx, edge_id, em) if edge_id else lid
        r["e2_study_lanedetector_id"] = e2m.get(lid, "")
    return rows


def extract_e1_by_edge(root: ET.Element, run_folder: str) -> list[dict[str, Any]]:
    """One row per ``<edge>`` under each ``<interval>`` in edgedata (e1)."""
    rows: list[dict[str, Any]] = []
    for iv in root.iter("interval"):
        t0 = _safe_float(iv.get("begin"))
        t1 = _safe_float(iv.get("end"))
        iid = iv.get("id") or ""
        for el in iv:
            if el.tag != "edge":
                continue
            occ_raw = _safe_float(el.get("occupancy"))
            rows.append(
                {
                    "run_folder": run_folder,
                    "interval_begin_s": t0,
                    "interval_end_s": t1,
                    "interval_id": iid,
                    "edge_id": el.get("id") or "",
                    "flow": _safe_float(el.get("flow")),
                    "occupancy_fraction": _sumo_occupancy_to_fraction(occ_raw),
                    "occupancy_sumo_percent": occ_raw,
                    "speed": _safe_float(el.get("speed")),
                    "speed_relative": _safe_float(el.get("speedRelative")),
                    "density": _safe_float(el.get("density")),
                    "traveltime": _safe_float(el.get("traveltime")),
                    "sampled_seconds": _safe_float(el.get("sampledSeconds")),
                }
            )
    return rows


def extract_e2_by_lane(root: ET.Element, run_folder: str) -> list[dict[str, Any]]:
    """One row per ``<lane>`` under each ``<edge>`` in lanedata (e2)."""
    rows: list[dict[str, Any]] = []
    for iv in root.iter("interval"):
        t0 = _safe_float(iv.get("begin"))
        t1 = _safe_float(iv.get("end"))
        iid = iv.get("id") or ""
        for edge_el in iv:
            if edge_el.tag != "edge":
                continue
            peid = edge_el.get("id") or ""
            for lane_el in edge_el.findall("lane"):
                occ_raw = _safe_float(lane_el.get("occupancy"))
                rows.append(
                    {
                        "run_folder": run_folder,
                        "interval_begin_s": t0,
                        "interval_end_s": t1,
                        "interval_id": iid,
                        "parent_edge_id": peid,
                        "lane_id": lane_el.get("id") or "",
                        "flow": _safe_float(lane_el.get("flow")),
                        "occupancy_fraction": _sumo_occupancy_to_fraction(occ_raw),
                        "occupancy_sumo_percent": occ_raw,
                        "speed": _safe_float(lane_el.get("speed")),
                        "speed_relative": _safe_float(lane_el.get("speedRelative")),
                        "density": _safe_float(lane_el.get("density")),
                        "lane_density": _safe_float(lane_el.get("laneDensity")),
                        "traveltime": _safe_float(lane_el.get("traveltime")),
                        "sampled_seconds": _safe_float(lane_el.get("sampledSeconds")),
                    }
                )
    return rows


def write_e1_e2_spatial_csvs(
    run_dir: Path,
    write_e1: bool = True,
    write_e2: bool = True,
    net_path: Path | None = None,
    detector_add_path: Path | None = None,
) -> None:
    """
    Write ``e1_by_edge.csv`` and ``e2_by_lane.csv`` with one row per edge / lane.
    When ``net_path`` points to a valid SUMO ``.net.xml``, add street type, junction
    ids, and composed ``edge_label`` / ``lane_label`` (OSM ``name`` is used when present).
    When ``detector_add_path`` points to ``detector.add.xml`` (e.g. ``--detector-add``),
    add study detector ids from ``inductionLoop`` / ``laneAreaDetector`` definitions:
    ``e1_study_induction_ids`` (per edge) and ``e2_study_lanedetector_id`` (per lane).
    """
    em, lm = _get_net_or_empty(net_path)
    e1_lane_d, e2_lane_d = load_study_detector_lane_maps(detector_add_path)
    run_s = str(run_dir.resolve())
    e1_path = run_dir / "e1_output.xml"
    e2_path = run_dir / "e2_output.xml"
    if write_e1 and e1_path.is_file():
        root = _parse_meandata_root(e1_path)
        if root is not None:
            r1 = enrich_e1_rows(extract_e1_by_edge(root, run_s), em, e1_lane_d)
            p = run_dir / "e1_by_edge.csv"
            fn = [
                "run_folder",
                "interval_begin_s",
                "interval_end_s",
                "interval_id",
                "edge_id",
                "edge_name",
                "edge_type",
                "from_junction_id",
                "to_junction_id",
                "edge_label",
                "e1_study_induction_ids",
                "flow",
                "occupancy_fraction",
                "occupancy_sumo_percent",
                "speed",
                "speed_relative",
                "density",
                "traveltime",
                "sampled_seconds",
            ]
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fn, extrasaction="ignore")
                w.writeheader()
                w.writerows(r1)
            print(f"Wrote {p} ({len(r1)} edges)")
    if write_e2 and e2_path.is_file():
        root = _parse_meandata_root(e2_path)
        if root is not None:
            r2 = enrich_e2_rows(extract_e2_by_lane(root, run_s), em, lm, e2_lane_d)
            p = run_dir / "e2_by_lane.csv"
            fn = [
                "run_folder",
                "interval_begin_s",
                "interval_end_s",
                "interval_id",
                "parent_edge_id",
                "lane_id",
                "e2_study_lanedetector_id",
                "lane_index",
                "edge_name",
                "edge_type",
                "from_junction_id",
                "to_junction_id",
                "edge_label",
                "lane_label",
                "flow",
                "occupancy_fraction",
                "occupancy_sumo_percent",
                "speed",
                "speed_relative",
                "density",
                "lane_density",
                "traveltime",
                "sampled_seconds",
            ]
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fn, extrasaction="ignore")
                w.writeheader()
                w.writerows(r2)
            print(f"Wrote {p} ({len(r2)} lanes)")


def parse_e1_e2(
    e1_path: Path | None, e2_path: Path | None
) -> tuple[float, float, float, float, str, str]:
    """Returns e1_flow, e1_occ, e2_flow, e2_occ, e1_note, e2_note."""
    e1f = e1o = e2f = e2o = math.nan
    n1 = n2 = "missing"
    if e1_path and e1_path.is_file():
        r = _parse_meandata_root(e1_path)
        if r is not None:
            e1f, e1o, n1 = _network_mean_flow_occ_from_meandata(r)
        else:
            n1 = "parse_error_truncated_or_invalid_xml"
    if e2_path and e2_path.is_file():
        r = _parse_meandata_root(e2_path)
        if r is not None:
            e2f, e2o, n2 = _network_mean_flow_occ_from_meandata(r)
        else:
            n2 = "parse_error_truncated_or_invalid_xml"
    return e1f, e1o, e2f, e2o, n1, n2


def _map_intervals_to_bins(
    root: ET.Element | None, bin_s: int
) -> list[dict[str, Any]] | None:
    """
    If meandata contains several sub-intervals, return list of
    {interval_start_s, interval_end_s, mean_flow, mean_occ} for merging into bins.
    """
    if root is None:
        return None
    intervals = list(root.iter("interval"))
    if len(intervals) <= 1:
        return None
    out: list[dict[str, Any]] = []
    for iv in intervals:
        t0 = _safe_float(iv.get("begin"))
        t1 = _safe_float(iv.get("end"))
        if math.isnan(t0) or math.isnan(t1) or t1 <= t0:
            continue
        flows: list[float] = []
        occs: list[float] = []
        for el in _iter_meandata_edges_and_lanes(iv):
            f = _safe_float(el.get("flow"))
            o = _safe_float(el.get("occupancy"))
            if not math.isnan(f):
                flows.append(f)
            if not math.isnan(o):
                occs.append(_sumo_occupancy_to_fraction(o))
        out.append(
            {
                "interval_start_s": t0,
                "interval_end_s": t1,
                "mean_flow": statistics.fmean(flows) if flows else math.nan,
                "mean_occ": statistics.fmean(occs) if occs else math.nan,
            }
        )
    return out or None


def _merge_e_intervals_into_bins(
    bin_rows: list[dict[str, Any]], interval_stats: list[dict[str, Any]], bin_s: int
) -> None:
    """Mutate bin_rows in place: set e1_mean_flow_bin, e1_mean_occ_bin from time-resolved intervals."""
    for br in bin_rows:
        br["e1_mean_flow"] = math.nan
        br["e1_mean_occ"] = math.nan
    for seg in interval_stats:
        s0, s1 = seg["interval_start_s"], seg["interval_end_s"]
        mf, mo = seg["mean_flow"], seg["mean_occ"]
        i0 = int(s0 // bin_s)
        i1 = int(math.ceil(s1 / bin_s) - 1)
        for i in range(i0, i1 + 1):
            if i < 0 or i >= len(bin_rows):
                continue
            t0 = i * bin_s
            t1 = (i + 1) * bin_s
            overlap = max(0.0, min(s1, t1) - max(s0, t0))
            if overlap <= 0:
                continue
            w = overlap / bin_s
            # Weighted accumulation (normalize later)
            br = bin_rows[i]
            br["_w"] = br.get("_w", 0.0) + w
            br["_wf"] = br.get("_wf", 0.0) + (mf * w if not math.isnan(mf) else 0.0)
            br["_wo"] = br.get("_wo", 0.0) + (mo * w if not math.isnan(mo) else 0.0)
    for br in bin_rows:
        w = br.pop("_w", 0.0)
        if w > 0:
            wf = br.pop("_wf", 0.0)
            wo = br.pop("_wo", 0.0)
            br["e1_mean_flow"] = wf / w
            br["e1_mean_occ"] = wo / w
        else:
            br.pop("_wf", None)
            br.pop("_wo", None)


def _accumulate_tripinfo_bins_from_attrs(
    counts: list[int], dur_sum: list[float], attr_blocks: Iterable[str], bin_s: int, n_bins: int
) -> None:
    for attrs in attr_blocks:
        pairs = dict(re.findall(r'(\w+)="([^"]*)"', attrs))
        dep = _safe_float(pairs.get("depart"))
        dur = _safe_float(pairs.get("duration"))
        if math.isnan(dep):
            continue
        idx = int(dep // bin_s)
        if 0 <= idx < n_bins:
            counts[idx] += 1
            if not math.isnan(dur):
                dur_sum[idx] += dur


def parse_tripinfo_bins(tripinfo_path: Path, bin_s: int, n_bins: int) -> list[dict[str, Any]]:
    """Per-bin trip count and mean duration (depart-based binning)."""
    counts = [0] * n_bins
    dur_sum = [0.0] * n_bins
    try:
        for _event, elem in ET.iterparse(tripinfo_path, events=("end",)):
            if elem.tag != "tripinfo":
                continue
            dep = _safe_float(elem.get("depart"))
            dur = _safe_float(elem.get("duration"))
            if math.isnan(dep):
                elem.clear()
                continue
            idx = int(dep // bin_s)
            if 0 <= idx < n_bins:
                counts[idx] += 1
                if not math.isnan(dur):
                    dur_sum[idx] += dur
            elem.clear()
    except ET.ParseError:
        text = tripinfo_path.read_text(encoding="utf-8", errors="replace")
        blocks = (m.group(1) for m in _TRIPINFO_TAG_RE.finditer(text))
        _accumulate_tripinfo_bins_from_attrs(counts, dur_sum, blocks, bin_s, n_bins)
    out: list[dict[str, Any]] = []
    for i in range(n_bins):
        c = counts[i]
        out.append(
            {
                "trip_count": c,
                "mean_trip_duration_s": (dur_sum[i] / c) if c else math.nan,
            }
        )
    return out


def congestion_level(occupancy: float) -> str:
    if math.isnan(occupancy):
        return "Unknown"
    if occupancy < 0.1:
        return "Low"
    if occupancy <= 0.3:
        return "Moderate"
    return "High"


def grand_totals_from_run(
    run_dir: Path, steps: list[dict[str, Any]], tripinfo_path: Path
) -> dict[str, Any]:
    durations: list[float] = []
    try:
        for _event, elem in ET.iterparse(tripinfo_path, events=("end",)):
            if elem.tag != "tripinfo":
                continue
            d = _safe_float(elem.get("duration"))
            if not math.isnan(d):
                durations.append(d)
            elem.clear()
    except ET.ParseError:
        text = tripinfo_path.read_text(encoding="utf-8", errors="replace")
        for m in _TRIPINFO_TAG_RE.finditer(text):
            pairs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
            d = _safe_float(pairs.get("duration"))
            if not math.isnan(d):
                durations.append(d)
    mean_tt = statistics.fmean(durations) if durations else math.nan
    last = steps[-1] if steps else None
    total_coll = int(last["collisions"]) if last else 0
    total_tp = int(last["arrived"]) if last else 0
    return {
        "mean_travel_time_s": mean_tt,
        "total_collisions": total_coll,
        "total_throughput_arrived": total_tp,
        "n_trips_tripinfo": len(durations),
    }


def process_run(run_dir: Path, bin_s: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    run_dir = run_dir.resolve()
    summary_path = run_dir / "summary.xml"
    trip_path = run_dir / "tripinfo.xml"
    e1_path = run_dir / "e1_output.xml"
    e2_path = run_dir / "e2_output.xml"
    if not summary_path.is_file():
        raise FileNotFoundError(f"Missing summary.xml: {summary_path}")

    steps = parse_summary_steps(summary_path)
    bin_rows = aggregate_summary_bins(steps, bin_s, None)
    n_bins = len(bin_rows)

    e1f, e1o, e2f, e2o, n1, n2 = parse_e1_e2(
        e1_path if e1_path.is_file() else None,
        e2_path if e2_path.is_file() else None,
    )

    e1_resolved = False
    if e1_path.is_file():
        iv_e1 = _map_intervals_to_bins(_parse_meandata_root(e1_path), bin_s)
        if iv_e1:
            _merge_e_intervals_into_bins(bin_rows, iv_e1, bin_s)
            e1_resolved = True

    trip_bins: list[dict[str, Any]] = []
    if trip_path.is_file():
        trip_bins = parse_tripinfo_bins(trip_path, bin_s, n_bins)
    else:
        trip_bins = [{"trip_count": 0, "mean_trip_duration_s": math.nan} for _ in range(n_bins)]

    single_e1 = not e1_resolved
    for i, br in enumerate(bin_rows):
        tb = trip_bins[i]
        if e1_resolved:
            occ_for_level = br.get("e1_mean_occ", math.nan)
        else:
            br["e1_mean_flow"] = e1f
            br["e1_mean_occ"] = e1o
            occ_for_level = e1o
        br["e2_mean_flow"] = e2f
        br["e2_mean_occ"] = e2o
        br["trip_count"] = tb["trip_count"]
        br["mean_trip_duration_s"] = tb["mean_trip_duration_s"]
        br["congestion_level"] = congestion_level(occ_for_level)
        br["run_folder"] = str(run_dir)
        br["e1_e2_aggregation"] = (
            "per_interval_edgedata" if e1_resolved else "network_mean_replicated"
        )
        br["e1_interval_detail"] = n1
        br["e2_interval_detail"] = n2

    totals = grand_totals_from_run(run_dir, steps, trip_path) if trip_path.is_file() else {
        "mean_travel_time_s": math.nan,
        "total_collisions": int(steps[-1]["collisions"]) if steps else 0,
        "total_throughput_arrived": int(steps[-1]["arrived"]) if steps else 0,
        "n_trips_tripinfo": 0,
    }
    totals["run_id"] = run_dir.name
    totals["single_interval_e1_e2"] = single_e1
    return bin_rows, totals


def write_master_csv(path: Path, rows: list[dict[str, Any]], bin_s: int) -> None:
    fieldnames = [
        "run_folder",
        "interval_index",
        "interval_start_s",
        "interval_end_s",
        "interval_length_s",
        "traffic_volume_inserted",
        "throughput_arrived_delta",
        "e1_mean_flow",
        "e1_mean_occ",
        "e2_mean_flow",
        "e2_mean_occ",
        "mean_speed_relative",
        "mean_waiting_time",
        "collisions_delta",
        "teleports_delta",
        "trip_count",
        "mean_trip_duration_s",
        "congestion_level",
        "e1_e2_aggregation",
        "e1_interval_detail",
        "e2_interval_detail",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            out = dict(r)
            out["interval_length_s"] = bin_s
            w.writerow(out)


def write_global_comparison(path: Path, totals_list: list[dict[str, Any]]) -> None:
    cols = [
        "run_id",
        "mean_travel_time_s",
        "total_collisions",
        "total_throughput_arrived",
        "n_trips_tripinfo",
        "single_interval_e1_e2",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for t in totals_list:
            w.writerow({k: t.get(k, "") for k in cols})

        if len(totals_list) >= 2:
            def col_mean_std(key: str) -> tuple[float, float]:
                vals = [float(t[key]) for t in totals_list if key in t and not isinstance(t[key], bool)]
                if key == "single_interval_e1_e2":
                    return (math.nan, math.nan)
                return (statistics.fmean(vals), statistics.pstdev(vals))

            mean_tt, std_tt = col_mean_std("mean_travel_time_s")
            mean_co, std_co = col_mean_std("total_collisions")
            mean_th, std_th = col_mean_std("total_throughput_arrived")

            w.writerow(
                {
                    "run_id": "ACROSS_RUNS_MEAN",
                    "mean_travel_time_s": f"{mean_tt:.6g}",
                    "total_collisions": f"{mean_co:.6g}",
                    "total_throughput_arrived": f"{mean_th:.6g}",
                    "n_trips_tripinfo": "",
                    "single_interval_e1_e2": "",
                }
            )
            w.writerow(
                {
                    "run_id": "ACROSS_RUNS_STD",
                    "mean_travel_time_s": f"{std_tt:.6g}",
                    "total_collisions": f"{std_co:.6g}",
                    "total_throughput_arrived": f"{std_th:.6g}",
                    "n_trips_tripinfo": "",
                    "single_interval_e1_e2": "",
                }
            )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--runs",
        nargs="+",
        type=Path,
        required=True,
        help="Run directories (each containing summary.xml, etc.)",
    )
    p.add_argument(
        "--bin-seconds",
        type=int,
        default=DEFAULT_INTERVAL_S,
        help="Bin width in seconds (default 900 = 15 minutes)",
    )
    p.add_argument(
        "--comparison-out",
        type=Path,
        default=Path("data/generated/global_comparison.csv"),
        help="Path for global_comparison.csv",
    )
    p.add_argument(
        "--no-e1-e2-spatial",
        action="store_true",
        help="Do not write e1_by_edge.csv and e2_by_lane.csv (per edge / per lane).",
    )
    p.add_argument(
        "--net",
        type=Path,
        default=DEFAULT_NET,
        help="SUMO .net.xml used to add edge_type, optional edge_name, junction ids, lane_label (default: sumo_assets/map.net.xml).",
    )
    p.add_argument(
        "--no-net-labels",
        action="store_true",
        help="Do not load the network; name/type/label columns are left empty where applicable.",
    )
    p.add_argument(
        "--detector-add",
        type=Path,
        default=DEFAULT_DETECTOR_ADD,
        help="detector.add.xml with named inductionLoop / laneAreaDetector ids (default: sumo_assets/detector.add.xml).",
    )
    p.add_argument(
        "--no-study-detectors",
        action="store_true",
        help="Do not load detector.add.xml; e1_study_induction_ids and e2_study_lanedetector_id are left empty.",
    )
    args = p.parse_args()
    bin_s = args.bin_seconds
    all_totals: list[dict[str, Any]] = []

    for run_dir in args.runs:
        run_dir = run_dir.expanduser().resolve()
        if not run_dir.is_dir():
            print(f"Skip (not a directory): {run_dir}")
            continue
        rows, totals = process_run(run_dir, bin_s)
        out_csv = run_dir / "master_traffic_data.csv"
        write_master_csv(out_csv, rows, bin_s)
        print(f"Wrote {out_csv} ({len(rows)} rows)")
        if not args.no_e1_e2_spatial:
            write_e1_e2_spatial_csvs(
                run_dir,
                net_path=None if args.no_net_labels else args.net,
                detector_add_path=None
                if args.no_study_detectors
                else args.detector_add,
            )
        all_totals.append(totals)

    if all_totals:
        write_global_comparison(args.comparison_out.expanduser().resolve(), all_totals)
        print(f"Wrote {args.comparison_out} ({len(all_totals)} runs)")


if __name__ == "__main__":
    main()
