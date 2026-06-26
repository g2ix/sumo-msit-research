"""Gymnasium environment for PPO training at the Cab (Talamban bottleneck) junction."""

from __future__ import annotations

import argparse
import logging

from sim.envs.junction_env import TlsJunctionEnv, _DEFAULT_SCENARIO, main as _junction_main

_DEFAULT_JUNCTION = "cab"


class CabJunctionEnv(TlsJunctionEnv):
    """Cab-only alias for ``TlsJunctionEnv(junction_key='cab')``."""

    def __init__(self, **kwargs: object) -> None:
        kwargs.pop("junction_key", None)
        super().__init__(junction_key=_DEFAULT_JUNCTION, **kwargs)  # type: ignore[arg-type]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Smoke-test CabJunctionEnv (reset → one random step → close).",
    )
    parser.add_argument("--scenario", type=str, default=_DEFAULT_SCENARIO)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--port", type=int, default=8814)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args(argv)
    env = CabJunctionEnv(
        scenario_id=args.scenario,
        seed=args.seed,
        port=args.port,
    )
    try:
        obs, reset_info = env.reset()
        print(
            f"reset ok: obs_shape={obs.shape} sim_time={reset_info.get('sim_time')} "
            f"kpi_begin={reset_info.get('kpi_collection_begin')}",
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
