"""Old file versions: the current one and the two before it stay; what an order, a revision or a message names is never removed."""
from __future__ import annotations

import json

import pytest

from motor_ai_sim import file_retention as FR, retention, workspace
from motor_ai_sim.development import store as DS
from motor_ai_sim.production import store as PS
from tests.test_development_documents import client, hdr, upload  # noqa: F401 - the project fixture
from tests.test_production_access import CONFIG, DIE, ENGINEER, prod_env  # noqa: F401 - the production fixture

URL = f"/api/production/{DIE}/{CONFIG}"
PROJECT = "/api/projects/ciano/documents"


@pytest.fixture
def prod(prod_env, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(workspace, "shared_root", lambda: tmp_path)
    monkeypatch.setenv("MOTRES_PROJECTS_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv(FR.MODE_ENV, "on")
    c = prod_env["client"]
    r = c.post(f"/api/admin/production/{DIE}/{CONFIG}", json={"title": {"en": "Test", "zh": "测试", "src_lang": "en"}, "members": [{"email": ENGINEER, "role": "engineer"}]}, headers=prod_env["admin"])
    assert r.status_code == 200, r.text
    return prod_env


@pytest.fixture
def project(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(workspace, "shared_root", lambda: tmp_path)
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    monkeypatch.setenv(FR.MODE_ENV, "on")
    return client


def fid(n: int) -> str:
    return "%032x" % (0xabc0000 + n)


def put(names, part="pt_shaft", stale=True, **extra):
    """Documents named ``names``, oldest first, with their bytes; all but the last one archived."""
    rows = []
    for n, name in enumerate(names):
        row = {"id": "doc_row_%04d" % n, "file_id": fid(n), "name": name, "part_id": part, "uploader_email": ENGINEER,
               "uploaded_at": "2026-10-%02dT00:00:00Z" % (n + 1), **extra}
        if stale and n < len(names) - 1:
            row["archived"] = True
        rows.append(row)
        PS.save_uploaded_file(DIE, CONFIG, fid(n), b"bytes %d" % n)
    PS.mutate_file(DIE, CONFIG, "documents.json", lambda d: d.update(documents=rows))
    return rows


def write(root, name, data):
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")


def on_disk():
    return {p.name for p in PS.file_dir(DIE, CONFIG).iterdir()}


def rows():
    return {d["file_id"]: d for d in PS.load_file(DIE, CONFIG, "documents.json")["documents"]}


FIVE = ["Shaft rev A.pdf", "Shaft rev B.pdf", "Shaft_2026-10-03.pdf", "Shaft v4.pdf", "Shaft rev E.pdf"]


# ── the slot ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("a, b, same", [
    ("Shaft rev A.pdf", "shaft_rev_B.pdf", True),
    ("Shaft_2026-10-03.pdf", "Shaft_20261104.pdf", True),
    ("[superseded 2026-10-01] Shaft v2.pdf", "Shaft v3.pdf", True),
    ("Shaft rev A.pdf", "Shaft rev A.step", False),
    ("R_0402_1005Metric.step", "R_1206_3216Metric.step", False),        # a component size is no date
    ("C_0603_1608Metric.step", "C_0805_2012Metric.step", False),
    ("Power board.zip", "Control board.zip", False),
])
def test_version_marks_do_not_make_another_place(a, b, same):
    assert (FR.name_key(a) == FR.name_key(b)) is same and FR.name_key(a) is not None


@pytest.mark.parametrize("name", ["IMG_2026-10-01.jpg", "20261001.pdf", "scan (3).pdf", "v2.pdf", "no extension", "", None])
def test_a_name_that_says_nothing_has_no_place(name):
    assert FR.name_key(name) is None


@pytest.mark.parametrize("row", [
    {"name": "Contract rev A.pdf"}, {"name": "SignedOffer.pdf"}, {"name": "drawing_signed_v1.pdf"}, {"name": "NDA.pdf"}, {"name": "podpisán.pdf"},
    {"name": "采购合同.pdf"}, {"name": "a.pdf", "kind": "invoice"}, {"name": "a.pdf", "order_id": "or_1"}, {"name": "a.pdf", "section": "certification"},
    {"name": "a.zip", "revision": "R05 2026-11-10 (frozen)"}, {"name": "board_frozen_2026-11-10.zip"},
    {"name": "a.png", "step_id": "st_1"}, {"name": "a.pdf", "price_restricted": True}])
def test_papers_are_never_touched(row):
    assert FR.is_kept_paper(row)


def test_a_technical_name_is_no_paper():
    assert not FR.is_kept_paper({"name": "Design rev A.pdf"}) and not FR.is_kept_paper({"name": "Assignment.pdf"})


def test_two_variants_in_one_release_are_one_version():
    rows = [{"id": "d%d%d" % (rel, v), "file_id": "f%d%d" % (rel, v), "name": "Socket_rev%d.step" % v, "folder": "3d", "revision": "Release %d" % rel,
             "uploaded_at": "2026-10-0%dT00:00:00Z" % rel, "archived": True} for rel in (1, 2, 3, 4) for v in (1, 3)]
    assert {r["id"] for r in FR.older_rows("project", rows)} == {"d11", "d13"}
    again = [{**r, "revision": "Release 1", "name": "Socket.step"} for r in rows]        # one name uploaded eight times: eight versions
    assert len(FR.older_rows("project", again)) == 5


@pytest.mark.parametrize("name, extra, board", [
    ("Meter_gerber_rev2.zip", {}, True), ("Meter_cpl-jlc_rev2.csv", {}, True), ("MeterPCB_3d_rev2.step", {}, False), ("MeterPCB_note.md", {}, False),
    ("meter.kicad_pcb", {}, True), ("notes.txt", {"topic": "pcb"}, True), ("Socket.step", {"folder": "kicad"}, True),
    ("Enclosure_drilling_rev1.csv", {}, False), ("Scoreboard.pdf", {}, False)])
def test_board_files_are_told_by_their_name(name, extra, board):
    assert FR._is_board_file({"name": name, **extra}) is board


def test_old_board_revisions_stay_for_good():
    def row(part, name, n):
        return {"id": "%s%s%d" % (part, name[:4], n), "file_id": "f_%s%s%d" % (part, name[:4], n), "part_id": part, "name": name % n, "archived": True,
                "uploaded_at": "2026-10-0%dT00:00:00Z" % n}
    board = [row("pt_pcb", "Meter_gerber_rev%d.zip", n) for n in range(1, 6)] + [row("pt_pcb", "Outline_rev%d.step", n) for n in range(1, 6)]
    whole = [row("", "Module_rev%d.step", n) for n in range(1, 6)]
    cover = [row("pt_cover", "Cover_rev%d.step", n) for n in range(1, 6)]
    assert {r["part_id"] for r in FR.older_rows("production", board + whole + cover)} == {"pt_cover"}         # the cover beside the board follows the rule
    assert {r["part_id"] for r in FR.older_rows("production", whole + cover)} == {"", "pt_cover"}
    assert FR.older_rows("project", board + whole) == [] and len(FR.older_rows("project", whole)) == 2


# ── productions ──────────────────────────────────────────────────────────────

def test_the_current_file_and_two_before_it_stay(prod):
    put(FIVE)
    cache = PS.path_for(DIE, CONFIG) / "viewcache"
    cache.mkdir()
    (cache / (fid(0) + ".v1.glb")).write_bytes(b"glb")
    (cache / (fid(4) + ".v1.glb")).write_bytes(b"glb")
    out = FR.run()
    assert (out["files"], out["bytes"]) == (2, 14)
    assert on_disk() == {fid(2), fid(3), fid(4)} and [p.name for p in cache.iterdir()] == [fid(4) + ".v1.glb"]
    gone = rows()[fid(0)]
    assert gone["name"] == FIVE[0] and gone["archived"] and gone["file_deleted"]["size"] == 7 and len(gone["file_deleted"]["sha256"]) == 64
    audit = [json.loads(x) for x in PS.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines()]
    assert sorted(a["entity_id"] for a in audit if a["who"] == FR.ACTOR) == ["doc_row_0000", "doc_row_0001"]
    assert FR.run()["files"] == 0 and len(on_disk()) == 3               # the next pass: the removed ones do not push the kept ones out


def test_off_by_default_and_a_dry_run_only_counts(prod, monkeypatch):
    put(FIVE)
    assert FR.run(dry_run=True) == {"mode": "dry", "files": 2, "bytes": 14, "kept_because_named": 0}
    monkeypatch.setenv(FR.MODE_ENV, "dry")
    assert FR.run()["mode"] == "dry"
    monkeypatch.setenv(FR.MODE_ENV, "yes")                               # not a word we know: off
    assert FR.run() == {"mode": "off"}
    monkeypatch.delenv(FR.MODE_ENV)
    assert FR.run() == {"mode": "off"}
    assert len(on_disk()) == 5 and not any(d.get("file_deleted") for d in rows().values())


def test_it_is_a_step_of_the_daily_pass(prod, monkeypatch, tmp_path):
    put(FIVE)
    monkeypatch.setenv("ADMIN_AUDIT_FILE", str(tmp_path / "aa.jsonl"))
    out = retention.run(dry_run=True)
    assert json.loads(json.dumps(out, default=str))["steps"]["old_file_versions"]["files"] == 2 and len(on_disk()) == 5


def test_a_file_shown_as_current_stays_however_old(prod):
    put(FIVE, stale=False)
    assert FR.run()["files"] == 0 and len(on_disk()) == 5


@pytest.mark.parametrize("store, data", [
    ("production/{die}/{cfg}/orders.json", {"orders": [{"id": "or_1", "lines": [{"files": {"pdf": {"file_id": fid(0)}}}]}]}),
    ("production/{die}/{cfg}/orders.json", {"orders": [{"id": "or_1", "lines": [], "file_sets": [{"lines": [{"files": {"pdf": [{"file_id": fid(0)}]}}]}]}]}),    # only in the history of an order
    ("production/{die}/{cfg}/orders.json", {"orders": [{"id": "or_1", "package_files": [fid(0) + ".pdf"]}]}),
    ("production/{die}/{cfg}/threads.json", {"threads": [{"messages": [{"text": "see /files/%s?x=1" % fid(0)}]}]}),
    ("production/{die}/{cfg}/revisions.json", {"revisions": [{"number": "R1", "files": {"released_files": [fid(0)]}}]}),
    ("production/other/motor/parts.json", {"parts": [{"id": "p", "drawing_files": [{"file_id": fid(0)}]}]}),
    ("projects/p1/thread.json", {"messages": [{"doc": "doc_row_0000"}]}),
    ("some_later_store/things.json", {"a": {fid(0): 1}}),
])
def test_a_file_that_any_record_names_stays(prod, tmp_path, store, data):
    put(FIVE)
    write(tmp_path, store.format(die=PS._safe_slug(DIE), cfg=PS._safe_slug(CONFIG)), data)
    out = FR.run()
    assert (out["files"], out["kept_because_named"]) == (1, 1) and fid(0) in on_disk() and fid(1) not in on_disk()


def test_backups_and_logs_do_not_keep_a_file(prod, tmp_path):
    put(FIVE)
    write(tmp_path, "production_backup_1/orders.json", {"f": fid(0)})
    write(tmp_path, "production/x/audit.jsonl", {"f": fid(0)})
    assert FR.run()["files"] == 2


def test_a_file_two_rows_share_stays(prod):
    put(FIVE)
    PS.mutate_file(DIE, CONFIG, "documents.json", lambda d: d["documents"].append(
        {"id": "doc_twin", "file_id": fid(0), "name": "Other thing.pdf", "part_id": "pt_x", "uploaded_at": "2026-09-01T00:00:00Z", "archived": True}))
    assert FR.run()["files"] == 1 and fid(0) in on_disk()


def test_an_order_made_after_the_plan_still_keeps_its_file(prod, tmp_path, monkeypatch):
    put(FIVE)
    plan = FR.plan()
    write(tmp_path, "production/later/m/orders.json", {"f": fid(0)})
    monkeypatch.setattr(FR, "plan", lambda: plan)
    assert FR.run()["files"] == 1 and fid(0) in on_disk()


@pytest.mark.parametrize("broken", ["documents.json", "revisions.json"])
def test_a_store_that_cannot_be_read_stops_the_pass(prod, broken):
    put(FIVE)
    other = PS.production_root() / "other" / "motor"
    write(other, "production.json", {})
    write(other, "documents.json", {"documents": []})
    target = (other if broken == "documents.json" else PS.path_for(DIE, CONFIG)) / broken
    target.write_text("{ not json", encoding="utf-8")
    with pytest.raises(Exception):
        FR.run()
    assert len(on_disk()) == 5


def test_a_store_the_disk_refuses_stops_the_pass(prod, tmp_path, monkeypatch):
    put(FIVE)
    write(tmp_path, "shop/orders.json", {})
    real = FR.Path.read_bytes

    def read(self):
        if self.parent.name == "shop":
            raise PermissionError(13, "no", str(self))
        return real(self)
    monkeypatch.setattr(FR.Path, "read_bytes", read)
    with pytest.raises(PermissionError):
        FR.run()
    assert len(on_disk()) == 5


def test_a_pass_stopped_between_the_mark_and_the_file_is_finished_by_the_next(prod, monkeypatch):
    put(FIVE)
    real = FR._unlink
    monkeypatch.setattr(FR, "_unlink", lambda *a: None)
    FR.run()
    assert len(on_disk()) == 5
    monkeypatch.setattr(FR, "_unlink", real)
    assert FR.run()["finished"] == 2 and len(on_disk()) == 3


def test_a_download_says_so_and_a_restore_is_refused(prod):
    put(FIVE)
    FR.run()
    c, h = prod["client"], prod["engineer"]
    r = c.get(f"{URL}/files/{fid(0)}", headers=h)
    assert r.status_code == 410 and "old version was removed" in r.json()["detail"]
    assert c.get(f"{URL}/files/{fid(77)}", headers=h).status_code == 404
    assert c.get(f"{URL}/files/{fid(0)}", headers=prod["non_member"]).status_code in (403, 404)   # nobody without access learns of it
    r = c.post(f"{URL}/documents/doc_row_0000/archive", json={"restore": True}, headers=h)
    assert r.status_code == 409 and rows()[fid(0)]["archived"]
    assert c.post(f"{URL}/documents/doc_row_0002/archive", json={"restore": True}, headers=h).status_code == 200
    listed = c.get(f"{URL}/documents?view=archive", headers=h).json()["documents"]
    assert {d["file_id"] for d in listed if d.get("file_deleted")} == {fid(0), fid(1)}


# ── projects ─────────────────────────────────────────────────────────────────

def _five(project):
    ids = []
    for n in range(5):
        r = upload(project, name="Power board R0%d.zip" % n, data=b"PK%d" % n, folder="fabrication")
        assert r.status_code == 200, r.text
        ids.append(r.json()["id"])

    def age(d):                                                          # uploads of one second: give every one its own day
        for n, row in enumerate(d["documents"]):
            row["uploaded_at"] = "2026-10-%02dT00:00:00+00:00" % (n + 1)
            row["archived"] = n < 4
    DS.mutate_json("ciano", DS.DOCUMENTS_JSON, age)
    return ids


def test_project_files_follow_the_same_rule_and_no_reader_sees_a_dead_link(project, tmp_path):
    ids = _five(project)
    assert FR.run()["files"] == 2
    assert len(list(DS.documents_file_dir("ciano").iterdir())) == 3
    seen = project.get(PROJECT, headers=hdr("t-customer")).json()["documents"]
    assert [d["id"] for d in seen] == [ids[4]] and all(project.get(f"{PROJECT}/{d['id']}/download", headers=hdr("t-customer")).status_code == 200 for d in seen)
    all_rows = {d["id"]: d for d in project.get(f"{PROJECT}?archived=1", headers=hdr("t-admin")).json()["documents"]}
    assert all_rows[ids[0]]["file_deleted"] is True and "file_deleted" not in all_rows[ids[2]]
    assert project.get(f"{PROJECT}/{ids[0]}/download", headers=hdr("t-admin")).status_code == 410
    assert project.get(f"{PROJECT}/{ids[0]}/download", headers=hdr("t-outsider")).status_code in (403, 404)
    assert project.patch(f"{PROJECT}/{ids[0]}", headers=hdr("t-admin"), json={"archived": False}).status_code == 409
    assert project.patch(f"{PROJECT}/{ids[2]}", headers=hdr("t-admin"), json={"archived": False}).status_code == 200
    audit = [json.loads(x) for x in (tmp_path / "projects" / "ciano" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sorted(a["entity_id"] for a in audit if a["action"] == "document.file_removed") == sorted(ids[:2])


def test_the_printed_list_removes_nothing(project, capsys):
    _five(project)
    assert FR._main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["files"] == 2 and out["bytes"] == 6 and {i["folder"] for i in out["remove"]} == {"fabrication"}
    assert len(list(DS.documents_file_dir("ciano").iterdir())) == 5
