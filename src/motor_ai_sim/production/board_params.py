"""What a bare board is made of and how it is assembled: the few parameters every board shop asks for, recorded with the file set of the revision and printed on the
order sheet.  All of them are optional; a set without them stays as it was."""
from __future__ import annotations

from typing import Any

from motor_ai_sim.production import order as O

FINISHES = {"hasl": "HASL 喷锡", "hasl_lead_free": "HASL lead-free 无铅喷锡", "enig": "ENIG 沉金", "osp": "OSP", "immersion_silver": "Immersion silver 沉银",
            "immersion_tin": "Immersion tin 沉锡", "hard_gold": "Hard gold 镀硬金"}
COLOURS = {"green": "green 绿色", "black": "black 黑色", "blue": "blue 蓝色", "red": "red 红色", "white": "white 白色", "yellow": "yellow 黄色", "purple": "purple 紫色"}
SIDES = {"top": "top side 顶面", "bottom": "bottom side 底面", "both": "both sides 双面"}
CHOICES = {"finish": FINISHES, "colour": COLOURS, "sides": SIDES}
#: number -> (from, to, whole)
NUMBERS = {"layers": (1, 64, True), "thickness_mm": (0.1, 10.0, False), "copper_oz": (0.25, 20.0, False), "inner_copper_oz": (0.25, 20.0, False)}
_NAMES = {"layers": "Layers", "thickness_mm": "Thickness, mm", "copper_oz": "Outer copper, oz", "inner_copper_oz": "Inner copper, oz", "finish": "Surface finish",
          "colour": "Solder mask colour", "sides": "Assembly sides"}


def choices() -> dict:
    return {k: list(v) for k, v in CHOICES.items()}


def clean(raw: Any, assembly: bool) -> dict:
    """The parameters that were given, checked; {} when none.  ``OrderError`` naming the one that is wrong.  The sides belong to an assembled board, the inner copper to
    one with more than two layers."""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or set(raw) - set(NUMBERS) - set(CHOICES):
        raise O.OrderError("bad_params", "Board parameters: unknown field.")
    out: dict = {}
    for key, (low, high, whole) in NUMBERS.items():
        value = raw.get(key)
        if value in (None, ""):
            continue
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high and (not whole or float(value).is_integer())
        if not ok:
            raise O.OrderError("bad_params", "%s: %s %g to %g." % (_NAMES[key], "a whole number" if whole else "a number", low, high))
        out[key] = int(value) if float(value).is_integer() else float(value)
    for key, known in CHOICES.items():
        value = raw.get(key)
        if value in (None, ""):
            continue
        if not isinstance(value, str) or value not in known:
            raise O.OrderError("bad_params", "%s: choose one of the list." % _NAMES[key])
        out[key] = value
    if "sides" in out and not assembly:
        raise O.OrderError("bad_params", "Assembly sides: only for a board with assembly.")
    if "inner_copper_oz" in out and out.get("layers", 0) <= 2:
        raise O.OrderError("bad_params", "Inner copper: only for a board with more than 2 layers.")
    return out


def sheet_line(params: Any) -> str:
    """One line for the order sheet, EN and ZH; "" without parameters."""
    p = params if isinstance(params, dict) else {}
    parts = [text % p[key] for key, text in (("layers", "%d layers 层"), ("thickness_mm", "%g mm"), ("copper_oz", "outer copper 外层铜厚 %g oz"), ("inner_copper_oz", "inner copper 内层铜厚 %g oz"))
             if key in p]
    parts += [FINISHES[p["finish"]]] if p.get("finish") in FINISHES else []
    parts += ["solder mask 阻焊 " + COLOURS[p["colour"]]] if p.get("colour") in COLOURS else []
    parts += ["assembly 贴装 " + SIDES[p["sides"]]] if p.get("sides") in SIDES else []
    return "Board 电路板: " + ", ".join(parts) if parts else ""
