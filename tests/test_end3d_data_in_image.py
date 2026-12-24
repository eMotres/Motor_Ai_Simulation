"""The 3-D factor records must be found in the deployed image, which keeps the repository's ``config/`` as ``config-seed/``."""
import json
import shutil
from pathlib import Path

import pytest

from motor_ai_sim import end3d_factors as E

REPO = Path(__file__).resolve().parents[1]
FILES = ("end3d_linkage.json", "end_effect_3d.json", "stage_d_kt.json")


@pytest.fixture
def image(tmp_path, monkeypatch):
    """The layout of the image: ``config-seed/`` and no ``config/``."""
    seed = tmp_path / "config-seed"
    seed.mkdir()
    src = REPO / "config" if (REPO / "config").is_dir() else REPO / "config-seed"
    for n in FILES:
        shutil.copy(src / n, seed / n)
    real = E._data_file
    monkeypatch.setattr(E, "_data_file", lambda name, base=None: real(name, base=tmp_path))
    return tmp_path


@pytest.mark.parametrize("name", FILES)
def test_the_image_has_the_file_and_it_is_found(image, name):
    assert E._data_file(name) == image / "config-seed" / name
    assert E._data_file(name).is_file()


def test_every_linkage_record_is_read_in_the_image(image):
    want = json.loads((image / "config-seed" / "end3d_linkage.json").read_text(encoding="utf-8"))["records"]
    assert len(E._linkage_records()) == len(want) > 0


def test_the_linked_factor_of_the_80_mm_sheet_in_the_image(image):
    geo = {"num_slots": 24, "num_poles": 28, "stator_diameter": 80.0, "motor_length": 12.0}
    got = E.linkage_end_length(geo)
    assert got is not None
    assert 1.0 - got["end_length_mm"] / 12.0 == pytest.approx(0.9843, abs=2e-4)


def test_the_measured_torque_factors_are_read_in_the_image(image):
    assert {round(r["k_T"], 3) for r in E._records()} >= {0.979, 0.992}


def test_a_checkout_wins_over_the_seed(tmp_path):
    for d in ("config", "config-seed"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "end3d_linkage.json").write_text("{}", encoding="utf-8")
    assert E._data_file("end3d_linkage.json", base=tmp_path) == tmp_path / "config" / "end3d_linkage.json"
