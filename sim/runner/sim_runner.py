"""SUMO simulation runner — environment validation and future run orchestration."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_env() -> None:
    """Load environment variables from config/.env when present."""
    env_path = _PROJECT_ROOT / "config" / ".env"
    load_dotenv(env_path)


def _sumo_home_bin_sumo() -> tuple[bool, Path | None, str]:
    """Return whether SUMO_HOME is set and $SUMO_HOME/bin/sumo (or .exe) exists."""
    home = os.environ.get("SUMO_HOME", "").strip()
    if not home:
        return False, None, "SUMO_HOME is not set"
    bin_dir = Path(home).expanduser() / "bin"
    for name in ("sumo", "sumo.exe"):
        candidate = bin_dir / name
        if candidate.is_file():
            return True, candidate, ""
    return False, None, f"No sumo executable in {bin_dir}"


def _file_exists(rel: str) -> tuple[bool, str]:
    path = _PROJECT_ROOT / rel
    if path.is_file():
        return True, str(path)
    return False, f"Missing: {path}"


def _valid_json_file(rel: str) -> tuple[bool, str]:
    path = _PROJECT_ROOT / rel
    if not path.is_file():
        return False, f"Missing: {path}"
    try:
        text = path.read_text(encoding="utf-8")
        json.loads(text)
    except json.JSONDecodeError as e:
        return False, f"Invalid JSON: {e}"
    except OSError as e:
        return False, str(e)
    return True, str(path)


def _dir_writable(rel: str) -> tuple[bool, str]:
    path = _PROJECT_ROOT / rel
    if not path.is_dir():
        return False, f"Not a directory: {path}"
    try:
        with tempfile.NamedTemporaryFile(dir=path, delete=True) as f:
            f.write(b"ok")
    except OSError as e:
        return False, str(e)
    return True, str(path)


def _traci_import_and_version(sumo_bin: Path | None) -> tuple[bool, str]:
    """Import traci; report SUMO version from the binary when possible."""
    try:
        import traci  # noqa: F401
    except ImportError as e:
        return False, f"Import failed: {e}"

    if sumo_bin is not None and sumo_bin.is_file():
        try:
            proc = subprocess.run(
                [str(sumo_bin), "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            out = (proc.stdout or proc.stderr or "").strip().splitlines()
            ver = out[0] if out else "unknown"
            return True, ver
        except (OSError, subprocess.TimeoutExpired) as e:
            return True, f"traci OK; could not run {sumo_bin.name} --version: {e}"

    return True, "traci imported (set SUMO_HOME for binary version string)"


def validate_environment() -> bool:
    """
    Verify SUMO layout, required assets, JSON configs, data dirs, and TraCI.

    Loads config/.env via python-dotenv before reading SUMO_HOME.
    Prints a PASS/FAIL table for each check.
    """
    _load_env()

    rows: list[tuple[str, bool, str]] = []

    ok_home, sumo_bin, home_detail = _sumo_home_bin_sumo()
    rows.append(("SUMO_HOME set and $SUMO_HOME/bin/sumo exists", ok_home, home_detail))

    for label, rel in [
        ("sumo_assets/map.net.xml", "sumo_assets/map.net.xml"),
        ("sumo_assets/bus_stop.add.xml", "sumo_assets/bus_stop.add.xml"),
        ("sumo_assets/detector.add.xml", "sumo_assets/detector.add.xml"),
        ("sumo_assets/taz_gate.add.xml", "sumo_assets/taz_gate.add.xml"),
        ("sumo_assets/vtypes.add.xml", "sumo_assets/vtypes.add.xml"),
    ]:
        passed, detail = _file_exists(rel)
        rows.append((label, passed, detail))

    for label, rel in [
        ("config/corridor_config.json (valid JSON)", "config/corridor_config.json"),
        ("config/stochastic_stops.json (valid JSON)", "config/stochastic_stops.json"),
    ]:
        passed, detail = _valid_json_file(rel)
        rows.append((label, passed, detail))

    for label, rel in [
        ("data/raw/ writable", "data/raw"),
        ("data/generated/ writable", "data/generated"),
    ]:
        passed, detail = _dir_writable(rel)
        rows.append((label, passed, detail))

    traci_ok, traci_msg = _traci_import_and_version(sumo_bin)
    rows.append(("Import traci (SUMO version if binary available)", traci_ok, traci_msg))

    # Print table
    name_w = max(len(r[0]) for r in rows)
    status_w = 6
    print()
    print("talamban_sim - environment validation")
    print("=" * (name_w + status_w + 12))
    print(f"{'Check':<{name_w}}  {'Status':<{status_w}}  Detail")
    print("-" * (name_w + status_w + 12))
    all_pass = True
    for name, passed, detail in rows:
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_pass = False
        line = f"{name:<{name_w}}  {status:<{status_w}}"
        if detail:
            line += f"  {detail}"
        print(line)
    print("=" * (name_w + status_w + 12))
    print(f"Overall: {'PASS' if all_pass else 'FAIL'}")
    print()
    return all_pass


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="talamban_sim SUMO runner")
    parser.add_argument(
        "--validate",
        action="store_true",
        help="Run environment checks and exit 0 if all pass, 1 otherwise",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.validate:
        ok = validate_environment()
        return 0 if ok else 1
    print("No action specified. Use --validate to check the environment.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
