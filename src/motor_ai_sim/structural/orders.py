"""Engine orders and blocked speeds: at which speeds a rotating or reciprocating source shakes a natural mode of the assembly.

Pure functions, no FEM and no numpy: the modes come in as lists of Hz.

    excitation  {"name", "orders": [2, 4, 6, 8], "off": [8], "rpm_min", "rpm_max", "working": [rpm, ...], "margin_pct": 10}
                orders = vibrations per revolution (half orders too), off = orders that are drawn but not counted, working = the speeds the machine is run at
    speed       order n meets mode f at rpm = 60 f / n; the k-th mode of the soft model belongs to the k-th mode of the stiff one (natural
                frequencies in order can only rise when a support gets stiffer)
    states      "blocked" = within the margin of a crossing (round the soft and round the stiff one); "support" = between the soft and the
                stiff crossing of one pair, outside the margins: it depends on the real support; "close" = outside both but within CLOSE per
                cent of a crossing (nothing when the margin of that mode is CLOSE or more); "clear" = none of these.
                Priority blocked > support > close > clear.  The margin of mode k is the typed margin or, when larger, the change of that
                mode between the coarse and the fine mesh, in per cent.
"""
from __future__ import annotations

from motor_ai_sim.structural.setup import SetupError, _name, _num

MAX_ORDERS = 24
MAX_WORKING = 12
MAX_MARGIN = 50.0
DEFAULT_MARGIN = 10.0
CLOSE = 10.0          # per cent: a speed this near a crossing is "close" when it is not blocked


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


def _pairs(sets: dict, excitation: dict) -> list[dict]:
    """Every (mode, order) of the orders that are on, with its two crossings (rpm): ``stiff_rpm`` and, with a second set, ``soft_rpm``."""
    stiff = [float(f) for f in sets.get("stiff") or []]
    soft = sets.get("soft")
    soft = [float(f) for f in soft] if soft else None
    count = min(len(stiff), len(soft)) if soft is not None else len(stiff)
    out = []
    for k in range(count):
        for n in on_orders(excitation):
            out.append({"mode": k + 1, "order": n, "stiff_rpm": crossing(stiff[k], n), "soft_rpm": crossing(soft[k], n) if soft is not None else None})
    return out


def on_orders(excitation: dict) -> list:
    """The orders that are counted: the typed ones without the switched-off ones."""
    off = set(excitation.get("off") or [])
    return [n for n in excitation["orders"] if n not in off]


def needed_hz(excitation: dict) -> float:
    """The highest frequency a mode must reach so that no counted order crosses a higher one inside the speed range (with the margin)."""
    return max(on_orders(excitation)) * excitation["rpm_max"] / 60.0 * (1 + excitation["margin_pct"] / 100.0)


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


def _margins(sets: dict, excitation: dict, count: int) -> list[dict]:
    """The margin of every mode: the typed one, or the change between the two meshes when that is larger (per cent)."""
    change = list(sets.get("change") or [])
    out = []
    for k in range(count):
        c = change[k] if k < len(change) else None
        mesh = abs(float(c)) * 100.0 if c is not None else 0.0
        out.append({"mode": k + 1, "margin_pct": max(excitation["margin_pct"], mesh), "mesh_pct": mesh})
    return out


def _spans(pair: dict, margin: float) -> tuple[list, list, list]:
    """Of one pair: the blocked intervals (margin round each crossing), the interval that depends on the support (between the two crossings) and
    the close intervals (CLOSE round each crossing; none when the margin is already that large).  Fractions, not per cent."""
    xs = [pair["stiff_rpm"]] + ([pair["soft_rpm"]] if pair["soft_rpm"] is not None else [])
    blocked = [[x * (1 - margin), x * (1 + margin)] for x in xs]
    near = CLOSE / 100.0
    close = [[x * (1 - near), x * (1 + near)] for x in xs] if margin < near - 1e-12 else []
    return blocked, ([[min(xs), max(xs)]] if len(xs) == 2 else []), close


def table(sets: dict, excitation: dict) -> dict:
    """The speed table of one run.  ``sets`` = {"stiff": [Hz, ...], "soft": [Hz, ...] (optional), "change": [fraction per mode, ...] (optional)},
    ``excitation`` as ``clean`` gives it.

    Four states of a speed: ``blocked`` = within the margin of a crossing, ``support`` = between the soft and the stiff crossing of one pair but
    outside the margins (it depends on the real support), ``close`` = within CLOSE per cent of a crossing, ``clear`` = none; in that priority."""
    pairs = _pairs(sets, excitation)
    lo, hi = excitation["rpm_min"], excitation["rpm_max"]
    count = max([p["mode"] for p in pairs], default=0)
    margins = _margins(sets, excitation, count)
    own = {m["mode"]: m["margin_pct"] / 100.0 for m in margins}
    spans = [(p, *_spans(p, own[p["mode"]])) for p in pairs]
    blocked = [iv for iv in _merge([iv for _p, b, _s, _c in spans for iv in b]) if iv[1] > iv[0]]       # a crossing with no margin is no range
    depends = _minus(_merge([iv for _p, _b, s, _c in spans for iv in s]), blocked)
    nearby = _minus(_merge([iv for _p, _b, _s, c in spans for iv in c]), _merge(blocked + depends))
    bands = sorted([{"state": "blocked", "from": a, "to": b} for a, b in _clipped(blocked, lo, hi)] +
                   [{"state": "support", "from": a, "to": b} for a, b in _clipped(depends, lo, hi)] +
                   [{"state": "close", "from": a, "to": b} for a, b in _clipped(nearby, lo, hi)], key=lambda r: r["from"])
    clear = [{"from": a, "to": b} for a, b in _minus([[lo, hi]], _merge([[r["from"], r["to"]] for r in bands]))]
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
    stiff, soft = list(sets.get("stiff") or []), sets.get("soft")
    tops = [max(s) for s in (stiff, soft) if s]
    known = min(tops) if tops and len(tops) == (2 if soft else 1) else 0.0
    need = needed_hz(excitation)
    working = []
    for w in excitation["working"]:
        state, made = "clear", []
        for kind, pick in (("blocked", 0), ("support", 1), ("close", 2)):
            made = [{"mode": p["mode"], "order": p["order"]} for p, *iv in spans if any(a <= w <= b for a, b in iv[pick])]
            if made:
                state = kind
                break
        working.append({"rpm": w, "state": state, "made_by": made, "nearest": _nearest(w, pairs)})
    return {"two_supports": bool(soft), "margin_pct": excitation["margin_pct"], "close_pct": CLOSE, "margins": margins, "rpm_min": lo, "rpm_max": hi,
            "orders": on_orders(excitation), "off": list(excitation.get("off") or []), "modes": len(stiff) if not soft else min(len(stiff), len(soft)),
            "known_to_hz": known, "needed_hz": need, "enough": known >= need, "pairs": pairs, "bands": bands, "clear": clear, "by_order": by_order, "working": working}


def _nearest(rpm: float, pairs: list[dict]) -> dict | None:
    """The crossing nearest to a speed: mode, order, its speed, the distance in % of the speed and which support it belongs to.
    A speed between the soft and the stiff crossing of one pair has distance 0 and ``between`` true."""
    best = None
    for p in pairs:
        cands = [("stiff", p["stiff_rpm"])] + ([("soft", p["soft_rpm"])] if p["soft_rpm"] is not None else [])
        low, high = min(c[1] for c in cands), max(c[1] for c in cands)
        between = len(cands) == 2 and low <= rpm <= high
        for support, x in cands:
            d = 0.0 if between else abs(x - rpm) / rpm * 100.0
            key = (d, not between, abs(x - rpm), p["mode"], p["order"])
            if best is None or key < best[0]:
                best = (key, {"mode": p["mode"], "order": p["order"], "rpm": x, "distance_pct": d, "support": support, "between": between})
    return best[1] if best else None


def from_result(result: dict, excitation: dict) -> dict:
    """The table of a stored result: the modes of the fine mesh, and the soft ones when the run has them (no new FEM)."""
    sets = {"stiff": [m["hz"] for m in result["fine"]["modes"]]}
    soft = (result.get("soft") or {}).get("modes")
    if soft:
        sets["soft"] = [m["hz"] for m in soft]
    sets["change"] = [m.get("change") for m in result["fine"]["modes"]]
    return _stored(table(sets, excitation))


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
