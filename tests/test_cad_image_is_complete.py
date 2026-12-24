"""The CAD image carries every module the CAD package imports.

``deploy/Dockerfile.cad`` copies single files, not the application.  From 2026-11-22 the parts list writer imported a helper that is
not among them: in the image every build ended with "BOM skipped: ModuleNotFoundError", and a new model without a parts list also
takes the full mass of the motor away (``modules/motor_mass`` reads it from ``*_BOM.csv``).  Found 2026-12-24.
"""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "deploy" / "Dockerfile.cad"


def _copied():
    """[(source, destination)] of the plain COPY lines (the private reference folder and other build stages are not ours)."""
    out = []
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("COPY ") and "--from=" not in line:
            *src, dst = line.split()[1:]
            out += [(s, dst) for s in src]
    return out


def _image(tmp_path) -> Path:
    app = tmp_path / "app"
    skip = shutil.ignore_patterns("__pycache__", "reference", "*.step", "*.stp", "*.FCStd")
    for src, dst in _copied():
        s, d = ROOT / src, app / dst
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=True, ignore=skip)
        else:
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d / s.name)
    return app


def test_every_import_of_the_cad_package_is_in_the_image(tmp_path):
    app = _image(tmp_path)
    missing = set()
    for py in list((app / "src/motor_ai_sim/cad").rglob("*.py")) + list((app / "cad").rglob("*.py")):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            names = [node.module] if isinstance(node, ast.ImportFrom) and not node.level else \
                    [a.name for a in node.names] if isinstance(node, ast.Import) else []
            for n in names:
                if n and n.startswith("motor_ai_sim."):
                    p = app / "src" / Path(*n.split("."))
                    if not (p.is_dir() or p.with_suffix(".py").is_file()):
                        missing.add("%s needs %s" % (py.relative_to(app).as_posix(), n))
    assert not missing, sorted(missing)


def test_the_build_context_lets_the_copied_files_through():
    allowed = {l[1:].strip().rstrip("/") for l in DOCKERFILE.with_name("Dockerfile.cad.dockerignore").read_text(encoding="utf-8").splitlines()
               if l.startswith("!")}
    for src, _dst in _copied():
        assert any(src.rstrip("/") == a or src.startswith(a + "/") for a in allowed), src


def test_the_image_writes_a_parts_list(tmp_path):
    app = _image(tmp_path)
    head = re.split(r"^from motor_ai_sim\.cad\.build", (app / "cad/run_build.py").read_text(encoding="utf-8"), flags=re.M)[0]
    script = app / "cad" / "write_one.py"
    script.write_text(head + '''
from motor_ai_sim.cad import bom, bom_store, build, store
b = dict(totals=dict(motor_mass_g=12.5), comparison=dict(sim_source="x", sim_total_g=1, rows=[], extra_parts_g=0),
         lines=[dict(key="a", item=1, part="=part", type="purchased", qty=2, unit="pcs", in_total=True, total_mass_g=12.5, to_be_specified=False)])
bom.write_csv(b, "parts.csv")
store.fusion_csv([("motor_length", "motor_length", 12.0, "mm", "length")], "fusion.csv")
print("ok")
''', encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr[-800:]
    text = (tmp_path / "parts.csv").read_text(encoding="utf-8-sig")
    assert "'=part" in text and "12.5" in text                       # user text stays text, the mass is there
