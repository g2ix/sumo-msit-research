#!/usr/bin/env python3
"""
Orchestrator for thesis statistics pipeline v1 (Phases 0–5).

Runs phases sequentially. Use ``--phase N`` to run a single phase, or
``--through N`` to run phases 0..N inclusive.

Usage::

    # KPI pipeline (phases 0–4)
    python scripts/thesis/version1/run_thesis_statistics.py --through 4 --validate

    # Include GEH/MAPE calibration (phase 5)
    python scripts/thesis/version1/run_thesis_statistics.py --through 5 --validate

    # Step by step
    python scripts/thesis/version1/run_thesis_statistics.py --phase 0 --validate
    python scripts/thesis/version1/run_thesis_statistics.py --phase 5 --junctions cab --validate
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from thesis_common import CORE_SCENARIOS, DEFAULT_JICA_FLOWS, DEFAULT_OUT_ROOT, DEFAULT_RUNS_ROOT  # noqa: E402

PHASE_SCRIPTS: dict[int, str] = {
    0: "phase0_run_index.py",
    1: "phase1_extract_kpis.py",
    2: "phase2_descriptives.py",
    3: "phase3_paired_tests.py",
    4: "phase4_build_outputs.py",
    5: "phase5_extract_geh_mape.py",
}


def _run_phase(
    phase: int,
    *,
    python: str,
    extra_args: list[str],
) -> int:
    script = _SCRIPT_DIR / PHASE_SCRIPTS[phase]
    cmd = [python, str(script), *extra_args]
    print(f"\n{'=' * 60}\nRunning Phase {phase}: {script.name}\n{'=' * 60}")
    result = subprocess.run(cmd, check=False)
    return int(result.returncode)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", type=int, choices=sorted(PHASE_SCRIPTS), default=None)
    parser.add_argument("--through", type=int, choices=sorted(PHASE_SCRIPTS), default=None)
    parser.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument("--scenarios", type=str, default=",".join(CORE_SCENARIOS))
    parser.add_argument("--seeds", type=str, default="")
    parser.add_argument("--ppo-junction", type=str, default="cab")
    parser.add_argument("--ppo-model-tag", type=str, default="")
    parser.add_argument("--require-n", type=int, default=None)
    parser.add_argument("--min-n", type=int, default=2)
    parser.add_argument("--min-pairs", type=int, default=3)
    parser.add_argument("--jica-flows", type=Path, default=DEFAULT_JICA_FLOWS)
    parser.add_argument("--junctions", type=str, default="", help="Phase 5: cab or cab,usc3")
    parser.add_argument("--min-bins", type=int, default=1, help="Phase 5 validation min bins/run")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.phase is None and args.through is None:
        args.through = 4

    phases = [args.phase] if args.phase is not None else list(range(0, args.through + 1))

    shared: list[str] = [
        "--out-dir",
        str(args.out_dir.expanduser().resolve()),
    ]
    if args.dry_run:
        shared.append("--dry-run")
    if args.validate:
        shared.append("--validate")

    # Phases 0/1/5 scan run folders or need scenario/seed filters.
    phase_filter: list[str] = []
    if args.scenarios:
        phase_filter.extend(["--scenarios", args.scenarios])
    if args.seeds:
        phase_filter.extend(["--seeds", args.seeds])

    phase0_extra = [
        "--runs-root",
        str(args.runs_root.expanduser().resolve()),
        "--ppo-junction",
        args.ppo_junction,
    ]
    if args.ppo_model_tag:
        phase0_extra.extend(["--ppo-model-tag", args.ppo_model_tag])
    if args.require_n is not None:
        phase0_extra.extend(["--require-n", str(args.require_n)])

    phase1_extra = [
        "--runs-root",
        str(args.runs_root.expanduser().resolve()),
        "--ppo-junction",
        args.ppo_junction,
    ]
    if args.ppo_model_tag:
        phase1_extra.extend(["--ppo-model-tag", args.ppo_model_tag])

    phase5_extra = [
        "--runs-root",
        str(args.runs_root.expanduser().resolve()),
        "--ppo-junction",
        args.ppo_junction,
        "--jica-flows",
        str(args.jica_flows.expanduser().resolve()),
        "--min-bins",
        str(args.min_bins),
    ]
    if args.ppo_model_tag:
        phase5_extra.extend(["--ppo-model-tag", args.ppo_model_tag])
    if args.junctions:
        phase5_extra.extend(["--junctions", args.junctions])

    exit_code = 0
    for phase in phases:
        extra = list(shared)
        if phase in (0, 1, 5):
            extra = phase_filter + extra
        if phase == 0:
            extra = phase0_extra + extra
        elif phase == 1:
            extra = phase1_extra + extra
        elif phase == 2 and args.min_n:
            extra.extend(["--min-n", str(args.min_n)])
        elif phase == 3 and args.min_pairs:
            extra.extend(["--min-pairs", str(args.min_pairs)])
        elif phase == 5:
            extra = phase5_extra + extra

        code = _run_phase(phase, python=sys.executable, extra_args=extra)
        if code != 0:
            print(
                f"\nPhase {phase} failed (exit {code}). "
                "Fix validation report before continuing.",
                file=sys.stderr,
            )
            return code
        if args.validate:
            report = args.out_dir / f"phase{phase}_validation_report.txt"
            if report.is_file():
                print(f"Validation report: {report}")
            else:
                print(f"Note: no validation report for phase {phase} (may be optional).")

    print(f"\nDone. Outputs under {args.out_dir.expanduser().resolve()}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
