"""A production's specification configuration (``spec_config``, design of 2026-12-10): the URL / link / access stay on the as-built
configuration, the generated specification reads the configuration an admin named, and every header says which it shows."""
from __future__ import annotations

import io
import json

import pytest
import yaml
from openpyxl import load_workbook

from motor_ai_sim.production import bom_xlsx, motor_spec_routes, motor_spec_xlsx, project_link, spec_config, store
from tests.test_production_access import ADMIN, CONFIG, DIE, prod_env  # noqa: F401  (fixture)
from tests.test_production_files import _create

SPEC = "L14"
LABEL_EN = "Spec: L14 (current); as built: L12"


@pytest.fixture()
def env(prod_env, tmp_path, monkeypatch):  # noqa: F811
    from motor_ai_sim.routes import family
    dies = tmp_path / "dies"
    for die, cfgs in ((DIE, (CONFIG, SPEC, "L16", "L18")), ("OTHER 1", ("X1",))):
        d = dies / die
        d.mkdir(parents=True)
        (d / "die.yaml").write_text(yaml.safe_dump({"name": die, "geometry": {}}), encoding="utf-8")
        for c in cfgs:
            (d / ("%s.yaml" % c)).write_text(yaml.safe_dump({"marker": c, "duties": [{"name": "rated-" + c}]}), encoding="utf-8")
    monkeypatch.setattr(family, "_die_dir", lambda die: dies / die)
    monkeypatch.setenv("MOTRES_OBJECT_REGISTRY_ROOT", str(tmp_path / "registry"))
    _create(prod_env)
    prod_env["dies"] = dies
    return prod_env


def _base(suffix=""):
    return "/api/production/%s/%s%s" % (DIE, CONFIG, suffix)


def _set(env, cfg, reason="the factory builds the next lot to it", who="admin", **extra):
    return env["client"].put(_base("/spec_config"), headers=env[who], json={"config": cfg, "reason": reason, **extra})


def _record():
    return json.loads((store.path_for(DIE, CONFIG) / "production.json").read_text(encoding="utf-8"))


# ── the set route ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_admin_sets_it_with_a_history_row_and_an_audit_line(env):
    before = _record()
    r = _set(env, SPEC)
    assert r.status_code == 200, r.text
    assert r.json()["spec_config"] == SPEC and r.json()["current"] == SPEC and r.json()["as_built"] == CONFIG
    rec = _record()
    assert rec["spec_config"] == SPEC and rec["die"] == DIE and rec["config"] == CONFIG and rec["members"] == before["members"]
    (row,) = rec["spec_config_history"]
    assert row["by"] == ADMIN and row["old"] is None and row["new"] == SPEC and row["reason"] == "the factory builds the next lot to it" and row["at"]
    audit = [json.loads(x) for x in store.audit_path(DIE, CONFIG).read_text(encoding="utf-8").splitlines() if x.strip()]
    assert audit[-1]["entity"] == "spec_config" and audit[-1]["snapshot"]["to"] == SPEC and audit[-1]["snapshot"]["from"] is None
    # null clears, with its own row; the URL's own configuration is stored as empty too
    assert _set(env, "L16").status_code == 200
    assert _set(env, None, reason="back to as built").status_code == 200
    rec = _record()
    assert "spec_config" not in rec
    assert [(h["old"], h["new"]) for h in rec["spec_config_history"]] == [(None, SPEC), (SPEC, "L16"), ("L16", None)]
    assert _set(env, CONFIG).json()["spec_config"] is None and "spec_config" not in _record()


def test_non_admins_are_refused(env):
    for who in ("engineer", "oem_nda", "non_member"):
        assert _set(env, SPEC, who=who).status_code in (401, 403), who
    assert "spec_config" not in _record() and "spec_config_history" not in _record()


@pytest.mark.parametrize("body,code", [
    ({"config": "X1"}, 404),                                  # a configuration of ANOTHER die does not exist under this die
    ({"config": "X1", "die": "OTHER 1"}, 422),                 # naming the other die is refused outright
    ({"config": {"die": "OTHER 1", "config": "X1"}}, 422),
    ({"config": "NOPE"}, 404),
    ({"config": "../OTHER 1/X1"}, 422),
    ({"config": SPEC, "reason": "  "}, 422),                   # a reason is required
    ({"reason": "x"}, 422),                                    # no config key at all
])
def test_refusals(env, body, code):
    r = env["client"].put(_base("/spec_config"), headers=env["admin"], json={"reason": "r", **body})
    assert r.status_code == code, (body, r.status_code, r.text)
    assert "spec_config" not in _record() and "spec_config_history" not in _record()


def test_an_archived_configuration_is_refused(env):
    from motor_ai_sim import config_archive
    config_archive.archive(DIE, "L18", by=ADMIN, reason="old")
    r = _set(env, "L18")
    assert r.status_code == 409 and "archived" in r.text
    assert "spec_config" not in _record()


def test_an_unreadable_record_is_never_written_and_never_read_as_the_default(env):
    p = store.path_for(DIE, CONFIG) / "production.json"
    p.write_text("{ not json", encoding="utf-8")
    assert _set(env, SPEC).status_code == 503
    assert p.read_text(encoding="utf-8") == "{ not json"                 # the damaged record stays as it was
    assert env["client"].get(_base("/motor_spec"), headers=env["admin"]).status_code == 503
    with pytest.raises(Exception) as exc:
        spec_config.spec_motor({}, DIE, CONFIG)
    assert getattr(exc.value, "status_code", None) == 503
    with pytest.raises(Exception):
        spec_config.spec_motor({"die": DIE, "spec_config": 5}, DIE, CONFIG)


def test_get_shows_it_and_the_history_to_editors_only(env):
    c = env["client"]
    r = c.get(_base("/spec_config"), headers=env["engineer"]).json()
    assert r == {"die": DIE, "as_built": CONFIG, "spec_config": None, "current": CONFIG, "history": []}
    _set(env, SPEC)
    r = c.get(_base("/spec_config"), headers=env["engineer"]).json()
    assert r["spec_config"] == SPEC and r["current"] == SPEC and len(r["history"]) == 1
    o = c.get(_base("/spec_config"), headers=env["oem_nda"]).json()
    assert o["current"] == SPEC and "history" not in o
    assert c.get(_base("/spec_config"), headers=env["non_member"]).status_code == 404


def test_the_header_exposes_spec_config_without_the_history(env):
    c = env["client"]
    before = c.get(_base(), headers=env["engineer"]).json()
    assert "spec_config" not in before
    _set(env, SPEC)
    h = c.get(_base(), headers=env["engineer"]).json()
    assert h["spec_config"] == SPEC and h["config"] == CONFIG and "spec_config_history" not in h
    assert {k: v for k, v in h.items() if k not in ("spec_config", "updated_at")} == {k: v for k, v in before.items() if k != "updated_at"}
    rows = c.get("/api/production", headers=env["engineer"]).json()["productions"]
    assert rows[0]["spec_config"] == SPEC and "spec_config_history" not in rows[0]
    viewer = project_link.viewer_header(_record())
    assert viewer["spec_config"] == SPEC and "spec_config_history" not in viewer and viewer["members"] == []


# ── the consumers read the spec configuration; the default is unchanged ───────────────────────────────────────────────────

def _spy_table(monkeypatch):
    """Record what the real ``_table`` reads (the configuration file, the stored results, the designation)."""
    from motor_ai_sim import duty_results, motor_designation
    from motor_ai_sim.production import motor_spec
    seen = []

    def build_table(**kw):
        seen.append((kw["die"], kw["config"], kw["cfg_doc"].get("marker")))
        return {"die": kw["die"], "config": kw["config"], "per_mass_basis": "full", "sections": [{"id": "data", "title": {"en": "D", "zh": "D"},
                "rows": []}], "duties": {"peak": None, "optimal": None}, "motor_label": {"en": "Motor", "zh": "电机"}, "min_steps": 96}
    monkeypatch.setattr(motor_spec, "build_table", build_table)
    monkeypatch.setattr(duty_results, "get", lambda die, cfg: seen.append(("results", die, cfg)) or {})
    monkeypatch.setattr(motor_designation, "for_motor", lambda die, cfg: {"designation": "D-%s" % cfg})
    return seen


def test_default_table_is_the_url_configuration_and_carries_no_new_key(env, monkeypatch):
    seen = _spy_table(monkeypatch)
    prod = _record()
    t0 = motor_spec_routes._table(DIE, CONFIG, prod)
    t1 = motor_spec_routes._table(DIE, CONFIG, {**prod, "spec_config": None})
    t2 = motor_spec_routes._table(DIE, CONFIG, {**prod, "spec_config": CONFIG})
    assert t0 == t1 == t2 and "spec" not in t0
    assert t0["config"] == CONFIG and t0["designation"] == "D-L12"
    assert set(t0) == {"die", "config", "per_mass_basis", "sections", "duties", "motor_label", "min_steps", "designation", "notes", "revision",
                       "generated_at"}
    assert seen[0] == ("results", DIE, CONFIG) and seen[1] == (DIE, CONFIG, CONFIG)
    # the Excel file of a default table: exactly what it was (no extra row, the same name)
    wb = load_workbook(io.BytesIO(motor_spec_xlsx.build_workbook(t0)))
    assert [r[0] for r in wb.active.iter_rows(values_only=True)][:2] == ["Motor / 电机", "Revision / 版本"]
    assert motor_spec_xlsx.file_name(t0).startswith("Motor_specification_CIANO14_40_new_L12_spec_rev")


def test_motor_spec_table_and_xlsx_read_the_spec_configuration_and_name_it(env, monkeypatch):
    seen = _spy_table(monkeypatch)
    _set(env, SPEC)
    c = env["client"]
    t = c.get(_base("/motor_spec"), headers=env["engineer"]).json()
    assert (DIE, SPEC, SPEC) in seen and ("results", DIE, SPEC) in seen and not any(s[-1] == CONFIG for s in seen)
    assert t["config"] == SPEC and t["designation"] == "D-L14"
    assert t["spec"] == {"die": DIE, "config": SPEC, "as_built": CONFIG, "label": {"en": LABEL_EN, "zh": "规格：L14（当前）；实际制造：L12"}}
    x = c.get(_base("/motor_spec.xlsx"), headers=env["engineer"])
    assert x.status_code == 200 and "CIANO14_40_new_L14_spec_rev" in x.headers["content-disposition"]
    rows = list(load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True))
    assert rows[2][0] == "Specification / 规格" and LABEL_EN in rows[2][1]
    # the xlsx of the same table without ``spec`` is the default layout: the spec row is the ONE difference
    plain = {k: v for k, v in t.items() if k != "spec"}
    base_rows = list(load_workbook(io.BytesIO(motor_spec_xlsx.build_workbook(plain))).active.iter_rows(values_only=True))
    assert base_rows == rows[:2] + rows[3:]


def test_motor_view_and_its_field_read_the_spec_configuration(env, monkeypatch):
    from motor_ai_sim.development import motor_view, motors
    seen = {}
    monkeypatch.setattr(motors, "motor_view_for", lambda die, cfg, path, doc, authorization: seen.setdefault("v", []).append((die, cfg, doc.get("marker")))
                        or {"die": die, "config": cfg, "duties": []})
    monkeypatch.setattr(motor_view, "field_payload", lambda die, cfg, duty, kind: seen.setdefault("f", []).append((die, cfg, duty)) or {"ok": 1})
    monkeypatch.setattr(motor_view, "with_build_verdict", lambda payload, die, doc, duty: {**payload, "marker": doc.get("marker")})
    c = env["client"]
    v = c.get(_base("/motor_view"), headers=env["oem_nda"]).json()
    assert v == {"die": DIE, "config": CONFIG, "duties": []} and seen["v"][-1] == (DIE, CONFIG, CONFIG)       # default: unchanged
    assert c.get(_base("/motor_view/rated-L12/field/em"), headers=env["oem_nda"]).json() == {"ok": 1, "marker": CONFIG}
    _set(env, SPEC)
    v = c.get(_base("/motor_view"), headers=env["oem_nda"]).json()
    assert seen["v"][-1] == (DIE, SPEC, SPEC) and v["config"] == SPEC and v["spec"]["label"]["en"] == LABEL_EN
    assert c.get(_base("/motor_view/rated-L12/field/em"), headers=env["oem_nda"]).status_code == 404      # the as-built duty is not the spec's
    f = c.get(_base("/motor_view/rated-L14/field/em"), headers=env["oem_nda"])
    assert f.json() == {"ok": 1, "marker": SPEC} and seen["f"][-1] == (DIE, SPEC, "rated-L14")
    assert c.get(_base("/motor_view"), headers=env["non_member"]).status_code == 404                     # access stays on the URL's production


def test_a_spec_configuration_that_went_missing_or_was_archived_fails_closed(env, monkeypatch):
    _spy_table(monkeypatch)
    _set(env, SPEC)
    from motor_ai_sim import config_archive
    config_archive.archive(DIE, SPEC, by=ADMIN, reason="old")
    assert env["client"].get(_base("/motor_spec"), headers=env["engineer"]).status_code == 409
    config_archive.restore(DIE, SPEC, by=ADMIN)
    (env["dies"] / DIE / ("%s.yaml" % SPEC)).unlink()
    assert env["client"].get(_base("/motor_spec"), headers=env["engineer"]).status_code == 404
    assert env["client"].get(_base("/motor_view"), headers=env["engineer"]).status_code == 404


def test_checklist_names_the_spec_configuration(env):
    c = env["client"]
    d0 = c.get(_base("/checklist"), headers=env["engineer"]).json()
    assert "spec" not in d0
    x0 = load_workbook(io.BytesIO(c.get(_base("/checklist.xlsx"), headers=env["engineer"]).content))
    legend0 = [r[0] for r in x0.worksheets[2].iter_rows(values_only=True)]
    assert "Specification / 规格" not in legend0
    _set(env, SPEC)
    d1 = c.get(_base("/checklist"), headers=env["engineer"]).json()
    assert d1["spec"]["config"] == SPEC and d1["spec"]["label"]["en"] == LABEL_EN
    assert {k: v for k, v in d1.items() if k != "spec"} == d0
    x1 = load_workbook(io.BytesIO(c.get(_base("/checklist.xlsx"), headers=env["engineer"]).content))
    legend1 = list(x1.worksheets[2].iter_rows(values_only=True))
    row = next(r for r in legend1 if r[0] == "Specification / 规格")
    assert LABEL_EN in row[1]
    assert [r[0] for r in legend1 if r[0] != "Specification / 规格"] == legend0


def test_bom_names_the_spec_configuration_and_still_imports_back(env):
    c = env["client"]
    b0 = c.get(_base("/bom"), headers=env["engineer"]).json()
    assert "spec" not in b0
    c0 = c.get(_base("/bom.xlsx"), headers=env["engineer"]).content
    x0 = load_workbook(io.BytesIO(c0))
    assert bom_xlsx.SPEC_SHEET not in x0.sheetnames
    f0 = load_workbook(io.BytesIO(c.get(_base("/bom.xlsx"), headers=env["oem_nda"]).content))
    assert f0.sheetnames == [bom_xlsx.FACTORY_SHEET]
    _set(env, SPEC)
    b1 = c.get(_base("/bom"), headers=env["engineer"]).json()
    assert b1["spec"]["label"]["en"] == LABEL_EN and {k: v for k, v in b1.items() if k != "spec"} == b0
    assert c.get(_base("/bom"), headers=env["oem_nda"]).json()["spec"]["config"] == SPEC
    content = c.get(_base("/bom.xlsx"), headers=env["engineer"]).content
    x1 = load_workbook(io.BytesIO(content))
    assert x1.sheetnames == x0.sheetnames + [bom_xlsx.SPEC_SHEET]
    assert LABEL_EN in x1[bom_xlsx.SPEC_SHEET]["B1"].value
    assert bom_xlsx.parse_workbook(content) == bom_xlsx.parse_workbook(c0)          # the import reads the BOM sheet only, as before
    f1 = load_workbook(io.BytesIO(c.get(_base("/bom.xlsx"), headers=env["oem_nda"]).content))
    assert f1.sheetnames == [bom_xlsx.FACTORY_SHEET, bom_xlsx.SPEC_SHEET]


def test_the_project_card_entry_carries_spec_config(env):
    from motor_ai_sim.development import productions
    project = {"id": "p1", "members": [], "linked_motors": [{"die": DIE, "config": CONFIG}]}
    e0 = productions._entry({"email": ADMIN, "role": "admin"}, project, project["linked_motors"][0])
    assert e0 is not None and "spec_config" not in e0
    _set(env, SPEC)
    e1 = productions._entry({"email": ADMIN, "role": "admin"}, project, project["linked_motors"][0])
    assert e1["spec_config"] == SPEC and e1["config"] == CONFIG and e1["linked_config"] == CONFIG


# ── a configuration that a production's specification is built from cannot be archived; the header-only files tolerate a vanished one ──
def test_a_spec_configuration_cannot_be_archived_and_the_headers_tolerate_a_vanished_one(tmp_path, monkeypatch):
    from motor_ai_sim import config_archive as CA
    from motor_ai_sim.production import spec_config as SC, store
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "prod"))
    pdir = store.path_for("DIE X", "L50")
    pdir.mkdir(parents=True)
    (pdir / "production.json").write_text('{"die": "DIE X", "config": "L50", "spec_config": "L50 new"}', encoding="utf-8")
    refused = CA.refusals("DIE X", "L50 new", projects=[], productions=[], jobs=[])
    assert [r["code"] for r in refused] == ["spec_config"] and refused[0]["names"] == ["DIE X/L50"]
    assert CA.refusals("DIE X", "other", projects=[], productions=[], jobs=[]) == []
    # a spec configuration that cannot be resolved leaves the BOM / checklist header block out (their data is the as-built one's)
    monkeypatch.setattr(SC, "_check_config", lambda die, name: (_ for _ in ()).throw(SC.HTTPException(status_code=404, detail="gone")))
    assert SC.block_for({"die": "DIE X", "spec_config": "L50 new"}, "DIE X", "L50") is None
