"""Train a PPO agent on CabJunctionEnv (stable-baselines3)."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_SCENARIO = "base_normal_1"
_DEFAULT_MODEL_DIR = _PROJECT_ROOT / "data" / "models" / "ppo_cab"
_PILOT_TIMESTEPS = 200_000
_FULL_TIMESTEPS = 500_000
_SMOKE_TIMESTEPS = 500


def _ensure_torch() -> None:
    """Fail fast with a helpful message when PyTorch DLLs cannot load (common on Windows)."""
    try:
        import torch  # noqa: F401
    except OSError as e:
        print(
            "PyTorch failed to load native libraries (required by stable-baselines3).\n"
            f"Error: {e}\n\n"
            "Fix on Windows (CPU-only, recommended for this project):\n"
            "  pip uninstall torch torchvision torchaudio -y\n"
            "  pip install torch==2.5.1+cpu --index-url https://download.pytorch.org/whl/cpu\n\n"
            "Also ensure Microsoft Visual C++ Redistributable 2015-2022 (x64) is installed.\n"
            "Then retry: python -m sim.train.train_ppo_cab --smoke",
            file=sys.stderr,
        )
        raise SystemExit(1) from e


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train PPO on Cab junction (base_normal_1). Phase 1 pilot default: 200k steps.",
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
        default=_DEFAULT_MODEL_DIR,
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

    from sim.envs.cab_junction_env import CabJunctionEnv
    from sim.train.ppo_training_utils import make_training_run_id

    args = _parse_args(argv)
    if args.smoke:
        args.timesteps = _SMOKE_TIMESTEPS
    elif args.full:
        args.timesteps = _FULL_TIMESTEPS
    elif args.pilot:
        args.timesteps = _PILOT_TIMESTEPS

    args.model_dir.mkdir(parents=True, exist_ok=True)
    run_name = make_training_run_id(
        scenario_id=args.scenario,
        seed=args.seed,
        junction_key="cab",
    )
    log_dir = args.model_dir / "logs" / run_name
    log_dir.mkdir(parents=True, exist_ok=True)
    print(f"Training run id: {run_name}", flush=True)

    def _make_monitored_env() -> Monitor:
        inner = CabJunctionEnv(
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
        tensorboard_log=str(args.model_dir / "tensorboard" / run_name) if args.tensorboard else None,
    )

    callbacks = []
    if args.save_freq > 0:
        callbacks.append(
            CheckpointCallback(
                save_freq=args.save_freq,
                save_path=str(args.model_dir / "checkpoints"),
                name_prefix=run_name,
            ),
        )

    try:
        model.learn(
            total_timesteps=args.timesteps,
            callback=callbacks if callbacks else None,
            progress_bar=False,
        )
        final_path = args.model_dir / f"{run_name}_final.zip"
        vec_path = args.model_dir / f"{run_name}_vecnormalize.pkl"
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
