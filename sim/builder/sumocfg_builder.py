"""Build SUMO ``.sumocfg`` files for talamban_sim."""

from __future__ import annotations

import argparse
import os
import xml.etree.ElementTree as ET
from pathlib import Path
import sys

ROUTES_XSI = "http://www.w3.org/2001/XMLSchema-instance"
SUMOCFG_SCHEMA = "http://sumo.dlr.de/xsd/sumoConfiguration.xsd"


def _posix_rel(path: Path, start: Path) -> str:
    """Path relative to ``start``, forward slashes (SUMO-friendly)."""
    try:
        rel = path.resolve().relative_to(start.resolve())
    except ValueError:
        rel = os.path.relpath(path.resolve(), start.resolve())
    return Path(rel).as_posix()


def _local_xml_tag(elem: ET.Element) -> str:
    tag = elem.tag
    if isinstance(tag, str) and "}" in tag:
        return tag.split("}", 1)[1]
    return str(tag)


def materialize_run_scoped_detector_additional(
    *,
    project_root: Path,
    output_dir: Path,
    run_id: str,
) -> Path | None:
    """
    Copy ``sumo_assets/detector.add.xml`` into ``output_dir / run_id / detector_run.add.xml``,
    rewriting each detector ``file=`` to ``detectors/<basename>``.

    Paths must be **relative to that additional file's directory** (``.../<run_id>/``); SUMO
    does not resolve them from ``data/generated/``. Using ``<run_id>/detectors/...`` would
    incorrectly nest ``<run_id>/<run_id>/detectors/``.
    """
    template = (project_root / "sumo_assets" / "detector.add.xml").resolve()
    if not template.is_file():
        return None
    run_out = (output_dir / run_id).resolve()
    det_sub = "detectors"
    run_out.mkdir(parents=True, exist_ok=True)
    (run_out / det_sub).mkdir(parents=True, exist_ok=True)

    tree = ET.parse(template)
    root = tree.getroot()
    rel_prefix = f"{det_sub}/"
    for el in root.iter():
        if _local_xml_tag(el) not in ("inductionLoop", "laneAreaDetector"):
            continue
        fp = el.get("file")
        if not fp:
            continue
        base = Path(fp.replace("\\", "/")).name
        el.set("file", f"{rel_prefix}{base}")

    out_add = run_out / "detector_run.add.xml"
    out_add.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"),
        encoding="utf-8",
    )
    return out_add


def _dedupe_paths_keep_order(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[Path] = []
    for p in paths:
        key = str(p.resolve())
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


class SumoCfgBuilder:
    """
    Write ``{output_dir}/{run_id}.sumocfg`` with standard processing and outputs.

    Additional files are ordered: generated bus_stop / vss (if present), then
    a **run-scoped** copy of ``sumo_assets/detector.add.xml`` (detector ``file=`` paths
    under ``detectors/`` next to ``detector_run.add.xml``, i.e. ``.../<run_id>/detectors/``),
    then taz_gate, vtypes, map.poly (if present),
    then any extra paths from ``additional_files``.
    """

    def __init__(
        self,
        net_file: str,
        route_file: str,
        additional_files: list[str],
        begin_time: float,
        end_time: float,
        step_length: float,
        seed: int,
        output_dir: str,
        run_id: str,
        gui: bool = False,
        *,
        gui_autostart: bool = True,
        project_root: Path | None = None,
        route_supplement_file: str | None = None,
        # Non-zero offset interacts badly with SUMO's route-file monotonic-depart check when
        # <flow>, <vehicle>, and <person> are interleaved: SUMO may warn and skip actors.
        random_depart_offset_seconds: float = 0.0,
        extrapolate_departpos: bool = True,
    ) -> None:
        self.net_file = net_file
        self.route_file = route_file
        self.route_supplement_file = route_supplement_file
        self.additional_files = additional_files
        self.begin_time = begin_time
        self.end_time = end_time
        self.step_length = step_length
        self.seed = seed
        self.random_depart_offset_seconds = random_depart_offset_seconds
        self.extrapolate_departpos = extrapolate_departpos
        self.output_dir = Path(output_dir)
        self.run_id = run_id
        self._run_scoped_detector_add: Path | None = None
        self.gui = gui
        self.gui_autostart = gui_autostart
        self.project_root = project_root or Path(__file__).resolve().parent.parent.parent

    def _resolve(self, p: str | Path) -> Path:
        path = Path(p)
        if path.is_absolute():
            return path
        return (self.project_root / path).resolve()

    def _ordered_additional_paths(self) -> list[Path]:
        gen = self.output_dir.resolve()
        assets = self.project_root / "sumo_assets"
        ordered: list[Path] = []

        bus_gen = gen / "bus_stop.add.xml"
        bus_fallback = assets / "bus_stop.add.xml"
        bus_stop = bus_gen if bus_gen.is_file() else bus_fallback
        if bus_stop.is_file():
            ordered.append(bus_stop)

        vss_gen = gen / "vss.add.xml"
        if vss_gen.is_file():
            ordered.append(vss_gen)

        det_path = assets / "detector.add.xml"
        if self._run_scoped_detector_add is not None and self._run_scoped_detector_add.is_file():
            det_path = self._run_scoped_detector_add
        ordered.extend(
            [
                det_path,
                assets / "taz_gate.add.xml",
                assets / "vtypes.add.xml",
            ],
        )

        poly = assets / "map.poly.xml"
        if poly.is_file():
            ordered.append(poly)

        for extra in self.additional_files:
            ordered.append(self._resolve(extra))

        existing: list[Path] = []
        for p in ordered:
            if p.is_file():
                existing.append(p)
        return _dedupe_paths_keep_order(existing)

    def _sumocfg_path(self) -> Path:
        return self.output_dir / f"{self.run_id}.sumocfg"

    def _run_output_dir(self) -> Path:
        return self.output_dir / self.run_id

    def build(self) -> Path:
        """
        Create ``output_dir / run_id /`` for outputs, write the sumocfg next to it.

        Returns
        -------
        Path
            Path to the written ``.sumocfg`` file.
        """
        out_dir = self.output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        run_out = self._run_output_dir()
        run_out.mkdir(parents=True, exist_ok=True)
        self._run_scoped_detector_add = materialize_run_scoped_detector_additional(
            project_root=self.project_root,
            output_dir=out_dir,
            run_id=self.run_id,
        )
        # Legacy path (older tools); per-run study detectors use run_out/detectors/.
        (self.project_root / "output").mkdir(parents=True, exist_ok=True)

        sumocfg_path = self._sumocfg_path()
        base = sumocfg_path.parent.resolve()

        net = self._resolve(self.net_file)
        route = self._resolve(self.route_file)
        route_paths: list[Path] = [route]
        if self.route_supplement_file:
            supp = self._resolve(self.route_supplement_file)
            if supp.is_file():
                route_paths.append(supp)
        if not net.is_file():
            raise ValueError(f"net_file not found: {net}")
        if not route.is_file():
            hint_scenario = self.run_id
            hint_seed = str(self.seed)
            if "_" in self.run_id:
                left, right = self.run_id.rsplit("_", 1)
                if right.isdigit():
                    hint_scenario = left
                    hint_seed = right
            raise ValueError(
                f"route_file not found: {route}. "
                "Generate it first: python -m sim.builder.route_builder "
                f"--scenario {hint_scenario} --seed {hint_seed}",
            )

        add_paths = self._ordered_additional_paths()
        # SUMO uses comma-separated lists (see route-files / additional-files in examples).
        add_str = ",".join(_posix_rel(p, base) for p in add_paths)

        rel_net = _posix_rel(net, base)
        rel_route = ",".join(_posix_rel(p, base) for p in route_paths)
        rel_run = _posix_rel(run_out, base)

        root_el = ET.Element(
            "sumoConfiguration",
            {
                "xmlns:xsi": ROUTES_XSI,
                "xsi:noNamespaceSchemaLocation": SUMOCFG_SCHEMA,
            },
        )

        inp = ET.SubElement(root_el, "input")
        ET.SubElement(inp, "net-file", {"value": rel_net})
        ET.SubElement(inp, "route-files", {"value": rel_route})
        if add_str:
            ET.SubElement(inp, "additional-files", {"value": add_str})

        time_el = ET.SubElement(root_el, "time")
        ET.SubElement(time_el, "begin", {"value": str(self.begin_time)})
        ET.SubElement(time_el, "end", {"value": str(self.end_time)})
        ET.SubElement(time_el, "step-length", {"value": str(self.step_length)})

        proc = ET.SubElement(root_el, "processing")
        # Sublane model: share lane width (e.g. 3.2 m lanes → lateral-resolution 0.8).
        ET.SubElement(proc, "lateral-resolution", {"value": "0.8"})
        # Lane change: allow overtaking on the right (mixed traffic / PUV behavior).
        ET.SubElement(proc, "lanechange.overtake-right", {"value": "true"})
        # Pedestrian crossings / walking: striping model + gap at crossings.
        ET.SubElement(proc, "pedestrian.model", {"value": "striping"})
        ET.SubElement(proc, "pedestrian.timegap-crossing", {"value": "5"})
        # Spread departures: each <flow> schedules its first vehicle at begin; many flows
        # with begin=0 synchronize a large burst, then per-flow spacing looks "quiet".
        if self.random_depart_offset_seconds > 0:
            ET.SubElement(
                proc,
                "random-depart-offset",
                {"value": str(self.random_depart_offset_seconds)},
            )
        if self.extrapolate_departpos:
            ET.SubElement(proc, "extrapolate-departpos", {"value": "true"})

        out_el = ET.SubElement(root_el, "output")
        ET.SubElement(out_el, "tripinfo-output", {"value": f"{rel_run}/tripinfo.xml"})
        ET.SubElement(out_el, "summary-output", {"value": f"{rel_run}/summary.xml"})
        ET.SubElement(out_el, "edgedata-output", {"value": f"{rel_run}/e1_output.xml"})
        ET.SubElement(out_el, "lanedata-output", {"value": f"{rel_run}/e2_output.xml"})

        rnd = ET.SubElement(root_el, "random_number")
        ET.SubElement(rnd, "seed", {"value": str(self.seed)})

        if self.gui:
            gui_path = self.project_root / "sumo_assets" / "map.view.xml"
            gui_el = ET.SubElement(root_el, "gui_only")
            if gui_path.is_file():
                ET.SubElement(
                    gui_el,
                    "gui-settings-file",
                    {"value": _posix_rel(gui_path.resolve(), base)},
                )
            ET.SubElement(
                gui_el,
                "start",
                {"value": "true" if self.gui_autostart else "false"},
            )

        ET.indent(root_el, space="  ")
        sumocfg_path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root_el, encoding="unicode"),
            encoding="utf-8",
        )
        return sumocfg_path


def _cli() -> int:
    import json

    parser = argparse.ArgumentParser(description="Write SUMO sumocfg for talamban_sim.")
    parser.add_argument("--scenario", required=True, help="Scenario id (used in run_id)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory (default: <project>/data/generated)",
    )
    parser.add_argument("--gui", action="store_true", help="Include gui_only / gui-settings-file")
    parser.add_argument(
        "--random-depart-offset",
        type=float,
        default=0.0,
        help="Seconds: uniform [0,T] added to each depart (0 disables). "
        "Values >0 can trigger SUMO 'sorted by departure time' / ignored actors with mixed flows and persons.",
    )
    parser.add_argument(
        "--no-extrapolate-departpos",
        action="store_true",
        help="Omit extrapolate-departpos (default: enabled for smoother insertion vs step-length).",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent.parent
    out = args.output_dir or (root / "data" / "generated")
    run_id = f"{args.scenario}_{args.seed}"
    net = root / "sumo_assets" / "map.net.xml"
    route = out / f"{run_id}.rou.xml"

    begin_time = 0.0
    end_time = 82800.0
    step_length = 0.5
    scen_path = root / "config" / "scenarios" / f"{args.scenario}.json"
    if scen_path.is_file():
        try:
            sd = json.loads(scen_path.read_text(encoding="utf-8"))
            if isinstance(sd, dict):
                begin_time = float(sd.get("sumo_begin", begin_time))
                end_time = float(sd.get("sumo_end", end_time))
                step_length = float(sd.get("step_length", step_length))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    supp_path = out / f"{run_id}_demand_supplement.rou.xml"
    route_supp = str(supp_path) if supp_path.is_file() else None

    b = SumoCfgBuilder(
        net_file=str(net),
        route_file=str(route),
        additional_files=[],
        begin_time=begin_time,
        end_time=end_time,
        step_length=step_length,
        seed=args.seed,
        output_dir=str(out),
        run_id=run_id,
        gui=args.gui,
        project_root=root,
        route_supplement_file=route_supp,
        random_depart_offset_seconds=max(0.0, float(args.random_depart_offset)),
        extrapolate_departpos=not args.no_extrapolate_departpos,
    )
    try:
        path = b.build()
    except ValueError as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
