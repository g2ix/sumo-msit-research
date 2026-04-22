"""Audit pedestrian lane connectivity in map.net.xml (requires SUMO_HOME for sumolib).

Corridor bus stops often sit on edges whose sidewalk lane (index 0) has no
``getOutgoing()`` links to other pedestrian lanes — isolated "islands". That
explains failed <walk> routing and "Disconnected walk" when using vehicle edge chains.
"""

from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path


def _import_sumolib() -> object:
    sumo_home = os.environ.get("SUMO_HOME", "").strip()
    if not sumo_home:
        raise SystemExit("SUMO_HOME must be set.")
    tools = Path(sumo_home).expanduser() / "tools"
    if not tools.is_dir():
        raise SystemExit(f"SUMO tools not found: {tools}")
    p = str(tools)
    if p not in sys.path:
        sys.path.insert(0, p)
    import sumolib  # type: ignore[import-untyped]

    return sumolib


def _lane_to_edge(lane_id: str) -> str:
    if "_" not in lane_id:
        return lane_id
    head, tail = lane_id.rsplit("_", 1)
    return head if tail.isdigit() else lane_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--net",
        type=Path,
        default=None,
        help="Path to map.net.xml (default: <project>/sumo_assets/map.net.xml)",
    )
    parser.add_argument(
        "--bus-stops",
        type=Path,
        default=None,
        help="Path to bus_stop.add.xml (default: <project>/sumo_assets/bus_stop.add.xml)",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent.parent
    net_path = args.net or (root / "sumo_assets" / "map.net.xml")
    bs_path = args.bus_stops or (root / "sumo_assets" / "bus_stop.add.xml")

    sumolib = _import_sumolib()
    net = sumolib.net.readNet(str(net_path))

    parent: dict[tuple[str, int], tuple[str, int]] = {}

    def find(a: tuple[str, int]) -> tuple[str, int]:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: tuple[str, int], b: tuple[str, int]) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    lane_keys: list[tuple[str, int]] = []
    for e in net.getEdges():
        for L in e.getLanes():
            if not L.allows("pedestrian"):
                continue
            k = (L.getEdge().getID(), L.getIndex())
            parent[k] = k
            lane_keys.append(k)

    ped_to_ped = 0
    for e in net.getEdges():
        for L in e.getLanes():
            if not L.allows("pedestrian"):
                continue
            k = (L.getEdge().getID(), L.getIndex())
            for conn in L.getOutgoing() or []:
                tl = conn.getToLane()
                if tl and tl.allows("pedestrian"):
                    ped_to_ped += 1
                    union(k, (tl.getEdge().getID(), tl.getIndex()))

    roots = [find(k) for k in lane_keys]
    comp_sizes = Counter(roots)
    n_comp = len(comp_sizes)
    n_singleton = sum(1 for s in comp_sizes.values() if s == 1)

    print(f"Net: {net_path}")
    print(f"Pedestrian lanes (allow=p): {len(lane_keys)}")
    print(f"Pedestrian-to-pedestrian lane connections: {ped_to_ped}")
    print(f"Connected components (undirected union of ped links): {n_comp}")
    print(f"Components of size 1 (isolated ped lanes): {n_singleton}")
    print(f"Largest components: {comp_sizes.most_common(5)}")
    print()

    tree = ET.parse(bs_path)
    rows: list[tuple[str, str, str, int, object]] = []
    for el in tree.getroot().iter("busStop"):
        bid = el.get("id") or ""
        lane = el.get("lane") or ""
        if not lane or bid.startswith("usc_"):
            continue
        edge = _lane_to_edge(lane)
        try:
            e = net.getEdge(edge)
        except Exception:
            rows.append((bid, edge, lane, 0, "MISSING_EDGE"))
            continue
        ped_lanes = [L for L in e.getLanes() if L.allows("pedestrian")]
        if not ped_lanes:
            rows.append((bid, edge, lane, 0, None))
            continue
        ped_out = 0
        for L in ped_lanes:
            for conn in L.getOutgoing() or []:
                tl = conn.getToLane()
                if tl and tl.allows("pedestrian"):
                    ped_out += 1
        L0 = ped_lanes[0]
        comp = find((edge, L0.getIndex()))
        rows.append((bid, edge, lane, ped_out, comp))

    print(f"Corridor bus stops (excl. usc_*): {bs_path}")
    print(f"{'id':<6} {'edge':<26} {'ped_out':>7}  component_key")
    for bid, edge, _lane, ped_out, comp in sorted(rows, key=lambda r: r[0]):
        ck = "no ped lane" if comp is None else comp if comp != "MISSING_EDGE" else "missing edge"
        print(f"{bid:<6} {edge:<26} {ped_out:>7}  {ck}")

    by_comp: dict[object, list[str]] = {}
    for bid, edge, _l, _po, comp in rows:
        if comp is None or comp == "MISSING_EDGE":
            by_comp.setdefault(comp, []).append(bid)
        else:
            by_comp.setdefault(comp, []).append(bid)
    print()
    print("Stops sharing the same pedestrian component (same sidewalk network island):")
    for comp, bids in sorted(by_comp.items(), key=lambda x: (len(x[1]), str(x[0]))):
        if len(bids) > 1:
            print(f"  {comp}: {bids}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
