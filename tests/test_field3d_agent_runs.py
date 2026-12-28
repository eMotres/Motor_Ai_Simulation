"""An administrator reads the finished 3-D runs of the agent accounts of a motor; for everybody else nothing changes."""
from __future__ import annotations

import pytest

from motor_ai_sim import agent_keys as K, users as U, workspace as W
from motor_ai_sim.field3d import runner as R, store as ST
from test_config_visibility import DIE, PRIV, PUB, env  # noqa: F401 - the accounts and the catalogue of the visibility tests
from test_field3d import BODY, client, rid, write_run

URL = "/api/static3d/runs"
ONE, TWO = "agent-one@agents.example.com", "agent-two@agents.example.com"


def runs_of(email):
    return W.workspace_for_identity(email).root / ".static3d_cache" / "runs"


def put(email, n, cfg=PUB, **inputs):
    return write_run(runs_of(email) / rid(n), inputs={"die": DIE, "config": cfg, **inputs}, preset="final")


def named(email, n):
    return "%s@%s" % (rid(n), W.workspace_id(email))


@pytest.fixture
def agents(env, tmp_path, monkeypatch):                                                                                  # noqa: F811
    if not env["layered"]:
        pytest.skip("one workspace for all: there are no others")
    U.create_agent_user(ONE, role="engineer", name="Agent One")
    U.create_agent_user(TWO, role="engineer", name="Agent Two")
    U.set_motor_grants(TWO, all_motors=True)
    monkeypatch.setenv("MCP_KEYS_DIR", str(tmp_path / "keys"))
    K.reset_quotas()
    return {**env, "two": {"Authorization": "Bearer %s" % K.create_key(TWO, "3-D runs", scopes=["web_api"])[0]}}


def listed(who, cfg=PUB):
    r = client.get(URL, params={"die": DIE, "config": cfg}, headers=who)
    assert r.status_code == 200, r.text
    return [(x["run_id"], x.get("ran_by")) for x in r.json()["runs"]]


def test_an_administrator_sees_and_opens_the_runs_of_agents(agents):
    put("admin@example.com", 2)
    put(ONE, 1), put(TWO, 3), put(ONE, 4, cfg=PRIV)
    want = [(named(TWO, 3), "Agent Two"), (rid(2), None), (named(ONE, 1), "Agent One")]
    assert listed(agents["admin"]) == want and listed(agents["admin"], PRIV) == [(named(ONE, 4), "Agent One")]
    planned = client.post(f"{URL}/plan", json={**BODY, "die": DIE, "config": PUB}, headers=agents["admin"])
    assert planned.status_code == 200, planned.text
    assert [(x["run_id"], x.get("ran_by")) for x in planned.json()["runs"]] == want and all("changes" in x for x in planned.json()["runs"])
    one = client.get(f"{URL}/{named(ONE, 1)}", headers=agents["admin"]).json()
    assert one["run_id"] == named(ONE, 1) and one["ran_by"] == "Agent One" and one["tables"] and "B" in one["states"][0]["fields"]
    assert client.get(f"{URL}/{named(ONE, 1)}/mesh.bin", headers=agents["admin"]).status_code == 200
    assert client.get(f"{URL}/{named(ONE, 1)}/field.bin", params={"field": "B"}, headers=agents["admin"]).status_code == 200


def test_every_run_carries_the_address_that_opens_it(agents):
    from urllib.parse import parse_qs, urlsplit
    put(TWO, 1)
    for who, run in (("admin", named(TWO, 1)), ("two", rid(1))):
        r = client.get(URL, params={"die": DIE, "config": PUB}, headers=agents[who]).json()["runs"][0]
        u = urlsplit(r["link"])
        assert (u.scheme, u.netloc, u.path) == ("", "", "/") and " " not in r["link"]
        assert parse_qs(u.query) == {"tab": ["static3d"], "die": [DIE], "config": [PUB], "run": [run]}
        assert client.get(f"{URL}/{run}", headers=agents[who]).json()["link"] == r["link"]
    assert ST.link(write_run(runs_of(ONE) / rid(9), inputs={})) is None


def test_the_same_id_in_two_workspaces_is_two_runs(agents):
    put("admin@example.com", 1, current_A_rms=1), put(ONE, 1, current_A_rms=2), put(TWO, 1, current_A_rms=3)
    ids = [i for i, _ in listed(agents["admin"])]
    assert sorted(ids) == sorted([rid(1), named(ONE, 1), named(TWO, 1)])
    got = {i: client.get(f"{URL}/{i}", headers=agents["admin"]).json()["inputs"]["current_A_rms"] for i in ids}
    assert got == {rid(1): 1, named(ONE, 1): 2, named(TWO, 1): 3}
    assert len({client.get(f"{URL}/{i}/mesh.bin", headers=agents["admin"]).headers["etag"] for i in ids}) == 3        # the browser never mixes them


@pytest.mark.parametrize("who", ["eng", "plain", "granted", "two"])
def test_everybody_else_sees_only_the_own_runs(agents, who):
    put(ONE, 1), put("admin@example.com", 2), put(ONE, 3, cfg=PRIV)
    assert listed(agents[who]) == []
    if who == "two":
        put(TWO, 5)
        assert listed(agents[who]) == [(rid(5), None)]
    nothing = client.get(f"{URL}/{rid(9)}", headers=agents[who])
    for path in ("", "/mesh.bin", "/coil.bin", "/field.bin"):
        for run in (named(ONE, 1), named(ONE, 3), rid(1), named("admin@example.com", 2)):
            a = client.get(f"{URL}/{run}{path}", headers=agents[who])
            assert (a.status_code, a.json()) == (404, nothing.json()), (run, path)


def test_the_run_of_a_person_stays_with_the_person(agents):
    put("eng@example.com", 1)
    assert listed(agents["admin"]) == [] and listed(agents["eng"]) == [(rid(1), None)]
    assert client.get(f"{URL}/{named('eng@example.com', 1)}", headers=agents["admin"]).status_code == 404


def test_a_run_in_work_and_a_broken_one_are_not_shown(agents):
    r = put(ONE, 1)
    r.folder.rename(r.folder.with_name(r.folder.name + R.PART))
    (runs_of(ONE) / rid(2)).mkdir()
    assert listed(agents["admin"]) == []
    for i in (named(ONE, 1), named(ONE, 2), rid(1) + R.PART + "@" + W.workspace_id(ONE), "../%s@%s" % (rid(1), W.workspace_id(ONE)), rid(1) + "@" + "0" * 16):
        assert client.get(f"{URL}/{i}", headers=agents["admin"]).status_code == 404, i


def test_the_runs_of_agents_are_read_and_never_removed_or_counted(agents):
    r = put(ONE, 1)
    assert client.delete(f"{URL}/{named(ONE, 1)}", headers=agents["admin"]).status_code == 409 and r.folder.is_dir()
    for n in range(2, 5):
        put("admin@example.com", n), put(ONE, n)
    with W.use_workspace(W.workspace_for_identity("admin@example.com")):
        assert ST.tidy(keep_per_motor=2) == [rid(2)] and [x.id for x in ST.all_runs()] == [rid(4), rid(3)]
    assert len(list(runs_of(ONE).iterdir())) == 4


def test_where_all_share_one_workspace_nothing_is_added(env, tmp_path):                             # noqa: F811
    if env["layered"]:
        pytest.skip("workspaces of their own")
    U.create_agent_user(ONE, role="engineer", name="Agent One")
    assert ST.agents_of_motor(DIE, PUB) == [] and ST._agents() == {}
