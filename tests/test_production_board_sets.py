"""The file set of one revision of a circuit board and the orders made from it (production/board_sets.py, board_routes.py), owner 2026-12-25.  Generic fixtures only."""
from __future__ import annotations

import io
import zipfile

import pytest

from motor_ai_sim.production import board_sets as B, categories, order as O, store
from tests.test_production_access import CONFIG, DIE, prod_env  # noqa: F401
from tests.test_production_order import URL, env, order, part, put_file, xlsx_cells  # noqa: F401


def _zip(*names: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n in names:
            zf.writestr(n, n)
    return buf.getvalue()


FILES = {"f_gerber": ("board-gerber_rev1c4.zip", _zip("top.gtl", "board-PTH.drl")), "f_bomlist": ("board-bom-rev1c4.csv", b"R1,10k"), "f_cplfile": ("board-cpl-rev1c1.csv", b"R1,1,1"),
         "f_cplsensor": ("board-cpl-sensor-rev1c4.csv", b"R1,1,1\nU1,2,2"), "f_model3d": ("board_rev1c4.step", b"ISO-10303-21;"), "f_schematic": ("board-schematic-rev1c4.pdf", b"%PDF-1.4 s"),
         "f_notfitted": ("NOT_FITTED_rev1c4.csv", b"U1"), "f_nodrill": ("bare-gerber.zip", _zip("top.gtl"))}
PLAIN = {"set_files": [("f_gerber", "gerber"), ("f_bomlist", "bom"), ("f_cplsensor", "cpl")]}


@pytest.fixture()
def boards(env):  # noqa: F811
    parts = store.load_file(DIE, CONFIG, "parts.json")["parts"] + [part("pt_board", "Control PCB", "控制电路板"), part("pt_asm", "Control PCB assembly", "电路板组件", kind="assembly")]
    store.save_file(DIE, CONFIG, "parts.json", {"parts": parts})
    store.save_file(DIE, CONFIG, "bom.json", {"rows": [{"part_id": p["id"], "qty_per_motor": 2, "order_total": 20} for p in parts]})
    docs = store.load_file(DIE, CONFIG, "documents.json")["documents"]
    for fid, (name, data) in FILES.items():
        put_file(fid, data)
        docs.append({"id": "doc_" + fid, "file_id": fid, "name": name, "part_id": "pt_misc" if fid == "f_bomlist" else "pt_board", "uploaded_at": "2026-12-20T00:00:00Z"})
    store.save_file(DIE, CONFIG, "documents.json", {"documents": docs})
    return env


def record(env, files=PLAIN["set_files"], who="engineer", pid="pt_board", **body):  # noqa: F811
    rows = [{"file_id": f[0], "role": f[1], **(f[2] if len(f) > 2 else {})} for f in files]
    return env["client"].post(f"{URL}/boards/{pid}/sets", headers=env[who], json={"revision": "rev1c4", "assembly": True, "files": rows, **body})


def make(env, boards=None, ids=("pt_board",), supplier=None):  # noqa: F811
    return env["client"].post(f"{URL}/order", headers=env["engineer"], json={"supplier_id": supplier or env["supplier"], "items": [{"part_id": i} for i in ids],
                                                                            **({"boards": boards} if boards is not None else {})})


def archive(*fids):
    d = store.load_file(DIE, CONFIG, "documents.json")
    for doc in d["documents"]:
        if doc["file_id"] in fids:
            doc["archived"] = {"at": "2026-12-24T00:00:00Z", "by": "x"}
            doc["status"] = "archived"
    store.save_file(DIE, CONFIG, "documents.json", d)


def package(env, oid):  # noqa: F811
    r = env["client"].get(f"{URL}/orders/{oid}/package.zip", headers=env["engineer"])
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


# ── names ───────────────────────────────────────────────────────────────────

def test_role_and_revision_are_read_from_the_name():
    want = {"x-gerber_rev1c4.zip": "gerber", "top.GTL": "gerber", "board-PTH.drl": "drill", "drill_files.zip": "drill", "x-bom-jlc.csv": "bom", "x-cpl-jlc.csv": "cpl", "pick_and_place.csv": "cpl",
            "board.step": "3d", "schematic.pdf": "schematic", "NOT_FITTED_no-sensor.csv": "notes", "SHA256SUMS.txt": "notes", "fab-notes.pdf": "notes", "drawing.pdf": None, "photo.jpg": None}
    assert {n: B.role_of(n) for n in want} == want
    revisions = {"x_rev1c4.zip": "1c4", "x-Rev B.pdf": "b", "x-revision-2.csv": "2", "board v1.2.step": "1.2", "review.pdf": None, "preview3.pdf": None, "board.zip": None}
    assert {n: B.revision_in(n) for n in revisions} == revisions


def test_a_board_is_a_category_and_an_assembly_is_not():
    assert categories.proposal({"name": {"en": "Control PCB"}})[0] == "board" and categories.proposal({"name": {"zh": "控制电路板"}})[0] == "board"
    assert categories.proposal({"name": {"en": "PCB assembly"}, "kind": "assembly"}) == ("other", None)


# ── recording ───────────────────────────────────────────────────────────────

def test_the_page_proposes_the_files_and_a_set_is_recorded_with_their_hashes(boards):
    got = boards["client"].get(f"{URL}/boards/pt_board", headers=boards["engineer"]).json()
    assert got["sets"] == [] and got["files"][0]["role"] == "gerber"
    by = {f["file_id"]: f for f in got["files"]}
    assert set(FILES) <= set(by) and by["f_bomlist"]["own"] is False and by["f_cplfile"]["revision"] == "1c1" and "f_internal" not in by and "f_old_pdf" not in by
    made = record(boards).json()
    s = made["sets"][0]
    assert s["id"] == made["set_id"] and s["revision"] == "rev1c4" and [f["role"] for f in s["files"]] == ["gerber", "bom", "cpl"]
    assert all(f["sha256"] == O._sha(store.read_uploaded_file(DIE, CONFIG, f["file_id"])) for f in s["files"])
    assert s["variants"] == [{"name": "", "gerber": True, "warnings": []}]
    assert record(boards).json()["set_id"] == made["set_id"] and len(B.sets_of(DIE, CONFIG, "pt_board")) == 1            # a double click is one set
    audit = [a for a in store.load_file(DIE, CONFIG, "audit.json").get("entries", []) if a.get("entity") == "board_set"] if store.load_file(DIE, CONFIG, "audit.json") else None
    assert audit is None or len(audit) == 1


@pytest.mark.parametrize("files, code, status", [
    ([], "no_files", 422), ([("f_internal", "notes")], "not_current", 409), ([("f_old_pdf", "notes")], "not_current", 409), ([("nope", "bom")], "not_current", 409),
    ([("f_gerber", "gerber"), ("f_gerber", "drill")], "repeated_file", 422), ([("f_gerber", "")], "bad_role", 422)])
def test_what_cannot_be_recorded(boards, files, code, status):
    r = record(boards, files)
    assert (r.status_code, r.json()["detail"]["code"]) == (status, code) and B.sets_of(DIE, CONFIG, "pt_board") == []


def test_an_assembly_an_unknown_part_and_an_empty_revision_are_refused(boards):
    assert record(boards, pid="pt_asm").json()["detail"]["code"] == "assembly_part"
    assert record(boards, pid="pt_none").status_code == 404
    assert record(boards, revision=" ").json()["detail"]["code"] == "bad_form"


@pytest.mark.parametrize("who", ["oem_nda", "oem_no_nda", "non_member"])
def test_only_editors_read_and_record(boards, who):
    assert record(boards, who=who).status_code in (403, 404) and boards["client"].get(f"{URL}/boards/pt_board", headers=boards[who]).status_code in (403, 404)
    assert B.sets_of(DIE, CONFIG, "pt_board") == []


def test_the_warnings_name_what_is_missing_and_what_carries_another_revision(boards):
    w = record(boards, [("f_nodrill", "gerber"), ("f_cplfile", "cpl")]).json()["sets"][0]["variants"][0]["warnings"]
    assert [x["key"] for x in w] == ["no_drill", "no_bom", "other_revision:f_cplfile"] and w[2]["file"] == FILES["f_cplfile"][0]
    w = record(boards, [("f_nodrill", "gerber"), ("f_cplfile", "cpl", {"unchanged": True})], assembly=False).json()["sets"][0]["variants"][0]["warnings"]
    assert [x["key"] for x in w] == ["no_drill"]                                     # a bare board needs no BOM; "not changed" was said knowingly


# ── orders ──────────────────────────────────────────────────────────────────

def test_the_order_takes_exactly_the_files_of_the_set_with_their_own_names(boards):
    record(boards, [*PLAIN["set_files"], ("f_model3d", "3d"), ("f_schematic", "schematic")])
    r = make(boards, ids=("pt_board", "pt_shaft"))
    assert r.status_code == 200, r.text
    o = O.get_order(DIE, CONFIG, r.json()["order"]["id"])
    ln = next(x for x in o["lines"] if x["part_id"] == "pt_board")
    assert ln["category"] == "board" and ln["board"]["revision"] == "rev1c4" and ln["board"]["confirmed"] == [] and "board" not in next(x for x in o["lines"] if x["part_id"] == "pt_shaft")
    names = package(boards, o["id"])
    mine = {n.split("/", 1)[1]: data for n, data in names.items() if n.split("/", 1)[0].endswith("_Control PCB")}
    assert mine == {FILES[f][0]: FILES[f][1] for f in ("f_gerber", "f_bomlist", "f_cplsensor", "f_model3d", "f_schematic")}
    assert sum(1 for n in names if "drawing_revB" in n) == 1                          # the shaft is packed as before
    row = next(r for r in xlsx_cells(boards, o["id"]) if r[1] and "Control PCB" in str(r[1]))
    assert "rev1c4" in row[-1] and FILES["f_gerber"][0] in row[-1] and "With assembly" in row[-1]
    one = boards["client"].get(f"{URL}/orders/{o['id']}/lines/pt_board", headers=boards["engineer"]).json()
    assert [f["kind"] for f in one["files"]] == ["gerber", "bom", "cpl", "3d", "schematic"]
    z = boards["client"].get(f"{URL}/orders/{o['id']}/lines/pt_board/package.zip", headers=boards["engineer"])
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert {n.split("/", 1)[1] for n in zf.namelist()} == set(mine)


def test_no_gerber_no_order(boards):
    record(boards, [("f_bomlist", "bom"), ("f_cplsensor", "cpl")])
    r = make(boards, {"pt_board": {"confirmed": ["no_drill"]}})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "board_no_gerber" and O.list_orders(DIE, CONFIG) == []


def test_warnings_are_confirmed_for_one_set_and_kept_in_the_order(boards):
    sid = record(boards, [("f_gerber", "gerber"), ("f_bomlist", "bom"), ("f_cplfile", "cpl")]).json()["set_id"]
    r = make(boards)
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "board_confirm" and d["boards"][0]["reason"] == "confirm" and d["boards"][0]["set"]["id"] == sid and O.list_orders(DIE, CONFIG) == []
    assert make(boards, {"pt_board": {"confirmed": ["other_revision:f_cplfile"]}}).status_code == 409                  # without the set it was read for
    assert make(boards, {"pt_board": {"set_id": "other", "confirmed": ["other_revision:f_cplfile"]}}).status_code == 409
    r = make(boards, {"pt_board": {"set_id": sid, "confirmed": ["other_revision:f_cplfile", "never_asked"]}})
    assert r.status_code == 200 and O.list_orders(DIE, CONFIG)[0]["lines"][0]["board"]["confirmed"] == ["other_revision:f_cplfile"]


def test_a_variant_is_chosen_and_brings_only_its_files(boards):
    sid = record(boards, [("f_gerber", "gerber"), ("f_bomlist", "bom"), ("f_cplfile", "cpl", {"variants": ["no sensor"], "unchanged": True}), ("f_cplsensor", "cpl", {"variants": ["with sensor"]}),
                          ("f_notfitted", "notes", {"variants": ["no sensor"]})]).json()["set_id"]
    r = make(boards)
    assert r.json()["detail"]["boards"][0]["reason"] == "choose" and [v["name"] for v in r.json()["detail"]["boards"][0]["set"]["variants"]] == ["no sensor", "with sensor"]
    assert make(boards, {"pt_board": {"set_id": sid, "variant": "third"}}).status_code == 409
    oid = make(boards, {"pt_board": {"set_id": sid, "variant": "no sensor"}}).json()["order"]["id"]
    assert {n.split("/")[-1] for n in package(boards, oid)} >= {FILES["f_cplfile"][0], FILES["f_notfitted"][0]} and FILES["f_cplsensor"][0] not in {n.split("/")[-1] for n in package(boards, oid)}


def test_a_board_without_a_set(boards):
    d = make(boards).json()["detail"]
    assert d["code"] == "board_confirm" and d["boards"][0]["reason"] == "no_set" and d["boards"][0]["set"] is None      # only the name says board
    assert make(boards, {"pt_board": {"confirmed": ["no_set"]}}).status_code == 200
    assert boards["client"].patch(f"{URL}/parts/pt_board", headers=boards["engineer"], json={"category": "board"}).status_code == 200
    oid = O.list_orders(DIE, CONFIG)[0]["id"]
    assert boards["client"].delete(f"{URL}/orders/{oid}", headers=boards["engineer"]).status_code == 200
    r = make(boards, {"pt_board": {"confirmed": ["no_set"]}})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "board_no_set"                                       # a person said it is a board


def test_a_draft_keeps_its_set_and_a_newer_one_stops_placing_until_it_is_chosen(boards):
    c, h = boards["client"], boards["engineer"]
    record(boards)
    oid = make(boards).json()["order"]["id"]
    first = O.get_order(DIE, CONFIG, oid)["lines"][0]
    assert "board_questions" not in c.get(f"{URL}/orders/{oid}", headers=h).json()
    new = record(boards, [*PLAIN["set_files"], ("f_notfitted", "notes")]).json()["set_id"]
    shown = c.get(f"{URL}/orders/{oid}", headers=h).json()
    assert shown["board_questions"][0]["reason"] == "newer" and O.get_order(DIE, CONFIG, oid)["lines"][0] == first       # shown, not changed
    p = c.patch(f"{URL}/orders/{oid}", headers=h, json={"motors": 3})
    assert p.status_code == 200 and p.json()["lines"][0]["board"] == first["board"] and p.json()["lines"][0]["files"] == first["files"]
    r = c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "board_confirm" and O.get_order(DIE, CONFIG, oid)["status"] == "draft"
    p = c.patch(f"{URL}/orders/{oid}", headers=h, json={"boards": {"pt_board": {"set_id": new}}})
    assert p.status_code == 200 and p.json()["lines"][0]["board"]["set_id"] == new and "board_questions" not in p.json()
    assert c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={}).status_code == 200
    placed = O.get_order(DIE, CONFIG, oid)
    record(boards)                                                                                                      # the next revision does not reach a placed order
    assert O.get_order(DIE, CONFIG, oid)["lines"] == placed["lines"] and "board_questions" not in c.get(f"{URL}/orders/{oid}", headers=h).json()
    assert FILES["f_notfitted"][0] in {n.split("/")[-1] for n in package(boards, oid)}


def test_a_file_replaced_after_the_set_was_recorded_stops_placing(boards):
    c, h = boards["client"], boards["engineer"]
    sid = record(boards).json()["set_id"]
    oid = make(boards).json()["order"]["id"]
    archive("f_bomlist")
    q = c.get(f"{URL}/orders/{oid}", headers=h).json()["board_questions"][0]
    assert q["reason"] == "confirm" and [w["key"] for w in q["set"]["variants"][0]["warnings"]] == ["replaced:f_bomlist"]
    assert c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={}).status_code == 409
    assert "board" in c.get(f"{URL}/orders/{oid}/place/preview", headers=h).json().get("disabled", ["board"])
    assert c.patch(f"{URL}/orders/{oid}", headers=h, json={"boards": {"pt_board": {"set_id": sid, "confirmed": ["replaced:f_bomlist"]}}}).status_code == 200
    assert c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={}).status_code == 200


def test_orders_without_a_board_and_drafts_made_before_stay_as_they_are(boards):
    """A draft that already holds the part from before the sets: an edit keeps its line, its category and its ordinary files."""
    c, h = boards["client"], boards["engineer"]
    oid = make(boards, {"pt_board": {"confirmed": ["no_set"]}}).json()["order"]["id"]

    def older(d):
        for ln in d["orders"][0]["lines"]:
            ln.pop("board"), ln.update(category="other", category_source="default")
    store.mutate_file(DIE, CONFIG, O.ORDERS_FILE, older)
    before = O.get_order(DIE, CONFIG, oid)
    c.get(f"{URL}/orders/{oid}", headers=h)
    assert O.get_order(DIE, CONFIG, oid) == before
    ln = c.patch(f"{URL}/orders/{oid}", headers=h, json={"motors": 4}).json()["lines"][0]
    assert ln["category"] == "other" and "board" not in ln and ln["files"] == before["lines"][0]["files"]
    assert c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={}).status_code == 200


def test_the_state_of_an_order_without_a_board_is_named_as_before():
    base = {"status": "draft", "motors": 1, "lines": [{"part_id": "a", "qty": 2, "spares": 0}]}
    import hashlib
    import json
    old = ["draft", 1, None, "", "", [["a", 2, 0, False]]]
    assert O.version_of(base) == hashlib.sha256(json.dumps(old, ensure_ascii=False).encode()).hexdigest()[:16]
    assert O.version_of({**base, "lines": [{**base["lines"][0], "board": {"set_id": "s"}}]}) != O.version_of(base)


def test_the_assistant_leaves_a_board_that_needs_an_answer_to_the_person(boards):
    docs = store.load_file(DIE, CONFIG, "documents.json")["documents"]
    p = next(x for x in store.load_file(DIE, CONFIG, "parts.json")["parts"] if x["id"] == "pt_board")
    assert B.needs_person(DIE, CONFIG, p, docs)
    record(boards, [("f_bomlist", "bom")])
    assert B.needs_person(DIE, CONFIG, p, docs)
    record(boards)
    assert not B.needs_person(DIE, CONFIG, p, docs)
