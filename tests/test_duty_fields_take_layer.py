"""An agent account in a take reads the field maps it filed there (2026-12-21).

``duty_fields.fields_dir`` writes into the take layer for any caller that has
one (an administrator or an agent account), but ``_runs_roots`` (what ``load``,
``have`` and the stored-map routes read) added the take layer for a verified
administrator only.  An agent's coupled run in a take filed its em / thermal /
rotor-stress maps and every read of them answered "not computed".

Under test: as an agent account holding a take of the die, a map filed in the
take is written into the take layer, ``load`` / ``have`` find it, and the
catalogue's copy stays untouched; the same account WITHOUT the take id reads the
catalogue only (another session must not see the holder's working copy).
"""
from __future__ import annotations

from contextlib import ExitStack

import numpy as np
import pytest

from motor_ai_sim import duty_fields as df
from motor_ai_sim import takes
from motor_ai_sim import workspace as W

DIE, CFG, DUTY = "Generic Die 1", "L50", "rated"
AGENT = "agent2@example.com"


def _entry(b=0.5):
    p = np.array([[0.0, 1.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]])
    t = np.array([[0, 1], [1, 3], [2, 2]])
    return {"field": {"P_mm": p, "T": t, "Bx": np.array([b, b]), "By": np.array([0.0, 0.0])},
            "scalars": {"rpm": 3000.0}, "meta": {"computed_at": "2026-12-21T12:00:00"}}


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv(W.ENV_WORKSPACES_ROOT, str(tmp_path / "workspaces"))
    monkeypatch.setattr(takes, "path", lambda: tmp_path / "takes.json")
    monkeypatch.delenv("MOTRES_TAKE_ENFORCE", raising=False)
    monkeypatch.setattr(W, "is_verified_admin_request", lambda: False)   # an agent account is never an admin
    monkeypatch.setattr(W, "is_agent_request", lambda: True)

    def as_(take_id=""):
        es = ExitStack()
        es.enter_context(W.use_workspace(W.workspace_for_identity(AGENT)))
        es.enter_context(W.use_caller({"id": AGENT, "is_admin": False, "role": "user",
                                       "solve_exempt": True}))
        tok = takes.set_request_take_id(take_id)
        es.callback(takes.reset_request_take_id, tok)
        return es

    t = takes.create(DIE, CFG, "config", AGENT, "US · test", "recompute", "fp")
    layer = takes.layer_dir(t["id"]) / "dies" / DIE
    layer.mkdir(parents=True)
    (layer / "die.yaml").write_text("name: %s\n" % DIE, encoding="utf-8")
    return {"take": t, "layer": layer, "as_": as_}


def test_the_agent_reads_what_it_filed_in_its_take(lab):
    with lab["as_"](lab["take"]["id"]):
        assert W.take_dies_dir() is not None
        path = df.save(DIE, CFG, DUTY, "em", _entry())
        assert path and str(lab["layer"]) in path, path             # written into the take layer
        got = df.load(DIE, CFG, DUTY, "em")
        assert got is not None, "the holder's own map is not read back"
        np.testing.assert_allclose(got["b_mag_per_tri"], [0.5, 0.5])
        assert [r["kind"] for r in df.have(DIE, CFG).get(DUTY, [])] == ["em"]


def test_without_the_take_id_the_same_account_reads_the_catalogue(lab):
    with lab["as_"](lab["take"]["id"]):
        df.save(DIE, CFG, DUTY, "em", _entry())
    with lab["as_"](""):
        assert W.take_dies_dir() is None
        assert df.load(DIE, CFG, DUTY, "em") is None
