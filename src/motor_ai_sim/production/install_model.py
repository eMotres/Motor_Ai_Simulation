"""Install a new assembly model of a production as ONE command (owner 2026-12-04; replaces the hand-made scripts).

    python -m motor_ai_sim.production.install_model "<die>" "<config>" <step> --version "Fusion CILN28 200 L65 v53" --source-file <name> \\
        [--label revF] [--previous-step <step>] [--packed <meshopt.glb>] [--motor-id <id>] [--dry-run]

What it does, in this order (``--dry-run`` prints the plan and writes nothing):
  1. sha256 and size of the source STEP;
  2. STEP -> GLB with ``step_glb`` (the same converter and the same node names the viewer reads), the solids list of the new model (``<motor_id>_solids.json``);
  3. the viewer copy (``<motor_id>_full.meshopt.glb``) with gltfpack and the args of ``cad/viewer_pack.py``.  gltfpack is built into the motres-cad image
     (deploy/Dockerfile.cad), NOT into the API image: in the API image the step is skipped, with the reason in ``viewer_pack`` of the manifest, unless ``--packed``
     names a ready packed copy (made in the CAD image; it is checked against the GLB like the built ones).  The viewer then serves the canonical GLB;
  4. a dated copy of the whole replaced set OUTSIDE the served tree (``<shared>/cad_backup_<die>_<config>_<version>_<date>``);
  5. the active set (GLB, viewer copy, solids list, manifest) moves to ``previous/`` (the older ``previous/`` is replaced: only the last version is kept);
  6. the compare: previous solids against the new ones -> ``<motor_id>_changes.json`` and the ``compare`` block of the manifest.  The previous solids come from the
     ``<motor_id>_solids.json`` of the set being replaced, or from ``--previous-step`` (built once, also saved in ``previous/``);
  7. the new files are written next to their place (``.new``) and renamed in, the manifest last; the files belong to the user running the command.
Files that are not part of the model (the simplified model, anything else in the folder) stay where they are."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from motor_ai_sim import model3d
from motor_ai_sim.production import model_compare, step_glb

SCHEMA = "motres-cad-manifest/1"
SET = ("_full.glb", "_full.meshopt.glb", "_solids.json")        # the active set that moves to previous/ (the manifest goes with it)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")[:60] or "model"


def _write_json(path: Path, doc: Any) -> None:
    tmp = Path(str(path) + ".new")
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _uses_colour_path(step: str) -> bool:
    kinds = step_glb.step_entities(step, step_glb.COLOUR_ENTITIES | step_glb.EXTERNAL_ENTITIES)
    return bool(kinds & step_glb.COLOUR_ENTITIES) and not (kinds & step_glb.EXTERNAL_ENTITIES)


def _source_block(version: str, source_file: str, old: dict, sha: str, size: int, *, system: Optional[str] = None, document: Optional[str] = None,
                  row: Optional[str] = None, note: Optional[str] = None) -> dict:
    """``source`` of the manifest.  What the options do not give is kept from the manifest being replaced (its document, row and note); the version string
    ``"<system> <document...> <version>"`` fills the rest: ``Fusion CILN28 200 L65 v53`` = system Fusion, document CILN28 200 L65, version v53."""
    old = old if isinstance(old, dict) else {}
    words = version.split()
    last = words[-1] if words else version
    versioned = bool(words) and re.fullmatch(r"v?\d[\w.]*", last) is not None and len(words) >= 3
    out = dict(old)
    out.update(system=system or (words[0] if words else old.get("system") or ""),
               document=document or old.get("document") or (" ".join(words[1:-1]) if versioned else version),
               version=last if re.fullmatch(r"v?\d[\w.]*", last) else version,
               row=row if row is not None else old.get("row"), file=source_file, sha256=sha, bytes=size)
    if note is not None:
        out["note"] = note
    return out


def version_label(manifest: dict) -> str:
    """The name of the model version a manifest describes: ``<system> <document> <version>`` of its source ("Fusion CILN28 200 L65 v52"), else its template version,
    else ``previous``.  (The source's document alone names the CAD document, not the version.)"""
    src = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    words = [str(src.get(k)) for k in ("system", "document", "version") if src.get(k)]
    if len(words) >= 2:
        return " ".join(words)
    tpl = manifest.get("template") if isinstance(manifest.get("template"), dict) else {}
    return str(tpl.get("version") or "") or "previous"


def plan(die: str, config: str, step: Path, version: str, source_file: str, root: Path, motor_id: Optional[str], today: datetime.date) -> Dict[str, Any]:
    cfg = root / die / config
    old = _read_json(cfg / "manifest.json")
    mid = motor_id or old.get("motor_id")
    if not mid:
        raise SystemExit("no manifest in %s: give --motor-id" % cfg)
    # the dated copy holds the OLD model: it is named after the version being replaced
    backup = root.parent / ("cad_backup_%s_%s_%s_%s" % (_slug(die), _slug(config), _slug(version_label(old) if old else "none"), today.strftime("%Y%m%d")))
    return {"dir": str(cfg), "motor_id": mid, "source": {"file": source_file, "sha256": _sha256(step), "bytes": step.stat().st_size},
            "backup": str(backup), "previous": str(cfg / "previous"), "replaces": sorted(n for n in os.listdir(cfg) if (cfg / n).is_file()) if cfg.is_dir() else [],
            "writes": [mid + s for s in SET] + [mid + "_active.step", mid + "_changes.json", "manifest.json"]}


def install(die: str, config: str, step_path: str, *, version: str, source_file: str, label: Optional[str] = None, previous_step: Optional[str] = None,
            packed: Optional[str] = None, motor_id: Optional[str] = None, system: Optional[str] = None, document: Optional[str] = None, row: Optional[str] = None,
            note: Optional[str] = None, dry_run: bool = False, root: Optional[Path] = None, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    from motor_ai_sim.cad import manifest as mf, viewer_pack as vp
    root = Path(root) if root else model3d.cad_root()
    step = Path(step_path)
    if not step.is_file():
        raise SystemExit("not a file: %s" % step)
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    p = plan(die, config, step, version, source_file, root, motor_id, today)
    if dry_run:
        return {"dry_run": True, **p}
    cfg, mid = Path(p["dir"]), p["motor_id"]
    old_manifest = _read_json(cfg / "manifest.json")
    stage = cfg / (".stage-%d" % os.getpid())
    try:
        cfg.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir()
    except PermissionError:
        raise SystemExit("cannot write in %s (running as %s): the folder must belong to the user that runs this command (a copy made as root needs chown)"
                         % (cfg, os.environ.get("USER") or os.getuid()))
    try:
        # 2. the model and the solids list of the new version
        info = step_glb.convert_in_process(str(step), str(stage / (mid + "_full.glb")))
        shutil.copyfile(step, stage / (mid + "_active.step"))
        new_rows = model_compare.solid_rows(str(step), coloured="colours" in info)
        _write_json(stage / (mid + "_solids.json"), model_compare.solids_document(new_rows, version, p["source"]["sha256"]))
        # 3. the viewer copy
        tool = vp.find_tool()
        if tool:
            pack = vp.pack_dir(str(stage), mid, tool)
        elif packed:
            src, dst = (stage / (mid + "_full.glb")).read_bytes(), Path(packed).read_bytes()
            problems = vp.check(src, dst)
            if problems:
                raise SystemExit("--packed does not match the GLB: " + "; ".join(problems))
            shutil.copyfile(packed, stage / (mid + "_full.meshopt.glb"))
            pack = {"ok": True, "tool": "supplied packed file", "args": " ".join(vp.TOOL_ARGS), "files": {mid + "_full.meshopt.glb": {"ok": True, "bytes_in": len(src), "bytes_out": len(dst)}}, "skipped": {}}
        else:
            pack = {"ok": False, "tool": "", "args": " ".join(vp.TOOL_ARGS), "files": {}, "skipped": {},
                    "message": "gltfpack not found in this image (it is built into the motres-cad image): the viewer gets the canonical GLB; give --packed <file> or run the command in the CAD image"}
        # 6. the compare against the previous solids
        prev_rows, prev_version = None, version_label(old_manifest)
        if previous_step:
            prev_rows = model_compare.solid_rows(previous_step, coloured=_uses_colour_path(previous_step))
        else:
            prev_doc = _read_json(cfg / (mid + "_solids.json"))
            prev_rows = prev_doc.get("solids") if isinstance(prev_doc.get("solids"), list) else None
            prev_version = prev_doc.get("version") or prev_version
        compare_block = None
        if prev_rows is not None:
            changes = model_compare.changes_document(prev_rows, new_rows, str(prev_version), version)
            _write_json(stage / (mid + "_changes.json"), changes)
            compare_block = {"ref": "previous", "from": str(prev_version), "to": version, "file": mid + "_changes.json",
                             "changed_n": changes["counts"]["changed"], "added_n": changes["counts"]["added"], "removed_n": changes["counts"]["removed"]}
        names = [mid + "_full.glb", mid + "_active.step", mid + "_solids.json"] + ([mid + "_changes.json"] if compare_block else []) + vp.produced(pack)
        manifest = {k: v for k, v in old_manifest.items() if k != "compare"}
        manifest.update(schema=SCHEMA, kind="imported", die=die, config=config, motor_id=mid, cad_variant="full",
                        template={**(old_manifest.get("template") if isinstance(old_manifest.get("template"), dict) else {}),
                                  "name": (old_manifest.get("template") or {}).get("name") or "imported", "version": version},
                        param_hash=p["source"]["sha256"],            # the identity of the model the stamp, the download log and the revision label name: the source STEP's sha256
                        built_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                        source=_source_block(version, source_file, old_manifest.get("source"), p["source"]["sha256"], p["source"]["bytes"],
                                             system=system, document=document, row=row, note=note),
                        conversion={"solids": info.get("solids"), "triangles": info.get("triangles"), "colours": info.get("colours", 0), "bbox_mm": info.get("bbox_mm")},
                        files={**{k: v for k, v in (old_manifest.get("files") or {}).items() if not k.endswith((".meshopt.glb", "_changes.json"))}, **mf.file_rows(str(stage), names)},
                        viewer_pack=pack)
        if label:
            manifest["label"] = label
        if compare_block:
            manifest["compare"] = compare_block
        _write_json(stage / "manifest.json", manifest)

        # 4. the dated copy of the set being replaced, outside the served tree
        backup = Path(p["backup"])
        n = 1
        while backup.exists():
            n += 1
            backup = Path(p["backup"] + "-%d" % n)
        shutil.copytree(cfg, backup, ignore=shutil.ignore_patterns(".stage-*", ".building-*", "previous", "previous.new"))       # previous/ is its own earlier backup
        # 5. the active set -> previous/ (the older previous/ goes)
        prev_new = cfg / "previous.new"
        shutil.rmtree(prev_new, ignore_errors=True)
        prev_new.mkdir()
        for suffix in SET:
            if (cfg / (mid + suffix)).is_file():
                shutil.copy2(cfg / (mid + suffix), prev_new / (mid + suffix))
        if previous_step:
            _write_json(prev_new / (mid + "_solids.json"), model_compare.solids_document(prev_rows, str(prev_version)))
        if (cfg / "manifest.json").is_file():
            shutil.copy2(cfg / "manifest.json", prev_new / "manifest.json")
        shutil.rmtree(cfg / "previous", ignore_errors=True)
        os.replace(prev_new, cfg / "previous")
        # 7. the new files in, the manifest last
        for name in [n_ for n_ in sorted(os.listdir(stage)) if n_ != "manifest.json"]:
            os.replace(stage / name, cfg / name)
        if not compare_block and (cfg / (mid + "_changes.json")).is_file():
            (cfg / (mid + "_changes.json")).unlink()
        if not vp.produced(pack) and (cfg / (mid + "_full.meshopt.glb")).is_file():          # never serve a viewer copy of an older model
            (cfg / (mid + "_full.meshopt.glb")).unlink()
        os.replace(stage / "manifest.json", cfg / "manifest.json")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(cfg / "previous.new", ignore_errors=True)
    return {"dry_run": False, **p, "backup": str(backup), "conversion": manifest["conversion"], "viewer_pack_ok": bool(vp.produced(pack)),
            "viewer_pack_message": pack.get("message"), "compare": compare_block}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("die")
    ap.add_argument("config")
    ap.add_argument("step")
    ap.add_argument("--version", required=True, help='e.g. "Fusion CILN28 200 L65 v53"')
    ap.add_argument("--source-file", required=True, help="the file name the model was exported as")
    ap.add_argument("--label")
    ap.add_argument("--previous-step", help="the STEP of the version being replaced, to build its solids list once")
    ap.add_argument("--packed", help="a ready viewer copy (made in the CAD image) when gltfpack is not in this image")
    ap.add_argument("--motor-id")
    ap.add_argument("--system", help="the CAD system (default: the first word of --version)")
    ap.add_argument("--document", help="the CAD document (default: the one of the manifest being replaced, else the words between the first and the last of --version)")
    ap.add_argument("--row", help="the row / variant of the document (default: the one of the manifest being replaced)")
    ap.add_argument("--note", help="a note for the manifest's source block")
    ap.add_argument("--root", help="the cad root to work in (default: <shared>/cad); a scratch copy for a trial run")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    out = install(a.die, a.config, a.step, version=a.version, source_file=a.source_file, label=a.label, previous_step=a.previous_step, packed=a.packed,
                  motor_id=a.motor_id, system=a.system, document=a.document, row=a.row, note=a.note, dry_run=a.dry_run, root=Path(a.root) if a.root else None)
    print(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
