"""Load and validate corridor_config.json with Pydantic v2 models."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Literal, Optional, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ORDERED_BAND_IDS: list[str] = [
    "offpeak_1",
    "normal_1",
    "peak_1",
    "normal_2",
    "normal_3",
    "peak_2",
    "offpeak_2",
]


def _strip_meta_keys(d: dict[str, Any]) -> dict[str, Any]:
    """Remove underscore-prefixed documentation keys from a mapping."""
    return {k: v for k, v in d.items() if not str(k).startswith("_")}


class TimeBand(BaseModel):
    """Operational time band (seconds from simulation midnight)."""

    model_config = ConfigDict(extra="allow")

    begin: int
    end: int
    period: str
    level: str
    wall_clock: str
    step_length: float
    school_open: bool


class BusStopConfig(BaseModel):
    """Static bus stop definition (aligned with bus_stop.add.xml)."""

    model_config = ConfigDict(extra="allow")

    edge: str
    lane: int
    position: float
    length: float
    friendly_name: str
    stop_type: Literal["primary", "conditional", "conditional_dual"]
    active_start: int = Field(default=0, description="Seconds; default if omitted in JSON.")
    active_end: int = Field(default=82800, description="Seconds; default if omitted in JSON.")
    inactive_reason: Optional[str] = None
    overflow_to: Optional[str] = None
    overflow_trigger: Optional[str] = None
    overflow_threshold: Optional[int] = None
    primary_window: Optional[dict[str, Any]] = None
    primary_window_2: Optional[dict[str, Any]] = None
    overflow_window: Optional[dict[str, Any]] = None
    overflow_for: Optional[str] = None
    traci_managed: bool = False


class VehicleTypeConfig(BaseModel):
    """SUMO vehicle type parameters."""

    model_config = ConfigDict(extra="allow")

    sigma: float
    impatience: float
    dwell_seconds: tuple[int, int]
    stochastic_stop_probability: float
    length: float
    min_gap: float
    accel: float
    decel: float
    max_speed: float
    vclass: str
    pcu: float
    demand_share_pct: int

    @field_validator("dwell_seconds", mode="before")
    @classmethod
    def _dwell_as_tuple(cls, v: Any) -> Any:
        if isinstance(v, (list, tuple)) and len(v) == 2:
            return (int(v[0]), int(v[1]))
        return v


class VtypeVariant(BaseModel):
    """Inner-lane or other variant overrides."""

    model_config = ConfigDict(extra="allow")

    based_on: str
    sigma: float
    impatience: float


class MacroZone(BaseModel):
    """Macroscopic zone along the corridor."""

    model_config = ConfigDict(extra="allow")

    label: str
    corridor_edges: list[str]
    taz_ids: list[str]
    entry_edge_southbound: Optional[str] = None
    exit_edge_northbound: Optional[str] = None
    entry_edge_northbound: Optional[str] = None
    exit_edge_southbound: Optional[str] = None
    entry_edge: Optional[str] = None
    exit_edge: Optional[str] = None


class VssBottleneck(BaseModel):
    """VSS / analytical bottleneck anchor."""

    model_config = ConfigDict(extra="allow")

    edge: str
    to_junction: str
    direction: str
    description: str


class TrafficControl(BaseModel):
    """TraCI-enforced lane or turn control."""

    model_config = ConfigDict(extra="allow")

    type: Literal["turn_restriction", "lane_access"]
    description: str
    edge: Optional[str] = None
    lane_index: Optional[int] = None
    edge_from: Optional[str] = None
    edge_to_blocked: Optional[str] = None
    edge_to_allowed: Optional[str] = None
    restriction: Optional[str] = None
    active_start: int
    active_end: int
    active_wall_clock: str = ""
    enforce_vtypes: Optional[list[str]] = None
    allowed_vtypes: Optional[list[str]] = None
    traci_method: Optional[str] = None


class TazStateMachineEntry(BaseModel):
    """TAZ source/sink mode schedule."""

    model_config = ConfigDict(extra="allow")

    label: str
    default_mode: str
    transitions: list[dict[str, Any]]
    campus_balance: Optional[dict[str, Any]] = None
    linked_to: Optional[str] = None
    link_type: Optional[str] = None


class PuvRoute(BaseModel):
    """PUV corridor route (XML + demand)."""

    model_config = ConfigDict(extra="allow")

    label: str
    direction: str
    from_zone: str
    to_zone: str
    status: Literal["active", "placeholder"]
    eligible_vtypes: list[str]
    edges: list[str]
    edges_usc_gate: Optional[list[str]] = None
    prepend_edges: Optional[list[str]] = None
    append_edges: Optional[list[str]] = None
    keep_first_last_stops: bool = False
    stochastic_stop_probability_multiplier: float = 1.0
    vtype_variant_mix: Optional[dict[str, Any]] = None
    bus_stops: Optional[list[str]] = None
    stop_schedule: Optional[dict[str, list[str]]] = None
    overflow_rules: Optional[dict[str, Any]] = None
    frequency_per_hour: dict[str, dict[str, int]]

    @model_validator(mode="after")
    def _bus_stops_xor_stop_schedule(self) -> Self:
        if self.bus_stops is not None and self.stop_schedule is not None:
            raise ValueError(
                f"Route {self.label!r}: specify only one of bus_stops or stop_schedule, not both.",
            )
        return self


class PrivateCorridorRoute(BaseModel):
    """Private (non-PUV) corridor demand route definition."""

    model_config = ConfigDict(extra="allow")

    id: str
    from_zone: str
    to_zone: str
    routing: Literal["edge", "taz", "fixed_edges"]
    from_edge: Optional[str] = None
    to_edge: Optional[str] = None
    from_taz: Optional[str] = None
    to_taz: Optional[str] = None
    edges: Optional[list[str]] = None
    eligible_vtypes: list[str]
    demand_source: dict[str, Any]

    @model_validator(mode="after")
    def _routing_fields(self) -> Self:
        if self.routing == "fixed_edges":
            if not self.edges:
                raise ValueError(
                    f"Private route {self.id!r}: fixed_edges routing requires a non-empty edges list.",
                )
        elif self.routing == "edge":
            if not self.from_edge or not self.to_edge:
                raise ValueError(
                    f"Private route {self.id!r}: edge routing requires from_edge and to_edge.",
                )
        return self


class GapOutDetectorGroup(BaseModel):
    """E2 ids for opposing approach bundles at one TLS (E1 via e2→e1 prefix)."""

    model_config = ConfigDict(extra="allow")

    group_a_e2: list[str] = Field(default_factory=list)
    group_b_e2: list[str] = Field(default_factory=list)


class ActuatedTlsOverrides(BaseModel):
    """Per-TLS actuated tuning (optional; defaults match global controller_config)."""

    model_config = ConfigDict(extra="allow")

    max_green: float | None = None
    min_green: float | None = None
    per_group_gap_out: bool = False
    queue_priority_mode: str = Field(
        default="legacy_4phase",
        description=(
            "legacy_4phase: NS/EW skip on 4-phase TLS; "
            "gate2_main_b: USC Gate 2 main-road B priority; "
            "off: disable queue-priority phase skips."
        ),
    )


class TlsDetectorGroup(BaseModel):
    """Detector roles for one study TLS (see docs/ACTUATED_FIXED_BASELINE_SPEC.md)."""

    model_config = ConfigDict(extra="allow")

    label: str = ""
    gap_out: GapOutDetectorGroup = Field(default_factory=GapOutDetectorGroup)
    actuated: ActuatedTlsOverrides = Field(default_factory=ActuatedTlsOverrides)
    kpi_only_e1: list[str] = Field(default_factory=list)
    kpi_only: list[str] = Field(default_factory=list)
    kpi_upstream: list[str] = Field(default_factory=list)
    campus_entry: list[str] = Field(default_factory=list)
    overflow_reroute: list[str] = Field(default_factory=list)


class SignalControlConfig(BaseModel):
    """TLS / junction ids and detector grouping for algorithms 1–3."""

    model_config = ConfigDict(extra="allow")

    adaptive_tls_junction_ids: list[str] = Field(
        default_factory=list,
        description="Traffic-light ids for ActuatedGapOut / future PPO union discovery.",
    )
    detector_groups: dict[str, TlsDetectorGroup] = Field(
        default_factory=dict,
        description="Study TLS ids → gap-out and KPI detector roles (authoritative for alg. 1/2).",
    )


class PersonDemand(BaseModel):
    """Person / public transport demand settings."""

    model_config = ConfigDict(extra="allow")

    modes: str
    depart_distribution: str
    depart_jitter_fraction: float
    persons_per_puv_trip: dict[str, Any]
    alignment: dict[str, Any]
    taz_to_stop_mapping: dict[str, str]
    school_person_demand: dict[str, Any]
    bottleneck_junction: dict[str, Any]
    person_sources: dict[str, Any]


class CorridorConfigRoot(BaseModel):
    """Full corridor_config.json — single source of truth."""

    model_config = ConfigDict(extra="allow")

    seed: int = 42
    time_windows: dict[str, Any] = Field(default_factory=dict)
    time_bands: dict[str, TimeBand]
    vehicle_types: dict[str, VehicleTypeConfig]
    vtype_variants: dict[str, VtypeVariant]
    bus_stops: dict[str, BusStopConfig]
    macro_zones: dict[str, MacroZone]
    vss_bottlenecks: dict[str, VssBottleneck]
    traffic_controls: dict[str, TrafficControl]
    taz_state_machine: dict[str, TazStateMachineEntry]
    puv_routes: dict[str, PuvRoute]
    private_routes: dict[str, Any] = Field(default_factory=dict)
    turning_movement_demand: dict[str, Any] = Field(default_factory=dict)
    signal_control: Optional[SignalControlConfig] = None
    person_demand: PersonDemand
    bottleneck_corridor_vss: Optional[dict[str, Any]] = None

    @model_validator(mode="before")
    @classmethod
    def _prepare_raw(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        for key in ("bus_stops", "traffic_controls", "taz_state_machine"):
            if key in out and isinstance(out[key], dict):
                out[key] = _strip_meta_keys(out[key])
        if "person_demand" in out and isinstance(out["person_demand"], dict):
            pd = dict(out["person_demand"])
            if "taz_to_stop_mapping" in pd and isinstance(pd["taz_to_stop_mapping"], dict):
                pd["taz_to_stop_mapping"] = _strip_meta_keys(pd["taz_to_stop_mapping"])
            out["person_demand"] = pd
        return out


class ConfigParser:
    """
    Loads ``config/corridor_config.json`` (from project root) and exposes typed accessors.

    Parsed data and derived lists are cached on first use.
    """

    def __init__(
        self,
        config_path: Path | None = None,
        project_root: Path | None = None,
    ) -> None:
        self._project_root = project_root or Path(__file__).resolve().parent.parent.parent
        self._config_path = config_path or self._project_root / "config" / "corridor_config.json"
        self._stochastic_path = self._project_root / "config" / "stochastic_stops.json"

        self._root: CorridorConfigRoot | None = None
        self._stochastic_stop_config: dict[str, Any] | None = None
        self._corridor_routes: list[PrivateCorridorRoute] | None = None
        self._full_corridor_edges: list[str] | None = None

    def _load_json(self, path: Path) -> Any:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise ValueError(f"Cannot read config file {path}: {e}") from e
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON in {path}: {e}") from e

    def _ensure_loaded(self) -> CorridorConfigRoot:
        if self._root is None:
            raw = self._load_json(self._config_path)
            try:
                self._root = CorridorConfigRoot.model_validate(raw)
            except Exception as e:
                raise ValueError(
                    f"corridor_config.json failed validation ({self._config_path}): {e}",
                ) from e
        return self._root

    def load(self) -> CorridorConfigRoot:
        """Parse and cache ``corridor_config.json``; returns the validated root model."""
        return self._ensure_loaded()

    def _ensure_stochastic(self) -> dict[str, Any]:
        if self._stochastic_stop_config is None:
            raw = self._load_json(self._stochastic_path)
            if not isinstance(raw, dict):
                raise ValueError(f"Expected object in {self._stochastic_path}")
            self._stochastic_stop_config = raw
        return self._stochastic_stop_config

    def _ensure_corridor_routes(self) -> list[PrivateCorridorRoute]:
        if self._corridor_routes is None:
            root = self._ensure_loaded()
            pr = root.private_routes.get("corridor_main")
            if pr is None:
                self._corridor_routes = []
            elif not isinstance(pr, list):
                raise ValueError("private_routes.corridor_main must be a list")
            else:
                self._corridor_routes = [
                    PrivateCorridorRoute.model_validate(item) for item in pr
                ]
        return self._corridor_routes

    def _ensure_full_edges(self) -> list[str]:
        if self._full_corridor_edges is None:
            seen: dict[str, None] = {}
            for route in self._ensure_loaded().puv_routes.values():
                for e in route.edges:
                    if e not in seen:
                        seen[e] = None
            self._full_corridor_edges = list(seen.keys())
        return self._full_corridor_edges

    def get_time_band(self, band_id: str) -> TimeBand:
        root = self._ensure_loaded()
        if band_id not in root.time_bands:
            raise ValueError(f"Unknown time band: {band_id!r}")
        return root.time_bands[band_id]

    def get_all_band_ids(self) -> list[str]:
        self._ensure_loaded()
        return list(ORDERED_BAND_IDS)

    def get_bus_stop(self, stop_id: str) -> BusStopConfig:
        root = self._ensure_loaded()
        if stop_id not in root.bus_stops:
            raise ValueError(f"Unknown bus stop: {stop_id!r}")
        return root.bus_stops[stop_id]

    def get_all_bus_stops(self) -> dict[str, BusStopConfig]:
        return dict(self._ensure_loaded().bus_stops)

    def is_stop_active(self, stop_id: str, sim_time: float) -> bool:
        bs = self.get_bus_stop(stop_id)
        return float(bs.active_start) <= sim_time <= float(bs.active_end)

    def get_vehicle_type(self, vtype_id: str) -> VehicleTypeConfig:
        root = self._ensure_loaded()
        if vtype_id not in root.vehicle_types:
            raise ValueError(f"Unknown vehicle type: {vtype_id!r}")
        return root.vehicle_types[vtype_id]

    def get_vtype_variant(self, variant_id: str) -> VtypeVariant:
        root = self._ensure_loaded()
        if variant_id not in root.vtype_variants:
            raise ValueError(f"Unknown vtype variant: {variant_id!r}")
        return root.vtype_variants[variant_id]

    def get_puv_route(self, route_id: str) -> PuvRoute:
        root = self._ensure_loaded()
        if route_id not in root.puv_routes:
            raise ValueError(f"Unknown PUV route: {route_id!r}")
        return root.puv_routes[route_id]

    def get_all_puv_route_ids(self) -> list[str]:
        return [
            rid
            for rid, r in self._ensure_loaded().puv_routes.items()
            if r.status != "placeholder"
        ]

    def get_active_puv_route_ids(self) -> list[str]:
        return [
            rid
            for rid, r in self._ensure_loaded().puv_routes.items()
            if r.status == "active"
        ]

    def get_stops_for_band(self, route_id: str, band_id: str) -> list[str]:
        route = self.get_puv_route(route_id)
        if route.stop_schedule is not None:
            if band_id not in route.stop_schedule:
                raise ValueError(
                    f"Route {route_id!r} has no stop_schedule entry for band {band_id!r}",
                )
            return list(route.stop_schedule[band_id])
        if route.bus_stops is not None:
            return list(route.bus_stops)
        return []

    def get_overflow_rule(self, route_id: str, stop_id: str) -> Optional[dict[str, Any]]:
        route = self.get_puv_route(route_id)
        if route.overflow_rules is None:
            return None
        rule = route.overflow_rules.get(stop_id)
        return dict(rule) if isinstance(rule, dict) else None

    def get_frequency(self, route_id: str, band_id: str) -> dict[str, int]:
        route = self.get_puv_route(route_id)
        if band_id not in route.frequency_per_hour:
            raise ValueError(
                f"Route {route_id!r} has no frequency_per_hour for band {band_id!r}",
            )
        return dict(route.frequency_per_hour[band_id])

    def get_corridor_routes(self) -> list[PrivateCorridorRoute]:
        return list(self._ensure_corridor_routes())

    def get_macro_zone(self, zone_name: str) -> MacroZone:
        root = self._ensure_loaded()
        if zone_name not in root.macro_zones:
            raise ValueError(f"Unknown macro zone: {zone_name!r}")
        return root.macro_zones[zone_name]

    def get_taz_ids_for_zone(self, zone_name: str) -> list[str]:
        return list(self.get_macro_zone(zone_name).taz_ids)

    def get_traffic_controls(self) -> dict[str, TrafficControl]:
        return dict(self._ensure_loaded().traffic_controls)

    def get_taz_state_machine(self) -> dict[str, TazStateMachineEntry]:
        return dict(self._ensure_loaded().taz_state_machine)

    def get_person_demand(self) -> PersonDemand:
        return self._ensure_loaded().person_demand

    def get_adaptive_tls_junction_ids(self) -> list[str]:
        """TLS ids for algorithm 2 (actuated gap-out) and 3 (PPO); same list until PPO diverges."""
        sc = self._ensure_loaded().signal_control
        if sc is None:
            return []
        return list(sc.adaptive_tls_junction_ids)

    def get_ppo_tls_junction_ids(self) -> list[str]:
        """Reserved for PPO (algorithm 3); currently identical to get_adaptive_tls_junction_ids()."""
        return list(self.get_adaptive_tls_junction_ids())

    def get_detector_groups(self) -> dict[str, TlsDetectorGroup]:
        """Study TLS → detector roles from signal_control.detector_groups."""
        sc = self._ensure_loaded().signal_control
        if sc is None or not sc.detector_groups:
            raise ValueError(
                "corridor_config.json signal_control.detector_groups is missing or empty.",
            )
        return dict(sc.detector_groups)

    def get_study_tls_junction_ids(self) -> list[str]:
        """Sorted TLS ids for the four-junction fixed/actuated baseline comparison."""
        return sorted(self.get_detector_groups().keys())

    def get_fixed_time_tls_exclusions(self) -> list[str]:
        """
        Legacy: Algorithm 1 no longer excludes adaptive TLS (net-only timing on all study TLS).

        Returns an empty list; kept for callers that still invoke this accessor.
        """
        return []

    def get_stochastic_stop_config(self) -> dict[str, Any]:
        return dict(self._ensure_stochastic())

    def get_bus_stop_boarding_config(self) -> dict[str, Any]:
        """``person_demand.bus_stop_boarding`` from corridor_config (empty if absent)."""
        pd = self._ensure_loaded().person_demand
        raw = pd.model_dump() if hasattr(pd, "model_dump") else {}
        bsb = raw.get("bus_stop_boarding")
        return dict(bsb) if isinstance(bsb, dict) else {}

    def get_current_band(self, sim_time: float) -> str:
        for band_id in ORDERED_BAND_IDS:
            tb = self.get_time_band(band_id)
            if tb.begin <= sim_time <= tb.end:
                return band_id
        raise ValueError(
            f"sim_time={sim_time} is not inside any configured time band "
            f"(check gaps between bands in corridor_config.json).",
        )

    def get_full_corridor_edges(self) -> list[str]:
        return list(self._ensure_full_edges())


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Load and validate corridor_config.json")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to corridor_config.json (default: <project>/config/corridor_config.json)",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent.parent
    cp = ConfigParser(config_path=args.config, project_root=root)
    try:
        r = cp.load()
    except ValueError as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print("corridor_config.json: OK")
    print(f"  seed={r.seed}, time_bands={len(r.time_bands)}, bus_stops={len(r.bus_stops)}")
    print(f"  puv_routes={len(r.puv_routes)}, active_ids={cp.get_active_puv_route_ids()}")
    print(f"  corridor private routes={len(cp.get_corridor_routes())}")
    print(f"  full corridor edges (unique)={len(cp.get_full_corridor_edges())}")
    try:
        sc = cp.get_stochastic_stop_config()
        print(f"  stochastic_stops.json keys={len(sc)}")
    except ValueError as e:
        print(f"  stochastic_stops: FAIL ({e})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
