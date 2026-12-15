"""Our internal free text never reaches the factory (owner 2026-12-15, through the coordinator).

Pinned: for a production member with role ``oem`` the stored motor view, its field payloads and the bench-test model block carry no
note text (the passport ``note`` / ``inherited_note``, a duty ``note``, ``*_note`` remarks, ``notes`` lists, ``*_reason`` sentences,
e-mail addresses); numbers, codes and the short basis labels stay; an engineer's answer is byte-identical to the unfiltered payload.  The
motor specification and the motor test sheet (JSON, Excel, PDF) are built from numbers only: fed a configuration whose every note says
the marker, none of them carries it.  Synthetic data only."""
from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from motor_ai_sim.production import internal_text as IT

MARK = "INTERNAL-REMARK-7781"
OEM, ENG, ADMIN = "factory@example.com", "eng@example.com", "admin@example.com"


def _summary():
    """A saved duty summary with the free-text keys a real one carries, each saying the marker."""
    return {"T_em_avg_Nm": 5.0, "V_line_peak_V": 40.0, "KV_noload_rpm_per_V_line": 60.0, "n_steps_per_period": 96,
            "torque_basis": "energy", "ldq_method": "incremental",
            "dq_note": MARK, "steady_state_note": MARK, "eddy_method_note": MARK, "bearing_temp_note": MARK,
            "mass_partial_reason": MARK + " because of a missing part",
            "mech_losses": {"P_W": 3.0, "notes": [MARK, MARK]},
            "rotor_net_force": {"F_N": 0.1, "reason": MARK + " in a sentence"},
            "end3d": {"k_flux": 0.95, "fidelity": "stage A", "note": MARK, "inherited_note": MARK},
            "saved_by": "someone@example.com"}


def test_strip_rule():
    payload = {"duties": [{"duty": "rated", "note": MARK, "panel": {"summary": _summary()},
                           "hidden": [{"kind": "rotor_stress", "reason": "superseded"}], "mesh": {"mesh.note": MARK, "sim.stepsPP": 96}}]}
    out, removed = IT.strip(payload)
    text = json.dumps(out)
    assert MARK not in text and "example.com" not in text
    s = out["duties"][0]["panel"]["summary"]
    assert s["end3d"] == {"k_flux": 0.95, "fidelity": "stage A"} and s["torque_basis"] == "energy" and s["T_em_avg_Nm"] == 5.0
    assert out["duties"][0]["hidden"] == [{"kind": "rotor_stress", "reason": "superseded"}]          # a code stays
    assert out["duties"][0]["mesh"] == {"sim.stepsPP": 96}
    assert "duties[0].panel.summary.end3d.note" in removed and "duties[0].panel.summary.end3d.inherited_note" in removed
    assert payload["duties"][0]["note"] == MARK                                                        # the input is untouched


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from motor_ai_sim import auth, users as U
    from motor_ai_sim.api import app
    monkeypatch.setenv("MOTRES_PRODUCTION_ROOT", str(tmp_path / "production"))
    monkeypatch.setenv("MOTRES_MOTOR_TESTS_ROOT", str(tmp_path / "motor_tests"))
    monkeypatch.setattr(U, "_USERS_FILE", tmp_path / "users.json")
    monkeypatch.setenv("AUTH_SECRET", "test-secret-oem-no-notes-123456789")
    monkeypatch.setattr(auth, "_ADMIN_EMAILS", {ADMIN})
    monkeypatch.setattr(auth, "AUTH_ENFORCE", False)
    monkeypatch.setenv("ADMIN_AUDIT_FILE", str(tmp_path / "admin_audit.jsonl"))
    U.create_user(ADMIN, "password-admin", role="admin", name="Admin")
    U.create_user(ENG, "password-eng", role="engineer", name="Engineer")
    U.create_user(OEM, "password-oem", role="oem", name="Factory")
    U.set_nda(OEM, True, "2026-10-01", by=ADMIN)
    h = {e: {"Authorization": f"Bearer {U.issue_token(e)}"} for e in (ADMIN, ENG, OEM)}
    client = TestClient(app)
    r = client.post("/api/admin/production/D/M1", headers=h[ADMIN], json={
        "title": {"en": "Motor", "zh": "电机", "src_lang": "en", "status": {"en": "confirmed", "zh": "confirmed"}},
        "order_quantity": 2, "product_type": "motor", "members": [{"email": ENG, "role": "engineer"}, {"email": OEM, "role": "oem"}]})
    assert r.status_code == 200, r.text
    return client, h


def test_motor_view_and_field_for_the_factory(env, monkeypatch):
    from motor_ai_sim.development import motor_view, motors
    from motor_ai_sim.production import motor_spec_routes as R
    client, h = env
    raw = {"duties": [{"duty": "rated", "note": MARK, "panel": {"summary": _summary()}}]}
    monkeypatch.setattr(R, "_catalog_motor", lambda die, config: (None, {"duties": [{"name": "rated"}]}))
    monkeypatch.setattr(motors, "motor_view_for", lambda *a, **k: json.loads(json.dumps(raw)))
    monkeypatch.setattr(motor_view, "field_payload", lambda *a, **k: {"values": [1.0, 2.0], "note": MARK})
    monkeypatch.setattr(motor_view, "with_build_verdict", lambda payload, *a, **k: payload)
    oem = client.get("/api/production/D/M1/motor_view", headers=h[OEM])
    assert oem.status_code == 200 and MARK not in oem.text and "example.com" not in oem.text
    assert oem.json()["duties"][0]["panel"]["summary"]["end3d"]["k_flux"] == 0.95
    eng = client.get("/api/production/D/M1/motor_view", headers=h[ENG])
    assert eng.json() == raw                                                           # the engineer: unchanged
    f_oem = client.get("/api/production/D/M1/motor_view/rated/field/thermal", headers=h[OEM])
    assert f_oem.status_code == 200 and f_oem.json() == {"values": [1.0, 2.0]}
    assert client.get("/api/production/D/M1/motor_view/rated/field/thermal", headers=h[ENG]).json()["note"] == MARK


def test_bench_tests_model_block_for_the_factory(env, monkeypatch):
    from motor_ai_sim.motor_tests import model_source
    client, h = env
    model = {"available": True, "duties": [], "noload": [], "r_ref": None, "l_ref": None, "l_stator_only": None, "magnet": {"points": []},
             "mass_kg": None, "mech": None, "connection": "star", "has_bearings": False,
             "end3d": {"k_flux": 0.95, "inherited_note": MARK, "note": MARK, "source": "Stage A"}}
    monkeypatch.setattr(model_source, "collect", lambda die, config: json.loads(json.dumps(model)))
    oem = client.get("/api/motor-tests/D/M1", headers=h[OEM])
    assert oem.status_code == 200, oem.text
    assert MARK not in oem.text and oem.json()["model"]["end3d"]["k_flux"] == 0.95
    eng = client.get("/api/motor-tests/D/M1", headers=h[ENG])
    assert eng.json()["model"]["end3d"]["inherited_note"] == MARK


def _docs():
    duty = lambda name, rpm, cur: {"name": name, "rpm": rpm, "current": cur, "note": MARK, "summary": {**_summary(), "rpm": rpm},   # noqa: E731
                                   "mesh": {"sim.stepsPP": 96, "mesh.note": MARK}, "result": {"build_sig": "new", "note": MARK}}
    die_doc = {"geometry": {"num_slots": 12, "num_poles": 14, "air_gap": 0.5}, "note": MARK}
    cfg_doc = {"winding": {"star_delta": "star", "n_parallel": 1}, "note": MARK, "terminals": {"lead_length_mm": 100.0, "lead_awg": 22},
               "duties": [duty("rated", 3000, 10.0), duty("peak", 3000, 20.0)]}
    return die_doc, cfg_doc


def test_spec_and_test_sheet_carry_no_note_text():
    from openpyxl import load_workbook
    from motor_ai_sim.motor_tests import model_source
    from motor_ai_sim.production import motor_spec, motor_spec_xlsx, motor_test_sheet, motor_test_sheet_export as X
    die_doc, cfg_doc = _docs()
    passport = {"k_flux": 0.95, "note": MARK, "inherited_note": MARK, "source": "Stage A"}
    model = model_source.from_docs(die_doc, cfg_doc, {}, {}, end3d=passport)
    table = motor_spec.build_table(die="D", config="M1", die_doc=die_doc, cfg_doc=cfg_doc, mech_by_duty={}, build_sigs=("new",))
    sheet = dict(motor_test_sheet.build_sheet(die="D", config="M1", cfg_doc=cfg_doc, die_doc=die_doc, production={"order_quantity": 2},
                                              model=model, build_sigs=("new",), rated_rpm=3000), revision="1.0", generated_at="2026-12-15")
    for payload in (table, sheet):
        assert MARK not in json.dumps(payload, ensure_ascii=False)
    for data in (motor_spec_xlsx.build_workbook(table), X.build_workbook(sheet)):
        cells = " ".join(str(c.value) for row in load_workbook(io.BytesIO(data)).active.iter_rows() for c in row if c.value is not None)
        assert MARK not in cells
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            assert all(MARK.encode() not in z.read(n) for n in z.namelist())
    try:
        from motor_ai_sim.production.process_pdf import _register_cjk_font
        _register_cjk_font()
    except Exception:                                                                  # noqa: BLE001
        pytest.skip("no CJK font / ReportLab here")
    assert X.build_pdf(sheet)[:5] == b"%PDF-"          # rendered from the same sheet JSON checked above (the CJK font stores glyph ids, not text)
