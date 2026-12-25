"""Pull the peer region's account directory entries (docs/regions/DESIGN.md section 8) - the 5-minute timer.

    python -m motor_ai_sim.regions.directory_sync
    python -m motor_ai_sim.regions.directory_sync --check [--names]     accounts whose home is not clear; changes nothing

The same thing ``POST /api/admin/regions/directory/sync`` does for an admin, without a sign-in: the signed peer channel is
the credential.  Exit codes: 0 synced, 4 the peer did not answer (the last sync stays), 6 single-region mode.
"""
from __future__ import annotations

import sys
from typing import Any, Dict, Optional

from motor_ai_sim.regions import config as RC
from motor_ai_sim.regions import peer as P
from motor_ai_sim.regions import store as RS


def sync(transport: Any = None) -> Dict[str, Any]:
    """-> ``{ok, entries, updated}`` or ``{ok: False, code}``; stores nothing when the peer does not answer."""
    if not RC.peer_configured():
        return {"ok": False, "code": "single_region"}
    got = P.get("/directory", **({"transport": transport} if transport is not None else {}))
    if not isinstance(got, dict) or RC.norm_region(got.get("region")) != RC.peer_region():
        return {"ok": False, "code": "peer_unreachable"}
    doc = RS.store_remote_directory(got.get("entries") or {}, RC.peer_region())
    return {"ok": True, "entries": len(doc["entries"]), "updated": doc["updated"]}


def main(argv: Optional[list] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m motor_ai_sim.regions.directory_sync")
    ap.add_argument("--check", action="store_true", help="count the accounts whose home is not clear, by the last sync; changes nothing")
    ap.add_argument("--names", action="store_true", help="with --check: print the addresses too")
    a = ap.parse_args(argv or [])
    if a.check:
        import json
        res = RS.unsettled()
        for row in [*res["both"], *res["unknown_to_peer"]]:
            if not a.names:
                del row["email"]
        print(json.dumps({**res, "counts": {k: len(res[k]) for k in ("both", "unknown_to_peer")}}, indent=1))
        return 0
    res = sync()
    print(res)
    return 0 if res["ok"] else (6 if res.get("code") == "single_region" else 4)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
