"""Two saves of the live machine file at the same moment keep both changes (geometry or simulation beside mesh or winding)."""
from __future__ import annotations

import threading

import pytest
import yaml

from motor_ai_sim import config as C
from motor_ai_sim.json_store import atomic_write_text, lock_for
from tests.test_route_input_validation import _preserve_config, client  # noqa: F401  (fixtures)


@pytest.mark.parametrize("save", [
    lambda c: c.put("/api/geometry", json={"tooth_width": float(c.get("/api/geometry").json()["tooth_width"]) + 0.01}),
    lambda c: c.patch("/api/simulation/config", json={"rpm": 1234.0}),
], ids=["geometry", "simulation"])
def test_a_save_waits_for_the_one_that_is_under_way(client, save):  # noqa: F811
    path, answer = str(C.config_path()), []
    t = threading.Thread(target=lambda: answer.append(save(client)))
    with lock_for(path):
        doc = yaml.safe_load(open(path, encoding="utf-8"))
        t.start()
        t.join(3.0)
        assert t.is_alive(), "it read the file while somebody else was changing it"
        doc.setdefault("mesh", {})["probe"] = 7
        atomic_write_text(path, yaml.dump(doc, allow_unicode=True, sort_keys=False))
    t.join(60.0)
    assert answer and answer[0].status_code == 200, answer and answer[0].text[:300]
    assert yaml.safe_load(open(path, encoding="utf-8"))["mesh"]["probe"] == 7
