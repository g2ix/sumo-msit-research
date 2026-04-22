"""
Aggregate completed trips from SUMO ``tripinfo.xml`` by route group and vehicle type.

Handles slightly malformed files (e.g. missing closing root tag) by scanning
``<tripinfo ...>`` tags with regex instead of strict XML parsing.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from sim.builder.config_parser import ORDERED_BAND_IDS

_TRIPINFO_OPEN = re.compile(r"<tripinfo\s+([^>]+)>", re.IGNORECASE)
_ATTR_ID = re.compile(r'\bid="([^"]*)"')
_ATTR_VTYPE = re.compile(r'\bvType="([^"]*)"')
_DP_L2 = re.compile(
    r"^dp_l2_\d+_veh_(\w+)_taz_(\d+)_taz_(\d+)(?:\.(\d+))?$",
)


def _strip_run_prefix(vehicle_id: str, run_id: str) -> str | None:
    prefix = f"{run_id}_"
    if not vehicle_id.startswith(prefix):
        return None
    return vehicle_id[len(prefix) :]


def _classify_flow_id(stem: str, bands: list[str]) -> dict[str, Any] | None:
    """
    stem: vehicle id without ``run_id_`` prefix and without trailing ``.index`` suffix.
    """
    if "_veh_" in stem and stem.startswith("priv_"):
        left, rest = stem.rsplit("_veh_", 1)
        vtype = f"veh_{rest}"
        for b in sorted(bands, key=len, reverse=True):
            suf = f"_{b}"
            if left.endswith(suf):
                route_id = left[: -len(suf)]
                return {
                    "category": "corridor_private",
                    "route_key": route_id,
                    "band_id": b,
                    "vtype": vtype,
                }
    if "_puv_" in stem:
        left, _seq = stem.rsplit("_puv_", 1)
        for b in sorted(bands, key=len, reverse=True):
            suf = f"_{b}"
            if left.endswith(suf):
                route_id = left[: -len(suf)]
                return {
                    "category": "puv",
                    "route_key": route_id,
                    "band_id": b,
                    "vtype": None,
                }
    if stem.startswith("campus_") or "_campus_" in stem:
        left, rest = stem.rsplit("_veh_", 1) if "_veh_" in stem else (stem, "")
        vtype = f"veh_{rest}" if rest else None
        for b in sorted(bands, key=len, reverse=True):
            suf = f"_{b}"
            if left.endswith(suf):
                route_id = left[: -len(suf)]
                return {
                    "category": "campus",
                    "route_key": route_id,
                    "band_id": b,
                    "vtype": vtype,
                }
    return None


def _classify_vehicle_id(vehicle_id: str, run_id: str, bands: list[str]) -> dict[str, Any]:
    stem = vehicle_id.rsplit(".", 1)[0] if "." in vehicle_id else vehicle_id

    if stem.startswith("dp_l3_bike_"):
        return {
            "category": "bicycle",
            "route_key": stem,
            "band_id": None,
            "vtype": None,
        }

    m = _DP_L2.match(stem)
    if m:
        _v, taz_a, taz_b, _dup = m.group(1), m.group(2), m.group(3), m.group(4)
        return {
            "category": "taz_micro",
            "route_key": f"taz_{taz_a}_to_taz_{taz_b}",
            "band_id": None,
            "vtype": None,
        }

    rest = _strip_run_prefix(vehicle_id, run_id)
    if rest is not None:
        stem2 = rest.rsplit(".", 1)[0] if "." in rest else rest
        hit = _classify_flow_id(stem2, bands)
        if hit is not None:
            return hit

    return {
        "category": "other",
        "route_key": stem,
        "band_id": None,
        "vtype": None,
    }


def iter_tripinfo_records(path: Path) -> list[tuple[str, str]]:
    """Return list of (vehicle_id, vType) from ``tripinfo`` elements."""
    text = path.read_text(encoding="utf-8", errors="replace")
    out: list[tuple[str, str]] = []
    for m in _TRIPINFO_OPEN.finditer(text):
        tag = m.group(1)
        id_m = _ATTR_ID.search(tag)
        vt_m = _ATTR_VTYPE.search(tag)
        if not id_m or not vt_m:
            continue
        out.append((id_m.group(1), vt_m.group(1)))
    return out


def find_latest_tripinfo(project_root: Path) -> Path | None:
    gen = project_root / "data" / "generated"
    if not gen.is_dir():
        return None
    candidates = list(gen.rglob("tripinfo.xml"))
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def aggregate_tripinfo(
    tripinfo_path: Path,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    """
    Build count tables for the given ``tripinfo.xml``.

    ``run_id`` defaults to the parent directory name (e.g. ``base_peak_1_42``).
    """
    if run_id is None:
        run_id = tripinfo_path.parent.name

    trips = iter_tripinfo_records(tripinfo_path)
    bands = list(ORDERED_BAND_IDS)

    by_route_vtype: dict[tuple[str, str], int] = defaultdict(int)
    by_category_route: dict[tuple[str, str], int] = defaultdict(int)
    by_vtype: dict[str, int] = defaultdict(int)
    by_category: dict[str, int] = defaultdict(int)

    for vid, vtype in trips:
        by_vtype[vtype] += 1
        meta = _classify_vehicle_id(vid, run_id, bands)
        cat = meta["category"]
        by_category[cat] += 1
        rk = meta["route_key"]
        if meta["vtype"] is None:
            meta["vtype"] = vtype
        by_route_vtype[(rk, vtype)] += 1
        by_category_route[(cat, rk)] += 1

    return {
        "tripinfo_path": str(tripinfo_path.resolve()),
        "run_id": run_id,
        "trip_count": len(trips),
        "by_vtype": dict(sorted(by_vtype.items(), key=lambda x: (-x[1], x[0]))),
        "by_category": dict(sorted(by_category.items(), key=lambda x: (-x[1], x[0]))),
        "by_route_vtype": {
            f"{rk}::{vt}": n
            for (rk, vt), n in sorted(
                by_route_vtype.items(),
                key=lambda x: (-x[1], x[0][0], x[0][1]),
            )
        },
        "by_category_route": {
            f"{cat}::{rk}": n
            for (cat, rk), n in sorted(
                by_category_route.items(),
                key=lambda x: (-x[1], x[0][0], x[0][1]),
            )
        },
    }


def write_csv_tables(result: dict[str, Any], out_dir: Path, stem: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    p_route = out_dir / f"{stem}_by_route_vtype.csv"
    p_cat = out_dir / f"{stem}_by_category_route.csv"

    with p_route.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["route_key", "vtype", "trips"])
        for key, n in result["by_route_vtype"].items():
            rk, _, vt = key.partition("::")
            w.writerow([rk, vt, n])

    with p_cat.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["category", "route_key", "trips"])
        for key, n in result["by_category_route"].items():
            cat, _, rk = key.partition("::")
            w.writerow([cat, rk, n])

    return p_route, p_cat


def _cli() -> int:
    parser = argparse.ArgumentParser(
        description="Summarize tripinfo.xml by route and vehicle type.",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Repo root (default: parent of sim/).",
    )
    parser.add_argument(
        "--tripinfo",
        type=Path,
        default=None,
        help="Explicit tripinfo.xml path (default: newest under data/generated).",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Run id prefix for vehicle ids (default: parent of tripinfo).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for CSV/JSON (default: <root>/output).",
    )
    args = parser.parse_args()

    root = args.project_root or Path(__file__).resolve().parent.parent.parent
    tripinfo = args.tripinfo or find_latest_tripinfo(root)
    if tripinfo is None:
        print("No tripinfo.xml found under data/generated.")
        return 1

    result = aggregate_tripinfo(tripinfo, run_id=args.run_id)
    out_dir = args.output_dir or (root / "output")
    stem = f"tripinfo_stats_{result['run_id']}"
    json_path = out_dir / f"{stem}.json"
    json_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    p_route, p_cat = write_csv_tables(result, out_dir, stem)

    print(json.dumps({k: result[k] for k in ("tripinfo_path", "run_id", "trip_count")}, indent=2))
    print("by_category:", json.dumps(result["by_category"], indent=2))
    print("by_vtype (top 20):", json.dumps(dict(list(result["by_vtype"].items())[:20]), indent=2))
    print("Wrote:")
    print(f"  {json_path}")
    print(f"  {p_route}")
    print(f"  {p_cat}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
