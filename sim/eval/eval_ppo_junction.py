"""
Evaluate a trained single-junction PPO policy with SimRunner-compatible KPI outputs.

Rolls out a saved stable-baselines3 ``.zip`` deterministically on ``map.net.xml`` with
the same warmup window as fixed/actuated runs (``sumo_begin`` → ``kpi_collection_begin``).
One study TLS is controlled by the loaded policy from ``kpi_collection_begin`` onward;
all other study TLS keep static net programs (monitored by ``FixedTimeController``).

Run folders: ``<scenario>_<junction>_<model_tag>_ppo_<eval_seed>_<timestamp>``
(see ``make_ppo_eval_run_id``). ``model_tag`` comes from the ``--model`` checkpoint
(e.g. ``seed56_final``, ``seed56_1782226158600_final``).

Usage (PowerShell)::

    python -m sim.eval.eval_ppo_junction `
        --junction usc2 `
        --model data/models/ppo_usc2/ppo_usc2_base_normal_1_seed56_1782226158600_final.zip `
        --scenario base_normal_1 `
        --seed 56

    python -m sim.eval.eval_ppo_junction --junction usc2 --model ... --seeds 56,57,58
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from traci.exceptions import FatalTraCIError

from sim.algorithms.fixed_time import FixedTimeController
from sim.algorithms.ppo_junction_controller import JunctionPpoController
from sim.algorithms.ppo_junction_profile import PPO_JUNCTION_KEYS, resolve_tls_and_detectors
from sim.builder.config_parser import ConfigParser
from sim.builder.demand_parser import DemandParser, DemandResult, build_corridor_private_demand_volumes
from sim.builder.route_builder import RouteBuilder, _merge_supplement_into_main_route_file
from sim.builder.sumocfg_builder import SumoCfgBuilder
from sim.collectors.kpi_collector import KpiCollector
from sim.cli_scenarios import add_scenario_arguments, resolve_scenario_ids_from_args
from sim.controllers.puv_stop_manager import PuvStopManager
from sim.envs.junction_env import _import_traci_module
from sim.runner.sim_runner import (
    RunSummary,
    _load_env,
    _load_scenario_dict,
    _resolve_sumo_binary,
    _sanitize_run_id_part,
    sumo_net_path_for_algorithm,
)
from sim.ppo_run_naming import make_ppo_eval_run_id, model_tag_from_checkpoint_path
from sim.train.ppo_training_utils import (
    check_eval_sanity,
    normalize_observation_for_model,
    vecnormalize_path_for_model,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_SCENARIO = "base_normal_1"
_ALGORITHM = "ppo"
_NET_ALGORITHM = "fixed"

logger = logging.getLogger(__name__)


def _ensure_torch() -> None:
    """Fail fast when PyTorch / stable-baselines3 cannot load."""
    try:
        import torch  # noqa: F401
    except OSError as e:
        print(
            "PyTorch failed to load native libraries (required by stable-baselines3).\n"
            f"Error: {e}\n\n"
            "Fix on Windows (CPU-only, recommended for this project):\n"
            "  pip uninstall torch torchvision torchaudio -y\n"
            "  pip install torch==2.5.1+cpu --index-url https://download.pytorch.org/whl/cpu\n",
            file=sys.stderr,
        )
        raise SystemExit(1) from e


def _load_ppo_model(model_path: Path) -> Any:
    _ensure_torch()
    from stable_baselines3 import PPO

    if not model_path.is_file():
        raise FileNotFoundError(f"PPO model not found: {model_path}")
    return PPO.load(str(model_path))


class PpoJunctionEvaluator:
    """Run one deterministic PPO policy rollout with full KPI artifacts."""

    def __init__(
        self,
        junction_key: str,
        scenario_id: str,
        seed: int,
        model_path: Path,
        *,
        deterministic: bool = True,
        port: int = 8815,
        demand_multiplier: float = 1.0,
        project_root: Path | None = None,
        output_dir: Path | None = None,
        min_green: float = 10.0,
        max_green: float = 60.0,
        max_queue: float = 20.0,
        max_count: float = 30.0,
        decision_interval_sec: float = 2.5,
        smoke: bool = False,
        vecnormalize_path: Path | None = None,
        strict_sanity: bool = False,
    ) -> None:
        self._junction_key = str(junction_key).strip().lower()
        if self._junction_key not in PPO_JUNCTION_KEYS:
            valid = ", ".join(PPO_JUNCTION_KEYS)
            raise ValueError(f"Unknown junction key {junction_key!r}; use one of: {valid}")

        self._scenario_id = str(scenario_id)
        self._seed = int(seed)
        self._model_path = model_path.resolve()
        self._deterministic = bool(deterministic)
        self._port = int(port)
        self._demand_multiplier = float(demand_multiplier)
        self._project_root = project_root or _PROJECT_ROOT
        self._output_dir = output_dir or (self._project_root / "data" / "generated")
        self._min_green = float(min_green)
        self._max_green = float(max_green)
        self._max_queue = float(max_queue)
        self._max_count = float(max_count)
        self._decision_interval_sec = float(decision_interval_sec)
        self._smoke = bool(smoke)
        self._vecnormalize_path = vecnormalize_path
        self._strict_sanity = bool(strict_sanity)
        self._run_id = ""

    @property
    def junction_key(self) -> str:
        return self._junction_key

    @property
    def run_id(self) -> str:
        return self._run_id

    def run(self) -> RunSummary:
        _load_env()

        ts_ms = int(time.time() * 1000)
        model_tag = model_tag_from_checkpoint_path(self._model_path)
        self._run_id = _sanitize_run_id_part(
            make_ppo_eval_run_id(
                scenario_id=self._scenario_id,
                junction_key=self._junction_key,
                model_path=self._model_path,
                eval_seed=self._seed,
                timestamp_ms=ts_ms,
            ),
        )

        summary: RunSummary = {
            "run_id": self._run_id,
            "scenario_id": self._scenario_id,
            "algorithm": _ALGORITHM,
            "seed": self._seed,
            "junction_key": self._junction_key,
            "model_path": str(self._model_path),
            "model_tag": model_tag,
            "deterministic": self._deterministic,
            "completed": False,
            "error": None,
        }

        fixed_controller: FixedTimeController | None = None
        traci_mod: Any | None = None

        try:
            model = _load_ppo_model(self._model_path)
            scenario = _load_scenario_dict(self._project_root, self._scenario_id)
            sumo_begin = float(scenario["sumo_begin"])
            sumo_end = float(scenario["sumo_end"])
            step_length = float(scenario["step_length"])
            kpi_collection_begin = float(scenario.get("kpi_collection_begin", sumo_begin))
            kpi_collection_end = float(scenario.get("kpi_collection_end", sumo_end))

            if self._smoke:
                sumo_end = min(sumo_end, kpi_collection_begin + 120.0)
                kpi_collection_end = min(kpi_collection_end, sumo_end)

            summary["scenario"] = {
                "sumo_begin": sumo_begin,
                "sumo_end": sumo_end,
                "step_length": step_length,
                "kpi_collection_begin": kpi_collection_begin,
                "kpi_collection_end": kpi_collection_end,
            }

            net_path = sumo_net_path_for_algorithm(self._project_root, _NET_ALGORITHM)
            summary["sumo_net_path"] = str(net_path)

            config_parser = ConfigParser(project_root=self._project_root)
            tls_id, detector_ids, profile = resolve_tls_and_detectors(
                self._junction_key,
                config_parser=config_parser,
            )
            summary["junction"] = {
                "key": profile.key,
                "label": profile.label,
                "tls_id": tls_id,
                "obs_dim": profile.obs_dim,
            }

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
                gui=False,
                gui_autostart=True,
                project_root=self._project_root,
                route_supplement_file=route_supp_arg,
            )
            sumocfg_path = cfg_builder.build()
            summary["sumocfg_path"] = str(sumocfg_path)
            summary["route_path"] = str(rou_path)

            run_dir = self._output_dir / self._run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            run_meta = {
                "run_id": self._run_id,
                "algorithm": _ALGORITHM,
                "junction_key": self._junction_key,
                "scenario_id": self._scenario_id,
                "staging_scenario_id": self._scenario_id,
                "seed": self._seed,
                "model_path": str(self._model_path),
                "model_tag": model_tag,
            }
            (run_dir / "run_meta.json").write_text(
                json.dumps(run_meta, indent=2),
                encoding="utf-8",
            )

            ok_cli, sumo_bin, cli_detail = _resolve_sumo_binary()
            if not ok_cli or sumo_bin is None:
                raise RuntimeError(f"No SUMO binary ({cli_detail})")

            cmd = [
                str(sumo_bin),
                "-c",
                str(sumocfg_path),
                "--no-step-log",
                "true",
                "--ignore-route-errors",
                "true",
                "--quit-on-end",
            ]
            sumo_log_path = self._output_dir / f"{self._run_id}.sumo.log"
            cmd.extend(["--log", str(sumo_log_path)])
            summary["sumo_log_path"] = str(sumo_log_path)

            traci_mod, _is_libsumo = _import_traci_module()
            try:
                if _is_libsumo:
                    traci_mod.start(cmd)
                else:
                    traci_mod.start(cmd, port=self._port)
            except Exception as e:
                raise RuntimeError(f"traci.start failed: {e}") from e

            fixed_controller = FixedTimeController(traci_mod, config_parser)
            ppo_controller = JunctionPpoController(
                traci_mod,
                tls_id,
                detector_ids,
                profile=profile,
                sumo_begin=sumo_begin,
                sumo_end=sumo_end,
                kpi_collection_begin=kpi_collection_begin,
                min_green=self._min_green,
                max_green=self._max_green,
                max_queue=self._max_queue,
                max_count=self._max_count,
                step_length=step_length,
                decision_interval_sec=self._decision_interval_sec,
            )

            stochastic = config_parser.get_stochastic_stop_config()
            puv_stop_manager: PuvStopManager | None
            if stochastic.get("enabled", True):
                puv_stop_manager = PuvStopManager(traci_mod, config_parser, stochastic)
            else:
                puv_stop_manager = None

            detector_xml = self._project_root / "sumo_assets" / "detector.add.xml"
            kpi_collector = KpiCollector(
                traci_mod,
                kpi_collection_begin,
                kpi_collection_end,
                detector_xml,
                puv_stop_manager=puv_stop_manager,
            )

            try:
                fixed_controller.on_start()
            except Exception as e:
                raise RuntimeError(f"controller.on_start failed: {e}") from e

            rl_active = False
            micro_remaining = 0
            last_sim_time = float(traci_mod.simulation.getTime())
            last_progress_sec = -1
            e1_occ_samples: list[float] = []

            while True:
                if traci_mod.simulation.getMinExpectedNumber() <= 0:
                    break
                if last_sim_time >= sumo_end:
                    break

                sim_time = last_sim_time

                if not rl_active and sim_time >= kpi_collection_begin:
                    ppo_controller.install_program()
                    rl_active = True
                    micro_remaining = 0
                    logger.info(
                        "PPO control active at t=%.1f (%s TLS %s, model=%s)",
                        sim_time,
                        profile.label,
                        tls_id,
                        self._model_path.name,
                    )

                if rl_active:
                    if micro_remaining <= 0:
                        obs = ppo_controller.get_observation()
                        model_obs = normalize_observation_for_model(
                            obs,
                            self._vecnormalize_path,
                            junction_key=self._junction_key,
                        )
                        action, _ = model.predict(model_obs, deterministic=self._deterministic)
                        ppo_controller.apply_green_action(np.asarray(action, dtype=np.float32))
                        micro_remaining = ppo_controller.micro_steps_per_decision
                    ppo_controller.maybe_force_switch()
                    micro_remaining -= 1
                    if sim_time >= kpi_collection_begin:
                        try:
                            e1_occ_samples.append(ppo_controller.mean_e1_occupancy_pct())
                        except Exception as e:
                            logger.warning("mean_e1_occupancy_pct at t=%.1f: %s", sim_time, e)

                try:
                    traci_mod.simulationStep()
                except FatalTraCIError as e:
                    if last_sim_time >= sumo_end - max(1.0, step_length * 3):
                        logger.info(
                            "TraCI closed near sumo_end=%.1f (t=%.1f)",
                            sumo_end,
                            last_sim_time,
                        )
                        break
                    summary["error"] = f"TraCI connection lost at t={last_sim_time}: {e}"
                    summary["traci_fatal"] = True
                    break
                except Exception as e:
                    raise RuntimeError(f"simulationStep failed: {e}") from e

                sim_time = float(traci_mod.simulation.getTime())
                last_sim_time = sim_time
                if rl_active:
                    ppo_controller.sync_phase_tracking()

                try:
                    current_band = config_parser.get_current_band(sim_time)
                except ValueError as e:
                    logger.warning("get_current_band: %s", e)
                    current_band = "unknown"

                try:
                    fixed_controller.step(sim_time)
                except Exception as e:
                    raise RuntimeError(f"controller.step failed at t={sim_time}: {e}") from e

                if puv_stop_manager is not None:
                    try:
                        puv_stop_manager.observe_bus_stop_departures(sim_time)
                        puv_stop_manager.step(sim_time, current_band)
                    except Exception as e:
                        logger.warning("PuvStopManager.step at t=%s: %s", sim_time, e)

                try:
                    kpi_collector.maybe_collect(sim_time, current_band)
                except Exception as e:
                    logger.warning("KpiCollector.maybe_collect at t=%s: %s", sim_time, e)

                sec = int(sim_time)
                if sec > 0 and sec % 60 == 0 and sec != last_progress_sec:
                    last_progress_sec = sec
                    try:
                        n = traci_mod.simulation.getMinExpectedNumber()
                    except Exception:
                        n = -1
                    print(
                        f"t={sim_time:.0f}s | band={current_band} | min_expected={n} | "
                        f"algo=ppo | junction={self._junction_key}",
                        flush=True,
                    )

            summary["completed"] = summary.get("traci_fatal") is not True

            mean_e1 = float(sum(e1_occ_samples) / len(e1_occ_samples)) if e1_occ_samples else 0.0
            sanity = check_eval_sanity(
                mean_e1,
                min_e1_occ_pct=profile.min_sanity_e1_occ_pct,
            )
            summary["sanity"] = sanity
            summary["mean_e1_occ_pct_kpi_window"] = mean_e1
            if not sanity["passed"]:
                logger.warning("PPO eval sanity check FAILED: %s", sanity["reason"])
                if self._strict_sanity:
                    summary["completed"] = False
                    summary["error"] = sanity["reason"]

            tripinfo_path = self._output_dir / self._run_id / "tripinfo.xml"
            try:
                kpi_collector.finalize_from_tripinfo(tripinfo_path)
                summary["kpi"] = kpi_collector.get_kpi_summary()
            except Exception as e:
                logger.warning("KpiCollector finalize failed: %s", e)
            if puv_stop_manager is not None:
                summary["stochastic_puv_stop_events"] = len(puv_stop_manager.get_stop_log())

        except Exception as e:
            summary["error"] = str(e)
            logger.exception(
                "PpoJunctionEvaluator failed (junction=%s): %s",
                self._junction_key,
                e,
            )
        finally:
            if fixed_controller is not None:
                try:
                    fixed_controller.on_end()
                except Exception as e:
                    logger.warning("controller.on_end: %s", e)
            if traci_mod is not None:
                try:
                    traci_mod.close()
                except Exception as e:
                    logger.warning("traci.close: %s", e)

        return summary


def _parse_seeds(args: argparse.Namespace) -> list[int]:
    if args.seeds:
        return [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
    if args.seed:
        return list(args.seed)
    return [56]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate a trained single-junction PPO policy (deterministic KPI rollout).",
    )
    parser.add_argument(
        "--junction",
        type=str,
        required=True,
        choices=PPO_JUNCTION_KEYS,
        help="Study junction key: cab, usc1, usc2, usc3",
    )
    parser.add_argument(
        "--model",
        type=Path,
        required=True,
        help="Path to stable-baselines3 .zip (final or checkpoint)",
    )
    add_scenario_arguments(parser)
    parser.add_argument(
        "--seed",
        type=int,
        action="append",
        help="Demand RNG seed (repeat for multiple runs: --seed 56 --seed 57). Default: 56",
    )
    parser.add_argument(
        "--seeds",
        type=str,
        default="",
        help="Comma-separated demand seeds (alternative to repeated --seed); e.g. 56,57,58",
    )
    parser.add_argument("--port", type=int, default=8815)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Run output root (default: data/generated)",
    )
    parser.add_argument(
        "--stochastic",
        action="store_true",
        help="Use stochastic policy actions (default: deterministic)",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Short eval window (KPI begin + 120 s) for dev/CI",
    )
    parser.add_argument(
        "--vecnormalize",
        type=Path,
        default=None,
        help="VecNormalize .pkl from training (default: auto-detect beside --model)",
    )
    parser.add_argument(
        "--strict-sanity",
        action="store_true",
        help="Mark eval failed when mean E1 occupancy is below sanity threshold",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args(argv)
    junction_key = str(args.junction).lower()
    try:
        scenario_ids = resolve_scenario_ids_from_args(args, default=_DEFAULT_SCENARIO)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2

    seeds = _parse_seeds(args)
    output_dir = args.output_dir or (_PROJECT_ROOT / "data" / "generated")

    vec_path = args.vecnormalize or vecnormalize_path_for_model(args.model.resolve())
    if vec_path.is_file():
        print(f"Using VecNormalize stats: {vec_path}", flush=True)
    else:
        print(
            f"WARNING: VecNormalize stats not found at {vec_path} — "
            "using raw observations for model.predict",
            flush=True,
        )
        vec_path = None

    results: list[RunSummary] = []
    failures = 0

    for scenario_id in scenario_ids:
        for seed in seeds:
            print(
                f"\n=== PPO eval: {scenario_id} | junction={junction_key} | "
                f"seed={seed} | model={args.model.name} ===",
                flush=True,
            )
            evaluator = PpoJunctionEvaluator(
                junction_key,
                scenario_id,
                seed,
                args.model,
                deterministic=not args.stochastic,
                port=args.port + (seed % 100),
                output_dir=output_dir,
                smoke=args.smoke,
                vecnormalize_path=vec_path,
                strict_sanity=args.strict_sanity,
            )
            summary = evaluator.run()
            results.append(summary)
            print(
                json.dumps(
                    {
                        "scenario_id": scenario_id,
                        "run_id": summary.get("run_id"),
                        "junction_key": summary.get("junction_key"),
                        "junction": summary.get("junction"),
                        "completed": summary.get("completed"),
                        "sanity": summary.get("sanity"),
                        "mean_e1_occ_pct": summary.get("mean_e1_occ_pct_kpi_window"),
                    },
                    indent=2,
                ),
            )
            if not summary.get("completed"):
                failures += 1

    if len(results) > 1:
        print(
            json.dumps(
                {
                    "total": len(results),
                    "failures": failures,
                    "run_ids": [r.get("run_id") for r in results],
                },
                indent=2,
            ),
        )

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
