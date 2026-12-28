"""One 3-D run on disk, format version 1.

A run is a folder with ``run.json`` (numbers, texts, parts, symmetry), ``mesh.npz``, one ``state_NNN.npz`` per rotor angle, ``mean.npz`` (loss
densities over the period) and ``coil.npz`` (the copper as a body of its own, one whole coil cut into cells).  Units SI.  A quantity that was not calculated is ABSENT; NaN means
"does not exist here".  ``run.json`` is written last and in one step, so a folder without it is not a result.

Two mesh kinds: ``prism`` (triangles of the section times levels along the shaft; cell = slab * triangles + triangle) and ``tet``.
The solves of the older 3-D tab (``<fingerprint>__<fidelity>__magnet_nonlinear.npz/.json``) are read as ``tet`` runs with one state.
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

import numpy as np

FORMAT, VERSION = "static3d-run", 1
MESH, MEAN, COIL, RUN = "mesh.npz", "mean.npz", "coil.npz", "run.json"
#: ``only`` of a run that is its mesh and its winding, with no rotor angle and no number
MESH_ONLY = "mesh"
KINDS = ("air", "stator", "rotor", "magnet", "shaft", "sleeve", "coil", "housing", "other")
#: field name -> components; ``*_corner`` holds one value per corner of every cell (jumps between materials are kept)
VECTORS = ("B", "H", "J")
#: br_left_pct: per cent of its remanence a magnet cell keeps for good (100 = undamaged), the map "Demag" of the 2-D page
STATE_SCALARS = ("demag_el", "demag_margin", "br_left_pct", "temp_c")
MEAN_SCALARS = ("p_iron", "p_magnet", "p_solid")
#: read only: one map of what every solid cell loses, put together from MEAN_SCALARS; the copper is ``coil_p`` on the strips
LOSS = "loss"
#: on the cells of the strips, (coils of the sector, cells): ``coil_B`` (3, coils, cells) in the axes of the machine; ``coil_J`` along the wire, with its uneven part
#: where that was calculated; ``coil_J_eddy`` the uneven part alone; ``coil_p`` what a cell loses over the period, plain resistance and uneven current together
COIL_VECTORS, COIL_STATE, COIL_MEAN = ("coil_B",), ("coil_B", "coil_J", "coil_J_eddy"), ("coil_p",)
#: names whose value is a torque: only the energy method may stand behind them (Maxwell stress on this gap field read
#: 37 % too much under load, config/end_effect_3d.json; the winding functional dW_T/dtheta is not a torque, torque3d.py)
TORQUES = ("torque_Nm", "torque_mean_Nm", "torque_ripple_pct")


class FormatError(ValueError):
    """The run breaks a rule of the format; the message says which."""


def finite(o: Any) -> Any:
    """``o`` as plain JSON values; a number that is not finite becomes ``None`` (absent), never a zero."""
    if isinstance(o, Mapping):
        return {str(k): finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, np.ndarray)):
        return [finite(v) for v in (o.tolist() if isinstance(o, np.ndarray) else o)]
    if isinstance(o, (bool, np.bool_)):
        return bool(o)
    if isinstance(o, (int, np.integer)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return float(o) if math.isfinite(float(o)) else None
    return o if o is None or isinstance(o, str) else str(o)


def write_json(path: Path, doc: Any) -> None:
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    tmp.write_text(json.dumps(finite(doc), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def save_npz(path: Path, arrays: Mapping[str, np.ndarray]) -> None:
    tmp = path.with_name("%s.%d.tmp.npz" % (path.stem, os.getpid()))
    np.savez(tmp, **arrays)
    os.replace(tmp, path)


def _f4(a: Any) -> np.ndarray:
    return np.asarray(a, dtype=np.float32)


# ── checks ──

def check_symmetry(sym: Mapping[str, Any]) -> Dict[str, Any]:
    copies = [dict(rot_deg=float(c.get("rot_deg", 0.0)), mirror_z=bool(c.get("mirror_z", False)), sign=int(c.get("sign", 1))) for c in sym.get("copies") or [{}]]
    if any(c["sign"] not in (1, -1) for c in copies):
        raise FormatError("symmetry: the sign of a copy is 1 or -1")
    if copies[0] != {"rot_deg": 0.0, "mirror_z": False, "sign": 1}:
        raise FormatError("symmetry: the first copy is the solved body itself")
    return {"sector_deg": float(sym.get("sector_deg", 360.0)), "antiperiodic": bool(sym.get("antiperiodic", False)),
            "half_length": bool(sym.get("half_length", False)), "copies": copies}


def sector_copies(n_sectors: int, sector_deg: float, antiperiodic: bool, half_length: bool) -> List[Dict[str, Any]]:
    """Every body that makes the whole machine out of one sector (and one half of its length)."""
    out = [{"rot_deg": float(k * sector_deg), "mirror_z": False, "sign": -1 if antiperiodic and k % 2 else 1} for k in range(max(int(n_sectors), 1))]
    return out + ([dict(c, mirror_z=True) for c in out] if half_length else [])


def check_regions(regions: Sequence[Mapping[str, Any]], used: Iterable[int]) -> List[Dict[str, Any]]:
    out = []
    for r in regions:
        if r.get("kind") not in KINDS:
            raise FormatError("part %r: kind must be one of %s" % (r.get("name"), ", ".join(KINDS)))
        out.append({**r, "id": int(r["id"]), "name": str(r["name"])})
    known = {r["id"] for r in out}
    if len(known) != len(out):
        raise FormatError("two parts have the same number")
    missing = sorted(set(int(u) for u in used) - known)
    if missing:
        raise FormatError("the mesh has cells of part %s, which is not in the list of parts" % missing)
    return out


def check_number(name: str, value: Any, method: Optional[str]) -> Dict[str, Any]:
    v = float(value)
    if not math.isfinite(v):
        raise FormatError("%s is not a finite number; leave it out" % name)
    if name in TORQUES and str(method or "").lower() != "energy":
        raise FormatError("%s: only the energy method is accepted (got %r); Maxwell stress on the 3-D gap field is not a torque here" % (name, method))
    return {"value": v, **({"method": str(method)} if method else {})}


def check_period(doc: Mapping[str, Any]) -> None:
    """A run over a period has all the rotor angles it was asked for, and every curve a value at each of them."""
    n = int((doc.get("settings") or {}).get("n_angles") or 0)
    if doc.get("solve_type") != "period" or not n or doc.get("only") == MESH_ONLY:
        return
    have, curves = len(doc.get("states") or []), {k: len(v) for k, v in (doc.get("series") or {}).items()}
    if have != n or any(v != n for v in curves.values()):
        raise FormatError("a period of %d rotor angles is not complete: %d of them%s" % (n, have, "".join(", %s %d" % q for q in sorted(curves.items()))))


def check_whole(folder: Path, doc: Mapping[str, Any]) -> None:
    """Only a run that came to its end is a result: every file it names is there, as long as it was written, and no rotor angle is missing."""
    if doc.get("status") != "done":
        raise FormatError("%s did not come to its end" % folder.name)
    files = doc.get("files") or {}
    named = [MESH, *(s.get("file") for s in doc.get("states") or [] if s.get("fields")), *([(doc.get("mean") or {}).get("file")] if doc.get("mean") else []),
             *([COIL] if doc.get("coils") else [])]
    lost = sorted({str(f) for f in named if f not in files} | {f for f, v in files.items() if not (folder / f).is_file() or (folder / f).stat().st_size != v.get("bytes")})
    if lost:
        raise FormatError("%s: missing or cut off: %s" % (folder.name, ", ".join(lost)))
    check_period(doc)


# ── writer ──

class RunWriter:
    """What a solver hands its result to.  Every array is checked against the mesh when it arrives."""

    def __init__(self, folder: Path, head: Mapping[str, Any]):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.doc: Dict[str, Any] = {"format": FORMAT, "format_version": VERSION, **dict(head), "states": [], "numbers": {}, "series": {}, "warnings": [],
                                    "coils": [], "solver": {}}
        self.cells = self.corners = 0
        self.n_coils = self.pieces = 0
        self.volume: Optional[np.ndarray] = None
        self.margin: Optional[np.ndarray] = None                 # the smallest one of every cell over the rotor angles
        self.clock = [time.perf_counter()]                       # the start, then the end of every rotor angle: the next estimate stands on it
        self.took: Optional[Dict[str, Any]] = None               # the same from a solver that writes its angles all at once

    def _mesh(self, kind: str, arrays: Dict[str, np.ndarray], part: np.ndarray, regions: Any, symmetry: Any, extra: Dict[str, Any]) -> None:
        self.doc["regions"] = check_regions(regions, np.unique(part))
        self.doc["symmetry"] = check_symmetry(symmetry)
        self.cells, self.corners = int(part.size), 6 if kind == "prism" else 4
        save_npz(self.folder / MESH, arrays)
        self.doc["mesh"] = {"kind": kind, "cells": self.cells, **extra}

    def mesh_prism(self, p2, t2, z, material, regions, symmetry, unknowns: Optional[int] = None) -> None:
        p2, t2, z, material = np.asarray(p2, float), np.asarray(t2, np.int32), np.asarray(z, float), np.asarray(material, np.int16)
        if p2.shape[0] != 2 or t2.shape[0] != 3 or material.shape != (z.size - 1, t2.shape[1]):
            raise FormatError("prism mesh: p2 (2, V), t2 (3, T), z (S+1), material (S, T)")
        if np.any(np.diff(z) <= 0):
            raise FormatError("the levels along the shaft must grow")
        a, b, c = (p2[:, t2[i]] for i in range(3))
        self.volume = np.outer(np.diff(z), 0.5 * np.abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))).ravel()
        self._mesh("prism", {"p2": p2, "t2": t2, "z": z, "material": material}, material, regions, symmetry,
                   {"points": int(p2.shape[1] * z.size), "unknowns": unknowns, "levels_mm": [float(v) * 1e3 for v in z]})

    def mesh_tet(self, p, t, cell_region, regions, symmetry, unknowns: Optional[int] = None) -> None:
        p, t, cell_region = np.asarray(p, float), np.asarray(t, np.int32), np.asarray(cell_region, np.int16)
        if p.shape[0] != 3 or t.shape[0] != 4 or cell_region.shape != (t.shape[1],):
            raise FormatError("tetrahedra: p (3, N), t (4, E), cell_region (E)")
        e = p[:, t[1:]] - p[:, t[:1]]                            # (3, 3, E): three edges of every cell
        self.volume = np.abs(np.einsum("ik,ik->k", e[:, 0], np.cross(e[:, 1], e[:, 2], axis=0))) / 6.0
        self._mesh("tet", {"p": p, "t": t, "cell_region": cell_region}, cell_region, regions, symmetry, {"points": int(p.shape[1]), "unknowns": unknowns})

    def coil(self, x, coils: Sequence[Mapping[str, Any]], turn=None, layer=None, strip=None, part=None, across=None, thick=None, volume=None, faces=None) -> None:
        """``x`` (3, 8, K) m: the pieces of one whole coil (both ends), along the wire; corners 0 to 3 = upper inner, upper outer, lower outer, lower inner edge of the
        strip where the piece starts, 4 to 7 the same where it ends.  ``coils``: the coils of the solved sector (angle, phase, sense, path).  Per piece: number of the
        ``turn``, ``layer`` and ``strip`` of the layer; ``part`` 0 in the slot, 1 end turn, 3 lead; ``across`` from the tooth outward and ``thick`` from the yoke to the gap;
        ``volume`` m3, so that the watts are sum(coil_p * volume); ``faces``: those on the surface of the strip, bit 0 start, 1 end, 2 upper, 3 outer, 4 lower, 5 inner."""
        x = _f4(x)
        if x.ndim != 3 or x.shape[:2] != (3, 8):
            raise FormatError("coil: x (3, 8, K)")
        self.pieces, self.n_coils = int(x.shape[2]), len(coils)
        z = np.zeros(self.pieces, np.int16)
        got = {"turn": np.asarray(z if turn is None else turn, np.int16), "layer": np.asarray(z if layer is None else layer, np.int16),
               "strip": np.asarray(z if strip is None else strip, np.int16), "part": np.asarray(z if part is None else part, np.int8),
               **{k: np.asarray(v, t) for k, v, t in (("across", across, np.int8), ("thick", thick, np.int8), ("volume", volume, np.float32), ("faces", faces, np.uint8)) if v is not None}}
        bad = {k: v.shape for k, v in got.items() if v.shape != (self.pieces,)}
        if bad:
            raise FormatError("coil: one value for each of the %d pieces: %s" % (self.pieces, bad))
        save_npz(self.folder / COIL, {"x": x, **got})
        self.doc["coils"] = [{"rot_deg": float(c.get("rot_deg", 0.0)), "phase": str(c.get("phase", "")), "sense": int(c.get("sense", 1)), "path": int(c.get("path", 1))} for c in coils]

    def _fields(self, arrays: Mapping[str, Any], allowed: Sequence[str]) -> Dict[str, np.ndarray]:
        out = {}
        for k, v in arrays.items():
            if v is None:
                continue
            if k not in allowed:
                raise FormatError("unknown field %r" % k)
            a = _f4(v)
            base, corner = (k[:-7], True) if k.endswith("_corner") else (k, False)
            want = (((3,) if base in VECTORS or base in COIL_VECTORS else ()) + ((self.n_coils, self.pieces) if base.startswith("coil_") else (self.cells,))
                    + ((self.corners,) if corner else ()))
            if a.shape != want:
                raise FormatError("%s has shape %s, the mesh needs %s" % (k, a.shape, want))
            out[k] = a
        return out

    def state(self, theta_deg: float, *, electrical_deg: Optional[float] = None, currents: Optional[Mapping[str, float]] = None, fields: bool = True, **arrays: Any) -> None:
        if not self.cells:
            raise FormatError("the mesh comes before the fields")
        name = "state_%03d.npz" % len(self.doc["states"])
        got = self._fields(arrays, [*VECTORS, *(v + "_corner" for v in VECTORS), *STATE_SCALARS, *COIL_STATE])
        if "demag_margin" in got:
            self.margin = got["demag_margin"] if self.margin is None else np.fmin(self.margin, got["demag_margin"])
        row = {"theta_deg": float(theta_deg), "electrical_deg": electrical_deg, "current_A": dict(currents or {}), "fields": bool(fields and got)}
        if row["fields"]:
            save_npz(self.folder / name, got)
            row.update(file=name, names=sorted(got))
        self.doc["states"].append(row)
        self.clock.append(time.perf_counter())

    def mean(self, **arrays: Any) -> None:
        got = self._fields(arrays, [*MEAN_SCALARS, *COIL_MEAN])
        if got:
            save_npz(self.folder / MEAN, got)
            self.doc["mean"] = {"file": MEAN, "names": sorted(got)}

    def number(self, name: str, value: Any, method: Optional[str] = None) -> None:
        self.doc["numbers"][str(name)] = check_number(str(name), value, method)

    def series(self, name: str, values: Sequence[float], method: Optional[str] = None) -> None:
        if name == "torque_Nm" and str(method or "").lower() != "energy":
            raise FormatError("torque over the period: only the energy method is accepted")
        self.doc["series"][str(name)] = [float(v) for v in values]

    def solver(self, name: str, version: str = "", formulation: str = "", **more: Any) -> None:
        self.doc["solver"].update({"name": name, "version": version, "formulation": formulation, **more})

    def timing(self, first_s: float, next_s: Optional[float], states: int) -> None:
        """For a solver whose rotor angles are not written one after the other as they are solved: seconds of the first angle with everything that is done once,
        seconds of every further one, how many were solved."""
        self.took = {"first_s": round(float(first_s), 1), "next_s": None if next_s is None else round(float(next_s), 1), "states": int(states)}

    def warning(self, text: str) -> None:
        self.doc["warnings"].append(str(text))

    def finish(self, **more: Any) -> Dict[str, Any]:
        alone = self.doc.get("only") == MESH_ONLY
        if not self.cells or not (self.doc["states"] or alone):
            raise FormatError("a run has a mesh and at least one rotor angle")
        check_period(self.doc)
        known = np.isfinite(self.margin) if self.margin is not None else np.zeros(1, bool)
        if known.any():
            self.number("demag_margin_min_T", self.margin[known].min())
            self.number("demag_volume_pct", 100.0 * self.volume[known & (self.margin < 0.0)].sum() / self.volume[known].sum())
        t = np.diff(self.clock)
        self.doc["timing"] = self.took if self.took or not t.size else {"first_s": round(float(t[0]), 1), "next_s": round(float(t[1:].mean()), 1) if t.size > 1 else None, "states": int(t.size)}
        self.doc.update(more, status="done", finished_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        files={p.name: {"bytes": p.stat().st_size} for p in sorted(self.folder.glob("*.npz")) if ".tmp" not in p.name})
        write_json(self.folder / RUN, self.doc)
        return self.doc


# ── reader ──

class Run:
    """A finished run, read lazily."""

    def __init__(self, folder: Path, doc: Dict[str, Any]):
        self.folder, self.doc = Path(folder), doc

    @property
    def id(self) -> str:
        return str(self.doc.get("run_id") or self.folder.name)

    @classmethod
    def open(cls, folder: Path) -> "Run":
        folder = Path(folder)
        doc = json.loads((folder / RUN).read_text(encoding="utf-8"))
        if doc.get("format") != FORMAT or int(doc.get("format_version") or 0) > VERSION:
            raise FormatError("%s is not a 3-D run this version can read" % folder.name)
        check_whole(folder, doc)
        return cls(folder, doc)

    def _npz(self, name: str):
        return np.load(self.folder / name, allow_pickle=False)

    def mesh(self) -> Dict[str, np.ndarray]:
        with self._npz(MESH) as d:
            return {k: d[k] for k in d.files}

    def has_coil(self) -> bool:
        return bool(self.doc.get("coils")) and (self.folder / COIL).is_file()

    def coil(self) -> Dict[str, np.ndarray]:
        with self._npz(COIL) as d:
            return {k: d[k] for k in d.files}

    def fields(self, state: int) -> List[str]:
        """Everything that can be drawn at this rotor angle: its fields, and with them the loss densities, which belong to the period.  Nothing at an angle
        that is there for its numbers alone."""
        rows = self.doc.get("states") or []
        if not (0 <= state < len(rows) and rows[state].get("fields")):
            return []
        got = list(rows[state].get("names") or [])
        mean = set((self.doc.get("mean") or {}).get("names") or [])
        return sorted(set(got) | mean | ({LOSS} if mean & set(MEAN_SCALARS) else set()))

    def field(self, state: int, name: str) -> np.ndarray:
        mean = self.doc.get("mean") or {}
        if name == LOSS and name in self.fields(state):
            parts = np.stack([self.field(state, k) for k in MEAN_SCALARS if k in mean["names"]])
            return np.where(np.isfinite(parts).any(0), np.nansum(parts, 0), np.nan).astype(np.float32)
        file = mean.get("file") if name in (mean.get("names") or []) else (self.doc["states"][state].get("file") if name in self.fields(state) else None)
        if not file:
            raise KeyError(name)
        with self._npz(str(file)) as d:
            return d[name]


# ── the solves of the older tab ──

def kind_of(name: str) -> str:
    """The kind of a part from the name the mesh builder gives it."""
    head = name.split("_")[0].lower()
    return {"coil": "coil", "copper": "coil", "winding": "coil"}.get(head, head if head in KINDS else "other")


OLD = "old-"


class OldRun(Run):
    """``<fingerprint>__<fidelity>__<kind>.npz`` with its JSON, shown as a run with one state and no current."""

    def __init__(self, npz: Path, meta: Dict[str, Any]):
        self.npz, self.meta = Path(npz), meta
        solve = meta.get("solve") or {}
        mm = meta.get("mesh_meta") or {}
        sector = float(mm.get("sector_deg") or 360.0)
        anti = bool(mm.get("antiperiodic"))
        doc = {"format": FORMAT, "format_version": VERSION, "run_id": OLD + npz.stem, "status": "done", "older": True, "preset": str(meta.get("fidelity") or ""),
               "solve_type": "no_load", "created_utc": meta.get("solved_utc"), "finished_utc": meta.get("solved_utc"),
               "geometry_fp": meta.get("fingerprint"), "materials": meta.get("materials") or {}, "materials_mode": meta.get("materials_mode"),
               "regions": [{"id": int(i), "name": str(n), "kind": kind_of(str(n))} for n, i in sorted((meta.get("names") or {}).items(), key=lambda x: int(x[1]))],
               "symmetry": check_symmetry({"sector_deg": sector, "antiperiodic": anti, "half_length": True, "copies": sector_copies(round(360.0 / sector), sector, anti, True)}),
               "settings": {"solve_type": "no_load", "element_order": solve.get("element_order")}, "numbers": {}, "series": {}, "coils": [], "warnings": [],
               "states": [{"file": npz.name, "fields": True, "theta_deg": 0.0, "current_A": {}, "names": ["B", "demag_el"]}],
               "solver": {"name": "static3d", "formulation": solve.get("formulation"), "wall_s": solve.get("wall_s") or meta.get("wall_s"),
                          "converged": solve.get("picard_converged"), "residual": solve.get("picard_residual"), "tol": solve.get("picard_tol")},
               "mesh": {"kind": "tet", "cells": solve.get("tets"), "points": solve.get("nodes"), "unknowns": solve.get("ndofs")}}
        spill = (meta.get("spill") or {}).get("k_flux_self")
        if isinstance(spill, (int, float)) and math.isfinite(spill):
            doc["numbers"]["gap_spill"] = {"value": float(spill)}
        super().__init__(npz.parent, doc)

    @classmethod
    def read(cls, npz: Path) -> "OldRun":
        return cls(npz, json.loads(npz.with_suffix(".json").read_text(encoding="utf-8")))

    def _npz(self, name: str):
        return np.load(self.npz, allow_pickle=False)

    def mesh(self) -> Dict[str, np.ndarray]:
        with self._npz("") as d:
            return {k: d[k] for k in ("p", "t", "cell_region")}
