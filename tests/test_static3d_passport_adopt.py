"""POST /api/static3d/passport/adopt: a standalone Stage A result becomes the machine's end-effect passport (synthetic)."""
import json

import pytest

from motor_ai_sim.routes import static3d as S


def _sa(**over):
    sa = {"geometry_fingerprint": "abc123def456", "generated_utc": "2026-10-26T11:47:46Z", "k_flux": 0.9534,
          "k_flux_self": 0.9635,
          "machine": {"num_slots": 24, "num_poles": 20, "stator_od_mm": 200.0, "stack_mm": 50.0,
                      "materials": {"stator_core": "SteelX"}},
          "model": {"h_gap_mm": 0.2, "mesh_rule": "physical"},
          "l_stack_curve": [{"stack_mm": 50.0, "k_flux": 0.95341}, {"stack_mm": 40.0, "k_flux": 0.95007}]}
    sa.update(over)
    return sa


def test_entry_has_the_lookup_shape():
    fp, e = S.adopt_entry(_sa(), "bench motor")
    assert fp == "abc123def456"
    assert e["machine"] == "24s/20p OD 200"            # what _end3d_lookup matches an inherited passport by
    assert e["k_flux"] == pytest.approx(0.9534)
    assert e["k_flux_vs_L"] == {"50.0": 0.95341, "40.0": 0.95007}
    assert e["note"] == "bench motor" and e["adopted_utc"]


@pytest.mark.parametrize("bad, why", [
    ({"geometry_fingerprint": ""}, "geometry_fingerprint"),
    ({"k_flux": None}, "k_flux"),
    ({"k_flux": 1.2}, "outside"),
    ({"machine": {"num_slots": 24}}, "num_poles"),
])
def test_refuses_an_incomplete_result(bad, why):
    with pytest.raises(ValueError, match=why):
        S.adopt_entry(_sa(**bad))


def test_route_writes_the_shared_store(tmp_path, monkeypatch):
    from motor_ai_sim import end3d_store
    monkeypatch.setattr(end3d_store, "shared_path", lambda: tmp_path / "end_effect_passports.json")
    (tmp_path / "end_effect_passports.json").write_text(json.dumps({"other": {"k_flux": 0.95}}), encoding="utf-8")
    out = S.adopt_passport(S.AdoptPassport(stage_a=_sa()), _admin={"email": "a@b"})
    assert out["ok"] and not out["replaced"]
    store = json.loads((tmp_path / "end_effect_passports.json").read_text(encoding="utf-8"))
    assert set(store) == {"other", "abc123def456"} and store["abc123def456"]["machine"] == "24s/20p OD 200"
    assert S.adopt_passport(S.AdoptPassport(stage_a=_sa(k_flux=0.96)), _admin={})["replaced"] is True


@pytest.mark.parametrize("broken", ['{"other": {"k_flux": 0.95}, "cut', "[1, 2]"])
def test_a_store_that_cannot_be_read_is_refused_and_left_as_it_is(tmp_path, monkeypatch, broken):
    """Read as empty and written back, the shared store held the one new factor and every other machine had lost its own."""
    from motor_ai_sim import end3d_store
    path = tmp_path / "end_effect_passports.json"
    path.write_text(broken, encoding="utf-8")
    monkeypatch.setattr(end3d_store, "shared_path", lambda: path)
    with pytest.raises(end3d_store.StoreUnreadable, match="nothing was written"):
        end3d_store.put_shared("new", {"k_flux": 0.96})
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        S.adopt_passport(S.AdoptPassport(stage_a=_sa()), _admin={})
    assert e.value.status_code == 500 and "nothing was written" in e.value.detail
    assert path.read_text(encoding="utf-8") == broken


def test_two_machines_filed_at_once_are_both_kept(tmp_path, monkeypatch):
    import threading

    from motor_ai_sim import end3d_store, json_store
    path = tmp_path / "end_effect_passports.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(end3d_store, "shared_path", lambda: path)
    with json_store.lock_for(path):                     # the other writer has read the store and is about to write it back
        t = threading.Thread(target=end3d_store.put_shared, args=("mine", {"k_flux": 0.96}))
        t.start()
        t.join(0.5)
        path.write_text(json.dumps({"other": {"k_flux": 0.95}}), encoding="utf-8")
    t.join(20)
    assert set(json.loads(path.read_text(encoding="utf-8"))) == {"other", "mine"}


def test_route_answers_422_on_a_bad_result():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        S.adopt_passport(S.AdoptPassport(stage_a={"k_flux": 0.9}), _admin={})
    assert e.value.status_code == 422


def test_every_account_reads_the_shared_passport_and_its_own_wins(tmp_path, monkeypatch):
    """Owner 2026-10-27: a 3-D factor is the machine's - an account that did not compute it still sees it."""
    from motor_ai_sim import end3d_store
    shared, ws = tmp_path / "shared.json", tmp_path / "ws.json"
    shared.write_text(json.dumps({"fp1": {"k_flux": 0.95}, "fp2": {"k_flux": 0.96}}), encoding="utf-8")
    ws.write_text(json.dumps({"fp2": {"k_flux": 0.97}}), encoding="utf-8")
    monkeypatch.setattr(end3d_store, "shared_path", lambda: shared)
    monkeypatch.setattr(end3d_store, "workspace_path", lambda: ws)
    got = end3d_store.load()
    assert got["fp1"]["k_flux"] == 0.95 and got["fp2"]["k_flux"] == 0.97
    monkeypatch.setattr(end3d_store, "workspace_path", lambda: tmp_path / "missing.json")
    assert end3d_store.load()["fp2"]["k_flux"] == 0.96


def test_a_result_from_before_the_marker_stays_without_it():
    """A Stage A result written before the per-length fix has no k_flux_vs_L_method: the entry does not invent one
    (its rows used the reference length's ratio), and a marked result passes the marker through."""
    _fp, e = S.adopt_entry(_sa())
    assert "k_flux_vs_L_method" not in e
    _fp, e2 = S.adopt_entry(_sa(k_flux_vs_L_method="own_mid_ratio"))
    assert e2["k_flux_vs_L_method"] == "own_mid_ratio"
    assert {k: v for k, v in e2.items() if k not in ("k_flux_vs_L_method", "adopted_utc")} == \
        {k: v for k, v in e.items() if k != "adopted_utc"}
