"""Train a PPO agent on a single study junction (stable-baselines3)."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from sim.algorithms.ppo_junction_profile import PPO_JUNCTION_KEYS, get_ppo_junction_profile
from sim.train.train_ppo_cab import _ensure_torch

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_SCENARIO = "base_normal_1"
_PILOT_TIMESTEPS = 200_000
_FULL_TIMESTEPS = 500_000
_SMOKE_TIMESTEPS = 500
_DEFAULT_JUNCTION = "usc2"


def _default_model_dir(junction_key: str) -> Path:
    profile = get_ppo_junction_profile(junction_key)
    return _PROJECT_ROOT / "data" / "models" / profile.model_dir_name


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Train PPO on one study junction (base_normal_1). "
            "Implementation order: cab (use train_ppo_cab) → usc2 → usc1 → usc3."
        ),
    )
    parser.add_argument(
        "--junction",
        type=str,
        required=True,
        choices=PPO_JUNCTION_KEYS,
        help="Study junction key: cab, usc1, usc2, usc3",
    )
    parser.add_argument("--scenario", type=str, default=_DEFAULT_SCENARIO)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--timesteps",
        type=int,
        default=_PILOT_TIMESTEPS,
        help=f"Training env steps (pilot default {_PILOT_TIMESTEPS})",
    )
    parser.add_argument("--port", type=int, default=8814)
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=None,
        help="Directory for checkpoints, final model, and VecNormalize stats",
    )
    parser.add_argument(
        "--save-freq",
        type=int,
        default=20_000,
        help="Checkpoint interval in timesteps (0 to disable intermediate saves)",
    )
    parser.add_argument(
        "--tensorboard",
        action="store_true",
        help="Enable TensorBoard logging (requires: pip install tensorboard)",
    )
    parser.add_argument(
        "--pilot",
        action="store_true",
        help=f"Phase 1 pilot run ({_PILOT_TIMESTEPS} timesteps)",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help=f"Longer training run ({_FULL_TIMESTEPS} timesteps) after pilot gates pass",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help=f"Short dev/CI run ({_SMOKE_TIMESTEPS} timesteps)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    _ensure_torch()

    from stable_baselines3 import PPO
    from stable_baselines3.common.callbacks import CheckpointCallback
    from stable_baselines3.common.monitor import Monitor
    from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize

    from sim.envs.junction_env import TlsJunctionEnv
    from sim.train.ppo_training_utils import make_training_run_id

    args = _parse_args(argv)
    junction_key = str(args.junction).lower()
    if junction_key == "cab":
        print(
            "For Cab junction training, use: python -m sim.train.train_ppo_cab",
            file=sys.stderr,
        )
        return 1

    if args.smoke:
        args.timesteps = _SMOKE_TIMESTEPS
    elif args.full:
        args.timesteps = _FULL_TIMESTEPS
    elif args.pilot:
        args.timesteps = _PILOT_TIMESTEPS

    profile = get_ppo_junction_profile(junction_key)
    model_dir = args.model_dir or _default_model_dir(junction_key)
    model_dir.mkdir(parents=True, exist_ok=True)

    run_name = make_training_run_id(
        scenario_id=args.scenario,
        seed=args.seed,
        junction_key=junction_key,
    )
    log_dir = model_dir / "logs" / run_name
    log_dir.mkdir(parents=True, exist_ok=True)
    print(f"Training junction: {profile.label} ({profile.key})", flush=True)
    print(f"TLS id: {profile.tls_id}", flush=True)
    print(f"Observation dim: {profile.obs_dim}", flush=True)
    print(f"Training run id: {run_name}", flush=True)

    def _make_monitored_env() -> Monitor:
        inner = TlsJunctionEnv(
            junction_key=junction_key,
            scenario_id=args.scenario,
            seed=args.seed,
            port=args.port,
        )
        return Monitor(inner, filename=str(log_dir / "monitor.csv"))

    vec_env = DummyVecEnv([_make_monitored_env])
    vec_env = VecNormalize(
        vec_env,
        norm_obs=True,
        norm_reward=True,
        clip_obs=10.0,
        clip_reward=10.0,
    )

    model = PPO(
        "MlpPolicy",
        vec_env,
        verbose=1,
        seed=args.seed,
        learning_rate=3e-4,
        n_steps=2048,
        batch_size=64,
        gamma=0.99,
        gae_lambda=0.95,
        ent_coef=0.01,
        tensorboard_log=str(model_dir / "tensorboard" / run_name) if args.tensorboard else None,
    )

    callbacks = []
    if args.save_freq > 0:
        callbacks.append(
            CheckpointCallback(
                save_freq=args.save_freq,
                save_path=str(model_dir / "checkpoints"),
                name_prefix=run_name,
            ),
        )

    try:
        model.learn(
            total_timesteps=args.timesteps,
            callback=callbacks if callbacks else None,
            progress_bar=False,
        )
        final_path = model_dir / f"{run_name}_final.zip"
        vec_path = model_dir / f"{run_name}_vecnormalize.pkl"
        model.save(str(final_path))
        vec_env.save(str(vec_path))
        print(f"Saved final model: {final_path}")
        print(f"Saved VecNormalize stats: {vec_path}")
        print(
            "Phase 1 gates: check TensorBoard for rising ep_rew_mean and "
            "explained_variance > 0.1 before --full training.",
        )
    finally:
        vec_env.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
