"""scripts/add_library_cards.py: shows the release's libraries against the live ones and writes only NEW cards, only with the code of its own dry run."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("add_library_cards", ROOT / "scripts" / "add_library_cards.py")
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)

RELEASE_M = """steel:
  old_steel:
    density: 7650
  # -- a new steel
  new_steel:
    # measured
    density: 7700      # kg/m3
    bh_curve:
      - [0, 0.0]

      - [100, 1.0]

  # ---- next group ----
  last_steel:
    density: 7800
magnet:
  N52UH:
    Br: 1.4
  new_magnet:
    Br: 0.4
conductor: {}
insulator: {}
coolant:
  water:
    density: 1000
"""
LIVE_M = """# live file, edited by hand
steel:
  old_steel:
    density: 7600   # another value on purpose

# ==== magnets ====
magnet:
  N52UH_150C:
    Br: 1.2
conductor: {}
insulator: {}
coolant:
  water:
    density: 1000"""
RELEASE_B = """catalog_units:
  d: mm
catalog_sources:
  s1: {doc: one}
  s2: {doc: two}
lubricants:
  MT47: {nu40: 70}
bearings:
  6209-2Z:
    d: 45
    catalog:
      sources: [s2]
      prov:
        d: {type: datasheet, src: s2}
"""
LIVE_B = """catalog_units:
  d: mm
catalog_sources:
  s1: {doc: one}
lubricants:
  MT47: {nu40: 70}
bearings:
  live_only:
    d: 1
"""


@pytest.fixture()
def dirs(tmp_path):
    rel, live = tmp_path / "config", tmp_path / "shared"
    rel.mkdir(), live.mkdir()
    for d, m, b in ((rel, RELEASE_M, RELEASE_B), (live, LIVE_M, LIVE_B)):
        (d / "materials_library.yaml").write_bytes(m.encode())
        (d / "bearings_library.yaml").write_bytes(b.encode())
    return rel, live


def run(dirs, capsys, *args):
    rc = A.main(["--release", str(dirs[0]), "--shared", str(dirs[1]), *args])
    c = capsys.readouterr()
    return rc, c.out + c.err


def files(d):
    return {p.name: p.read_bytes() for p in d.iterdir()}


def add(dirs, capsys, *cards):
    args = [x for c in cards for x in ("--add", c)]
    rc, out = run(dirs, capsys, *args)
    assert rc == 0, out
    return run(dirs, capsys, *args, "--confirm", out.split()[-1])


def test_without_a_card_it_only_shows(dirs, capsys):
    before = files(dirs[1])
    rc, out = run(dirs, capsys)
    assert rc == 0 and files(dirs[1]) == before
    assert "new, can be added: last_steel, new_steel" in out
    assert "new, waits for the owner (#1075): N52UH" in out
    assert "differ, never written: old_steel (density)" in out
    assert "only live: live_only" in out


def test_naming_a_card_writes_nothing_until_the_code_is_given(dirs, capsys):
    before = files(dirs[1])
    rc, out = run(dirs, capsys, "--add", "steel:new_steel")
    assert rc == 0 and "nothing written" in out and files(dirs[1]) == before
    rc, out = run(dirs, capsys, "--add", "steel:new_steel", "--confirm", "000000000000")
    assert rc == 2 and files(dirs[1]) == before


def test_the_card_arrives_with_its_comments_and_every_old_line_stays(dirs, capsys):
    before = files(dirs[1])
    rc, out = add(dirs, capsys, "steel:new_steel", "magnet:new_magnet")
    assert rc == 0, out
    text = (dirs[1] / "materials_library.yaml").read_text()
    block = "\n  # -- a new steel\n  new_steel:\n    # measured\n    density: 7700      # kg/m3\n    bh_curve:\n      - [0, 0.0]\n\n      - [100, 1.0]\n"
    assert block in text and "next group" not in text
    assert text.replace(block, "").replace("\n  new_magnet:\n    Br: 0.4\n", "") == LIVE_M + "\n"
    new, old, rel = yaml.safe_load(text), yaml.safe_load(LIVE_M), yaml.safe_load(RELEASE_M)
    old["steel"]["new_steel"], old["magnet"]["new_magnet"] = rel["steel"]["new_steel"], rel["magnet"]["new_magnet"]
    assert new == old
    backups = list(dirs[1].glob("materials_library.yaml.bak-*"))
    assert [b.read_bytes() for b in backups] == [before["materials_library.yaml"]]
    assert (dirs[1] / "bearings_library.yaml").read_bytes() == before["bearings_library.yaml"] and len(files(dirs[1])) == 3


@pytest.mark.parametrize("card, why", [
    ("steel:old_steel", "already in the live file"),
    ("magnet:N52UH", "waits for the owner"),
    ("steel:nobody", "the release has no card"),
    ("catalog_units:d", "no library has the section"),
    ("bearings:6209-2Z", "--add catalog_sources:s2"),
])
def test_what_is_not_a_plain_new_card_is_refused(dirs, capsys, card, why):
    before = files(dirs[1])
    rc, out = run(dirs, capsys, "--add", card)
    assert rc == 2 and why in out and files(dirs[1]) == before


def test_a_refused_card_stops_the_others_too(dirs, capsys):
    before = files(dirs[1])
    rc, _ = run(dirs, capsys, "--add", "steel:new_steel", "--add", "steel:old_steel")
    assert rc == 2 and files(dirs[1]) == before


def test_a_bearing_comes_with_the_source_it_names(dirs, capsys):
    rc, out = add(dirs, capsys, "bearings:6209-2Z", "catalog_sources:s2")
    assert rc == 0, out
    new = yaml.safe_load((dirs[1] / "bearings_library.yaml").read_text())
    assert sorted(new["bearings"]) == ["6209-2Z", "live_only"] and sorted(new["catalog_sources"]) == ["s1", "s2"]


def test_the_code_is_void_when_the_live_file_changed_meanwhile(dirs, capsys):
    _, out = run(dirs, capsys, "--add", "steel:new_steel")
    live = dirs[1] / "materials_library.yaml"
    live.write_text(LIVE_M.replace("7600", "7601"))
    rc, out = run(dirs, capsys, "--add", "steel:new_steel", "--confirm", out.split()[-1])
    assert rc == 2 and "7601" in live.read_text() and "new_steel" not in live.read_text()


def test_windows_line_ends_of_the_live_file_stay(dirs, capsys):
    live = dirs[1] / "materials_library.yaml"
    live.write_bytes(LIVE_M.replace("\n", "\r\n").encode())
    rc, out = add(dirs, capsys, "steel:new_steel")
    data = live.read_bytes()
    assert rc == 0 and data.count(b"\n") == data.count(b"\r\n")


def test_every_card_of_the_real_libraries_can_be_cut_out_as_text(dirs):
    for lib, sections in A.LIBRARIES.items():
        text = (ROOT / "config" / lib).read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        for section in sections:
            for name, card in (data.get(section) or {}).items():
                assert yaml.safe_load(A.card_text(text, section, str(name))) == {name: card}, name


def test_the_deployed_image_keeps_its_libraries_in_config_seed(tmp_path):
    (tmp_path / "config-seed").mkdir()
    (tmp_path / "config-seed" / "materials_library.yaml").write_text(RELEASE_M)
    assert A.release_dir(tmp_path) == tmp_path / "config-seed"
