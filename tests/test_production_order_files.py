"""The valid files of a placed order (owner 2026-12-26): a published revision moves the replaced file into the history of the order, a draft revision changes
nothing, issued and confirmed are two things, and a link keeps the files it was made for.  Generic fixtures only."""
from __future__ import annotations

import io
import json
import zipfile

from motor_ai_sim.production import finish_publish, order_files as OF, order_nesting as NS, order_send as OS, routes as R, store
from tests.test_production_access import OEM_NDA, prod_env  # noqa: F401
from tests.test_production_order import CONFIG, DIE, PDF, URL, env, order, put_file  # noqa: F401
from tests.test_production_order_send import _draft, _preview, _send, smtp  # noqa: F401

CHANGE = [{"en": "Bore corrected", "zh": "孔已更正"}]
AUTHOR = {"email": "engineer@example.com"}


def placed(env, ids=("pt_shaft", "pt_cover"), supplier=None):
    oid = order(env, list(ids), supplier=supplier).json()["order"]["id"]
    r = env["client"].post(f"{URL}/orders/{oid}/ordered", headers=env["engineer"], json={"ordered_on": "2026-12-01"})
    assert r.status_code == 200, r.text
    return oid


def pair(part_id="pt_shaft", old="f_pdf_shaft", new="f_pdf_shaft_c", name="pt_shaft_v1.1.pdf"):
    put_file(new, PDF + new.encode())
    return {"part_id": part_id, "old_file_id": old, "new_file_id": new, "new_name": name}


def publish(*pairs, notify=False):
    return R._publish_revision(DIE, CONFIG, AUTHOR, {"en": "s", "zh": "s"}, CHANGE, supersedes=list(pairs), notify=notify)


def raw(oid):
    return next(o for o in store.load_file(DIE, CONFIG, "orders.json")["orders"] if o["id"] == oid)


def files_of(oid, part_id="pt_shaft", kind="pdf"):
    return [f["file_id"] for ln in raw(oid)["lines"] if ln["part_id"] == part_id for f in ln["files"][kind]]


def history(env, oid, who="engineer"):
    r = env["client"].get(f"{URL}/orders/{oid}/file-history", headers=env[who])
    assert r.status_code == 200, r.text
    return r.json()


def package(env, oid, query=""):
    r = env["client"].get(f"{URL}/orders/{oid}/package.zip{query}", headers=env["engineer"])
    return {n: zipfile.ZipFile(io.BytesIO(r.content)).read(n) for n in zipfile.ZipFile(io.BytesIO(r.content)).namelist()} if r.status_code == 200 else r


def test_a_published_revision_moves_the_replaced_file_into_the_history(env):
    publish()                                                                                        # 1.0 releases what is there
    oid = placed(env)
    before, first = raw(oid), package(env, oid)
    p = pair()                                                                                       # uploaded, not published: a draft
    assert raw(oid) == before and package(env, oid) == first
    rev = publish(p)
    assert rev["order_files"] == "done" and files_of(oid) == ["f_pdf_shaft_c"]
    assert files_of(oid, "pt_cover") == ["f_pdf_cover"] and files_of(oid, kind="step") == ["f_step_shaft"]       # nothing else moved
    now = package(env, oid)
    assert PDF + b"f_pdf_shaft_c" in now.values() and PDF + b"pt_shaft" not in now.values()
    v = history(env, oid)
    assert v["set"] == 2 and [s["revision"] for s in v["sets"]] == ["1.1", None] and v["behind"] == []
    assert [(h["file_id"], h["set"], h["replaced_by"], h["replaced_in"], h["revision"]) for h in v["history"]] == [("f_pdf_shaft", 1, "pt_shaft_v1.1.pdf", "1.1", "1.0")]
    assert next(a for a in v["active"] if a["file_id"] == "f_pdf_shaft_c")["revision"] == "1.1"
    assert store.read_uploaded_file(DIE, CONFIG, "f_pdf_shaft").read_bytes() == PDF + b"pt_shaft"               # kept
    assert {k: x for k, x in raw(oid).items() if k not in ("lines", "file_sets")} == {k: x for k, x in before.items() if k != "lines"}
    detail = env["client"].get(f"{URL}/orders/{oid}", headers=env["engineer"]).json()
    assert "file_sets" not in detail and "file_marks" not in detail


def test_a_link_with_a_set_number_keeps_giving_the_files_of_that_set(env):
    publish()
    oid = placed(env)
    first = package(env, oid)
    assert package(env, oid, "?set=1") == first and package(env, oid, "?set=2").status_code == 404
    publish(pair())
    second = package(env, oid)
    publish(pair(old="f_pdf_shaft_c", new="f_pdf_shaft_d", name="pt_shaft_v1.2.pdf"))
    assert package(env, oid, "?set=1") == first and package(env, oid, "?set=2") == second and package(env, oid, "?set=3") == package(env, oid)
    assert first != second != package(env, oid)
    for bad in ("0", "4", "x"):
        assert package(env, oid, f"?set={bad}").status_code == 404
    names = env["client"].get(f"{URL}/orders/{oid}/files?set=1", headers=env["engineer"]).json()["files"]
    assert "pt_shaft.pdf" in [f["name"] for f in names]
    sums = env["client"].get(f"{URL}/orders/{oid}/SHA256SUMS.txt?set=1", headers=env["engineer"]).text
    assert sums != env["client"].get(f"{URL}/orders/{oid}/SHA256SUMS.txt", headers=env["engineer"]).text


def test_a_link_in_a_mail_stays_the_sent_zip_and_the_mail_makes_only_that_file_issued(env, smtp, monkeypatch):
    publish()
    monkeypatch.setattr(OS, "attach_limit", lambda: 1)
    oid = _draft(env)
    assert env["client"].post(f"{URL}/orders/{oid}/ordered", headers=env["engineer"], json={}).status_code == 200
    assert history(env, oid)["active"][0]["issued"] is None                                          # placed is not issued
    assert _send(env, oid).status_code == 200
    link = mailed(smtp)
    sent = env["client"].get(link).content
    shown = _preview(env, oid).json()["digest"]
    publish(pair())
    assert env["client"].get(link + "?sent=1").content == sent                                       # the old link: the old revision
    v = history(env, oid)
    old, new = v["history"][0], next(a for a in v["active"] if a["file_id"] == "f_pdf_shaft_c")
    assert old["issued"]["how"] == "mail" and new["issued"] is None and new["confirmed"] is None      # published is not issued
    assert _preview(env, oid).json()["digest"] != shown                                              # a window opened before the publish does not send
    assert _send(env, oid, confirm_resend=True).status_code == 200
    assert next(a for a in history(env, oid)["active"] if a["file_id"] == "f_pdf_shaft_c")["issued"]["how"] == "mail"


def mailed(smtp, n=0):
    return "/api/" + next(w for w in smtp.msgs[n].get_body().get_content().split() if "/api/order-links/" in w).split("/api/")[1]


HTML = {"accept": "text/html,application/xhtml+xml"}


def test_an_old_link_says_first_that_a_newer_revision_is_valid(env, smtp, monkeypatch):
    publish()
    monkeypatch.setattr(OS, "attach_limit", lambda: 1)
    oid, other = _draft(env, ("pt_shaft",)), _draft(env, ("pt_cover",))
    for o in (oid, other):
        assert env["client"].post(f"{URL}/orders/{o}/ordered", headers=env["engineer"], json={}).status_code == 200 and _send(env, o).status_code == 200
    c, link = env["client"], mailed(smtp)
    first = c.get(link, headers=HTML)
    assert first.status_code == 200 and first.headers["content-type"] == "application/zip"            # nothing changed: the ZIP at once
    publish(pair())
    counted = lambda: sum(len(json.loads(p.read_text())["downloads"]) for p in store.path_for(DIE, CONFIG).glob("order_links/*.json"))    # noqa: E731
    was = counted()
    page = c.get(link, headers=HTML)
    assert page.status_code == 409 and page.headers["content-type"].startswith("text/html") and "content-disposition" not in page.headers
    day = store.load_file(DIE, CONFIG, "revisions.json")["revisions"][-1]["date"][:10]
    assert "1.1" in page.text and day in page.text and "本订单现行版本" in page.text and "?sent=1" in page.text and "/production/" in page.text
    assert not any(x in page.text for x in ("pt_shaft", "f_pdf", ".pdf"))                             # no name of a file
    program = c.get(link)                                                                             # what a download program gets: no ZIP, no page
    assert program.status_code == 409 and program.json()["code"] == "order_link.newer_revision" and "content-disposition" not in program.headers
    assert "pt_shaft" not in program.text and counted() == was                                        # telling is not a download
    sent = c.get(link + "?sent=1", headers=HTML)
    assert sent.status_code == 200 and sent.content == first.content and counted() == was + 1
    assert c.get(mailed(smtp, 1), headers=HTML).status_code == 200                                    # an order the revision does not touch
    assert _send(env, oid, confirm_resend=True).status_code == 200 and c.get(mailed(smtp, 2)).status_code == 200          # a new mail: the new files
    for f in store.path_for(DIE, CONFIG).glob("order_links/*.json"):                                  # a link made before the sets were counted: told by its time
        meta = json.loads(f.read_text())
        f.write_text(json.dumps({k: v for k, v in meta.items() if k not in ("file_set", "draft")} | {"created_at": "2026-01-01T00:00:00Z"}))
    assert c.get(link).status_code == 409


def test_a_link_mailed_from_a_draft_tells_it_too(env, smtp, monkeypatch):
    publish()
    monkeypatch.setattr(OS, "attach_limit", lambda: 1)
    oid = _draft(env, ("pt_shaft",))
    assert _send(env, oid).status_code == 200 and env["client"].get(mailed(smtp)).status_code == 200
    publish(pair())
    assert env["client"].get(mailed(smtp)).json()["params"]["revision"] == "1.1"
    assert env["client"].post(f"{URL}/orders/{oid}/ordered", headers=env["engineer"], json={}).status_code == 200
    assert "file_sets" not in raw(oid) and env["client"].get(mailed(smtp)).status_code == 409


def test_received_cancelled_draft_and_board_lines_keep_their_files(env):
    publish()
    done = placed(env, ("pt_shaft",))
    c = env["client"]
    assert c.post(f"{URL}/orders/{done}/receive", headers=env["engineer"], json={"part_id": "pt_shaft", "qty": 20}).status_code == 200
    cancelled = placed(env, ("pt_cover",))
    assert c.post(f"{URL}/orders/{cancelled}/cancel", headers=env["engineer"], json={"reason": "not needed"}).status_code == 200
    board = placed(env, ("pt_lam",))
    store.mutate_file(DIE, CONFIG, "orders.json", lambda d: [ln.update(category="board") for o in d["orders"] if o["id"] == board for ln in o["lines"]] and None)
    was = {o: raw(o) for o in (done, cancelled, board)}
    publish(pair(), pair("pt_cover", "f_pdf_cover", "f_pdf_cover_c", "pt_cover_v1.1.pdf"), pair("pt_lam", "f_pdf_lam", "f_pdf_lam_c", "pt_lam_v1.1.pdf"))
    for o, x in was.items():
        assert raw(o) == x and OF.changes(DIE, CONFIG, x) == []


def test_an_older_order_is_brought_up_to_date_by_a_person_alone(env, monkeypatch):
    publish()
    oid = placed(env)
    with monkeypatch.context() as m:
        m.setattr(OF, "on_revision", lambda *a, **k: {})                                             # published before this existed
        publish(pair())
        publish(pair(old="f_pdf_shaft_c", new="f_pdf_shaft_d", name="pt_shaft_v1.2.pdf"))
    publish(pair("pt_cover", "f_pdf_cover", "f_pdf_cover_c", "pt_cover_v1.1.pdf"))
    assert files_of(oid) == ["f_pdf_shaft"] and files_of(oid, "pt_cover") == ["f_pdf_cover_c"]        # a later publish touches its own files only
    v = history(env, oid)
    assert [(b["old"], b["new"], b["revision"]) for b in v["behind"]] == [("pt_shaft.pdf", "pt_shaft_v1.2.pdf", "1.2")]
    line = env["client"].get(f"{URL}/orders/{oid}/lines/pt_shaft", headers=env["engineer"]).json()
    assert [f["file_id"] for f in line["files"]] == ["f_pdf_shaft_d", "f_step_shaft"]
    url = f"{URL}/orders/{oid}/file-history/renew"
    assert env["client"].post(url, headers=env["oem_nda"], json={}).status_code in (403, 404)
    r = env["client"].post(url, headers=env["engineer"], json={})
    assert r.status_code == 200 and r.json()["behind"] == [] and files_of(oid) == ["f_pdf_shaft_d"]
    again = raw(oid)
    assert env["client"].post(url, headers=env["engineer"], json={}).status_code == 200 and raw(oid) == again


def test_acknowledged_opened_and_announced_come_from_the_people_of_this_supplier(env):
    publish()
    mine, other = placed(env, ("pt_shaft",), env["maker"]), placed(env, ("pt_cover",))
    publish(pair(), pair("pt_cover", "f_pdf_cover", "f_pdf_cover_c", "pt_cover_v1.1.pdf"))
    new = lambda oid: next(a for a in history(env, oid)["active"] if a["file_id"].endswith("_c"))    # noqa: E731
    assert (new(mine)["issued"], new(mine)["confirmed"]) == (None, None)
    assert env["client"].get(f"{URL}/files/f_pdf_shaft_c", headers=env["oem_nda"]).status_code == 200
    assert new(mine)["issued"]["how"] == "opened" and new(mine)["confirmed"] is None                  # seen is not confirmed
    assert env["client"].post(f"{URL}/revisions/1.1/ack", headers=env["oem_nda"], json={}).status_code == 200
    assert new(mine)["confirmed"]["how"] == "acknowledged" and new(mine)["confirmed"]["by"] == OEM_NDA
    assert history(env, mine)["history"][0]["confirmed"] is None                                     # the old revision was not
    assert new(other)["confirmed"] is None and new(other)["issued"] is None                           # another manufacturer


def test_a_person_notes_what_happened_outside_and_takes_it_back(env):
    publish()
    oid = placed(env)
    url = f"{URL}/orders/{oid}/file-history/note"
    post = lambda who="engineer", **b: env["client"].post(url, headers=env[who], json=b)              # noqa: E731
    row = lambda r: next(a for a in r.json()["active"] if a["file_id"] == "f_pdf_shaft")              # noqa: E731
    assert post("oem_nda", file_id="f_pdf_shaft", state="issued").status_code in (403, 404)
    r = post(file_id="f_pdf_shaft", state="issued", on="2026-12-02")
    assert row(r)["issued"] == {"at": "2026-12-02", "how": "noted", "by": raw(oid)["file_marks"][0]["by"], "note": ""} and row(r)["confirmed"] is None
    assert post(file_id="f_pdf_shaft", state="confirmed").status_code == 422                          # how it was confirmed is needed
    r = post(file_id="f_pdf_shaft", state="confirmed", note="signed drawing in the mail of 3 December")
    assert row(r)["confirmed"]["note"].startswith("signed")
    assert row(post(file_id="f_pdf_shaft", state="confirmed", off=True))["confirmed"] is None and len(raw(oid)["file_marks"]) == 3
    for bad in ({"file_id": "nope", "state": "issued"}, {"file_id": "f_pdf_shaft", "state": "x"}, {"file_id": "f_pdf_shaft", "state": "issued", "on": "2999-01-01"},
                {"file_id": "f_pdf_shaft", "state": "issued", "on": "soon"}):
        assert post(**bad).status_code == 422, bad


def test_a_publish_that_did_not_reach_the_orders_is_finished_later(env, monkeypatch):
    publish()
    oid = placed(env)
    real = OF.on_revision
    monkeypatch.setattr(OF, "on_revision", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    assert publish(pair())["number"] == "1.1" and files_of(oid) == ["f_pdf_shaft"]                    # the revision stands
    monkeypatch.setattr(OF, "on_revision", real)
    steps = [t["step"] for t in finish_publish.finish_publish(DIE, CONFIG, "1.1")["todo"]]
    assert "orders" in steps and files_of(oid) == ["f_pdf_shaft"]                                     # a dry run
    finish_publish.finish_publish(DIE, CONFIG, "1.1", apply=True)
    assert files_of(oid) == ["f_pdf_shaft_c"]
    assert "orders" not in [t["step"] for t in finish_publish.finish_publish(DIE, CONFIG, "1.1")["todo"]]
    assert any(json.loads(x).get("entity") == "order_files" for x in store.audit_path(DIE, CONFIG).read_text().splitlines())


def test_another_cut_file_makes_the_laser_layout_again_and_an_earlier_set_keeps_its_own(env, monkeypatch):
    publish()
    oid = placed(env, ("pt_lam",))
    seen, old = [], {"status": "ready", "key": "old", "groups": []}
    monkeypatch.setattr(NS, "status", lambda *a: old)
    monkeypatch.setattr(NS, "schedule", lambda die, config, o: seen.append((o, files_of(o, "pt_lam", "dxf"))))
    put_file("f_dxf_lam_c", b"dxf c")
    store.mutate_file(DIE, CONFIG, "documents.json", lambda d: d["documents"].append(
        {"id": "doc_dxf_lam_c", "file_id": "f_dxf_lam_c", "name": "lamination_v1.1.dxf", "part_id": "pt_lam", "uploaded_at": "2999-01-01T00:00:00Z"}))
    had = files_of(oid, "pt_lam", "dxf")
    assert had == ["f_dxf_lam"], raw(oid)["lines"]
    publish({"old_doc_id": "doc_dxf_lam", "new_doc_id": "doc_dxf_lam_c"})
    assert seen == [(oid, ["f_dxf_lam_c"])]                                                          # made from the new files, after the order has them
    assert OF.as_set(raw(oid), 1)["nesting_record"] == old and "nesting_record" not in OF.as_set(raw(oid), 2)
    publish(pair("pt_lam", "f_pdf_lam", "f_pdf_lam_c", "pt_lam_v1.1.pdf"))
    assert len(seen) == 1                                                                            # a drawing alone does not touch the layout
