"""The files of one stored SolidCraft model: STEP and light 3-D view.

  python -m motor_ai_sim.cad.solidcraft_build model.json out/ [--param "motor_length=20 mm"] [--cli solidcraft-cli]

Writes ``model.step``, ``view.glb`` and ``manifest.json`` (sha256 of the model and of the files, program version, counts, the values given
with ``--param``: the same model at other sizes).  The model is only read.  Nothing is written when an export fails.  The comparison with another assembly: ``production.solidcraft_compare``.

  python -m motor_ai_sim.cad.solidcraft_build model.json out/ --packed

writes ``open.sc`` instead: the same design with its finished bodies, which the editor opens without building every step again.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from motor_ai_sim.cad import solidcraft as SC
from motor_ai_sim.cad import solidcraft_view as V
from motor_ai_sim.cad import solidcraft_assembly as A

#: mesh accuracy of the view in mm: the parts, and the bodies below ``solidcraft_view.SMALL_MM3``
FINE_MM, COARSE_MM = 0.05, 0.1
SCHEMA = SC.FILES_SCHEMA


class EmptyDesignError(SC.SolidCraftError):
    """The design has no bodies of its own; pinned assembly parts remain separate."""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export(model: str, outs: List[str], extra: List[str], cli: Optional[str], script: Optional[str] = None) -> str:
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
        detail = (done.stderr or "").strip()
        if done.returncode and detail.lower() in ("nothing to export: the design has no bodies",
                                                     "error: nothing to export: the design has no bodies"):
            raise EmptyDesignError("the design has no bodies")
        raise SC.SolidCraftError("solidcraft-cli stopped with code %s: %s" % (done.returncode, (done.stderr or "").strip()[-600:]))
    return done.stderr or ""


def _omitted_bodies(stderr: str, output: str) -> tuple[str, ...]:
    """Names explicitly reported absent from this OBJ by the converter itself."""
    prefix = os.path.abspath(output) + ": warning: body "
    marker = " is NOT in this file, it could not be meshed:"
    return tuple(line[len(prefix):].split(marker, 1)[0] for line in stderr.splitlines()
                 if line.startswith(prefix) and marker in line[len(prefix):]
                 and line[len(prefix):].split(marker, 1)[0])


def build(model: str, out: str, cli: Optional[str] = None, parameters: Optional[Dict[str, str]] = None, assembly_sha256: Optional[str] = None) -> Dict[str, Any]:
    raw = Path(model).read_bytes()
    with tempfile.TemporaryDirectory(prefix="scb_") as tmp:
        f = {n: os.path.join(tmp, n) for n in ("model.step", "model.glb", "fine.obj", "coarse.obj", "view.glb")}
        source = os.path.join(tmp, "source.json" if raw.lstrip()[:1] == b"{" else "source.sc")      # the store names both forms .sc
        Path(source).write_bytes(raw)
        first, sizes = SC.sizes(source, parameters)
        script = os.path.join(tmp, "row.json") if first else None
        if script:
            Path(script).write_text(json.dumps({"commands": first}), encoding="utf-8")
        try:
            export(source, [f["model.step"], f["model.glb"]], sizes, cli, script)
        except EmptyDesignError:
            if not assembly_sha256 or not re.fullmatch(r"[0-9a-f]{64}", assembly_sha256):
                raise SC.SolidCraftError("the design has no bodies and no pinned parts") from None
            os.makedirs(out, exist_ok=True)
            man = dict(schema=SCHEMA, state="empty", assembly_sha256=assembly_sha256, model_sha256=hashlib.sha256(raw).hexdigest(),
                       program=SC.version(cli), parameters=dict(parameters or {}), files={},
                       built_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
            Path(out, "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
            return man
        flat = sizes + ["--flat-faces", "compact", "--curved-faces", "chord", "--chord"]
        fine_stderr = export(source, [f["fine.obj"]], flat + [str(FINE_MM)], cli, script)
        coarse_stderr = export(source, [f["coarse.obj"]], flat + [str(COARSE_MM)], cli, script)
        view, info = V.light_view(*(Path(f[n]).read_bytes() for n in ("model.glb", "fine.obj", "coarse.obj")),
                                  missing_fine=_omitted_bodies(fine_stderr, f["fine.obj"]),
                                  missing_coarse=_omitted_bodies(coarse_stderr, f["coarse.obj"]))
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


def _packed_mesh(data: bytes) -> Dict[str, list]:
    """An imported mesh as the program packs it: a mark, two counts, the positions as doubles, the triangles as whole numbers."""
    if data[:8] != b"SCMESH01" or len(data) < 24:
        raise ValueError("unknown form of a packed mesh")
    points, corners = struct.unpack_from("<QQ", data, 8)
    if len(data) != 24 + 8 * points + 4 * corners:
        raise ValueError("a packed mesh has the wrong length")
    return {"positions": list(struct.unpack_from("<%dd" % points, data, 24)),
            "triangles": list(struct.unpack_from("<%dI" % corners, data, 24 + 8 * points))}


def _single(color: Any) -> Any:
    """A mesh colour as the program keeps it, in single precision."""
    if isinstance(color, list) and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in color):
        return [struct.unpack("<f", struct.pack("<f", c))[0] for c in color]
    return color


def _with_single_colors(design: Dict[str, Any]) -> Dict[str, Any]:
    """The design with the colours of its imported meshes in single precision; the given design is left alone."""
    return {**design, "features": [
        {**step, "meshes": [{**m, "color": _single(m["color"])} if isinstance(m, dict) and "color" in m else m for m in step["meshes"]]}
        if isinstance(step, dict) and isinstance(step.get("meshes"), list) else step for step in design.get("features") or ()]}


def _without_empty(value: Any) -> Any:
    """The value without empty lists and objects under a name: the program writes some of them out and leaves others away."""
    if isinstance(value, dict):
        kept = {key: _without_empty(item) for key, item in value.items()}
        return {key: item for key, item in kept.items() if item != {} and item != []}
    return [_without_empty(item) for item in value] if isinstance(value, list) else value


def _formats(design: Dict[str, Any]) -> List[Tuple[str, int]]:
    """("solidcraft", 104) of "solidcraft/104", first the design, then its drawing sheets; -1 where the number is not said."""
    rows = [design, *(sheet for sheet in design.get("drawings") or () if isinstance(sheet, dict))]
    return [(name, int(number) if number.isdigit() else -1) for name, _, number in (str(row.get("format") or "").partition("/") for row in rows)]


def _without_formats(design: Dict[str, Any]) -> Dict[str, Any]:
    sheets = design.get("drawings")
    return {**design, "format": "", **({"drawings": [{**s, "format": ""} if isinstance(s, dict) else s for s in sheets]} if isinstance(sheets, list) else {})}


def _without_drawn_thread(step: Any) -> Any:
    """A thread that is only drawn on the surface: the program leaves ``modeled: false`` away when it writes the file (M1 v0013, 2 January 2027)."""
    if isinstance(step, dict) and step.get("type") == "thread" and step.get("modeled") is False:
        return {k: v for k, v in step.items() if k != "modeled"}
    return step


def _same_design(stored: Dict[str, Any], packed: str) -> bool:
    """Is the design inside the packed file the stored one?  Some things may differ: the name, which the program takes from the file,
    the place of imported solids, components, meshes and drawing sheets, which stand beside the design and not inside it, and the last
    digits of a mesh colour, which the program keeps in single precision.  So may empty lists and objects, written out or left away, and
    the list of a step's own parameters where the stored step has none, a newer number of the file format, and the marks a newer program
    puts on steps saved by an older one."""
    with zipfile.ZipFile(packed) as z:
        inside = json.loads(z.read("document.json"))
        for step in inside.get("features") or ():
            blob = step.pop("step_blob", None) if isinstance(step, dict) else None
            if blob is not None:
                step["step"] = z.read(blob).decode("utf-8")
            blob = step.pop("records_blob", None) if isinstance(step, dict) else None
            if blob is not None:
                if step.get("records") is not None:
                    return False               # components in both places
                step["records"] = json.loads(z.read(blob))
            for mesh in (step.get("meshes") or ()) if isinstance(step, dict) else ():
                blob = mesh.pop("mesh_blob", None) if isinstance(mesh, dict) else None
                if blob is not None:
                    if mesh.get("positions") or mesh.get("triangles"):
                        return False           # a mesh in both places
                    mesh.update(_packed_mesh(z.read(blob)))
        sheets = [json.loads(z.read(n)) for n in z.namelist() if n.startswith("drawings/") and n.endswith(".json")]
    if sheets:
        if inside.get("drawings"):
            return False                       # sheets in both places: a form this check does not know
        inside["drawings"] = sheets
    taken = {name for step in stored.get("features") or () if isinstance(step, dict) for name in step.get("param_names") or ()}
    for mine, theirs in zip(stored.get("features") or (), inside.get("features") or ()):
        if isinstance(mine, dict) and isinstance(theirs, dict) and "param_names" not in mine and not taken & set(theirs.get("param_names") or ()):
            theirs.pop("param_names", None)        # the program gives a step without names of its own the next free ones
    stored = {**stored, "features": [_without_drawn_thread(step) for step in stored.get("features") or ()]}
    inside["features"] = [_without_drawn_thread(step) for step in inside.get("features") or ()]
    mine, theirs = _formats(stored), _formats(inside)
    if len(mine) != len(theirs) or any(a != b if a[0] != b[0] else b[1] < a[1] for a, b in zip(mine, theirs)):
        return False                           # another kind of file, or one of an older program
    plain = lambda design: _without_empty(_with_single_colors({**_without_formats(SC.without_old_file_marks(design)), "name": ""}))
    return plain(inside) == plain(stored)


def pack(model: str, out: str, cli: Optional[str] = None) -> Dict[str, Any]:
    """``open.sc`` of a design stored as JSON: refused when a step fails or when the design inside is not the stored one."""
    raw = Path(model).read_bytes()
    try:
        stored = json.loads(raw)
    except ValueError:
        raise SC.SolidCraftError("only a design stored as JSON is packed") from None
    with tempfile.TemporaryDirectory(prefix="scb_") as tmp:
        source, target = Path(tmp, "source.json"), Path(tmp, "open.sc")
        source.write_bytes(raw)
        _pack_commands(source, target, [], cli)
        try:
            same = _same_design(stored, str(target))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            raise SC.SolidCraftError("the packed file cannot be read: %s" % e) from None
        if not same:
            raise SC.SolidCraftError("the design in the packed file is not the stored one")
        data = target.read_bytes()
        rec = dict(name=str(stored.get("name") or ""), model_sha256=hashlib.sha256(raw).hexdigest(), program=SC.version(cli), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        os.makedirs(out, exist_ok=True)
        Path(out, "open.sc").write_bytes(data)
        Path(out, "open.json").write_text(json.dumps(rec), encoding="utf-8")       # last: without it the file is not finished
    return rec


def pack_whole(model: str, out: str, models: str, root_model: str, root_version: str,
               cli: Optional[str] = None) -> Dict[str, Any]:
    """Pack the root and verified pins with ordinary titled components."""
    raw = Path(model).read_bytes()
    with tempfile.TemporaryDirectory(prefix="scb_whole_") as tmp:
        temp = Path(tmp)
        if not re.fullmatch(r"v\d{4}\.sc", root_version):
            raise SC.SolidCraftError("invalid root version")
        try:
            root_meta, pins = A.snapshot(Path(models), root_model, int(root_version[1:-3]), temp)
        except (ValueError, OSError, TypeError, json.JSONDecodeError) as error:
            raise SC.SolidCraftError("assembly snapshot failed: %s" % error) from None
        if hashlib.sha256(raw).hexdigest() != root_meta["sha256"]:
            raise SC.SolidCraftError("assembly root hash mismatch")
        source = temp / ("source.json" if raw.lstrip().startswith(b"{") else "source.sc")
        target = temp / "whole.sc"
        source.write_bytes(raw)
        _pack_commands(source, target, pins, cli)
        data = target.read_bytes()
        rec = dict(name="", packing_revision=SC.WHOLE_PACKING_REVISION, source_sha256=root_meta["sha256"],
                   assembly_sha256=root_meta["assembly_sha256"],
                   pins=[{k: x[k] for k in ("project_id", "model_id", "version", "sha256", "assembly_sha256")} for x in pins],
                   program=SC.version(cli), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        os.makedirs(out, exist_ok=True); Path(out, "whole.sc").write_bytes(data)
        Path(out, "whole.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def _pack_commands(source: Path, target: Path, pins: List[Dict[str, Any]], cli: Optional[str]) -> None:
    """Give pinned bodies clear unique names and detach their temporary links."""
    commands = []
    occupied: set[str] = set()
    if pins:
        try:
            for existing in [source, *(pin["path"] for pin in pins)]:
                pending = [SC.read_document(str(existing))]
                while pending:
                    value = pending.pop()
                    if isinstance(value, dict):
                        if isinstance(value.get("name"), str):
                            occupied.add(value["name"])
                        pending.extend(value.values())
                    elif isinstance(value, list):
                        pending.extend(value)
        except (OSError, ValueError, SC.SolidCraftError) as error:
            raise SC.SolidCraftError("cannot inspect existing component names: %s" % error) from None
    for index, pin in enumerate(pins):
        axis, angle = A.axis_angle(pin["matrix"])
        base = "%s v%d" % (str(pin.get("title") or "Model").strip()[:70], pin["version"])
        name = base
        suffix = 2
        while name in occupied:
            name = "%s #%d" % (base, suffix)
            suffix += 1
        occupied.add(name)
        params = {"path": str(pin["path"]), "name": name,
                  "structure": True, "translate": [pin["matrix"][i][3] for i in range(3)]}
        if angle:
            params.update(axis=axis, angle="%.15g deg" % (angle * 180 / 3.141592653589793))
        commands.extend(({"command": "component.insert_design", "params": params},
                         {"command": "component.activate", "params": {"component": "root"}},
                         {"command": "component.break_link", "params": {"component": name}},
                         {"command": "component.activate", "params": {"component": "root"}}))
    save = {"path": str(target), "format": "container", "compression": "compact",
            "cache": True, "overwrite": True}
    if pins:
        save["linked_bodies"] = True
    commands.append({"command": "file.save_as", "params": save})
    script = target.parent / "pack.json"
    script.write_text(json.dumps({"commands": commands}), encoding="utf-8")
    export(str(source), [], ["--quiet"], cli, str(script))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    ap.add_argument("--packed", action="store_true", help="open.sc, the design with its finished bodies, instead of STEP and view")
    ap.add_argument("--whole", action="store_true", help="pack the assembly and its pinned linked bodies")
    ap.add_argument("--models", type=Path)
    ap.add_argument("--root-model")
    ap.add_argument("--root-version")
    ap.add_argument("--cli")
    ap.add_argument("--assembly-sha256")
    a = ap.parse_args(argv)
    if not all("=" in x for x in a.param):
        ap.error("--param needs NAME=VALUE")
    if (a.packed or a.whole) and a.param:
        ap.error("packing uses the design as it is stored, without --param")
    try:
        if a.whole:
            if not a.models or not a.root_model or not a.root_version: ap.error("--whole needs --models, --root-model and --root-version")
            man = pack_whole(a.model, a.out, str(a.models), a.root_model, a.root_version, a.cli)
        else:
            man = pack(a.model, a.out, a.cli) if a.packed else build(a.model, a.out, a.cli, dict(x.split("=", 1) for x in a.param), a.assembly_sha256)
    except (SC.SolidCraftError, V.ViewError) as e:
        print("refused: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(man, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
