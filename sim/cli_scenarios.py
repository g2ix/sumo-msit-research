"""Shared CLI helpers for resolving one or many scenario ids."""

from __future__ import annotations

import argparse


def parse_scenario_ids(*, scenario: str | None = None, scenarios: str | None = None) -> list[str]:
    """Resolve ``--scenario`` and/or ``--scenarios`` to a deduped, order-preserving list."""
    ids: list[str] = []
    seen: set[str] = set()
    for raw in (scenario, scenarios):
        if not raw:
            continue
        for part in raw.split(","):
            sid = part.strip()
            if not sid or sid in seen:
                continue
            seen.add(sid)
            ids.append(sid)
    if not ids:
        raise ValueError("At least one scenario id required (--scenario or --scenarios)")
    return ids


def add_scenario_arguments(
    parser: argparse.ArgumentParser,
    *,
    default_scenario: str | None = None,
    scenario_help: str = "Scenario id (e.g. base_peak_1)",
    scenarios_help: str = "Comma-separated scenario ids (e.g. base_peak_1,base_peak_2)",
) -> None:
    """Register ``--scenario`` and ``--scenarios`` on *parser*."""
    parser.add_argument("--scenario", type=str, default=default_scenario, help=scenario_help)
    parser.add_argument("--scenarios", type=str, default="", help=scenarios_help)


def resolve_scenario_ids_from_args(
    args: argparse.Namespace,
    *,
    default: str | None = None,
) -> list[str]:
    """Read ``scenario`` / ``scenarios`` from parsed CLI args."""
    scenario = getattr(args, "scenario", None)
    scenarios = getattr(args, "scenarios", None) or None
    if not scenario and not scenarios and default:
        return [default]
    return parse_scenario_ids(scenario=scenario, scenarios=scenarios)
