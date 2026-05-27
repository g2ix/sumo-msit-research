"""
Compare ``corridor_config`` + demand JSON **intent** to values emitted in ``*.rou.xml``.

- **Private corridor** ``<flow>`` ids: ``{run_id}_{route_id}_{band_id}_{vtype}``
- **Campus** ``<flow>`` ids: ``{run_id}_campus_{campus_key}_{band_id}_{vtype}``
- **PUV** uses ``<vehicle>`` with ``{run_id}_{route_id}_{band_id}_puv_{i}`` — effective veh/h
  = count / band_hours (builder uses rounded counts + stratified departs).

``demand_volumes['corridor_private']`` stores raw veh/h; RouteBuilder applies
``demand_multiplier`` once (see ``build_corridor_private_demand_volumes``).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from sim.builder.config_parser import ORDERED_BAND_IDS, ConfigParser
from sim.builder.demand_parser import (
    _load_scenario_demand_multiplier,
    build_corridor_private_demand_volumes,
    load_puv_frequency_multipliers,
    puv_frequency_scale,
)
from sim.builder.route_builder import _expand_puv_family_splits


def _local_tag(el: ET.Element) -> str:
    t = el.tag
    return t.rsplit("}", 1)[-1] if "}" in t else t


def _parse_private_flow_id(
    fid: str,
    run_id: str,
    bands: list[str],
) -> tuple[str, str, str] | None:
    """Return (route_id, band_id, vtype) for private corridor flows."""
    p = f"{run_id}_"
    if not fid.startswith(p):
        return None
    rest = fid[len(p) :]
    if "_campus_" in fid:
        return None
    m = re.match(r"^(.+)_(veh_\w+)$", rest)
    if not m:
        return None
    left, vt = m.group(1), m.group(2)
    for b in sorted(bands, key=len, reverse=True):
        suf = f"_{b}"
        if left.endswith(suf):
            rid = left[: -len(suf)]
            if rid.startswith("campus_"):
                return None
            return rid, b, vt
    return None


def _parse_campus_flow_id(
    fid: str,
    run_id: str,
    bands: list[str],
) -> tuple[str, str, str] | None:
    p = f"{run_id}_campus_"
    if not fid.startswith(p):
        return None
    rest = fid[len(p) :]
    m = re.match(r"^(.+)_(veh_\w+)$", rest)
    if not m:
        return None
    left, vt = m.group(1), m.group(2)
    for b in sorted(bands, key=len, reverse=True):
        suf = f"_{b}"
        if left.endswith(suf):
            ckey = left[: -len(suf)]
            return ckey, b, vt
    return None


def _parse_puv_vehicle_id(
    vid: str,
    run_id: str,
    bands: list[str],
) -> tuple[str, str] | None:
    if not vid.startswith(run_id + "_"):
        return None
    if "_puv_" not in vid:
        return None
    rest = vid[len(run_id) + 1 :]
    left, _idx = rest.rsplit("_puv_", 1)
    for b in sorted(bands, key=len, reverse=True):
        suf = f"_{b}"
        if left.endswith(suf):
            route_id = left[: -len(suf)]
            return route_id, b
    return None


def _expected_private_vph(
    project_root: Path,
    scenario_id: str,
    route_id: str,
    band_id: str,
    vtype: str,
) -> float:
    dv = build_corridor_private_demand_volumes(project_root, scenario_id)
    cp = dv.get("corridor_private", {})
    if not isinstance(cp, dict):
        return 0.0
    r = cp.get(route_id, {})
    if not isinstance(r, dict):
        return 0.0
    b = r.get(band_id, {})
    if not isinstance(b, dict):
        return 0.0
    raw = float(b.get(vtype, 0) or 0)
    mult = _load_scenario_demand_multiplier(project_root, scenario_id)
    return raw * mult


def _expected_campus_vph(
    cp: ConfigParser,
    project_root: Path,
    scenario_id: str,
    campus_key: str,
    band_id: str,
    vtype: str,
) -> float:
    """Mirror RouteBuilder._campus_flow_vph (turning_movement + overrides; × demand_multiplier)."""
    from sim.builder.route_builder import RouteBuilder

    dv = build_corridor_private_demand_volumes(project_root, scenario_id)
    mult = _load_scenario_demand_multiplier(project_root, scenario_id)
    rb = RouteBuilder(
        scenario_id=scenario_id,
        run_seed=0,
        demand_volumes=dv,
        output_dir=project_root / "data" / "generated",
        project_root=project_root,
    )
    return rb._campus_flow_vph(campus_key, band_id, vtype)


def _config_puv_total_vph(
    cfg: Any,
    route_id: str,
    band_id: str,
    *,
    frequency_scale: float = 1.0,
) -> float:
    pr = cfg.puv_routes.get(route_id)
    if pr is None or pr.status != "active":
        return 0.0
    splits = _expand_puv_family_splits(
        pr,
        band_id,
        cfg,
        frequency_scale=frequency_scale,
    )
    return float(sum(v for _, v in splits))


def analyze(
    project_root: Path,
    scenario_id: str,
    seed: int,
    rou_path: Path | None = None,
) -> dict[str, Any]:
    run_id = f"{scenario_id}_{seed}"
    if rou_path is None:
        rou_path = project_root / "data" / "generated" / f"{run_id}.rou.xml"
    if not rou_path.is_file():
        raise FileNotFoundError(f"Route file not found: {rou_path}")

    cp = ConfigParser(project_root=project_root)
    cfg = cp.load()
    bands = list(ORDERED_BAND_IDS)
    puv_global, puv_by_band = load_puv_frequency_multipliers(project_root, scenario_id)

    rows: list[dict[str, Any]] = []
    tree = ET.parse(rou_path)
    root = tree.getroot()

    # --- Flows (private + campus)
    for el in root.iter():
        if _local_tag(el) != "flow":
            continue
        fid = el.get("id") or ""
        vph_s = el.get("vehsPerHour") or "0"
        begin = float(el.get("begin") or 0)
        end = float(el.get("end") or 0)
        vtype = el.get("type") or ""
        try:
            vph_rou = float(vph_s)
        except ValueError:
            vph_rou = 0.0
        dur_h = max(0.0, end - begin) / 3600.0
        total_veh = vph_rou * dur_h

        pr = _parse_private_flow_id(fid, run_id, bands)
        if pr is not None:
            route_id, band_id, vt = pr
            exp = _expected_private_vph(project_root, scenario_id, route_id, band_id, vt)
            rows.append(
                {
                    "kind": "private_flow",
                    "route_id": route_id,
                    "band_id": band_id,
                    "vtype": vt,
                    "config_vph": round(exp, 6),
                    "rou_vph": round(vph_rou, 6),
                    "delta_vph": round(vph_rou - exp, 6),
                    "begin": begin,
                    "end": end,
                    "band_hours": round(dur_h, 6),
                    "expected_total_vehicles": round(exp * dur_h, 4),
                    "rou_total_vehicles": round(total_veh, 4),
                },
            )
            continue

        cr = _parse_campus_flow_id(fid, run_id, bands)
        if cr is not None:
            ckey, band_id, vt = cr
            exp = _expected_campus_vph(cp, project_root, scenario_id, ckey, band_id, vtype)
            rows.append(
                {
                    "kind": "campus_flow",
                    "route_id": ckey,
                    "band_id": band_id,
                    "vtype": vtype,
                    "config_vph": round(exp, 6),
                    "rou_vph": round(vph_rou, 6),
                    "delta_vph": round(vph_rou - exp, 6),
                    "begin": begin,
                    "end": end,
                    "band_hours": round(dur_h, 6),
                    "expected_total_vehicles": round(exp * dur_h, 4),
                    "rou_total_vehicles": round(total_veh, 4),
                },
            )

    # --- PUV vehicles (merged stream)
    puv_counts: dict[tuple[str, str], int] = {}
    for el in root.iter():
        if _local_tag(el) != "vehicle":
            continue
        vid = el.get("id") or ""
        parsed = _parse_puv_vehicle_id(vid, run_id, bands)
        if parsed is None:
            continue
        route_id, band_id = parsed
        puv_counts[(route_id, band_id)] = puv_counts.get((route_id, band_id), 0) + 1

    for (route_id, band_id), n in sorted(puv_counts.items()):
        tb = cfg.time_bands.get(band_id)
        if tb is None:
            continue
        begin_f = float(tb.begin)
        end_f = float(tb.end)
        dur_h = max(0.0, end_f - begin_f) / 3600.0
        puv_scale = puv_frequency_scale(puv_global, puv_by_band, band_id)
        cfg_vph = _config_puv_total_vph(
            cfg,
            route_id,
            band_id,
            frequency_scale=puv_scale,
        )
        eff_vph = (n / dur_h) if dur_h > 0 else 0.0
        rows.append(
            {
                "kind": "puv_merged",
                "route_id": route_id,
                "band_id": band_id,
                "vtype": "(merged_puv_family)",
                "config_vph": round(cfg_vph, 6),
                "rou_vph": round(eff_vph, 6),
                "delta_vph": round(eff_vph - cfg_vph, 6),
                "begin": begin_f,
                "end": end_f,
                "band_hours": round(dur_h, 6),
                "expected_total_vehicles": round(cfg_vph * dur_h, 4),
                "rou_total_vehicles": float(n),
            },
        )

    # --- Per-band rollups (private + campus flows only; PUV separate)
    by_band: dict[str, dict[str, float]] = {}
    for r in rows:
        if r["kind"] == "puv_merged":
            continue
        b = r["band_id"]
        slot = by_band.setdefault(b, {"config_veh": 0.0, "rou_veh": 0.0})
        slot["config_veh"] += r["expected_total_vehicles"]
        slot["rou_veh"] += r["rou_total_vehicles"]

    return {
        "scenario_id": scenario_id,
        "seed": seed,
        "run_id": run_id,
        "rou_xml": str(rou_path.resolve()),
        "demand_multiplier": _load_scenario_demand_multiplier(project_root, scenario_id),
        "puv_frequency_multiplier": puv_global,
        "puv_frequency_multiplier_by_band": puv_by_band,
        "rows": rows,
        "rollup_by_band_flows": {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in sorted(by_band.items())},
    }


def _write_csv(rows: list[dict[str, Any]], path: Path) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def _cli() -> int:
    ap = argparse.ArgumentParser(
        description="Compare corridor demand to generated .rou.xml flows.",
    )
    ap.add_argument("--scenario", default="base_peak_1")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--project-root", type=Path, default=None)
    ap.add_argument("--rou", type=Path, default=None)
    ap.add_argument("--output-dir", type=Path, default=None)
    args = ap.parse_args()
    root = args.project_root or Path(__file__).resolve().parent.parent.parent
    out = analyze(root, args.scenario, args.seed, rou_path=args.rou)
    odir = args.output_dir or (root / "output")
    odir.mkdir(parents=True, exist_ok=True)
    rid = out["run_id"]
    jpath = odir / f"config_vs_routes_{rid}.json"
    cpath = odir / f"config_vs_routes_{rid}.csv"
    jpath.write_text(json.dumps(out, indent=2), encoding="utf-8")
    _write_csv(out["rows"], cpath)
    print(json.dumps({k: out[k] for k in ("run_id", "rou_xml", "demand_multiplier")}, indent=2))
    print("rollup_by_band_flows:", json.dumps(out["rollup_by_band_flows"], indent=2))
    mism = [r for r in out["rows"] if abs(r.get("delta_vph", 0)) > 0.02]
    print(f"rows={len(out['rows'])} mismatches>{0.02} vph: {len(mism)}")
    print(f"Wrote {jpath}")
    print(f"Wrote {cpath}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
