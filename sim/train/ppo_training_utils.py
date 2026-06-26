"""Helpers for PPO training (VecNormalize) and eval observation normalization."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from sim.algorithms.ppo_cab_constants import CAB_OBS_DIM, MIN_SANITY_E1_OCC_PCT
from sim.algorithms.ppo_junction_profile import get_ppo_junction_profile
from sim.envs.cab_junction_env import CabJunctionEnv
from sim.envs.junction_env import TlsJunctionEnv
from sim.ppo_run_naming import (
    make_sim_run_id,
    make_training_env_run_id,
    make_training_run_id,
    staging_scenario_id_for_junction_ppo,
)

__all__ = [
    "make_sim_run_id",
    "make_training_env_run_id",
    "make_training_run_id",
    "staging_scenario_id_for_junction_ppo",
]


def default_model_dir_for_junction(
    junction_key: str,
    *,
    project_root: Path | None = None,
) -> Path:
    """Return ``data/models/ppo_<junction>/`` under the project root."""
    root = project_root or Path(__file__).resolve().parent.parent.parent
    profile = get_ppo_junction_profile(junction_key)
    return root / "data" / "models" / profile.model_dir_name


def make_cab_env_factory(
    *,
    scenario_id: str,
    seed: int,
    port: int,
) -> Callable[[], CabJunctionEnv]:
    """Return a zero-arg factory for ``DummyVecEnv``."""

    def _init() -> CabJunctionEnv:
        return CabJunctionEnv(scenario_id=scenario_id, seed=seed, port=port)

    return _init


def make_junction_env_factory(
    *,
    junction_key: str,
    scenario_id: str,
    seed: int,
    port: int,
) -> Callable[[], TlsJunctionEnv]:
    """Return a zero-arg factory for ``DummyVecEnv``."""

    def _init() -> TlsJunctionEnv:
        return TlsJunctionEnv(
            junction_key=junction_key,
            scenario_id=scenario_id,
            seed=seed,
            port=port,
        )

    return _init


def vecnormalize_path_for_model(model_path: Path) -> Path:
    """Default VecNormalize pickle path alongside a ``*_final.zip`` model."""
    name = model_path.name
    if name.endswith("_final.zip"):
        stem = name[: -len("_final.zip")]
        return model_path.with_name(f"{stem}_vecnormalize.pkl")
    return model_path.with_suffix(".vecnormalize.pkl")


def load_vecnormalize_stats(
    vec_path: Path,
    *,
    junction_key: str = "cab",
) -> dict[str, Any] | None:
    """
    Load observation normalization statistics from a saved VecNormalize pickle.

    Returns ``None`` if the file does not exist.
    """
    if not vec_path.is_file():
        return None

    _ensure_torch()
    from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize

    key = junction_key.strip().lower()
    factory = (
        make_cab_env_factory(scenario_id="base_normal_1", seed=42, port=8814)
        if key == "cab"
        else make_junction_env_factory(
            junction_key=key,
            scenario_id="base_normal_1",
            seed=42,
            port=8814,
        )
    )

    venv = DummyVecEnv([factory])
    try:
        vec_norm = VecNormalize.load(str(vec_path), venv)
        return {
            "obs_rms_mean": np.asarray(vec_norm.obs_rms.mean, dtype=np.float64),
            "obs_rms_var": np.asarray(vec_norm.obs_rms.var, dtype=np.float64),
            "clip_obs": float(vec_norm.clip_obs),
            "epsilon": float(vec_norm.epsilon),
        }
    finally:
        venv.close()


def normalize_observation(obs: np.ndarray, stats: dict[str, Any]) -> np.ndarray:
    """Apply the same observation normalization used by ``VecNormalize``."""
    obs_arr = np.asarray(obs, dtype=np.float64).reshape(-1)
    mean = stats["obs_rms_mean"]
    var = stats["obs_rms_var"]
    eps = stats["epsilon"]
    clip_obs = stats["clip_obs"]
    normalized = (obs_arr - mean) / np.sqrt(var + eps)
    clipped = np.clip(normalized, -clip_obs, clip_obs)
    return clipped.astype(np.float32)


def normalize_observation_for_model(
    obs: np.ndarray,
    vec_path: Path | None,
    *,
    junction_key: str = "cab",
) -> np.ndarray:
    """Normalize ``obs`` when a VecNormalize pickle exists; otherwise return raw obs."""
    if vec_path is None:
        return np.asarray(obs, dtype=np.float32)
    stats = load_vecnormalize_stats(vec_path, junction_key=junction_key)
    if stats is None:
        return np.asarray(obs, dtype=np.float32)
    return normalize_observation(obs, stats)


def check_eval_sanity(
    mean_e1_occ_pct: float,
    *,
    min_e1_occ_pct: float = MIN_SANITY_E1_OCC_PCT,
) -> dict[str, Any]:
    """Flag eval rollouts with collapsed E1 occupancy (likely phase starvation)."""
    passed = mean_e1_occ_pct >= min_e1_occ_pct
    return {
        "passed": passed,
        "mean_e1_occ_pct": float(mean_e1_occ_pct),
        "min_e1_occ_pct": float(min_e1_occ_pct),
        "reason": (
            None
            if passed
            else (
                f"mean E1 occupancy {mean_e1_occ_pct:.1f}% < {min_e1_occ_pct:.1f}% "
                "(possible approach starvation — exclude from thesis KPI comparison)"
            )
        ),
    }


def _ensure_torch() -> None:
    try:
        import torch  # noqa: F401
    except OSError as e:
        raise RuntimeError(
            "PyTorch is required to load VecNormalize stats. "
            "Install torch or pass observations without normalization."
        ) from e


def assert_obs_dim(obs: np.ndarray, *, junction_key: str = "cab") -> None:
    expected = (
        CAB_OBS_DIM
        if junction_key.strip().lower() == "cab"
        else get_ppo_junction_profile(junction_key).obs_dim
    )
    if np.asarray(obs).shape != (expected,):
        raise ValueError(f"Expected observation shape ({expected},), got {np.asarray(obs).shape}")
