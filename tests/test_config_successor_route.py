"""GET /api/family/config_successor reads the manifests where config_move wrote them: under the SHARED root for a shared die."""
from __future__ import annotations

import json

from tests.test_take_promote_http import CFG, DIE, OWNER, stack  # noqa: F401


def _seed(root, die, frm, to, mode="rename"):
    d = root / ".config_moves" / f"20261208-100000 {die}~{frm}"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"mode": mode, "from": f"{die}/{frm}", "to": f"{die}/{to}", "status": "done"}), encoding="utf-8")


def test_the_route_finds_a_manifest_under_the_shared_root(stack):
    c = stack
    shared_root = c.shared.parent.parent            # c.shared is <shared root>/dies/<die>, the folder config_move starts from
    _seed(shared_root, DIE, CFG, "L-renamed")
    r = c.get("/api/family/config_successor", params={"die": DIE, "config": CFG}, headers=c.hdr(OWNER))
    assert r.status_code == 200, r.text
    assert r.json() == {"to": {"die": DIE, "config": "L-renamed"}}
    nothing = c.get("/api/family/config_successor", params={"die": DIE, "config": "never-moved"}, headers=c.hdr(OWNER))
    assert nothing.json() == {"to": None}
