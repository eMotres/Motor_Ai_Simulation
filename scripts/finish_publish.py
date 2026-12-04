"""Finish a revision publish that stopped half way.  DRY RUN by default; ``--apply`` writes (and sends the standard alert: the Discussion line and the digest).

    docker exec -w /app deploy-api-green-1 env PYTHONPATH=/app/src python scripts/finish_publish.py "<die>" "<config>" 1.6 [--apply] [--urgent]

Only what the revision lacks is done (see production/finish_publish.py); a second run finds nothing.  ``--urgent`` mails the members now instead of the daily digest.
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("die")
    ap.add_argument("config")
    ap.add_argument("number")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--urgent", action="store_true")
    a = ap.parse_args(argv)
    from motor_ai_sim.production import finish_publish
    print(json.dumps(finish_publish.finish_publish(a.die, a.config, a.number, apply=a.apply, urgent=a.urgent), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
