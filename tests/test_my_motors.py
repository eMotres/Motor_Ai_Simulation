"""My motors (``routes/my_motors.py``) and the catalogue's duplicate (``POST /api/catalog/{id}/duplicate``): a person makes, renames, shares and deletes copies of
his own.  A copy is his for good, so a motor he sees by a grant is not copied (``motor_access.may_be_copied``).

Everything runs twice: ``flat`` (one catalogue and one store, the workstation) and ``layered`` (one workspace per account, the servers).  Made-up motors and
people in a temporary folder.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from motor_ai_sim import motor_access as MA
from motor_ai_sim import users as U
from motor_ai_sim import workspace as W
from motor_ai_sim.api import app

OPEN, HELD, LISTED, MINE = "OPEN 40", "HELD 40", "LISTED 40", "MINE 40"
DUTY = "rated"
ADMIN, PLAIN, CLIENT = "admin@example.test", "plain@example.test", "client@example.test"
BY_DIE, BY_CONFIG, BY_ALL = "by-die@example.test", "by-config@example.test", "by-all@example.test"
client = TestClient(app)


def _die(folder: Path, name: str, **configs) -> None:
    """A die with its configurations; the value of each is its ``visibility`` line (None: it follows the die)."""
    d = folder / name
    d.mkdir(parents=True)
    (d / "die.yaml").write_text(yaml.safe_dump({
        "name": name, "locked": False, "created": "2026-12-24T10:00:00",
        "geometry": {"num_slots": 12, "num_poles": 14, "stator_diameter": 40.0, "magnet_height": 3.0, "motor_length": 40.0}}, sort_keys=False), encoding="utf-8")
    for cfg, visibility in configs.items():
        doc = {"name": cfg, "die": name, "role": "motor", "geometry_overrides": {"motor_length": 40.0, "wire_height": 1.0}, "winding": {"connection": "star"},
               "materials": {"magnet": "N42SH", "stator_core": "20SW1200"},
               "duties": [{"name": DUTY, "mode": "motor", "saved_at": "2026-12-24T10:00:00", "current_arms": 85.0, "rpm": 6000.0, "gamma_deg": 12.0, "note": ""}]}
        (d / f"{cfg}.yaml").write_text(("visibility: %s\n" % visibility if visibility else "") + yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def _library(folder: Path) -> None:
    """The catalogue cards and the presets behind them, named like the configurations."""
    names = {"open": f"{OPEN} A", "held": f"{HELD} A", "priv": f"{HELD} C"}
    (folder / "motor_catalog.json").write_text(json.dumps({"tiers": [], "diameters_mm": [40], "motors": [
        {"id": "cat_" + k, "name": n, "diameter_mm": 40, "preset": "p_" + k, "owner": "admin", "passport": {"passport": {"L0_mm": 40.0}}}
        for k, n in names.items()]}), encoding="utf-8")
    (folder / "motor_presets.json").write_text(json.dumps({
        "p_" + k: {"id": "p_" + k, "name": n, "owner": "admin", "geometry": {"stator_diameter": 40.0}, "simulation": {"rpm": 6000}}
        for k, n in names.items()}), encoding="utf-8")


@pytest.fixture(params=["flat", "layered"])
def stack(request, tmp_path, monkeypatch):
    from motor_ai_sim import auth
    from motor_ai_sim.routes import catalog as cat, family as fam, my_motors as mm, presets as pre
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(MA, "_DIE_ACCESS_FILE", tmp_path / "die_access.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-not-the-real-one")
    monkeypatch.delenv("CATALOG_GRANT_ALL_REGISTERED", raising=False)
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    layered = request.param == "layered"
    if layered:
        library = tmp_path / "shared"
        dies = library / "dies"
        for d in (dies, tmp_path / "published", tmp_path / "works", tmp_path / "identity"):
            d.mkdir(parents=True)
        shutil.copy2(Path(__file__).resolve().parents[1] / "config" / "motor_config.yaml", library / "motor_config.yaml")
        for name, folder in (("WORKSPACES_ROOT", "works"), ("SHARED_ROOT", "shared"), ("PUBLISHED_ROOT", "published")):
            monkeypatch.setenv(name, str(tmp_path / folder))
        for module, name in ((fam, "_DIES_DIR"), (cat, "_CATALOG_PATH"), (pre, "_PRESETS_PATH"), (mm, "_STORE")):
            monkeypatch.delitem(module.__dict__, name, raising=False)       # the paths of the caller's workspace, not one pinned by another test
        monkeypatch.setattr(pre, "_PRESETS_ENV", None)
        monkeypatch.setattr("motor_ai_sim.config.DEFAULT_CONFIG_PATH", str(tmp_path / "identity" / "motor_config.yaml"))
    else:
        library, dies = tmp_path, tmp_path / "dies"
        dies.mkdir()
        monkeypatch.setattr(fam, "_DIES_DIR", dies)
        for module, name, file in ((cat, "_CATALOG_PATH", "motor_catalog.json"), (pre, "_PRESETS_PATH", "motor_presets.json"), (mm, "_STORE", "user_motors.json")):
            monkeypatch.setitem(module.__dict__, name, tmp_path / file)
    _die(dies, OPEN, A=None)
    _die(dies, HELD, A=None, B="public", C="private")
    _die(dies, LISTED, A=None)
    _library(library)
    for cache in (fam._TREE_CACHE, MA._CFG_VIS_CACHE):
        cache.clear()
    cat._REF_CACHE.update({"key": None, "cards": []})
    MA.set_die_access(OPEN, visibility="public")
    MA.set_die_access(LISTED, visibility="selected", clients=[CLIENT])
    for email, role in ((ADMIN, "admin"), (PLAIN, "user"), (CLIENT, "user"), (BY_DIE, "engineer"), (BY_CONFIG, "engineer"), (BY_ALL, "engineer")):
        U.create_user(email, "a long and odd pass phrase 4711", role=role, name=email.split("@")[0].title())
    U.set_motor_grants(BY_DIE, all_motors=False, dies=[HELD])
    U.set_motor_grants(BY_CONFIG, all_motors=False, dies=[], configs=[f"{HELD}/C"])
    U.set_motor_grants(BY_ALL, all_motors=True)
    yield {"layered": layered, "tmp": tmp_path, "library": library, "env": monkeypatch}
    for cache in (fam._TREE_CACHE, MA._CFG_VIS_CACHE):
        cache.clear()
    cat._REF_CACHE.update({"key": None, "cards": []})


def _hdr(email):
    return {"Authorization": f"Bearer {U.issue_token(email)}"} if email else {}


def _folder(stack, email) -> Path:
    """Where this account's own files lie."""
    return stack["tmp"] / "works" / W.workspace_id(email) if stack["layered"] else stack["tmp"]


def _duplicate(email, die, cfg, **more):
    return client.post("/api/my_motors/duplicate", headers=_hdr(email), json={"die": die, "config": cfg, **more})


def _lists(email) -> dict:
    r = client.get("/api/my_motors", headers=_hdr(email))
    assert r.status_code == 200, r.text
    return r.json()


# ── My motors ──────────────────────────────────────────────────────────────────────

def test_a_copy_is_made_renamed_and_deleted(stack):
    r = _duplicate(PLAIN, OPEN, "A", duty=DUTY, name="  my forty  ")
    assert r.status_code == 200, r.text
    made = r.json()["motor"]
    assert (made["name"], made["owner"], made["shared"], made["src"]) == ("my forty", PLAIN, False, {"die": OPEN, "config": "A", "duty": DUTY})
    assert made["machine"]["stator_diameter"] == 40.0
    path = f"/api/my_motors/{made['id']}"
    assert client.get(path + "/payload", headers=_hdr(PLAIN)).json() == client.get(f"/api/family/payload/{OPEN}/A?duty={DUTY}", headers=_hdr(PLAIN)).json()
    second = _duplicate(PLAIN, OPEN, "A").json()["motor"]["id"]                                 # the store has a first motor by now
    assert {m["name"] for m in _lists(PLAIN)["mine"]} == {"my forty", f"{OPEN} / A"}

    assert client.patch(path, headers=_hdr(PLAIN), json={"name": "forty, 12 turns"}).status_code == 200
    assert client.patch(path, headers=_hdr(PLAIN), json={"name": "   "}).status_code == 422
    assert {m["name"] for m in _lists(PLAIN)["mine"]} == {"forty, 12 turns", f"{OPEN} / A"}
    assert list(json.loads((_folder(stack, PLAIN) / "user_motors.json").read_text(encoding="utf-8"))) == [PLAIN]

    assert client.delete(path, headers=_hdr(PLAIN)).status_code == 200
    assert [m["id"] for m in _lists(PLAIN)["mine"]] == [second]
    assert client.get(path + "/payload", headers=_hdr(PLAIN)).status_code == client.delete(path, headers=_hdr(PLAIN)).status_code == 404


def test_a_copy_belongs_to_the_person_who_made_it(stack):
    path = "/api/my_motors/" + _duplicate(PLAIN, OPEN, "A").json()["motor"]["id"]
    for other in (CLIENT, ADMIN):
        assert _lists(other)["mine"] == _lists(other)["shared"] == []
        assert client.get(path + "/payload", headers=_hdr(other)).status_code == 404
        assert client.patch(path, headers=_hdr(other), json={"name": "x"}).status_code == 404
        assert client.post(path + "/share", headers=_hdr(other)).status_code == client.delete(path, headers=_hdr(other)).status_code == 404
    assert [m["name"] for m in _lists(PLAIN)["mine"]] == [f"{OPEN} / A"]


def test_a_shared_copy_is_read_by_the_others_of_the_same_store_until_it_is_taken_back(stack):
    made = _duplicate(PLAIN, OPEN, "A").json()["motor"]["id"]
    path = f"/api/my_motors/{made}"
    assert _lists(PLAIN)["can_share"] is not stack["layered"]
    if stack["layered"]:                                                                        # a store of its own for every account: nobody else reads it
        r = client.post(path + "/share", headers=_hdr(PLAIN))
        assert r.status_code == 409 and "nobody else would see" in r.json()["detail"]
        assert client.post(path + "/share?unshare=true", headers=_hdr(PLAIN)).json()["shared"] is False
        assert [m["shared"] for m in _lists(PLAIN)["mine"]] == [False] and _lists(CLIENT)["shared"] == []
        return
    assert client.post(path + "/share", headers=_hdr(PLAIN)).json()["shared"] is True
    assert [(m["id"], m["shared"]) for m in _lists(CLIENT)["shared"]] == [(made, True)] and _lists(PLAIN)["shared"] == []
    assert client.get(path + "/payload", headers=_hdr(CLIENT)).json()["config"] == "A"
    assert client.delete(path, headers=_hdr(CLIENT)).status_code == 404                          # reading is all the others may do
    assert client.post(path + "/share?unshare=true", headers=_hdr(PLAIN)).json()["shared"] is False
    assert _lists(CLIENT)["shared"] == [] and client.get(path + "/payload", headers=_hdr(CLIENT)).status_code == 404


@pytest.mark.parametrize("who,die,cfg", [(BY_DIE, HELD, "A"), (BY_CONFIG, HELD, "C"), (BY_ALL, HELD, "A"), (CLIENT, LISTED, "A")],
                         ids=["grant of the die", "grant of the configuration", "grant of all motors", "client list of the die"])
def test_a_motor_somebody_sees_by_a_grant_is_not_copied(stack, who, die, cfg):
    assert client.get(f"/api/family/payload/{die}/{cfg}", headers=_hdr(who)).status_code == 200
    r = _duplicate(who, die, cfg)
    assert (r.status_code, r.json()["detail"]) == (403, MA.NOT_COPIED)
    assert _lists(who)["mine"] == [] and not (_folder(stack, who) / "user_motors.json").exists()


def test_what_every_account_sees_is_copied(stack):
    assert _duplicate(PLAIN, HELD, "B").status_code == 200                                      # an open configuration of a die that is not
    assert _duplicate(BY_DIE, HELD, "B").status_code == 200                                     # ... also for somebody who was given the die
    assert _duplicate(PLAIN, HELD, "A").status_code == _duplicate(PLAIN, HELD, "C").status_code == _duplicate(PLAIN, HELD, "no such").status_code == 404
    stack["env"].setenv("CATALOG_GRANT_ALL_REGISTERED", "1")                                    # the switch that opens the catalogue to every account
    assert _duplicate(PLAIN, HELD, "A").status_code == 200
    assert _duplicate(PLAIN, HELD, "C").status_code == 404 and _duplicate(BY_CONFIG, HELD, "C").status_code == 403


def test_an_administrator_copies_every_motor(stack):
    assert [_duplicate(ADMIN, die, cfg).status_code for die, cfg in ((OPEN, "A"), (HELD, "A"), (HELD, "C"), (LISTED, "A"))] == [200] * 4
    assert len(_lists(ADMIN)["mine"]) == 4


def test_an_own_design_is_copied_and_the_own_version_of_a_granted_motor_is_not(stack):
    if not stack["layered"]:
        pytest.skip("own designs live in the workspace of the account")
    _lists(BY_DIE)                                                                              # the first request makes the workspace
    _die(_folder(stack, BY_DIE) / "dies", MINE, A=None)
    r = _duplicate(BY_DIE, MINE, "A")
    assert r.status_code == 200, r.text
    body = {"die": HELD, "config": "A", "duty": {"name": "mine", "mode": "motor", "current_arms": 55.0, "rpm": 2000.0, "gamma_deg": 0.0}}
    r = client.post("/api/family/duty", headers=_hdr(BY_DIE), json=body)
    assert r.status_code == 200, r.text
    assert (_folder(stack, BY_DIE) / "dies" / HELD / "A.yaml").is_file()                        # his saved version of the motor he was given
    assert _duplicate(BY_DIE, HELD, "A").status_code == 403


def test_an_anonymous_visitor_has_no_motor_space(stack):
    calls = [client.get("/api/my_motors"), _duplicate(None, OPEN, "A"), client.get("/api/my_motors/um_1/payload"), client.patch("/api/my_motors/um_1", json={"name": "x"}),
             client.post("/api/my_motors/um_1/share"), client.delete("/api/my_motors/um_1"), client.post("/api/catalog/cat_open/duplicate")]
    assert [r.status_code for r in calls] == [401] * len(calls)
    assert not list(stack["tmp"].rglob("user_motors.json"))


# ── the catalogue's duplicate ────────────────────────────────────────────────────────

def _copy_card(email, card, **body):
    return client.post(f"/api/catalog/{card}/duplicate", headers=_hdr(email), json=body)


def test_a_card_is_copied_with_its_motor_into_the_own_library(stack):
    before = {f.name: f.read_bytes() for f in stack["library"].glob("motor_*.json")}
    r = _copy_card(PLAIN, "cat_open", name="open, mine")
    assert r.status_code == 200, r.text
    made = r.json()
    assert (made["name"], made["visibility"]) == ("open, mine", "private")
    own = _folder(stack, PLAIN)
    preset = json.loads((own / "motor_presets.json").read_text(encoding="utf-8"))[made["preset"]]
    assert {k: preset.get(k) for k in ("name", "owner", "template", "locked", "geometry", "layer")} == {
        "name": "open, mine", "owner": PLAIN, "template": False, "locked": False, "geometry": {"stator_diameter": 40.0}, "layer": None}
    listed = {m["id"]: m for m in client.get("/api/catalog", headers=_hdr(PLAIN)).json()["motors"]}
    assert listed[made["motor"]]["owner"] == PLAIN and listed[made["motor"]]["passport"] == {"passport": {"L0_mm": 40.0}}
    assert made["motor"] not in {m["id"] for m in client.get("/api/catalog", headers=_hdr(CLIENT)).json()["motors"]}
    if stack["layered"]:
        assert before == {f.name: f.read_bytes() for f in stack["library"].glob("motor_*.json")}   # the shared library is only read
    again = _copy_card(PLAIN, made["motor"])                                                    # his own motor, a moment later
    assert again.status_code == 200 and len({made["motor"], again.json()["motor"]}) == 2, again.text
    assert client.delete(f"/api/catalog/{made['motor']}", headers=_hdr(PLAIN)).json()["dropped_preset"] is True
    assert made["preset"] not in json.loads((own / "motor_presets.json").read_text(encoding="utf-8"))


def test_the_card_of_a_motor_somebody_sees_by_a_grant_is_not_copied(stack):
    before = {f: f.read_bytes() for f in stack["tmp"].rglob("motor_*.json")}
    for who, card in ((BY_DIE, "cat_held"), (BY_CONFIG, "cat_priv"), (BY_ALL, "cat_held")):
        assert client.get(f"/api/catalog/{card}/passport", headers=_hdr(who)).status_code == 200, who
        r = _copy_card(who, card)
        assert (r.status_code, r.json()["detail"]) == (403, MA.NOT_COPIED), who
    for card in ("cat_held", "cat_priv", "cat_none"):
        assert _copy_card(PLAIN, card).status_code == 404                                        # hidden answers like missing
    assert before == {f: f.read_bytes() for f in stack["tmp"].rglob("motor_*.json")}
    assert _copy_card(ADMIN, "cat_priv").status_code == 200
