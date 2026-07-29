"""SUMO simulation runner — environment validation and full SimRunner orchestration."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from traci.exceptions import FatalTraCIError

from sim.algorithms.actuated_gapout import ActuatedGapOutController
from sim.algorithms.base_controller import BaseController
from sim.algorithms.fixed_time import FixedTimeController
from sim.builder.config_parser import ConfigParser
from sim.builder.demand_parser import DemandParser, DemandResult, build_corridor_private_demand_volumes
from sim.builder.route_builder import RouteBuilder, _merge_supplement_into_main_route_file
from sim.builder.sumocfg_builder import SumoCfgBuilder
from sim.collectors.kpi_collector import KpiCollector
from sim.controllers.puv_stop_manager import PuvStopManager
from sim.cli_scenarios import add_scenario_arguments, resolve_scenario_ids_from_args
from sim.ppo_run_naming import make_sim_run_id
from sim.runner.person_trace import (
    PersonTraceCollector,
    person_trace_enabled,
    person_trace_interval_sec,
    person_trace_jam_speed_mps,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# Actuated TraCI runs use an alternate network (more TLS / upgraded corridor).
_ACTUATED_NET_NAME = "map2.net.xml"
_DEFAULT_NET_NAME = "map.net.xml"

logger = logging.getLogger(__name__)


def sumo_net_path_for_algorithm(project_root: Path, algorithm: str) -> Path:
    """
    Return the SUMO ``.net.xml`` used for routing and simulation.

    ``actuated`` uses ``sumo_assets/map2.net.xml`` when that file exists; otherwise
    falls back to ``map.net.xml`` with a warning. ``fixed`` always uses ``map.net.xml``.
    """
    assets = project_root / "sumo_assets"
    if algorithm == "actuated":
        p2 = assets / _ACTUATED_NET_NAME
        if p2.is_file():
            return p2.resolve()
        logger.warning(
            "%s missing under sumo_assets; using %s for actuated run.",
            _ACTUATED_NET_NAME,
            _DEFAULT_NET_NAME,
        )
    return (assets / _DEFAULT_NET_NAME).resolve()

RunSummary = dict[str, Any]


def _env_float(name: str) -> float | None:
    """Parse a non-negative float from the environment, or None if unset/invalid."""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        logger.warning("Ignoring invalid %s=%r (expected a number).", name, raw)
        return None
    return v if v >= 0.0 else None


def _load_env() -> None:
    """Load environment variables from config/.env when present."""
    env_path = _PROJECT_ROOT / "config" / ".env"
    load_dotenv(env_path)


def _infer_sumo_home_from_binary(sumo_path: Path) -> Path | None:
    """If sumo lives in …/bin/sumo(.exe), return the install root (parent of bin)."""
    resolved = sumo_path.resolve()
    if resolved.name.lower() not in ("sumo", "sumo.exe"):
        return None
    if resolved.parent.name.lower() != "bin":
        return None
    return resolved.parent.parent


def _resolve_sumo_binary() -> tuple[bool, Path | None, str]:
    """
    Locate sumo: prefer SUMO_HOME/bin/sumo; else SUMO_BINARY on system PATH.

    When found on PATH and SUMO_HOME is unset, set SUMO_HOME to the inferred install root
    so other tools see a consistent layout.
    """
    home = os.environ.get("SUMO_HOME", "").strip()
    if home:
        bin_dir = Path(home).expanduser() / "bin"
        for name in ("sumo", "sumo.exe"):
            candidate = bin_dir / name
            if candidate.is_file():
                return True, candidate, f"SUMO_HOME: {home}"
        return False, None, f"SUMO_HOME set but no sumo in {bin_dir}"

    binary_name = (os.environ.get("SUMO_BINARY") or "sumo").strip() or "sumo"
    found = shutil.which(binary_name)
    if not found:
        return (
            False,
            None,
            f"SUMO_HOME unset and {binary_name!r} not found on PATH",
        )

    p = Path(found)
    if not p.is_file():
        return False, None, f"Invalid path from which(): {found}"

    inferred = _infer_sumo_home_from_binary(p)
    if inferred is not None:
        os.environ.setdefault("SUMO_HOME", str(inferred))
        detail = f"PATH: {p} (SUMO_HOME={inferred})"
    else:
        detail = f"PATH: {p}"

    return True, p, detail


def _resolve_sumo_gui_binary() -> tuple[bool, Path | None, str]:
    """GUI binary: SUMO_GUI_BINARY, else SUMO_HOME/bin/sumo-gui(.exe)."""
    env_gui = os.environ.get("SUMO_GUI_BINARY", "").strip()
    if env_gui:
        p = Path(env_gui).expanduser()
        if p.is_file():
            return True, p, f"SUMO_GUI_BINARY: {p}"
        found = shutil.which(env_gui)
        if found:
            return True, Path(found), f"SUMO_GUI_BINARY (PATH): {found}"
        return False, None, f"SUMO_GUI_BINARY set but not found: {env_gui!r}"

    home = os.environ.get("SUMO_HOME", "").strip()
    if not home:
        return False, None, "SUMO_GUI_BINARY unset and SUMO_HOME unset"
    bin_dir = Path(home).expanduser() / "bin"
    for name in ("sumo-gui", "sumo-gui.exe"):
        candidate = bin_dir / name
        if candidate.is_file():
            return True, candidate, f"SUMO_HOME/bin/{name}"
    return False, None, f"No sumo-gui in {bin_dir}"


def _file_exists(rel: str) -> tuple[bool, str]:
    path = _PROJECT_ROOT / rel
    if path.is_file():
        return True, str(path)
    return False, f"Missing: {path}"


def _valid_json_file(rel: str) -> tuple[bool, str]:
    path = _PROJECT_ROOT / rel
    if not path.is_file():
        return False, f"Missing: {path}"
    try:
        text = path.read_text(encoding="utf-8")
        json.loads(text)
    except json.JSONDecodeError as e:
        return False, f"Invalid JSON: {e}"
    except OSError as e:
        return False, str(e)
    return True, str(path)


def _dir_writable(rel: str) -> tuple[bool, str]:
    path = _PROJECT_ROOT / rel
    if not path.is_dir():
        return False, f"Not a directory: {path}"
    try:
        with tempfile.NamedTemporaryFile(dir=path, delete=True) as f:
            f.write(b"ok")
    except OSError as e:
        return False, str(e)
    return True, str(path)


def _traci_import_and_version(sumo_bin: Path | None) -> tuple[bool, str]:
    """Import traci; report SUMO version from the binary when possible."""
    try:
        import traci  # noqa: F401
    except ImportError as e:
        return False, f"Import failed: {e}"

    if sumo_bin is not None and sumo_bin.is_file():
        try:
            proc = subprocess.run(
                [str(sumo_bin), "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            out = (proc.stdout or proc.stderr or "").strip().splitlines()
            ver = out[0] if out else "unknown"
            return True, ver
        except (OSError, subprocess.TimeoutExpired) as e:
            return True, f"traci OK; could not run {sumo_bin.name} --version: {e}"

    return True, "traci imported (set SUMO_HOME for binary version string)"


def validate_environment() -> bool:
    """
    Verify SUMO layout, required assets, JSON configs, data dirs, and TraCI.

    Loads config/.env via python-dotenv (does not override existing env vars).
    SUMO: SUMO_HOME/bin/sumo if SUMO_HOME is set; otherwise SUMO_BINARY on system PATH.
    Prints a PASS/FAIL table for each check.
    """
    _load_env()

    rows: list[tuple[str, bool, str]] = []

    ok_sumo, sumo_bin, sumo_detail = _resolve_sumo_binary()
    rows.append(
        ("SUMO binary (SUMO_HOME/bin or PATH via SUMO_BINARY)", ok_sumo, sumo_detail),
    )

    # map2.net.xml is optional: actuated runs prefer it, but fall back to map.net.xml.
    for label, rel in [
        ("sumo_assets/map.net.xml", "sumo_assets/map.net.xml"),
        ("sumo_assets/map2.net.xml (optional; actuated prefers it)", "sumo_assets/map2.net.xml"),
        ("sumo_assets/bus_stop.add.xml", "sumo_assets/bus_stop.add.xml"),
        ("sumo_assets/detector.add.xml", "sumo_assets/detector.add.xml"),
        ("sumo_assets/taz_gate.add.xml", "sumo_assets/taz_gate.add.xml"),
        ("sumo_assets/vtypes.add.xml", "sumo_assets/vtypes.add.xml"),
    ]:
        passed, detail = _file_exists(rel)
        if rel == "sumo_assets/map2.net.xml" and not passed:
            # Optional: report as PASS so validation doesn't block users.
            rows.append(
                (
                    label,
                    True,
                    f"Optional missing: {_PROJECT_ROOT / rel} (actuated will use map.net.xml)",
                ),
            )
            continue
        rows.append((label, passed, detail))

    for label, rel in [
        ("config/corridor_config.json (valid JSON)", "config/corridor_config.json"),
        ("config/stochastic_stops.json (valid JSON)", "config/stochastic_stops.json"),
    ]:
        passed, detail = _valid_json_file(rel)
        rows.append((label, passed, detail))

    for label, rel in [
        ("data/raw/ writable", "data/raw"),
        ("data/generated/ writable", "data/generated"),
    ]:
        passed, detail = _dir_writable(rel)
        rows.append((label, passed, detail))

    traci_ok, traci_msg = _traci_import_and_version(sumo_bin)
    rows.append(("Import traci (SUMO version if binary available)", traci_ok, traci_msg))

    # Print table
    name_w = max(len(r[0]) for r in rows)
    status_w = 6
    print()
    print("talamban_sim - environment validation")
    print("=" * (name_w + status_w + 12))
    print(f"{'Check':<{name_w}}  {'Status':<{status_w}}  Detail")
    print("-" * (name_w + status_w + 12))
    all_pass = True
    for name, passed, detail in rows:
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_pass = False
        line = f"{name:<{name_w}}  {status:<{status_w}}"
        if detail:
            line += f"  {detail}"
        print(line)
    print("=" * (name_w + status_w + 12))
    print(f"Overall: {'PASS' if all_pass else 'FAIL'}")
    print()
    return all_pass


def _sanitize_run_id_part(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]", "_", value)


def _load_scenario_dict(project_root: Path, scenario_id: str) -> dict[str, Any]:
    path = project_root / "config" / "scenarios" / f"{scenario_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Scenario file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Invalid scenario JSON {path}: {e}") from e
    if not isinstance(raw, dict):
        raise ValueError(f"Scenario file must be a JSON object: {path}")
    return raw


class SimRunner:
    """
    Orchestrate demand parsing, route merge, sumocfg, SUMO subprocess, TraCI, controllers.
    """

    def __init__(
        self,
        scenario_id: str,
        algorithm: str,
        seed: int,
        *,
        junction_key: str | None = None,
        gui: bool = False,
        use_traci: bool = True,
        port: int = 8813,
        demand_multiplier: float = 1.0,
        project_root: Path | None = None,
        output_dir: Path | None = None,
    ) -> None:
        self._scenario_id = str(scenario_id)
        self._algorithm = str(algorithm)
        self._seed = int(seed)
        self._junction_key = str(junction_key).strip().lower() if junction_key else None
        self._gui = bool(gui)
        self._use_traci = bool(use_traci)
        self._port = int(port)
        self._demand_multiplier = float(demand_multiplier)
        self._project_root = project_root or _PROJECT_ROOT
        self._output_dir = output_dir or (self._project_root / "data" / "generated")

    @property
    def run_id(self) -> str:
        return getattr(self, "_run_id", "")

    def run(self) -> RunSummary:
        """Execute build → SUMO → TraCI loop → teardown; return summary dict."""
        _load_env()
        ts_ms = int(time.time() * 1000)
        if self._junction_key:
            run_stem = make_sim_run_id(
                scenario_id=self._scenario_id,
                algorithm=self._algorithm,
                seed=self._seed,
                junction_key=self._junction_key,
                timestamp_ms=ts_ms,
            )
        else:
            run_stem = f"{self._scenario_id}_{self._algorithm}_{self._seed}_{ts_ms}"
        self._run_id = _sanitize_run_id_part(run_stem)

        summary: RunSummary = {
            "run_id": self._run_id,
            "scenario_id": self._scenario_id,
            "algorithm": self._algorithm,
            "seed": self._seed,
            "completed": False,
            "error": None,
        }
        if self._junction_key:
            summary["junction_key"] = self._junction_key

        try:
            scenario = _load_scenario_dict(self._project_root, self._scenario_id)
            summary["scenario"] = {
                "sumo_begin": scenario.get("sumo_begin"),
                "sumo_end": scenario.get("sumo_end"),
                "step_length": scenario.get("step_length"),
                "kpi_collection_begin": scenario.get("kpi_collection_begin"),
                "kpi_collection_end": scenario.get("kpi_collection_end"),
            }

            sumo_begin = float(scenario["sumo_begin"])
            sumo_end = float(scenario["sumo_end"])
            step_length = float(scenario["step_length"])
            kpi_collection_begin = float(scenario.get("kpi_collection_begin", sumo_begin))
            kpi_collection_end = float(scenario.get("kpi_collection_end", sumo_end))

            net_path = sumo_net_path_for_algorithm(self._project_root, self._algorithm)
            summary["sumo_net_path"] = str(net_path)

            config_parser = ConfigParser(project_root=self._project_root)
            demand_parser = DemandParser(project_root=self._project_root)
            demand_result: DemandResult = demand_parser.parse(
                self._scenario_id,
                self._seed,
                self._demand_multiplier,
                sumo_net_path=net_path,
            )
            summary["demand_summary"] = demand_result.summary

            demand_volumes: dict[str, Any] = build_corridor_private_demand_volumes(
                self._project_root,
                self._scenario_id,
            )
            rb = RouteBuilder(
                scenario_id=self._scenario_id,
                run_seed=self._seed,
                demand_volumes=demand_volumes,
                output_dir=self._output_dir,
                project_root=self._project_root,
                net_path=net_path,
            )
            file_m = float(scenario.get("demand_multiplier", 1.0))
            rb._demand_multiplier = file_m * self._demand_multiplier
            rb.run_id = self._run_id
            paths = rb.build()
            rou_path = paths["rou_xml_path"]

            supp_xml = demand_parser.build_supplement_routes_xml(
                self._scenario_id,
                self._seed,
                include_persons=True,
                demand_multiplier=self._demand_multiplier,
                sumo_net_path=net_path,
            )
            if supp_xml:
                supp_path = self._output_dir / f"{self._run_id}_demand_supplement.rou.xml"
                supp_path.write_text(supp_xml, encoding="utf-8")
                _merge_supplement_into_main_route_file(rou_path, supp_path)

            supp_stub = self._output_dir / f"{self._run_id}_demand_supplement.rou.xml"
            route_supp_arg = str(supp_stub) if supp_stub.is_file() else None

            # SUMO docs: sumo-gui as TraCI server only processes TraCI after Play or --start.
            # Without that, the GUI stays at "Loading done" and simulationStep never advances.
            # Use CLI --start only; keep sumocfg gui_only/start false so we do not stack two autostarts.
            cfg_builder = SumoCfgBuilder(
                net_file=str(net_path),
                route_file=str(rou_path),
                additional_files=[],
                begin_time=sumo_begin,
                end_time=sumo_end,
                step_length=step_length,
                seed=self._seed,
                output_dir=str(self._output_dir),
                run_id=self._run_id,
                gui=self._gui,
                gui_autostart=(not self._gui) or (not self._use_traci),
                project_root=self._project_root,
                route_supplement_file=route_supp_arg,
            )
            sumocfg_path = cfg_builder.build()
            summary["sumocfg_path"] = str(sumocfg_path)
            summary["route_path"] = str(rou_path)

            if self._gui:
                ok_gui, gui_bin, gui_detail = _resolve_sumo_gui_binary()
                if not ok_gui or gui_bin is None:
                    raise RuntimeError(
                        f"GUI requested but no SUMO GUI binary found ({gui_detail}). "
                        "Set SUMO_GUI_BINARY or SUMO_HOME.",
                    )
                sumo_binary = gui_bin
            else:
                ok_cli, sumo_bin, cli_detail = _resolve_sumo_binary()
                if not ok_cli or sumo_bin is None:
                    raise RuntimeError(f"No SUMO binary ({cli_detail})")
                sumo_binary = sumo_bin

            if self._algorithm not in ("fixed", "actuated"):
                raise ValueError(
                    f"Unknown algorithm {self._algorithm!r}; use 'fixed' or 'actuated'.",
                )
            if not self._use_traci and self._algorithm != "fixed":
                raise ValueError("--no-traci currently supports only --algorithm fixed.")

            cmd = [
                str(sumo_binary),
                "-c",
                str(sumocfg_path),
                "--no-step-log",
                "true",
                # TraCI runs may change lane access (turn restrictions) at runtime.
                # This can invalidate precomputed routes for some vehicles; keep SUMO alive
                # so the Python controller can continue and logs can be inspected.
                "--ignore-route-errors",
                "true",
            ]
            # Keep non-GUI runs self-terminating. In GUI + no-TraCI mode, use sumocfg autostart
            # and let the user inspect/pan/zoom without TraCI coupling.
            if not self._gui:
                cmd.append("--quit-on-end")
            elif self._use_traci:
                # Required for TraCI on sumo-gui (see SUMO TraCI docs). sumocfg gui_only/start is false.
                cmd.append("--start")
                delay_ms = (os.environ.get("SUMO_GUI_DELAY_MS") or "").strip()
                if delay_ms:
                    cmd.extend(["--delay", delay_ms])
                if os.environ.get("SUMO_GUI_DISABLE_TEXTURES", "").strip() in (
                    "1",
                    "true",
                    "yes",
                ):
                    cmd.append("--disable-textures")
                logger.info(
                    "GUI mode: --start (TraCI requires simulation started in sumo-gui); "
                    "After traci.start, sleeping 2s for GUI/GPU sync; then 0.02s per step (override "
                    "SUMO_GUI_TRACI_YIELD_SEC). Optional: SUMO_GUI_DELAY_MS (--delay), "
                    "SUMO_GUI_DISABLE_TEXTURES=1. "
                    "Do not press Stop, zoom aggressively, or close the window while the runner is active.",
                )

            # Headless TraCI previously had no SUMO message log; FatalTraCIError then had no artifact
            # to inspect. Always write SUMO stderr/messages for TraCI runs (GUI + headless).
            if self._use_traci:
                sumo_log_path = self._output_dir / f"{self._run_id}.sumo.log"
                if not any(a == "--log" for a in cmd):
                    cmd.extend(["--log", str(sumo_log_path)])
                summary["sumo_log_path"] = str(sumo_log_path)
                if self._gui:
                    logger.info("SUMO messages -> %s", sumo_log_path)

            if self._gui and self._use_traci and "--start" not in cmd:
                cmd.append("--start")

            if not self._use_traci:
                logger.info(
                    "Running without TraCI (%s). TLS remains whatever is defined in network/program files.",
                    "GUI" if self._gui else "headless",
                )
                try:
                    proc = subprocess.run(cmd, check=False)
                except Exception as e:
                    raise RuntimeError(f"SUMO process failed to start: {e}") from e
                if proc.returncode != 0:
                    raise RuntimeError(f"SUMO exited with code {proc.returncode}")
                summary["completed"] = True
                return summary

            import traci
            # traci.start() appends --remote-port; do not pass it in cmd (duplicate breaks SUMO on Windows).
            try:
                traci.start(cmd, port=self._port)
            except Exception as e:
                raise RuntimeError(f"traci.start failed: {e}") from e

            if self._gui:
                time.sleep(2.0)

            controller: BaseController | None = None
            puv_stop_manager: PuvStopManager | None = None
            kpi_collector: KpiCollector | None = None
            try:
                if self._algorithm == "fixed":
                    controller = FixedTimeController(traci, config_parser)
                else:
                    controller = ActuatedGapOutController(
                        traci,
                        config_parser,
                        junction_ids=config_parser.get_adaptive_tls_junction_ids(),
                    )

                stochastic = config_parser.get_stochastic_stop_config()
                if stochastic.get("enabled", True):
                    puv_stop_manager = PuvStopManager(traci, config_parser, stochastic)
                else:
                    puv_stop_manager = None

                detector_xml = self._project_root / "sumo_assets" / "detector.add.xml"
                kpi_collector = KpiCollector(
                    traci,
                    kpi_collection_begin,
                    kpi_collection_end,
                    detector_xml,
                    puv_stop_manager=puv_stop_manager,
                )

                try:
                    controller.on_start()
                except Exception as e:
                    raise RuntimeError(f"controller.on_start failed: {e}") from e

                last_progress_sec = -1
                last_sim_time = float(traci.simulation.getTime())
                gui_step_sleep = _env_float("SUMO_GUI_TRACI_YIELD_SEC") if self._gui else None

                person_trace: PersonTraceCollector | None = None
                if person_trace_enabled():
                    trace_dir = self._output_dir / self._run_id
                    planned_persons: int | None = None
                    try:
                        rou_text = rou_path.read_text(encoding="utf-8")
                        planned_persons = rou_text.count('<person id="dp_person_')
                        if planned_persons <= 0:
                            planned_persons = None
                    except OSError:
                        layer4 = (demand_result.summary or {}).get("layer4_pedestrians") or {}
                        try:
                            planned_persons = int(layer4.get("persons", 0)) or None
                        except (TypeError, ValueError):
                            planned_persons = None
                    person_trace = PersonTraceCollector(
                        traci,
                        trace_dir,
                        sample_interval_sec=person_trace_interval_sec(),
                        jam_speed_mps=person_trace_jam_speed_mps(),
                    )
                    summary["person_trace_dir"] = str(trace_dir)
                    summary["person_trace_planned_route"] = planned_persons
                    logger.info(
                        "Person trace enabled: samples every %.0fs -> %s",
                        person_trace.sample_interval_sec,
                        trace_dir,
                    )

                # Do not use only getMinExpectedNumber(): routes may list departures past sumo_end.
                # At sumocfg <end>, SUMO stops and (--quit-on-end) closes TraCI while min expected > 0.
                while True:
                    if traci.simulation.getMinExpectedNumber() <= 0:
                        break
                    if last_sim_time >= sumo_end:
                        break
                    try:
                        traci.simulationStep()
                    except FatalTraCIError as e:
                        if last_sim_time >= sumo_end - max(1.0, step_length * 3):
                            logger.info(
                                "REASON=SUMO_END TraCI closed near sumo_end=%.1f (t=%.1f); "
                                "remaining actors may be scheduled after scenario end.",
                                sumo_end,
                                last_sim_time,
                            )
                            break
                        log_hint = summary.get("sumo_log_path", "")
                        logger.warning(
                            "FatalTraCIError at t=%.1f (SUMO closed TraCI): %s",
                            last_sim_time,
                            e,
                        )
                        if self._gui:
                            logger.warning(
                                "GUI mode: sumo-gui may have exited (window closed, Stop, crash, or "
                                "GPU/driver stress during pan/zoom). Inspect SUMO log: %s. "
                                "Mitigations: delay after start (applied), 20 ms yield per step "
                                "(default; override SUMO_GUI_TRACI_YIELD_SEC), SUMO_GUI_DISABLE_TEXTURES=1.",
                                log_hint or "(no log path)",
                            )
                        else:
                            logger.warning(
                                "Headless: SUMO closed TraCI before scenario end — usually a SUMO "
                                "fatal error, assertion, or crash. Inspect SUMO log: %s",
                                log_hint or "(no log path; unexpected if use_traci)",
                            )
                        summary["error"] = (
                            f"TraCI connection lost at t={last_sim_time}: {e}"
                        )
                        summary["traci_fatal"] = True
                        break
                    except Exception as e:
                        raise RuntimeError(f"simulationStep failed: {e}") from e

                    sim_time = float(traci.simulation.getTime())
                    last_sim_time = sim_time
                    try:
                        current_band = config_parser.get_current_band(sim_time)
                    except ValueError as e:
                        logger.warning("get_current_band: %s", e)
                        current_band = "unknown"

                    try:
                        controller.step(sim_time)
                    except Exception as e:
                        raise RuntimeError(f"controller.step failed at t={sim_time}: {e}") from e

                    if puv_stop_manager is not None:
                        try:
                            puv_stop_manager.observe_bus_stop_departures(sim_time)
                            puv_stop_manager.step(sim_time, current_band)
                        except Exception as e:
                            logger.warning("PuvStopManager.step at t=%s: %s", sim_time, e)

                    if person_trace is not None:
                        try:
                            person_trace.observe_step(sim_time)
                        except Exception as e:
                            logger.warning("person trace at t=%.1f: %s", sim_time, e)

                    if kpi_collector is not None:
                        try:
                            kpi_collector.maybe_collect(sim_time, current_band)
                        except Exception as e:
                            logger.warning("KpiCollector.maybe_collect at t=%s: %s", sim_time, e)

                    sec = int(sim_time)
                    if sec > 0 and sec % 60 == 0 and sec != last_progress_sec:
                        last_progress_sec = sec
                        try:
                            n = traci.simulation.getMinExpectedNumber()
                        except Exception:
                            n = -1
                        running = (
                            person_trace.current_running_counts()
                            if person_trace is not None
                            else {}
                        )
                        n_persons = running.get("persons_running", -1)
                        n_veh = running.get("vehicles_running", -1)
                        print(
                            f"t={sim_time:.0f}s | band={current_band} | "
                            f"min_expected={n} | vehicles={n_veh} | persons={n_persons} | "
                            f"algo={self._algorithm}",
                            flush=True,
                        )

                    if self._gui:
                        time.sleep(gui_step_sleep if gui_step_sleep is not None else 0.02)

                summary["completed"] = summary.get("traci_fatal") is not True
                if kpi_collector is not None:
                    tripinfo_path = self._output_dir / self._run_id / "tripinfo.xml"
                    try:
                        kpi_collector.finalize_from_tripinfo(tripinfo_path)
                        summary["kpi"] = kpi_collector.get_kpi_summary()
                    except Exception as e:
                        logger.warning("KpiCollector finalize failed: %s", e)
                if person_trace is not None:
                    try:
                        summary["person_trace"] = person_trace.finalize(
                            planned_persons=summary.get("person_trace_planned_route"),
                            meta={
                                "run_id": self._run_id,
                                "scenario_id": self._scenario_id,
                                "algorithm": self._algorithm,
                                "seed": self._seed,
                                "sumo_begin": sumo_begin,
                                "sumo_end": sumo_end,
                            },
                        )
                    except Exception as e:
                        logger.warning("person trace finalize: %s", e)
                if puv_stop_manager is not None:
                    summary["stochastic_puv_stop_events"] = len(
                        puv_stop_manager.get_stop_log(),
                    )
            finally:
                if controller is not None:
                    try:
                        controller.on_end()
                    except Exception as e:
                        logger.warning("controller.on_end: %s", e)
                try:
                    traci.close()
                except Exception as e:
                    logger.warning("traci.close: %s", e)

        except Exception as e:
            summary["error"] = str(e)
            logger.exception("SimRunner failed: %s", e)

        return summary


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="talamban_sim SUMO runner (SimRunner CLI)")
    parser.add_argument(
        "--validate",
        action="store_true",
        help="Run environment checks and exit 0 if all pass, 1 otherwise",
    )
    add_scenario_arguments(parser)
    parser.add_argument(
        "--algorithm",
        type=str,
        default=None,
        choices=("fixed", "actuated"),
        help="Signal algorithm",
    )
    parser.add_argument("--seed", type=int, default=42, help="Simulation seed")
    parser.add_argument(
        "--junction",
        type=str,
        default=None,
        choices=("cab", "usc1", "usc2", "usc3"),
        help="Study junction tag in run id (e.g. base_normal_1_cab_actuated_56_<ts>)",
    )
    parser.add_argument("--gui", action="store_true", help="Run sumo-gui (SUMO_GUI_BINARY / SUMO_HOME)")
    parser.add_argument(
        "--no-traci",
        action="store_true",
        help="Run SUMO directly without TraCI (currently supports fixed algorithm only)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8813,
        help="TraCI remote port",
    )
    parser.add_argument(
        "--demand-multiplier",
        type=float,
        default=1.0,
        help="Extra demand multiplier (applied on top of scenario JSON demand_multiplier)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Generated artifacts directory (default: data/generated)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.validate:
        ok = validate_environment()
        return 0 if ok else 1

    if not args.algorithm:
        print("Provide --algorithm (or use --validate).", file=sys.stderr)
        return 2

    try:
        scenario_ids = resolve_scenario_ids_from_args(args)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2

    failures = 0
    results: list[dict[str, object]] = []
    for scenario_id in scenario_ids:
        runner = SimRunner(
            scenario_id,
            args.algorithm,
            args.seed,
            junction_key=args.junction,
            gui=args.gui,
            use_traci=not args.no_traci,
            port=args.port,
            demand_multiplier=args.demand_multiplier,
            output_dir=args.output_dir,
        )
        summary = runner.run()
        entry = {
            "scenario_id": scenario_id,
            "run_id": summary.get("run_id"),
            "completed": summary.get("completed"),
        }
        results.append(entry)
        print(json.dumps(entry, indent=2))
        if not summary.get("completed"):
            failures += 1

    if len(results) > 1:
        print(json.dumps({"total": len(results), "failures": failures, "results": results}, indent=2))

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
