"""Engine orders and blocked speeds: at which speeds a rotating or reciprocating source shakes a natural mode of the assembly.

Pure functions, no FEM and no numpy: the modes come in as lists of Hz.

    excitation  {"name", "orders": [2, 4, 6, 8], "off": [8], "rpm_min", "rpm_max", "working": [rpm, ...], "margin_pct": 10}
                orders = vibrations per revolution (half orders too), off = orders that are drawn but not counted, working = the speeds the machine is run at
    speed       order n meets mode f at rpm = 60 f / n; the k-th mode of the soft model belongs to the k-th mode of the stiff one (natural
                frequencies in order can only rise when a support gets stiffer)
    states      "blocked" = within the margin of a crossing (round the soft and round the stiff one); "support" = between the soft and the
                stiff crossing of one pair, outside the margins: it depends on the real support; "close" = outside both but within CLOSE per
                cent of a crossing (nothing when the margin of that mode is CLOSE or more); "unknown" = no crossing found, but not enough was
                computed to say that there is none; "clear" = none of these.  Priority blocked > support > close > unknown > clear.
    margin      of mode k on one support: the band goes from the typed margin below the lower mesh value to the typed margin above the higher one,
                and never nearer to the crossing (the fine value) than the difference of the two.  Per cent are always per cent of the crossing.
    evidence    "clear" needs a soft and a stiff support, both on two meshes that differ, and modes up to ``needed_hz``.  What is not there
                stands in ``missing``; above ``verified_rpm`` no speed is clear.  Meshes 100 per cent apart or more prove nothing at all.
    ends        a band holds its two ends.  ``rpm`` of a clear range = its first and last whole speed that no band holds.
    not in it   torsion of the shaft line, amplitude, damping, and every order that was not entered.
"""
from __future__ import annotations

import math

from motor_ai_sim.structural.setup import SetupError, _name, _num

MAX_ORDERS = 24
MAX_WORKING = 12
MAX_MARGIN = 50.0
DEFAULT_MARGIN = 10.0
EXTRA_ORDERS = (0.5, 1.0, 1.5, 2.5)      # cylinders that do not work alike, and unbalance: offered with one tick, named when they are not entered
MAX_MODES = 40        # a run with an engine or drive computes as many modes as the orders need, at most this many
CLOSE = 10.0          # per cent: a speed this near a crossing is "close" when it is not blocked
TOUCH = 1e-9          # relative: a speed this near the end of a band belongs to the band


def clean(raw) -> dict | None:
    """The checked excitation, or None when there is none (absent or null); ``SetupError`` names the first thing that is wrong."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SetupError("The engine or drive is damaged")
    orders = raw.get("orders")
    if not isinstance(orders, (list, tuple)) or not orders:
        raise SetupError("Engine orders: give at least one order")
    cleaned = sorted({_round(_num(v, "Engine order", 0, 1000, True)) for v in orders})
    if len(cleaned) > MAX_ORDERS:
        raise SetupError("Engine orders: at most %d orders" % MAX_ORDERS)
    lo = _num(raw.get("rpm_min"), "Lowest speed", 0, 1e6, True)
    hi = _num(raw.get("rpm_max"), "Highest speed", 0, 1e6, True)
    if lo >= hi:
        raise SetupError("The lowest speed must be below the highest speed")
    working = raw.get("working")
    if not isinstance(working, (list, tuple)) or not working:
        raise SetupError("Working speeds: give at least one speed")
    speeds = sorted({_round(_num(v, "Working speed", 0, 1e6, True)) for v in working})
    if len(speeds) > MAX_WORKING:
        raise SetupError("Working speeds: at most %d speeds" % MAX_WORKING)
    if speeds[0] < lo or speeds[-1] > hi:
        raise SetupError("Working speeds must lie between the lowest and the highest speed")
    margin = raw.get("margin_pct")
    margin = DEFAULT_MARGIN if margin in (None, "") else _num(margin, "Margin", 0, MAX_MARGIN)
    raw_off = raw.get("off")
    if raw_off in (None, ""):
        raw_off = []
    if not isinstance(raw_off, (list, tuple)):
        raise SetupError("Switched-off orders: a list of orders is needed")
    off = sorted({_round(_num(v, "Switched-off order", 0, 1000, True)) for v in raw_off})
    if any(v not in cleaned for v in off):
        raise SetupError("Switched-off orders must be among the orders")
    if len(off) >= len(cleaned):
        raise SetupError("At least one order must stay on")
    return {"name": _name(raw.get("name"), "Engine"), "orders": cleaned, "off": off, "rpm_min": _round(lo), "rpm_max": _round(hi), "working": speeds, "margin_pct": _round(margin)}


def _round(v: float) -> float:
    return round(float(v), 4)


def crossing(hz: float, order: float) -> float:
    """The speed (rpm) at which ``order`` vibrations per revolution meet ``hz``."""
    return 60.0 * hz / order


def _hz(v) -> list:
    return [None if f is None else float(f) for f in v or []]


def _sides(sets: dict, typed: float) -> dict:
    """Per support that was computed: ``hz`` of the fine mesh, ``mesh`` = the difference to the coarse one per mode (a fraction of the fine
    value; None = not compared), ``own`` = the margin of every mode (a fraction), ``band`` and ``near`` = the ends of the blocked and of the
    close range as multiples of the fine value, and ``sure`` = how many of the lowest modes were compared."""
    out = {}
    for name in ("stiff", "soft"):
        hz, coarse = _hz(sets.get(name)), _hz(sets.get(name + "_coarse"))
        if not hz:
            continue
        mesh = [abs(coarse[k] / f - 1) if k < len(coarse) and coarse[k] is not None and f > 0 else None for k, f in enumerate(hz)]
        sure = 0 if sets.get("same_mesh") else next((k for k, m in enumerate(mesh) if m is None), len(mesh))
        ratio = [1.0 if m is None else coarse[k] / hz[k] for k, m in enumerate(mesh)]
        own = [max(typed, m or 0.0) for m in mesh]
        out[name] = {"hz": hz, "mesh": mesh, "own": own, "sure": sure, "band": [_ends(q, typed, m) for q, m in zip(ratio, own)],
                     "near": [_ends(q, CLOSE / 100.0, 0.0) for q in ratio]}
    return out


def _ends(ratio: float, typed: float, own: float) -> tuple[float, float]:
    """The ends of a band as multiples of the fine value: ``typed`` outside both mesh values (``ratio`` = coarse / fine), at least ``own``."""
    return max(min(min(1.0, ratio) * (1 - typed), 1 - own), 0.0), max(max(1.0, ratio) * (1 + typed), 1 + own)


def _pairs(sides: dict, excitation: dict) -> list[dict]:
    """Every (mode, order) of the orders that are on, with its crossings (rpm): ``stiff_rpm`` and ``soft_rpm``.  A mode that only one of the
    two supports has is kept with the one crossing it has; the other is None."""
    count = max((len(s["hz"]) for s in sides.values()), default=0)
    at = lambda name, k, n: crossing(sides[name]["hz"][k], n) if name in sides and k < len(sides[name]["hz"]) else None
    return [{"mode": k + 1, "order": n, "stiff_rpm": at("stiff", k, n), "soft_rpm": at("soft", k, n)} for k in range(count) for n in on_orders(excitation)]


def on_orders(excitation: dict) -> list:
    """The orders that are counted: the typed ones without the switched-off ones."""
    off = set(excitation.get("off") or [])
    return [n for n in excitation["orders"] if n not in off]


def _reach(excitation: dict, mesh: float) -> float:
    """The widest band (a fraction) that a mode nobody computed may have below its crossing; 1 = down to standstill."""
    return 1.0 - max(1.0 - mesh, 0.0) * (1.0 - max(excitation["margin_pct"], CLOSE) / 100.0)


def needed_hz(excitation: dict, mesh: float = 0.0) -> float:
    """The modes must be known up to here: a higher one stays outside the speed range with its whole band.  A mode at f blocks from
    f (1 - m) down, so with F = the highest counted order at the highest speed it is F / (1 - m), not F (1 + m).  ``mesh`` = the largest
    difference between the two meshes (a fraction); infinite when the meshes are 100 per cent apart or more."""
    m = _reach(excitation, mesh)
    return max(on_orders(excitation)) * excitation["rpm_max"] / 60.0 / (1 - m) if m < 1 else math.inf


# -- intervals ----------------------------------------------------------------------------------------------------------

def _merge(items: list) -> list:
    out: list = []
    for a, b in sorted(items):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _minus(items: list, cut: list) -> list:
    """The parts of ``items`` (merged) that ``cut`` (merged) does not cover."""
    out = []
    for a, b in items:
        x = a
        for c, d in cut:
            if d <= x or c >= b:
                continue
            if c > x:
                out.append([x, c])
            x = max(x, d)
        if x < b:
            out.append([x, b])
    return out


def _clipped(items: list, lo: float, hi: float) -> list:
    return [[max(a, lo), min(b, hi)] for a, b in items if min(b, hi) > max(a, lo)]


def _in(rpm: float, a: float, b: float) -> bool:
    """Whether a band holds a speed: with both its ends."""
    return a * (1 - TOUCH) <= rpm <= b * (1 + TOUCH)


def _state(rpm: float, spans: list, upto: float) -> tuple[str, list]:
    """The state of one speed and the pairs that make it: the one test for a working speed and for the end of a clear range."""
    for kind, pick in (("blocked", 0), ("support", 1), ("close", 2)):
        made = [p for p, *iv in spans if any(_in(rpm, *q) for q in iv[pick])]
        if made:
            return kind, made
    return ("clear" if rpm <= upto else "unknown"), []


def _whole(a: float, b: float, spans: list, upto: float) -> list | None:
    """The first and the last whole speed of a clear range, both "clear" by ``_state``; None when there is none."""
    first, last = math.ceil(a), math.floor(b)
    while first <= last and _state(first, spans, upto)[0] != "clear":
        first += 1
    while first <= last and _state(last, spans, upto)[0] != "clear":
        last -= 1
    return [first, last] if first <= last else None


def _spans(pair: dict, sides: dict) -> tuple[list, list, list]:
    """Of one pair: the blocked intervals (round each crossing), the interval that depends on the support (between the two crossings) and the
    close intervals (CLOSE instead of the typed margin; they reach beyond the blocked ones only when the margin is smaller)."""
    blocked, close, xs = [], [], []
    for name in ("stiff", "soft"):
        x = pair[name + "_rpm"]
        if x is None:
            continue
        xs.append(x)
        for key, into in (("band", blocked), ("near", close)):
            low, high = sides[name][key][pair["mode"] - 1]
            into.append([x * low, x * high])
    return blocked, ([[min(xs), max(xs)]] if len(xs) == 2 else []), close


def _evidence(sides: dict, sets: dict, excitation: dict) -> dict:
    """What is known: ``missing`` = what "clear" still lacks, ``verified_rpm`` = up to where a speed can be clear (0 = nowhere; the end of the
    range, or the last whole speed that the modes cover)."""
    missing = []
    if not sides:
        return {"known_to_hz": 0.0, "needed_hz": needed_hz(excitation), "verified_rpm": 0.0, "missing": [{"what": "no_modes"}], "enough": False}
    if len(sides) < 2:
        missing.append({"what": "support"})
    if sets.get("same_mesh"):
        missing.append({"what": "same_mesh"})
    elif any(s["sure"] == 0 for s in sides.values()):
        missing.append({"what": "mesh"})
    known = min((s["hz"][s["sure"] - 1] if s["sure"] else 0.0 for s in sides.values()), default=0.0)
    worst = max((x for s in sides.values() for x in s["mesh"] if x is not None), default=0.0)
    top, hi, m, need = max(on_orders(excitation)), excitation["rpm_max"], _reach(excitation, worst), needed_hz(excitation, worst)
    if m >= 1:
        missing.append({"what": "apart", "mesh_pct": worst * 100.0})
        return {"known_to_hz": known, "needed_hz": None, "verified_rpm": 0.0, "missing": missing, "enough": False}
    upto = 0.0 if missing else hi
    if known < need * (1 - 1e-9) and not missing:
        upto = min(hi, float(math.floor(crossing(known, top) * (1 - m))))
    if known < need * (1 - 1e-9) and not any(r["what"] in ("mesh", "same_mesh") for r in missing):
        missing.append({"what": "modes", "known_hz": known, "needed_hz": need, "limit": any(len(s["hz"]) >= MAX_MODES for s in sides.values())})
    return {"known_to_hz": known, "needed_hz": need, "verified_rpm": upto, "missing": missing, "enough": not missing}


def table(sets: dict, excitation: dict) -> dict:
    """The speed table of one run.  ``sets`` = {"stiff": [Hz, ...], "soft": [...], "stiff_coarse": [...], "soft_coarse": [...], "same_mesh": bool},
    all but the first optional; ``excitation`` as ``clean`` gives it.  The states are described at the top of this file."""
    sides = _sides(sets, excitation["margin_pct"] / 100.0)
    pairs = _pairs(sides, excitation)
    known = _evidence(sides, sets, excitation)
    lo, hi, upto = excitation["rpm_min"], excitation["rpm_max"], known["verified_rpm"]
    spans = [(p, *_spans(p, sides)) for p in pairs]
    blocked = [iv for iv in _merge([iv for _p, b, _s, _c in spans for iv in b]) if iv[1] > iv[0]]       # a crossing with no margin is no range
    depends = _minus(_merge([iv for _p, _b, s, _c in spans for iv in s]), blocked)
    nearby = _minus(_merge([iv for _p, _b, _s, c in spans for iv in c]), _merge(blocked + depends))
    found = [("blocked", iv) for iv in _clipped(blocked, lo, hi)] + [("support", iv) for iv in _clipped(depends, lo, hi)] + [("close", iv) for iv in _clipped(nearby, lo, hi)]
    rest = _minus([[lo, hi]], _merge([iv for _s, iv in found]))
    found += [("unknown", iv) for iv in _clipped(rest, max(lo, upto), hi)]
    bands = sorted([{"state": s, "from": a, "to": b} for s, (a, b) in found], key=lambda r: r["from"])
    clear = [{"from": a, "to": b, "rpm": _whole(a, b, spans, upto)} for a, b in _clipped(rest, lo, min(hi, upto))]
    by_order = []
    for n in on_orders(excitation):
        row = {"order": n, "blocked": [], "support": [], "close": []}
        for p, b, s, c in spans:
            if p["order"] != n:
                continue
            mb = _merge(b)
            ms = _minus(s, mb)
            row["blocked"] += [{"mode": p["mode"], "from": a, "to": d} for a, d in _clipped(mb, lo, hi)]
            row["support"] += [{"mode": p["mode"], "from": a, "to": d} for a, d in _clipped(ms, lo, hi)]
            row["close"] += [{"mode": p["mode"], "from": a, "to": d} for a, d in _clipped(_minus(_merge(c), _merge(mb + ms)), lo, hi)]
        for key in ("blocked", "support", "close"):
            row[key].sort(key=lambda r: (r["from"], r["mode"]))
        by_order.append(row)
    working = []
    for w in excitation["working"]:
        state, made = _state(w, spans, upto)
        # the crossing that is named is one of those that made the state
        working.append({"rpm": w, "state": state, "made_by": [{"mode": p["mode"], "order": p["order"]} for p in made], "nearest": _nearest(w, made or pairs)})
    margins = [{"mode": k + 1, "support": name, "margin_pct": s["own"][k] * 100.0, "mesh_pct": None if s["mesh"][k] is None else s["mesh"][k] * 100.0}
               for name, s in sides.items() for k in range(len(s["hz"]))]
    return {"two_supports": len(sides) == 2, "margin_pct": excitation["margin_pct"], "close_pct": CLOSE, "margins": margins, "rpm_min": lo, "rpm_max": hi,
            "orders": on_orders(excitation), "off": list(excitation.get("off") or []), "not_entered": [n for n in EXTRA_ORDERS if n not in excitation["orders"]],
            "modes": max((len(s["hz"]) for s in sides.values()), default=0), **known, "pairs": pairs, "bands": bands, "clear": clear, "by_order": by_order, "working": working}


def _nearest(rpm: float, pairs: list[dict]) -> dict | None:
    """The crossing nearest to a speed: mode, order, its speed, the distance in % of the crossing (as the margin) and which support it belongs
    to.  A speed between the soft and the stiff crossing of one pair has distance 0 and ``between`` true."""
    best = None
    for p in pairs:
        cands = [(s, p[s + "_rpm"]) for s in ("stiff", "soft") if p[s + "_rpm"]]
        if not cands:
            continue
        low, high = min(c[1] for c in cands), max(c[1] for c in cands)
        between = len(cands) == 2 and low <= rpm <= high
        for support, x in cands:
            d = 0.0 if between else abs(rpm - x) / x * 100.0
            key = (d, not between, abs(x - rpm), p["mode"], p["order"])
            if best is None or key < best[0]:
                best = (key, {"mode": p["mode"], "order": p["order"], "rpm": x, "distance_pct": d, "support": support, "between": between})
    return best[1] if best else None


def from_result(result: dict, excitation: dict) -> dict:
    """The table of a stored result: the modes of both meshes, stiff and (when the run has them) soft; no new FEM.  A result without modes, or a
    damaged one, gives a table that says so."""
    return _stored(table(_sets(result) or {}, excitation))


def _sets(result) -> dict | None:
    """The lists of modes for ``table``; None when the fine mesh has no modes or any list is damaged."""
    def hz(part, key):
        rows = (part or {}).get(key) or []
        out = [float(m["hz"]) for m in rows]
        if not all(math.isfinite(f) and f >= 0 for f in out):
            raise ValueError("a frequency is no number")
        return out
    try:
        soft = result.get("soft")
        sets = {"stiff": hz(result.get("fine"), "modes"), "stiff_coarse": hz(result.get("coarse"), "modes"),
                "soft": hz(soft, "modes"), "soft_coarse": hz(soft, "coarse"), "same_mesh": bool(result.get("same_mesh"))}
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return sets if sets["stiff"] else None


def has_modes(result) -> bool:
    """Whether a stored result has natural modes that a table can be worked out from."""
    return _sets(result) is not None


def _stored(v):
    """Numbers as a stored result carries them (seven digits), so the table is the same after the run and after a change of the excitation."""
    if isinstance(v, dict):
        return {k: _stored(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_stored(x) for x in v]
    return float("%.7g" % v) if isinstance(v, float) else v


def mode_moves(share) -> tuple[str, str]:
    """How a mode moves, from the shares of the mass that go along X, Y, Z and turn about X, Y, Z: ("along" | "turns" | "tilts" | "local", axis).
    The same rule as ``modeMoves`` of the page."""
    s = list(share or [])
    s += [0.0] * (6 - len(s))
    t = max(range(3), key=lambda i: (s[i], -i))
    r = max(range(3), key=lambda i: (s[3 + i], -i))
    vt, vr = s[t], s[3 + r]
    if max(vt, vr) < 0.1:
        return "local", ""
    if vt >= 0.1 and vr >= 0.1 and t != r:
        return "tilts", "XYZ"[r]
    return ("along", "XYZ"[t]) if vt >= vr else ("turns", "XYZ"[r])
