"""The manifest of the shared library that EU authors and US mirrors READ-ONLY.

``/srv/motres/shared`` holds two kinds of data (docs/regions/DESIGN.md, "Data map"):

* OUR library — the catalog dies, materials, bearings, wire stock, controller catalog, devices, propellers, reference
  bases, passports, motor revisions, 3-D catalog models.  Authored on EU, replicated to US by hash.
* REGION-OWNED data that only LOOKS shared because it sits in the same tree — ``projects/``, ``production/``,
  ``directory/`` (companies and people), ``legal/`` (signature records), ``motor_tests/``, ``digests/``,
  ``owner_report/``, ``runs/``.  Never replicated: it belongs to the region of the account / company it is about.

The manifest is an ALLOW-LIST (an unknown top-level entry is not replicated: fail closed).  A die is left out when its
``die.yaml`` names a customer (``data_sources._customer_reason``) or carries ``home_region`` other than ``eu`` — a closed
motor built for a client is that client's data and lives in the client's region.

OPEN-ONLY (owner 2026-11-09): the US server mirrors ONLY what is open in the public catalog.  OPEN = (a) the anonymous
exhibit (``exhibit.die_is_client_ready`` against ``motor_catalog.json``, as ``routes/family.tree`` does; if that file is
missing the result says ``exhibit_source: missing`` and only (b)+(c) apply), (b) die access ``public``, (c) configurations
whose ``file_visibility`` is ``public``.  A die linked to a development project is excluded unless its die access is
``public``.  A die is mirrored when open by (a) or (b) or with at least one ``public`` configuration.  Of such a die:
``die.yaml``; every configuration that is ``public`` (or ``inherit`` while the die is open by (a) or (b)) together with its ``runs/<cfg>/`` result files and ``<cfg>.*``
assets; a configuration that is ``private`` (or ``inherit`` under a non-public die) is left out with everything that
belongs to it.  A file that cannot be attributed to a configuration is left out (fail closed) and listed in
``excluded_files``.  ``passports/`` and ``cad/`` (keyed ``<die>/<cfg>``) follow the same per-configuration rule;
``motor_revisions/`` (one JSON for all lineages, with client and project ids) is mirrored only while every revision in it
names a mirrored configuration.  Backup / temp files (``*.bak*``, ``*.tmp``, ``*~``, ``*.orig``) are never listed; a
file that cannot be read is skipped and counted (``skipped_unreadable``), never a crash.

``build()`` -> ``{root_id, files: {relpath: {sha256, bytes}}, count, bytes, excluded_dies, excluded_files,
skipped_unreadable, skipped_unreadable_paths, ts}``.  Hashes are cached by (path, size, mtime) so a repeated call costs
one ``stat`` per file.  The US side diffs it against its own copy (``diff()``) and pulls the changed files (stage 2: rsync
over WireGuard driven by this list; nothing is pushed by the app).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

#: Top-level entries of the shared root that ARE our library.
LIBRARY_DIRS = frozenset({"dies", "devices", "propellers", "basis", "passports", "motor_revisions", "cad"})
LIBRARY_FILES = frozenset({"materials_library.yaml", "bearings_library.yaml", "wire_stock.yaml", "fusion_param_map.yaml",
                           "catalog.yaml", "ecb_eurofxref.json"})
#: Region-owned entries (documented; anything not in the allow-list above is excluded anyway).
REGION_OWNED = frozenset({"projects", "production", "directory", "legal", "motor_tests", "digests", "owner_report", "runs"})
MAX_FILES = 50000
#: At most this many excluded / skipped paths are listed in a result (the counts are exact for skipped files).
MAX_REPORTED = 200

_CACHE: Dict[str, Tuple[int, int, str]] = {}
_LOCK = threading.Lock()


def _sha(p: Path) -> str:
    st = p.stat()
    key = str(p)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
            return hit[2]
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    d = h.hexdigest()
    with _LOCK:
        _CACHE[key] = (st.st_size, st.st_mtime_ns, d)
    return d


def _skip(name: str) -> bool:
    """Caches, temp files and backups are never part of the library (``L12.yaml.bak-20261030-liner`` included)."""
    return (name.startswith(".") or name == "__pycache__" or name.endswith((".tmp", ".part", "~", ".orig"))
            or ".bak" in name)


def _is_dir(p: Path) -> bool:
    """``Path.is_dir`` that never raises (a root-owned unreadable entry reads as "not a directory": skipped, not a crash)."""
    try:
        return p.is_dir()
    except OSError:
        return False


def _is_file(p: Path) -> bool:
    try:
        return p.is_file()
    except OSError:
        return False


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink()
    except OSError:
        return True                                         # cannot tell: treat as unsafe, skip


class _Acc:
    """Collects the result of one ``build()``."""

    def __init__(self) -> None:
        self.files: Dict[str, Dict[str, Any]] = {}
        self.excluded_dies: List[Dict[str, str]] = []
        self.excluded_files: List[Dict[str, str]] = []
        self.excluded_files_total = 0
        self.skipped: List[str] = []
        self.skipped_count = 0

    def add(self, p: Path, rel: str) -> None:
        if len(self.files) >= MAX_FILES:
            raise OverflowError("shared library has more files than the manifest allows")
        try:
            st = p.stat()
            self.files[rel] = {"sha256": _sha(p), "bytes": st.st_size}
        except OSError:                                     # PermissionError, vanished file: skip, never crash
            self.files.pop(rel, None)
            self._skipped(rel)

    def _skipped(self, rel: str) -> None:
        self.skipped_count += 1
        if len(self.skipped) < MAX_REPORTED:
            self.skipped.append(rel)

    def leave_out(self, rel: str, why: str) -> None:
        self.excluded_files_total += 1
        if len(self.excluded_files) < MAX_REPORTED:
            self.excluded_files.append({"path": rel, "why": why})


def _iter(base: Path, acc: _Acc, rel: str) -> List[Path]:
    try:
        return sorted(base.iterdir())
    except OSError:
        acc._skipped(rel + "/")
        return []


def die_excluded(die_dir: Path) -> Optional[str]:
    """Why a catalog die is NOT replicated (customer data / pinned to a region), or None."""
    f = die_dir / "die.yaml"
    try:
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return "die.yaml unreadable"
    if not isinstance(doc, dict):
        return "die.yaml malformed"
    from motor_ai_sim import data_sources as DS
    if DS._customer_reason(doc, "die.yaml"):
        return "marked as customer data"                    # neutral text: never the customer's name
    reg = str(doc.get("home_region") or "").strip().lower()
    if reg and reg != "eu":
        return f"pinned to region {reg}"
    return None


# ── open-only rule ───────────────────────────────────────────────────────────

def _cfg_open(cfg_file: Path, die_open: bool) -> bool:
    """A configuration is mirrored when it is ``public``, or ``inherit`` while the die is open (public die access or
    anonymous exhibit); ``private`` never (an unreadable file reads as ``private``: ``file_visibility`` fails closed)."""
    from motor_ai_sim import motor_access as MA
    st = MA.file_visibility(cfg_file)
    return st == MA.CFG_PUBLIC or (st == MA.CFG_INHERIT and die_open)


def _die_yaml_geometry(die_dir: Path) -> Dict[str, Any]:
    try:
        doc = yaml.safe_load((die_dir / "die.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return {}
    g = doc.get("geometry") if isinstance(doc, dict) else None
    return g if isinstance(g, dict) else {}


def open_configs(die_dir: Path, exhibit: Optional[list] = None) -> Tuple[bool, Dict[str, bool]]:
    """``(die_open, {cfg: mirrored})`` for one die folder.  ``die_open`` = die access ``public`` OR the die is in the
    anonymous exhibit (``exhibit`` = the passported geometries of ``motor_catalog.json``, None = catalog not found)."""
    from motor_ai_sim import exhibit as EX
    from motor_ai_sim import motor_access as MA
    pub = MA.get_die_access(die_dir.name).get("visibility") == MA.VIS_PUBLIC
    shown = bool(exhibit) and EX.die_is_client_ready(_die_yaml_geometry(die_dir), exhibit)
    try:
        files = sorted(f for f in die_dir.glob("*.yaml") if _is_file(f) and f.name != "die.yaml" and not _skip(f.name))
    except OSError:
        files = []
    return pub or shown, {f.stem: _cfg_open(f, pub or shown) for f in files}


def die_open_reason(die_dir: Path, exhibit: Optional[list] = None) -> Optional[str]:
    """None when the die is mirrored; else why not."""
    is_open, cfgs = open_configs(die_dir, exhibit)
    if is_open or any(cfgs.values()):
        return None
    return "not open to the public catalog (not in the public exhibit, die visibility not public, no public configuration)"


def linked_dies(root: Path) -> Tuple[set, int]:
    """Dies linked to a development project (``<root>/projects/<id>/project.json`` ``linked_motors``) and the number of
    project files that could not be read (the caller then fails closed)."""
    dies: set = set()
    bad = 0
    pr = root / "projects"
    if not _is_dir(pr):
        return dies, bad
    try:
        kids = sorted(pr.iterdir())
    except OSError:
        return dies, 1
    for k in kids:
        f = k / "project.json"
        if not _is_dir(k) or not _is_file(f):
            continue
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            bad += 1
            continue
        for m in (doc.get("linked_motors") or []) if isinstance(doc, dict) else []:
            if isinstance(m, dict) and m.get("die"):
                dies.add(str(m["die"]))
    return dies, bad


def _owner_cfg(name: str, cfgs: Dict[str, bool]) -> Optional[str]:
    """The configuration a name belongs to: its exact stem, else the longest ``<cfg>.`` prefix (``L12.thumb.png``)."""
    if name in cfgs:
        return name
    hits = [c for c in cfgs if name.startswith(c + ".")]
    return max(hits, key=len) if hits else None


def _walk(base: Path, rel: str, acc: _Acc) -> None:
    """Plain recursive walk (a subtree that is already attributed, or a library dir that is not keyed per die)."""
    for p in _iter(base, acc, rel):
        if _skip(p.name) or _is_link(p):
            continue
        r = f"{rel}/{p.name}" if rel else p.name
        if _is_dir(p):
            _walk(p, r, acc)
        elif _is_file(p):
            acc.add(p, r)


def _take(p: Path, r: str, owner: Optional[str], cfgs: Dict[str, bool], acc: _Acc, what: str = "") -> None:
    mark = "/" if _is_dir(p) else ""
    if owner is None:
        acc.leave_out(r + mark, f"{what}cannot be attributed to a configuration")
    elif not cfgs.get(owner):
        acc.leave_out(r + mark, f"{what}belongs to configuration {owner}, which is not public")
    elif _is_dir(p):
        _walk(p, r, acc)
    elif _is_file(p):
        acc.add(p, r)


def _mirror_die(d: Path, cfgs: Dict[str, bool], acc: _Acc) -> None:
    rel0 = f"dies/{d.name}"
    for p in _iter(d, acc, rel0):
        if _skip(p.name) or _is_link(p):
            continue
        r = f"{rel0}/{p.name}"
        if p.name == "die.yaml" and _is_file(p):
            acc.add(p, r)
        elif _is_dir(p) and p.name == "runs":                # runs/<cfg>/... : result sidecars of one configuration
            for q in _iter(p, acc, r):
                if _skip(q.name) or _is_link(q):
                    continue
                _take(q, f"{r}/{q.name}", q.name if _is_dir(q) and q.name in cfgs else None, cfgs, acc)
        else:
            _take(p, r, _owner_cfg(p.stem if p.suffix == ".yaml" and _is_file(p) else p.name, cfgs), cfgs, acc)


def _mirror_keyed(top: Path, acc: _Acc, mirrored: Dict[str, Dict[str, bool]], excluded: set) -> None:
    """``passports/`` and ``cad/``: ``<die>/<cfg>[.json|/...]`` follow the open-only rule of the die in ``dies/``."""
    kind = top.name
    for dd in _iter(top, acc, kind):
        if _skip(dd.name) or _is_link(dd):
            continue
        rel0 = f"{kind}/{dd.name}"
        if not _is_dir(dd):
            acc.leave_out(rel0, f"{kind}: not keyed by die")
            continue
        cfgs = mirrored.get(dd.name)
        if cfgs is None:
            acc.leave_out(rel0 + "/", f"{kind}: die is not mirrored" if dd.name in excluded
                          else f"{kind}: die not found in dies/, cannot attribute")
            continue
        for p in _iter(dd, acc, rel0):
            if _skip(p.name) or _is_link(p):
                continue
            _take(p, f"{rel0}/{p.name}", _owner_cfg(p.stem if _is_file(p) else p.name, cfgs), cfgs, acc, f"{kind}: ")


def _mirror_revisions(top: Path, acc: _Acc, mirrored: Dict[str, Dict[str, bool]]) -> None:
    """``motor_revisions/``: one JSON for every lineage (it also carries client and project ids), snapshots per lineage.
    Mirrored only when EVERY revision in it names a mirrored die and configuration; else left out whole (fail closed)."""
    why = ""
    try:
        f = top / "revisions.json"
        doc = json.loads(f.read_text(encoding="utf-8")) if _is_file(f) else {}
        lineages = doc.get("lineages") if isinstance(doc, dict) else None
        if lineages is None and not _is_file(f):
            lineages = {}
        if not isinstance(lineages, dict):
            raise ValueError("no lineages")
        for lin in lineages.values():
            for rev in (lin.get("revisions") or []) if isinstance(lin, dict) else []:
                if not (mirrored.get(str(rev.get("die") or "")) or {}).get(str(rev.get("config") or "")):
                    why = f"revision {rev.get('die')!r}/{rev.get('config')!r} is not a mirrored configuration"
                    break
            if why:
                break
    except (OSError, ValueError, AttributeError, UnicodeDecodeError):
        why = "revisions.json unreadable or malformed"
    if why:
        acc.leave_out("motor_revisions/", why)
    else:
        _walk(top, top.name, acc)


def _mirror_dies(dies: Path, acc: _Acc, exhibit: Optional[list], linked: set, links_unreadable: bool
                 ) -> Tuple[Dict[str, Dict[str, bool]], set]:
    """Mirror ``dies/`` -> (``{die: {cfg: mirrored}}`` of the mirrored dies, names of the excluded dies)."""
    from motor_ai_sim import motor_access as MA
    mirrored: Dict[str, Dict[str, bool]] = {}
    excluded: set = set()
    for d in _iter(dies, acc, "dies"):
        if not _is_dir(d) or _skip(d.name) or _is_link(d):
            continue
        why = die_excluded(d)
        if not why:
            pub = MA.get_die_access(d.name).get("visibility") == MA.VIS_PUBLIC
            if d.name in linked and not pub:
                why = "linked to a customer project"          # fail closed: only an explicit public die access reopens it
            elif links_unreadable and not pub:
                why = "project links could not be read"
        why = why or die_open_reason(d, exhibit)
        if why:
            acc.excluded_dies.append({"die": d.name, "why": why})
            excluded.add(d.name)
            continue
        cfgs = open_configs(d, exhibit)[1]
        mirrored[d.name] = cfgs
        _mirror_die(d, cfgs, acc)
    return mirrored, excluded


def _exhibit_geos(catalog_path: Optional[Path]) -> Tuple[Optional[list], str]:
    """The passported geometries the anonymous exhibit is built from, found the way ``routes/family.tree`` finds them
    (``motor_catalog.json`` in the workspace root).  -> (geos or None, ``"workspace"`` | ``"missing"``)."""
    from motor_ai_sim import exhibit as EX
    try:
        if catalog_path is None:
            from motor_ai_sim.workspace import root as ws_root
            catalog_path = Path(str(ws_root())) / "motor_catalog.json"
        return EX.load_passported_geos(Path(catalog_path)), "workspace"
    except Exception:                                       # noqa: BLE001 - no catalog: fall back to die access + config status
        return None, "missing"


def build(root: Optional[Path] = None, now: Optional[float] = None, catalog_path: Optional[Path] = None) -> Dict[str, Any]:
    """The manifest (file hashes + a SUMMARY of the per-die extracts).  ``build_all`` also returns the extracts."""
    return build_all(root, now, catalog_path)[0]


def build_all(root: Optional[Path] = None, now: Optional[float] = None, catalog_path: Optional[Path] = None,
              access: Optional[Dict[str, Dict[str, Any]]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """``(manifest, extracts)`` from one walk of the shared tree.  ``access`` = ``{die: die_access entry}`` (default: the
    server's ``die_access.json`` through ``motor_access``)."""
    if root is None:
        from motor_ai_sim.workspace import shared_root
        root = Path(str(shared_root()))
    root = Path(root)
    acc = _Acc()
    exhibit, exhibit_source = _exhibit_geos(catalog_path)
    mirrored: Dict[str, Dict[str, bool]] = {}
    if _is_dir(root):
        excluded: set = set()
        if _is_dir(root / "dies"):
            linked, bad = linked_dies(root)
            mirrored, excluded = _mirror_dies(root / "dies", acc, exhibit, linked, bool(bad))
        for p in _iter(root, acc, ""):
            if _skip(p.name) or _is_link(p):
                continue
            if _is_file(p) and p.name in LIBRARY_FILES:
                acc.add(p, p.name)
            elif _is_dir(p) and p.name in ("passports", "cad"):
                _mirror_keyed(p, acc, mirrored, excluded)
            elif _is_dir(p) and p.name == "motor_revisions":
                _mirror_revisions(p, acc, mirrored)
            elif _is_dir(p) and p.name in LIBRARY_DIRS and p.name != "dies":
                _walk(p, p.name, acc)
    files = acc.files
    extracts = build_extracts(root, mirrored, files, access=access)
    root_id = hashlib.sha256("\n".join(f"{k} {v['sha256']}" for k, v in sorted(files.items())).encode()).hexdigest()
    manifest = {"root_id": root_id, "files": files, "count": len(files), "bytes": sum(v["bytes"] for v in files.values()),
                "excluded_dies": acc.excluded_dies, "excluded_files": acc.excluded_files,
                "excluded_files_total": acc.excluded_files_total,
                "exhibit_source": exhibit_source,
                "skipped_unreadable": acc.skipped_count + extracts["counts"]["unreadable"],
                "skipped_unreadable_paths": acc.skipped,
                "extracts": {"id": extracts["id"], "dies": sorted(extracts["dies"]),
                             "passports": len(extracts["passports"]), "counts": extracts["counts"]},
                "ts": round(time.time() if now is None else now, 1)}
    return manifest, extracts


# ── per-die extracts of the PARTIAL shared files ─────────────────────────────
# ``<shared>/.duty_results.json`` (every die's solver rows), ``<shared>/end_effect_passports.json`` (keyed by geometry
# fingerprint) and the server's ``die_access.json`` (every die's visibility) are ONE file for the whole library, so they
# cannot be copied by hash.  EU cuts out what belongs to the mirrored dies; US merges it into its own stores
# (``catalog_mirror.merge_extracts``) and removes what it merged earlier for a die that is no longer mirrored.
# Fail closed: a row that cannot be attributed to a mirrored die and configuration is left out and COUNTED, never sent.

EXTRACT_VERSION = 1
#: Keys that carry a machine's geometry fingerprint in a result row / a passport file.
FP_KEYS = frozenset({"geometry_fingerprint", "geo_fingerprint"})
DUTY_STORE = ".duty_results.json"
END_EFFECT_STORE = "end_effect_passports.json"
FIELD3D_STORE = "field3d_points.json"


def _collect_fps(value: Any, out: set, depth: int = 0) -> None:
    if depth > 12:
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if k in FP_KEYS and isinstance(v, str) and v:
                out.add(v)
            else:
                _collect_fps(v, out, depth + 1)
    elif isinstance(value, list):
        for v in value:
            _collect_fps(v, out, depth + 1)


def _read_json(p: Path) -> Tuple[Any, bool]:
    """-> ``(document, unreadable)``.  A missing file is an empty document, not an error."""
    try:
        return json.loads(p.read_text(encoding="utf-8")), False
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError, UnicodeDecodeError):
        return None, True


#: Keys that never cross inside a result row, whatever their value (free text, paths, who did it).
ROW_DROP_KEYS = frozenset({"source", "src", "notes", "note", "screening_note", "state_note", "comment", "comments", "path",
                           "paths", "file", "files", "filename", "by", "user", "owner", "actor", "email", "author",
                           "recorded_by", "host", "hostname", "ip", "name", "die", "config", "label", "message",
                           "datasheet_url", "schematic_svg", "manufacturer"})
#: ALLOW-LIST of the keys that may carry a STRING in a result row: enumerations, units, timestamps, fingerprints, stamps.  A
#: string under any other key is dropped (free text, names, urls can only live there), and a string under a listed key must
#: still be a short plain token (``SAFE_TOKEN``) that does not look like an e-mail, a path or a file name.  Everything else in a
#: row - numbers, booleans, null, nested objects and lists under any key that passes ``name_ok`` - is data and crosses.
ROW_TEXT_KEYS = frozenset({
    "kind", "computed_at", "recorded_at", "saved_at", "updated_at", "mode", "drive", "state", "status", "verdict", "flag",
    "type", "topology", "symmetry", "option", "strength_kind", "stress_convention", "load_basis", "load_case", "cooling_mode",
    "cooling_air_source", "torque_path", "inner_mode", "gap_side", "solve_to", "from_state", "stopped_by", "limiting_part",
    "part", "sf_min_part", "air_speed_source", "b_source", "bearing_temp_source", "coil_source", "magnet_source",
    "t_sink_source", "holder_open_fraction_source", "geometry_fingerprint", "geometry_fingerprint_v2", "geo_fingerprint",
    "code_version", "build_sig", "warning_code", "cap_reason", "excited_by", "propeller_position", "slipstream_position",
    "commit", "version", "device", "package", "material", "unit", "units"})
#: Objects whose children are all text-valued data (the em_run ``text`` block): their strings pass the same safe-token test.
ROW_TEXT_PARENTS = frozenset({"text"})
#: The only keys of an end-effect passport entry that cross (the admin ``note``, ``source`` paths ... stay on EU).
PASSPORT_KEYS = frozenset({"k_flux", "k_flux_self", "fidelity", "generated_utc", "adopted_utc", "machine", "stack_mm",
                           "k_flux_vs_L", "k_flux_vs_L_method", "materials", "mesh", "k_torque", "k_t",
                           "k_flux_raw", "k_flux_applied", "k_flux_verdict", "k_flux_status", "k_flux_vs_L_raw",
                           # the coils' linkage: numbers only cross (its check block with reasons stays on EU)
                           "k_link", "link_end_length_mm"})
PASSPORT_TEXT_KEYS = frozenset({"fidelity", "generated_utc", "adopted_utc", "machine", "k_flux_vs_L_method",
                                "k_flux_applied", "k_flux_verdict", "k_flux_status"})
PASSPORT_TEXT_PARENTS = frozenset({"materials", "mesh"})
SAFE_TOKEN = re.compile(r"[A-Za-z0-9 _.:+%-]{0,64}")
PASSPORT_SAFE = re.compile(r"[A-Za-z0-9 _.:+%,()=/-]{0,80}")
FIELD3D_KEYS = frozenset({"kind", "missing", "equivalent", "numbers", "temperatures_C", "temperatures",
                          "cooling", "stored_cooling", "bearings", "point", "geometry", "materials",
                          "machine", "solver", "limits", "marks", "adopted_utc", "bearing_rings", "assumed"})
FIELD3D_TEXT_KEYS = frozenset({"kind", "missing", "equivalent", "temperatures", "mode", "connection",
                               "star_delta", "bearings", "machine", "name", "version", "preset",
                               "finished_utc", "adopted_utc", "release", "key", "end", "card"})
FIELD3D_POINT_NUMBERS = frozenset({"current_A_rms", "gamma_deg", "rpm"})
FIELD3D_POINT_TEXT = frozenset({"mode", "connection", "star_delta"})
FIELD3D_SOLVER_NUMBERS = frozenset({"positions", "inductance_positions"})
FIELD3D_SOLVER_TEXT = frozenset({"name", "version", "preset", "finished_utc", "release"})
FIELD3D_MISSING = frozenset({"leads_and_star", "bolts_and_holders", "bearing_card", "cooling", "current_harmonics", "inside_air"})
FIELD3D_ASSUMED_UNITS = {"sheet_resistivity": "Ohm m", "inside_air_film": "W/(m2 K)",
                         "inside_air_faces": None, "holder_geometry": None, "seat_resistance": "m2 K/W"}
FIELD3D_MATERIAL_KEYS = frozenset({"stator_core", "rotor_core", "magnet", "shaft", "sleeve"})
FIELD3D_RING_NUMBERS = frozenset({"inner_ring_C", "outer_ring_C", "balls_C", "holder_C", "shaft_seat_C", "difference_K"})
NAME_MAX = 120


def name_ok(name: Any) -> bool:
    """A duty name or a row key that may cross.  Real names have spaces, Cyrillic letters, degree signs ("rated 120С wire 80C"):
    they already cross in the mirrored configuration files.  Refused: empty, longer than ``NAME_MAX``, control characters, and
    anything that looks like an e-mail address, a path or a file name (``compute._bad_string``)."""
    from motor_ai_sim.regions import compute as CP
    if not isinstance(name, str) or not (1 <= len(name) <= NAME_MAX):
        return False
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return False
    return not CP._bad_string(name)
_GONE = object()


def clean_value(v: Any, counts: Dict[str, int], key: Optional[str] = None, parent: Optional[str] = None, *,
                text_keys: frozenset = ROW_TEXT_KEYS, text_parents: frozenset = ROW_TEXT_PARENTS,
                safe: "re.Pattern" = SAFE_TOKEN, depth: int = 0) -> Any:
    """Recursively clean one value of a result row / passport entry (see ``ROW_TEXT_KEYS``).  Dropped things are counted in
    ``counts['scrubbed']``.  Lists inherit the key of their owner."""
    from motor_ai_sim.regions import compute as CP
    kw = dict(text_keys=text_keys, text_parents=text_parents, safe=safe)
    if depth > 14:
        return _GONE
    if isinstance(v, dict):
        out: Dict[str, Any] = {}
        for k, x in v.items():
            ks = str(k)
            if ks.strip().lower() in ROW_DROP_KEYS or not name_ok(ks):
                counts["scrubbed"] = counts.get("scrubbed", 0) + 1
                continue
            c = clean_value(x, counts, ks, key, depth=depth + 1, **kw)
            if c is _GONE:
                counts["scrubbed"] = counts.get("scrubbed", 0) + 1
            else:
                out[k] = c
        return out
    if isinstance(v, list):
        return [c for c in (clean_value(x, counts, key, parent, depth=depth + 1, **kw) for x in v) if c is not _GONE]
    if isinstance(v, str):
        if (key in text_keys or parent in text_parents) and safe.fullmatch(v) and not CP._bad_string(v):
            return v
        return _GONE
    if v is None or isinstance(v, (bool, int, float)):
        return v
    return _GONE


def clean_cfg_rows(rows: Any, counts: Dict[str, int]) -> Dict[str, Any]:
    """``{duty: {kind: record | [records]}}`` -> only known kinds, every record cleaned."""
    from motor_ai_sim import duty_results as DR
    out: Dict[str, Any] = {}
    for duty, kinds in (rows.items() if isinstance(rows, dict) else []):
        if not isinstance(kinds, dict) or not name_ok(str(duty)):
            counts["unattributed"] = counts.get("unattributed", 0) + 1
            continue
        for kind, rec in kinds.items():
            if kind not in DR.KINDS or not isinstance(rec, (dict, list)):
                counts["unknown_kind"] = counts.get("unknown_kind", 0) + 1
                continue
            c = clean_value(rec, counts, str(kind))
            if c is not _GONE:
                out.setdefault(str(duty), {})[str(kind)] = c
    return out


def clean_passport(entry: Dict[str, Any], counts: Dict[str, int]) -> Dict[str, Any]:
    """An end-effect passport entry: allow-listed keys only, strings only under ``PASSPORT_TEXT_KEYS`` / inside ``materials``."""
    kept = {k: v for k, v in entry.items() if k in PASSPORT_KEYS}
    counts["scrubbed"] = counts.get("scrubbed", 0) + len(entry) - len(kept)
    out = clean_value(kept, counts, text_keys=PASSPORT_TEXT_KEYS, text_parents=PASSPORT_TEXT_PARENTS, safe=PASSPORT_SAFE)
    return out if isinstance(out, dict) else {}


def _field3d_numeric(value: Any, counts: Dict[str, int]) -> Dict[str, float]:
    """Keep only finite named numeric values; geometry and loss maps have no text fields."""
    out: Dict[str, float] = {}
    if not isinstance(value, dict):
        return out
    for key, raw in value.items():
        if name_ok(key) and _field3d_finite(raw):
            out[key] = raw
        else:
            counts["scrubbed"] += 1
    return out


def _field3d_finite(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _field3d_bad_string(value: str) -> bool:
    from motor_ai_sim.regions import compute as CP
    return CP._bad_string(value)


def _field3d_assumed(value: Any, counts: Dict[str, int]) -> list[Dict[str, Any]]:
    """Copy assumption facts while excluding their administrator prose."""
    if not isinstance(value, list):
        counts["scrubbed"] += 1
        return []
    out = []
    for row in value:
        if not isinstance(row, dict) or not isinstance(row.get("what"), str) or row.get("what") not in FIELD3D_ASSUMED_UNITS:
            counts["scrubbed"] += 1
            continue
        what = row["what"]
        raw = row.get("value")
        if raw is not None and not _field3d_finite(raw):
            counts["scrubbed"] += 1
            continue
        clean: Dict[str, Any] = {"what": what, "value": raw, "unit": FIELD3D_ASSUMED_UNITS[what]}
        parts = row.get("parts")
        if parts is not None:
            if not isinstance(parts, list):
                counts["scrubbed"] += 1
                continue
            safe_parts = [p for p in parts if isinstance(p, str) and 1 <= len(p) <= 40
                          and SAFE_TOKEN.fullmatch(p) and not _field3d_bad_string(p)]
            if len(safe_parts) != len(parts):
                counts["scrubbed"] += len(parts) - len(safe_parts)
            clean["parts"] = sorted(safe_parts)
        out.append(clean)
    return sorted(out, key=lambda row: row["what"])


def _field3d_rings(value: Any, counts: Dict[str, int]) -> list[Dict[str, Any]]:
    if not isinstance(value, list):
        counts["scrubbed"] += 1
        return []
    out = []
    seen = set()
    for row in value:
        if not isinstance(row, dict) or row.get("end") not in ("A", "B") or row["end"] in seen:
            counts["scrubbed"] += 1
            continue
        seen.add(row["end"])
        clean: Dict[str, Any] = {"end": row["end"]}
        card = row.get("card")
        clean["card"] = card if isinstance(card, str) and SAFE_TOKEN.fullmatch(card) and not _field3d_bad_string(card) else None
        if card is not None and clean["card"] is None:
            counts["scrubbed"] += 1
        for key in FIELD3D_RING_NUMBERS:
            if key in row:
                if row[key] is None or _field3d_finite(row[key]):
                    clean[key] = row[key]
                else:
                    counts["scrubbed"] += 1
        counts["scrubbed"] += sum(key not in FIELD3D_RING_NUMBERS | {"end", "card"} for key in row)
        out.append(clean)
    return out


def clean_field3d(entry: Dict[str, Any], counts: Dict[str, int]) -> Dict[str, Any]:
    """The regional 3-D row is data for `view`, without author text, history or paths."""
    kept = {key: value for key, value in entry.items() if key in FIELD3D_KEYS}
    counts["scrubbed"] += len(entry) - len(kept)
    for key in ("kind", "temperatures", "machine", "adopted_utc"):
        if key in kept and not isinstance(kept[key], str):
            kept.pop(key)
            counts["scrubbed"] += 1
    if "equivalent" in kept and kept["equivalent"] is not None and not isinstance(kept["equivalent"], str):
        kept.pop("equivalent")
        counts["scrubbed"] += 1
    for key in ("numbers", "geometry", "temperatures_C", "limits"):
        if key in kept:
            kept[key] = _field3d_numeric(kept[key], counts)
    if "materials" in kept:
        kept["materials"] = {key: value for key, value in (kept["materials"].items() if isinstance(kept["materials"], dict) else [])
                             if key in FIELD3D_MATERIAL_KEYS and isinstance(value, str)}
    if "cooling" in kept:
        kept["cooling"] = _field3d_cooling(kept["cooling"], counts)
    if "stored_cooling" in kept:
        kept["stored_cooling"] = _field3d_cooling(kept["stored_cooling"], counts) if kept["stored_cooling"] is not None else None
    if "point" in kept:
        point = kept["point"] if isinstance(kept["point"], dict) else {}
        kept["point"] = {**{k: v for k, v in point.items() if k in FIELD3D_POINT_TEXT and isinstance(v, str)},
                         **{k: v for k, v in point.items() if k in FIELD3D_POINT_NUMBERS and _field3d_finite(v)}}
    if "solver" in kept:
        solver = kept["solver"] if isinstance(kept["solver"], dict) else {}
        kept["solver"] = {k: v for k, v in solver.items() if (k in FIELD3D_SOLVER_TEXT and isinstance(v, str))
                          or (k in FIELD3D_SOLVER_NUMBERS and _field3d_finite(v))}
    if "marks" in kept:
        kept["marks"] = [{"key": mark["key"], "value": mark["value"], "limit": mark["limit"]}
                         for mark in (kept["marks"] if isinstance(kept["marks"], list) else [])
                         if isinstance(mark, dict) and isinstance(mark.get("key"), str)
                         and all(_field3d_finite(mark.get(k))
                                 for k in ("value", "limit"))]
    if "missing" in kept:
        kept["missing"] = [x for x in (kept["missing"] if isinstance(kept["missing"], list) else [])
                            if isinstance(x, str) and x in FIELD3D_MISSING]
    if "bearings" in kept:
        bearings = kept["bearings"] if isinstance(kept["bearings"], list) else []
        kept["bearings"] = [x if isinstance(x, str) and SAFE_TOKEN.fullmatch(x) and not _field3d_bad_string(x)
                            else None for x in bearings[:2]]
    if "bearing_rings" in kept:
        kept["bearing_rings"] = _field3d_rings(kept["bearing_rings"], counts)
    assumed = _field3d_assumed(kept.pop("assumed", []), counts) if "assumed" in kept else None
    result = clean_value(kept, counts, text_keys=FIELD3D_TEXT_KEYS,
                         text_parents=frozenset({"materials"}), safe=SAFE_TOKEN)
    if isinstance(result, dict) and isinstance(kept.get("solver"), dict) and isinstance(result.get("solver"), dict):
        # The generic duty-row scrubber drops a `name` field everywhere; the
        # solver name is a declared token in this entry's own allow-list.
        name = kept["solver"].get("name")
        if isinstance(name, str):
            clean = clean_value(name, counts, "name", text_keys=FIELD3D_TEXT_KEYS,
                                text_parents=frozenset(), safe=SAFE_TOKEN)
            if clean is not _GONE:
                result["solver"]["name"] = clean
    if isinstance(result, dict) and assumed is not None:
        result["assumed"] = assumed
    return result if isinstance(result, dict) else {}


def _field3d_cooling(value: Any, counts: Dict[str, int]) -> Dict[str, Any]:
    """Cooling used by the comparison: numeric settings and named modes only."""
    return _field3d_cooling_at(value, counts, 0)


def _field3d_cooling_at(value: Any, counts: Dict[str, int], depth: int) -> Dict[str, Any]:
    if not isinstance(value, dict) or depth > 12:
        return {}
    out = {}
    for key, raw in value.items():
        if not name_ok(key):
            counts["scrubbed"] += 1
        elif isinstance(raw, dict):
            out[key] = _field3d_cooling_at(raw, counts, depth + 1)
        elif _field3d_finite(raw):
            out[key] = raw
        elif key == "mode" and isinstance(raw, str):
            out[key] = raw
        else:
            counts["scrubbed"] += 1
    return out


def _cut_block(block: Any, mirrored: Dict[str, Dict[str, bool]], counts: Dict[str, int],
               fps: set) -> Dict[str, Dict[str, Any]]:
    """``{die: {cfg: ...}}`` -> the same for mirrored dies and configurations only (every other entry is counted)."""
    out: Dict[str, Dict[str, Any]] = {}
    if block is None:
        return out
    if not isinstance(block, dict):
        counts["unattributed"] += 1
        return out
    for die, cfgs in block.items():
        if not isinstance(cfgs, dict):
            counts["unattributed"] += 1
            continue
        m = mirrored.get(str(die))
        for cfg, rows in cfgs.items():
            if m is None:
                counts["closed"] += 1                       # a die that is not mirrored: closed by design
            elif str(cfg) not in m:
                counts["unattributed"] += 1                 # mirrored die, unknown configuration (stale row)
            elif not m[str(cfg)]:
                counts["closed"] += 1                       # a configuration that is not public
            else:
                out.setdefault(str(die), {})[str(cfg)] = clean_cfg_rows(rows, counts)
                counts["mirrored"] += 1
                _collect_fps(rows, fps)
    return out


def build_extracts(root: Path, mirrored: Dict[str, Dict[str, bool]], files: Optional[Dict[str, Any]] = None,
                   access: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The per-die extracts for the mirrored dies ``{die: {cfg: mirrored?}}``.

    ``{v, id, dies: {die: {"duty": {"results": {cfg: ...}, "history": {cfg: ...}}, "access": {...}}}, passports:
    {fingerprint: entry}, counts}``.  ``access`` carries an entry only for a die whose access is ``public`` (a
    ``selected`` die's client e-mails never cross; every other mirrored die takes US's default).  A passport entry is
    carried only when its fingerprint appears in a mirrored configuration's result rows or passport file.
    """
    from motor_ai_sim import motor_access as MA
    counts = {"mirrored": 0, "closed": 0, "unattributed": 0, "unreadable": 0, "scrubbed": 0, "unknown_kind": 0,
              "passports_mirrored": 0, "passports_left_out": 0, "access": 0,
              "field3d_mirrored": 0, "field3d_left_out": 0}
    fps: set = set()
    dies: Dict[str, Dict[str, Any]] = {d: {} for d in mirrored}

    doc, bad = _read_json(Path(root) / DUTY_STORE)
    if bad:
        counts["unreadable"] += 1
        doc = None
    if doc is not None and not isinstance(doc, dict):
        counts["unattributed"] += 1
        doc = None
    doc = doc or {}
    results = _cut_block(doc.get("results"), mirrored, counts, fps)
    history = _cut_block(doc.get("history"), mirrored, {"mirrored": 0, "closed": 0, "unattributed": 0, "scrubbed": 0,
                                                          "unknown_kind": 0}, fps)
    for die in dies:
        if die in results or die in history:
            dies[die]["duty"] = {"results": results.get(die, {}), "history": history.get(die, {})}

    for rel in (files or {}):                               # fingerprints named by the mirrored configurations' passports
        if rel.startswith("passports/") and rel.endswith(".json"):
            _collect_fps(_read_json(Path(root) / rel)[0], fps)

    store, bad = _read_json(Path(root) / END_EFFECT_STORE)
    if bad:
        counts["unreadable"] += 1
    passports: Dict[str, Any] = {}
    for fp, entry in (store.items() if isinstance(store, dict) else []):
        if isinstance(entry, dict) and str(fp) in fps:
            passports[str(fp)] = clean_passport(entry, counts)
            counts["passports_mirrored"] += 1
        else:
            counts["passports_left_out"] += 1

    acc_src = access if access is not None else MA.all_die_access()
    for die in dies:
        e = MA.normalize_die_access(acc_src.get(die))
        if e["visibility"] == MA.VIS_PUBLIC:
            dies[die]["access"] = {"visibility": MA.VIS_PUBLIC, "clients": []}
            counts["access"] += 1
    dies = {d: v for d, v in dies.items() if v}
    # Field3D points are a separate store.  Keep the payload numeric/token-only;
    # EXTRACT_VERSION remains 1 so old peers ignore this optional top-level key.
    fdoc, fbad = _read_json(Path(root) / FIELD3D_STORE)
    field3d = {}
    if fbad:
        counts["unreadable"] += 1
    elif fdoc is not None and not isinstance(fdoc, dict):
        counts["unreadable"] += 1
    elif isinstance(fdoc, dict):
        for die, cfgs in fdoc.items():
            m = mirrored.get(str(die))
            if not isinstance(cfgs, dict):
                counts["field3d_left_out"] = counts.get("field3d_left_out", 0) + 1; continue
            for cfg, duties in cfgs.items():
                if not m or not m.get(str(cfg)):
                    counts["field3d_left_out"] += len(duties) if isinstance(duties, dict) else 1
                    continue
                if not isinstance(duties, dict):
                    counts["field3d_left_out"] = counts.get("field3d_left_out", 0) + 1; continue
                for duty, entry in duties.items():
                    if not isinstance(entry, dict) or not name_ok(str(duty)):
                        counts["field3d_left_out"] = counts.get("field3d_left_out", 0) + 1; continue
                    cleaned = clean_field3d(entry, counts)
                    if isinstance(cleaned, dict):
                        field3d.setdefault(str(die), {}).setdefault(str(cfg), {})[str(duty)] = cleaned
                        counts["field3d_mirrored"] += 1
    for die, rows in field3d.items():
        dies.setdefault(die, {})["field3d"] = rows
    # Version 1 peers ignore the new capability; a missing flag means an old
    # producer and must not remove the receiving region's existing 3-D rows.
    body = {"dies": dies, "passports": passports, "field3d": True}
    ident = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    return {"v": EXTRACT_VERSION, "id": ident, **body, "counts": counts}


# ── what leaves EU: the PUBLIC view of the manifest, and the rsync filter ─────
# The full ``build()`` result names the closed dies and files it left out (the local dry-run report prints them).  That list
# must never leave EU: US stores the manifest on disk.  ``public_manifest`` carries COUNTS only, plus an HMAC (peer secret) of
# each excluded die name so that US can find what an earlier hand copy left under its own ``dies/`` without being told a name.

#: Keys of the full manifest that carry names of closed dies / files and never cross.
PRIVATE_MANIFEST_KEYS = ("excluded_dies", "excluded_files", "skipped_unreadable_paths")


def die_hmac(name: str, secret: Optional[str] = None) -> str:
    """HMAC-SHA256 (peer secret) of a die name, hex.  Empty when the channel has no secret (single-region mode)."""
    import hmac
    if secret is None:
        from motor_ai_sim.regions import config as RC
        secret = RC.peer_secret()
    if not secret:
        return ""
    msg = b"excluded-die\n" + str(name).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def public_manifest(manifest: Dict[str, Any], secret: Optional[str] = None) -> Dict[str, Any]:
    """The manifest as the peer may see it: no names of closed dies, files or unreadable paths - counts and HMACs only."""
    out = {k: v for k, v in manifest.items() if k not in PRIVATE_MANIFEST_KEYS}
    dies = manifest.get("excluded_dies") or []
    out["excluded_dies_count"] = len(dies)
    out["excluded_files_count"] = int(manifest.get("excluded_files_total") or len(manifest.get("excluded_files") or []))
    out["excluded_die_hmacs"] = sorted({h for h in (die_hmac(d.get("die", ""), secret) for d in dies
                                                    if isinstance(d, dict)) if h})
    return out


def _filter_escape(name: str) -> str:
    return "".join("\\" + c if c in "*?[\\" else c for c in name)


def rsync_filter_rules(manifest: Dict[str, Any]) -> List[str]:
    """Anchored rsync include rules for EXACTLY the files of the manifest (and their parent directories).  Paired with
    ``exclude = *`` in the module, the module shows nothing else: a closed die's folder is not even listable."""
    rules: List[str] = []
    seen: set = set()
    for rel in sorted((manifest.get("files") or {})):
        parts = rel.split("/")
        for i in range(1, len(parts)):
            d = "/" + "/".join(_filter_escape(x) for x in parts[:i]) + "/"
            if d not in seen:
                seen.add(d)
                rules.append(d)
        rules.append("/" + "/".join(_filter_escape(x) for x in parts))
    return rules


def rsync_filter_path() -> Path:
    import os
    env = (os.environ.get("MOTRES_RSYNC_FILTER_FILE") or "").strip()
    if env:
        return Path(env).expanduser()
    from motor_ai_sim import users as U
    return Path(U._USERS_FILE).parent / "mirror" / "rsync-library.include"


def write_rsync_filter(manifest: Dict[str, Any], path: Optional[Path] = None) -> int:
    """(Re)write the include file the EU rsync module reads (``include from =``) from this manifest, atomically and
    world-readable (the daemon runs as an unprivileged user).  -> the number of rules."""
    import os
    p = Path(path) if path else rsync_filter_path()
    rules = rsync_filter_rules(manifest)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
    header = "# generated from the catalog manifest on every build: exactly the files US may fetch\n"
    tmp.write_text(header + "".join(r + "\n" for r in rules), encoding="utf-8")
    try:
        os.chmod(tmp, 0o644)
    except OSError:
        pass
    os.replace(tmp, p)
    return len(rules)


def diff(source: Dict[str, Any], mirror: Dict[str, Any]) -> Dict[str, List[str]]:
    """What the mirror must fetch / delete to equal the source (both are ``build()`` results)."""
    s, m = source.get("files") or {}, mirror.get("files") or {}
    return {"fetch": sorted(k for k, v in s.items() if (m.get(k) or {}).get("sha256") != v.get("sha256")),
            "delete": sorted(k for k in m if k not in s)}
