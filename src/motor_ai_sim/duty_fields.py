"""Per-duty FIELDS — every duty's own maps, not only the last solve's.

WHY THIS EXISTS (2026-09-09).  The user asked for the solved FIELDS to be kept,
all of them: *"let's save all the simulation fields — electromagnetic,
thermal, and mechanical alike"*.  A configuration has several
duties and the report must show each duty's maps SIDE BY SIDE; today every field
lives in exactly one place per MACHINE —

  * ``routes.simulation._transient_field_snap`` + ``config/.last_transient_field.pkl``
    (measured on the live CIANO10 200 opt: 1.39 MB),
  * ``routes.thermal._LAST`` + ``config/.last_thermal.pkl``          (1.44 MB),
  * ``routes.mechanical._LAST`` + ``config/.last_mechanical.pkl``    (4.00 MB),

— 6.8 MB that the NEXT solve overwrites.  So a report of a four-duty
configuration could draw one duty's temperature map and had to say so in the
caption.  ``motor_ai_sim.duty_results`` already fixed the SCALAR half of exactly
this problem (a compact row per (die, configuration, duty, kind)); this module is
its array half, and mirrors it deliberately: same context resolution
(``.family_context.json`` read directly, never through the catalog router), same
"a persist failure never fails a solve" rule, same atomic tmp + ``os.replace``.

WHERE IT LIVES.  Under the run sidecars' own root — ``<die>/runs/<cfg>/`` — as::

    config/dies/<die>/runs/<configuration>/<duty-stem>/fields/<kind>.npz

The duty stem is ``routes.family._run_stem``'s (the Latin run of the name plus 8
hex of its sha1), so a duty called ``пик`` gets a folder, and the Cyrillic-С trap
of 2026-09-01 ('30C' vs '30С') cannot make two duties share one.  Living inside
``runs/<configuration>/`` is not a detail: ``family._refile_config_runs`` moves
that whole folder when a configuration is renamed or duplicated, so the fields
follow the machine for free.

WHAT IS KEPT — exactly what the report's map builders read, and nothing else.
``report._em_maps`` / ``_thermal_map`` / ``_mech_map`` consume a mesh plus one
value array per picture; anything else in those payloads (per-step series, the
mode shapes, the contact histories, the eddy J field) belongs to the tab that
computed it and stays in its own pickle.

  ``em``           vertices, triangles, tags, |B| and (since 2026-10-26) Bx, By
                   per element, cycle-averaged
                   loss density per element, demag coefficient per element (when
                   the run carried one), A_z per node (when present);
  ``thermal``      vertices, triangles, domain_per_tri, temperature_per_node,
                   heat_flux_per_tri, part names (in ``meta``);
  ``rotor_stress`` vertices, triangles, the per-part tag array, von Mises /
                   max-principal / safety factor per element, displacement per
                   node, and the contact segments per pair while they are cheap
                   — the PRIMARY case only, which is the one the map draws.

SIZE DISCIPLINE, and it is measured, not hoped for.  Geometry is stored float32
/ int32 and values float32 — a colour map does not need float64 — and one file
per (duty, kind), so a re-solve REPLACES rather than accumulates.  MEASURED on the live
machine's own three stores — CIANO10 200 opt / L180 gen / 'peak 0.5x9 mm',
2026-09-09, packed straight out of the three pickles above::

    em            314 949 B      (out of a 1 386 037 B pickle)
    thermal       317 360 B      (out of a 1 435 781 B pickle)
    rotor_stress  317 943 B      (out of a 3 999 682 B pickle)
    -----------------------------------------------------------
    one duty      950 252 B  ≈ 0.91 MB   out of 6 821 500 B  ≈ 6.8 MB

so the ~2 MB ceiling holds with room to spare on a 200 mm machine meshed for a
contact solve, and eight duties of it cost about what ONE machine-level snapshot
costs today.  ``python -m pytest tests/test_duty_fields.py -q -s`` prints the
same three numbers for the 30 mm fixture, so the claim is re-measured on every
run rather than quoted from here.

A duty deleted from the catalogue takes its folder with it (``drop``, called from
``routes.family.delete_duty``), which is what stops a machine with a long history
of renamed duties from growing a graveyard.

NOTHING HERE MAY FAIL A SOLVE.  Every public function swallows its own errors and
returns a falsy answer, exactly as ``duty_results`` does: a six-minute coupled run
that produced a real answer must not be reported as failed because a numpy file
was locked by a virus scanner.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

#: What a duty may carry a field for, in report order.
KINDS: Tuple[str, ...] = ("em", "thermal", "rotor_stress", "modes")

VERSION = 1

#: Contact segments are a convenience, not a map: they are kept only while they
#: are small.  4 numbers per segment, 40 000 segments = 640 kB in float32, which
#: is already more than the stress field itself — beyond this they are dropped
#: and the report draws the map without them.
_CONTACT_MAX_SEGMENTS = 20000


# ---------------------------------------------------------------------------
# Where it lives
# ---------------------------------------------------------------------------


def _config_dir() -> Path:
    """The folder the sidecar stores sit in — derived exactly as
    ``duty_results._config_dir`` derives it, so the test sandbox's redirect
    (``MOTOR_AI_SIM_CONFIG``) carries this store with it."""
    try:
        # Stage 1: the caller's WORKSPACE, which with none set is
        # ``Path(DEFAULT_CONFIG_PATH).parent`` — the old expression exactly.
        from motor_ai_sim.workspace import root as _ws_root
        return Path(str(_ws_root()))
    except Exception:                                       # noqa: BLE001
        return Path(__file__).resolve().parents[2] / "config"


def _family() -> Any:
    """``routes.family`` IF it is already imported — never an import of it.

    This module is called from the tail of three solve routes and must not drag
    the catalog router (and its FastAPI surface) in.  When the router IS loaded
    — the running backend, and every test that drives the API — its ``_DIES_DIR``
    and ``_run_stem`` are the authority, so a suite that redirects the catalogue
    to a throwaway tree redirects these files with it.
    """
    return sys.modules.get("motor_ai_sim.routes.family")


def _dies_dir() -> Path:
    fam = _family()
    root = getattr(fam, "_DIES_DIR", None) if fam is not None else None
    return Path(str(root)) if root else (_config_dir() / "dies")


def _duty_stem(duty: str) -> str:
    """The duty's folder name.  ``family._run_stem`` when it is loaded, and a
    byte-identical copy of it otherwise — the same duty name must always map to
    the same folder, or a rename/delete could never find what it wrote."""
    fam = _family()
    fn = getattr(fam, "_run_stem", None) if fam is not None else None
    if callable(fn):
        try:
            return str(fn(duty))
        except Exception:                                   # noqa: BLE001
            pass
    import hashlib
    raw = str(duty)
    ascii_part = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_")[:40]
    h = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{ascii_part}-{h}" if ascii_part else f"duty-{h}"


def fields_dir(die: str, cfg: str, duty: str, *,
               root: Optional[Any] = None) -> Path:
    """``<die>/runs/<configuration>/<duty-stem>/fields`` — created on demand.

    Ordinary callers write to their own workspace. A verified administrator
    writes fields for a shared catalog definition beside that shared motor;
    a workspace-only legacy motor must be migrated before its fields can be
    promoted, so a partial shared copy is never created.

    ``root`` names a DIFFERENT dies directory for this one call — the seam
    :mod:`motor_ai_sim.duty_refile` files a sandboxed run's fields through
    (2026-09-16).  A process whose ``MOTOR_AI_SIM_CONFIG`` points at a temp
    directory still has to be able to write one duty's maps into the real
    catalogue, and a module-global monkeypatch to do it would be a race with
    every other caller.  ``None`` — the only value a solve route ever passes —
    is the workspace, exactly as before.
    """
    if root:
        base = Path(str(root))
    else:
        base = _dies_dir()
        try:
            from motor_ai_sim import workspace as _ws
        except Exception:                               # noqa: BLE001
            _ws = None
        _take = _ws.take_dies_dir() if _ws is not None else None
        if _take is not None and (_take / str(die) / "die.yaml").is_file():
            base = _take                                    # the holder's working copy of the die: his fields land beside it, not in the shared catalogue
        elif (_ws is not None and _ws.is_verified_admin_request()
                and _ws.write_layer() == _ws.LAYER_PUBLISHED):
            raise ValueError(
                "admin field saves target the shared catalog; published-layer field saves are unsupported")
        elif _ws is not None and _ws.is_verified_admin_request():
            # Do not silently fall back to the workspace when an admin's
            # shared destination is unavailable; that would split fields from
            # the shared definition the solver just used.
            shared = Path(str(_ws.shared_root())) / "dies"
            shared_die = shared / str(die)
            own_die = _dies_dir() / str(die)
            if not (shared_die / "die.yaml").is_file() and (own_die / "die.yaml").is_file():
                raise ValueError(
                    f"{die!r} is workspace-only; migrate the complete motor before saving fields")
            base = shared
    return (base / str(die) / "runs" / str(cfg)
            / _duty_stem(duty) / "fields")


#: The duty's settled warm state (the catalog copy, owner 2026-10-31) — not a
#: report map, so not in ``KINDS``; ``warm_library.catalog_candidates`` finds it.
WARM_FILE = "warm.npz"


def warm_path(die: str, cfg: str, duty: str, *,
              root: Optional[Any] = None) -> Path:
    """Where the duty's warm state is WRITTEN: ``fields_dir(...) / warm.npz``
    (the writers' layer, like :func:`save` — never the read-through one)."""
    return fields_dir(die, cfg, duty, root=root) / WARM_FILE


def _runs_roots(die: str, cfg: str) -> List[Path]:
    """Every folder a stored field may be read from, caller-preferred first.

    Ordinary callers read workspace-first. Verified administrators read the
    shared catalog first, with their own workspace as a legacy fallback. One
    list, used by :func:`load`, :func:`have` and nothing else — the writers
    keep pointing at the caller-preferred layer by construction.
    """
    own = _dies_dir() / str(die) / "runs" / str(cfg)
    roots = [own]
    try:
        from motor_ai_sim import workspace as _ws
        if _ws.layering():
            if _ws.is_verified_admin_request():
                shared = Path(str(_ws.shared_root())) / "dies" / str(die) / "runs" / str(cfg)
                roots = [shared]
                if own != shared:
                    roots.append(own)
            # The holder's own fields first, the catalogue's below.  For ANY
            # caller with a take layer — an agent account as well as an admin
            # (2026-12-21): ``fields_dir`` writes there for both, and an agent's
            # coupled run in a take filed its maps where its reads never looked.
            _take = _ws.take_dies_dir()
            if _take is not None and (_take / str(die) / "die.yaml").is_file():
                roots.insert(0, _take / str(die) / "runs" / str(cfg))
            from motor_ai_sim.motor_access import read_through_allowed
            src = _ws.source_die_dir(str(die))
            if src is not None and read_through_allowed(str(die), str(cfg)):
                p = Path(str(src)) / "runs" / str(cfg)
                if p not in roots:
                    roots.append(p)
    except Exception:                                       # noqa: BLE001
        pass
    return roots


def field_path(die: str, cfg: str, duty: str, kind: str) -> Path:
    """The file read from the caller-preferred layer, then its fallback."""
    roots = _runs_roots(die, cfg)
    p = roots[0] / _duty_stem(duty) / "fields" / f"{kind}.npz"
    if p.is_file():
        return p
    for root in roots[1:]:
        q = root / _duty_stem(duty) / "fields" / f"{kind}.npz"
        if q.is_file():
            return q
    return p


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Array coercion
# ---------------------------------------------------------------------------
# float32 / int32 on the way IN, so the size claim above is a property of the
# store and not of the caller's dtype.


def _f32(v: Any) -> Optional[Any]:
    try:
        import numpy as np
        a = np.asarray(v, dtype=np.float32)
        return a if a.size else None
    except Exception:                                       # noqa: BLE001
        return None


def _i32(v: Any) -> Optional[Any]:
    try:
        import numpy as np
        a = np.asarray(v, dtype=np.int32)
        return a if a.size else None
    except Exception:                                       # noqa: BLE001
        return None


def _num(v: Any) -> Optional[float]:
    try:
        if v is None or isinstance(v, bool):
            return None
        f = float(v)
        return None if (f != f or f in (float("inf"), float("-inf"))) else f
    except (TypeError, ValueError):
        return None


def _point(src: Any, keys) -> Dict[str, Any]:
    """The operating point as numbers — without it a map cannot be checked
    against the duty it claims to describe."""
    if not isinstance(src, dict):
        return {}
    out: Dict[str, Any] = {}
    for k in keys:
        n = _num(src.get(k))
        if n is not None:
            out[k] = n
    return out


# ---------------------------------------------------------------------------
# The packers — one per kind, each reading the store the tab already keeps
# ---------------------------------------------------------------------------


def _pack_rings(rings: Any, domains: Any = None) -> Dict[str, Any]:
    """Part outlines (rings of [x, y] points) as three flat arrays: ``outline_xy`` (N, 2), ``outline_len`` (rings,), and
    ``outline_domain`` (rings,) when each ring belongs to a domain.  Empty dict when there is nothing usable.

    Stored with the field (2026-10-26) so the read-only viewer draws the SAME outlines the live tab drew, instead of
    re-deriving them from the mesh (which cannot tell a sector seam from a part boundary).
    """
    try:
        import numpy as np
        pts: List[Any] = []
        lens: List[int] = []
        doms: List[int] = []
        for k, ring in enumerate(rings or []):
            a = np.asarray(ring, dtype=float)
            if a.ndim != 2 or a.shape[1] != 2 or a.shape[0] < 2:
                continue
            pts.append(a)
            lens.append(int(a.shape[0]))
            if domains is not None:
                doms.append(int(domains[k]))
        if not pts or len(pts) > 80000:
            return {}
        out = {"outline_xy": _f32(np.vstack(pts)), "outline_len": _i32(lens)}
        if domains is not None:
            out["outline_domain"] = _i32(doms)
        return {k: v for k, v in out.items() if v is not None}
    except Exception:                                       # noqa: BLE001
        return {}


def unpack_rings(arrays: Dict[str, Any]) -> List[Any]:
    """The inverse of :func:`_pack_rings`: ``[ring, ...]`` (each ring ``[[x, y], ...]``), plus ``domains`` kept aside."""
    import numpy as np
    xy, ln = arrays.get("outline_xy"), arrays.get("outline_len")
    if xy is None or ln is None:
        return []
    out, i = [], 0
    for n in np.asarray(ln, dtype=int).tolist():
        out.append(np.asarray(xy[i:i + n], dtype=float).tolist())
        i += n
    return out


def pack_em(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One ``_transient_field_snap`` entry → the arrays the |B| / loss / demag
    maps are drawn from.

    ``Bx``/``By`` are stored as |B| (what the report draws) AND, since
    2026-10-26, as the two components ``bx_per_tri``/``by_per_tri``: the rotor
    mechanics now reads the air-gap Maxwell stress off this record (the
    magnetic pull), and that needs the direction.  ``P_mm`` is (2, n) in millimetres and ``T`` is (3, m) —
    kept in the solver's own orientation, which ``report._as_xy`` already
    detects, so nothing is transposed twice.
    """
    if not isinstance(entry, dict):
        return None
    try:
        import numpy as np
        fld = entry.get("field") if isinstance(entry.get("field"), dict) else entry
        scal = entry.get("scalars") if isinstance(entry.get("scalars"), dict) else {}
        meta_in = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
        p = _f32(fld.get("P_mm") if fld.get("P_mm") is not None
                 else fld.get("vertices"))
        t = _i32(fld.get("T") if fld.get("T") is not None
                 else fld.get("triangles"))
        if p is None or t is None:
            return None
        arrays: Dict[str, Any] = {"vertices": p, "triangles": t}
        tags = _i32(fld.get("tags") if fld.get("tags") is not None
                    else fld.get("domain_per_tri"))
        if tags is not None:
            arrays["tags"] = tags
        bx, by = fld.get("Bx"), fld.get("By")
        if bx is not None and by is not None:
            arrays["b_mag_per_tri"] = _f32(np.hypot(np.asarray(bx, float),
                                                    np.asarray(by, float)))
            # …and the COMPONENTS (2026-10-26): the rotor mechanics reads the
            # Maxwell stress of the air-gap field off this record (the
            # magnetic pull, ``simulation.mechanical.magnetic_pull``), and
            # |B| has no direction.  Records written before this line carry
            # only |B| and A_z; the reader rebuilds B = curl A from those.
            arrays["bx_per_tri"] = _f32(bx)
            arrays["by_per_tri"] = _f32(by)
        elif fld.get("Bmag_per_tri") is not None:
            arrays["b_mag_per_tri"] = _f32(fld.get("Bmag_per_tri"))
        ld = _f32(fld.get("loss_dens"))
        if ld is not None:
            arrays["loss_dens_per_tri"] = ld
        dc = scal.get("demag_coef_per_tri")
        if dc is None:
            dc = fld.get("demag_coef_per_tri")
        dc = _f32(dc)
        if dc is not None:
            arrays["demag_coef_per_tri"] = dc
        az = _f32(fld.get("A") if fld.get("A") is not None
                  else fld.get("A_z_per_node"))
        if az is not None:
            arrays["a_z_per_node"] = az
        # The AIR AROUND THE ROTOR on every frame of the settled window
        # (2026-10-26, review F1 of the magnetic pull): the pull is an
        # envelope over these frames, not over the one instant above.
        pf = fld.get("pull_frames") if isinstance(fld.get("pull_frames"),
                                                  dict) else None
        pull_frames_meta = None
        if pf and pf.get("bx") is not None and pf.get("elem") is not None:
            arrays["pull_frames_elem"] = _i32(pf.get("elem"))
            arrays["pull_frames_bx"] = _f32(pf.get("bx"))
            arrays["pull_frames_by"] = _f32(pf.get("by"))
            arrays["pull_frames_rotor_angle_deg"] = _f32(
                pf.get("rotor_angle_deg"))
            arrays["pull_frames_time_s"] = _f32(pf.get("time_s"))
            if pf.get("b2max") is not None:
                arrays["pull_frames_b2max"] = _f32(pf.get("b2max"))
            pull_frames_meta = {
                "n": int(np.asarray(pf["bx"]).shape[0]),
                "n_window": int(pf.get("n_window")
                                or np.asarray(pf["bx"]).shape[0]),
                "last_kept": (bool(pf["last_kept"])
                              if pf.get("last_kept") is not None else None),
                "n_elements": int(np.asarray(pf["elem"]).size),
                "stride": int(pf.get("stride") or 1),
                "what": ("element-mean Bx, By of the air touching the rotor, "
                         "the sleeve and the rotor side of the gap, rotor "
                         "frame, on the kept frames of the reported (settled) "
                         "window (every stride-th and always the last); "
                         "pull_frames_b2max = max |B|^2 per element over "
                         "EVERY solved frame of it")}
        arrays = {k: v for k, v in arrays.items() if v is not None}
        meta = {
            "computed_at": meta_in.get("computed_at"),
            "loss_dens_label": fld.get("loss_dens_label"),
            "eddy": bool(meta_in.get("eddy")) if meta_in else None,
            "n_steps_per_period": meta_in.get("n_steps_per_period"),
            "point": _point(scal, ("rpm", "T_avg_Nm", "f_elec_Hz", "V_peak",
                                   "P_elec_in_W", "P_cu_W", "P_fe_W",
                                   "P_mag_eddy_W")),
            # which instant the arrays are: the transient's LAST time step,
            # in the rotor frame (the sliding-band rotor mesh stays at its
            # drawn angle) — the magnetic pull quotes it
            "instant": "last time step of the transient (rotor frame)",
            # the settled window's frames of the air around the rotor, and
            # whether the sleeve carried induced current in this field — the
            # magnetic pull refuses a sleeve that did (2026-10-26)
            "pull_frames": pull_frames_meta,
            "sleeve_eddy_in_field": (bool(fld.get("sleeve_eddy_in_field"))
                                     if fld.get("sleeve_eddy_in_field")
                                     is not None else None),
            "units": {"vertices": "mm", "b_mag_per_tri": "T",
                      "bx_per_tri": "T", "by_per_tri": "T",
                      "pull_frames_bx": "T", "pull_frames_by": "T",
                      "pull_frames_rotor_angle_deg": "deg",
                      "pull_frames_time_s": "s",
                      "pull_frames_b2max": "T^2",
                      "loss_dens_per_tri": "W/m^3",
                      "demag_coef_per_tri": "fraction of Br remaining",
                      "a_z_per_node": "Wb/m"},
        }
        return {"arrays": arrays, "meta": meta}
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not pack the EM field (%s)", exc)
        return None


def pack_thermal(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A thermal ``result`` → the temperature map's own arrays.

    ``report._thermal_map`` reads ``vertices`` / ``triangles`` /
    ``temperature_per_node``; the domain tags and the flux come with them because
    the same page names the parts and the heat paths, and re-deriving either from
    a second source is how two numbers on one page start to disagree.
    """
    if not isinstance(result, dict):
        return None
    try:
        inner = (result.get("field")
                 if isinstance(result.get("field"), dict) else result)
        p = _f32(inner.get("vertices"))
        t = _i32(inner.get("triangles"))
        tn = _f32(inner.get("temperature_per_node"))
        if p is None or t is None or tn is None:
            return None
        arrays: Dict[str, Any] = {"vertices": p, "triangles": t,
                                  "temperature_per_node": tn}
        dom = _i32(inner.get("domain_per_tri"))
        if dom is not None:
            arrays["domain_per_tri"] = dom
        hf = _f32(inner.get("heat_flux_per_tri"))
        if hf is not None:
            arrays["heat_flux_per_tri"] = hf
        outl = inner.get("outlines")
        if isinstance(outl, list) and outl and isinstance(outl[0], dict):
            rings = [lp for e in outl for lp in (e.get("loops") or [])]
            doms = [int(e.get("domain") or 0) for e in outl for _lp in (e.get("loops") or [])]
            arrays.update(_pack_rings(rings, doms))
        names = inner.get("part_names")
        meta = {
            "computed_at": result.get("computed_at"),
            "part_names": ({str(k): str(v) for k, v in names.items()}
                           if isinstance(names, dict) else None),
            "n_sectors": inner.get("n_sectors") or inner.get("symmetry_mult"),
            "point": _point(inner, ("rpm", "T_min", "T_max", "ambient_temp",
                                    "h_conv", "t_sink_c",
                                    "P_loss_total_W", "P_cu_W", "P_fe_W")),
            "units": {"vertices": "m", "temperature_per_node": "degC",
                      "heat_flux_per_tri": "W/m^2"},
        }
        return {"arrays": arrays, "meta": meta}
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not pack the thermal field (%s)", exc)
        return None


def pack_rotor_stress(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A rotor-stress ``result`` → the stress map's arrays, PRIMARY case only.

    A stress solve may carry several cases (rated, overspeed, cold); the report
    draws the primary one, and keeping the other two would triple the file to
    picture nothing.  Which case it is rides in ``meta`` so the caption can say
    it, exactly as ``_mech_map`` returns the case name beside its PNG.
    """
    if not isinstance(result, dict):
        return None
    try:
        fld = result.get("field") if isinstance(result.get("field"), dict) else {}
        cases = fld.get("cases") if isinstance(fld.get("cases"), dict) else {}
        case = result.get("primary_case") or next(iter(cases), None)
        cf = cases.get(case) if case else None
        p = _f32(fld.get("vertices"))
        t = _i32(fld.get("triangles"))
        if p is None or t is None or not isinstance(cf, dict):
            return None
        vm = _f32(cf.get("vm_per_tri"))
        if vm is None:
            return None
        arrays: Dict[str, Any] = {"vertices": p, "triangles": t,
                                  "vm_per_tri": vm}
        dom = _i32(fld.get("domain_per_tri"))
        if dom is not None:
            arrays["domain_per_tri"] = dom
        for src, dst in (("s_p1_per_tri", "s_p1_per_tri"),
                         ("sf_per_tri", "sf_per_tri"),
                         ("u_per_node", "u_per_node"),
                         ("u_mag_per_node", "u_mag_per_node")):
            a = _f32(cf.get(src))
            if a is not None:
                arrays[dst] = a
        seg_labels: List[str] = []
        segs = fld.get("contact_segments_per_pair")
        if isinstance(segs, dict):
            for label, seg in segs.items():
                a = _f32(seg)
                if a is None or a.size > 4 * _CONTACT_MAX_SEGMENTS:
                    continue
                arrays[f"contact_seg::{label}"] = a
                seg_labels.append(str(label))
        if isinstance(fld.get("outlines"), list):
            arrays.update(_pack_rings(fld["outlines"]))
        names = fld.get("part_names")
        meta = {
            "computed_at": result.get("computed_at"),
            "case": str(case) if case else None,
            "cases_available": sorted(str(k) for k in cases),
            "part_names": ({str(k): str(v) for k, v in names.items()}
                           if isinstance(names, dict) else None),
            "contact_pairs": seg_labels,
            "n_sectors": fld.get("n_sectors") or fld.get("symmetry_mult"),
            # The point comes off the RESULT's case block, not the field's: the
            # field carries arrays, the result carries the numbers (rpm, the
            # minimum safety factor, the growth) the caption quotes beside them.
            "point": _point((result.get("cases") or {}).get(case) or {},
                            ("rpm", "sf_min", "sf_min_p05",
                             "rotor_od_growth_um", "max_displacement_um",
                             "torque_balance")),
            "units": {"vertices": "mm", "vm_per_tri": "MPa",
                      "s_p1_per_tri": "MPa", "sf_per_tri": "-",
                      "u_per_node": "um", "u_mag_per_node": "um",
                      "contact_seg::<pair>": "mm (x0,y0,x1,y1 per row)"},
        }
        return {"arrays": arrays, "meta": meta}
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not pack the rotor stress field (%s)",
                    exc)
        return None


def pack_modes(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A modal ``result`` → the mesh and every mode's shape (2026-09-11).

    User: *"for the modal analysis make a table of small pictures with 12
    frequencies, 3 rows and 4 columns"*.  The solver has always computed the
    shapes (``with_shapes=True``); the machine-level pickle dropped them and the
    per-duty row kept only the frequencies, so there was nothing to draw from.

    SIZE: a shape is a normalised (peak component = 1) per-vertex displacement,
    so float16 holds it to 3 decimals — 12 modes × 8 000 nodes × 2 × 2 B =
    384 kB before compression, about what one stress map costs.
    """
    if not isinstance(result, dict):
        return None
    try:
        fld = result.get("field") if isinstance(result.get("field"), dict) else {}
        p = _f32(fld.get("vertices"))
        t = _i32(fld.get("triangles"))
        shapes = fld.get("modes")
        if p is None or t is None or not shapes:
            return None
        import numpy as np
        u = np.asarray(shapes, dtype=np.float32)          # (n_modes, n_nodes, 2)
        if u.ndim != 3 or u.shape[2] != 2:
            return None
        arrays: Dict[str, Any] = {"vertices": p, "triangles": t,
                                  "u_modes": u.astype(np.float16)}
        dom = _i32(fld.get("domain_per_tri"))
        if dom is not None:
            arrays["domain_per_tri"] = dom
        rows = [m for m in (result.get("modes") or []) if isinstance(m, dict)]
        names = fld.get("part_names")
        meta = {
            "computed_at": result.get("computed_at"),
            "body": result.get("body"), "support": result.get("support"),
            "rpm": _num(result.get("rpm")),
            "extent": _num(fld.get("extent")),
            "modes": [{"index": m.get("index"), "f_hz": _num(m.get("f_hz")),
                       "order": m.get("order"),
                       "nearest": (m.get("nearest") if isinstance(
                           m.get("nearest"), dict) else None)}
                      for m in rows[:u.shape[0]]],
            "part_names": ({str(k): str(v) for k, v in names.items()}
                           if isinstance(names, dict) else None),
            "units": {"vertices": "mm", "u_modes": "normalised (peak = 1)"},
        }
        return {"arrays": arrays, "meta": meta}
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not pack the mode shapes (%s)", exc)
        return None


_PACKERS = {"em": pack_em, "thermal": pack_thermal,
            "rotor_stress": pack_rotor_stress, "modes": pack_modes}


# ---------------------------------------------------------------------------
# Writing and reading
# ---------------------------------------------------------------------------


def save(die: str, cfg: str, duty: str, kind: str, payload: Dict[str, Any],
         *, geometry_fingerprint: Optional[str] = None,
         computed_at: Optional[str] = None,
         point: Optional[Dict[str, Any]] = None,
         root: Optional[Any] = None,
         extra_meta: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Pack ONE solve's field under (die, configuration, duty, kind).

    ``payload`` is the store entry the tab already keeps — a
    ``_transient_field_snap`` entry for ``em``, the thermal ``result`` for
    ``thermal``, the rotor-stress ``result`` for ``rotor_stress``.  The caller
    hands over what it has; the packing is this module's business, so a solve
    route stays a solve route.

    Returns the path written, or ``None`` — never raises.
    """
    try:
        if not (die and cfg and duty) or kind not in _PACKERS:
            return None
        packed = _PACKERS[kind](payload)
        if not packed or not packed.get("arrays"):
            return None
        import numpy as np
        meta = dict(packed.get("meta") or {})
        meta.update({
            "version": VERSION, "kind": kind,
            "die": str(die), "config": str(cfg), "duty": str(duty),
            "saved_at": _now(),
        })
        if computed_at:
            meta["computed_at"] = computed_at
        # WHICH SOLVER made this map (2026-10-26): the code commit + app version,
        # so the read-only viewer can print provenance beside every field.
        try:
            from motor_ai_sim import duty_results as _dr
            _stamp = _dr.solver_stamp()
            if _stamp:
                meta["solver"] = _stamp
        except Exception:                                   # noqa: BLE001
            pass
        if geometry_fingerprint:
            meta["geometry_fingerprint"] = geometry_fingerprint
        if point:
            meta["point"] = {**(meta.get("point") or {}),
                             **{k: _num(v) for k, v in point.items()
                                if _num(v) is not None}}
        if extra_meta:
            meta.update({str(k): v for k, v in extra_meta.items()})
        arrays = packed["arrays"]
        meta["arrays"] = {k: {"shape": list(np.asarray(v).shape),
                              "dtype": str(np.asarray(v).dtype)}
                          for k, v in arrays.items()}
        # The WRITE path, never `field_path` — that one reads through to the
        # layer the die came from, and a solve must not land in it.
        p = fields_dir(die, cfg, duty, root=root) / f"{kind}.npz"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".tmp{os.getpid()}")
        # `meta` as a 0-d string array: the file stays loadable with
        # allow_pickle=False, which is what makes a stray npz in this tree
        # data and never code.
        np.savez_compressed(tmp, meta=np.array(json.dumps(meta, default=str)),
                            **arrays)
        # numpy appends .npz to a path that has no suffix; it does not here,
        # but be explicit rather than depend on that.
        written = tmp if tmp.exists() else tmp.with_name(tmp.name + ".npz")
        os.replace(written, p)
        log.info("duty_fields: %s field of '%s/%s/%s' stored (%d B)",
                 kind, die, cfg, duty, p.stat().st_size)
        return str(p)
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not store the %s field of %s/%s/%s (%s)",
                    kind, die, cfg, duty, exc)
        return None


def load(die: str, cfg: str, duty: str, kind: str) -> Optional[Dict[str, Any]]:
    """The stored arrays plus ``meta``, or ``None``.

    ``None`` covers every way this can be empty — never solved, deleted by hand,
    half-written by a machine that lost power — because the report's answer to
    all of them is the same sentence ("not solved for this duty"), and a
    traceback is not that sentence.
    """
    try:
        p = field_path(die, cfg, duty, kind)
        if not p.is_file():
            return None
        import numpy as np
        out: Dict[str, Any] = {}
        with np.load(p, allow_pickle=False) as z:
            for name in z.files:
                if name == "meta":
                    try:
                        out["meta"] = json.loads(str(z["meta"]))
                    except Exception:                       # noqa: BLE001
                        out["meta"] = {}
                else:
                    out[name] = z[name]
        if len(out) <= 1:
            return None
        out.setdefault("meta", {})
        return out
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not read the %s field of %s/%s/%s (%s)",
                    kind, die, cfg, duty, exc)
        return None


def _n_triangles(meta: Dict[str, Any]) -> Optional[int]:
    """Element count off a field file's own array shapes ((m, 3) or (3, m))."""
    try:
        shape = ((meta.get("arrays") or {}).get("triangles") or {}).get("shape")
        if not shape or len(shape) != 2:
            return None
        a, b = int(shape[0]), int(shape[1])
        return b if (a == 3 and b != 3) else a
    except Exception:                                       # noqa: BLE001
        return None


def have(die: str, cfg: str) -> Dict[str, List[Dict[str, Any]]]:
    """WHICH duties of this configuration have WHICH fields — a listing only.

    ``{duty: [{kind, bytes, saved_at, computed_at, path}, …]}``, in ``KINDS``
    order.  Richer than the ``{duty: [kind]}`` the caller strictly needs: the
    route serves sizes and stamps beside the kinds, and deriving those from a
    second walk of the tree would be a second answer able to disagree with this
    one.  ``kinds_present`` is the plain-list view over the same walk.

    Never opens an array: the duty NAME and the timestamps come out of each
    file's ``meta`` member (``np.load`` is lazy — a zip directory read), the
    size out of ``stat``.
    """
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        # Deepest layer first so the workspace's own re-solve lands on top of
        # the published or shared original under the same duty name.
        roots = [r for r in reversed(_runs_roots(die, cfg)) if r.is_dir()]
        if not roots:
            return out
        import numpy as np
        stems = []
        for root in roots:
            stems.extend(sorted(root.iterdir()))
        for stem in stems:
            fdir = stem / "fields"
            if not fdir.is_dir():
                continue
            rows: List[Dict[str, Any]] = []
            duty_name = None
            for kind in KINDS:
                p = fdir / f"{kind}.npz"
                if not p.is_file():
                    continue
                meta: Dict[str, Any] = {}
                try:
                    with np.load(p, allow_pickle=False) as z:
                        if "meta" in z.files:
                            meta = json.loads(str(z["meta"]))
                except Exception:                           # noqa: BLE001
                    meta = {}
                duty_name = duty_name or meta.get("duty")
                rows.append({
                    "kind": kind,
                    "bytes": int(p.stat().st_size),
                    "saved_at": meta.get("saved_at"),
                    "computed_at": meta.get("computed_at"),
                    "geometry_fingerprint": meta.get("geometry_fingerprint"),
                    "solver": meta.get("solver") or None,
                    "point": meta.get("point") or None,
                    "n_triangles": _n_triangles(meta),
                    "arrays": sorted((meta.get("arrays") or {}).keys()),
                    "path": str(p),
                })
            if rows:
                out[str(duty_name or stem.name)] = rows
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not list %s/%s (%s)", die, cfg, exc)
    return out


def kinds_present(die: str, cfg: str) -> Dict[str, List[str]]:
    """``{duty: [kind, …]}`` — the plain view of :func:`have`."""
    return {duty: [r["kind"] for r in rows] for duty, rows in have(die, cfg).items()}


def meta_field(path: Path, key: str) -> Optional[str]:
    """The ``key`` (``die`` / ``config`` / ``duty``) a stored field file names in its own ``meta`` member
    (``None`` when unreadable)."""
    try:
        import numpy as np
        with np.load(path, allow_pickle=False) as z:
            return json.loads(str(z["meta"])).get(key)
    except Exception:                                       # noqa: BLE001
        return None


def meta_die(path: Path) -> Optional[str]:
    """The ``die`` a stored field file names in its own ``meta`` member (``None`` when unreadable)."""
    return meta_field(path, "die")


def retag_meta(path: Path, *, duty: Optional[str] = None, die: Optional[str] = None,
               config: Optional[str] = None) -> bool:
    """Rewrite one stored field's ``meta["duty"]``, ``meta["die"]`` and/or ``meta["config"]`` in place.

    :func:`have` keys its listing off the name INSIDE the file, not off the
    folder - it cannot invert the hash - so a folder moved by :func:`rename`
    whose files still name the old duty would list the maps under a duty that
    no longer exists.  The same holds for the DIE: a die rename moves the folder
    and every file must say the new die (``routes.family.rename_die``).  Every
    array member is copied over byte for byte (the ``.npy`` payloads are read and
    written back unchanged); only the ``meta`` member is rebuilt.  Returns True
    when the file was rewritten.
    """
    import io as _io
    import zipfile
    import numpy as np
    with zipfile.ZipFile(path) as z:
        infos = list(z.infolist())
        names = [i.filename for i in infos]
        if "meta.npy" not in names:
            return False
        raw = {n: z.read(n) for n in names}
    meta = json.loads(str(np.load(_io.BytesIO(raw["meta.npy"]),
                                  allow_pickle=False)))
    changed = False
    if duty is not None and str(meta.get("duty")) != str(duty):
        meta["duty"] = str(duty)
        changed = True
    if die is not None and str(meta.get("die")) != str(die):
        meta["die"] = str(die)
        changed = True
    if config is not None and str(meta.get("config")) != str(config):
        meta["config"] = str(config)        # a configuration rename (config_move.py)
        changed = True
    if not changed:
        return False
    buf = _io.BytesIO()
    np.lib.format.write_array(buf, np.array(json.dumps(meta, default=str)),
                              allow_pickle=False)
    raw["meta.npy"] = buf.getvalue()
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        for info in infos:
            out.writestr(info, raw[info.filename],
                         compress_type=info.compress_type)
    os.replace(tmp, path)
    return True


def _retag_duty(path: Path, duty: str) -> None:
    """Rewrite one stored field's ``meta["duty"]`` in place (see :func:`retag_meta`)."""
    retag_meta(path, duty=duty)


def rename(die: str, cfg: str, old: str, new: str) -> int:
    """Carry one duty's stored fields to the folder its NEW name hashes to.

    The folder is ``_duty_stem(duty)`` — a hash of the duty NAME — so a rename
    that left it behind orphaned every map the duty owns, and the next report
    printed "not solved for this duty" over four solves still on disk (the
    L180 gen rename of 2026-09-16: ``rated 0.5x9 mm`` → ``rated 1x9 mm`` moved
    the run payloads and left ``em / thermal / rotor_stress / modes`` in the
    old duty's folder).  Returns how many field files moved; never raises —
    the same rule the rest of this module keeps.
    """
    if str(old) == str(new):
        return 0
    n = 0
    try:
        root = _dies_dir() / str(die) / "runs" / str(cfg)
        src, dst = root / _duty_stem(old), root / _duty_stem(new)
        if src == dst or not (src / "fields").is_dir():
            return 0
        (dst / "fields").mkdir(parents=True, exist_ok=True)
        for p in sorted((src / "fields").glob("*.npz")):
            q = dst / "fields" / p.name
            os.replace(p, q)
            _retag_duty(q, new)
            n += 1
        # …and the emptied folder goes with it, exactly as `drop` leaves none.
        try:
            if (src / "fields").is_dir() and not any((src / "fields").iterdir()):
                (src / "fields").rmdir()
            if src.is_dir() and not any(src.iterdir()):
                src.rmdir()
        except OSError:
            pass
        if n:
            log.info("duty_fields: moved %d field file(s) of %s/%s from '%s' "
                     "to '%s'", n, die, cfg, old, new)
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not rename %s/%s '%s' -> '%s' (%s)",
                    die, cfg, old, new, exc)
    return n


def drop(die: str, cfg: str, duty: Optional[str] = None) -> int:
    """Delete one duty's fields (or every duty's of a configuration).

    Called when the catalogue deletes the duty they describe: a duty that no
    longer exists must not keep a map in the next report, and a duty re-created
    under the same name is a NEW operating point, not the old one's field.
    Returns how many files went.
    """
    n = 0
    try:
        root = _dies_dir() / str(die) / "runs" / str(cfg)
        if not root.is_dir():
            return 0
        stems = ([root / _duty_stem(duty)] if duty is not None
                 else [d for d in root.iterdir() if d.is_dir()])
        for stem in stems:
            fdir = stem / "fields"
            if not fdir.is_dir():
                continue
            n += sum(1 for _ in fdir.glob("*.npz"))
            shutil.rmtree(fdir, ignore_errors=True)
            # …and the duty folder itself when nothing else lives in it.  The
            # run payloads are files in `runs/<cfg>/`, not in here, so an empty
            # stem folder is ours and nobody else's.
            try:
                if stem.is_dir() and not any(stem.iterdir()):
                    stem.rmdir()
            except OSError:
                pass
        if n:
            log.info("duty_fields: dropped %d field file(s) of %s/%s/%s",
                     n, die, cfg, duty if duty is not None else "*")
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not drop %s/%s/%s (%s)",
                    die, cfg, duty, exc)
    return n


# ---------------------------------------------------------------------------
# Which duty is loaded right now — the seam the solve routes call
# ---------------------------------------------------------------------------


def active_context() -> Optional[Tuple[str, str, str]]:
    """``(die, configuration, duty)`` of the machine the editor has loaded.

    ``duty_results.active_context`` verbatim (same file, same rule): read
    straight off ``config/.family_context.json`` so importing this from a solve
    route costs nothing, and ``None`` when no duty is named — a solve of a
    machine that is not a catalogued duty has nowhere to be filed, and inventing
    a place for it is how one duty's map ends up under another's name.

    Inside a job (2026-12-21) the duty the run was REGISTERED for comes first
    (:func:`job_duty`): a coupled run that names its die / configuration / duty
    files its maps there even when the workspace has nothing (or another duty)
    loaded, which is how agent runs made by explicit routes lost every map.
    """
    named = job_duty()
    if named is not None:
        return named or None
    try:
        from motor_ai_sim import duty_results as dr
        return dr.active_context()
    except Exception:                                       # noqa: BLE001
        pass
    try:
        d = json.loads((_config_dir() / ".family_context.json")
                       .read_text(encoding="utf-8"))
        die, cfg, duty = d.get("die"), d.get("config"), d.get("duty")
        if die and cfg and duty:
            return str(die), str(cfg), str(duty)
    except Exception:                                       # noqa: BLE001
        pass
    return None


#: The ``duty_results`` kind each map belongs to — what a limit search withholds
#: (``run_recording.LIMIT_SEARCH_WITHHELD``) is withheld for the map as well.
_RESULT_KIND = {"em": "em_run", "thermal": "thermal",
                "rotor_stress": "rotor_stress", "modes": "modes"}


def _withheld(kind: str) -> bool:
    """Does a limit search running in this call stack withhold this map?

    The search files its own answer (``coupled_limit``); its solves at the
    limit point must not file their maps over the duty's own — the rows were
    already withheld (2026-11-30, 190.33 A over a 145.2 A duty), the maps were
    not (2026-12-21).  On a LIMIT DUTY (:func:`active_duty_is_limit`) the
    limit point is the duty's own point, and its maps are filed.  Never raises."""
    try:
        from motor_ai_sim import run_recording as _rr
        return (_rr.kind_suppressed(_RESULT_KIND.get(kind, kind))
                and not _rr.limit_maps_own())
    except Exception:                                       # noqa: BLE001
        return False


def active_duty_is_limit() -> bool:
    """Is the duty this run files under a LIMIT DUTY — one whose own answer is
    the limit point (a take-off "151 s from 35 C, winding limit")?

    Read off its stored rows, the same rule ``duty_results.note_coupled`` uses
    to mirror a limit answer into ``coupled``: the duty's ``coupled`` row is
    itself a limit search; or it has no ``coupled`` row and either has a
    ``coupled_limit`` row or no steady answer of its own at all (``em_run``,
    ``em``, ``thermal``).  A duty with a steady point answer is not one: a
    limit search there keeps its maps withheld.  Never raises (``False``)."""
    try:
        from motor_ai_sim import duty_results as dr
        ctx = active_context()
        if ctx is None:
            return False
        rows = dr.get(ctx[0], ctx[1]).get(ctx[2]) or {}
        cp = rows.get("coupled")
        if isinstance(cp, dict):
            return dr.is_limit_search(cp)
        if isinstance(rows.get("coupled_limit"), dict):
            return True
        return not any(isinstance(rows.get(k), dict) for k in ("em_run", "em", "thermal"))
    except Exception:                                       # noqa: BLE001
        return False


def save_active(kind: str, payload: Dict[str, Any], **kw) -> Optional[str]:
    """Store this solve's field under the ACTIVE duty, or do nothing.

    The one call a solve route makes.  No active duty → nothing is written and
    nothing is said louder than a debug line: solving a machine outside the
    catalogue is a normal thing to do.

    …and neither is a solve made ON BEHALF of some other duty.  A run the caller
    marked ``record: false`` (``run_recording``) is an errand — the duty-cycle
    editor's calibration run, made at 14.7 A while the editor holds a 45.96 A
    peak duty — and filing it here is how that peak duty's field sidecar came
    back as a 14.7 A map on 2026-09-15.  Same silence as "no active duty": the
    run is fine, it just has nowhere to be filed.
    """
    try:
        from motor_ai_sim import run_recording as _rr
        if _rr.suppressed():
            log.debug("duty_fields: recording suppressed — %s field not stored",
                      kind)
            return None
    except Exception:                                       # noqa: BLE001
        pass
    if _withheld(kind):
        log.debug("duty_fields: limit search — %s field not stored", kind)
        return None
    ctx = active_context()
    if ctx is None:
        log.debug("duty_fields: no active duty — %s field not stored", kind)
        return None
    return save(ctx[0], ctx[1], ctx[2], kind, payload, **kw)


def save_warm_active(pub: Optional[Dict[str, Any]]) -> Optional[str]:
    """File this solve's settled warm state under the ACTIVE duty, or do nothing.

    ``pub`` is what the solver hands back for the catalog (``_warm_publish``):
    ``{"wc", "key", "op", "origin", "br_repro_op", "demag_history",
    "extra_meta"}`` — the keyword arguments of ``warm_library.store_at`` plus
    the state.  It lands in ``warm_path`` beside the duty's stored fields, so a
    catalog motor hot-starts from its own converged state wherever the run
    happens.  Same silences as :func:`save_active` (no active duty, a run the
    caller marked ``record: false``); ``None`` or a malformed ``pub`` writes
    nothing.  Returns the path written, or ``None`` — never raises.
    """
    try:
        if pub is None or not isinstance(pub, dict) or not pub:
            return None
        try:
            from motor_ai_sim import run_recording as _rr
            if _rr.suppressed():
                log.debug("duty_fields: recording suppressed — warm state not stored")
                return None
        except Exception:                                   # noqa: BLE001
            pass
        if _withheld("em"):                                 # the limit point's state is not the duty's
            log.debug("duty_fields: limit search — warm state not stored")
            return None
        ctx = active_context()
        if ctx is None:
            log.debug("duty_fields: no active duty — warm state not stored")
            return None
        from motor_ai_sim.simulation import warm_library as _wl
        path = warm_path(ctx[0], ctx[1], ctx[2])
        if _wl.hold_catalog(path, pub):       # a coupled run: written when it is accepted
            return None
        out = _wl.store_at(
            path, pub["wc"],
            key=pub["key"], op=pub["op"], origin=pub["origin"],
            br_repro_op=pub.get("br_repro_op") or "",
            demag_history=pub.get("demag_history"),
            extra_meta=pub.get("extra_meta"))
        return str(out) if out else None
    except Exception as exc:                                # noqa: BLE001
        log.info("duty_fields: could not store the warm state (%s)", exc)
        return None


# ---------------------------------------------------------------------------
# A run saved by NAME — agent / headless saves (2026-12-21)
# ---------------------------------------------------------------------------
# The UI loads a duty (``.family_context.json``) and then solves, so the solve
# route files its map under the loaded duty.  A script that saves by explicit
# routes (deactivate, ``fem_transient`` with a ``geo`` override, then
# ``POST /duty`` + ``/duty_run``) has no loaded duty and solves a machine that is
# not the workspace's live one: the result was stored and the map was dropped
# (audit of 2026-12-21: 148 stored point results, em maps for 97).  Two seams
# close it:
#
# * :func:`job_duty` — a run whose REQUEST named die / configuration / duty
#   (``fem_transient?die=&config=&duty=``, a coupled run's body) files under
#   that duty, live machine or not;
# * :func:`park_unfiled` + :func:`file_for_run` — a run that named nothing but
#   asked for ``field_snapshot`` keeps its field ONE deep per workspace, and the
#   ``/duty_run`` that stores its result files it, matched by the run's own
#   ``computed_at`` (and rpm), never by "the latest".


def job_duty() -> Optional[Tuple[str, ...]]:
    """``(die, configuration, duty)`` the RUN WE ARE INSIDE was registered for.

    ``None`` outside a job or when the job's request named no machine (the
    caller then reads the loaded context as before); ``()`` when the request
    named a machine but no duty that can be filed under — nothing is filed, the
    loaded context of some other machine is never borrowed.  Never raises.
    """
    try:
        from motor_ai_sim import run_target as _rt
        if not _rt.job_machine_named():
            return None
        tgt = _rt.job_machine() or {}
        if tgt.get("die") and tgt.get("config") and tgt.get("duty"):
            return str(tgt["die"]), str(tgt["config"]), str(tgt["duty"])
        return ()
    except Exception:                                       # noqa: BLE001
        return None


#: One parked field per workspace: what a run that named no duty solved last.
_UNFILED: Dict[str, Dict[str, Any]] = {}


def _ws_key() -> str:
    try:
        return str(_config_dir().resolve())
    except Exception:                                       # noqa: BLE001
        return ""


def park_unfiled(entry: Optional[Dict[str, Any]]) -> None:
    """Keep this run's field entry (``_transient_field_snap`` shape) until a
    ``/duty_run`` claims it — one per workspace, the next run replaces it."""
    try:
        if isinstance(entry, dict) and (entry.get("meta") or {}).get("computed_at"):
            _UNFILED[_ws_key()] = entry
    except Exception:                                       # noqa: BLE001
        pass


def _same(a: Any, b: Any) -> bool:
    try:
        x, y = float(a), float(b)
    except (TypeError, ValueError):
        return True                                         # one side unknown: computed_at decides
    return abs(x - y) <= 1e-6 * max(1.0, abs(x), abs(y))


def _candidates() -> List[Dict[str, Any]]:
    """The field entries this workspace still holds, newest first: the parked
    one, then the solve route's own snapshot store (a live-machine run)."""
    out: List[Dict[str, Any]] = []
    e = _UNFILED.get(_ws_key())
    if isinstance(e, dict):
        out.append(e)
    sim = sys.modules.get("motor_ai_sim.routes.simulation")
    store = getattr(sim, "_transient_field_snap", None) if sim is not None else None
    try:
        if store is not None:
            out.extend(v for v in reversed(list(store.values())) if isinstance(v, dict))
    except Exception:                                       # noqa: BLE001
        pass
    return out


def file_for_run(die: str, cfg: str, duty: str, *, computed_at: Optional[str],
                 rpm: Any = None, geometry_fingerprint: Optional[str] = None) -> str:
    """File the EM map of the run a ``/duty_run`` is storing, if this workspace
    still holds that run's field.  Answers what happened, never raises:

    ``present``      the duty already has the map of this very run (the UI path
                     filed it at solve time) — nothing rewritten;
    ``stored``       filed now;
    ``no_snapshot``  no field of this run is held (solved without
                     ``field_snapshot``, in another process, or replaced by a
                     later run) — re-solve with ``field_snapshot=true`` or name
                     ``die`` / ``config`` / ``duty`` on the solve;
    ``not_stored``   the field was found and could not be written (logged).
    """
    try:
        if not computed_at:
            return "no_snapshot"
        have_now = load(die, cfg, duty, "em")
        if have_now and (have_now.get("meta") or {}).get("computed_at") == computed_at:
            return "present"
        for e in _candidates():
            meta = e.get("meta") or {}
            if meta.get("computed_at") != computed_at:
                continue
            if not _same((e.get("scalars") or {}).get("rpm"), rpm):
                continue
            out = save(die, cfg, duty, "em", e, computed_at=computed_at,
                       geometry_fingerprint=geometry_fingerprint)
            return "stored" if out else "not_stored"
        return "no_snapshot"
    except Exception as exc:                                # noqa: BLE001
        log.warning("duty_fields: could not file the run of %s/%s/%s (%s)",
                    die, cfg, duty, exc)
        return "not_stored"
