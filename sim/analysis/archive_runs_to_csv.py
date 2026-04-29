"""Export archived simulation XML under 01_archived_copy/ to analysis-friendly CSV.

Each run folder (e.g. fixed/01) is expected to contain a single ``scenario_combined_*``
directory with summary.xml, tripinfo.xml, e1_output.xml (edgedata), e2_output.xml (lanedata).

Writes to ``<archive_root>/csv/`` with stable prefixes:
  {algorithm}_{replicate}_{run_id}_summary_steps.csv
  {algorithm}_{replicate}_{run_id}_tripinfo.csv
  {algorithm}_{replicate}_{run_id}_network_edgedata.csv
  {algorithm}_{replicate}_{run_id}_network_lanedata.csv
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

_STEP_RE = re.compile(r"<step\s+([^>]+)/>", re.I)
_TRIPINFO_RE = re.compile(r"<tripinfo\s+([^>]+)/>", re.I)
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')


def _parse_attr_blob(blob: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in _ATTR_RE.finditer(blob)}


def _find_scenario_dir(run_dir: Path) -> Path:
    candidates = [
        p
        for p in run_dir.iterdir()
        if p.is_dir() and p.name.startswith("scenario_combined_")
    ]
    if len(candidates) != 1:
        raise FileNotFoundError(
            f"Expected exactly one scenario_combined_* under {run_dir}, "
            f"found {[p.name for p in candidates]}",
        )
    return candidates[0]


def _write_dict_rows(path: Path, rows: list[dict[str, str]], fieldnames: list[str] | None = None) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return 0
    if fieldnames is None:
        seen: dict[str, None] = {}
        for r in rows:
            for k in r:
                seen.setdefault(k, None)
        fieldnames = list(seen.keys())
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def export_summary_steps(summary_xml: Path, out_csv: Path) -> int:
    text = summary_xml.read_text(encoding="utf-8", errors="replace")
    rows = [_parse_attr_blob(m.group(1)) for m in _STEP_RE.finditer(text)]
    if not rows:
        return _write_dict_rows(out_csv, [])
    fieldnames = list({k for r in rows for k in r})
    fieldnames.sort(key=lambda x: (x != "time", x))
    if "time" in rows[0]:
        fieldnames = ["time"] + [k for k in fieldnames if k != "time"]
    return _write_dict_rows(out_csv, rows, fieldnames)


def export_tripinfo(tripinfo_xml: Path, out_csv: Path) -> int:
    text = tripinfo_xml.read_text(encoding="utf-8", errors="replace")
    rows = [_parse_attr_blob(m.group(1)) for m in _TRIPINFO_RE.finditer(text)]
    if not rows:
        return _write_dict_rows(out_csv, [])
    priority = [
        "id",
        "vType",
        "depart",
        "arrival",
        "duration",
        "routeLength",
        "waitingTime",
        "timeLoss",
        "departDelay",
        "waitingCount",
    ]
    rest = sorted({k for r in rows for k in r if k not in priority})
    fieldnames = [k for k in priority if any(k in r for r in rows)] + rest
    return _write_dict_rows(out_csv, rows, fieldnames)


def export_meandata_edges(e1_xml: Path, out_csv: Path) -> int:
    tree = ET.parse(e1_xml)
    root = tree.getroot()
    rows: list[dict[str, str]] = []
    for interval in root.findall(".//interval"):
        ib = {
            "interval_begin": interval.get("begin", ""),
            "interval_end": interval.get("end", ""),
            "interval_id": interval.get("id", ""),
        }
        for edge in interval.findall("edge"):
            r = {**ib, "edge_id": edge.get("id", "")}
            for k, v in edge.attrib.items():
                if k == "id":
                    continue
                r[k] = v
            rows.append(r)
    if not rows:
        return _write_dict_rows(out_csv, [])
    fieldnames = ["interval_begin", "interval_end", "interval_id", "edge_id"] + sorted(
        {k for row in rows for k in row if k not in ("interval_begin", "interval_end", "interval_id", "edge_id")},
    )
    return _write_dict_rows(out_csv, rows, fieldnames)


def export_meandata_lanes(e2_xml: Path, out_csv: Path) -> int:
    tree = ET.parse(e2_xml)
    root = tree.getroot()
    rows: list[dict[str, str]] = []
    for interval in root.findall(".//interval"):
        ib = {
            "interval_begin": interval.get("begin", ""),
            "interval_end": interval.get("end", ""),
            "interval_id": interval.get("id", ""),
        }
        for edge_el in interval.findall("edge"):
            eid = edge_el.get("id", "")
            for lane in edge_el.findall("lane"):
                r = {**ib, "edge_id": eid, "lane_id": lane.get("id", "")}
                for k, v in lane.attrib.items():
                    if k == "id":
                        continue
                    r[k] = v
                rows.append(r)
    if not rows:
        return _write_dict_rows(out_csv, [])
    first_cols = ["interval_begin", "interval_end", "interval_id", "edge_id", "lane_id"]
    rest = sorted({k for row in rows for k in row if k not in first_cols})
    fieldnames = first_cols + rest
    return _write_dict_rows(out_csv, rows, fieldnames)


def export_one_run(
    archive_root: Path,
    algorithm: str,
    replicate: str,
    out_dir: Path,
) -> dict[str, int | str]:
    run_dir = archive_root / algorithm / replicate
    scen = _find_scenario_dir(run_dir)
    run_key = scen.name
    prefix = f"{algorithm}_{replicate}_{run_key}"
    counts: dict[str, int | str] = {"prefix": prefix, "scenario_dir": str(scen)}

    counts["summary_steps"] = export_summary_steps(
        scen / "summary.xml",
        out_dir / f"{prefix}_summary_steps.csv",
    )
    counts["tripinfo"] = export_tripinfo(
        scen / "tripinfo.xml",
        out_dir / f"{prefix}_tripinfo.csv",
    )
    counts["network_edgedata"] = export_meandata_edges(
        scen / "e1_output.xml",
        out_dir / f"{prefix}_network_edgedata.csv",
    )
    counts["network_lanedata"] = export_meandata_lanes(
        scen / "e2_output.xml",
        out_dir / f"{prefix}_network_lanedata.csv",
    )
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive-root",
        type=Path,
        default=_PROJECT_ROOT / "01_archived_copy",
        help="Folder containing fixed/, actuated/, each with 01/, 02/, ...",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="CSV output directory (default: <archive-root>/csv)",
    )
    parser.add_argument(
        "--algorithms",
        type=str,
        default="fixed,actuated",
        help="Comma-separated algorithm folder names",
    )
    parser.add_argument(
        "--replicates",
        type=str,
        default="01,02",
        help="Comma-separated replicate folder names (e.g. 01,02)",
    )
    args = parser.parse_args(argv)

    archive_root = args.archive_root.expanduser().resolve()
    if not archive_root.is_dir():
        print(f"Archive root not found: {archive_root}", file=sys.stderr)
        return 1

    out_dir = (args.output_dir or (archive_root / "csv")).expanduser().resolve()
    algorithms = [a.strip() for a in args.algorithms.split(",") if a.strip()]
    replicates = [r.strip() for r in args.replicates.split(",") if r.strip()]

    manifest_rows: list[dict[str, str]] = []
    for algo in algorithms:
        for rep in replicates:
            try:
                stats = export_one_run(archive_root, algo, rep, out_dir)
            except FileNotFoundError as e:
                print(f"Skip {algo}/{rep}: {e}", file=sys.stderr)
                continue
            manifest_rows.append(
                {
                    "algorithm": algo,
                    "replicate": rep,
                    "run_id": str(stats["prefix"]),
                    "scenario_dir": str(stats["scenario_dir"]),
                    "rows_summary_steps": str(stats["summary_steps"]),
                    "rows_tripinfo": str(stats["tripinfo"]),
                    "rows_network_edgedata": str(stats["network_edgedata"]),
                    "rows_network_lanedata": str(stats["network_lanedata"]),
                },
            )
            print(
                f"OK {stats['prefix']}: "
                f"summary={stats['summary_steps']} tripinfo={stats['tripinfo']} "
                f"edges={stats['network_edgedata']} lanes={stats['network_lanedata']}",
            )

    if manifest_rows:
        _write_dict_rows(
            out_dir / "manifest.csv",
            manifest_rows,
            list(manifest_rows[0].keys()),
        )
        print(f"Wrote manifest: {out_dir / 'manifest.csv'}")
    else:
        print("No runs exported.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
