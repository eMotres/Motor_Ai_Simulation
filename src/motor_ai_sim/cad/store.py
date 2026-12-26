"""ONE parameter source for the CAD models: the simulation die/config store -> FreeCAD motor profile.

The store (``<dies>/<die>/{die.yaml, L*.yaml}`` + the materials library) is authoritative.  This module only READS it
(stdlib + PyYAML, no motor_ai_sim imports, so it runs in the FreeCAD image too):

  load_effective(dies_dir, die, config, materials_library)  die geometry + config overrides + materials + winding
  load_mapping(root)                                          simulation key -> CAD parameter name (same mapping as
                                                              GET /api/fusion/params.csv: config/fusion_param_map.yaml,
                                                              DERIVED_GEOMETRY_NAMES, FUSION_EXCLUDED_NAMES, geometry_schema)
  make_profile(eff, mapping, base_profile, ...)               the FreeCAD profile JSON the template builds from
  geo_sig(geometry)                                           the machine's ``_geoSig`` (routes.presets._geo_sig dialect)
  back(...)                                                   the owner's edited Params -> diff + proposal (never applied)

History: moved here from CIANO14_40_motor_model/tools/sim_sync.py (2026-10-12, commit 8ef2e35 of that repo).
"""
import ast
import copy
import csv
import datetime
import hashlib
import io
import json
import math
import operator
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))          # repo root (or /app in the images)
CAD_DIR = os.path.join(ROOT, "cad")

# The CAD REFERENCE FILES (Fusion reference profiles + parameter dumps, the read-only Fusion STEP exports, the phase board
# STEPs) are 3-D model data and live ONLY in the private data repository (owner 2026-10-19), at ``cad/reference/``.  They are
# found, in this order, at
#   1. $MOTRES_CAD_REFERENCE_DIR                      (the reference folder itself),
#   2. $MOTOR_AI_SIM_PRIVATE_DATA/cad/reference       (a checkout of the private repository: the one variable of the app),
#   3. <repo>/cad/reference                           (what the CAD image bakes in: ``COPY --from=private``, deploy/Dockerfile.cad),
#   4. <repo>/../motor-ai-sim-private/cad/reference   (a sibling checkout on a workstation),
#   5. /srv/motres/private_assets/cad/reference       (the server).
# The first folder that holds the CIANO14 40 profile wins.  If none does, REFERENCE_DIR is the in-tree path (3) so a missing file
# is an error that names it; ``reference_missing_message()`` says where to put the files.
ENV_REFERENCE_DIR = "MOTRES_CAD_REFERENCE_DIR"
ENV_PRIVATE_DATA = "MOTOR_AI_SIM_PRIVATE_DATA"
DEFAULT_PRIVATE_ASSETS = "/srv/motres/private_assets"
_BASE_PROFILE_NAME = "CIANO14_40_12.json"
_VALUES_NAME = "user_parameters_values_2026-10-12.json"


def reference_candidates():
    """The folders searched for ``cad/reference/`` (see above), in order."""
    out = []
    env = (os.environ.get(ENV_REFERENCE_DIR) or "").strip()
    if env:
        out.append(os.path.expanduser(env))
    priv = (os.environ.get(ENV_PRIVATE_DATA) or "").strip()
    if priv:
        out.append(os.path.join(os.path.expanduser(priv), "cad", "reference"))
    out.append(os.path.join(CAD_DIR, "reference"))
    out.append(os.path.join(os.path.dirname(ROOT), "motor-ai-sim-private", "cad", "reference"))
    out.append(os.path.join(DEFAULT_PRIVATE_ASSETS, "cad", "reference"))
    return out


def find_reference_dir():
    """The first candidate that holds the base profile, else ``None``."""
    for d in reference_candidates():
        if os.path.isfile(os.path.join(d, _BASE_PROFILE_NAME)):
            return d
    return None


def reference_available():
    return find_reference_dir() is not None


def reference_missing_message():
    return ("the CAD reference files (cad/reference: Fusion profiles, Fusion STEP exports, phase boards) are private data and were "
            "not found; set %s to a checkout of eMotres/motor-ai-sim-private (or %s to its cad/reference folder). Searched: %s"
            % (ENV_PRIVATE_DATA, ENV_REFERENCE_DIR, ", ".join(reference_candidates())))


REFERENCE_DIR = find_reference_dir() or os.path.join(CAD_DIR, "reference")
BASE_PROFILE = os.path.join(REFERENCE_DIR, _BASE_PROFILE_NAME)  # Fusion reference profile (open Fusion model)
FUSION_VALUES = os.path.join(REFERENCE_DIR, _VALUES_NAME)
DEFAULT_SERVER_DIES = "/srv/motres/shared/dies"
DEFAULT_SERVER_MATERIALS = "/srv/motres/shared/materials_library.yaml"
DEFAULT_SERVER_BEARINGS = "/srv/motres/shared/bearings_library.yaml"
SECTIONS = ("user_parameters", "named_parameters_sketch3", "named_parameters_active_part", "named_parameters_mechanics")
# bearing card field -> CAD parameter (stage 3: the 618/8 seats and the bearing bodies follow the card of the config)
BEARING_ROWS = {"d": "bearing_d", "D": "bearing_D", "B": "bearing_B"}
# standard 618/8 dimensions (ISO 15 / SKF catalogue), used only when the store has no bearing card
BEARING_618_8 = dict(d=8, D=16, B=4, d_m=12)

# CAD-ONLY ASSEMBLY CLEARANCES (owner 2026-10-14).  The 3-D model carries small offsets so that a magnet (and the other parts)
# can surely be inserted at our manufacturing tolerances: ``offset_rotor`` widens the magnet pocket (the pocket fillet is
# ``magnet_fill_radius + offset_rotor``), the others are the matching fit clearances of the core, the teeth, the bearing seats,
# the radiator and the holders.  The simulation deliberately does NOT include them - they make no practical difference to
# the results.  They are therefore never a mismatch, never listed as a CAD-only input to adopt, and never proposed back to the
# simulation; masses use the nominal magnet (the clearance is air).  Private rule: motor-ai-sim-private docs/DESIGN_RULES.md F11.
CAD_ONLY_CLEARANCE_LABEL = "CAD-only assembly clearance (not simulated by design)"
CAD_ONLY_CLEARANCES = {
    "offset_rotor": "magnet pocket offset (pocket fillet = magnet_fill_radius + offset_rotor): lets a magnet be inserted at "
                    "manufacturing tolerance",
    "offset_core": "stator core fit clearance",
    "offset_tooth": "tooth fit clearance",
    "offset_bearing": "bearing seat fit clearance",
    "offset_radiator": "radiator fit clearance",
    "offset_holder": "holder fit clearance",
}

# ASSEMBLY VARIANT (owner 2026-10-15).  ``cad_variant`` is a top-level key of the configuration yaml (``L13.yaml``): ``full`` (default) builds
# the whole motor, ``frameless`` builds the kit a robot builder integrates into his own frame - stator with coils and the phase board +
# rotor with magnets - and leaves out housing, holders, rotor carriers, bearings, shaft, screws, rings and the propeller plate.  The
# build call may override it (``--variant``).  It is the same parametric model with parts omitted (docs/CAD_GENERATOR.md).
CAD_VARIANTS = ("full", "frameless")
DEFAULT_CAD_VARIANT = "full"
FRAMELESS_LABEL = "frameless kit"


def check_variant(value, where="cad_variant"):
    """The variant name (``None`` / empty -> ``full``); anything but full | frameless is an error in words."""
    if value is None or value == "":
        return DEFAULT_CAD_VARIANT
    v = str(value).strip().lower()
    if v not in CAD_VARIANTS:
        raise ValueError("%s = %r is not one of %s" % (where, value, " | ".join(CAD_VARIANTS)))
    return v


# simulation material slot -> FreeCAD body
MAT_BODIES = {"magnet": "Magnet", "stator_core": "Core", "rotor_core": "RotorCore", "slot": "Coil", "shaft": "Shaft"}
# simulation derived value -> equivalent FreeCAD expression (cross-check only)
DERIVED_EQ = {"stator_outer_radius": "stator_up_r", "stator_inner_radius": "stator_down_r",
              "rotor_outer_radius": "rotor_up_r", "rotor_inner_radius": "rotor_down_r - rotor_house_height",
              "angle_slot": "angle_wire", "angle_pole": "angle_mag", "num_slots": "num_seg * 6",
              "num_poles": "num_seg * num_poles_per_segment"}
NO_CAD = {"wire_split": "strips across the wire width (CAD draws one strip; template requires 1)",
          "wire_parallel": "parallel wires per turn - electrical only, no CAD geometry"}
# What the simulation draws and the parametric template has no geometry for.  A template part of such a motor is another part, so the build is
# refused in words, as the pre-check refuses a sleeve; a body that IS the Fusion body (profile.fusion_parts.files) is not the template's business.
NOT_DRAWN = (
    ("wire_split", ("Core", "Coil"), lambda v: v > 1, "wire_split = %g: the template draws one strip per wire row, its slot and coil are too narrow"),
    ("wire_omit", ("Coil",), lambda v: v > 0, "wire_omit = %g: the template fills every position of the wire grid"),
    ("stator_outer_notches", ("Core",), lambda v: v == 0, "stator_outer_notches is off: the template always cuts the outer notches"),
    ("magnet_flat", ("RotorCore", "Magnet"), lambda v: v != 0, "magnet_flat is on: the template draws the arc-topped magnet"),
    ("magnet_width", ("RotorCore", "Magnet"), lambda v: v > 0, "magnet_width = %g: the template draws the wedge magnet, not the rectangular one"),
    ("rotor_rib_root_fillet_r", ("RotorCore",), lambda v: v > 1e-4, "rotor_rib_root_fillet_r = %g: the template has no fillet at the rib root"),
)
_OFF_WORDS = ("", "false", "no", "off", "none")


def _flag_or_number(v):
    """A stored value as a number (a flag may cross YAML as a bool or a word), None when absent or unusable."""
    if v is None:
        return None
    if isinstance(v, str):
        t = v.strip().lower()
        if t in _OFF_WORDS or t in ("true", "yes", "on"):
            return 0.0 if t in _OFF_WORDS else 1.0
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def features_not_drawn(geo, fusion_files=()):
    """Sentences naming the simulated features of this machine that the template cannot draw (empty = it draws the simulated section)."""
    out = []
    for key, bodies, active, text in NOT_DRAWN:
        v = _flag_or_number((geo or {}).get(key))
        if v is not None and active(v) and any(b not in fusion_files for b in bodies):
            out.append(text % v if "%g" in text else text)
    return out


# The simulated dimensions that shape an ACTIVE body.  Where the body is a Fusion STEP a changed value changes nothing in the model: the
# body keeps the shape it was drawn with (the stack length is refused by the template itself).
_SECTION = ("num_seg", "num_slots_per_segment", "stator_diameter", "slot_height", "core_thickness")
_SLOT = ("tooth_width", "insulation_thickness", "wire_width", "wire_spacing_x")
_POLE = ("air_gap", "num_poles_per_segment", "magnet_height", "magnet_down_height", "magnet_fill_up", "magnet_fill_down", "magnet_fill_radius",
         "magnet_up_gap")
ACTIVE_BODY_ROWS = {
    "Core": _SECTION + _SLOT + ("tooth2_width", "cut_width", "stator_fillet_r", "stator_fillet_r1"),
    "Coil": _SECTION + _SLOT + ("wire_height", "wire_spacing_y", "num_wires_per_slot"),
    "RotorCore": _SECTION + _POLE + ("rotor_hole", "rotor_house_height", "rotor_fill_r"),
    "Magnet": _SECTION + _POLE,
}


def fusion_bodies_differ(report, fusion_files=()):
    """``[{body, name, body_value, motor_value}]``: dimensions in which a Fusion body of the model is not the simulated motor.  The reference
    profile holds the values the Fusion bodies were exported with (``freecad_before`` of the pull report)."""
    return [dict(body=b, name=r["sim_key"], body_value=r["freecad_before"], motor_value=r["sim"])
            for b, keys in ACTIVE_BODY_ROWS.items() if b in fusion_files
            for r in report if r["sim_key"] in keys and r.get("freecad_before") is not None and not _eq(r["freecad_before"], r["sim"])]


FUSION_MATS = {"Core": "20SW1200", "Coil": "Copper", "RotorCore": "Steel", "Magnet": "Steel (placeholder)"}


def reference_for(die):
    """(base profile, Fusion values file) of a die: `cad/reference/<die slug>.json` (+ `<slug>_fusion_values.json`) when the
    die has its own Fusion reference (e.g. CIANO28_85_20SW1200), else the CIANO14 40 reference (the first template)."""
    sl = slug(die)
    own = os.path.join(REFERENCE_DIR, sl + ".json")
    if os.path.exists(own):
        fv = os.path.join(REFERENCE_DIR, sl + "_fusion_values.json")
        return own, (fv if os.path.exists(fv) else FUSION_VALUES)
    return BASE_PROFILE, FUSION_VALUES


def default_dies_dir():
    return os.environ.get("MOTRES_DIES_DIR") or (DEFAULT_SERVER_DIES if os.path.isdir(DEFAULT_SERVER_DIES)
                                                 else os.path.join(ROOT, "config", "dies"))


def default_bearings_library():
    return os.environ.get("MOTRES_BEARINGS_LIBRARY") or (
        DEFAULT_SERVER_BEARINGS if os.path.exists(DEFAULT_SERVER_BEARINGS)
        else os.path.join(ROOT, "config", "bearings_library.yaml"))


def default_materials_library():
    return os.environ.get("MOTRES_MATERIALS_LIBRARY") or (
        DEFAULT_SERVER_MATERIALS if os.path.exists(DEFAULT_SERVER_MATERIALS)
        else os.path.join(ROOT, "config", "materials_library.yaml"))


def slug(text):
    """Die / config name -> a file-name safe id: 'CIANO14 40 new' -> 'CIANO14_40_new'."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(text)).strip("_")


def config_stem(config):
    c = str(config)
    return c[:-5] if c.lower().endswith(".yaml") else c


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------------------------------------- expression evaluator
_UNIT = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "um": 1e-3, "deg": 1.0, "rad": 180.0 / math.pi, "in": 25.4}
_NUM_UNIT = re.compile(r"(?<!\d)(\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)\s*(mm|cm|um|deg|rad|in|m)\b")
_FUN = dict(pi=math.pi, sqrt=math.sqrt, abs=abs, min=min, max=max, ceil=math.ceil, floor=math.floor, sin=lambda d: math.sin(math.radians(d)),
            cos=lambda d: math.cos(math.radians(d)), tan=lambda d: math.tan(math.radians(d)))


_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UN = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_MAX_EXPR_CHARS = 500
_MAX_POW = 64.0


def _safe_eval(expr, ns):
    """Arithmetic on numbers, the names in ``ns`` and the ``_FUN`` functions - nothing else.  The expression comes from an
    uploaded CAD file, so it is parsed, never ``eval``-ed (a builtins-free ``eval`` is still escapable through attribute
    access; security audit 2026-10-18)."""
    if len(expr) > _MAX_EXPR_CHARS:
        raise ValueError("expression too long")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError("bad expression %r" % expr) from exc

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.Name) and node.id in ns and not callable(ns[node.id]):
            return ns[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and (abs(b) > _MAX_POW or abs(a) > 1e6):
                raise ValueError("power out of range in %r" % expr)
            return _BIN[type(node.op)](a, b)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UN:
            return _UN[type(node.op)](walk(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and callable(_FUN.get(node.func.id))
                and not node.keywords and len(node.args) <= 8):
            return _FUN[node.func.id](*[walk(a) for a in node.args])
        raise ValueError("unsupported element in expression %r" % expr)

    try:
        v = walk(tree)
    except (TypeError, OverflowError, ZeroDivisionError, RecursionError) as exc:
        raise ValueError("cannot evaluate %r: %s" % (expr, exc)) from exc
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
        raise ValueError("expression %r is not a finite number" % expr)
    return v


def freecad_call_separators(expr):
    """FreeCAD's argument separator ``;`` (``min(a; b)``) -> ``,``, decided on Python TOKENS: a ``;`` is converted only when the
    innermost open parenthesis is a function call (it follows a NAME token).  Anywhere else - at the top level (``a; b``, a
    statement separator) or inside a plain group (``(a; b)``) - it is refused with a ValueError.  Nothing else is rewritten;
    the converted text still goes through :func:`_safe_eval`'s unchanged AST whitelist."""
    if ";" not in expr:
        return expr
    import tokenize
    if "\n" in expr or "\r" in expr:
        raise ValueError("a multi-line expression is not allowed: %r" % (expr,))
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(expr).readline))
    except (tokenize.TokenError, SyntaxError) as exc:
        raise ValueError("bad expression %r" % (expr,)) from exc
    skip = (tokenize.NL, tokenize.NEWLINE, tokenize.ENDMARKER, tokenize.INDENT, tokenize.DEDENT)
    out = list(expr)
    stack, prev = [], None                       # stack: True = call parenthesis, False = group; prev = last significant token
    for t in toks:
        if t.type in skip:
            continue
        if t.type == tokenize.OP and t.string == "(":
            stack.append(prev is not None and prev.type == tokenize.NAME)
        elif t.type == tokenize.OP and t.string == ")":
            if stack:
                stack.pop()
        elif t.type == tokenize.OP and t.string == ";":
            if not stack or not stack[-1]:
                raise ValueError("';' separates the arguments of a function call only: %r" % (expr,))
            out[t.start[1]] = ","
        prev = t
    return "".join(out)


#: Longest chain of cells referring to cells that :func:`evaluate` follows (security review 2026-10-20, F5).  The real Params
#: sheets go 5-9 deep (CIANO14 40 L12/L20 7, CIANO28 85 9, CIANO28 150 / CILN28 G2 5); a deeper chain in an upload is refused
#: with a ValueError instead of running into Python's recursion limit.
MAX_DEPENDENCY_DEPTH = 64


def evaluate(exprs):
    """{name: FreeCAD/Fusion expression} -> {name: value} (lengths mm, angles deg).  Raises on unknown names/loops and on a
    dependency chain deeper than :data:`MAX_DEPENDENCY_DEPTH`."""
    vals, busy = {}, set()

    def ev(n):
        if n in vals:
            return vals[n]
        if n in busy:
            raise ValueError("circular expression at %s" % n)
        if len(busy) >= MAX_DEPENDENCY_DEPTH:
            raise ValueError("expression dependency chain deeper than %d cells at %s" % (MAX_DEPENDENCY_DEPTH, n))
        busy.add(n)
        e = str(exprs[n]).strip().lstrip("=")
        if len(e) > _MAX_EXPR_CHARS:                         # refused before the patterns read it, as it is after them
            raise ValueError("expression too long")
        e = _NUM_UNIT.sub(lambda m: "(%s*%r)" % (m.group(1), _UNIT[m.group(2)]), e)
        e = re.sub(r"\b(mm|deg)\b", "1", e).replace("^", "**")
        e = freecad_call_separators(e)                       # FreeCAD's min(a; b) -> min(a, b), only inside calls
        ns = dict(_FUN)
        for tok in set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", e)):
            if tok in exprs and tok not in ns:
                ns[tok] = ev(tok)
        v = float(_safe_eval(e, ns))
        busy.discard(n)
        vals[n] = v
        return v

    for k in exprs:
        ev(k)
    return vals


def _eq(a, b, tol=1e-6):
    return a is not None and b is not None and abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def number_text(value):
    """A parameter value as text that reads back as the SAME number.

    ``%g`` keeps six significant digits: a ``wire_omit`` mask (a bit per grid position, up to 2**48) written as 1.04858e+06
    comes back as another mask - other empty positions, another number of turns.  Whole numbers are written in full, the
    rest with twelve digits (the rows are rounded to 6 or 9 decimals, so no binary noise shows)."""
    v = float(value)
    return "%d" % v if v.is_integer() and abs(v) < 2.0 ** 53 else "%.12g" % v


def _fmt(v, unit):
    return (number_text(v) + " mm") if unit == "mm" else number_text(v)


# ----------------------------------------------------------------------------------------------- mapping
def _ast_set(path, name):
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in ast.walk(tree):
        tgt = getattr(node, "targets", None) or ([node.target] if isinstance(node, ast.AnnAssign) else [])
        if any(isinstance(t, ast.Name) and t.id == name for t in tgt):
            v = node.value
            if isinstance(v, ast.Call) and v.args:
                v = v.args[0]
            return sorted(ast.literal_eval(v))
    raise KeyError("%s not found in %s" % (name, path))


def load_mapping(root=None):
    """Name mapping reused from the simulation, not invented (parsed, not imported: no heavy dependencies)."""
    import yaml
    root = root or ROOT
    mp_file = os.path.join(root, "config", "fusion_param_map.yaml")
    m = (yaml.safe_load(open(mp_file, encoding="utf-8")) or {}).get("map") or {}
    cfg_file = os.path.join(root, "config", "motor_config.yaml")
    sch = (yaml.safe_load(open(cfg_file, encoding="utf-8")) or {}).get("geometry_schema") or {}
    vfile = os.path.join(root, "src", "motor_ai_sim", "routes", "_validation.py")
    ffile = os.path.join(root, "src", "motor_ai_sim", "routes", "fusion.py")
    return dict(map={str(k): str(v) for k, v in m.items()},
                schema={k: dict(unit=str(v.get("unit", "") or ""), description=str(v.get("description", "") or ""))
                        for k, v in sch.items()},
                derived=_ast_set(vfile, "DERIVED_GEOMETRY_NAMES"), fusion_excluded=_ast_set(ffile, "FUSION_EXCLUDED_NAMES"),
                sources={os.path.relpath(p, root).replace("\\", "/"): sha256_file(p)
                         for p in (mp_file, cfg_file, vfile, ffile)})


def primary_rows(geo, mp):
    """(sim key, CAD parameter name, value, unit, description) - the rows of GET /api/fusion/params.csv."""
    out = []
    for k in sorted(geo):
        v = geo[k]
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        if k in mp["derived"] or k in mp["fusion_excluded"] or k in CAD_ONLY_CLEARANCES:
            continue
        sc = mp["schema"].get(k, {})
        out.append((k, mp["map"].get(k, k), float(v), "mm" if sc.get("unit") == "mm" else "", sc.get("description", "")))
    return out


def fusion_csv(rows, path):
    """Parameter I/O CSV exactly like motor_ai_sim routes/fusion.py export_params_csv (six columns, utf-8-sig)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    w.writerow(["Name", "Unit", "Expression", "Value", "Comment", "Favorite"])
    for key, fname, v, unit, desc in rows:
        comment = (("motor_ai_sim:" + key + " ") if fname != key else "") + desc
        num = number_text(v)
        from motor_ai_sim.spreadsheet_text import csv_safe_row
        w.writerow(csv_safe_row([fname, unit, num, num, comment.strip(), "False"]))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(buf.getvalue().encode("utf-8-sig"))


# ----------------------------------------------------------------------------------------------- fingerprints
def _fmt_num(v):
    f = float(v)
    return str(int(f)) if f == int(f) else repr(f)


def geo_sig(geometry):
    """The machine's ``_geoSig``: ``key:value|...`` over the numeric geometry fields sorted by key - the SAME
    construction as routes.presets._geo_sig and the frontend's geoSignature (a test pins the equality)."""
    return "|".join("%s:%s" % (k, _fmt_num(v)) for k, v in sorted((geometry or {}).items())
                    if isinstance(v, (int, float)) and not isinstance(v, bool))


def geo_sig_hash(sig):
    """Short id of a ``_geoSig`` (report._geo_sig_hash: sha1, 10 hex)."""
    return hashlib.sha1(str(sig).encode("utf-8")).hexdigest()[:10] if sig else None


# ----------------------------------------------------------------------------------------------- CAD-only overrides
# Geometry tab "Full" (owner 2026-10-15): construction parameters the simulation does not read (walls, shafts, holders, rings,
# bearings, the phase board, screws, leads, CAD-only clearances) are edited per die/config and saved as the configuration's
# ``cad_overrides`` block.  They are applied to the profile AFTER the simulation rows, so they can never change an EM input;
# the catalogue of editable names lives in motor_ai_sim/cad_params.py.
CAD_OVERRIDES_KEY = "cad_overrides"
BEARING_CARD_KEY = "bearing_card"


def clean_cad_overrides(raw):
    """``{name: float}`` (+ ``bearing_card``: str) from the stored block; anything else is dropped."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        k = str(k)
        if k == BEARING_CARD_KEY:
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
            out[k] = float(v)
    return out


def cad_overrides_hash(raw):
    """Short id of an override set, recorded in the manifest ("none" for no overrides): a stale model is recognised by it."""
    o = clean_cad_overrides(raw)
    if not o:
        return "none"
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def _override_expression(value, unit):
    return number_text(value) + (" mm" if unit == "mm" else " deg" if unit == "deg" else "")


def apply_cad_overrides(params, overrides, die, config):
    """Apply the numeric overrides to ``params`` ({name: profile row}) in place; returns the list of applied names.  The expression
    the row had is kept as ``reference_expression`` so an override can be reverted without the reference profile."""
    done = []
    for name, v in sorted(clean_cad_overrides(overrides).items()):
        if name == BEARING_CARD_KEY:
            continue
        p = params.get(name)
        if p is None:
            raise KeyError("cad_overrides: the CAD model has no parameter %r (die %r, config %r)" % (name, die, config))
        p.setdefault("reference_expression", p["freecad_expression"])
        p["freecad_expression"] = _override_expression(v, p.get("unit") or "")
        p["source"] = "cad_overrides %s/%s:%s" % (die, config, name)
        p["cad_override"] = True
        done.append(name)
    return done


def canonical_hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


# ----------------------------------------------------------------------------------------------- the store
def list_configs(dies_dir, die):
    d = os.path.join(dies_dir, die)
    return sorted(f[:-5] for f in os.listdir(d) if f.lower().endswith(".yaml") and f != "die.yaml")


def load_effective(dies_dir, die, config, materials_library=None, bearings_library=None, cad_variant=None):
    """Effective machine of <die>/<config>: die geometry updated by the config's geometry_overrides, the config's
    materials (cards from the library) and winding.  Every input file is hashed.  ``cad_variant`` (full | frameless) is the
    configuration's top-level key of that name, unless the caller overrides it."""
    import yaml
    cfg_name = config_stem(config) + ".yaml"
    ddir = os.path.join(dies_dir, die)
    die_file, cfg_file = os.path.join(ddir, "die.yaml"), os.path.join(ddir, cfg_name)
    for p in (die_file, cfg_file):
        if not os.path.isfile(p):
            raise FileNotFoundError("%s not found (die %r, config %r; configs of the die: %s)" % (
                p, die, config, ", ".join(list_configs(dies_dir, die)) if os.path.isdir(ddir) else "die directory missing"))
    dy = yaml.safe_load(open(die_file, encoding="utf-8")) or {}
    cy = yaml.safe_load(open(cfg_file, encoding="utf-8")) or {}
    geo = dict(dy.get("geometry") or {})
    geo.update(cy.get("geometry_overrides") or {})
    if cad_variant:
        variant, variant_from = check_variant(cad_variant, "--variant"), "build option"
    else:
        variant, variant_from = check_variant(cy.get("cad_variant"), "%s: cad_variant" % cfg_name), cfg_name if cy.get("cad_variant") else "default"
    files = {}
    for p in (die_file, cfg_file):
        st = os.stat(p)
        files[os.path.basename(p)] = dict(sha256=sha256_file(p), size=st.st_size,
                                          mtime=datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"))
    cards = {}
    lib_path = materials_library or default_materials_library()
    mats = cy.get("materials") or {}
    if mats and os.path.exists(lib_path):
        lib = yaml.safe_load(open(lib_path, encoding="utf-8")) or {}
        for slot, card in mats.items():
            for cat, d in lib.items():
                if isinstance(d, dict) and card in d:
                    cards[card] = dict(category=cat, **{k: x for k, x in d[card].items() if k != "bh_curve"})
        files["materials_library.yaml"] = dict(sha256=sha256_file(lib_path), size=os.path.getsize(lib_path),
                                               mtime=datetime.datetime.fromtimestamp(os.path.getmtime(lib_path)).isoformat(timespec="seconds"),
                                               cards_used=sorted(cards))
    bcards = {}
    blib = bearings_library or default_bearings_library()
    cad_ov = clean_cad_overrides(cy.get(CAD_OVERRIDES_KEY))
    used = sorted({str(v.get("card")) for k, v in (cy.get("bearings") or {}).items() if isinstance(v, dict) and v.get("card")})
    if cad_ov.get(BEARING_CARD_KEY):                           # CAD-only bearing choice: drawn after this card, the EM bearings stay
        used = sorted(set(used) | {cad_ov[BEARING_CARD_KEY]})
    if used and os.path.exists(blib):
        lib = yaml.safe_load(open(blib, encoding="utf-8")) or {}
        flat = {}
        for k, v in lib.items():
            if isinstance(v, dict):
                if any(c in v for c in used):
                    flat.update({c: v[c] for c in used if c in v})
                elif k in used:
                    flat[k] = v
        for c in used:
            if c in flat and isinstance(flat[c], dict):
                bcards[c] = {k: flat[c].get(k) for k in ("d", "D", "B", "d_m", "type", "description") if k in flat[c]}
        files["bearings_library.yaml"] = dict(sha256=sha256_file(blib), size=os.path.getsize(blib),
                                              mtime=datetime.datetime.fromtimestamp(os.path.getmtime(blib)).isoformat(timespec="seconds"),
                                              cards_used=sorted(bcards))
    return dict(die=die, config=cfg_name, variant=config_stem(config), cad_variant=variant, cad_variant_from=variant_from, geometry=geo,
                geometry_overrides=cy.get("geometry_overrides") or {}, die_geometry=dy.get("geometry") or {},
                materials=mats, winding=cy.get("winding") or {}, bearings=cy.get("bearings") or {},
                cad_overrides=cad_ov, bearing_cards=bcards, material_cards=cards, files=files, dies_dir=dies_dir)


def clearance_rows(values, reference=None):
    """The CAD-only assembly clearances among ``values`` ({name: mm}), each classified as
    ``CAD_ONLY_CLEARANCE_LABEL`` - informational rows of the review report, never a difference."""
    out = []
    for name in sorted(CAD_ONLY_CLEARANCES):
        if name in values:
            row = dict(name=name, freecad=round(values[name], 9), classification=CAD_ONLY_CLEARANCE_LABEL,
                       note=CAD_ONLY_CLEARANCES[name])
            if reference is not None and name in reference:
                row["reference"] = round(reference[name], 9)
            out.append(row)
    return out


def parameter_fingerprint(eff, mp):
    """What the CAD depends on: the primary geometry rows + materials + winding.  Same store values -> same hash."""
    rows = {k: v for k, _f, v, _u, _d in primary_rows(eff["geometry"], mp)}
    ov = clean_cad_overrides(eff.get("cad_overrides"))
    what = dict(rows=rows, materials=eff["materials"], winding=eff["winding"])
    if ov:                                                      # unchanged hash for a motor without CAD-only edits
        what["cad_overrides"] = ov
    if eff.get("cad_variant", DEFAULT_CAD_VARIANT) != DEFAULT_CAD_VARIANT:       # a full build keeps its hash (no rebuild of full models)
        what["cad_variant"] = eff["cad_variant"]
    return dict(geo_sig=geo_sig(eff["geometry"]), geo_sig_hash=geo_sig_hash(geo_sig(eff["geometry"])),
                cad_param_hash=canonical_hash(what), cad_overrides_hash=cad_overrides_hash(ov),
                cad_variant=eff.get("cad_variant", DEFAULT_CAD_VARIANT))


# ----------------------------------------------------------------------------------------------- profile (pull)
def restrict_fusion_parts(prof, die):
    """`profile.fusion_parts` (Fusion STEP bodies, template A.7.7) with a `dies` list belongs to those dies only: any other die that shares the
    reference profile (the CIANO14 40 reference is the fall-back of every die without its own) builds the template parts.  Edits `prof` in place;
    returns True when the Fusion parts stay."""
    fp = prof.get("fusion_parts")
    if fp and fp.get("dies") and die not in fp["dies"]:
        del prof["fusion_parts"]
        return False
    return bool(fp)


def apply_fusion_param_overrides(pj):
    """`fusion_parts.param_overrides` = {row: expression}: Params rows of the TEMPLATE parts that must follow the Fusion body (e.g. the screws sit on the
    bolt circle of the Fusion holder holes, 14.8431907 mm, where the template row says 14.85).  Applied only while the Fusion parts are in use."""
    fp = pj["profile"].get("fusion_parts") or {}
    rows = {p["name"]: p for sec in SECTIONS for p in pj.get(sec, [])}
    for name, expr in (fp.get("param_overrides") or {}).items():
        if name not in rows:
            raise KeyError("fusion_parts.param_overrides: no Params row %r" % name)
        rows[name]["freecad_expression"] = expr
        rows[name]["source"] = "Fusion part geometry (profile.fusion_parts.param_overrides)"


def make_profile(eff, mp, base_profile=None, fusion_values=None, stamp=None, motor_id=None):
    """Store -> (profile dict for the FreeCAD template, review report).  Where a formula of the Fusion reference
    profile already gives the simulation value it is kept (Fusion intent); any other value becomes a constant."""
    ref_base, ref_fv = reference_for(eff["die"])
    if not (base_profile or os.path.exists(ref_base)):
        raise FileNotFoundError("%s: %s" % (ref_base, reference_missing_message()))
    base = json.load(open(base_profile or ref_base, encoding="utf-8"))
    fus = {}
    fv = fusion_values or ref_fv
    if fv and os.path.exists(fv):
        fus = {p["name"]: p["value"] for p in json.load(open(fv, encoding="utf-8"))}
    pj = copy.deepcopy(base)
    if restrict_fusion_parts(pj["profile"], eff["die"]):
        apply_fusion_param_overrides(pj)
    params = {p["name"]: p for sec in SECTIONS for p in pj.get(sec, [])}
    geo = eff["geometry"]
    rows = primary_rows(geo, mp)
    report = []
    before = evaluate({n: p["freecad_expression"] for n, p in params.items()})
    for key, fname, v, unit, desc in rows:
        p = params.get(fname)
        row = dict(sim_key=key, name=fname, sim=v, fusion=fus.get(fname), unit=unit,
                   sim_file=eff["config"] if key in eff["geometry_overrides"] else "die.yaml")
        if p is None:
            row.update(freecad=None, status="sim only - " + NO_CAD.get(key, "no CAD parameter"))
        else:
            row["freecad_before"] = round(before[fname], 9)
            if not _eq(before[fname], v):
                row["expression_before"] = p["freecad_expression"]
                p["freecad_expression"] = _fmt(v, unit)
            p["source"] = "simulation %s/%s:%s" % (eff["die"], row["sim_file"], key)
        report.append(row)
    # documented deviations of the die's reference profile: simulation values the template cannot build (set to the buildable value,
    # kept visible in the report and in the row's source) - e.g. CIANO14 50 rotor_fill_r
    for dn, dd in (pj.pop("deviations", None) or {}).items():
        if dn in params:
            params[dn]["freecad_expression"] = dd["expr"]
            params[dn]["source"] = "simulation value NOT modelled: " + dd["why"]
            for row in report:
                if row["name"] == dn:
                    row["deviation"] = dd["why"]
    bearing_rows = bearing_profile_rows(eff, params, report)
    cad_applied = apply_cad_overrides(params, eff.get("cad_overrides"), eff["die"], eff["variant"])
    vals = evaluate({n: p["freecad_expression"] for n, p in params.items()})
    for n, p in params.items():
        p["value"] = round(vals[n], 9)
    for row in report:
        if row["name"] in params:
            row["freecad"] = round(vals[row["name"]], 9)
            sim_ok = _eq(row["freecad"], row["sim"]) or bool(row.get("deviation"))
            fus_ok = _eq(row["fusion"], row["sim"]) if row["fusion"] is not None else None
            row["status"] = ("ok" if sim_ok else "FreeCAD != sim") + ("; DEVIATION, not modelled" if row.get("deviation") else "") + ("" if fus_ok in (True, None) else
                                                                      "; Fusion open model differs (import the CSV)")
    derived = []
    for k, e in DERIVED_EQ.items():
        if k in geo:
            fvv = evaluate(dict({n: p["freecad_expression"] for n, p in params.items()}, _x=e))["_x"]
            derived.append(dict(sim_key=k, freecad_expression=e, sim=geo[k], freecad=round(fvv, 9),
                                status="ok" if _eq(fvv, geo[k], 1e-9) else "DIFFERENT"))
    excluded = [dict(sim_key=k, sim=geo.get(k), freecad=(params[k]["value"] if k in params else None),
                     note="excluded from the Fusion export by motor_ai_sim (FUSION_EXCLUDED_NAMES); not synced")
                for k in mp["fusion_excluded"] if k in geo]
    mats = dict(pj["profile"].get("materials", {}))
    mat_rows = []
    for slot, body in MAT_BODIES.items():
        card = eff["materials"].get(slot)
        if card:
            mat_rows.append(dict(body=body, sim_slot=slot, sim_card=card, before=mats.get(body),
                                 fusion=FUSION_MATS.get(body)))
            mats[body] = card
    prof = pj["profile"]
    mid = motor_id or "%s_%s" % (slug(eff["die"]), eff["variant"])
    stamp = stamp or datetime.datetime.now().isoformat(timespec="seconds")
    fp = parameter_fingerprint(eff, mp)
    fusion_files = (prof.get("fusion_parts") or {}).get("files") or {}
    kit = eff.get("cad_variant", DEFAULT_CAD_VARIANT) == "frameless"
    if kit:
        prof["cad_variant"] = "frameless"                    # only a frameless profile carries the key: full profiles are unchanged
    prof.update(motor_id=mid, profile_file=mid, doc_name=mid,
                variant="%s (simulation die %s, config %s)%s" % (eff["variant"], eff["die"], eff["config"], " [" + FRAMELESS_LABEL + "]" if kit else ""),
                revision="B.0", status="parameters from the simulation store; geometry template validated against Fusion",
                materials=mats, material_cards={c: eff["material_cards"][c] for c in eff["materials"].values()
                                                if c in eff["material_cards"]},
                winding=eff["winding"], generated=stamp)
    prof["source"] = dict(prof.get("source", {}), simulation=dict(
        die=eff["die"], config=eff["config"], store=eff.get("dies_dir"), files=eff["files"], fingerprint=fp,
        mapping="motor_ai_sim config/fusion_param_map.yaml + DERIVED_GEOMETRY_NAMES + FUSION_EXCLUDED_NAMES",
        rule="simulation store is authoritative (owner 2026-10-12); Fusion = template geometry reference"))
    pj.setdefault("history", []).append(dict(date=stamp, action="motor_ai_sim.cad.store.make_profile %s/%s" % (eff["die"], eff["variant"]),
                                             changes=[dict(name=r["name"], old=r.get("freecad_before"), new=r.get("freecad"))
                                                      for r in report if r.get("freecad_before") is not None
                                                      and not _eq(r["freecad_before"], r["freecad"])]))
    res = dict(die=eff["die"], variant=eff["variant"], motor_id=mid, generated=stamp, fingerprint=fp,
               parameters=report, derived_cross_check=derived, excluded=excluded, materials=mat_rows, bearings=bearing_rows,
               assembly_clearances=clearance_rows(vals), cad_overrides=dict(applied=cad_applied,
                                                                               bearing_card=(eff.get("cad_overrides") or {}).get(BEARING_CARD_KEY)),
               summary=dict(n=len(report),
                            freecad_equals_sim=all(r["status"].startswith("ok") for r in report if r.get("freecad") is not None),
                            changed_vs_fusion_reference=[r["name"] for r in report if r.get("freecad_before") is not None
                                                         and not _eq(r["freecad_before"], r["freecad"])],
                            fusion_differs_from_sim=[r["name"] for r in report if r.get("fusion") is not None
                                                     and not _eq(r["fusion"], r["sim"])],
                            sim_only=[r["name"] for r in report if r.get("freecad") is None],
                            not_drawn=features_not_drawn(geo, fusion_files),
                            fusion_bodies_differ=fusion_bodies_differ(report, fusion_files),
                            derived_all_equal=all(d["status"] == "ok" for d in derived)))
    return pj, res


def drawn_bearing_cards(eff):
    """Names of the bearing cards a model is drawn after: the CAD-only choice (Geometry > Full), else the simulated bearings in the order
    A, B.  The template has one bearing type: it draws both after the first."""
    chosen = (eff.get("cad_overrides") or {}).get(BEARING_CARD_KEY)
    if chosen:
        return [str(chosen)]
    return [str(v["card"]) for _k, v in sorted((eff.get("bearings") or {}).items()) if isinstance(v, dict) and v.get("card")]


def bearing_profile_rows(eff, params, report):
    """Stage 3: bearing_d / bearing_D / bearing_B from the bearing card of the config (bearings A; B must be the same card,
    the template has one bearing type).  Without a card in the store: the standard 618/8 dimensions, stated."""
    if "bearing_d" not in params:
        return []
    cards = drawn_bearing_cards(eff)                           # a CAD-only choice wins: the EM friction model keeps its own
    card = cards[0] if cards else None
    data = (eff.get("bearing_cards") or {}).get(card) if card else None
    rows = []
    if data and all(data.get(k) is not None for k in BEARING_ROWS):
        src = "simulation %s/%s bearings -> bearings_library.yaml %s" % (eff["die"], eff["config"], card)
    elif reference_for(eff["die"])[0] != BASE_PROFILE:
        # the die has its own Fusion reference (e.g. CIANO28 85: bearing 61707-2RS1, not in the bearings library): its bearing rows stay
        for key, name in BEARING_ROWS.items():
            params[name]["source"] = "die Fusion reference (no bearing card in the store%s)" % (" for %s" % card if card else "")
            rows.append(dict(card=card, field=key, name=name, value=None, expression_before=params[name]["freecad_expression"],
                             source=params[name]["source"]))
        return rows
    else:
        data, src = BEARING_618_8, "standard 618/8 dimensions (no bearing card in the store%s)" % (
            " for %s" % card if card else "")
    for key, name in BEARING_ROWS.items():
        p = params[name]
        before = p["freecad_expression"]
        p["freecad_expression"] = number_text(data[key]) + " mm"
        p["source"] = src
        rows.append(dict(card=card, field=key, name=name, value=float(data[key]), expression_before=before, source=src))
    if len(set(cards)) > 1:
        rows.append(dict(warning="bearings A and B use different cards (%s); the template builds both with %s" % (cards, card)))
    return rows


# ----------------------------------------------------------------------------------------------- back (owner edits)
#: Limits of an FCStd read (security review 2026-10-20, F5: the archive size alone does not bound the expanded XML).  Sized
#: from the real models (2026-10-20): Document.xml 0.52-3.62 MB (CILN28 G2 L40 the largest), 4 908-33 436 XML elements,
#: 111-414 Params cells.  Each limit is about 4x / 6x / 12x the largest real file.
MAX_DOCUMENT_XML_BYTES = 16_000_000
MAX_XML_ELEMENTS = 200_000
MAX_SHEET_CELLS = 5_000
_XML_CHUNK = 64 * 1024


class FcstdLimitError(ValueError):
    """An FCStd beyond the read limits.  ``status`` = the HTTP answer: 413 (Document.xml too large), 422 (too complex)."""

    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def _document_xml_chunks(source, max_bytes):
    """Document.xml of an FCStd zip in chunks, never more than ``max_bytes`` decompressed: the declared size is checked first,
    then the stream itself is counted (a header that under-states the size cannot make the read run past the limit)."""
    import zipfile
    with zipfile.ZipFile(source) as z:
        info = z.getinfo("Document.xml")                                   # KeyError: not a FreeCAD file
        if info.file_size > max_bytes:
            raise FcstdLimitError("Document.xml expands to %d bytes; the limit is %d" % (info.file_size, max_bytes), 413)
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):     # the others are not unpacked in pieces by every Python
            raise FcstdLimitError("Document.xml is packed in a way FreeCAD does not use", 422)
        total = 0
        with z.open(info) as fh:
            while True:
                chunk = fh.read(min(_XML_CHUNK, max_bytes + 1 - total))
                if not chunk:
                    return
                total += len(chunk)
                if total > max_bytes:
                    raise FcstdLimitError("Document.xml expands to more than %d bytes" % max_bytes, 413)
                yield chunk


class _CellsDone(Exception):
    """Internal: the wanted sheet's cells have been read; stop parsing."""


def read_fcstd_cells(source, sheet=None):
    """[(alias, content)] of the aliased spreadsheet cells of an FCStd, streamed and bounded (no tree is built).

    ``sheet`` = the name of one spreadsheet object: only the first ``cells`` property of that object is read (what
    :func:`read_fcstd_params` always did); ``None`` = every aliased cell of every sheet, in document order.  Refused with
    :class:`FcstdLimitError`: Document.xml over :data:`MAX_DOCUMENT_XML_BYTES` (413), more than :data:`MAX_XML_ELEMENTS` elements
    or :data:`MAX_SHEET_CELLS` aliased cells (422).  A DOCTYPE / entity declaration (FreeCAD writes none) or malformed XML is a
    ValueError.  Raises KeyError when the sheet is absent."""
    from xml.parsers import expat
    max_bytes, max_elems, max_cells = MAX_DOCUMENT_XML_BYTES, MAX_XML_ELEMENTS, MAX_SHEET_CELLS
    st = {"n": 0, "sheet_obj": 0, "cells_prop": 0, "found": False}
    stack = []
    out = []

    def start(tag, attrs):
        st["n"] += 1
        if st["n"] > max_elems:
            raise FcstdLimitError("Document.xml has more than %d XML elements" % max_elems, 422)
        flag = None
        if tag == "Object" and (sheet is None or attrs.get("name") == sheet):
            st["sheet_obj"] += 1
            flag = "obj"
        elif tag == "Property" and attrs.get("name") == "cells" and (sheet is None or st["sheet_obj"]):
            st["cells_prop"] += 1
            flag = "cells"
        elif tag == "Cell" and (sheet is None or st["cells_prop"]) and attrs.get("alias"):
            out.append((attrs["alias"], attrs.get("content") or ""))
            if len(out) > max_cells:
                raise FcstdLimitError("the spreadsheet has more than %d aliased cells" % max_cells, 422)
        stack.append(flag)

    def end(_tag):
        flag = stack.pop()
        if flag == "obj":
            st["sheet_obj"] -= 1
        elif flag == "cells":
            st["cells_prop"] -= 1
            if sheet is not None:
                st["found"] = True
                raise _CellsDone()

    def refuse(*_a):
        raise ValueError("Document.xml carries a DOCTYPE / entity declaration; a FreeCAD file has none")

    p = expat.ParserCreate()
    p.StartElementHandler, p.EndElementHandler = start, end
    p.StartDoctypeDeclHandler = p.EntityDeclHandler = refuse
    chunks = _document_xml_chunks(source, max_bytes)
    try:
        for chunk in chunks:
            p.Parse(chunk, False)
        p.Parse(b"", True)
    except _CellsDone:
        pass
    except expat.ExpatError as exc:
        raise ValueError("Document.xml is not well-formed XML: %s" % exc) from exc
    finally:
        chunks.close()                                                     # closes the zip at once, also on an early stop
    if sheet is not None and not st["found"]:
        raise KeyError("no %s sheet in the FreeCAD file" % sheet)
    return out


def read_fcstd_params(path, sheet="Params"):
    """{alias: expression} of the Params spreadsheet of an FCStd (zip / Document.xml), no FreeCAD needed.  Bounded: see
    :func:`read_fcstd_cells`."""
    return {a: c.lstrip("=") for a, c in read_fcstd_cells(path, sheet)}


def back(eff, mp, cells, out_dir, propose=False, origin="?", base_profile=None):
    """cells = {alias: expression} of the owner's Params.  Writes the review files into out_dir (never the store) and
    returns the result.  With propose also a Fusion CSV and a patch YAML (NOT applied anywhere)."""
    vals = evaluate(cells)
    geo = eff["geometry"]
    rows = primary_rows(geo, mp)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    diff, same, missing = [], 0, []
    configs = list_configs(eff["dies_dir"], eff["die"]) if os.path.isdir(os.path.join(eff["dies_dir"], eff["die"])) else []
    for key, fname, v, unit, desc in rows:
        if fname not in vals:
            missing.append(key)
            continue
        fv = vals[fname]
        if _eq(fv, v):
            same += 1
            continue
        diff.append(dict(sim_key=key, name=fname, sim=v, freecad=round(fv, 9), delta=round(fv - v, 9), unit=unit,
                         expression=cells[fname],
                         target=("%s geometry_overrides" % eff["config"]) if key in eff["geometry_overrides"]
                         else "die.yaml geometry (affects every config of the die: %s)" % ", ".join(configs)))
    base_profile = base_profile or reference_for(eff["die"])[0]
    base = {p["name"]: p for sec in SECTIONS
            for p in json.load(open(base_profile, encoding="utf-8")).get(sec, [])}
    mapped = {mp["map"].get(k, k) for k in geo}
    cad_only = [dict(name=n, freecad=round(vals[n], 9), role=base.get(n, {}).get("role", "added by owner"),
                     expression=cells[n]) for n in sorted(vals) if n not in mapped and n in cells
                and base.get(n, {}).get("role") in ("input", None) and n not in BEARING_ROWS.values()
                and n not in CAD_ONLY_CLEARANCES]
    # mechanics rows (CAD only, no simulation key): differences against the CAD reference profile, target = that profile
    bvals = evaluate({n: p["freecad_expression"] for n, p in base.items()})
    mechanics = [dict(name=n, freecad=round(vals[n], 9), reference=round(bvals[n], 9), expression=cells[n],
                      target="CAD reference profile cad/reference/%s (mechanics, not in the simulation)" % os.path.basename(
                          base_profile))
                 for n in sorted(vals) if n in cells and base.get(n, {}).get("role") == "mechanics" and not _eq(vals[n], bvals[n])
                 and n not in CAD_ONLY_CLEARANCES]
    cards = (eff.get("bearing_cards") or {})
    bearing = []
    for key, name in BEARING_ROWS.items():
        if name in vals:
            card = next(iter(sorted(cards)), None)
            sim = float(cards[card][key]) if card and cards[card].get(key) is not None else float(BEARING_618_8[key])
            if not _eq(vals[name], sim):
                bearing.append(dict(name=name, freecad=round(vals[name], 9), card=card, card_value=sim,
                                    target="config bearings: choose another card in bearings_library.yaml (cards are not edited "
                                           "from CAD)"))
    res = dict(die=eff["die"], variant=eff["variant"], origin=origin, generated=stamp, store_files=eff["files"],
               compared=len(rows), equal=same, differences=diff, not_in_freecad=missing, cad_only_inputs=cad_only,
               mechanics=mechanics, bearing=bearing,
               assembly_clearances=clearance_rows({n: vals[n] for n in vals if n in cells}, bvals),
               note="read-only: nothing was written to the simulation store; a proposal (if any) is applied by the "
                    "orchestrator after the owner confirms it")
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.join(out_dir, "%s_back_%s" % (eff["variant"], stamp))
    with open(stem + ".csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["parameter", "sim_key", "simulation", "freecad", "delta", "unit", "freecad_expression", "where in the simulation"])
        for d in diff:
            from motor_ai_sim.spreadsheet_text import csv_safe_row
            w.writerow(csv_safe_row([d["name"], d["sim_key"], number_text(d["sim"]), number_text(d["freecad"]), "%g" % d["delta"],
                                     d["unit"], d["expression"], d["target"]]))
    res["files"] = [stem + ".json", stem + ".csv"]
    if propose and (diff or mechanics):
        prow = [(k, f, (vals[f] if f in vals else v), u, d) for k, f, v, u, d in rows]
        pstem = os.path.join(out_dir, "%s_proposal_%s" % (eff["variant"], stamp))
        fusion_csv(prow, pstem + "_fusion_params.csv")
        ddir = os.path.join(eff["dies_dir"], eff["die"])
        L = ["# PROPOSAL ONLY - not applied.  Generated by motor_ai_sim.cad (back --propose) from %s (%s)." % (origin, stamp),
             "# The orchestrator applies it to the store after the owner confirms; nothing here writes the store.",
             "die: %s" % json.dumps(eff["die"]), "variant: %s" % eff["variant"], "changes:"]
        by_file = {}
        for d in diff:
            f = (ddir + "/" + eff["config"], "geometry_overrides") if d["sim_key"] in eff["geometry_overrides"] \
                else (ddir + "/die.yaml", "geometry")
            by_file.setdefault(f, []).append(d)
        for (fp, sec), ds in by_file.items():
            L += ["  - file: %s" % json.dumps(fp), "    section: %s" % sec, "    set:"]
            for d in ds:
                L.append("      %s: %s   # was %s (FreeCAD expression: %s)" % (d["sim_key"], number_text(d["freecad"]),
                                                                             number_text(d["sim"]), d["expression"]))
        if mechanics:
            L += ["mechanics:   # CAD-only rows -> %s" % mechanics[0]["target"]]
            for d in mechanics:
                L.append("  %s: %s   # reference %s (FreeCAD expression: %s)" % (d["name"], number_text(d["freecad"]),
                                                                            number_text(d["reference"]), d["expression"]))
        if any(sec == "geometry" for (_, sec) in by_file):
            L.append("warnings:\n  - die.yaml changes affect every configuration of the die (%s)" % ", ".join(configs))
        with open(pstem + ".patch.yaml", "w", encoding="utf-8") as fh:
            fh.write("\n".join(L) + "\n")
        res["files"] += [pstem + "_fusion_params.csv", pstem + ".patch.yaml"]
    with open(stem + ".json", "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    return res
