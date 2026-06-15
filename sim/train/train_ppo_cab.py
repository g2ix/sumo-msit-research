"""Train a PPO agent on CabJunctionEnv (stable-baselines3)."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_SCENARIO = "base_normal_1"
_DEFAULT_MODEL_DIR = _PROJECT_ROOT / "data" / "models" / "ppo_cab"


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
    parser = argparse.ArgumentParser(description="Train PPO on Cab junction (base_normal_1).")
    parser.add_argument("--scenario", type=str, default=_DEFAULT_SCENARIO)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--timesteps", type=int, default=100_000)
    parser.add_argument("--port", type=int, default=8814)
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=_DEFAULT_MODEL_DIR,
        help="Directory for checkpoints and final model",
    )
    parser.add_argument(
        "--save-freq",
        type=int,
        default=10_000,
        help="Checkpoint interval in timesteps (0 to disable intermediate saves)",
    )
    parser.add_argument(
        "--tensorboard",
        action="store_true",
        help="Enable TensorBoard logging (requires: pip install tensorboard)",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Short dev/CI run (500 timesteps)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    _ensure_torch()

    from stable_baselines3 import PPO
    from stable_baselines3.common.monitor import Monitor

    from sim.envs.cab_junction_env import CabJunctionEnv

    args = _parse_args(argv)
    if args.smoke:
        args.timesteps = 500

    args.model_dir.mkdir(parents=True, exist_ok=True)
    run_name = f"ppo_{args.scenario}_seed{args.seed}"
    log_dir = args.model_dir / "logs" / run_name
    log_dir.mkdir(parents=True, exist_ok=True)

    env = Monitor(
        CabJunctionEnv(
            scenario_id=args.scenario,
            seed=args.seed,
            port=args.port,
        ),
        filename=str(log_dir / "monitor.csv"),
    )

    model = PPO(
        "MlpPolicy",
        env,
        verbose=1,
        seed=args.seed,
        tensorboard_log=str(args.model_dir / "tensorboard") if args.tensorboard else None,
    )

    callbacks = []
    if args.save_freq > 0:
        from stable_baselines3.common.callbacks import CheckpointCallback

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
        model.save(str(final_path))
        print(f"Saved final model: {final_path}")
    finally:
        env.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
