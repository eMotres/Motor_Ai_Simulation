"""One page about a run: what was computed, the numbers of both meshes, the stress picture and the first mode."""
from __future__ import annotations

import io
import math
from pathlib import Path

import numpy as np

from motor_ai_sim.structural import arrays, orders, picture
from motor_ai_sim.structural.setup import holes

_GREY = (0.35, 0.38, 0.42)
SUPPORT_TEXT = {"fixed": "held", "roller": "free along the face", "slide": "free in one direction", "bolts": "bolt circle"}


def _n(v, digits=3) -> str:
    """Three figures without an exponent for the values a drawing would show."""
    if v is None:
        return "–"
    v = float(v)
    if v == 0:
        return "0"
    if not 1e-4 <= abs(v) < 1e7:
        return "%.*e" % (digits - 1, v)
    d = max(0, digits - 1 - int(math.floor(math.log10(abs(v)))))
    return ("%.*f" % (d, v)) if d else "{:,.0f}".format(float("%.*g" % (digits, v)))


def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    try:
        pdfmetrics.getFont("STSong-Light")
    except KeyError:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))


def _safe(text) -> str:
    """Names may hold any text: escaped, and letters beyond Latin set in a font that has them."""
    import html
    out, cjk = [], False
    for ch in str(text):
        far = ord(ch) > 0x2E7F
        if far != cjk:
            out.append('<font name="STSong-Light">' if far else "</font>")
            cjk = far
        out.append(html.escape(ch))
    return "".join(out) + ("</font>" if cjk else "")


def _image(rgb, width_mm):
    from PIL import Image as P
    from reportlab.lib.units import mm
    from reportlab.platypus import Image
    b = io.BytesIO()
    P.fromarray(rgb).save(b, "PNG", optimize=True)
    b.seek(0)
    return Image(b, width=width_mm * mm, height=width_mm * mm * rgb.shape[0] / rgb.shape[1])


def _legend(top: float, width: int = 900):
    """The colour bar with its numbers, drawn as a flowable."""
    from reportlab.lib.colors import Color
    from reportlab.lib.units import mm
    from reportlab.platypus import Flowable

    class Bar(Flowable):
        def wrap(self, *_a):
            self.width, self.height = 85 * mm, 8 * mm
            return self.width, self.height

        def draw(self):
            c, n = self.canv, picture.N_BANDS
            rgb = picture.band_rgb((np.arange(n) + 0.5) / n)
            w = self.width / n
            for i in range(n):
                c.setFillColor(Color(*rgb[i])); c.setStrokeColor(Color(*rgb[i]))
                c.rect(i * w, 4 * mm, w, 3 * mm, fill=1, stroke=0)
            c.setFillColor(Color(*_GREY)); c.setFont("Helvetica", 6.5)
            for i in (0, 2, 4, 6, 8):
                c.drawString(i * w, 1.2 * mm, _n(top * i / n, 2))
            c.drawRightString(self.width, 1.2 * mm, "%s MPa" % _n(top, 3))
    return Bar()


def build(folder: Path, task: dict) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepInFrame, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    _fonts()
    r, setup, geo = task["result"], task["setup"], task["geometry"]
    F = arrays.read(Path(folder) / "fields.bin")
    fine = r["fine"]
    grey = colors.Color(*_GREY)
    text = ParagraphStyle("t", fontName="Helvetica", fontSize=7.6, leading=9.6)
    small = ParagraphStyle("s", parent=text, fontSize=6.6, leading=8.2, textColor=grey)
    head = ParagraphStyle("h", parent=text, fontName="Helvetica-Bold", fontSize=8.4, leading=11, spaceBefore=5, spaceAfter=2)
    title = ParagraphStyle("T", parent=head, fontSize=14, leading=17, spaceBefore=0)
    p = lambda s, st=text: Paragraph(s, st)

    def table(rows, widths, right=()):
        t = Table([[p(str(c), text) if not hasattr(c, "wrap") else c for c in row] for row in rows], colWidths=[w * mm for w in widths], hAlign="LEFT")
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.Color(.85, .87, .9)), ("TOPPADDING", (0, 0), (-1, -1), 1.2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]))
        return t
    b = lambda s: "<b>%s</b>" % s

    def few(items, n, row, wide=1):
        """The first ``n`` entries as rows, and a row that says how many are left out."""
        items = list(items)
        rest = len(items) - n
        return [row(x) for x in items[:n]] + ([["and %d more, see the run" % rest] + [""] * wide] if rest > 0 else [])
    src = task["source"]
    story = [p(_safe(task["name"]), title),
             p("Strength, finite elements, not measured. %s · %s%s · %s" % (_safe(task.get("project", "")), _safe(src["name"]),
               ", revision " + _safe(src["revision"]) if src.get("revision") else "", str(task["created_at"])[:10]), small)]

    # pictures: the case with the highest stress, then the first mode
    pics, caps = [], []
    k = max(range(len(fine["cases"])), key=lambda i: fine["cases"][i]["stress"] or 0, default=None) if fine["cases"] else None
    size = float(np.linalg.norm(np.ptp(F["pos"], axis=0)))
    if k is not None:
        c = fine["cases"][k]
        top = float(c["stress"] or c["nodal"] or 1)
        grow = _nice(0.06 * size / c["u"]) if c["u"] else 1.0
        view = _view(F, F["vm%d" % k] >= 0.95 * top)
        pics.append([_image(picture.render(F["pos"] + grow * F["u%d" % k], F["tri"], F["vm%d" % k], vmin=0, vmax=top, view=view, size=(720, 540)), 88), _legend(top)])
        caps.append("Averaged stress, %s; movement drawn %s times" % (_safe(c["case"]), _n(grow, 2)))
    if fine["modes"]:
        d = F["mode0"]
        pics.append([_image(picture.render(F["pos"] + 0.08 * size * d, F["tri"], np.linalg.norm(d, axis=1), vmin=0, vmax=1, view="iso", size=(720, 540), ghost=F["pos"]), 88)])
        caps.append("First natural mode, %s Hz" % _n(fine["modes"][0]["hz"]))
    if pics:
        w = [91 * mm] * len(pics)
        story += [Spacer(1, 4), Table([pics, [p(c, small) for c in caps]], colWidths=w, hAlign="LEFT", style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))]

    # numbers
    names = [_safe(x["name"]) for x in geo["bodies"]]
    if fine["cases"]:
        rows = [[b("Load case"), b("Largest movement, mm"), b("Averaged stress, MPa"), b("Peak, MPa"), b("Safety on yield")]]
        edge = lambda c: " at a sharp edge" if c.get("edge") else ""
        for c in fine["cases"]:
            rows.append([_safe(c["case"]), _n(c["u"]), _n(c["stress"]) + edge(c), _n(c["peak"]), "%s (%s)" % (_n(c["safety"], 2), names[c["safety_body"]]) if c["safety"] is not None else "–"])
        story += [p("Loads", head), table(rows, (52, 34, 34, 24, 38))]
        for note in notes(r, names):
            story.append(p(note, text))
    if fine["modes"]:
        story += [p("Natural frequencies, Hz", head), p(" · ".join(_n(m["hz"], 4) for m in fine["modes"]))]
        rigid = [_safe(x) for x in r["upper_bound"]] + ["%s / %s" % (names[i], names[j]) for i, j in (r.get("bonded") or [])[:4]]
        if rigid:
            story.append(p("Upper bound: taken as rigid or as one piece are %s. The real part vibrates lower." % ", ".join(rigid), text))
        loose = [str(i + 1) for i, m in enumerate(fine["modes"]) if m.get("mark")]
        if loose:
            story.append(p("Still depends on the mesh: mode %s." % ", ".join(loose), text))
    if r.get("orders"):
        story += _orders_story(r, setup, p, head, small, table, b, few, names)
    rows = [[b("Two meshes"), b("Coarse"), b("Fine"), b("Change")]]
    label = {"hz": "First frequency, Hz", "u": "Movement, mm", "stress": "Averaged stress, MPa", "peak": "Peak, MPa"}
    used = r.get("meshes") or {}
    if (used.get("fine") or {}).get("size") and (used.get("coarse") or {}).get("size"):
        size, asked = used["fine"]["size"], setup["mesh"]["size"]
        rows.append(["Mesh size, mm", _n(used["coarse"]["size"]), _n(size),
                     "" if abs(size / asked - 1) < 1e-6 else "asked: %s; that gave two nearly equal meshes" % _n(asked)])
    rows += few(r["two_meshes"], 16, lambda q: [label[q["what"]] + (", " + _safe(q["case"]) if q.get("case") else ""), _n(q["coarse"]), _n(q["fine"]),
                                                "%+.1f %%%s" % (100 * q["change"], " sharp edge, no end value" if q.get("edge") else " still depends on the mesh" if q["mark"] else "")], 3)
    story += [p("Mesh check: %s and %s points" % ("{:,}".format(r["coarse"]["nodes"]), "{:,}".format(fine["nodes"])), head), table(rows, (70, 28, 28, 56))]

    # what went in
    rows = [[b("Body"), b("Material"), b("E, GPa"), b("Yield, MPa"), b("Mass, kg")]]
    rows += few(zip(names, (x["material"] for x in setup["bodies"]), fine["mass"]["bodies_kg"]), 14,
                lambda q: [q[0], _safe(q[1]["name"]), _n(q[1]["E"] / 1000), _n(q[1]["yield_mpa"]), _n(q[2])], 4)
    left = [p("Bodies", head), table(rows, (30, 26, 12, 14, 13))]
    m = r["mass"]
    rows = [["Mass", "%s kg" % _n(m["kg"], 4)], ["Centre of gravity, mm", ", ".join("%.1f" % (round(v, 1) + 0.0) for v in m["centre"])],
            ["Inertia about it, kg m2", ", ".join(_n(m["inertia_kgm2"][i][i]) for i in range(3))]]
    if r.get("power_per_mass"):
        rows.append(["Power per mass", "%s kW/kg" % _n(r["power_per_mass"] / 1000)])
    stiff = lambda k: " / ".join(_n(v / 1000) for v in k) + " kN/mm"
    held = lambda s: "%d bolts, seat %s mm" % (len(holes(s, geo)), _n(s["seat_d"])) if s["kind"] == "bolts" and s.get("seat_d") else \
        "%s, %d faces" % (SUPPORT_TEXT[s["kind"]], len(s["faces"]))
    rows += few(setup["supports"], 6, lambda s: ["Support: " + _safe(s["name"]), "%s, %s" % (held(s), stiff(s["k"]) if "k" in s else "rigid")])
    rows += few(setup["joints"], 5, lambda j: ["Joint: " + _safe(j["name"]), "%s / %s, %s" % (names[j["a"]], names[j["b"]], stiff(j["k"]) if any(j["k"]) else "open")])
    rows += few(setup["loads"], 8, lambda l: ["Load: " + _safe(l["name"]), _load_text(l)])
    rows += few(setup["masses"], 4, lambda q: ["Mass: " + _safe(q["name"]), "%s kg at %s mm, %s" % (_n(q["kg"]), ", ".join("%.0f" % (round(v) + 0.0) for v in q["centre"]), q["link"])])
    rows.append(["Reaction balance", "%.1e of the load" % r["balance"]])
    right = [p("Set-up", head), table(rows, (34, 50))]
    story.append(Table([[left, right]], colWidths=[97 * mm, 85 * mm], style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]), hAlign="LEFT"))
    story += [Spacer(1, 4), p("Linear calculation: touching bodies are bonded unless a joint is listed; no bolt preload, no sliding, no fatigue. Averaged stress = the highest von Mises stress "
                              "averaged round a point; at a sharp inner edge, where it has no end, the value only the hottest %s mm3 exceed. Left out: %s mm round rigid supports. Run %s. STEP SHA-256 %s." %
                              (_n(fine["hot_mm3"], 2), _n(fine["clear_mm"], 2), _safe(task["run"]), _safe(src["sha256"])), small)]
    doc = SimpleDocTemplate(str(Path(folder) / "report.pdf"), pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=10 * mm,
                            title="Strength of %s" % task["name"], author="AeroStator", creator="AeroStator")
    doc.build([KeepInFrame(182 * mm, 274 * mm, story, mode="shrink")])


def _rpm(v) -> str:
    return "%d" % round(v) if v is not None else "–"


def _outside(q) -> str:
    """A range to keep away from in whole rpm, rounded outward."""
    return "%d - %d" % (math.floor(q["from"]), math.ceil(q["to"]))


def _num(v) -> str:
    """An order or a margin as it was typed: 8, 1.5, not 8.00."""
    return "%g" % float("%.4g" % v)


_STATE_WORD = {"blocked": "blocked", "support": "depends on the support", "close": "close to a crossing", "unknown": "not enough computed", "clear": "clear"}
_STATE_RGB = {"blocked": (.80, .15, .15), "support": (.85, .47, .02), "close": (.52, .30, .05), "unknown": (.28, .33, .41), "clear": (.02, .59, .35)}
_MOVES = {"along": "along %s", "turns": "turns about %s", "tilts": "tilts about %s", "local": "bends in itself"}


def _moves(r: dict, mode: int) -> str:
    modes = r["fine"]["modes"]
    if mode > len(modes):                                   # a mode that only the soft support has
        modes = (r.get("soft") or {}).get("modes") or []
    key, axis = orders.mode_moves(modes[mode - 1].get("share") if 0 < mode <= len(modes) else None)
    return _MOVES[key] % axis if "%s" in _MOVES[key] else _MOVES[key]


SCREEN = ("This is a check of frequencies for the orders entered above. Not covered: torsion of the shaft line, how strong a vibration is, and damping.")


def _missing(q: dict, o: dict) -> str:
    """What has to be computed before a speed can be called clear."""
    if q["what"] == "support":
        return "Only one support stiffness was computed; a soft and a stiff one are needed."
    if q["what"] == "same_mesh":
        return "The two meshes are nearly the same, so they prove nothing; another mesh size is needed."
    if q["what"] == "mesh":
        return "The natural modes were not compared on two meshes."
    if q["what"] == "no_modes":
        return "The run has no natural modes stored; compute it again."
    if q["what"] == "apart":
        return "The two meshes differ by %s %%, so they prove nothing; a finer mesh is needed." % _n(q["mesh_pct"], 3)
    return "The modes are known up to %s Hz, %s Hz are needed%s%s." % (_n(q["known_hz"], 4), _n(q["needed_hz"], 4), ": no speed above %d rpm can be called clear" % math.floor(o["verified_rpm"])
                                                                       if 0 < o["verified_rpm"] < o["rpm_max"] else "", " (the limit of 40 modes is reached)" if q["limit"] else "")


def _orders_story(r, setup, p, head, small, table, b, few, names) -> list:
    """The section of the engine orders: the diagram, the working speeds with their state, the ranges of every order and the clear speeds."""
    from reportlab.lib.units import mm
    o, e = r["orders"], setup.get("excitation") or {}
    out = [p("Engine orders and blocked speeds%s" % (": " + _safe(e["name"]) if e.get("name") else ""), head), _OrdersDrawing(o, r, 182 * mm, 60 * mm)]
    on = ", ".join(_num(n) for n in o["orders"])
    out.append(p("Counted orders: %s.%s" % (on, " Switched off: %s." % ", ".join(_num(n) for n in o["off"]) if o["off"] else ""), small))

    def colour(state, text):
        return '<font color="#%02x%02x%02x"><b>%s</b></font>' % (*[round(255 * c) for c in _STATE_RGB[state]], text)

    def work(w):
        n = w["nearest"]
        row = ["%g" % float("%.7g" % w["rpm"]), colour(w["state"], _STATE_WORD[w["state"]])]
        if n is None:
            return row + ["–", "–", "–"]
        return row + ["mode %d x order %s at %s rpm" % (n["mode"], _num(n["order"]), _rpm(n["rpm"])),
                      "between soft and stiff" if n["between"] else "%s %%" % _n(n["distance_pct"], 3), "soft" if n["support"] == "soft" else "stiff"]
    rows = [[b("Working speed, rpm"), b("State"), b("Nearest crossing"), b("Distance"), b("Support")]]
    rows += few(o["working"], 12, work, 4)
    out.append(table(rows, (28, 36, 56, 36, 26)))

    def spans(v):
        return "<br/>".join("%s (mode %d, %s)" % (_outside(q), q["mode"], _moves(r, q["mode"])) for q in v[:6]) + (" ..." if len(v) > 6 else "") if v else "–"
    rows = [[b("Order"), b(colour("blocked", "Blocked") + ", rpm"), b(colour("support", "Depends on the support") + ", rpm"), b(colour("close", "Close to a crossing") + ", rpm")]]
    rows += few(o["by_order"], 10, lambda q: ["order %s" % _num(q["order"]), spans(q["blocked"]), spans(q["support"]), spans(q.get("close") or [])], 2)
    out.append(table(rows, (18, 55, 55, 55)))
    free = ["%d to %d rpm" % tuple(c["rpm"]) for c in o["clear"] if c["rpm"]]
    out.append(p(colour("clear", "Clear speeds: " + ", ".join(free)) if free else "No speed in this range can be called clear.", small))
    if o["missing"]:
        out.append(p(colour("unknown", "Not enough computed. ") + " ".join(_missing(q, o) for q in o["missing"]), small))
    note = [SCREEN]
    if o.get("not_entered"):
        note.append("Not entered and not checked: orders %s (cylinders that do not work alike, unbalance)." % ", ".join(_num(n) for n in o["not_entered"]))
    note.append("Blocked: from %s %% below the lower to %s %% above the higher of the two mesh values of a crossing." % ((_num(o["margin_pct"]),) * 2))
    seen = {q["mode"] for row in o["by_order"] for k in ("blocked", "support", "close") for q in row[k]}
    wide = [m for m in o["margins"] if (m["mesh_pct"] or 0.0) > o["margin_pct"] + 1e-9 and m["mode"] in seen]
    note += ["Mode %d, %s support: %s %%, the difference between the two meshes." % (m["mode"], m["support"], _num(m["margin_pct"])) for m in wide[:8]]
    if any(m["margin_pct"] < o["close_pct"] for m in o["margins"]):
        note.append("Closer than %s %%: close to a crossing." % _num(o["close_pct"]))
    if o["two_supports"]:
        note.append("The soft and the stiff support bound every mode, a speed between the two crossings of one mode depends on the real support.")
    kg, extra = r["mass"]["kg"], sum(float(m.get("kg") or 0.0) for m in setup.get("masses") or [])
    note.append("Mass in this model: %s kg%s. Compare it with the real assembly (rotor, winding, housing, water): if the real one is 25 %% heavier, its frequencies are about 10.6 %% lower."
                % (_n(kg, 4), ", of it %s kg as added masses" % _n(extra, 3) if extra else ""))
    note.append("The support stiffness is an assumption. A knock test on the mounted set gives the real first frequency."
                if any("k" in s or "k_soft" in s for s in setup["supports"]) else
                "The supports are taken as rigid, so the frequencies are upper bounds. A knock test on the mounted set gives the real first frequency.")
    out.append(p(" ".join(note), small))
    return out


def _OrdersDrawing(o: dict, r: dict, width: float, height: float):
    """The speed diagram as a vector drawing: speed across, Hz up; orders as rays ("order n", a switched-off one thin and dashed), modes as lines or
    bands, blocked speeds shaded red, speeds that depend on the support hatched amber, working speeds as vertical lines in the colour of their state."""
    from reportlab.graphics.shapes import Drawing, Line, Rect, String
    from reportlab.lib.colors import Color
    d = Drawing(width, height)
    left, right, top, bottom, fs = 34.0, 52.0, 8.0, 18.0, 6.5
    x0, x1, lo, hi = left, width - right, o["rpm_min"], o["rpm_max"]
    y0, y1 = bottom, height - top
    modes = [m["hz"] for m in r["fine"]["modes"]]
    soft = [m["hz"] for m in (r.get("soft") or {}).get("modes", [])]
    modes += soft[len(modes):]                              # a mode that only the soft support has is one line
    every = sorted([(n, False) for n in o["orders"]] + [(n, True) for n in o.get("off", [])])
    ymax = 1.15 * max([modes[0] if modes else 0.0, soft[0] if soft else 0.0, max(n for n, _ in every) * hi / 60.0])
    X = lambda v: x0 + (v - lo) / (hi - lo) * (x1 - x0)
    Y = lambda f: y0 + f / ymax * (y1 - y0)
    grey, blue = Color(.35, .38, .42), Color(.15, .35, .75)
    d.add(Rect(x0, y0, x1 - x0, y1 - y0, strokeColor=Color(.8, .82, .85), fillColor=None, strokeWidth=0.4))
    for q in o["bands"]:
        a, w = X(q["from"]), max(X(q["to"]) - X(q["from"]), 0.6)
        if q["state"] == "blocked":
            d.add(Rect(a, y0, w, y1 - y0, fillColor=Color(.97, .78, .78), strokeColor=None))
        elif q["state"] == "unknown":
            d.add(Rect(a, y0, w, y1 - y0, fillColor=Color(.90, .91, .93), strokeColor=None))
        elif q["state"] == "close":
            d.add(Rect(a, y0, w, y1 - y0, fillColor=Color(1.0, .96, .72), strokeColor=None))     # plain light yellow, no hatching
        else:
            d.add(Rect(a, y0, w, y1 - y0, fillColor=Color(.99, .94, .84), strokeColor=None))
            h = y1 - y0
            t = -h
            while t < w:                                    # diagonal hatching, cut to the rectangle
                xa, xb = max(t, 0.0), min(w, t + h)
                if xb > xa:
                    d.add(Line(a + xa, y0 + xa - t, a + xb, y0 + xb - t, strokeColor=Color(.85, .47, .02), strokeWidth=0.4))
                t += 4.0
    taken, names_of = [], []
    for k, f in enumerate(modes):
        g = soft[k] if k < len(soft) else f
        lo_f, hi_f = min(f, g), max(f, g)
        if lo_f > ymax:
            continue
        if hi_f > lo_f:
            d.add(Rect(x0, Y(lo_f), x1 - x0, Y(min(hi_f, ymax)) - Y(lo_f), fillColor=Color(.82, .88, .97), strokeColor=None))
        d.add(Line(x0, Y(min(hi_f, ymax)), x1, Y(min(hi_f, ymax)), strokeColor=blue, strokeWidth=0.7))
        if hi_f > lo_f:
            d.add(Line(x0, Y(lo_f), x1, Y(lo_f), strokeColor=blue, strokeWidth=0.7, strokeDashArray=(2, 2)))
        label = "%d %s" % (k + 1, _moves(r, k + 1))
        w, base = len(label) * fs * 0.52, Y(min(hi_f, ymax)) + 3.0                 # above the line with a gap
        spot = None
        for x in range(int(x0) + 4, int(x1 - w - 4), 8):
            ray_hit = any(min(Y(n * (lo + (x - x0) / (x1 - x0) * (hi - lo)) / 60.0), Y(n * (lo + (x + w - x0) / (x1 - x0) * (hi - lo)) / 60.0)) < base + fs + 1.5
                          and max(Y(n * (lo + (x - x0) / (x1 - x0) * (hi - lo)) / 60.0), Y(n * (lo + (x + w - x0) / (x1 - x0) * (hi - lo)) / 60.0)) > base - 1.5 for n, _off in every)
            if not ray_hit and not any(x < c + cw + 2 and c < x + w + 2 and base < cb + fs and cb < base + fs for c, cw, cb in taken):
                spot = x
                break
        spot = x0 + 4 if spot is None else spot
        taken.append((spot, w, base))
        names_of.append((spot, w, base, label))
    for spot, w, base, label in names_of:                   # above every line, on white: modes close to each other leave no free place
        d.add(Rect(spot - 1, base - 1.2, w + 2, fs + 0.6, fillColor=Color(1, 1, 1), strokeColor=None))
        d.add(String(spot, base, label, fontName="Helvetica-Bold", fontSize=fs, fillColor=blue))
    ends = []
    for n, off in every:                                    # the labels at the ends, pushed apart by one line
        ends.append([Y(n * hi / 60.0) - 2.0, n, off])
        d.add(Line(X(lo), Y(n * lo / 60.0), X(hi), Y(n * hi / 60.0), strokeColor=Color(.6, .62, .66) if off else grey, strokeWidth=0.35 if off else 0.6,
                   strokeDashArray=(2, 2) if off else None))
    last = None
    for row in sorted(ends, key=lambda q: -q[0]):
        if last is not None and last - row[0] < fs + 1:
            row[0] = last - fs - 1
        last = row[0]
        d.add(String(x1 + 3, row[0], "order %s%s" % (_num(row[1]), " (off)" if row[2] else ""), fontName="Helvetica", fontSize=fs, fillColor=grey))
    for w in o["working"]:
        c = _STATE_RGB[w["state"]]
        d.add(Line(X(w["rpm"]), y0, X(w["rpm"]), y1, strokeColor=Color(*c), strokeWidth=1.2))
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        d.add(String(X(v), 6, _rpm(v), fontName="Helvetica", fontSize=fs, fillColor=grey, textAnchor="middle"))
        f = ymax * i / 4
        d.add(String(x0 - 3, Y(f) - 2, _rpm(f), fontName="Helvetica", fontSize=fs, fillColor=grey, textAnchor="end"))
    d.add(String(x1, 0, "rpm", fontName="Helvetica", fontSize=fs, fillColor=grey, textAnchor="end"))
    d.add(String(2, y1 - 6, "Hz", fontName="Helvetica", fontSize=fs, fillColor=grey))
    return d


def notes(r: dict, names: list) -> list:
    """What the numbers do not say by themselves (the page shows the same)."""
    out = []
    if r["schema"] == "structural-result-1":
        out.append("Computed before 26 December 2026: the stress left out the zone beside rollers and the hottest place of small radii, the safety factor may be too high. Compute it again.")
    for c in r["fine"]["cases"]:
        for q in sorted((q for q in c.get("pulls") or [] if q["opens"]), key=lambda q: -q["pull_n"])[:2]:
            out.append("%s: the joined face %s / %s is pulled apart with %s N, on average %s MPa over %d %% of its area, more at the rim. Without glue, a weld or bolts it opens there and the result does not hold." %
                       (_safe(c["case"]), names[q["a"]], names[q["b"]], _n(q["pull_n"]), _n(q["pull_mpa"], 2), round(100 * q["pull_area"])))
    out = out[:6]
    if r.get("apart"):
        out.append("These bodies do not touch, no force goes from one to the other: %s." % " | ".join(" + ".join(names[i] for i in g) for g in r["apart"][:6]))
    if r.get("no_yield") and len(r["no_yield"]) < len(names):
        out.append("No yield strength given, not in the safety factor: %s." % ", ".join(names[i] for i in r["no_yield"][:8]))
    if r.get("same_mesh"):
        out.append("The two meshes are nearly the same, their comparison says nothing.")
    return out


def _nice(x: float) -> float:
    """1, 2 or 5 times a power of ten, not above ``x``; never less than the true movement."""
    if not math.isfinite(x) or x <= 1:
        return 1.0
    e = 10.0 ** math.floor(math.log10(x))
    return max(q * e for q in (1, 2, 5) if q * e <= x * (1 + 1e-9))


def _view(F, hot):
    """Look at the side the hottest place is on."""
    if not hot.any():
        return "iso"
    d = F["pos"][hot].mean(axis=0) - 0.5 * (F["pos"].min(axis=0) + F["pos"].max(axis=0))
    s = [1.0 if v >= 0 else -1.0 for v in d]
    return ((1.0 * s[0], 1.0 * s[1], 0.8 * s[2]), (0, 0, 1))


def _load_text(l: dict) -> str:
    v = l.get("vector")
    if l["kind"] == "pressure":
        t = "%s MPa" % _n(l["mpa"])
    elif l["kind"] == "temperature":
        t = "%+g K" % l["dT"]
    else:
        t = "%s %s" % (" / ".join(_n(x) for x in v), {"force": "N", "torque": "N m", "g": "g"}[l["kind"]])
    return t + (", " + _safe(l["case"]) if l["case"] else "")
