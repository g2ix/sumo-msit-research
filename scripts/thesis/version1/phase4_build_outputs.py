#!/usr/bin/env python3
"""
Phase 4 — Thesis tables and summary exports.

Reads phase 2–3 CSVs and writes Markdown/LaTeX-friendly tables under
``data/thesis_stats/version1/phase4_tables/``.

Usage::

    python scripts/thesis/version1/phase4_build_outputs.py
    python scripts/thesis/version1/phase4_build_outputs.py --validate
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from thesis_common import (  # noqa: E402
    DEFAULT_OUT_ROOT,
    KPI_COLUMNS,
    ValidationReport,
    read_csv,
    write_csv,
)


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def build_descriptive_table(desc: list[dict[str, str]]) -> str:
    headers = ["Scenario", "Algorithm", "KPI", "n", "Mean", "95% CI"]
    rows: list[list[str]] = []
    for d in desc:
        rows.append(
            [
                d["scenario_id"],
                d["algorithm"],
                d["kpi"],
                d["n"],
                f"{float(d['mean']):.3f}",
                f"[{float(d['ci_low']):.3f}, {float(d['ci_high']):.3f}]",
            ]
        )
    return "# Table — KPI descriptives (mean, 95% CI)\n\n" + _md_table(headers, rows)


def build_paired_table(paired: list[dict[str, str]], comparison: str) -> str:
    subset = [p for p in paired if p["comparison"] == comparison]
    headers = ["Scenario", "KPI", "n pairs", "Mean Δ", "t p", "Wilcoxon p", "Better"]
    rows: list[list[str]] = []
    for p in subset:
        rows.append(
            [
                p["scenario_id"],
                p["kpi"],
                p["n_pairs"],
                f"{float(p['mean_diff']):.3f}",
                f"{float(p['t_p']):.4f}" if p["t_p"] else "",
                f"{float(p['wilcoxon_p']):.4f}" if p["wilcoxon_p"] else "",
                p.get("better_algorithm", ""),
            ]
        )
    title = comparison.replace("_", " ").title()
    return f"# Table — Paired tests: {title}\n\n" + _md_table(headers, rows)


def build_verdict_matrix(paired: list[dict[str, str]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in paired:
        out.append(
            {
                "scenario_id": p["scenario_id"],
                "comparison": p["comparison"],
                "kpi": p["kpi"],
                "n_pairs": p["n_pairs"],
                "significant_either": p.get("significant_either", ""),
                "better_algorithm": p.get("better_algorithm", ""),
                "mean_diff": p.get("mean_diff", ""),
            }
        )
    return out


def validate_phase4(table_dir: Path, desc_count: int, paired_count: int) -> ValidationReport:
    report = ValidationReport(phase="phase4_build_outputs")
    report.add("descriptive_source_rows", desc_count > 0, f"{desc_count} descriptive row(s) read")
    report.add("paired_source_rows", paired_count > 0, f"{paired_count} paired-test row(s) read")
    md_files = list(table_dir.glob("*.md"))
    report.add("markdown_tables_written", len(md_files) >= 3, f"{len(md_files)} .md file(s) in {table_dir}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args(argv)

    out = args.out_dir.expanduser().resolve()
    desc = read_csv(out / "phase2_descriptives.csv")
    paired = read_csv(out / "phase3_paired_tests.csv")
    if not desc or not paired:
        print("Run phase2 and phase3 first.", file=sys.stderr)
        return 1

    table_dir = out / "phase4_tables"
    table_dir.mkdir(parents=True, exist_ok=True)

    (table_dir / "T2_descriptives.md").write_text(build_descriptive_table(desc), encoding="utf-8")
    (table_dir / "T3_actuated_vs_fixed.md").write_text(
        build_paired_table(paired, "actuated_vs_fixed"),
        encoding="utf-8",
    )
    (table_dir / "T4_ppo_comparisons.md").write_text(
        build_paired_table(paired, "ppo_vs_fixed")
        + "\n"
        + build_paired_table(paired, "ppo_vs_actuated"),
        encoding="utf-8",
    )

    verdict = build_verdict_matrix(paired)
    write_csv(
        out / "phase4_verdict_matrix.csv",
        verdict,
        list(verdict[0].keys()) if verdict else ["scenario_id"],
    )

    summary_lines = [
        "# Thesis statistics v1 — run summary",
        "",
        f"- Descriptive groups: {len(desc)}",
        f"- Paired comparisons: {len(paired)}",
        f"- Tables: `{table_dir}`",
        "",
        "## Next steps",
        "",
        "1. Review `phase0_validation_report.txt` for missing seeds.",
        "2. Spot-check `phase1_kpi_per_run.csv` against one known run.",
        "3. Use `T2`–`T4` markdown tables in the thesis chapter.",
    ]
    (out / "phase4_summary.md").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    print(f"Wrote tables under {table_dir}")

    if args.validate:
        report = validate_phase4(table_dir, len(desc), len(paired))
        report.write(out / "phase4_validation_report.txt")
        return 0 if report.ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
