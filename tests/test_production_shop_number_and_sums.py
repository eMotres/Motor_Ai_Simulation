"""The order number of the shop, the checksums of an order and the parameters and designators of a board (owner 2026-12-25): the files of a board are recorded in the
application, the order is made there, exactly those files go to the shop, and the number the shop gives comes back.  Generic fixtures only."""
from __future__ import annotations

import hashlib
import importlib.util
import io
from pathlib import Path

import pytest

from motor_ai_sim.production import board_params as P, board_tables as T, order as O, store
from tests.test_production_access import CONFIG, DIE, ENGINEER, prod_env  # noqa: F401
from tests.test_production_board_sets import FILES, PLAIN, boards, make, package, record  # noqa: F401
from tests.test_production_order import URL, env, mk, put_file, xlsx_cells  # noqa: F401


def shop(env, oid, who="engineer", **body):  # noqa: F811
    return env["client"].post(f"{URL}/orders/{oid}/shop-number", headers=env[who], json=body)


def audited():
    p = store.audit_path(DIE, CONFIG)
    return [ln for ln in p.read_text(encoding="utf-8").splitlines() if "shop_order" in ln] if p.is_file() else []


# ── the order number of the shop ────────────────────────────────────────────

def test_the_shop_number_is_written_at_any_time_and_nothing_else_of_the_order_moves(env):  # noqa: F811
    c, h = env["client"], env["engineer"]
    oid = mk(env)["id"]
    assert "shop_order" not in O.get_order(DIE, CONFIG, oid)
    for step in (None, "ordered", "paid"):
        if step:
            assert c.post(f"{URL}/orders/{oid}/{step}", headers=h, json={}).status_code == 200
        before = O.get_order(DIE, CONFIG, oid)
        r = shop(env, oid, number=f"  W2026 {step} ", on="2026-12-24")
        assert r.status_code == 200, r.text
        after = O.get_order(DIE, CONFIG, oid)
        new = after.pop("shop_order")
        before.pop("shop_order", None)
        assert after == before and O.version_of(after) == O.version_of(before)
        assert (new["number"], new["on"], new["by"]) == (f"W2026 {step}", "2026-12-24", ENGINEER) and r.json()["shop_order"] == new
    rows = c.get(f"{URL}/orders", headers=h).json()["orders"]
    assert rows[0]["shop_order"]["number"] == "W2026 paid"
    every = c.get("/api/orders", headers=env["admin"])
    assert next(r for r in every.json()["orders"] if r["id"] == oid)["shop_order_number"] == "W2026 paid"


def test_the_same_number_twice_is_written_once_and_an_empty_one_takes_it_off(env):  # noqa: F811
    oid = mk(env)["id"]
    first = shop(env, oid, number="N 1", on="2026-12-24").json()["shop_order"]
    assert shop(env, oid, number="N 1", on="2026-12-24").json()["shop_order"] == first and len(audited()) == 1
    assert "shop_order" not in shop(env, oid, number="").json() and "shop_order" not in O.get_order(DIE, CONFIG, oid) and len(audited()) == 2
    assert shop(env, oid, number=" ").status_code == 200 and len(audited()) == 2


@pytest.mark.parametrize("body, status", [({"number": "x" * 81}, 422), ({"number": "1", "on": "24.12.2026"}, 422), ({"number": "IBAN: DE89370400440532013000"}, 422), ({"number": "1", "iban": "x"}, 422)])
def test_what_is_not_a_shop_number(env, body, status):  # noqa: F811
    oid = mk(env)["id"]
    assert shop(env, oid, **body).status_code == status and "shop_order" not in O.get_order(DIE, CONFIG, oid)


def test_a_cancelled_order_an_unknown_one_and_a_person_without_the_right(env, monkeypatch):  # noqa: F811
    c, h = env["client"], env["engineer"]
    oid = mk(env)["id"]
    assert shop(env, "po_none", number="1").status_code == 404
    for who in ("oem_nda", "oem_no_nda", "non_member"):
        assert shop(env, oid, who, number="1").status_code in (401, 403, 404)
    from motor_ai_sim.production import access
    real = access.can_order_and_price
    monkeypatch.setattr(access, "can_order_and_price", lambda user, production: user.get("email") != ENGINEER and real(user, production))
    assert shop(env, oid, number="1").status_code == 403
    monkeypatch.setattr(access, "can_order_and_price", real)
    assert c.post(f"{URL}/orders/{oid}/ordered", headers=h, json={}).status_code == 200
    assert c.post(f"{URL}/orders/{oid}/cancel", headers=h, json={"reason": "not needed"}).status_code == 200
    assert shop(env, oid, number="1").status_code == 409 and "shop_order" not in O.get_order(DIE, CONFIG, oid)


# ── the checksums ───────────────────────────────────────────────────────────

def test_the_list_holds_exactly_the_files_of_the_zip(boards):  # noqa: F811
    c, h = boards["client"], boards["engineer"]
    record(boards)
    oid = make(boards, ids=("pt_board", "pt_shaft")).json()["order"]["id"]
    zipped = {n: hashlib.sha256(d).hexdigest() for n, d in package(boards, oid).items()}
    r = c.get(f"{URL}/orders/{oid}/files", headers=h).json()
    assert r["order_id"] == oid and r["status"] == "draft" and {f["arcname"]: f["sha256"] for f in r["files"]} == zipped
    assert {f["role"] for f in r["files"] if f["part_id"] == "pt_board"} == {"gerber", "bom", "cpl"} and "path" not in r["files"][0] and "file_id" not in r["files"][0]
    t = c.get(f"{URL}/orders/{oid}/SHA256SUMS.txt", headers=h)
    assert t.status_code == 200 and dict(reversed(ln.split("  ", 1)) for ln in t.text.splitlines()) == zipped and r["number"] in t.headers["content-disposition"]
    for who in ("oem_no_nda", "non_member"):
        for what in ("files", "SHA256SUMS.txt"):
            assert c.get(f"{URL}/orders/{oid}/{what}", headers=boards[who]).status_code in (401, 403, 404)


def test_an_order_without_files_has_no_list(env):  # noqa: F811
    oid = mk(env, ids=("pt_bolt",))["id"]
    assert [env["client"].get(f"{URL}/orders/{oid}/{w}", headers=env["engineer"]).status_code for w in ("package.zip", "files", "SHA256SUMS.txt")] == [404] * 3


# ── agent-account files-check ───────────────────────────────────────────────

@pytest.fixture()
def tool():
    spec = importlib.util.spec_from_file_location("agent_account", Path(__file__).resolve().parent.parent / "scripts" / "agents" / "agent_account.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_files_check_says_the_same_or_names_every_difference(boards, tool, tmp_path, capsys):  # noqa: F811
    record(boards)
    o = make(boards).json()["order"]
    asked = []

    def get(path):
        asked.append(path)
        r = boards["client"].get(path, headers=boards["engineer"])
        return r.status_code, r.content
    cart = tmp_path / "cart"
    (cart / "assembly").mkdir(parents=True)
    names = {role: FILES[f][0] for f, role in PLAIN["set_files"]}
    for f, role in PLAIN["set_files"]:
        ((cart if role == "gerber" else cart / "assembly") / FILES[f][0]).write_bytes(FILES[f][1])

    def run(*paths, order=o["id"], roles=()):
        code = tool.files_check(DIE, CONFIG, order, paths or [cart], roles, get)
        got = capsys.readouterr()
        return code, got.out + got.err
    code, out = run()
    assert code == 0 and out.count("OK ") == 3 and "the same files (3)" in out and "%20" not in out
    assert run(order=o["number"])[0] == 0 and run(order="PO-1999-001")[0] == 1
    (cart / "renamed.zip").write_bytes((cart / names["gerber"]).read_bytes())
    (cart / names["gerber"]).unlink()
    assert run()[0] == 0                                                                # the content decides, not the name
    (cart / "renamed.zip").rename(cart / names["gerber"])
    (cart / "assembly" / names["bom"]).write_bytes(b"R1,11k")
    (cart / "assembly" / names["cpl"]).unlink()
    (cart / "old.zip").write_bytes(b"old")
    code, out = run()
    lines = [ln.split()[0] for ln in out.splitlines()]
    assert code == 3 and lines[:4] == ["OK", "DIFFERENT", "EXTRA", "MISSING"] and "NOT the files of the order" in out and names["cpl"] in out
    assert run(cart / names["gerber"], roles=["gerber"])[0] == 0                        # only the bare board goes to this shop
    code, out = run(cart / names["gerber"], roles=["bom"])
    assert code == 3 and "NOT ASKED" in out and "MISSING" in out
    assert run(cart / names["gerber"], roles=["gerbers"])[0] == 3 and run(tmp_path / "none")[0] == 1
    assert all(p.startswith("/api/production/") and " " not in p for p in asked)


def test_files_check_is_a_command_of_the_tool(tool, monkeypatch, capsys):
    seen = {}

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["agent-account", *argv])
        return tool.main()
    monkeypatch.setattr(tool, "files_check", lambda *a: seen.update(a=a) or 3)
    assert run("files-check", "D 1", "C", "PO-2026-001", "a.zip", "b.csv", "--roles", "gerber, bom") == 3
    assert seen["a"] == ("D 1", "C", "PO-2026-001", ["a.zip", "b.csv"], ["gerber", "bom"])

    def refuse(*a):
        raise OSError("no")
    monkeypatch.setattr(tool, "files_check", refuse)
    assert run("files-check", "D", "C", "x", "a.zip") == 1 and "files-check" in capsys.readouterr().err


# ── the parameters of a board ───────────────────────────────────────────────

GIVEN = {"layers": 4, "thickness_mm": 1.6, "copper_oz": 2, "inner_copper_oz": 0.5, "finish": "enig", "colour": "green", "sides": "both"}


def test_the_parameters_are_kept_with_the_set_and_the_order_and_printed(boards):  # noqa: F811
    c, h = boards["client"], boards["engineer"]
    assert set(c.get(f"{URL}/boards/pt_board", headers=h).json()["choices"]) == {"finish", "colour", "sides"}
    assert "params" not in record(boards).json()["sets"][0]                             # not given: the set looks as before
    sets = record(boards, params=GIVEN).json()["sets"]
    assert len(sets) == 2 and sets[0]["params"] == GIVEN and len(record(boards, params=GIVEN).json()["sets"]) == 2
    oid = make(boards).json()["order"]["id"]
    assert O.get_order(DIE, CONFIG, oid)["lines"][0]["board"]["params"] == GIVEN
    text = next(r for r in xlsx_cells(boards, oid) if r[1] and "Control PCB" in str(r[1]))[-1]
    assert "4 layers" in text and "1.6 mm" in text and "ENIG" in text and "both sides" in text


@pytest.mark.parametrize("params, assembly", [({"layers": 2.5}, True), ({"layers": 0}, True), ({"layers": True}, True), ({"thickness_mm": "1.6"}, True), ({"thickness_mm": float("1e9")}, True),
                                              ({"finish": "gold"}, True), ({"other": 1}, True), (["x"], True), ({"sides": "top"}, False), ({"inner_copper_oz": 1}, True), ({"layers": 2, "inner_copper_oz": 1}, True)])
def test_wrong_parameters_are_refused(boards, params, assembly):  # noqa: F811
    r = record(boards, params=params, assembly=assembly)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_params"


def test_empty_parameters_are_no_parameters():
    assert P.clean({"layers": "", "finish": None}, True) == {} and P.clean(None, False) == {} and P.sheet_line({}) == "" and P.sheet_line(None) == ""


# ── the designators ─────────────────────────────────────────────────────────

def _xlsx(rows):
    from openpyxl import Workbook
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("name, data, want", [
    ("b.csv", b'Comment,Designator,Footprint\n10k,"R1, R2",0402\n1u,C3-C5,0402\n', ["C3", "C4", "C5", "R1", "R2"]),
    ("b.csv", "﻿Ref;Value\nR1;10k\nU2;x\n".encode(), ["R1", "U2"]), ("b.txt", b"Title of the export\nRef Des\tX\tY\nR1\t1\t1\n", ["R1"]),
    ("b.csv", "Designator\tX\nR1\t1\n".encode("utf-16"), ["R1"]), ("b.csv", "位号,数量\nR1,1\n".encode("gb18030"), ["R1"]),
    ("b.csv", b"Reference,Value,DNP\nR1,1k,\nR2,1k,DNP\nR3,1k,no\n", ["R1", "R3"]),
    ("b.csv", b"R1,10k", None), ("b.csv", b"", None), ("b.csv", b"Designator,X\n", None), ("b.pdf", b"Designator,X\nR1,1", None), ("b.xlsx", b"not a workbook", None)])
def test_designators_are_read_only_from_a_table_that_names_them(tmp_path, name, data, want):
    (tmp_path / "f").write_bytes(data)
    assert T.designators(tmp_path / "f", name) == want


def test_designators_of_a_workbook_and_the_short_list(tmp_path):
    (tmp_path / "f").write_bytes(_xlsx([["Board", None], ["Qty", "Designator"], [2, "R10,R2"], [1, "U1"]]))
    assert T.designators(tmp_path / "f", "b.xlsx") == ["R10", "R2", "U1"]
    assert T.listed(["R10", "R2", "C1"]) == "C1, R2, R10" and T.listed([f"R{i}" for i in range(1, 16)]).endswith("R12 (+3)")


def test_a_part_without_a_place_and_a_place_without_a_part_are_confirmed_before_the_order(boards):  # noqa: F811
    docs = store.load_file(DIE, CONFIG, "documents.json")["documents"]
    for fid, name, data in (("f_bomhead", "b-bom.csv", b"Designator,Value\n\"R1,R2\",1k\n"), ("f_cplhead", "b-cpl.csv", b"Designator,X\nR1,1\nU1,2\n"), ("f_cplgood", "c-cpl.csv", b"Designator,X\nR1,1\nR2,2\n")):
        put_file(fid, data)
        docs.append({"id": "doc_" + fid, "file_id": fid, "name": name, "part_id": "pt_board", "uploaded_at": "2026-12-20T00:00:00Z"})
    store.save_file(DIE, CONFIG, "documents.json", {"documents": docs})
    s = record(boards, [("f_gerber", "gerber"), ("f_bomhead", "bom"), ("f_cplhead", "cpl")]).json()["sets"][0]
    assert [(w["key"], w["refs"]) for w in s["variants"][0]["warnings"]] == [("not_placed", "R2"), ("not_in_bom", "U1")] and "placed" not in s["variants"][0]
    assert all("refs" not in f for f in s["files"])
    d = make(boards).json()["detail"]
    assert d["code"] == "board_confirm" and O.list_orders(DIE, CONFIG) == []
    assert make(boards, {"pt_board": {"set_id": s["id"], "confirmed": ["not_placed", "not_in_bom"]}}).status_code == 200
    bare = record(boards, [("f_gerber", "gerber"), ("f_bomhead", "bom"), ("f_cplhead", "cpl")], assembly=False).json()["sets"][0]
    assert bare["variants"][0]["warnings"] == []
    good = record(boards, [("f_gerber", "gerber"), ("f_bomhead", "bom"), ("f_cplgood", "cpl")]).json()["sets"][0]
    assert good["variants"][0] == {"name": "", "gerber": True, "warnings": [], "placed": 2}
