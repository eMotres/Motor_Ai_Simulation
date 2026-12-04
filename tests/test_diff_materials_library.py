"""scripts/diff_materials_library.py is READ-ONLY and reports only-in-repo / only-in-shared / differing cards and, for the former per-temperature magnet cards, the derived-vs-live
differences in percent.  Small hand-made libraries; a real one is compared with itself."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("diff_materials_library", ROOT / "scripts" / "diff_materials_library.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


def test_cards_only_on_one_side_and_the_differing_ones_are_named_with_their_fields():
    repo = {"a": {"Br": 1.0, "description": "x"}, "b": {"Br": 2.0}, "same": {"k": [1, 2.0]}}
    shared = {"a": {"Br": 1.1, "description": "y"}, "c": {"Br": 3.0}, "same": {"k": [1, 2]}, "docs": {}}
    repo["docs"] = {"description": "one"}
    shared["docs"] = {"description": "two"}
    out = D.compare_cards(repo, shared)
    assert out["only_repo"] == ["b"] and out["only_shared"] == ["c"]
    assert out["differ"] == {"a": {"physical": ["Br"], "documentation": ["description"]}, "docs": {"physical": [], "documentation": ["description"]}}   # 2.0 == 2: no difference


def test_a_library_compared_with_itself_has_no_difference_and_the_script_writes_nothing(tmp_path, capsys):
    lib = ROOT / "config" / "materials_library.yaml"
    before = lib.read_bytes()
    r = D.report(lib, lib)
    assert all(not c["only_repo"] and not c["only_shared"] and not c["differ"] for c in r["categories"].values())
    for f in r["former_magnet_cards"]:
        assert f["in_shared"] is False                                # the repo holds no former per-temperature card
    assert lib.read_bytes() == before


def test_the_former_cards_of_a_shared_file_are_compared_with_the_derived_20c_card(tmp_path, capsys):
    from motor_ai_sim import materials as M
    repo = D.load(ROOT / "config" / "materials_library.yaml")
    derived = M.get_material("magnet", "N52UH").at_temperature(150.0)
    former = {"Br": float(derived.Br) * 1.01, "Hc": derived.Hc, "mu_rec": 1.05, "temperature_c": 150.0, "bh_curve": [list(p) for p in derived.bh_curve], "max_working_temp_c": 180.0}
    shared = {c: dict(v) for c, v in repo.items()}
    shared["magnet"]["N52UH_150C"] = former
    rows = {f["former_card"]: f for f in D.former_magnet_cards(repo["magnet"], shared["magnet"])}
    row = rows["N52UH_150C"]
    assert row["in_shared"] and row["grade_in_repo"]
    assert abs(row["Br"]["diff_pct"] - (-0.99)) < 0.02                     # the repo's derived Br is 0.99 % below the live card (which was made 1 % high)
    assert abs(row["HcJ_knee_kA_m"]["diff_pct"]) < 1e-6                    # same curve: same knee
    assert not rows["N52UH_100C"]["in_shared"]
    shared_path = tmp_path / "shared.yaml"
    shared_path.write_text(yaml.safe_dump(shared), encoding="utf-8")
    assert D.main(["--shared", str(shared_path)]) == 0
    text = capsys.readouterr().out
    assert "N52UH_150C" in text and "-> N52UH @ 150 C" in text and "Br -0.990 %" in text and "only in shared: N52UH_150C" in text
    assert D.main(["--shared", str(shared_path), "--json"]) == 0 and "former_magnet_cards" in json.loads(capsys.readouterr().out)
    assert D.main(["--shared", str(tmp_path / "missing.yaml")]) == 0 and "no shared library" in capsys.readouterr().out


def test_an_extra_former_card_can_be_asked_for_before_it_is_in_the_map(tmp_path, capsys):
    from motor_ai_sim import materials as M
    repo = D.load(ROOT / "config" / "materials_library.yaml")
    derived = M.get_material("magnet", "F52SH").at_temperature(150.0)
    shared = {c: dict(v) for c, v in repo.items()}
    shared["magnet"]["ZZ_TEST_150C"] = {"Br": float(derived.Br), "Hc": derived.Hc, "mu_rec": 1.05, "temperature_c": 150.0, "bh_curve": [list(p) for p in derived.bh_curve]}
    path = tmp_path / "shared.yaml"
    path.write_text(yaml.safe_dump(shared), encoding="utf-8")
    assert D.main(["--shared", str(path), "--former", "ZZ_TEST_150C=F52SH@150"]) == 0
    text = capsys.readouterr().out
    assert "ZZ_TEST_150C" in text and "-> F52SH @ 150 C" in text and "Br +0.000 %" in text
