"""Engine orders through the API: a run with an excitation and a soft support, and the change of the excitation of a finished run."""
import json

import pytest

from motor_ai_sim.structural import runs

from .test_structural_runs import URL, bar, client, hdr, plan, reading, upload, wait  # noqa: F401  (client is the fixture)

cq = pytest.importorskip("cadquery")

EXC = {"name": "Engine A", "orders": [2, 4, 6, 8], "rpm_min": 800, "rpm_max": 3683, "working": [3000, 3683], "margin_pct": 0}


def run_with(client, tmp_path, who="t-staff", modes=3, **kw):
    g = reading(client, upload(client, bar(tmp_path)))
    s = plan(g["geometry"])
    s["modes"] = modes
    s["supports"][0].update(kw.pop("support", {}))
    s.update(kw)
    r = client.post(URL + "/runs", headers=hdr(who), json={"geometry": g["key"], "setup": s, "name": "Bar"})
    assert r.status_code == 200, r.text
    out = wait(client, "%s/runs/%s" % (URL, r.json()["id"]), who)
    assert out["status"] == "done", out
    return out


def test_a_run_with_an_engine_and_a_soft_support(client, tmp_path):
    r = run_with(client, tmp_path, support={"k": [2e5] * 3, "k_soft": [5e4] * 3}, excitation=EXC)
    res = r["result"]
    assert r["setup"]["excitation"]["orders"] == [2.0, 4.0, 6.0, 8.0] and r["setup"]["supports"][0]["k_soft"] == [5e4] * 3
    assert res["orders"]["two_supports"] is True and len(res["soft"]["modes"]) == len(res["fine"]["modes"]) >= 3     # the run grows the count to what the orders need
    assert res["soft"]["modes"][0]["hz"] < res["fine"]["modes"][0]["hz"]
    assert len(res["orders"]["working"]) == 2 and res["orders"]["pairs"] and res["orders"]["off"] == []
    assert {w["state"] for w in res["orders"]["working"]} <= {"blocked", "support", "close", "unknown", "clear"}
    pdf = client.get("%s/runs/%s/report.pdf" % (URL, r["id"]), headers=hdr("t-staff")).content
    assert pdf[:5] == b"%PDF-" and pdf.count(b"/Type /Page\n") == 1


def test_a_run_without_an_engine_is_as_before_and_takes_one_later(client, tmp_path):
    r = run_with(client, tmp_path)
    one = "%s/runs/%s" % (URL, r["id"])
    assert "orders" not in r["result"] and "soft" not in r["result"] and "excitation" not in r["setup"]
    before = r["result"]["fine"]
    assert r["pdf"] is True
    p = client.patch(one, headers=hdr("t-staff"), json={"excitation": EXC})
    assert p.status_code == 200, p.text
    now = client.get(one, headers=hdr("t-staff")).json()
    assert now["setup"]["excitation"]["name"] == "Engine A" and now["result"]["orders"]["two_supports"] is False
    assert now["pdf"] is True and now["result"]["orders"]["clear"] == [] and now["result"]["orders"]["missing"][0]["what"] == "support"     # one support proves nothing
    assert now["result"]["fine"] == before and "soft" not in now["result"]                       # no new FEM
    # a second change: the table follows the margin
    c = client.patch(one, headers=hdr("t-staff"), json={"excitation": {**EXC, "margin_pct": 30}})
    assert c.status_code == 200
    again = client.get(one, headers=hdr("t-staff")).json()
    assert again["result"]["orders"]["margin_pct"] == 30 and again["setup"]["excitation"]["margin_pct"] == 30
    off = client.patch(one, headers=hdr("t-staff"), json={"excitation": {**EXC, "off": [8]}})
    assert off.status_code == 200, off.text
    t = client.get(one, headers=hdr("t-staff")).json()["result"]["orders"]
    assert t["off"] == [8.0] and t["orders"] == [2.0, 4.0, 6.0]
    assert client.patch(one, headers=hdr("t-staff"), json={"excitation": {**EXC, "off": [2, 4, 6, 8]}}).status_code == 422
    kinds = [json.loads(x) for x in (tmp_path / "projects" / "proj1" / "audit.jsonl").read_text().splitlines()]
    assert sum(k["action"] == "structural.change" for k in kinds) == 3
    assert client.get(one + "/report.pdf", headers=hdr("t-staff")).content[:5] == b"%PDF-"


def test_who_may_change_the_excitation_and_when(client, tmp_path, monkeypatch):
    r = run_with(client, tmp_path)
    one = "%s/runs/%s" % (URL, r["id"])
    assert client.patch(one, headers=hdr("t-customer"), json={"excitation": EXC}).status_code == 404          # staff work: the customer does not see it
    assert client.patch(one, headers=hdr("t-staff"), json={"internal": False}).status_code == 200
    assert client.patch(one, headers=hdr("t-customer"), json={"excitation": EXC}).status_code == 403          # sees it now, but changes nothing
    assert client.patch(one, headers=hdr("t-outsider"), json={"excitation": EXC}).status_code == 404
    assert client.patch(one, headers=hdr("t-owner"), json={"excitation": EXC}).status_code == 200
    assert client.patch(one, headers=hdr("t-staff"), json={"excitation": {**EXC, "orders": []}}).status_code == 422
    assert client.patch(one, headers=hdr("t-staff"), json={"excitation": None}).status_code == 422
    assert client.patch(one, headers=hdr("t-staff"), json={"excitation": {**EXC, "working": [10]}}).status_code == 422
    assert client.patch(one, headers=hdr("t-staff"), json={"colour": 1}).status_code == 422
    monkeypatch.setattr(runs, "_current", lambda project_id, row: (row, "running"))
    busy = client.patch(one, headers=hdr("t-staff"), json={"excitation": EXC})
    assert busy.status_code == 409 and "not finished" in busy.json()["detail"]


def test_a_run_without_modes_refuses_an_excitation(client, tmp_path):
    r = run_with(client, tmp_path, modes=0)
    assert r["result"]["fine"]["modes"] == []
    p = client.patch("%s/runs/%s" % (URL, r["id"]), headers=hdr("t-staff"), json={"excitation": EXC})
    assert p.status_code == 409 and "no natural modes" in p.json()["detail"]


def test_a_soft_stiffness_without_an_engine_is_refused(client, tmp_path):
    g = reading(client, upload(client, bar(tmp_path)))
    s = plan(g["geometry"])
    s["supports"][0].update({"k": [2e5] * 3, "k_soft": [5e4] * 3})
    r = client.post(URL + "/runs", headers=hdr("t-staff"), json={"geometry": g["key"], "setup": s, "name": "x"})
    assert r.status_code == 422 and "engine or drive" in r.json()["detail"]


def test_a_pdf_of_other_orders_is_never_handed_out(client, tmp_path, monkeypatch):
    r = run_with(client, tmp_path, excitation=EXC)
    one, real = "%s/runs/%s" % (URL, r["id"]), runs.child.call
    get = lambda: client.get(one + "/report.pdf", headers=hdr("t-staff"))
    patch = lambda **kw: client.patch(one, headers=hdr("t-staff"), json={"excitation": {**EXC, **kw}})
    first = get().content
    assert first[:5] == b"%PDF-" and client.get(one, headers=hdr("t-staff")).json()["pdf"] is True

    def fails(step, *a, **kw):
        if step == "report":
            raise runs.child.ChildError("no paper")
        return real(step, *a, **kw)
    monkeypatch.setattr(runs.child, "call", fails)
    assert patch(margin_pct=20).status_code == 200                      # the numbers are changed, the old PDF is gone
    now = client.get(one, headers=hdr("t-staff")).json()
    assert now["pdf"] is False and now["result"]["orders"]["margin_pct"] == 20 and get().status_code == 404

    # a change that comes while the PDF of the change before is still being made: that PDF is thrown away
    def overtaken(step, folder, task, **kw):
        out = real(step, folder, task, **kw)
        if step == "report" and task["setup"]["excitation"]["margin_pct"] == 25:
            monkeypatch.setattr(runs.child, "call", fails)
            assert patch(margin_pct=30).status_code == 200
        return out
    monkeypatch.setattr(runs.child, "call", overtaken)
    assert patch(margin_pct=25).status_code == 200
    now = client.get(one, headers=hdr("t-staff")).json()
    assert now["setup"]["excitation"]["margin_pct"] == now["result"]["orders"]["margin_pct"] == 30 and now["pdf"] is False and get().status_code == 404

    monkeypatch.setattr(runs.child, "call", real)                        # Apply once more
    assert patch(margin_pct=30).status_code == 200 and get().content[:5] == b"%PDF-"
    assert client.get(one, headers=hdr("t-staff")).json()["pdf"] is True
    assert not list((tmp_path).rglob("report.pdf.tmp-*"))


def test_a_stored_table_of_older_rules_is_worked_out_anew_and_its_pdf_kept_back(client, tmp_path):
    r = run_with(client, tmp_path, support={"k": [2e5] * 3, "k_soft": [5e4] * 3}, excitation=EXC)
    one = "%s/runs/%s" % (URL, r["id"])
    get = lambda: client.get(one + "/report.pdf", headers=hdr("t-staff"))
    assert r["pdf"] is True and get().status_code == 200
    (path,) = [p for p in tmp_path.rglob("result.json") if p.parent.name == r["id"]]
    stored = json.loads(path.read_text(encoding="utf-8"))
    for key in ("missing", "verified_rpm", "not_entered"):               # the first version of the table had none of these
        stored["orders"].pop(key)
    path.write_text(json.dumps(stored), encoding="utf-8")
    now = client.get(one, headers=hdr("t-staff")).json()
    assert now["result"]["orders"] == r["result"]["orders"] and now["pdf"] is False and get().status_code == 404
    assert client.patch(one, headers=hdr("t-staff"), json={"excitation": EXC}).status_code == 200                     # Apply once more
    assert client.get(one, headers=hdr("t-staff")).json()["pdf"] is True and get().content[:5] == b"%PDF-"

    # no modes stored, or a damaged result: the page gets a table that says so, and no PDF
    for spoil in (lambda d: d["fine"].update(modes=[]), lambda d: d.update(fine=None), lambda d: d.pop("fine"), lambda d: d["fine"]["modes"][0].pop("hz")):
        bad = json.loads(json.dumps(r["result"]))
        spoil(bad)
        path.write_text(json.dumps(bad), encoding="utf-8")
        now = client.get(one, headers=hdr("t-staff"))
        assert now.status_code == 200 and now.json()["result"]["orders"]["missing"] == [{"what": "no_modes"}] and now.json()["pdf"] is False
        assert get().status_code == 404 and client.patch(one, headers=hdr("t-staff"), json={"excitation": EXC}).status_code == 409
