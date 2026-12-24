"""Data files of ``config/`` must be found in the deployed image, which keeps the repository's ``config/`` as ``config-seed/`` and has
no ``config/`` (deploy/Dockerfile.api).

The paths are module constants, so the test does not patch them: it lays the application out the way the image does (``src/`` and
``config-seed/``) and asks a fresh interpreter what it reads there."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" if (REPO / "config").is_dir() else REPO / "config-seed"

_ASK = r'''
import json, sys
from pathlib import Path
import motor_ai_sim
app = Path(sys.argv[1])
assert Path(motor_ai_sim.__file__).resolve().is_relative_to(app), motor_ai_sim.__file__
from motor_ai_sim import mailing
from motor_ai_sim.inverter.spice import models
from motor_ai_sim.passport_v1.fullcard import stage2_block
from motor_ai_sim.routes import static3d
(app / "empty").mkdir()
print("ANSWER " + json.dumps({
    "spice_dir": str(models.spice_dir()),
    "manifests": len(models.list_manifests()),
    "presets": sorted(static3d._load_presets()),
    "passport_k_T": static3d._passport()["stage_b"]["torque"]["k_T"],
    "preset_slots": static3d._preset_geometry(sorted(static3d._load_presets())[0]).get("num_slots"),
    "card_k_T": stage2_block(app / "empty", app, 24.0)["k_T"]["k_T_at_12mm"],
    "mail_dir": str(mailing.template_dir()),
    "subject": mailing.load_template("terms_notice_2026-11", "en")[0],
}))
'''


@pytest.fixture(scope="module")
def answer(tmp_path_factory):
    app = tmp_path_factory.mktemp("image") / "app"
    shutil.copytree(REPO / "src", app / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    shutil.copytree(CONFIG, app / "config-seed", ignore=shutil.ignore_patterns("dies", ".*"))
    env = {k: v for k, v in os.environ.items() if k not in ("MAIL_TEMPLATE_DIR", "AUTH_ENFORCE")}
    env.update(PYTHONPATH=str(app / "src"), PYTHONDONTWRITEBYTECODE="1", MOTOR_AI_SIM_CONFIG=str(app / "config-seed" / "motor_config.yaml"))
    run = subprocess.run([sys.executable, "-c", _ASK, str(app)], cwd=app, env=env, capture_output=True, text=True, timeout=600)
    line = next((x for x in run.stdout.splitlines() if x.startswith("ANSWER ")), None)
    assert line, run.stdout[-2000:] + run.stderr[-4000:]
    return app, json.loads(line[7:])


def test_the_image_has_no_config_folder(answer):
    app, _ = answer
    assert not (app / "config").exists()


def test_the_vendor_model_manifests_are_read(answer):
    app, got = answer
    assert got["spice_dir"] == str(app / "config-seed" / "devices" / "spice")
    assert got["manifests"] == len(list((CONFIG / "devices" / "spice").glob("*/manifest.yaml"))) > 0


def test_the_3d_page_reads_its_presets_and_its_passport(answer):
    _, got = answer
    presets = json.loads((CONFIG / "motor_presets.json").read_text(encoding="utf-8"))
    passport = json.loads((CONFIG / "end_effect_3d.json").read_text(encoding="utf-8"))
    assert got["presets"] == sorted(presets) and got["preset_slots"]
    assert got["passport_k_T"] == passport["stage_b"]["torque"]["k_T"]


def test_the_full_passport_writer_reads_the_measured_torque_factor(answer):
    _, got = answer
    assert got["card_k_T"] == got["passport_k_T"]


def test_the_mail_templates_are_read(answer):
    app, got = answer
    assert got["mail_dir"] == str(app / "config-seed" / "mail") and got["subject"]


def test_a_checkout_reads_its_own_config():
    from motor_ai_sim import mailing
    from motor_ai_sim.inverter.spice import models
    from motor_ai_sim.routes import static3d
    if not (REPO / "config").is_dir():
        pytest.skip("not a checkout")
    assert models.spice_dir() == REPO / "config" / "devices" / "spice"
    assert static3d._PRESETS_PATH == REPO / "config" / "motor_presets.json"
    assert static3d._PASSPORT_PATH == REPO / "config" / "end_effect_3d.json"
    if not os.environ.get("MAIL_TEMPLATE_DIR"):
        assert mailing.template_dir() == REPO / "config" / "mail"


#: Modules that spell ``<repository>/config`` themselves, looked at on 2026-12-24: each has a second source the server uses (the shared
#: folder, the workspace, the seed) or runs in a checkout only.  A module that only READS a file shipped with the application uses
#: ``propeller.seeded_config_path`` instead of joining this list.
_LOOKED_AT = {
    "audit.py", "cooling_options.py", "duty_fields.py", "duty_results.py", "gears/materials.py",
    "inverter/controller_catalog.py", "inverter/devices.py", "modules/component_library.py", "modules/motor_mass.py", "nda.py",
    "part_materials.py", "passport_store.py", "propeller.py", "propeller_s1.py", "reference_basis.py", "routes/saved_sims.py",
    "routes/static3d.py", "routes/sweep_config.py",
}
_HARD = re.compile(r'''(parents\[\d\]|\b_?(REPO|ROOT|PROJECT|repo|root)\w*(\(\))?)\s*/\s*["']config["']''')


def test_no_new_module_spells_the_repository_config_folder():
    src = REPO / "src" / "motor_ai_sim"
    found = {p.relative_to(src).as_posix() for p in src.rglob("*.py")
             if any(_HARD.search(line.split("#", 1)[0]) for line in p.read_text(encoding="utf-8").splitlines())}
    assert found <= _LOOKED_AT, "read a shipped file through propeller.seeded_config_path: %s" % sorted(found - _LOOKED_AT)
