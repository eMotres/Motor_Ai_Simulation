"""One-off repair: drop the part links to files a published revision superseded (owner 2026-12-04).  DRY RUN by default; ``--apply`` writes.

Idempotent: a second run finds nothing.  Only the parts' drawing / STEP pointers move (the files, documents and revision records stay); every changed
production gets one audit entry.  Run in the API container:

    docker exec -w /app deploy-api-green-1 env PYTHONPATH=/app/src python scripts/repair_superseded_links.py [--apply]
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="write the changes (default: list only)")
    args = ap.parse_args(argv)
    from motor_ai_sim.production import superseded_links
    rows = superseded_links.repair_all(apply=args.apply)
    print(json.dumps({"applied": bool(args.apply), "productions": rows}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
