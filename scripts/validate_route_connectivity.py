#!/usr/bin/env python3
"""
Validate that configured routes are still valid after edge / turning changes.

Checks:
- All referenced edges exist in ``sumo_assets/map.net.xml``.
- For ``routing=fixed_edges``, each consecutive pair has at least one SUMO <connection>.
- For ``routing=edge``, ``from_edge`` and ``to_edge`` exist (actual shortest-path is computed by SUMO at build time).
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any


def load_net_adjacency(net_path: Path) -> tuple[set[str], dict[str, set[str]]]:
    edges: set[str] = set()
    adj: dict[str, set[str]] = defaultdict(set)
    for _ev, el in ET.iterparse(net_path, events=("end",)):
        if el.tag == "edge":
            eid = el.get("id")
            if eid:
                edges.add(eid)
            el.clear()
        elif el.tag == "connection":
            fr = el.get("from")
            to = el.get("to")
            if fr and to:
                adj[fr].add(to)
            el.clear()
        else:
            el.clear()
    return edges, adj


def iter_private_routes(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    pr = cfg.get("private_routes", {}) or {}
    if not isinstance(pr, dict):
        return out
    # e.g. private_routes.corridor_main = [ ... ]
    for _k, v in pr.items():
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    out.append(item)
        elif isinstance(v, dict):
            # tolerate any dict of dicts
            for _kk, vv in v.items():
                if isinstance(vv, dict):
                    out.append(vv)
    return out


def iter_campus_routes(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    campus = cfg.get("campus_routes", {}) or {}
    if not isinstance(campus, dict):
        return out
    # campus_routes is a dict of scenario blocks -> dicts
    for _k, v in campus.items():
        if isinstance(v, dict):
            out.append(v)
    return out


def _route_label(r: dict[str, Any]) -> str:
    return str(r.get("id") or r.get("label") or r.get("name") or "<unnamed>")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--config",
        type=Path,
        default=Path("config/corridor_config.json"),
        help="Path to corridor_config.json",
    )
    p.add_argument(
        "--net",
        type=Path,
        default=Path("sumo_assets/map.net.xml"),
        help="Path to SUMO net.xml",
    )
    args = p.parse_args()

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    edges, adj = load_net_adjacency(args.net)

    problems: list[str] = []

    routes = iter_private_routes(cfg) + iter_campus_routes(cfg)
    for r in routes:
        rid = _route_label(r)
        routing = str(r.get("routing") or "").strip()
        if routing == "fixed_edges":
            seq = r.get("edges") or []
            if not isinstance(seq, list) or not seq:
                problems.append(f"[{rid}] fixed_edges: missing/empty edges list")
                continue
            # existence
            for e in seq:
                es = str(e)
                if es not in edges:
                    problems.append(f"[{rid}] missing edge in net: {es}")
            # connectivity
            for a, b in zip(seq, seq[1:]):
                ea, eb = str(a), str(b)
                if ea in edges and eb in edges and eb not in adj.get(ea, set()):
                    problems.append(f"[{rid}] no connection: {ea} -> {eb}")
        elif routing == "edge":
            fe = str(r.get("from_edge") or "")
            te = str(r.get("to_edge") or "")
            if fe and fe not in edges:
                problems.append(f"[{rid}] from_edge missing in net: {fe}")
            if te and te not in edges:
                problems.append(f"[{rid}] to_edge missing in net: {te}")
        elif routing == "taz":
            # Not validated here (TAZ sources/sinks live in taz_gate.add.xml)
            continue
        else:
            # ignore unknown route types
            continue

    if problems:
        print("ROUTE CONNECTIVITY PROBLEMS:")
        for pmsg in problems:
            print(" -", pmsg)
        print(f"Total problems: {len(problems)}")
        return 2

    print(f"OK: validated {len(routes)} routes; no missing edges or broken connections found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

