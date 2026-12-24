"""The standard motor designation, generated from the stored parameters (owner 2026-11-16, format confirmed the same day).

    <letters><poles> <stator OD>_<stack length> <turns><F|R><connection><Y|D> [Rev X]
    e.g.  CILN28 200_40 24F4SY      CIANO28 80_12 60R4SY      CIANDO56 400_90 15F4S2PY

Letters, in this order (the MOTRES price list, "Decoding of the motor name"):

====  ==========================================  =====================================================================
pos   meaning                                     where it comes from
====  ==========================================  =====================================================================
1     C concentrated / D distributed winding      parameters: slots per pole per phase q < 1 -> C, else D
2     I inrunner / O outrunner                    parameters: rotor outer radius vs stator inner radius
3     A air / L liquid / O oil cooling            the die name (no stored parameter holds the cooling class yet)
4     G grain-oriented / N non-oriented / C FeCo  parameters: the stator core material card
5     D double winding (two 3-phase sets)         NOT GENERATED (owner 2026-11-17: "let us remove D for now, we will
                                                  simply show more turns"); a typed or stored name with D still decodes
6     O open construction ONLY                    the die name (no stored parameter yet); a closed motor has no letter
7     F ferrite magnets                           parameters: the magnet card; omitted for NdFeB
8     A aluminium coils                           parameters: the slot conductor; omitted for copper
====  ==========================================  =====================================================================

Then the pole count, the stator core OD and the stack length (mm), and the winding code: turns per coil
(``winding.turns_per_coil``, the electrical series turns), ``F`` flat (rectangular) or ``R`` round wire (a round wire is
modelled as a square conductor: equal width and height), the coil connection inside a phase (``4S``, ``2S2P``, ``4P``) and
``Y`` star / ``D`` delta.

A double winding (two 3-phase sets, ``winding.phases = 6``) has no letter of its own: the turns of BOTH sets are counted
together (turns per coil x 2) and the connection is the one inside ONE set (the stored six-phase label counts the two
sets as two parallel paths: ``4S-2P`` on 48 slots is 4 coils in series in each set).  The 400 mm two-set motor with
15 turns per coil, stored ``4S-2P``, reads ``... 30F4SY``.  :func:`canonical` turns an older name with ``D`` into this
form, so a result stamped before the change is not "computed for another name" because of the convention alone.  ``Rev X`` is the product revision when the motor has one (``motor_revisions``).

BUILT CONDUCTOR (owner 2026-12-15, ``built_conductor``): a motor computed with a rectangular conductor and BUILT with round wire of the same
copper area keeps its MODEL designation in ``designation`` (``...F...``: what every result was computed for and is stamped with, so no
result reads "computed for another name"), and carries the shown name in ``built.designation`` (``...R...``) with the line "computed with
an equal-area rectangular conductor a x b mm" (``built.note``).  :func:`display_designation` is the name a page, a datasheet or the factory
shows.

The designation is NEVER typed and never stored as the motor's key: it is computed from the parameters at every read, so
an edit of turns, connection, wire form, star / delta or stack length changes it at once.  A letter that cannot be decided
is ``?`` and the designation is marked incomplete; nothing is guessed.  :func:`check` compares the stored die and
configuration NAMES with the parameters (read-only report; nothing is renamed).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

UNKNOWN = "?"

#: letters of the die name: winding, rotor, cooling, steel, [double], [open], [ferrite], [aluminium], poles
_DIE_NAME = re.compile(r"^(?P<w>[CD])(?P<r>[IO])(?P<c>[ALO])(?P<s>[GNC])(?P<d>D?)(?P<o>O?)(?P<f>F?)(?P<a>A?)(?P<poles>\d+)(?=\s|$)")
_DESIGNATION = re.compile(
    r"^(?P<w>[CD?])(?P<r>[IO?])(?P<c>[ALO?])(?P<s>[GNC?])(?P<d>D?)(?P<o>[O?]?)(?P<f>[F?]?)(?P<a>A?)(?P<poles>\d+)"
    r" (?P<od>\d+(?:\.\d+)?)_(?P<length>\d+(?:\.\d+)?)"
    r" (?P<turns>\d+)(?P<wire>[FR?])(?P<conn>\d+[SP](?:\d+P)?)(?P<sd>[YD?])"
    r"(?: Rev (?P<rev>[A-Z]+))?$")


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def _mm(v: Optional[float]) -> str:
    if v is None:
        return UNKNOWN
    return str(int(round(v))) if abs(v - round(v)) < 1e-6 else f"{v:g}"


def geometry_of(die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The effective geometry: the die's geometry with the configuration's overrides on top (an empty override says
    nothing: the die's value stands); slots / poles from the segments when only those are given (a headless run's
    machine), and the radii from the primaries through the app's one derived-geometry function (stored derived values go
    stale, and a payload geometry carries primaries only)."""
    g = dict((die_doc or {}).get("geometry") or {})
    g.update({k: v for k, v in ((cfg_doc or {}).get("geometry_overrides") or {}).items() if v is not None})
    for total, per in (("num_slots", "num_slots_per_segment"), ("num_poles", "num_poles_per_segment")):
        if _num(g.get(total)) is None and _num(g.get(per)) is not None and _num(g.get("num_seg")) is not None:
            g[total] = int(_num(g[per]) * _num(g["num_seg"]))
    try:
        from motor_ai_sim.geometry.motor_geometry import derived_geometry
        fresh = derived_geometry(g)
        for k in ("stator_outer_radius", "stator_inner_radius", "rotor_outer_radius"):
            if fresh.get(k) is not None:
                g[k] = fresh[k]
    except Exception:                                       # noqa: BLE001 - no derivation: the stored values stand
        pass
    return g


def _library() -> Dict[str, Any]:
    try:
        from motor_ai_sim import materials
        return materials._load() or {}
    except Exception:                                       # noqa: BLE001 - no library: the letters stay unknown
        return {}


def _card(lib: Mapping[str, Any], category: str, name: Any) -> Optional[Mapping[str, Any]]:
    name = str(name or "")
    cards = lib.get(category) or {}
    if name in cards:
        return cards[name]
    base = re.sub(r"_\d+C$", "", name)                      # a magnet grade at a temperature: N52UH_150C -> N52UH
    return cards.get(base)


def steel_letter(lib: Mapping[str, Any], name: Any) -> str:
    card = _card(lib, "steel", name)
    if not card:
        return UNKNOWN
    text = f"{name} {card.get('description') or ''}".lower()
    if card.get("form") not in (None, "lamination"):
        return UNKNOWN                                      # SMC / solid steel: not in the code
    if any(k in text for k in ("cofe", "co-fe", "vacodur", "vacoflux", "hiperco", "cobalt")):
        return "C"
    if "non-oriented" in text or "ngo" in text:
        return "N"
    if "grain-oriented" in text or "grain oriented" in text:
        return "G"
    if "si-steel" in text or "electrical steel" in text:
        return "N"
    return UNKNOWN


def is_ferrite(lib: Mapping[str, Any], name: Any) -> Optional[bool]:
    card = _card(lib, "magnet", name)
    if not card:
        return None
    text = f"{name} {card.get('description') or ''} {card.get('family') or ''}".lower()
    return "ferrite" in text


def connection_code(conn: Any, *, sets: int = 1) -> Optional[str]:
    """``4S`` / ``2S2P`` / ``4P`` of a stored connection label; for ``sets`` = 2 the code inside ONE set (the six-phase
    label counts the two sets as parallel paths, so they are divided out; None when they do not divide)."""
    from motor_ai_sim.winding import parse_connection
    try:
        n_par, n_ser = parse_connection(str(conn or ""))
    except ValueError:
        return None
    if sets > 1:
        if n_par % sets:
            return None
        n_par //= sets
    if n_par == 1:
        return f"{n_ser}S"
    if n_ser == 1:
        return f"{n_par}P"
    return f"{n_ser}S{n_par}P"


def die_name_letters(die_name: str) -> Optional[Dict[str, str]]:
    m = _DIE_NAME.match(str(die_name or ""))
    return m.groupdict() if m else None


def describe(die_name: str, die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any], *, rev: Optional[str] = None,
             library: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """The designation and every segment with its source; pure apart from the material library read."""
    lib = _library() if library is None else library
    g = geometry_of(die_doc, cfg_doc)
    w = dict((cfg_doc or {}).get("winding") or {})
    mats = dict((cfg_doc or {}).get("materials") or {})
    from_name = die_name_letters(die_name) or {}
    seg: Dict[str, Dict[str, Any]] = {}

    def put(key: str, value: str, source: str, **extra: Any) -> None:
        seg[key] = {"value": value, "source": source if value != UNKNOWN else "unknown", **extra}

    slots, poles = _num(g.get("num_slots")), _num(g.get("num_poles"))
    phases = int(_num(w.get("phases")) or 3)
    sets = 2 if phases == 6 else 1
    if slots and poles:
        q = slots / (poles * 3)
        put("winding", "C" if q < 1 else "D", "parameters", slots=int(slots), q=round(q, 4))
    else:
        put("winding", UNKNOWN, "unknown")
    r_rot, r_sta = _num(g.get("rotor_outer_radius")), _num(g.get("stator_inner_radius"))
    put("rotor", UNKNOWN if r_rot is None or r_sta is None else ("I" if r_rot < r_sta else "O"), "parameters")
    put("cooling", from_name.get("c") or UNKNOWN, "die_name")
    put("steel", steel_letter(lib, mats.get("stator_core")), "parameters", material=str(mats.get("stator_core") or ""))
    put("double", "", "parameters", phases=phases)          # no letter D for now (module doc): shown in the turns
    put("open", ("O" if from_name.get("o") else "") if from_name else UNKNOWN, "die_name")
    fer = is_ferrite(lib, mats.get("magnet"))
    put("ferrite", UNKNOWN if fer is None else ("F" if fer else ""), "parameters", material=str(mats.get("magnet") or ""))
    slot_mat = str(mats.get("slot") or "copper").lower()
    put("aluminium", "A" if slot_mat.startswith("alumin") else "", "parameters", material=slot_mat)
    put("poles", _mm(poles), "parameters")
    od = _num(g.get("stator_diameter"))
    if od is None and _num(g.get("stator_outer_radius")) is not None:
        od = 2 * float(g["stator_outer_radius"])
    put("od", _mm(od), "parameters")
    put("length", _mm(_num(g.get("motor_length"))), "parameters")
    try:
        from motor_ai_sim.winding import turns_per_coil
        turns = turns_per_coil(g)
    except Exception:                                       # noqa: BLE001 - an unreadable geometry: unknown turns
        turns = 0
    put("turns", str(turns * sets) if turns > 0 else UNKNOWN, "parameters", per_set=turns or None, sets=sets)
    ww, wh = _num(g.get("wire_width")), _num(g.get("wire_height"))
    put("wire", UNKNOWN if not ww or not wh else ("R" if abs(ww - wh) < 1e-9 else "F"), "parameters",
        width_mm=ww, height_mm=wh)
    put("connection", connection_code(w.get("connection"), sets=sets) or UNKNOWN, "parameters", stored=str(w.get("connection") or ""),
        sets=sets)
    sd = str(w.get("star_delta") or "star").lower()
    put("star_delta", {"star": "Y", "delta": "D"}.get(sd, UNKNOWN), "parameters")
    if rev:
        put("rev", str(rev), "motor_revisions")

    letters = "".join(seg[k]["value"] for k in ("winding", "rotor", "cooling", "steel", "double", "open", "ferrite", "aluminium"))
    family = f"{letters}{seg['poles']['value']} {seg['od']['value']}"
    code = f"{seg['turns']['value']}{seg['wire']['value']}{seg['connection']['value']}{seg['star_delta']['value']}"
    text = f"{family}_{seg['length']['value']} {code}" + (f" Rev {rev}" if rev else "")
    unknown = sorted(k for k, s in seg.items() if s["value"] == UNKNOWN)
    out = {"designation": text, "complete": not unknown, "unknown": unknown, "family": family, "segments": seg,
           "die_name_parsed": bool(from_name)}
    from motor_ai_sim import built_conductor as BC
    mk = BC.read(cfg_doc or {}, g)
    if mk and mk.get("valid") and seg["wire"]["value"] == "F":
        code_b = f"{seg['turns']['value']}R{seg['connection']['value']}{seg['star_delta']['value']}"
        out["built"] = {"designation": f"{family}_{seg['length']['value']} {code_b}" + (f" Rev {rev}" if rev else ""),
                        "shape": mk["shape"], "diameter_mm": mk["diameter_mm"], "note": BC.note(mk)}
    elif mk and not mk.get("valid"):
        out["built_invalid"] = mk.get("reason")                 # a stored marker that no longer matches the model: not applied
    return out


def display_designation(described: Mapping[str, Any]) -> str:
    """The name a page, a datasheet, a catalog row or the factory SHOWS: the built one when a built-conductor marker applies, else the
    model designation (``describe`` / ``for_motor``)."""
    built = (described or {}).get("built") if isinstance(described, Mapping) else None
    return str((built or {}).get("designation") or (described or {}).get("designation") or "")


def parse(designation: str) -> Optional[Dict[str, Any]]:
    """The fields of a designation (the decoder's input); None when it is not one."""
    m = _DESIGNATION.match(str(designation or "").strip())
    if not m:
        return None
    d = m.groupdict()
    return {"winding": d["w"], "rotor": d["r"], "cooling": d["c"], "steel": d["s"], "double": d["d"], "open": d["o"],
            "ferrite": d["f"], "aluminium": d["a"], "poles": d["poles"], "od": d["od"], "length": d["length"],
            "turns": d["turns"], "wire": d["wire"], "connection": d["conn"], "star_delta": d["sd"], "rev": d["rev"] or ""}


def fields(described: Mapping[str, Any]) -> Dict[str, str]:
    """The same fields as :func:`parse`, from a :func:`describe` answer (round trip: parse(text) == fields(describe))."""
    seg = described["segments"]
    keys = ("winding", "rotor", "cooling", "steel", "double", "open", "ferrite", "aluminium", "poles", "od", "length",
            "turns", "wire", "connection", "star_delta")
    out = {k: seg[k]["value"] for k in keys}
    out["rev"] = seg.get("rev", {}).get("value", "")
    return out


#: the STORAGE key of a die (standard die names, owner 2026-11-17): ``<family> <fp4>``, the family exactly as
#: :func:`describe` makes it (``CILN28 200``) and 4 lowercase hex characters of the lamination fingerprint, computed once
#: when the die is created.  The owner never sees it: shown names are the motor designations.  The letters the generator
#: reads from the die name (cooling, open) stay in its first word.
STORAGE_KEY = re.compile(r"^(?P<family>[CD?][IO?][ALO?][GNC?]D?O?F?A?\d+ \d+(?:\.\d+)?) (?P<fp>[0-9a-f]{4})$")


def is_storage_key(die_name: Any) -> bool:
    return bool(STORAGE_KEY.match(str(die_name or "")))


_TURNS_TAG = re.compile(r"(?:^|-)(\d+)t(?:$|-)", re.IGNORECASE)
_LENGTH_TAG = re.compile(r"(?:^|-)L(\d+(?:\.\d+)?)(?:$|-)")


def check(die_name: str, cfg_name: str, described: Mapping[str, Any]) -> List[Dict[str, str]]:
    """Where the stored NAMES say something else than the parameters (read-only; nothing is renamed).

    A die name in the storage-key form (``STORAGE_KEY``) must carry exactly the family the parameters give
    (``die_key_family``: any letter, the poles or the OD); the per-letter checks below still name what differs."""
    seg = described["segments"]
    out: List[Dict[str, str]] = []
    key = STORAGE_KEY.match(str(die_name or ""))
    if key and described.get("family") and key.group("family") != described["family"]:
        out.append({"code": "die_key_family", "name": die_name, "parameters": str(described["family"])})
    parsed = die_name_letters(die_name)
    if not parsed:
        out.append({"code": "die_name_not_standard", "name": die_name})
    else:
        for key, letter in (("winding", "w"), ("rotor", "r"), ("steel", "s")):
            if seg[key]["value"] not in (UNKNOWN, parsed[letter]):
                out.append({"code": f"die_name_{key}", "name": die_name, "parameters": seg[key]["value"]})
        if parsed["poles"] != seg["poles"]["value"]:
            out.append({"code": "die_name_poles", "name": die_name, "parameters": seg["poles"]["value"]})
        m = re.match(r"^\S+\s+(\d+)(?:_\d+)?(?=\s|$)", die_name)
        if m and m.group(1) != seg["od"]["value"]:
            out.append({"code": "die_name_od", "name": die_name, "parameters": seg["od"]["value"]})
    t = _TURNS_TAG.search(cfg_name or "")
    if t and t.group(1) != seg["turns"]["value"]:
        out.append({"code": "config_name_turns", "name": cfg_name, "parameters": seg["turns"]["value"]})
    ln = _LENGTH_TAG.search(cfg_name or "")
    if ln and _mm(_num(ln.group(1))) != seg["length"]["value"]:
        out.append({"code": "config_name_length", "name": cfg_name, "parameters": seg["length"]["value"]})
    return out


def _stored(die: str, cfg: str) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[str]]:
    import yaml
    from motor_ai_sim.routes import family
    die_doc = yaml.safe_load(family._die_file(die).read_text(encoding="utf-8")) or {}
    cfg_doc = yaml.safe_load(family._cfg_file(die, cfg).read_text(encoding="utf-8")) or {}
    rev = None
    try:
        from motor_ai_sim import motor_revisions as MR
        hit = MR.find(die, cfg)
        rev = hit[1].get("rev") if hit else None
    except Exception:                                       # noqa: BLE001 - no revision store: no Rev suffix
        rev = None
    return die_doc, cfg_doc, rev


def stamp(die: str, cfg: str, *, geometry: Optional[Mapping[str, Any]] = None, winding: Optional[Mapping[str, Any]] = None,
          materials: Optional[Mapping[str, Any]] = None, library: Optional[Mapping[str, Any]] = None,
          stored: Optional[Tuple[Dict[str, Any], Dict[str, Any], Optional[str]]] = None) -> Dict[str, Any]:
    """What a stored RESULT records at compute time (owner 2026-11-17): the designation of the parameters actually
    solved, so it never takes the name of the motor as it is later.  ``geometry`` (the effective geometry of the solve,
    e.g. a payload or trial geometry), ``winding`` and ``materials`` replace the stored ones where given; the rest is read
    from the stored die / configuration NOW, or taken from ``stored`` (a ``_stored(die, cfg)`` read made once by a caller
    that stamps many candidates).  ``{"designation", "complete"}``; ``{}`` when nothing can be read.  Never
    raises: the caller is the tail of a solve."""
    try:
        try:
            die_doc, cfg_doc, rev = stored if stored is not None else _stored(die, cfg)
        except Exception:                                   # noqa: BLE001 - a payload-only machine has no files
            die_doc, cfg_doc, rev = {}, {}, None
            if geometry is None:
                return {}
        cfg_doc = dict(cfg_doc)
        if geometry is not None:
            cfg_doc["geometry_overrides"] = {**(cfg_doc.get("geometry_overrides") or {}), **dict(geometry)}
        if winding is not None:
            cfg_doc["winding"] = {**(cfg_doc.get("winding") or {}), **dict(winding)}
        if materials is not None:
            cfg_doc["materials"] = {**(cfg_doc.get("materials") or {}), **dict(materials)}
        out = describe(die, die_doc, cfg_doc, rev=rev, library=library)
        return {"designation": out["designation"], "complete": out["complete"]}
    except Exception:                                       # noqa: BLE001
        return {}


def stamp_from_config(die: str, config: Mapping[str, Any]) -> Dict[str, Any]:
    """The stamp for the LIVE motor config a solve ran on (``motor_ai_sim.config.get_config()``: full geometry,
    materials, winding - the same source the record's same-machine print is taken from).  ``{}`` on any failure."""
    try:
        cfg_doc = {"geometry_overrides": dict(config.get("geometry") or {}), "winding": dict(config.get("winding") or {}),
                   "materials": dict(config.get("materials") or {})}
        if not cfg_doc["geometry_overrides"]:
            return {}
        out = describe(die, {}, cfg_doc)
        return {"designation": out["designation"], "complete": out["complete"]}
    except Exception:                                       # noqa: BLE001
        return {}


def canonical(designation: Any) -> str:
    """The designation in today's convention, without ``Rev``: an older name with the double-winding letter ``D``
    (``CIANDO56 400_90 15F4S2PY``) becomes the same motor without it (``CIANO56 400_90 30F4SY``: both sets' turns, the
    connection inside one set).  Anything that is not a designation is returned stripped."""
    text = re.sub(r" Rev [A-Z]+$", "", str(designation or "").strip())
    f = parse(text)
    if not f or f["double"] != "D":
        return text
    m = re.fullmatch(r"(\d+)S(?:(\d+)P)?|(\d+)P", f["connection"])
    if not m:
        return text
    n_ser, n_par = (1, int(m.group(3))) if m.group(3) else (int(m.group(1)), int(m.group(2) or 1))
    if n_par % 2:
        return text
    n_par //= 2
    conn = f"{n_ser}S" if n_par == 1 else (f"{n_par}P" if n_ser == 1 else f"{n_ser}S{n_par}P")
    letters = "".join(f[k] for k in ("winding", "rotor", "cooling", "steel", "open", "ferrite", "aluminium"))
    return f"{letters}{f['poles']} {f['od']}_{f['length']} {int(f['turns']) * 2}{f['wire']}{conn}{f['star_delta']}"


# ── the Motors catalog by die (owner 2026-11-17): each motor shown by its designation, the per-motor parameters BESIDE it ──

def catalog_fields(die_name: str, die_doc: Mapping[str, Any], cfg_doc: Mapping[str, Any],
                   library: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """What a catalog row adds for the by-die view: the designation (no ``Rev``: :func:`catalog_view` adds it per request),
    whether it is complete, the family header and the parameters shown BESIDE the name, never in it (owner: steel,
    magnet, magnet segmentation, slot insulation "change per motor and are too much for the name").  ``{}`` on any
    failure: the row stays as it was."""
    try:
        out = describe(die_name, die_doc, cfg_doc, library=library)
        g = geometry_of(die_doc, cfg_doc)
        mats = dict((cfg_doc or {}).get("materials") or {})
        from motor_ai_sim.die_sheet import sheet_id
        extra = {"built_note": out["built"]["note"], "model_designation": out["designation"]} if out.get("built") else {}
        return {**extra, "designation": display_designation(out), "designation_complete": out["complete"],
                "designation_unknown": out["unknown"], "family": out["family"],
                # the stamped sheet this motor is built on (die_sheet.py): the catalog's one header per physical die
                "sheet_id": sheet_id(g),
                "beside": {"steel": mats.get("stator_core") or None, "magnet": mats.get("magnet") or None,
                           # the axial magnet slice length (``magnet_lamination``, mm); 0 or absent = one solid piece
                           "magnet_lamination_mm": _num(g.get("magnet_lamination")) or None,
                           "slot_insulation": mats.get("slot_insulation") or None}}
    except Exception:                                       # noqa: BLE001
        return {}


def revision_index() -> Dict[Tuple[str, str], str]:
    """``{(die, config): rev}`` of every product revision, read once per request; ``{}`` without the store."""
    out: Dict[Tuple[str, str], str] = {}
    try:
        from motor_ai_sim import motor_revisions as MR
        for lin in MR._load().values():
            for rev in lin.get("revisions") or []:
                if rev.get("die") and rev.get("config") and rev.get("rev"):
                    out[(str(rev["die"]), str(rev["config"]))] = str(rev["rev"])
    except Exception:                                       # noqa: BLE001
        return {}
    return out


def catalog_view(dies: List[Dict[str, Any]], *, staff: bool, revisions: Optional[Mapping[Tuple[str, str], str]] = None
                 ) -> List[Dict[str, Any]]:
    """The tree's dies for THIS caller: the product revision appended to the designation, and an INCOMPLETE designation
    (one with "?") never reaches a customer or the factory: ``designation`` None for them (the gate of #720, in the route).
    Copies; the cached rows are not touched."""
    revs = revision_index() if revisions is None else revisions
    out = []
    for d in dies or []:
        cfgs = []
        for c in d.get("configs") or []:
            if not isinstance(c, dict) or "designation" not in c:
                cfgs.append(c)
                continue
            c = dict(c)
            rev = revs.get((str(d.get("name")), str(c.get("name"))))
            if c.get("designation") and rev:
                c["designation"] = f"{c['designation']} Rev {rev}"
            if not c.get("designation_complete") and not staff:
                # never the incomplete name, and never the stored name with a suffix (owner 2026-11-17): the family and
                # the length when they are known ("CIANO28 80_12"), else nothing (the row says "name pending")
                c["display_name"] = partial_name(c.get("designation"))
                c["designation"], c["designation_unknown"] = None, []
            cfgs.append(c)
        out.append({**d, "configs": cfgs, "family": die_family(d)})
    return out


def partial_name(designation: Any) -> Optional[str]:
    """``<family>_<length>`` of an incomplete designation when neither part has a "?" (``CIANO28 80_12``), else the family
    alone when it has none, else None: what a customer is shown for a motor whose standard name is not complete yet."""
    text = str(designation or "")
    head = text.split(" ")
    if len(head) < 2:
        return None
    family_len = f"{head[0]} {head[1]}"
    if "?" not in family_len:
        return family_len
    fam = f"{head[0]} {head[1].split('_')[0]}"
    return fam if "?" not in fam else None


def die_family(die_row: Mapping[str, Any]) -> Optional[str]:
    """The family header of a die in the by-die view: the first COMPLETE motor's family; for a die without one, the die
    name's letters with the die's own poles and stator OD (``CIANO10 12_40 Ø12 12s10p`` -> ``CIANO10 12``), when the name
    reads as one and the poles agree; else None (the view groups it under "no standard name yet")."""
    for c in die_row.get("configs") or []:
        if isinstance(c, Mapping) and c.get("designation_complete") and c.get("family"):
            return str(c["family"])
    m = die_name_letters(str(die_row.get("name") or ""))
    poles, od = _num(die_row.get("poles")), _num(die_row.get("stator_diameter"))
    if not m or poles is None or od is None or m["poles"] != _mm(poles):
        return None
    letters = "".join(m[k] for k in ("w", "r", "c", "s", "o", "f", "a"))      # no letter D (owner 2026-11-17)
    return f"{letters}{m['poles']} {_mm(od)}"


def compare(result_designation: Optional[str], current_designation: Optional[str]) -> Optional[Dict[str, str]]:
    """The mark of a result computed for another motor: ``{"computed_for", "now"}``, or None when they agree or the
    result carries no stamp (unknown is not "different").  The ``Rev`` suffix alone does not make a difference, and
    neither does the double-winding convention (:func:`canonical`)."""
    if not result_designation or not current_designation:
        return None
    if canonical(result_designation) == canonical(current_designation):
        return None
    return {"computed_for": str(result_designation), "now": str(current_designation)}


def _same_die(a: Optional[str], b: Optional[str]) -> bool:
    """Whether two names have the same poles and stator OD; True when one of them cannot be read (it says nothing).
    Other poles or another OD is a new sheet, so a new die record, never a changed configuration: that is why
    :func:`result_marks` may drop such a name without hiding a real change of the motor."""
    x, y = parse(str(a or "")), parse(str(b or ""))
    return not x or not y or (x["poles"], x["od"]) == (y["poles"], y["od"])


def result_marks(current_designation: Optional[str], results: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The stored results of one motor that were computed for ANOTHER designation (owner 2026-11-17: a result keeps its
    own name, never a silent relabel).  ``results`` is ``{duty: {kind: entry}}`` (``duty_results.index`` of one
    configuration).  One row per earlier name, ``{"computed_for", "now", "results": [{"duty", "kind", "computed_at"}]}``,
    sorted by name; a result without a stamp gives no row (unknown is not "different").  A name of another die (poles or
    stator OD) is no earlier name of this motor either - some ``em`` rows were stamped with the motor that was open - and
    gives no row; the stored row keeps it."""
    marks: Dict[str, Dict[str, Any]] = {}
    for duty, kinds in sorted((results or {}).items()):
        for kind, entry in sorted((kinds or {}).items()) if isinstance(kinds, Mapping) else ():
            mark = compare(entry.get("designation") if isinstance(entry, Mapping) else None, current_designation)
            if mark and _same_die(mark["computed_for"], mark["now"]):
                row = marks.setdefault(mark["computed_for"], {**mark, "results": []})
                row["results"].append({"duty": str(duty), "kind": str(kind), "computed_at": entry.get("computed_at")})
    return [marks[k] for k in sorted(marks)]


def for_motor(die: str, cfg: str) -> Dict[str, Any]:
    """The designation of a stored motor, read now from its files (never cached, never stored)."""
    die_doc, cfg_doc, rev = _stored(die, cfg)
    out = describe(die, die_doc, cfg_doc, rev=rev)
    out["checks"] = check(die, cfg, out)
    return out
