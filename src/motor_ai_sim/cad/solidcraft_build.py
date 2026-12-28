"""The files of one stored SolidCraft model: STEP, light 3-D view and, against the present assembly, what differs.

  python -m motor_ai_sim.cad.solidcraft_build model.json out/ [--against present.step] [--cli solidcraft-cli]

Writes ``model.step``, ``view.glb``, ``manifest.json`` (sha256 of the model and of the files, program version, counts) and with
``--against`` ``compare.json``.  The model is only read.  Nothing is written when an export fails.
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
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from motor_ai_sim.cad import solidcraft as SC
from motor_ai_sim.cad import solidcraft_view as V

#: mesh accuracy of the view in mm: the parts, and the bodies below ``solidcraft_view.SMALL_MM3``
FINE_MM, COARSE_MM = 0.05, 0.1
SCHEMA = "motres-solidcraft-files/1"


def export(model: str, outs: List[str], extra: List[str], cli: Optional[str]) -> None:
    argv = SC.command_line(cli) + ["run", "--in", os.path.abspath(model)]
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


def differences(present: List[dict], new: List[dict]) -> Dict[str, Any]:
    """Counts of ``production.model_compare`` and the bodies that differ, grouped by name and volume."""
    from motor_ai_sim.production import model_compare as MC

    r = MC.compare(present, new)

    def groups(rows: List[dict]) -> List[dict]:
        c = Counter((x["label"].split(":")[0] or (x["path"] or [""])[-1].split(":")[0], round(x["volume"], 1)) for x in rows)
        return [dict(name=n, volume_mm3=v, count=k) for (n, v), k in sorted(c.items(), key=lambda t: -t[0][1])]

    total = lambda rows: round(sum(x["volume"] for x in rows), 2)      # noqa: E731
    return dict(present=dict(bodies=len(present), volume_mm3=total(present)), new=dict(bodies=len(new), volume_mm3=total(new)),
                equal=len(r["unchanged"]), changed=groups(r["changed"]), only_new=groups(r["added"]), only_present=groups(r["removed"]))


def build(model: str, out: str, against: Optional[str] = None, cli: Optional[str] = None) -> Dict[str, Any]:
    raw = Path(model).read_bytes()
    with tempfile.TemporaryDirectory(prefix="scb_") as tmp:
        f = {n: os.path.join(tmp, n) for n in ("model.step", "model.glb", "fine.obj", "coarse.obj", "view.glb", "compare.json")}
        source = os.path.join(tmp, "source.json" if raw.lstrip()[:1] == b"{" else "source.sc")      # the store names both forms .sc
        Path(source).write_bytes(raw)
        export(source, [f["model.step"], f["model.glb"]], [], cli)
        flat = ["--flat-faces", "compact", "--curved-faces", "chord", "--chord"]
        export(source, [f["fine.obj"]], flat + [str(FINE_MM)], cli)
        export(source, [f["coarse.obj"]], flat + [str(COARSE_MM)], cli)
        view, info = V.light_view(*(Path(f[n]).read_bytes() for n in ("model.glb", "fine.obj", "coarse.obj")))
        Path(f["view.glb"]).write_bytes(view)
        names = ["model.step", "view.glb"]
        if against:
            from motor_ai_sim.production import model_compare as MC, step_glb
            rows = [MC.solid_rows(p, step_glb.names_colours(p)) for p in (against, f["model.step"])]
            if len(rows[1]) != info["bodies"]:
                raise V.ViewError("the STEP has %d bodies, the view %d" % (len(rows[1]), info["bodies"]))
            Path(f["compare.json"]).write_text(json.dumps(differences(*rows), indent=1, ensure_ascii=False), encoding="utf-8")
            names.append("compare.json")
        man = dict(schema=SCHEMA, model_sha256=hashlib.sha256(raw).hexdigest(), program=SC.version(cli), **info,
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
    ap.add_argument("--against")
    ap.add_argument("--cli")
    a = ap.parse_args(argv)
    try:
        man = build(a.model, a.out, a.against, a.cli)
    except (SC.SolidCraftError, V.ViewError) as e:
        print("refused: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(man, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
