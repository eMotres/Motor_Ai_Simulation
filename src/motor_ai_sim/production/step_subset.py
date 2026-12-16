"""A STEP of some bodies of a model (owner 2026-11-30: "download only the visible parts" of the production 3-D tab).

The viewer's GLB of an imported STEP names its bodies ``Part_<n>`` - the n-th solid in the order ``step_glb`` reads the file (``Part`` for a
file with one solid).  This module reads the SAME file in the SAME order and writes the chosen solids as a new STEP, so the body count of the
result is exactly the number of ids asked for.  A coloured file (converter ``v2`` or later) keeps each body's component name and face
colours; a plain file (``v1``) is written as a compound of solids.  The chosen bodies stay under their original assemblies (names kept, an assembly with none of them is dropped); their
placement is baked into the bodies, so every body sits where it was.

It runs in a CHILD process at low priority, one at a time and with a time limit, like ``step_glb`` (OpenCASCADE can use a lot of memory
or crash on a damaged file and must never take the API down).  The ids come from the caller, so the parent checks them against the model
first (``routes/model3d.py``); the child gets only integers in a JSON file, never a path from the client.

  python -m motor_ai_sim.production.step_subset in.step out.step spec.json     spec = {"converter": "v3", "indices": [1, 5, 9]}
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from motor_ai_sim.production import step_glb

log = logging.getLogger(__name__)

TIMEOUT_S = 180
#: most ids one request may name (the viewer itself refuses more parts than this)
MAX_IDS = step_glb.MAX_PARTS
_NODE = re.compile(r"^Part(?:_(\d+))?$")


class SubsetError(Exception):
    """The subset could not be built (``detail`` is safe to show to the caller)."""

    def __init__(self, detail: str, status: int = 422):
        super().__init__(detail)
        self.detail = detail
        self.status = status


def node_index(name: str) -> Optional[int]:
    """1-based solid number of a GLB node name (``Part_12`` -> 12, ``Part`` -> 1), or None when the node is not a converted body."""
    m = _NODE.match(str(name or ""))
    if not m:
        return None
    return int(m.group(1)) if m.group(1) else 1


def read_glb_doc(path) -> dict:
    """The JSON document of a GLB file, read from its first chunk only (the model can be tens of MB)."""
    import struct
    try:
        with open(path, "rb") as fh:
            head = fh.read(20)
            if len(head) < 20:
                raise ValueError("short file")
            magic, version, _total = struct.unpack_from("<III", head, 0)
            length, kind = struct.unpack_from("<II", head, 12)
            if magic != 0x46546C67 or version != 2 or kind != 0x4E4F534A or length > 64 * 1024 * 1024:
                raise ValueError("not a GLB 2.0 file")
            return json.loads(fh.read(length).decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise SubsetError("The model file cannot be read.", status=500)


def glb_bodies(doc: dict) -> tuple[str, dict[str, int]]:
    """``(converter, {node name: solid number})`` of the JSON of a canonical GLB made by ``step_glb``; ``SubsetError`` for any other GLB (a
    model built from a template names its parts by family, not by the order of a STEP)."""
    asset = doc.get("asset") or {}
    converter = str((asset.get("extras") or {}).get("converter") or "")
    if asset.get("generator") != "motor_ai_sim.production.step_glb" or not re.fullmatch(r"v\d+", converter):
        raise SubsetError("Downloading the visible parts is available for imported STEP models only.")
    out: dict[str, int] = {}
    for n in doc.get("nodes") or []:
        if "mesh" in n and node_index(n.get("name")) is not None:
            out[str(n["name"])] = node_index(n["name"])
    return converter, out


def indices_for(names: list, bodies: dict[str, int]) -> list[int]:
    """The sorted, distinct solid numbers of ``names``; ``SubsetError`` (422) for an empty list, a repeated or an unknown node."""
    if not isinstance(names, list) or not names:
        raise SubsetError("No parts chosen.")
    if len(names) > MAX_IDS:
        raise SubsetError("Too many parts in one request (more than %d)." % MAX_IDS)
    if any(not isinstance(n, str) for n in names) or len(set(names)) != len(names):
        raise SubsetError("The part list holds a repeated or invalid id.")
    unknown = [n for n in names if n not in bodies]
    if unknown:
        raise SubsetError("Unknown part id: %s." % ", ".join(repr(n[:40]) for n in unknown[:3]))
    return sorted(bodies[n] for n in names)


# ── the build (needs cadquery / OCP; runs in the child process) ─────────────────────────────────────────────────

def build_in_process(step_path: str, out_path: str, converter: str, indices: list[int]) -> dict:
    """Write the chosen solids; returns ``{bodies}``.  ``converter`` decides which reading order the numbers refer to."""
    if converter == step_glb.PLAIN_VERSION:
        return _build_plain(step_path, out_path, indices)
    return _build_coloured(step_path, out_path, indices)


def _build_plain(step_path: str, out_path: str, indices: list[int]) -> dict:
    import cadquery as cq

    wp = cq.importers.importStep(step_path)
    shapes = [v for v in wp.vals() if hasattr(v, "Solids")]
    solids = [s for sh in shapes for s in sh.Solids()] or shapes
    pick = [solids[i - 1] for i in indices if 0 < i <= len(solids)]
    if len(pick) != len(indices):
        raise SubsetError("The model changed since it was converted; reload the page.", status=409)
    cq.exporters.export(cq.Workplane().add(cq.Compound.makeCompound(pick)), out_path, exportType="STEP")
    return {"bodies": len(pick)}


def _nest(indices: list[int], found: list) -> dict:
    """The chosen solids under their original assemblies: ``{"leaves": [solid numbers], "children": {assembly name: node}}``; an assembly with
    none of the chosen solids below it is not in the result."""
    root: dict = {"leaves": [], "children": {}}
    for i in indices:
        node = root
        for name in found[i - 1][3]:
            node = node["children"].setdefault(name, {"leaves": [], "children": {}})
        node["leaves"].append(i)
    return root


def _build_coloured(step_path: str, out_path: str, indices: list[int]) -> dict:
    import cadquery as cq
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    found = step_glb.coloured_solids(step_path, with_paths=True)
    if found is None:
        # the converter that numbered the bodies saw colours; a file without any is read by the plain path
        return _build_plain(step_path, out_path, indices)
    if any(not 0 < i <= len(found) for i in indices):
        raise SubsetError("The model changed since it was converted; reload the page.", status=409)
    def unique(name: str, taken: set) -> str:
        base, n = (name or "Part"), 1
        while base in taken:
            n += 1
            base = "%s~%d" % (name or "Part", n)
        taken.add(base)
        return base

    def build(node: dict, name: str) -> "cq.Assembly":
        asm, taken = cq.Assembly(name=name), set()
        for cname, child in node["children"].items():
            asm.add(build(child, cname), name=unique(cname, taken))
        for i in node["leaves"]:
            solid, faces, component = found[i - 1][:3]
            distinct = {rgb for _face, rgb in faces}
            whole = next(iter(distinct)) if len(distinct) == 1 and None not in distinct else None
            asm.add(solid, name=unique(component or "Part_%d" % i, taken), color=cq.Color(*whole) if whole else None)
            if whole is None:                                        # a colour per face: sub-shapes of the body, registered on its own node
                leaf = asm.children[-1]
                explorer = TopExp_Explorer(leaf.obj.wrapped, TopAbs_FACE)
                for _face, rgb in faces:
                    if not explorer.More():
                        break
                    if rgb is not None:
                        leaf.addSubshape(cq.Face(explorer.Current()), color=cq.Color(*rgb))
                    explorer.Next()
        return asm

    root = build(_nest(indices, found), "subset")
    try:
        root.save(out_path)
    except Exception as ex:                                        # noqa: BLE001 - the detail stays in the log, not in the reply
        log.warning("production: STEP subset write failed (%s)", ex)
        raise SubsetError("The STEP of the chosen parts could not be written.", status=500)
    return {"bodies": len(indices)}


# ── the parent side ─────────────────────────────────────────────────────────────────────────────────────────────

def _run_child(step_path: Path, out_path: Path, spec_path: Path, timeout: int) -> None:
    cmd = [sys.executable, "-m", "motor_ai_sim.production.step_subset", str(step_path), str(out_path), str(spec_path)]
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00004000                       # BELOW_NORMAL_PRIORITY_CLASS
    else:
        kwargs["preexec_fn"] = lambda: os.nice(10)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        raise SubsetError("Building the STEP of the chosen parts took too long; choose fewer parts.", status=504)
    except OSError as ex:
        log.error("production: STEP subset builder did not start: %s", ex)
        raise SubsetError("The download is not available right now.", status=503)
    if p.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        log.warning("production: STEP subset failed (rc=%s): %s", p.returncode, " | ".join((p.stderr or p.stdout or "").strip().splitlines()[-3:]))
        for line in reversed((p.stderr or "").strip().splitlines()):
            m = re.match(r"SubsetError\((\d{3})\)", line)
            if m and p.returncode == 3 and int(m.group(1)) == 409:       # the one refusal whose text is ours and safe to show
                raise SubsetError("The model changed since it was converted; reload the page.", status=409)
        raise SubsetError("The STEP of the chosen parts could not be built.", status=500)


def subset_step(step_path: Path, converter: str, indices: list[int], timeout: int = TIMEOUT_S) -> bytes:
    """The STEP bytes of the chosen solids of ``step_path`` (one build at a time on the API host, at low priority)."""
    with step_glb._slot:
        with tempfile.TemporaryDirectory(prefix="stepsub_") as tmp:
            spec, out = Path(tmp) / "spec.json", Path(tmp) / "subset.step"
            spec.write_text(json.dumps({"converter": converter, "indices": list(indices)}), encoding="utf-8")
            _run_child(step_path, out, spec, timeout)
            return out.read_bytes()


def main(argv: Optional[list[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 3:
        print("usage: python -m motor_ai_sim.production.step_subset in.step out.step spec.json", file=sys.stderr)
        return 2
    spec = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    indices = [int(i) for i in spec["indices"]]
    try:
        info = build_in_process(argv[0], argv[1], str(spec["converter"]), indices)
    except SubsetError as ex:
        print("SubsetError(%d): %s" % (ex.status, ex.detail), file=sys.stderr)
        return 3
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    sys.exit(main())
