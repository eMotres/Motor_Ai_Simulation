"""The files of one stored SolidCraft model: STEP and light 3-D view.

  python -m motor_ai_sim.cad.solidcraft_build model.json out/ [--param "motor_length=20 mm"] [--cli solidcraft-cli]

Writes ``model.step``, ``view.glb`` and ``manifest.json`` (sha256 of the model and of the files, program version, counts, the values given
with ``--param``: the same model at other sizes).  The model is only read.  Nothing is written when an export fails.  The comparison with another assembly: ``production.solidcraft_compare``.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from motor_ai_sim.cad import solidcraft as SC
from motor_ai_sim.cad import solidcraft_view as V

#: mesh accuracy of the view in mm: the parts, and the bodies below ``solidcraft_view.SMALL_MM3``
FINE_MM, COARSE_MM = 0.05, 0.1
SCHEMA = "motres-solidcraft-files/1"


def export(model: str, outs: List[str], extra: List[str], cli: Optional[str], script: Optional[str] = None) -> None:
    argv = SC.command_line(cli) + ["run"] + ([script] if script else []) + ["--in", os.path.abspath(model)]
    for o in outs:
        argv += ["--out", o]
    try:
        done = subprocess.run(argv + extra, capture_output=True, text=True, timeout=SC.DEFAULT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise SC.SolidCraftError("solidcraft-cli did not finish in %g s" % SC.DEFAULT_TIMEOUT_S) from None
    except OSError as e:
        raise SC.SolidCraftError("solidcraft-cli could not be started: %s" % e) from None
    if done.returncode or not all(os.path.isfile(o) for o in outs):
        raise SC.SolidCraftError("solidcraft-cli stopped with code %s: %s" % (done.returncode, (done.stderr or "").strip()[-600:]))


def build(model: str, out: str, cli: Optional[str] = None, parameters: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    raw = Path(model).read_bytes()
    with tempfile.TemporaryDirectory(prefix="scb_") as tmp:
        f = {n: os.path.join(tmp, n) for n in ("model.step", "model.glb", "fine.obj", "coarse.obj", "view.glb")}
        source = os.path.join(tmp, "source.json" if raw.lstrip()[:1] == b"{" else "source.sc")      # the store names both forms .sc
        Path(source).write_bytes(raw)
        first, sizes = SC.sizes(source, parameters)
        script = os.path.join(tmp, "row.json") if first else None
        if script:
            Path(script).write_text(json.dumps({"commands": first}), encoding="utf-8")
        export(source, [f["model.step"], f["model.glb"]], sizes, cli, script)
        flat = sizes + ["--flat-faces", "compact", "--curved-faces", "chord", "--chord"]
        export(source, [f["fine.obj"]], flat + [str(FINE_MM)], cli, script)
        export(source, [f["coarse.obj"]], flat + [str(COARSE_MM)], cli, script)
        view, info = V.light_view(*(Path(f[n]).read_bytes() for n in ("model.glb", "fine.obj", "coarse.obj")))
        Path(f["view.glb"]).write_bytes(view)
        names = ["model.step", "view.glb"]
        man = dict(schema=SCHEMA, model_sha256=hashlib.sha256(raw).hexdigest(), program=SC.version(cli), parameters=dict(parameters or {}), **info,
                   built_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                   files={n: dict(bytes=os.path.getsize(f[n]), sha256=hashlib.sha256(Path(f[n]).read_bytes()).hexdigest()) for n in names})
        os.makedirs(out, exist_ok=True)
        for n in names:
            shutil.copyfile(f[n], os.path.join(out, n))
        Path(out, "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")      # last: a folder without it is not finished
    return man


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    ap.add_argument("--cli")
    a = ap.parse_args(argv)
    if not all("=" in x for x in a.param):
        ap.error("--param needs NAME=VALUE")
    try:
        man = build(a.model, a.out, a.cli, dict(x.split("=", 1) for x in a.param))
    except (SC.SolidCraftError, V.ViewError) as e:
        print("refused: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(man, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
