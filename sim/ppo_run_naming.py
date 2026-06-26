"""Run id helpers for junction PPO training and junction-tagged simulation runs."""

from __future__ import annotations

import re
import time
from pathlib import Path

from sim.algorithms.ppo_junction_profile import PPO_JUNCTION_KEYS

JUNCTION_KEYS: tuple[str, ...] = PPO_JUNCTION_KEYS


def staging_scenario_id_for_junction_ppo(
    scenario_id: str,
    junction_key: str,
) -> str:
    """
    R-staging folder for PPO **training** episode rollouts (``ppo_<junction>_<scenario>_…``).

    Example: ``ppo_usc2_base_normal_1``.
    """
    key = junction_key.strip().lower()
    return f"ppo_{key}_{scenario_id}"


def make_training_run_id(
    *,
    scenario_id: str,
    seed: int,
    junction_key: str,
    timestamp_ms: int | None = None,
) -> str:
    """
    Training artifact id (checkpoints, final model, TensorBoard).

    Pattern: ``ppo_<junction>_<scenario>_seed<seed>_<ts>``.
    """
    ts_ms = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    prefix = staging_scenario_id_for_junction_ppo(scenario_id, junction_key)
    return f"{prefix}_seed{seed}_{ts_ms}"


def make_training_env_run_id(
    *,
    scenario_id: str,
    seed: int,
    junction_key: str,
    timestamp_ms: int | None = None,
) -> str:
    """
    SUMO folder during PPO **training** episodes (``TlsJunctionEnv``).

    Pattern: ``ppo_<junction>_<scenario>_<seed>_<ts>``.
    """
    ts_ms = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    prefix = staging_scenario_id_for_junction_ppo(scenario_id, junction_key)
    return f"{prefix}_{seed}_{ts_ms}"


def make_sim_run_id(
    *,
    scenario_id: str,
    algorithm: str,
    seed: int,
    junction_key: str,
    timestamp_ms: int | None = None,
) -> str:
    """
    SUMO folder for junction-tagged **simulation** runs (eval PPO, fixed, actuated).

    Pattern: ``<scenario>_<junction>_<algorithm>_<seed>_<ts>``

    Examples::

        base_normal_1_cab_ppo_60_1782303122382
        base_normal_1_usc2_ppo_60_1782303122382
        base_normal_1_puv_scaled2x_cab_actuated_56_1780848860423
    """
    key = junction_key.strip().lower()
    if key not in JUNCTION_KEYS:
        valid = ", ".join(JUNCTION_KEYS)
        raise ValueError(f"Unknown junction key {junction_key!r}; use one of: {valid}")
    algo = str(algorithm).strip().lower()
    ts_ms = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    return f"{scenario_id}_{key}_{algo}_{seed}_{ts_ms}"


_MODEL_TAG_RE = re.compile(r"_seed(\d+(?:_\d+)?)_final$")


def model_tag_from_checkpoint_path(model_path: Path | str) -> str:
    """
    Short tag for a trained policy checkpoint used in PPO **eval** run ids.

    Examples::

        ppo_cab_ppo_base_normal_1_seed42_final.zip -> seed42_final
        ppo_base_normal_1_seed56_final.zip        -> seed56_final
        ppo_usc2_base_normal_1_seed56_1782226158600_final.zip
            -> seed56_1782226158600_final
    """
    stem = Path(model_path).name
    if stem.lower().endswith(".zip"):
        stem = stem[:-4]
    m = _MODEL_TAG_RE.search(stem)
    if not m:
        raise ValueError(
            f"Cannot derive model tag from checkpoint filename {Path(model_path).name!r}; "
            "expected …_seed<seed>[_<train_ts>]_final.zip",
        )
    return f"seed{m.group(1)}_final"


def make_ppo_eval_run_id(
    *,
    scenario_id: str,
    junction_key: str,
    model_path: Path | str,
    eval_seed: int,
    timestamp_ms: int | None = None,
) -> str:
    """
    SUMO folder for junction PPO **evaluation** rollouts (loaded ``.zip`` policy).

    Pattern: ``<scenario>_<junction>_<model_tag>_ppo_<eval_seed>_<ts>``

    The eval seed is the simulation RNG seed (demand); ``model_tag`` identifies which
    trained checkpoint was rolled out (e.g. ``seed56_final`` vs ``seed42_final``).

    Examples::

        base_normal_1_cab_seed56_final_ppo_60_1782303122382
        base_normal_1_usc2_seed56_1782226158600_final_ppo_56_1782300419446
        base_normal_1_puv_scaled4x_cab_seed56_final_ppo_56_1782134758919
    """
    key = junction_key.strip().lower()
    if key not in JUNCTION_KEYS:
        valid = ", ".join(JUNCTION_KEYS)
        raise ValueError(f"Unknown junction key {junction_key!r}; use one of: {valid}")
    model_tag = model_tag_from_checkpoint_path(model_path)
    ts_ms = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    return f"{scenario_id}_{key}_{model_tag}_ppo_{int(eval_seed)}_{ts_ms}"
