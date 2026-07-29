"""Tests for sim.cli_scenarios."""

from __future__ import annotations

import pytest

from sim.cli_scenarios import parse_scenario_ids


def test_parse_scenario_single() -> None:
    assert parse_scenario_ids(scenario="base_peak_1") == ["base_peak_1"]


def test_parse_scenarios_comma_list() -> None:
    assert parse_scenario_ids(scenarios="base_peak_1, base_peak_2") == [
        "base_peak_1",
        "base_peak_2",
    ]


def test_parse_scenario_and_scenarios_merged_deduped() -> None:
    assert parse_scenario_ids(scenario="base_peak_1", scenarios="base_peak_1,base_normal_1") == [
        "base_peak_1",
        "base_normal_1",
    ]


def test_parse_scenario_ids_empty_raises() -> None:
    with pytest.raises(ValueError, match="At least one scenario"):
        parse_scenario_ids()


def test_resolve_default_when_unspecified() -> None:
    from argparse import Namespace

    from sim.cli_scenarios import resolve_scenario_ids_from_args

    args = Namespace(scenario=None, scenarios="")
    assert resolve_scenario_ids_from_args(args, default="base_normal_1") == ["base_normal_1"]
