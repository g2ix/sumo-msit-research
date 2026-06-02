"""Generate SUMO route files, copied bus stops, and VSS from corridor_config."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

import numpy as np

from sim.builder.config_parser import (
    ORDERED_BAND_IDS,
    ConfigParser,
    CorridorConfigRoot,
    PuvRoute,
    VehicleTypeConfig,
    VtypeVariant,
)

logger = logging.getLogger(__name__)


def _merge_supplement_into_main_route_file(main_path: Path, supplement_path: Path) -> None:
    """Append supplement ``<routes>`` children into ``main_path``, sort by time, remove supplement file.

    Two separate route files cannot satisfy SUMO's global depart order when both use
    ``begin=0`` flows and later persons/vehicles: whichever file is second would restart
    at time 0 after the first file ends at high depart times.
    """
    from sim.builder.demand_parser import _sort_routes_children_by_depart, _strip_xml_declaration

    main_text = main_path.read_text(encoding="utf-8")
    supp_text = supplement_path.read_text(encoding="utf-8")
    main = ET.fromstring(_strip_xml_declaration(main_text))
    supp = ET.fromstring(_strip_xml_declaration(supp_text))
    for ch in list(supp):
        main.append(ch)
    _sort_routes_children_by_depart(main)
    ET.indent(main, space="  ")
    main_path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(main, encoding="unicode"),
        encoding="utf-8",
    )
    # Leave a stub so ``*_demand_supplement.rou.xml`` can stay in sumocfg without
    # duplicating actors (Windows/OneDrive often blocks immediate unlink).
    supplement_path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd"/>\n',
        encoding="utf-8",
    )

ROUTES_NS = "http://www.w3.org/2001/XMLSchema-instance"
ROUTES_SCHEMA = "http://sumo.dlr.de/xsd/routes_file.xsd"
ADDITIONAL_SCHEMA = "http://sumo.dlr.de/xsd/additional_file.xsd"

USC_ROUTE_IDS = frozenset({"talamban_to_center", "mandaue_to_center"})
OFFPEAK_BANDS = frozenset({"offpeak_1", "offpeak_2"})
# PUV demand is pooled: traditional / modern / bus share one evenly spread departure stream.
PUV_MERGED_FAMILY = frozenset({"puv_traditional", "puv_modern", "puv_bus"})

CAMPUS_ROUTE_TO_TMD: dict[str, str] = {
    "campus_inbound_via_left_turn": "campus_inbound_left",
    "dropoff_via_bs8": "dropoff_bs8",
    "campus_outbound_to_center": "campus_outbound_to_center",
    "campus_outbound_to_talamban": "campus_outbound_to_talamban",
}


def _strip_notes(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if not str(k).startswith("_")}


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


def dedupe_consecutive_edges(edges: list[str], log: Callable[[str], None] | None = None) -> list[str]:
    """Remove consecutive duplicate edges; log each removal."""
    if not edges:
        return []
    out: list[str] = [edges[0]]
    for e in edges[1:]:
        if e == out[-1]:
            msg = f"Removed consecutive duplicate edge {e!r}"
            if log:
                log(msg)
            else:
                logger.warning(msg)
            continue
        out.append(e)
    return out


def _sanitize_xml_id(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]", "_", value)


def _merge_vehicle_type(
    base: VehicleTypeConfig,
    _variant_id: str,
    variant: VtypeVariant,
) -> VehicleTypeConfig:
    data = base.model_dump()
    data["sigma"] = variant.sigma
    data["impatience"] = variant.impatience
    return VehicleTypeConfig.model_validate(data)


def _resolve_vehicle_type(cfg: CorridorConfigRoot, vtype_id: str) -> VehicleTypeConfig:
    if vtype_id in cfg.vehicle_types:
        return cfg.vehicle_types[vtype_id]
    if vtype_id in cfg.vtype_variants:
        var = cfg.vtype_variants[vtype_id]
        base = cfg.vehicle_types.get(var.based_on)
        if base is None:
            raise ValueError(f"vtype {vtype_id!r}: unknown based_on {var.based_on!r}")
        return _merge_vehicle_type(base, vtype_id, var)
    raise ValueError(f"Unknown vehicle type id: {vtype_id!r}")


def _puv_stop_list_for_band(
    route_id: str,
    band_id: str,
    cp: ConfigParser,
) -> list[str]:
    """Stops for PUV flows; USC routes never embed both bs_8 and bs_14 in one flow."""
    raw = cp.get_stops_for_band(route_id, band_id)
    if route_id not in USC_ROUTE_IDS:
        return raw
    has_8 = "bs_8" in raw
    has_14 = "bs_14" in raw
    if has_8 and has_14:
        raise ValueError(
            f"Route {route_id!r} band {band_id!r}: stop list must not contain both bs_8 and bs_14.",
        )
    if band_id in OFFPEAK_BANDS:
        return [s for s in raw if s != "bs_8"]
    # Normal/peak school bands: USC stop is bs_8 only (replace bs_14 from schedule when needed).
    out: list[str] = []
    for s in raw:
        if s == "bs_14":
            out.append("bs_8")
        else:
            out.append(s)
    return out


def _sample_dwell_seconds(
    vt: VehicleTypeConfig,
    rng: np.random.Generator,
) -> float:
    lo, hi = vt.dwell_seconds
    if lo >= hi:
        return float(lo)
    return float(rng.integers(lo, hi + 1))


def _sample_flow_dwells(
    vtype_id: str,
    vt: VehicleTypeConfig,
    stop_ids: list[str],
    rng: np.random.Generator,
) -> list[float]:
    out: list[float] = []
    for _sid in stop_ids:
        out.append(_sample_dwell_seconds(vt, rng))
    return out


def _route_has_any_frequency(route: PuvRoute) -> bool:
    for band in ORDERED_BAND_IDS:
        row = route.frequency_per_hour.get(band, {})
        if any((row.get(vt, 0) or 0) > 0 for vt in route.eligible_vtypes):
            return True
    return False


def _get_vph(route: PuvRoute, band_id: str, vtype: str) -> int:
    return int(route.frequency_per_hour.get(band_id, {}).get(vtype, 0) or 0)


def _variant_mix_share(route: PuvRoute, base_vtype: str) -> tuple[float, str] | None:
    """Return (share, variant_id) or None if no mix."""
    mix = route.vtype_variant_mix
    if not mix or base_vtype not in mix:
        return None
    entry = mix[base_vtype]
    if not isinstance(entry, dict):
        return None
    share = float(entry.get("share", 0.0))
    variant_id = str(entry.get("variant", ""))
    if not variant_id or share <= 0.0 or share >= 1.0:
        return None
    return (share, variant_id)


def _stratified_depart_times(
    rng: np.random.Generator,
    begin: float,
    end: float,
    n: int,
) -> list[float]:
    """n departures in [begin, end): one uniform random time per equal-width slice."""
    if n <= 0 or end <= begin:
        return []
    width = end - begin
    step = width / n
    out: list[float] = []
    for i in range(n):
        t = begin + i * step + rng.uniform(0.0, step)
        if t >= end:
            t = end - 1e-6
        elif t < begin:
            t = begin
        out.append(t)
    return out


def _expand_puv_family_splits(
    pr: PuvRoute,
    band_id: str,
    cfg: CorridorConfigRoot,
    *,
    frequency_scale: float = 1.0,
) -> list[tuple[str, float]]:
    """(resolved_vtype_id, vph) for pooled PUV, including inner-lane variant shares."""
    scale = float(frequency_scale)
    out: list[tuple[str, float]] = []
    for vtype in PUV_MERGED_FAMILY:
        if vtype not in pr.eligible_vtypes:
            continue
        vph = _get_vph(pr, band_id, vtype) * scale
        if vph <= 0:
            continue
        mix = _variant_mix_share(pr, vtype)
        if mix:
            share, variant_id = mix
            if variant_id not in cfg.vtype_variants:
                raise ValueError(f"Unknown variant {variant_id!r} on route {pr.label!r}")
            inner_vph = float(vph) * share
            base_vph = float(vph) * (1.0 - share)
            if inner_vph > 0:
                out.append((variant_id, inner_vph))
            if base_vph > 0:
                out.append((vtype, base_vph))
        else:
            out.append((vtype, float(vph)))
    return out


class RouteBuilder:
    """
    Build ``{run_id}.rou.xml``, copy ``bus_stop.add.xml``, emit ``vss.add.xml``.

    Parameters
    ----------
    scenario_id
        Scenario label (used in ``run_id`` and optional ``config/scenarios/{id}.json``).
    run_seed
        Numpy RNG seed for dwell sampling; combined with flow ids for determinism.
    demand_volumes
        Private corridor flows: ``demand_volumes["corridor_private"][route_id][band_id][vtype] = veh/h``.
        If a cell is missing, treated as 0. Campus overrides use ``demand_volumes["campus"][...]`` when present.
    output_dir
        Directory for generated artifacts (typically ``data/generated``).
    net_path
        Optional SUMO ``.net.xml`` used for shortest-path routing and net-derived checks.
        Defaults to ``<project>/sumo_assets/map.net.xml``.
    """

    def __init__(
        self,
        scenario_id: str,
        run_seed: int,
        demand_volumes: dict[str, Any],
        output_dir: str | Path,
        project_root: Path | None = None,
        *,
        net_path: Path | str | None = None,
    ) -> None:
        self.scenario_id = scenario_id
        self.run_seed = run_seed
        self.demand_volumes = demand_volumes
        self.output_dir = Path(output_dir)
        self.project_root = project_root or Path(__file__).resolve().parent.parent.parent
        self._net_path_override: Path | None = (
            Path(net_path).expanduser().resolve() if net_path is not None else None
        )
        self._cp = ConfigParser(project_root=self.project_root)
        self.run_id = _sanitize_xml_id(f"{scenario_id}_{run_seed}")
        self._demand_multiplier = 1.0
        self._puv_frequency_multiplier = 1.0
        self._puv_frequency_multiplier_by_band: dict[str, float] = {}
        self._load_scenario_multiplier()
        self._load_puv_frequency_multipliers()
        self._enable_bottleneck_corridor_vss = self._load_enable_bottleneck_corridor_vss()

    def _load_enable_bottleneck_corridor_vss(self) -> bool:
        path = self.project_root / "config" / "scenarios" / f"{self.scenario_id}.json"
        if not path.is_file():
            return True
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return True
        if not isinstance(data, dict):
            return True
        return bool(data.get("enable_bottleneck_corridor_vss", True))

    def _load_scenario_multiplier(self) -> None:
        path = self.project_root / "config" / "scenarios" / f"{self.scenario_id}.json"
        if not path.is_file():
            self._demand_multiplier = 1.0
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise ValueError(f"Cannot read scenario multiplier from {path}: {e}") from e
        m = data.get("demand_multiplier", 1.0)
        self._demand_multiplier = float(m)

    def _load_puv_frequency_multipliers(self) -> None:
        from sim.builder.demand_parser import load_puv_frequency_multipliers

        global_m, by_band = load_puv_frequency_multipliers(
            self.project_root,
            self.scenario_id,
        )
        self._puv_frequency_multiplier = global_m
        self._puv_frequency_multiplier_by_band = by_band

    def _puv_scale_for_band(self, band_id: str) -> float:
        from sim.builder.demand_parser import puv_frequency_scale

        return puv_frequency_scale(
            self._puv_frequency_multiplier,
            self._puv_frequency_multiplier_by_band,
            band_id,
        )

    def _root(self) -> CorridorConfigRoot:
        return self._cp.load()

    def _net_path(self) -> Path:
        if self._net_path_override is not None:
            return self._net_path_override
        return self.project_root / "sumo_assets" / "map.net.xml"

    def _private_edges_shortest_path(self, from_edge: str, to_edge: str) -> list[str]:
        sumolib = _import_sumolib()
        net = sumolib.net.readNet(str(self._net_path()))
        ef = net.getEdge(from_edge)
        et = net.getEdge(to_edge)
        path, _cost = net.getShortestPath(ef, et)
        if not path:
            raise ValueError(
                f"No shortest path from edge {from_edge!r} to {to_edge!r} in {self._net_path()}",
            )
        return [e.getID() for e in path]

    def _corridor_private_vph(self, route_id: str, band_id: str, vtype: str) -> float:
        d = self.demand_volumes.get("corridor_private", {})
        if not isinstance(d, dict):
            return 0.0
        r = d.get(route_id, {})
        if not isinstance(r, dict):
            return 0.0
        b = r.get(band_id, {})
        if not isinstance(b, dict):
            return 0.0
        v = b.get(vtype, 0)
        try:
            return float(v) * self._demand_multiplier
        except (TypeError, ValueError):
            return 0.0

    def _campus_override_vph(
        self,
        campus_route_key: str,
        band_id: str,
        vtype: str,
    ) -> float | None:
        d = self.demand_volumes.get("campus", {})
        if not isinstance(d, dict):
            return None
        r = d.get(campus_route_key, {})
        if not isinstance(r, dict):
            return None
        b = r.get(band_id, {})
        if not isinstance(b, dict):
            return None
        if vtype not in b:
            return None
        try:
            return float(b[vtype]) * self._demand_multiplier
        except (TypeError, ValueError):
            return None

    def _turning_movement_vph(
        self,
        tmd_key: str,
        band_id: str,
        vtype: str,
    ) -> float:
        """Campus / turning movement demand from corridor_config."""
        tmd = _strip_notes(self._root().turning_movement_demand)
        entry = tmd.get(tmd_key)
        if not isinstance(entry, dict):
            return 0.0
        if entry.get("campus_balance_driven"):
            fb = entry.get("fallback_demand_by_band", {})
            if not isinstance(fb, dict):
                return 0.0
            band_entry = fb.get(band_id, {})
            if not isinstance(band_entry, dict):
                return 0.0
            vehicles = band_entry.get("vehicles", {})
            if not isinstance(vehicles, dict):
                return 0.0
            return float(vehicles.get(vtype, 0) or 0) * self._demand_multiplier
        db = entry.get("demand_by_band", {})
        if not isinstance(db, dict):
            return 0.0
        band_entry = db.get(band_id, {})
        if not isinstance(band_entry, dict):
            return 0.0
        vehicles = band_entry.get("vehicles", {})
        if not isinstance(vehicles, dict):
            return 0.0
        return float(vehicles.get(vtype, 0) or 0) * self._demand_multiplier

    def _campus_flow_vph(
        self,
        campus_route_key: str,
        band_id: str,
        vtype: str,
    ) -> float:
        """Prefer demand_volumes override; else turning_movement_demand."""
        o = self._campus_override_vph(campus_route_key, band_id, vtype)
        if o is not None:
            return o
        tmd_key = CAMPUS_ROUTE_TO_TMD.get(campus_route_key)
        if not tmd_key:
            return 0.0
        return self._turning_movement_vph(tmd_key, band_id, vtype)

    def build(self) -> dict[str, Path]:
        """Generate routes, bus stop copy, and VSS; return paths."""
        self.output_dir.mkdir(parents=True, exist_ok=True)

        rou_path = self.output_dir / f"{self.run_id}.rou.xml"
        bus_stop_path = self.output_dir / "bus_stop.add.xml"
        vss_path = self.output_dir / "vss.add.xml"

        root = self._root()
        routes_el = self._build_routes_element(root)

        # SUMO requires <flow>, <vehicle>, <person> in non-decreasing time order across the
        # whole file; PUV vehicles are emitted per-route then per-band, which can reorder times.
        from sim.builder.demand_parser import _sort_routes_children_by_depart

        _sort_routes_children_by_depart(routes_el)

        tree = ET.ElementTree(routes_el)
        ET.indent(tree, space="  ")
        rou_path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(routes_el, encoding="unicode"),
            encoding="utf-8",
        )

        self._copy_bus_stop_authoritative(bus_stop_path)
        self._write_vss(vss_path, root)

        return {
            "rou_xml_path": rou_path,
            "bus_stop_xml_path": bus_stop_path,
            "vss_xml_path": vss_path,
        }

    def _build_routes_element(self, root: CorridorConfigRoot) -> ET.Element:
        routes_el = ET.Element(
            "routes",
            {
                "xmlns:xsi": ROUTES_NS,
                "xsi:noNamespaceSchemaLocation": ROUTES_SCHEMA,
            },
        )

        # Vehicle types are defined once in sumo_assets/vtypes.add.xml (additional-files),
        # not here — avoids duplicate id errors with the routes schema.

        # Private macro-corridor flows must appear before the large PUV <flow> block.
        # SUMO loads route files incrementally; with PUV-first ordering, tail private flows
        # were not scheduled (no priv_* trips) while TAZ flows in a second file still worked.
        for pr in self._cp.get_corridor_routes():
            if pr.routing == "taz":
                continue
            if pr.routing == "fixed_edges":
                if not pr.edges:
                    raise ValueError(f"Private route {pr.id!r} requires edges for fixed_edges routing.")
                edges = dedupe_consecutive_edges(list(pr.edges), logger.warning)
            elif pr.routing == "edge":
                if not pr.from_edge or not pr.to_edge:
                    raise ValueError(f"Private route {pr.id!r} requires from_edge and to_edge.")
                edges = self._private_edges_shortest_path(pr.from_edge, pr.to_edge)
                edges = dedupe_consecutive_edges(edges, logger.warning)
            else:
                raise ValueError(f"Private route {pr.id!r}: unsupported routing {pr.routing!r}.")
            rid = f"route_{pr.id}"
            self._append_route_element(routes_el, rid, edges)
            self._append_private_flows(routes_el, pr.id, rid, pr.eligible_vtypes)

        for route_id, pr in root.puv_routes.items():
            if pr.status != "active":
                continue
            self._append_puv_routes_and_flows(routes_el, route_id, pr)

        campus_routes = _strip_notes(root.private_routes.get("campus_routes", {}) or {})
        for key in (
            "campus_inbound_via_left_turn",
            "dropoff_via_bs8",
            "campus_outbound_to_center",
            "campus_outbound_to_talamban",
        ):
            cr = campus_routes.get(key)
            if not isinstance(cr, dict):
                raise ValueError(f"Missing campus_routes.{key} in corridor_config.")
            self._append_campus_flows(routes_el, key, cr)

        return routes_el

    def _puv_route_edges(self, pr: PuvRoute) -> list[str]:
        return self._puv_route_edges_from_raw(pr, pr.edges)

    def _puv_route_edges_from_raw(self, pr: PuvRoute, core_edges: list[str]) -> list[str]:
        parts: list[str] = []
        if pr.prepend_edges:
            parts.extend(pr.prepend_edges)
        parts.extend(core_edges)
        if pr.append_edges:
            parts.extend(pr.append_edges)
        return dedupe_consecutive_edges(parts, logger.warning)

    @staticmethod
    def _puv_route_ref_for_band(
        route_id: str,
        band_id: str,
        rid: str,
        rid_usc: str | None,
        cp: ConfigParser,
    ) -> str:
        if not rid_usc:
            return rid
        stops = _puv_stop_list_for_band(route_id, band_id, cp)
        if "bs_8" in stops:
            return rid_usc
        return rid

    def _append_route_element(self, parent: ET.Element, route_id: str, edges: list[str]) -> None:
        ET.SubElement(parent, "route", {"id": route_id, "edges": " ".join(edges)})

    def _emit_merged_puv_vehicles_for_band(
        self,
        parent: ET.Element,
        *,
        route_id: str,
        route_ref: str,
        band_id: str,
        pr: PuvRoute,
        begin: float,
        end: float,
    ) -> None:
        """One departure stream for all PUV classes: stratified times, types from hourly shares."""
        cfg = self._root()
        splits = _expand_puv_family_splits(
            pr,
            band_id,
            cfg,
            frequency_scale=self._puv_scale_for_band(band_id),
        )
        if not splits:
            return
        total_vph = sum(v for _, v in splits)
        window = end - begin
        if total_vph <= 0 or window <= 0:
            return
        n = int(round(total_vph * window / 3600.0))
        if n <= 0:
            n = 1
        rng = np.random.default_rng(
            self.run_seed + hash((route_id, band_id, "puv_merged")) % (2**32),
        )
        probs = np.array([w / total_vph for _, w in splits], dtype=float)
        counts = rng.multinomial(n, probs)
        type_ids = [t for t, _ in splits]
        labels: list[str] = []
        for tid, c in zip(type_ids, counts, strict=True):
            labels.extend([tid] * int(c))
        rng.shuffle(labels)
        departs = sorted(_stratified_depart_times(rng, begin, end, n))
        cp = self._cp
        stops = _puv_stop_list_for_band(route_id, band_id, cp)
        for i, (depart, vtype_id) in enumerate(zip(departs, labels, strict=True)):
            vt_use = _resolve_vehicle_type(cfg, vtype_id)
            dwell_rng = np.random.default_rng(
                self.run_seed + hash((route_id, band_id, vtype_id, i, "puvveh")) % (2**32),
            )
            dwells = _sample_flow_dwells(vtype_id, vt_use, stops, dwell_rng)
            vid = _sanitize_xml_id(f"{self.run_id}_{route_id}_{band_id}_puv_{i}")
            d_str = f"{depart:.2f}".rstrip("0").rstrip(".")
            veh = ET.SubElement(
                parent,
                "vehicle",
                {
                    "id": vid,
                    "type": vtype_id,
                    "route": route_ref,
                    "depart": d_str,
                },
            )
            for sid, dur in zip(stops, dwells, strict=True):
                ET.SubElement(veh, "stop", {"busStop": sid, "duration": str(round(dur, 2))})

    def _append_puv_routes_and_flows(
        self,
        parent: ET.Element,
        route_id: str,
        pr: PuvRoute,
    ) -> None:
        """Emit route, merged PUV vehicles per band, and any non-PUV eligible vtypes as flows."""
        edges_main = self._puv_route_edges(pr)
        rid = f"route_{route_id}"
        self._append_route_element(parent, rid, edges_main)

        rid_usc: str | None = None
        if pr.edges_usc_gate:
            edges_usc = self._puv_route_edges_from_raw(pr, pr.edges_usc_gate)
            rid_usc = f"route_{route_id}_usc_gate"
            self._append_route_element(parent, rid_usc, edges_usc)

        if not _route_has_any_frequency(pr):
            logger.info("PUV route %s: zero frequency all bands — route only, no flows.", route_id)
            return

        cp = self._cp
        cfg = self._root()
        for band_id in ORDERED_BAND_IDS:
            tb = self._cp.get_time_band(band_id)
            begin_s = str(tb.begin)
            end_s = str(tb.end)

            route_ref = self._puv_route_ref_for_band(route_id, band_id, rid, rid_usc, cp)

            self._emit_merged_puv_vehicles_for_band(
                parent,
                route_id=route_id,
                route_ref=route_ref,
                band_id=band_id,
                pr=pr,
                begin=float(tb.begin),
                end=float(tb.end),
            )

            for vtype in pr.eligible_vtypes:
                if vtype in cfg.vtype_variants:
                    continue
                if vtype in PUV_MERGED_FAMILY:
                    continue
                vph = _get_vph(pr, band_id, vtype) * self._puv_scale_for_band(band_id)
                if vph <= 0:
                    continue

                stops = _puv_stop_list_for_band(route_id, band_id, cp)
                vt = cfg.vehicle_types[vtype]
                rng = np.random.default_rng(
                    self.run_seed + hash((route_id, band_id, vtype, "other")) % (2**32),
                )
                self._emit_flows_for_vtype(
                    parent,
                    route_id=route_id,
                    route_ref=route_ref,
                    band_id=band_id,
                    base_vtype=vtype,
                    vt=vt,
                    begin=begin_s,
                    end=end_s,
                    vph_total=float(vph),
                    stops=stops,
                    rng=rng,
                    allow_variant_split=False,
                )

    def _emit_flows_for_vtype(
        self,
        parent: ET.Element,
        *,
        route_id: str,
        route_ref: str,
        band_id: str,
        base_vtype: str,
        vt: VehicleTypeConfig,
        begin: str,
        end: str,
        vph_total: float,
        stops: list[str],
        rng: np.random.Generator,
        allow_variant_split: bool,
        variant_mix: tuple[float, str] | None = None,
    ) -> None:
        cfg = self._root()
        splits: list[tuple[str, float, float]] = []
        if allow_variant_split and variant_mix:
            share, variant_id = variant_mix
            if variant_id not in cfg.vtype_variants:
                raise ValueError(f"Unknown variant {variant_id!r} on route {route_id}")
            inner_vph = vph_total * share
            base_vph = vph_total * (1.0 - share)
            splits.append((variant_id, inner_vph, 1.0))
            splits.append((base_vtype, base_vph, 0.0))
        else:
            splits.append((base_vtype, vph_total, 0.0))

        for vtype_id, vph, _tag in splits:
            if vph <= 0:
                continue
            vt_use = _resolve_vehicle_type(cfg, vtype_id)
            dwells = _sample_flow_dwells(vtype_id, vt_use, stops, rng)
            if allow_variant_split and variant_mix:
                suffix = "_base" if vtype_id == base_vtype else ""
            else:
                suffix = ""
            fid = f"{self.run_id}_{route_id}_{band_id}_{vtype_id}{suffix}"
            fid = _sanitize_xml_id(fid)
            flow_el = ET.SubElement(
                parent,
                "flow",
                {
                    "id": fid,
                    "type": vtype_id,
                    "route": route_ref,
                    "begin": begin,
                    "end": end,
                    "vehsPerHour": f"{vph:.6f}".rstrip("0").rstrip("."),
                },
            )
            for sid, dur in zip(stops, dwells, strict=True):
                ET.SubElement(
                    flow_el,
                    "stop",
                    {"busStop": sid, "duration": str(round(dur, 2))},
                )

    def _append_private_flows(
        self,
        parent: ET.Element,
        route_id: str,
        route_ref: str,
        eligible_vtypes: list[str],
    ) -> None:
        root = self._root()
        for band_id in ORDERED_BAND_IDS:
            tb = self._cp.get_time_band(band_id)
            begin = str(tb.begin)
            end = str(tb.end)
            for vtype in eligible_vtypes:
                if vtype not in root.vehicle_types:
                    raise ValueError(f"Private route {route_id}: unknown vtype {vtype!r}")
                vph = self._corridor_private_vph(route_id, band_id, vtype)
                if vph <= 0:
                    continue
                vt = root.vehicle_types[vtype]
                rng = np.random.default_rng(
                    self.run_seed + hash((route_id, band_id, vtype, "priv")) % (2**32),
                )
                fid = _sanitize_xml_id(f"{self.run_id}_{route_id}_{band_id}_{vtype}")
                ET.SubElement(
                    parent,
                    "flow",
                    {
                        "id": fid,
                        "type": vtype,
                        "route": route_ref,
                        "begin": begin,
                        "end": end,
                        "vehsPerHour": f"{vph:.6f}".rstrip("0").rstrip("."),
                    },
                )

    def _append_campus_flows(
        self,
        parent: ET.Element,
        campus_route_key: str,
        cr: dict[str, Any],
    ) -> None:
        edges = cr.get("edges")
        if not isinstance(edges, list) or not edges:
            raise ValueError(f"Campus route {campus_route_key}: missing edges list.")
        edges = [str(e) for e in edges]
        edges = dedupe_consecutive_edges(edges, logger.warning)
        rid = f"route_{campus_route_key}"
        self._append_route_element(parent, rid, edges)

        eligible = cr.get("eligible_vtypes", [])
        if not isinstance(eligible, list):
            raise ValueError(f"Campus route {campus_route_key}: invalid eligible_vtypes.")
        active_bands = cr.get("active_bands")
        if active_bands is not None and not isinstance(active_bands, list):
            raise ValueError(f"Campus route {campus_route_key}: invalid active_bands.")
        aw = cr.get("active_window", {})
        if not isinstance(aw, dict):
            raise ValueError(f"Campus route {campus_route_key}: invalid active_window.")
        aw_start = int(aw.get("start", 0))
        aw_end = int(aw.get("end", 82800))

        root = self._root()
        dropoff_stop = str(cr.get("dropoff_stop", "")) if campus_route_key == "dropoff_via_bs8" else ""

        for band_id in ORDERED_BAND_IDS:
            if active_bands is not None and band_id not in active_bands:
                continue
            tb = self._cp.get_time_band(band_id)
            begin = max(tb.begin, aw_start)
            end = min(tb.end, aw_end)
            if begin > end:
                continue

            for vtype in eligible:
                if vtype not in root.vehicle_types:
                    raise ValueError(f"Campus route {campus_route_key}: unknown vtype {vtype!r}")
                vph = self._campus_flow_vph(campus_route_key, band_id, vtype)
                if vph <= 0:
                    continue
                vt = root.vehicle_types[vtype]
                rng = np.random.default_rng(
                    self.run_seed + hash((campus_route_key, band_id, vtype, "camp")) % (2**32),
                )
                fid = _sanitize_xml_id(f"{self.run_id}_campus_{campus_route_key}_{band_id}_{vtype}")
                flow_el = ET.SubElement(
                    parent,
                    "flow",
                    {
                        "id": fid,
                        "type": vtype,
                        "route": rid,
                        "begin": str(begin),
                        "end": str(end),
                        "vehsPerHour": f"{vph:.6f}".rstrip("0").rstrip("."),
                    },
                )
                if dropoff_stop:
                    ET.SubElement(
                        flow_el,
                        "stop",
                        {"busStop": dropoff_stop, "duration": str(round(_sample_dwell_seconds(vt, rng), 2))},
                    )

    def _copy_bus_stop_authoritative(self, dest: Path) -> None:
        src = self.project_root / "sumo_assets" / "bus_stop.add.xml"
        if not src.is_file():
            raise ValueError(f"Authoritative bus_stop.add.xml not found: {src}")
        shutil.copy2(src, dest)
        logger.info("Copied authoritative bus_stop.add.xml to %s", dest)

    def _write_vss(self, path: Path, root: CorridorConfigRoot) -> None:
        additional = ET.Element(
            "additional",
            {
                "xmlns:xsi": ROUTES_NS,
                "xsi:noNamespaceSchemaLocation": ADDITIONAL_SCHEMA,
            },
        )
        edges_all = self._bottleneck_corridor_vss_edges(root)
        lane_ids_by_edge = self._lane_ids_by_edge(edges_all) if edges_all else {}
        if self._enable_bottleneck_corridor_vss and edges_all:
            self._write_vss_bottleneck_schedule(additional, root, edges_all, lane_ids_by_edge)
        else:
            self._write_vss_legacy_fixed(additional, root, lane_ids_by_edge)
        tree = ET.ElementTree(additional)
        ET.indent(tree, space="  ")
        path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(additional, encoding="unicode"),
            encoding="utf-8",
        )

    @staticmethod
    def _bottleneck_corridor_vss_edges(root: CorridorConfigRoot) -> list[str]:
        return list(RouteBuilder._bottleneck_edge_direction_map(root).keys())

    @staticmethod
    def _bottleneck_edge_direction_map(root: CorridorConfigRoot) -> dict[str, str]:
        bc = root.bottleneck_corridor_vss
        if not isinstance(bc, dict):
            return {}
        raw = bc.get("edges_by_direction")
        if not isinstance(raw, dict):
            return {}
        out: dict[str, str] = {}
        for dir_key, edges in raw.items():
            if not isinstance(edges, list):
                continue
            dk = str(dir_key).strip()
            if not dk:
                continue
            for e in edges:
                es = str(e).strip()
                if es and es not in out:
                    out[es] = dk
        for vb in root.vss_bottlenecks.values():
            es = str(vb.edge).strip()
            if es and es not in out:
                for dir_key, edges in raw.items():
                    if isinstance(edges, list) and es in [str(x).strip() for x in edges]:
                        out[es] = str(dir_key).strip()
                        break
                if es not in out:
                    out[es] = ""
        return out

    @staticmethod
    def _bottleneck_speed_kmh(
        bc: dict[str, Any],
        direction: str,
        band_id: str,
    ) -> float:
        default_kmh = float(bc.get("default_speed_kmh", 50) or 50)
        speed_by_band = bc.get("speed_kmh_by_band")
        if not isinstance(speed_by_band, dict):
            return default_kmh
        if direction:
            per_dir = speed_by_band.get(direction)
            if isinstance(per_dir, dict):
                val = per_dir.get(band_id, default_kmh)
                return float(val) if val is not None else default_kmh
        band_val = speed_by_band.get(band_id)
        if isinstance(band_val, (int, float)):
            return float(band_val)
        return default_kmh

    @staticmethod
    def _kmh_to_ms(kmh: float) -> float:
        return float(kmh) / 3.6

    def _lane_ids_by_edge(self, edges: list[str]) -> dict[str, list[str]]:
        """
        Map edge id -> lane ids from map.net.xml.

        Why: SUMO VSS applies only to the listed lanes. If we use only ``edge_0``,
        vehicles traveling on other lanes will ignore the bottleneck schedule.
        """
        if not edges:
            return {}
        wanted = set(edges)
        out: dict[str, list[str]] = {}
        try:
            for _ev, el in ET.iterparse(self._net_path(), events=("end",)):
                # Important: do NOT clear lane elements here. If we clear them on their
                # end-event, they will be removed before the parent <edge> end-event,
                # and edge.findall("lane") would return empty.
                if el.tag != "edge":
                    continue
                eid = el.get("id")
                if not eid or eid not in wanted:
                    el.clear()
                    continue
                lane_ids = [ln.get("id") for ln in el.findall("lane") if ln.get("id")]
                if lane_ids:
                    out[eid] = lane_ids
                el.clear()
        except OSError:
            return {}
        return out

    def _write_vss_legacy_fixed(
        self,
        additional: ET.Element,
        root: CorridorConfigRoot,
        lane_ids_by_edge: dict[str, list[str]] | None = None,
    ) -> None:
        lane_map = lane_ids_by_edge or {}
        for vss_id, vb in root.vss_bottlenecks.items():
            lanes = lane_map.get(vb.edge) or [f"{vb.edge}_0"]
            vss_el = ET.SubElement(
                additional,
                "variableSpeedSign",
                id=vss_id,
                lanes=" ".join(lanes),
            )
            ET.SubElement(
                vss_el,
                "step",
                {"time": "0", "speed": "13.89"},
            )

    def _write_vss_bottleneck_schedule(
        self,
        additional: ET.Element,
        root: CorridorConfigRoot,
        edges: list[str],
        lane_ids_by_edge: dict[str, list[str]] | None = None,
    ) -> None:
        if not edges:
            return
        lane_map = lane_ids_by_edge or {}

        bc = root.bottleneck_corridor_vss
        if not isinstance(bc, dict):
            bc = {}
        edge_direction = self._bottleneck_edge_direction_map(root)

        for i, edge in enumerate(edges):
            vss_id = _sanitize_xml_id(f"vss_bn_{i}_{edge.replace('#', '_').replace('-', 'm')}")
            lanes = lane_map.get(edge) or [f"{edge}_0"]
            vss_el = ET.SubElement(
                additional,
                "variableSpeedSign",
                id=vss_id,
                lanes=" ".join(lanes),
            )
            direction = edge_direction.get(edge, "")
            for band_id in ORDERED_BAND_IDS:
                tb = root.time_bands.get(band_id)
                if tb is None:
                    continue
                kmh = self._bottleneck_speed_kmh(bc, direction, band_id)
                spd = self._kmh_to_ms(kmh)
                ET.SubElement(
                    vss_el,
                    "step",
                    {
                        "time": str(int(tb.begin)),
                        "speed": f"{spd:.6f}".rstrip("0").rstrip("."),
                    },
                )


def _demo_demand_volumes() -> dict[str, Any]:
    """Sparse demo for CLI; real runs use scenario demand JSON."""
    return {
        "corridor_private": {
            "priv_talamban_to_center": {
                "peak_1": {"veh_passenger": 120.0},
            },
        },
    }


def _cli() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Build SUMO route XML and related artifacts.")
    parser.add_argument("--scenario", required=True, help="Scenario id (e.g. base_peak_1)")
    parser.add_argument("--seed", type=int, default=42, help="Run seed for dwell sampling")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory (default: <project>/data/generated)",
    )
    parser.add_argument(
        "--demo-demand",
        action="store_true",
        help="Sparse demo only (peak_1 private corridor). Ignores config/demand/*.json.",
    )
    parser.add_argument(
        "--demand-persons",
        action="store_true",
        help="Include demand layer 4 (pedestrian <person>/<walk>) merged into main .rou.xml.",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent.parent
    out = args.output_dir or (root / "data" / "generated")
    demand_volumes = _demo_demand_volumes()
    if not args.demo_demand:
        from sim.builder.demand_parser import (
            build_corridor_private_demand_volumes,
            scenario_has_demand_json,
        )

        if scenario_has_demand_json(root, args.scenario):
            demand_volumes = build_corridor_private_demand_volumes(root, args.scenario)

    rb = RouteBuilder(
        scenario_id=args.scenario,
        run_seed=args.seed,
        demand_volumes=demand_volumes,
        output_dir=out,
        project_root=root,
    )
    try:
        paths = rb.build()
    except ValueError as e:
        logger.error("%s", e)
        return 1

    if not args.demo_demand:
        from sim.builder.demand_parser import DemandParser, scenario_has_demand_json

        if scenario_has_demand_json(root, args.scenario):
            supp_xml = DemandParser(project_root=root).build_supplement_routes_xml(
                args.scenario,
                args.seed,
                include_persons=args.demand_persons,
            )
            if supp_xml:
                supp_path = out / f"{rb.run_id}_demand_supplement.rou.xml"
                supp_path.write_text(supp_xml, encoding="utf-8")
                _merge_supplement_into_main_route_file(paths["rou_xml_path"], supp_path)

    print("Generated:")
    for k, v in paths.items():
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
