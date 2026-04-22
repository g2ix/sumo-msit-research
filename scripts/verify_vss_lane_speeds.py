"""Sample TraCI lane max speeds on a VSS-controlled lane (proof VSS is active).

SUMO applies each VSS <step> from the first simulation step *strictly after* the
step time (with step-length 0.1s, a step at 23401 shows in lane.getMaxSpeed once
time >= 23401.1). Re-run after building routes so vss.add.xml is current.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# SUMO tools
sumo_home = os.environ.get("SUMO_HOME", "").strip()
if sumo_home:
    tools = str(Path(sumo_home) / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)

import traci  # noqa: E402

LANE = "1472066136#22_0"  # first bottleneck VSS lane in vss.add.xml
SAMPLES = [
    (23150.0, "before VSS step 23401; expect ~5 km/h (1.389 m/s)"),
    (23401.0, "at VSS step 23401 (may apply next sub-step)"),
    (23410.0, "after 23401; expect ~2 km/h (0.556 m/s)"),
]


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    cfg = root / "data" / "generated" / "base_peak_1_42.sumocfg"
    if not cfg.is_file():
        print(f"Missing {cfg}; run route_builder for base_peak_1 first.", file=sys.stderr)
        return 1

    traci.start([sumolib_binary("sumo"), "-c", str(cfg), "--no-step-log", "true"])
    try:
        print(f"VSS lane: {LANE}")
        print(f"sumocfg: {cfg}")
        for t_target, note in SAMPLES:
            while traci.simulation.getTime() < t_target:
                traci.simulationStep()
            t = traci.simulation.getTime()
            vmax = traci.lane.getMaxSpeed(LANE)
            print(f"t={t:.1f}s  lane.getMaxSpeed={vmax:.6f} m/s  ({note})")
    finally:
        traci.close()
    return 0


def sumolib_binary(name: str) -> str:
    bindir = Path(sumo_home) / "bin"
    for ext in (".exe", ""):
        p = bindir / f"{name}{ext}"
        if p.is_file():
            return str(p)
    return name


if __name__ == "__main__":
    if not sumo_home:
        print("Set SUMO_HOME", file=sys.stderr)
        sys.exit(1)
    raise SystemExit(main())
