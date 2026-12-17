"""Explicit confirmation of every production change (owner 2026-12-17).  Items per revision entry, answers per person (seen from the real
open / download, agreed / disagreed with a reason), one status per revision and per production, never by an agent.  Synthetic data only."""
from __future__ import annotations

import datetime

from motor_ai_sim.production import confirmations as C, models, store

from tests.test_production_access import ADMIN, OEM_NDA, OEM_NO_NDA, prod_env  # noqa: F401 - the fixture env builds on
from tests.test_production_order import CONFIG, DIE, URL, env  # noqa: F401 - the fixture

ADMIN_URL = f"/api/admin/production/{DIE}/{CONFIG}/confirmations"


def _later(seconds=0):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _publish(number, files=(), changes=(), superseded=()):
    """A revision as the publish step stores it (files.new / superseded, change lines), dated after the switch-on."""
    def put(d):
        d.setdefault("revisions", []).append({"number": number, "date": _later(), "author_email": ADMIN, "summary": {"en": "x", "zh": "x"},
                                              "changes": list(changes), "acknowledgements": [],
                                              "files": {"new": list(files), "superseded": list(superseded), "released": []}})
    store.mutate_file(DIE, CONFIG, "revisions.json", put)


def _switch(env, mode="A", engineers=False):
    r = env["client"].put(ADMIN_URL, headers=env["admin"], json={"mode": mode, "engineers": engineers, "dry_run": False})
    assert r.status_code == 200, r.text
    return r.json()


def _ans(env, who, item, state, reason=None):
    return env["client"].post(f"{URL}/confirmations/answer", headers=env[who], json={"item": item, "state": state, **({"reason": reason} if reason else {})})


SHAFT = {"doc_id": "doc_s2", "file_id": "f_pdf_shaft", "name": "shaft.pdf", "version": "2", "part_id": "pt_shaft"}


def test_switched_off_there_is_nothing_and_the_dry_run_writes_nothing(env):
    c = env["client"]
    assert c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"]).json() == {"enabled": False, "items": []}
    dry = c.put(ADMIN_URL, headers=env["admin"], json={"mode": "B"}).json()
    assert dry["dry_run"] is True and dry["baseline_files"] >= 1
    assert not C.settings(store.load_file(DIE, CONFIG, "production.json"))["enabled"]
    assert c.put(ADMIN_URL, headers=env["engineer"], json={"mode": "A", "dry_run": False}).status_code in (401, 403)


def test_mode_a_only_new_revisions_and_seen_comes_from_a_real_open(env):
    c = env["client"]
    _switch(env, "A")
    assert c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"]).json()["items"] == []        # nothing published since: not requested
    _publish("1.1", files=[SHAFT], changes=[{"en": "Shaft length 42 mm", "zh": "轴长 42 毫米", "part_id": "pt_shaft"}])
    items = {i["id"]: i for i in c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"]).json()["items"]}
    fid, cid = "1.1:f:doc_s2:2", "1.1:c:0"
    assert set(items) == {fid, cid} and items[fid]["state"] == "pending"
    r = _ans(env, "oem_nda", fid, "agreed")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_seen"                       # not opened yet
    assert _ans(env, "oem_nda", fid, "seen").json()["detail"]["code"] == "seen_by_opening"           # no tap for a file
    assert c.get(f"{URL}/files/f_pdf_shaft", headers=env["oem_nda"]).status_code == 200              # he opens it: the server records it
    assert c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"]).json()["items"][0]["state"] in ("seen", "pending")
    assert _ans(env, "oem_nda", fid, "agreed").status_code == 200
    assert _ans(env, "oem_nda", cid, "disagreed").json()["detail"]["code"] == "reason_required"
    assert _ans(env, "oem_nda", cid, "disagreed", "42 mm does not fit the bearing").status_code == 200


def test_the_status_is_one_line_per_revision_and_production_and_a_later_agree_keeps_the_disagreement(env):
    c = env["client"]
    _switch(env, "A")
    _publish("1.1", files=[SHAFT], changes=[{"en": "Shaft length 42 mm", "zh": "轴长", "part_id": "pt_shaft"}])
    st = c.get(f"{URL}/confirmations/status", headers=env["engineer"]).json()
    req = st["production"]["counts"]["required"]
    assert req == 2 and st["production"]["counts"]["no_answer"] == 2                                 # both factory members, nobody answered
    c.get(f"{URL}/files/f_pdf_shaft", headers=env["oem_nda"])
    _ans(env, "oem_nda", "1.1:f:doc_s2:2", "agreed")
    _ans(env, "oem_nda", "1.1:c:0", "disagreed", "too long")
    st = c.get(f"{URL}/confirmations/status", headers=env["engineer"]).json()
    assert st["revisions"][0]["counts"] == {"required": 2, "seen": 0, "agreed": 0, "disagreed": 1, "no_answer": 1}
    line = [m for m in st["production"]["members"] if m["email"] == OEM_NDA][0]
    assert line["summary"] == "disagreed" and line["disagreed"] == [{"item": "1.1:c:0", "reason": "too long"}]
    _ans(env, "oem_nda", "1.1:c:0", "agreed")
    st = c.get(f"{URL}/confirmations/status?items=1", headers=env["engineer"]).json()
    s = [i for i in st["items"] if i["id"] == "1.1:c:0"][0]["states"][OEM_NDA]
    assert s["state"] == "agreed" and s["was"]["state"] == "disagreed" and s["was"]["reason"] == "too long"
    assert len([r for r in C.history(DIE, CONFIG) if r["item"] == "1.1:c:0"]) == 2                  # the history is never rewritten
    assert c.get(f"{URL}/confirmations/status", headers=env["oem_nda"]).status_code == 403             # a supplier never reads the others


def test_a_new_version_reopens_only_that_file_and_mode_b_asks_for_the_current_files(env):
    c = env["client"]
    _switch(env, "B")
    mine = c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"]).json()["items"]
    assert mine and all(i["rev"] == "baseline" for i in mine)
    _publish("1.1", files=[SHAFT])
    c.get(f"{URL}/files/f_pdf_shaft", headers=env["oem_nda"])
    _ans(env, "oem_nda", "1.1:f:doc_s2:2", "agreed")
    _publish("1.2", files=[{**SHAFT, "doc_id": "doc_s3", "file_id": "f_pdf_shaft_v3", "version": "3"}], superseded=[{"doc_id": "doc_s2"}])   # a new version is a new file
    ids = {i["id"]: i["state"] for i in c.get(f"{URL}/confirmations/mine", headers=env["oem_nda"]).json()["items"]}
    assert "1.1:f:doc_s2:2" not in ids and ids["1.2:f:doc_s3:3"] == "pending"                      # the old version left; the new one asks again


def test_never_an_agent_and_never_an_item_outside_his_scope(env):
    from motor_ai_sim import agent_keys as K
    c = env["client"]
    _switch(env, "A")
    _publish("1.1", files=[SHAFT])
    tok = K.create_key(OEM_NDA, "Assistant", scopes=["projects:read"])[0]
    r = c.post(f"{URL}/confirmations/answer", headers={"Authorization": f"Bearer {tok}"}, json={"item": "1.1:f:doc_s2:2", "state": "agreed"})
    assert r.status_code in (401, 403)
    assert _ans(env, "engineer", "1.1:f:doc_s2:2", "agreed").status_code == 404                     # engineers off by default: not his
    assert _ans(env, "oem_nda", "nope:f:x:1", "agreed").status_code == 404


def test_an_open_before_the_item_was_published_does_not_count_as_seen(env):
    c = env["client"]
    _switch(env, "A")
    c.get(f"{URL}/files/f_pdf_shaft", headers=env["oem_nda"])                                   # opened earlier
    def put(d):
        d.setdefault("revisions", []).append({"number": "1.1", "date": _later(30), "author_email": ADMIN, "summary": {"en": "x", "zh": "x"},
                                              "changes": [], "acknowledgements": [], "files": {"new": [SHAFT], "superseded": [], "released": []}})
    store.mutate_file(DIE, CONFIG, "revisions.json", put)
    assert _ans(env, "oem_nda", "1.1:f:doc_s2:2", "agreed").json()["detail"]["code"] == "not_seen"
