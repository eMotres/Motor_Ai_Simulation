"""Bearing-loss status must survive compaction and prevent filing."""

from copy import deepcopy

from motor_ai_sim import construction_privacy as privacy
from motor_ai_sim import duty_results as dr


CARD = "Test Card 742"
BAD = {"bearings_status": "card_missing", "missing_cards": [CARD]}


def test_missing_bearing_status_refuses_new_row_and_preserves_old(monkeypatch, caplog):
    old = {"results": {"Test Motor": {"Config": {"D1": {"thermal": {"old": 1}}}}}}
    snapshot = deepcopy(old)
    writes = []
    monkeypatch.setattr(dr, "read_all", lambda: old)
    monkeypatch.setattr(dr, "_write_all", lambda doc: writes.append(deepcopy(doc)) or True)
    monkeypatch.setattr(dr, "_take_refuses", lambda *args: None)
    monkeypatch.setattr(dr, "_solved_geometry_refuses", lambda *args: None)
    assert dr.record("Test Motor", "Config", "D1", "thermal", BAD) is False
    assert old == snapshot
    assert writes == []
    assert CARD not in caplog.text
    assert "bearing_card_missing" in caplog.text


def test_normal_bearing_states_keep_filing(monkeypatch):
    writes = []
    monkeypatch.setattr(dr, "read_all", lambda: {"results": {}})
    monkeypatch.setattr(dr, "_write_all", lambda doc: writes.append(deepcopy(doc)) or True)
    monkeypatch.setattr(dr, "_take_refuses", lambda *args: None)
    monkeypatch.setattr(dr, "_solved_geometry_refuses", lambda *args: None)
    for status in ("none_named", "ok"):
        assert dr.record("Test Motor", "Config", "D1", "thermal",
                         {"bearings_status": status}) is True
    assert [doc["results"]["Test Motor"]["Config"]["D1"]["thermal"]["bearings_status"]
            for doc in writes] == ["none_named", "ok"]


def test_all_thermal_compact_seams_keep_bearing_status():
    cooling = {"mech_losses": BAD}
    thermal = {"cooling": cooling}
    assert dr.compact_thermal(thermal, {}, None)["bearings_status"] == "card_missing"
    assert dr.compact_coupled({"coupling": {"thermal": thermal}})["bearings_status"] == "card_missing"
    assert dr.compact_duty_cycle({"calibration": thermal}, {}, None)["bearings_status"] == "card_missing"
    assert dr.compact_duty_cycle({}, {"cooling": thermal}, None)["bearings_status"] == "card_missing"
    assert dr.compact_em_run({"summary": BAD})["bearings_status"] == "card_missing"
    for entry in (dr.compact_thermal(thermal, {}, None), dr.compact_em_run({"summary": BAD})):
        assert entry["missing_cards"] == [CARD]
    mixed = {"bearings_status": "ok", "cooling": {"mech_losses": BAD}}
    assert dr.compact_thermal(mixed, {}, None)["bearings_status"] == "card_missing"
    benign = {"bearings_status": "ok"}
    assert dr.compact_duty_cycle(benign, {"cooling": {"mech_losses": BAD}}, None)["bearings_status"] == "card_missing"
    assert dr.compact_thermal(benign, {"cooling": {"mech_losses": BAD}}, None)["bearings_status"] == "card_missing"


def test_alt_carrier_and_graft_refuse_without_touching_record(monkeypatch):
    original = {"results": {"Test Motor": {"Config": {"D1": {
        "coupled": {"inverter": {"f_carrier_hz": 1000}, "old": 1}}}}}}
    row = deepcopy(original)
    writes = []
    monkeypatch.setattr(dr, "read_all", lambda: row)
    monkeypatch.setattr(dr, "_write_all", lambda doc: writes.append(deepcopy(doc)) or True)
    monkeypatch.setattr(dr, "_take_refuses", lambda *args: None)
    entry = {**BAD, "inverter": {"f_carrier_hz": 2000},
             "continuous_rating": {"current_A": 2}}
    assert dr.record_alt_carrier("Test Motor", "Config", "D1", "coupled", entry) is False
    assert dr._graft_limit_blocks(("Test Motor", "Config", "D1"), entry) is False
    assert row == original and writes == []


def test_private_warning_redacts_names_everywhere_but_keeps_code(monkeypatch):
    payload = {"bearings_status": "card_missing", "missing_cards": [CARD],
               "warnings": [{"code": "bearing_card_missing", "card_names": [CARD],
                             "message": f"Missing {CARD}; result not saved"}],
               "provenance": {"reason": f"Unknown bearing {CARD}"},
               "cooling": {"mech_losses": BAD}}
    private = privacy.redact(payload)
    assert CARD not in repr(private)
    assert private["warnings"][0]["code"] == "bearing_card_missing"
    assert privacy.needs_redaction(str(payload).replace("'", '"').encode())
    monkeypatch.setattr(privacy, "may_see_full_construction",
                        lambda _authorization=None, identity=None: bool((identity or {}).get("is_admin")))
    assert privacy.redact_for(payload, identity={"is_admin": False}) == private
    assert privacy.redact_for(payload, identity={"is_admin": True}) == payload
    bare_warning = {"warnings": [{"code": "bearing_card_missing",
                                  "message": f"Missing {CARD}; result not saved"}]}
    assert CARD not in repr(privacy.redact(bare_warning))
    assert privacy.needs_redaction(str(bare_warning).replace("'", '"').encode())


def test_unresolved_off_refuses_without_claiming_path_is_missing(monkeypatch):
    from motor_ai_sim import run_recording as rr
    notes = []
    monkeypatch.setattr(rr, "note_not_recorded", lambda note: notes.append(note))
    text = dr._bearing_loss_refuses({"bearings_status": "unresolved", "card_names": [CARD],
                                    "warnings": [{"bearing_node_off": True}]})
    assert text.startswith("bearing_loss_unresolved: ")
    assert "bearing path" not in text
    assert CARD not in text
    assert notes[-1]["code"] == "bearing_loss_unresolved"
    assert notes[-1]["bearing_node_off"] is True
    assert "bearing path" not in privacy.redact({"not_recorded": notes[-1]})["not_recorded"]["message"]


def test_family_post_with_missing_state_cannot_save_numbers(monkeypatch):
    from motor_ai_sim.routes import family
    monkeypatch.setattr(family, "_check_name", lambda name, *_: name)
    monkeypatch.setattr(family, "_require_die_write", lambda *_: None)
    monkeypatch.setattr(family, "_cfg_file", lambda *_: "synthetic.yaml")
    monkeypatch.setattr(family, "_load_yaml", lambda *_: {"duties": [{"name": "D1", "result": {"old": 1}}]})
    monkeypatch.setattr(family, "_check_result_destination", lambda *_: None)
    def forbidden(*_args, **_kwargs):
        raise AssertionError("the result must not reach the store")
    monkeypatch.setattr(family, "_clean_result", forbidden)
    monkeypatch.setattr(family, "_save_yaml", forbidden)
    req = family.DutyResult(die="Test Motor", config="Config", duty="D1",
                            result={"torque_Nm": 1, **BAD})
    answer = family.record_duty_result.__wrapped__(req, {})
    assert answer["recorded"] is False
    assert answer["not_recorded"]["code"] == "bearing_card_missing"
    assert CARD not in repr(answer)
    code_only = family.DutyResult(die="Test Motor", config="Config", duty="D1",
                                  result={"torque_Nm": 1,
                                          "warnings": [{"code": "bearing_loss_unresolved"}]})
    assert family.record_duty_result.__wrapped__(code_only, {})["recorded"] is False
