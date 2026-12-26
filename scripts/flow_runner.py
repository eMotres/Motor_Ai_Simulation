#!/usr/bin/env python3
"""Service for a host whose flow solver lives in an image of its own (see src/motor_ai_sim/flow_runs/host.py).

    flow_runner.py --root <shared root>/.flow --capabilities caps.json -- <command> [arguments]

The run folder is added as the last argument of the command.  ``caps.json`` says which version of the solver this is (every order names it, and a result of another version is refused),
what it delivers and what measured runs took; the solver writes it itself (``flow_solver.py --can``)::

    {"solver": "0123456789abcdef", "cases": ["gap"], "fineness": ["coarse", "medium", "fine"], "coupled": false, "cpus": 3, "memory_gb": 6,
     "measured": [{"case": "gap", "fineness": "coarse", "coupled": false, "minutes": 3, "cpus": 1, "memory_gb": 0.6}]}

Nothing is installed or started by the application itself.  Standard library only.
"""
from __future__ import annotations

import argparse
import importlib.util
import signal
import threading
from pathlib import Path

_FILE = Path(__file__).resolve().parents[1] / "src" / "motor_ai_sim" / "flow_runs" / "host.py"
_spec = importlib.util.spec_from_file_location("flow_host", _FILE)      # the file alone: the host needs none of the application's packages
host = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(host)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--capabilities", type=Path, required=True)
    p.add_argument("--name", default="host")
    p.add_argument("--at-once", type=int, default=1)
    p.add_argument("--hours", type=float, default=24.0)
    p.add_argument("command", nargs="+")
    a = p.parse_args()
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    host.serve(a.root, a.command, a.capabilities, by=a.name, at_once=max(1, a.at_once), hours=a.hours, stop=stop)


if __name__ == "__main__":
    main()
