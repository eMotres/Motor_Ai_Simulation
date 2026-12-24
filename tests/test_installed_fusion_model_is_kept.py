"""A model installed from Fusion is not treated as a generated one.

``production.install_model`` puts the Fusion model into the folder of the generated one and leaves that one's ``params.json`` there.  The
page then showed the construction dimensions of the replaced model as those of the Fusion model, and one edit or one "Rebuild now" queued
a build whose last step replaces the whole folder: the installed model would have been gone.  Found 2026-12-24.
"""
from __future__ import annotations

import json

import pytest

from motor_ai_sim import cad_params as CP
from motor_ai_sim.cad import build, rebuild_queue
from motor_ai_sim.routes import construction as C
from motor_ai_sim.routes import model3d as R
from tests.test_cad_refuses_what_it_cannot_draw import shop  # noqa: F401 - fixture
from tests.test_model3d import CFG, DIE, client, env  # noqa: F401 - fixture
from tests.test_model_older_than_the_motor import motor  # noqa: F401 - fixture

URL = f"/api/family/config/{DIE}/{CFG}/cad_params"
REBUILD = f"/api/family/config/{DIE}/{CFG}/cad_rebuild"
INSTALLED = dict(kind="imported", template={"name": "imported", "version": "Fusion X v53"}, cad_overrides_hash="0123456789ab")


def test_the_sheet_of_the_replaced_model_is_not_the_one_of_the_fusion_model(motor):                # noqa: F811
    sheet = [{"name": "ring_t", "freecad_expression": "0.8 mm", "unit": "mm", "value": 0.8, "role": "mechanics"}]
    (CP.model_dir(DIE, CFG) / "params.json").write_text(json.dumps({"user_parameters": sheet}), encoding="utf-8")
    cad_only = lambda: [r[0] for r in R.full_param_rows(DIE, CFG) if CP.CAD_ONLY_LABEL["en"] in r[3]]
    assert CP.read_built_params(DIE, CFG) and cad_only() == ["ring_t"]
    motor["stamp"](**INSTALLED)
    assert CP.read_built_params(DIE, CFG) is None and CP.changed_since_build(CP.read_manifest(DIE, CFG), None, {}) is None
    assert cad_only() == [] and R.full_param_rows(DIE, CFG)                                          # the simulated rows stay
    st = C._status(DIE, CFG, {"ring_t": 0.9})                                                       # nothing on this page can make it old
    assert st["state"] == "current" and st["stale"] is False


def test_the_page_says_where_the_construction_is_changed_and_queues_nothing(motor, env):            # noqa: F811
    motor["stamp"](**INSTALLED)
    r = client.get(URL, headers=env["admin"])
    assert r.status_code == 200 and r.json()["available"] is False and "installed from Fusion (Fusion X v53)" in r.json()["reason"]
    csv_file = {"file": ("p.csv", b"Name,Unit,Expression,Value\nring_t,mm,0.9,0.9\n", "text/csv")}
    for method, url, kw in (("PUT", URL, {"json": {"values": {"ring_t": 0.9}}}), ("POST", URL + "/import?dry_run=0", {"files": csv_file}), ("POST", REBUILD, {})):
        r = client.request(method, url, headers=env["admin"], **kw)
        assert r.status_code == 409 and "installed from Fusion" in r.json()["detail"], (method, url, r.status_code, r.text[:300])
    assert rebuild_queue.read(CP.cad_root(), DIE, CFG) is None


def test_a_generated_model_can_still_be_rebuilt(motor, env):                                        # noqa: F811
    assert client.post(REBUILD, headers=env["admin"]).status_code == 200
    assert rebuild_queue.read(CP.cad_root(), DIE, CFG)["state"] == "pending"


def test_the_build_itself_keeps_the_installed_model(shop, tmp_path, capsys, monkeypatch):           # noqa: F811
    out = tmp_path / "cad" / "Die X" / "L10"
    out.mkdir(parents=True)
    (out / "manifest.json").write_text(json.dumps(INSTALLED), encoding="utf-8")
    (out / "X_active.step").write_text("the Fusion model", encoding="utf-8")
    assert shop["run"]() == 3 and shop["ran"] == [] and "installed from Fusion (Fusion X v53)" in capsys.readouterr().out
    assert (out / "X_active.step").read_text(encoding="utf-8") == "the Fusion model"
    argv = ["build", "--die", "Die X", "--config", "L10", "--dies-dir", str(tmp_path / "dies"), "--out-root", str(tmp_path / "cad"), "--replace-installed"]
    assert build.main(argv) == 4 and shop["ran"] == ["build_model.py"]                               # on demand it goes on
    (out / "manifest.json").write_text(json.dumps(dict(INSTALLED, kind="store")), encoding="utf-8")
    assert shop["run"]() == 4                                                                       # a generated one is replaced as before
