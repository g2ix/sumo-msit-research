"""Gymnasium environment for single-junction PPO training at study TLS."""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
from gymnasium import spaces
from traci.exceptions import FatalTraCIError

from sim.algorithms.ppo_junction_controller import JunctionPpoController
from sim.algorithms.ppo_junction_profile import (
    PPO_JUNCTION_KEYS,
    PpoJunctionProfile,
    get_ppo_junction_profile,
    resolve_tls_and_detectors,
)
from sim.builder.config_parser import ConfigParser
from sim.builder.demand_parser import DemandParser, DemandResult, build_corridor_private_demand_volumes
from sim.builder.route_builder import RouteBuilder, _merge_supplement_into_main_route_file
from sim.builder.sumocfg_builder import SumoCfgBuilder
from sim.controllers.puv_stop_manager import PuvStopManager
from sim.runner.sim_runner import (
    _load_env,
    _load_scenario_dict,
    _resolve_sumo_binary,
    _sanitize_run_id_part,
    sumo_net_path_for_algorithm,
)
from sim.ppo_run_naming import make_training_env_run_id

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_ALGORITHM = "fixed"
_DEFAULT_SCENARIO = "base_normal_1"
_DEFAULT_JUNCTION = "cab"

logger = logging.getLogger(__name__)


def _import_traci_module() -> tuple[Any, bool]:
    """Return ``(traci_module, is_libsumo)``; prefer in-process libsumo when available."""
    try:
        import libsumo as traci

        return traci, True
    except ImportError:
        import traci as traci_mod

        return traci_mod, False


class TlsJunctionEnv(gym.Env):
    """
    Single-junction PPO environment for one study TLS.

    Phase 0 alignment: episode ``sumo_begin`` → ``sumo_end`` with warmup; PPO control and
    non-zero reward only after ``kpi_collection_begin``. Other junctions keep static net timing.
    """

    metadata: dict[str, Any] = {"render_modes": []}

    def __init__(
        self,
        *,
        junction_key: str = _DEFAULT_JUNCTION,
        scenario_id: str = _DEFAULT_SCENARIO,
        seed: int = 42,
        project_root: Path | None = None,
        output_dir: Path | None = None,
        port: int = 8814,
        min_green: float = 10.0,
        max_green: float = 60.0,
        max_queue: float = 20.0,
        max_count: float = 30.0,
        decision_interval_sec: float = 2.5,
        demand_multiplier: float = 1.0,
    ) -> None:
        super().__init__()
        self._junction_key = str(junction_key).strip().lower()
        self._scenario_id = str(scenario_id)
        self._seed = int(seed)
        self._project_root = project_root or _PROJECT_ROOT
        self._output_dir = output_dir or (self._project_root / "data" / "generated")
        self._port = int(port)
        self._min_green = float(min_green)
        self._max_green = float(max_green)
        self._max_queue = float(max_queue)
        self._max_count = float(max_count)
        self._decision_interval_sec = float(decision_interval_sec)
        self._demand_multiplier = float(demand_multiplier)

        self._config_parser = ConfigParser(project_root=self._project_root)
        self._profile: PpoJunctionProfile = get_ppo_junction_profile(
            self._junction_key,
            config_parser=self._config_parser,
        )
        self._tls_id, self._detector_ids, _ = resolve_tls_and_detectors(
            self._junction_key,
            config_parser=self._config_parser,
        )

        scenario = _load_scenario_dict(self._project_root, self._scenario_id)
        self._sumo_begin = float(scenario["sumo_begin"])
        self._kpi_collection_begin = float(scenario.get("kpi_collection_begin", self._sumo_begin))
        self._sumo_end = float(scenario["sumo_end"])
        self._step_length = float(scenario["step_length"])
        if self._step_length <= 0:
            raise ValueError(f"scenario {self._scenario_id!r}: step_length must be positive.")
        self._micro_steps_per_decision = max(
            1,
            int(round(self._decision_interval_sec / self._step_length)),
        )

        self._traci: Any | None = None
        self._is_libsumo = False
        self._puv_stop_manager: PuvStopManager | None = None
        self._ppo: JunctionPpoController | None = None
        self._run_id = ""
        self._rl_active = False

        self.action_space = spaces.Box(
            low=np.float32(self._min_green),
            high=np.float32(self._max_green),
            shape=(1,),
            dtype=np.float32,
        )
        self.observation_space = spaces.Box(
            low=0.0,
            high=1.0,
            shape=(self._profile.obs_dim,),
            dtype=np.float32,
        )

    @property
    def junction_key(self) -> str:
        return self._junction_key

    @property
    def profile(self) -> PpoJunctionProfile:
        return self._profile

    @property
    def tls_id(self) -> str:
        return self._tls_id

    @property
    def detector_ids(self) -> list[str]:
        return list(self._detector_ids)

    def _ensure_traci(self) -> Any:
        if self._traci is None:
            raise RuntimeError("TraCI is not connected; call reset() first.")
        return self._traci

    def _ensure_ppo(self) -> JunctionPpoController:
        if self._ppo is None:
            raise RuntimeError("JunctionPpoController is not initialized; call reset() first.")
        return self._ppo

    def _close_traci(self) -> None:
        if self._traci is None:
            return
        try:
            self._traci.close()
        except Exception as e:
            logger.warning("traci.close: %s", e)
        self._traci = None
        self._puv_stop_manager = None
        self._ppo = None
        self._rl_active = False

    def _build_and_start_sumo(self) -> None:
        _load_env()
        ts_ms = int(time.time() * 1000)
        self._run_id = _sanitize_run_id_part(
            make_training_env_run_id(
                scenario_id=self._scenario_id,
                seed=self._seed,
                junction_key=self._junction_key,
                timestamp_ms=ts_ms,
            ),
        )

        scenario = _load_scenario_dict(self._project_root, self._scenario_id)
        net_path = sumo_net_path_for_algorithm(self._project_root, _ALGORITHM)

        demand_parser = DemandParser(project_root=self._project_root)
        demand_result: DemandResult = demand_parser.parse(
            self._scenario_id,
            self._seed,
            self._demand_multiplier,
            sumo_net_path=net_path,
        )
        _ = demand_result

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
            begin_time=self._sumo_begin,
            end_time=self._sumo_end,
            step_length=self._step_length,
            seed=self._seed,
            output_dir=str(self._output_dir),
            run_id=self._run_id,
            gui=False,
            gui_autostart=True,
            project_root=self._project_root,
            route_supplement_file=route_supp_arg,
        )
        sumocfg_path = cfg_builder.build()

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

        traci_mod, is_libsumo = _import_traci_module()
        self._is_libsumo = is_libsumo
        try:
            if is_libsumo:
                traci_mod.start(cmd)
            else:
                traci_mod.start(cmd, port=self._port)
        except Exception as e:
            raise RuntimeError(f"traci.start failed: {e}") from e

        self._traci = traci_mod

        stochastic = self._config_parser.get_stochastic_stop_config()
        if stochastic.get("enabled", True):
            self._puv_stop_manager = PuvStopManager(
                self._traci,
                self._config_parser,
                stochastic,
            )
        else:
            self._puv_stop_manager = None

        self._ppo = JunctionPpoController(
            self._traci,
            self._tls_id,
            self._detector_ids,
            profile=self._profile,
            sumo_begin=self._sumo_begin,
            sumo_end=self._sumo_end,
            kpi_collection_begin=self._kpi_collection_begin,
            min_green=self._min_green,
            max_green=self._max_green,
            max_queue=self._max_queue,
            max_count=self._max_count,
            step_length=self._step_length,
            decision_interval_sec=self._decision_interval_sec,
        )

    def _sim_time(self) -> float:
        try:
            return float(self._ensure_traci().simulation.getTime())
        except Exception as e:
            raise RuntimeError(f"simulation.getTime failed: {e}") from e

    def _get_observation(self) -> np.ndarray:
        return self._ensure_ppo().get_observation()

    def _advance_micro_step(self) -> None:
        tr = self._ensure_traci()
        ppo = self._ensure_ppo()
        try:
            tr.simulationStep()
        except FatalTraCIError as e:
            raise RuntimeError(f"simulationStep failed (TraCI closed): {e}") from e
        except Exception as e:
            raise RuntimeError(f"simulationStep failed: {e}") from e

        ppo.sync_phase_tracking()
        sim_time = self._sim_time()

        if self._puv_stop_manager is not None:
            try:
                current_band = self._config_parser.get_current_band(sim_time)
            except ValueError as exc:
                logger.warning("get_current_band at t=%.1f: %s", sim_time, exc)
                current_band = "unknown"
            try:
                self._puv_stop_manager.observe_bus_stop_departures(sim_time)
                self._puv_stop_manager.step(sim_time, current_band)
            except Exception as e:
                logger.warning("PuvStopManager.step at t=%.1f: %s", sim_time, e)

    def _maybe_activate_rl(self) -> None:
        """Install PPO TLS program when KPI window begins (matches eval rollout)."""
        if self._rl_active:
            return
        sim_time = self._sim_time()
        if sim_time < self._kpi_collection_begin:
            return
        ppo = self._ensure_ppo()
        if not ppo.installed:
            ppo.install_program()
            logger.info(
                "PPO control active at t=%.1f (%s TLS %s, training)",
                sim_time,
                self._profile.label,
                self._tls_id,
            )
        self._rl_active = True

    def reset(
        self,
        *,
        seed: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        super().reset(seed=seed)
        if seed is not None:
            self._seed = int(seed)

        self._close_traci()
        self._build_and_start_sumo()

        obs = self._get_observation()
        info = {
            "run_id": self._run_id,
            "junction_key": self._junction_key,
            "scenario_id": self._scenario_id,
            "tls_id": self._tls_id,
            "sumo_begin": self._sumo_begin,
            "kpi_collection_begin": self._kpi_collection_begin,
            "sumo_end": self._sumo_end,
            "sim_time": self._sim_time(),
            "rl_active": self._rl_active,
        }
        return obs, info

    def step(self, action: Any) -> tuple[np.ndarray, float, bool, bool, dict[str, Any]]:
        ppo = self._ensure_ppo()
        sim_time_before = self._sim_time()
        self._maybe_activate_rl()

        step_info: dict[str, Any] = {"rl_active": self._rl_active, "warmup_step": not self._rl_active}
        if self._rl_active:
            action_arr = np.asarray(action, dtype=np.float32).reshape(1)
            step_info.update(ppo.apply_green_action(action_arr))
        else:
            step_info["action_skipped"] = True

        for _ in range(self._micro_steps_per_decision):
            if self._sim_time() >= self._sumo_end:
                break
            if self._rl_active:
                ppo.maybe_force_switch()
            self._advance_micro_step()
            self._maybe_activate_rl()
            if self._sim_time() >= self._sumo_end:
                break

        if self._rl_active:
            reward = float(ppo.compute_reward())
        else:
            reward = 0.0

        obs = self._get_observation()
        sim_time = self._sim_time()
        terminated = sim_time >= self._sumo_end
        truncated = False

        step_info.update(
            {
                "sim_time": sim_time,
                "sim_time_before": sim_time_before,
                "reward": reward,
                "mean_queue": ppo.mean_queue(),
                "waiting_time_sum": ppo.waiting_time_sum(),
            },
        )
        return obs, reward, terminated, truncated, step_info

    def close(self) -> None:
        self._close_traci()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Smoke-test TlsJunctionEnv (reset → one random step → close).",
    )
    parser.add_argument(
        "--junction",
        type=str,
        default=_DEFAULT_JUNCTION,
        choices=PPO_JUNCTION_KEYS,
        help="Study junction key (cab, usc1, usc2, usc3)",
    )
    parser.add_argument("--scenario", type=str, default=_DEFAULT_SCENARIO)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--port", type=int, default=8814)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args(argv)
    env = TlsJunctionEnv(
        junction_key=args.junction,
        scenario_id=args.scenario,
        seed=args.seed,
        port=args.port,
    )
    try:
        obs, reset_info = env.reset()
        print(
            f"reset ok: junction={args.junction} obs_shape={obs.shape} "
            f"sim_time={reset_info.get('sim_time')} kpi_begin={reset_info.get('kpi_collection_begin')}",
        )
        action = env.action_space.sample()
        obs2, reward, terminated, truncated, step_info = env.step(action)
        print(
            f"step ok: reward={reward:.4f} terminated={terminated} truncated={truncated} "
            f"sim_time={step_info.get('sim_time')} rl_active={step_info.get('rl_active')}",
        )
        print(f"obs_sample={obs2[:4].tolist()} ... dim={obs2.shape[0]}")
    finally:
        env.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
