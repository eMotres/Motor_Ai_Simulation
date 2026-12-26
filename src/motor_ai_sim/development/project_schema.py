"""The diagram of a project, tab Schemas (owner 2026-12-26: «Specification, а потом схемы. Там будет интерактивная схема»).

The project and its parts as blocks, a part with parts of its own as a group that opens in place, and the links between them.  A project
has the diagram of the whole system (``MAIN``) and may have more (wiring, cooling ...), each with its own versions.  The format is ``project-diagram-1`` (docs/PROJECT_DIAGRAM.md) with references: a block with ``part`` stands for a project,
a block with ``role`` for the supply, controller, load or cooling a motor's own specification describes, any other block is a plain box
with its own text.

**A saved diagram holds references only.**  Names, stage, values, what a link carries and where its two sides do not fit are filled in at
each reading (``answer``), from the specifications and by the rights of the reader.  Until somebody saves the diagram of the whole system, it
is made from the tree of projects (``automatic``); after that a new part is added to it and a part that is gone is left out, the rest stays
where it was put.  Another diagram shows what was drawn on it and nothing more.

**A part the reader may not open is not in the answer at all**: not as a block, not in a link, not in a text that names it, in the present
diagram and in every earlier version alike (``_Reader.hide``).  An editor who does not see everything saves without losing it (``merge``).

``schemas.json`` holds the present version of every diagram, ``schemas_history.jsonl`` every saved version, one per line; both beside the
project record."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import Any, Callable, Iterable, Optional

from motor_ai_sim.development import access, project_schema_facts as facts, project_tree, project_type, store

FILE, HISTORY = "schemas.json", "schemas_history.jsonl"
FORMAT, SUFFIX = "project-diagram-1", ".diagram.json"
MAX_BYTES, MAX_ITEMS, MAX_SCHEMAS = 512 * 1024, 1000, 20
MAIN = "main"                                                  # the diagram of the whole system

LAYERS = (
    {"id": "dc", "title": "DC power", "color": "#b91c1c", "power": True, "line": "solid", "kind": "dc"},
    {"id": "phases", "title": "Motor phases", "color": "#7e22ce", "power": True, "line": "solid", "kind": "phases"},
    {"id": "shaft", "title": "Shaft", "color": "#475569", "line": "solid", "kind": "shaft"},
    {"id": "signal", "title": "CAN and signals", "color": "#1d4ed8", "line": "dashed", "kind": "signal"},
    {"id": "sensor", "title": "Sensors", "color": "#0e7490", "line": "dotted", "kind": "sensor"},
    {"id": "cooling", "title": "Cooling", "color": "#0891b2", "line": "dashed", "kind": "cooling"},
    {"id": "fixing", "title": "Fixing", "color": "#78716c", "line": "dotted", "kind": "fixing"},
)
LAYER_KINDS = tuple(layer["kind"] for layer in LAYERS)
ROLES = (facts.SUPPLY, facts.CONTROLLER, facts.MOTOR, facts.LOAD, facts.COOLING, facts.CONTROL)

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PORT = re.compile(r"^[lrtb][1-7]$")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def part_id(project_id: str) -> str:
    """The id of the block of a project: the same in every version of every diagram."""
    name = f"p-{project_id}"
    return name if len(name) <= 64 else "p-" + hashlib.sha256(project_id.encode()).hexdigest()[:32]


# ── checking what a page sends or a document holds ────────────────────────────────────────────────────────────────────────────────

def _object(value: Any, what: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(what)
    return value


def _list(value: Any, what: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ITEMS:
        raise ValueError(what)
    return value


def _text(value: Any, what: str, most: int = 2000) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > most:
        raise ValueError(what)
    return value


def _id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise ValueError(what)
    return value


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) >= 1e6:
        raise ValueError(what)
    return round(value, 1)


def _project(value: Any, what: str) -> str:
    if not isinstance(value, str) or not store.valid_id(value):
        raise ValueError(what)
    return value


def _choice(value: Any, known: Iterable[str], what: str) -> str:
    if value not in tuple(known):
        raise ValueError(what)
    return value


def _with(row: dict, **more: Any) -> dict:
    """``row`` with the values that say something: an empty text, list or False is left out of the file."""
    return {**row, **{k: v for k, v in more.items() if v not in ("", None, [], False)}}


def _params(value: Any, what: str) -> list:
    out = []
    for pair in _list(value, what):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(what)
        out.append([_text(pair[0], what, 200), _text(pair[1], what)])
    return out


def _notes(row: dict, at: str) -> dict:
    return {"note": _text(row.get("note"), f"{at}.note"), "open": [_text(o, f"{at}.open") for o in _list(row.get("open"), f"{at}.open")]}


def _box(row: dict, at: str) -> dict:
    """The place of a block; one without ``x`` and ``y`` is arranged by the page (``placed`` false)."""
    out = {k: _number(row.get(k) or 0, f"{at}.{k}") for k in ("x", "y", "w", "h")}
    return {**out, "placed": False} if row.get("placed") is False or row.get("x") is None or row.get("y") is None else out


def _unique(rows: list[dict], what: str) -> None:
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError(f"{what}: duplicate id")


def normalize(raw: Any) -> dict:
    """A checked copy of a diagram with nothing in it that is filled in at reading; ``ValueError`` names the place of the first fault."""
    raw = _object(raw, "diagram")
    if raw.get("format") != FORMAT:
        raise ValueError(f"format: {FORMAT}")
    layers, groups, nodes, edges = [], [], [], []
    for i, row in enumerate(_list(raw.get("layers") or [dict(layer) for layer in LAYERS], "layers")):
        at, row = f"layers[{i}]", _object(row, f"layers[{i}]")
        if not isinstance(row.get("color"), str) or not _COLOR.match(row["color"]):
            raise ValueError(f"{at}.color")
        layers.append(_with({"id": _id(row.get("id"), f"{at}.id"), "title": _text(row.get("title"), f"{at}.title", 100), "color": row["color"]},
                            power=row.get("power") is True, line=_choice(row.get("line", "solid"), ("solid", "dashed", "dotted"), f"{at}.line"),
                            kind=_choice(row["kind"], LAYER_KINDS, f"{at}.kind") if row.get("kind") else ""))
    for i, row in enumerate(_list(raw.get("groups"), "groups")):
        at, row = f"groups[{i}]", _object(row, f"groups[{i}]")
        part = _project(row["part"], f"{at}.part") if row.get("part") else ""
        groups.append(_with({"id": _id(row.get("id"), f"{at}.id"), **_box(row, at)}, part=part, group=_id(row["group"], f"{at}.group") if row.get("group") else "",
                            title="" if part else _text(row.get("title"), f"{at}.title", 200), closed=row.get("closed") is True,
                            project=_project(row["project"], f"{at}.project") if row.get("project") and not part else "",
                            note=_text(row.get("note"), f"{at}.note")))
    for i, row in enumerate(_list(raw.get("nodes"), "nodes")):
        at, row = f"nodes[{i}]", _object(row, f"nodes[{i}]")
        node = _with({"id": _id(row.get("id"), f"{at}.id"), **_box(row, at)}, group=_id(row["group"], f"{at}.group") if row.get("group") else "", **_notes(row, at))
        if row.get("part"):
            node["part"] = _project(row["part"], f"{at}.part")
        elif row.get("role"):
            node["role"] = _choice(row["role"], ROLES, f"{at}.role")
        else:
            node = _with({**node, "title": _text(row.get("title"), f"{at}.title", 200), "status": _status(row, at)}, subtitle=_text(row.get("subtitle"), f"{at}.subtitle", 200),
                         project=_project(row["project"], f"{at}.project") if row.get("project") else "", params=_params(row.get("params"), f"{at}.params"),
                         kind=_choice(row["kind"], facts.KINDS, f"{at}.kind") if row.get("kind") else "")
        nodes.append(node)
    _unique(layers, "layers"), _unique(groups + nodes, "blocks")
    frames, known = {g["id"]: g for g in groups}, {r["id"] for r in groups + nodes}
    for row in groups + nodes:
        above, seen = row.get("group"), {row["id"]}
        while above:
            if above in seen or above not in frames:
                raise ValueError(f"{row['id']}.group")
            seen.add(above)
            above = frames[above].get("group")
    parts = [r["part"] for r in groups + nodes if r.get("part")]
    if len(set(parts)) != len(parts):
        raise ValueError("a part of the project stands on the diagram twice")
    layer_ids = {layer["id"] for layer in layers}
    for i, row in enumerate(_list(raw.get("edges"), "edges")):
        at, row = f"edges[{i}]", _object(row, f"edges[{i}]")
        ends = {k: _id(row.get(k), f"{at}.{k}") for k in ("from", "to", "layer")}
        if ends["from"] not in known or ends["to"] not in known or ends["from"] == ends["to"]:
            raise ValueError(f"{at}: its two blocks")
        if ends["layer"] not in layer_ids:
            raise ValueError(f"{at}.layer")
        for k in ("fromPort", "toPort"):                       # without a port the page takes the nearer side
            if row.get(k) is not None and not (isinstance(row[k], str) and _PORT.match(row[k])):
                raise ValueError(f"{at}.{k}")
            ends.update({k: row[k]} if row.get(k) else {})
        edges.append(_with({"id": _id(row.get("id") or f"w{i + 1}", f"{at}.id"), **ends, "status": _status(row, at)}, label=_text(row.get("label"), f"{at}.label", 200), both=row.get("both") is True,
                           params=_params(row.get("params"), f"{at}.params"), **_notes(row, at)))
    _unique(edges, "edges")
    out = _with({"format": FORMAT, "layers": layers, "groups": groups, "nodes": nodes, "edges": edges}, note=_text(raw.get("note"), "note"))
    if len(json.dumps(out, ensure_ascii=False).encode("utf-8")) > MAX_BYTES:
        raise ValueError("the diagram is too large")
    return out


def _status(row: dict, at: str) -> str:
    return _choice(row.get("status") or "open", ("decided", "open", "gap"), f"{at}.status")


# ── the tree a reader sees ────────────────────────────────────────────────────────────────────────────────────────────────────────

class _Reader:
    """The project with the parts one person may open, and what the other parts are called (so that no text names them)."""

    def __init__(self, user: dict, project: dict) -> None:
        self.user, self.root = user, str(project["id"])
        self.records: dict[str, dict] = {self.root: project}
        self.children: dict[str, list[str]] = {}
        self._read: dict[str, dict] = {}
        below: dict[str, list[dict]] = {}
        for record in store.list_projects():
            if project_tree.of(record):
                below.setdefault(project_tree.of(record), []).append(record)
        hidden: list[dict] = []
        queue = [(self.root, True)]
        seen = {self.root}
        while queue:
            above, shown = queue.pop(0)
            for record in below.get(above, []):
                pid = str(record.get("id"))
                if pid in seen:
                    continue
                seen.add(pid)
                visible = shown and access.can_view(user, record)          # what hangs under a hidden part is not shown either: it would tell of it
                if visible:
                    self.records[pid] = record
                    self.children.setdefault(above, []).append(pid)
                else:
                    hidden.append(record)
                queue.append((pid, visible))
        self._hidden = [str(v) for r in hidden for v in (r.get("title"), r.get("id"))]

    def in_tree(self, pid: str) -> bool:
        return pid in self.records

    def may_open(self, pid: str) -> bool:
        """A project outside the tree that a hand-made box points to."""
        if pid in self.records:
            return True
        record = store.get_project(pid)
        if record is None or access.can_view(self.user, record):
            return record is not None
        self._hidden += [str(record.get("title")), pid]
        return False

    def facts(self, pid: str) -> dict:
        if pid not in self._read:
            self._read[pid] = facts.read(self.records[pid])
        return self._read[pid]

    def names_hidden(self) -> Callable[[str], bool]:
        """Does a text name a part this person may not open?"""
        words = sorted({w.strip() for w in self._hidden if len(w.strip()) >= 2}, key=len, reverse=True)
        if not words:
            return lambda text: False
        pattern = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, words)) + r")(?!\w)", re.I)
        return lambda text: bool(pattern.search(text))

    def hide(self, stored: dict) -> dict:
        """A copy of a stored diagram without anything about a part this person may not open."""
        d = copy.deepcopy(stored)
        gone: set[str] = set()
        for row in d["groups"] + d["nodes"]:                  # a plain box of a project that is no more stays, without the way to it
            if row.get("project") and not self.in_tree(row["project"]) and store.get_project(row["project"]) is None:
                row.pop("project")
        for row in d["groups"] + d["nodes"]:
            if row.get("part") and not self.in_tree(row["part"]) or row.get("project") and not self.may_open(row["project"]):
                gone.add(row["id"])
        names = self.names_hidden()
        gone |= {r["id"] for r in d["groups"] + d["nodes"] if names(f"{r.get('title') or ''}\n{r.get('subtitle') or ''}")}
        grown = True
        while grown:                                          # what stands in a hidden frame, and a plain box that belongs to hidden blocks only
            size = len(gone)
            gone |= {r["id"] for r in d["groups"] + d["nodes"] if r.get("group") in gone}
            for row in d["nodes"]:
                ends = [e["to"] if e["from"] == row["id"] else e["from"] for e in d["edges"] if row["id"] in (e["from"], e["to"])]
                if ends and not row.get("part") and not row.get("role") and set(ends) <= gone:
                    gone.add(row["id"])
            grown = len(gone) > size
        for key in ("groups", "nodes"):
            d[key] = [r for r in d[key] if r["id"] not in gone]
        d["edges"] = [e for e in d["edges"] if e["from"] not in gone and e["to"] not in gone]
        for row in [d, *d["layers"], *d["groups"], *d["nodes"], *d["edges"]]:
            for key in ("note", "label", "title"):
                if row.get(key) and names(row[key]):
                    row.pop(key)
            if row.get("open"):
                row["open"] = [o for o in row["open"] if not names(o)]
            if row.get("params"):
                row["params"] = [p for p in row["params"] if not names("\n".join(p))]
        return d


# ── the diagram made from the tree ────────────────────────────────────────────────────────────────────────────────────────────────

def automatic(reader: _Reader) -> dict:
    """The first diagram: the blocks of the tree, and the links the kinds of the parts suggest.  No place is chosen here (``placed``
    is false on every block): the page arranges them."""
    d: dict = {"format": FORMAT, "layers": [dict(layer) for layer in LAYERS], "groups": [], "nodes": [], "edges": []}
    links: set = set()

    def link(a: str, b: str, kind: str) -> None:
        if a != b and (a, b, kind) not in links:
            links.add((a, b, kind))
            d["edges"].append({"id": f"a{len(d['edges']) + 1}", "from": a, "to": b, "layer": kind, "status": "open"})

    def block(pid: str, group: str) -> None:
        row = {"id": part_id(pid), "part": pid, "x": 0, "y": 0, "w": 0, "h": 0, **({"group": group} if group else {})}
        parts = reader.children.get(pid)
        if not parts:
            d["nodes"].append(row)
            return
        d["groups"].append({**row, **({"closed": True} if group else {})})       # the project itself is the outer frame, always open
        for child in parts:
            block(child, row["id"])

    def of_kind(pids: list[str], *kinds: str) -> list[str]:
        """The parts of these kinds, looked for inside a group first: the controller in a drive, else the drive itself."""
        out = []
        for pid in pids:
            inside = of_kind(reader.children.get(pid, []), *kinds)
            out += inside or ([pid] if reader.facts(pid)["kind"] in kinds else [])
        return out

    def pair(left: list[str], right: list[str], kind: str) -> None:
        if len(left) == 1 or len(right) == 1:
            pairs = [(a, b) for a in left for b in right]
        else:
            pairs = list(zip(left, right)) if len(left) == len(right) else []
        for a, b in pairs:
            link(part_id(a), part_id(b), kind)

    def level(pids: list[str]) -> None:
        own = {k: [p for p in pids if reader.facts(p)["kind"] == k] for k in facts.KINDS}
        controllers = of_kind(pids, facts.CONTROLLER)
        inside = {p for c in controllers for p in pids if c in _below(reader, p)}
        # a drive that states a supply voltage and holds no controller of its own takes the supply itself
        users = controllers + ([m for m in own[facts.MOTOR] if m not in inside and "v_max" in reader.facts(m)["limits"]] if not own[facts.CONTROLLER] else [])
        sources = own[facts.BATTERY] + own[facts.GENERATOR]
        hub = own[facts.DISTRIBUTION]
        for c in own[facts.CHARGER]:
            for b in own[facts.BATTERY]:
                link(part_id(c), part_id(b), "dc")
        for s in sources:
            for t in hub or users:
                link(part_id(s), part_id(t), "dc")
        for h in hub:
            for t in users + own[facts.CONTROL]:
                link(part_id(h), part_id(t), "dc")
        motors = [m for m in own[facts.MOTOR]]
        pair(own[facts.CONTROLLER], [m for m in motors if m not in inside], "phases")
        gears, props = own[facts.GEARBOX], own[facts.PROPELLER]
        pair(motors, gears or props, "shaft")
        if gears:
            pair(gears, props, "shaft")
        for c in own[facts.CONTROL]:
            for t in users:
                link(part_id(c), part_id(t), "signal")
        for s in own[facts.SENSOR]:
            for t in own[facts.CONTROL] or own[facts.CONTROLLER]:
                link(part_id(s), part_id(t), "sensor")
        for c in own[facts.COOLING]:
            for t in motors + own[facts.CONTROLLER]:
                link(part_id(c), part_id(t), "cooling")
        for c in own[facts.CHASSIS]:                          # only what the chassis itself names as fixed to it
            for row in facts.interfaces(reader.records[c]):
                kind = facts.kind_of({"project_type": project_type.OTHER, "title": row["title"]})
                for t in own.get(kind, []) if row["kind"] == "mechanical" and kind != facts.OTHER else []:
                    link(part_id(c), part_id(t), "fixing")
        for pid in pids:
            if reader.children.get(pid):
                level(reader.children[pid])

    block(reader.root, "")
    if reader.children.get(reader.root):
        level(reader.children[reader.root])
    else:
        _alone(reader, d, link)
    return d


def _below(reader: _Reader, pid: str) -> set[str]:
    out = {pid}
    for child in reader.children.get(pid, []):
        out |= _below(reader, child)
    return out


def _alone(reader: _Reader, d: dict, link: Callable[[str, str, str], None]) -> None:
    """A project without parts: what stands around it by its own specification, as plain boxes."""
    me, project = part_id(reader.root), reader.records[reader.root]

    def beside(name: str) -> str:
        d["nodes"].append({"id": f"r-{name}", "role": name, "x": 0, "y": 0, "w": 0, "h": 0})
        return f"r-{name}"
    form = project_type.of(project)
    if form == project_type.MOTOR:
        controller = beside(facts.CONTROLLER)
        link(beside(facts.SUPPLY), controller, "dc")
        link(controller, me, "phases")
        link(me, beside(facts.LOAD), "shaft")
        link(beside(facts.COOLING), me, "cooling")
    elif form == project_type.CONTROLLER:
        link(beside(facts.SUPPLY), me, "dc")
        link(me, beside(facts.MOTOR), "phases")
        link(beside(facts.CONTROL), me, "signal")
    elif form == project_type.PROPELLER:
        link(beside(facts.MOTOR), me, "shaft")
    else:
        for i, row in enumerate(facts.interfaces(project), 1):
            power = re.search(r"power|supply|batter|charg|mains|\d\s*v\b", row["title"], re.I)
            kind = {"mechanical": "fixing", "electrical": "dc" if power else "signal", "data": "signal", "fluid": "cooling", "thermal": "cooling"}.get(row["kind"], "fixing")
            d["nodes"].append({"id": f"i-{i}", "title": row["title"], "status": "open", "x": 0, "y": 0, "w": 0, "h": 0})
            link(me, f"i-{i}", kind)


# ── the answer to a reader ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _joined(reader: _Reader, stored: dict, whole_system: bool) -> dict:
    """A saved diagram (already without the hidden parts) in the shape the tree has now; that of the whole system with the parts that came
    since."""
    d, auto = stored, automatic(reader)
    fresh = {r["id"]: r for r in auto["groups"] + auto["nodes"]}
    frames = {g["id"] for g in auto["groups"]}
    for key, other, wrong in (("nodes", "groups", True), ("groups", "nodes", False)):
        moved = [r for r in d[key] if r.get("part") and (r["id"] in frames) is wrong and r["id"] in fresh]     # a part that got parts, or lost them
        d[key] = [r for r in d[key] if r not in moved]
        d[other] += [{**{k: v for k, v in r.items() if k not in ("closed", "open", "w", "h")}, "w": 0, "h": 0, **({"closed": True} if wrong else {})} for r in moved]
    lost = {r["id"] for r in d["nodes"]}
    for row in d["groups"] + d["nodes"]:
        if row.get("group") in lost:
            row.pop("group")
    if not whole_system:
        return d
    named = {r[k] for r in d["groups"] + d["nodes"] for k in ("part", "project") if r.get(k)}
    here = {r["id"] for r in d["groups"] + d["nodes"]}
    whole = any(r.get("part") == reader.root for r in d["groups"] + d["nodes"])
    added = set()
    for row in auto["groups"] + auto["nodes"]:
        if row.get("part") in named or row["id"] in here or row.get("part") == reader.root and not whole or not row.get("part"):
            continue
        row = {**row, "placed": False}
        if row.get("group") not in here | added:
            row.pop("group", None)
        d["groups" if row["id"] in frames else "nodes"].append(row)
        added.add(row["id"])
    here |= added
    kinds = {layer.get("kind"): layer["id"] for layer in reversed(d["layers"]) if layer.get("kind")}
    taken = {e["id"] for e in d["edges"]}
    for edge in auto["edges"]:
        if {edge["from"], edge["to"]} <= here and {edge["from"], edge["to"]} & added:
            if edge["layer"] not in kinds:
                layer = next(dict(row) for row in LAYERS if row["kind"] == edge["layer"])
                layer["id"] = _free(layer["id"], {row["id"] for row in d["layers"]})
                d["layers"].append(layer)
                kinds[edge["layer"]] = layer["id"]
            edge = {**edge, "id": _free(edge["id"], taken), "layer": kinds[edge["layer"]]}
            taken.add(edge["id"])
            d["edges"].append(edge)
    return d


def _free(name: str, taken: Iterable[str]) -> str:
    taken, n, base = set(taken), 1, name[:56]
    while name in taken:
        n += 1
        name = f"{base}-{n}"
    return name


def fill(reader: _Reader, stored: Optional[dict], whole_system: bool = True) -> dict:
    """The diagram one person sees: ``stored`` (``None``: nothing was saved yet) with names, stages, values, what each link carries and
    where its two sides do not fit."""
    if stored is None:
        d = automatic(reader)
        for row in d["groups"] + d["nodes"]:
            row["placed"] = False
    else:
        d = _joined(reader, reader.hide(stored), whole_system)
    sides: dict[str, tuple[str, dict]] = {}
    for row in d["groups"] + d["nodes"]:
        pid = row.get("part")
        if pid:
            read = reader.facts(pid)
            row.update(title=str(reader.records[pid].get("title") or pid), project=pid, kind=read["kind"], facts=read["facts"],
                       stage=str(reader.records[pid].get("status") or ""))
            sides[row["id"]] = (row["title"], read)
        elif row.get("role"):
            read = facts.role(reader.records[reader.root], row["role"])
            row.update(kind=read["kind"], facts=read["facts"])
            sides[row["id"]] = ("", read)
        elif row.get("project") and reader.in_tree(row["project"]) and row in d["groups"]:
            read = reader.facts(row["project"])
            row.update(kind=read["kind"], facts=read["facts"], stage=str(reader.records[row["project"]].get("status") or ""))
        row.setdefault("title", "")
    kinds = {layer["id"]: layer.get("kind") for layer in d["layers"]}
    for edge in d["edges"]:
        a, b, kind = sides.get(edge["from"]), sides.get(edge["to"]), kinds.get(edge["layer"])
        if a and b and kind:
            edge["carries"], edge["issues"] = facts.carries(kind, a[1], b[1]), facts.compare(kind, a[1], b[1])
    d["title"] = str(reader.records[reader.root].get("title") or reader.root)
    return d


# ── saving ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def merge(reader: _Reader, stored: Optional[dict], sent: dict) -> dict:
    """What is saved when ``sent`` comes from a person who may not see all of ``stored``: the part they did not see stays as it was."""
    for row in sent["groups"] + sent["nodes"]:
        for key in ("part", "project"):
            if row.get(key) and not (reader.in_tree(row[key]) if key == "part" else reader.may_open(row[key])):
                raise ValueError(f"{row['id']}: the project does not exist")
    if stored is None:
        return sent
    seen, out = reader.hide(stored), copy.deepcopy(sent)
    if seen == stored:
        return out
    unseen = {key: [r for r in stored[key] if r["id"] not in {s["id"] for s in seen[key]}] for key in ("groups", "nodes", "edges")}
    for keys in (("groups", "nodes"), ("edges",)):              # a new block that happens to use the id of an unseen one gets another id
        blocked = {r["id"] for k in keys for r in unseen[k]}
        used = {r["id"] for k in keys for r in out[k]} | blocked
        for key in keys:
            for row in out[key]:
                if row["id"] in blocked:
                    old, row["id"] = row["id"], _free(row["id"], used)
                    used.add(row["id"])
                    for other in out["edges"] if keys != ("edges",) else []:
                        other.update({k: row["id"] for k in ("from", "to") if other[k] == old})
                    for other in out["groups"] + out["nodes"] if key == "groups" else []:
                        if other.get("group") == old:
                            other["group"] = row["id"]
    out["layers"] += [layer for layer in stored["layers"] if layer["id"] not in {row["id"] for row in out["layers"]}]
    for key in ("groups", "nodes"):
        out[key] += copy.deepcopy(unseen[key])
    here = {r["id"] for r in out["groups"] + out["nodes"]}
    for row in out["groups"] + out["nodes"]:
        if row.get("group") not in here:
            row.pop("group", None)
    out["edges"] += [copy.deepcopy(e) for e in unseen["edges"] if {e["from"], e["to"]} <= here]
    for key in ("groups", "nodes", "edges", "layers"):        # a text that was left out for this person and was not written anew
        before, shown = {r["id"]: r for r in stored[key]}, {r["id"]: r for r in seen[key]}
        for row in out[key]:
            old, had = before.get(row["id"]), shown.get(row["id"])
            if old is None or had is None:
                continue
            for name in ("note", "label", "title"):
                if old.get(name) and not had.get(name) and not row.get(name):
                    row[name] = old[name]
            for name in ("open", "params"):
                row_values = row.get(name) or []
                missing = [v for v in old.get(name) or [] if v not in (had.get(name) or []) and v not in row_values]
                if missing:
                    row[name] = row_values + missing
    if stored.get("note") and not seen.get("note") and not out.get("note"):
        out["note"] = stored["note"]
    return out


class Outdated(Exception):
    """Somebody saved in between: ``present`` is the entry they saved."""

    def __init__(self, present: dict) -> None:
        super().__init__("outdated")
        self.present = present


def entries(project_id: str) -> dict[str, dict]:
    """The saved diagrams of a project by id: ``{name, revision, at, by, note, diagram, versions, document?, archived?}``."""
    return {k: v for k, v in (store.load_json(project_id, FILE, {}).get("schemas") or {}).items() if isinstance(v, dict)}


def first(project_id: str) -> str:
    """The diagram the tab opens with."""
    return str(store.load_json(project_id, FILE, {}).get("first") or MAIN)


def save(reader: _Reader, schema_id: str, revision: int, by: str, at: str, *, diagram: dict, name: Optional[str] = None, note: str = "", internal: Optional[bool] = None,
         **more: Any) -> dict:
    """Store ``diagram`` (checked, ``incoming``) as the next version; ``Outdated`` when ``revision`` is not the present one.  ``internal``:
    ``None`` keeps what it was."""
    saved: dict = {}

    def edit(doc: dict) -> None:
        rows = doc.setdefault("schemas", {})
        present = rows.get(schema_id) or {}
        if revision != int(present.get("revision") or 0):
            raise Outdated(present)
        if not present and len(rows) >= MAX_SCHEMAS:
            raise ValueError(f"a project holds at most {MAX_SCHEMAS} diagrams")
        merged = normalize(merge(reader, present.get("diagram"), diagram))
        head = {"revision": revision + 1, "at": at, "by": by, "note": note, **({"internal": True} if (present.get("internal") if internal is None else internal) else {})}
        saved.update({"name": present.get("name") or "" if name is None else name, **head, "diagram": merged,
                      **({"document": present["document"]} if present.get("document") else {}), **more})
        # the line first: a version that is present is always in the history, and of a number written twice the last one counts
        store.append_jsonl(reader.root, HISTORY, {"schema": schema_id, **saved})
        rows[schema_id] = {**saved, "versions": [*(present.get("versions") or []), head]}
    store.mutate_json(reader.root, FILE, edit, default={})
    return saved


def change(project_id: str, schema_id: str, *, name: Optional[str] = None, archived: Optional[bool] = None, internal: Optional[bool] = None, show_first: bool = False) -> None:
    """Name, archive, internal and the first diagram of a project: no new version.  Opening a diagram opens its present version; the ones before
    stay as they were saved."""
    def edit(doc: dict) -> None:
        row = (doc.setdefault("schemas", {})).get(schema_id)
        if row is None and (name is not None or archived is not None or internal is not None or schema_id != MAIN):
            raise KeyError(schema_id)
        if name is not None:
            row["name"] = name
        if archived is not None:
            row.pop("archived", None)
            if archived:
                row["archived"] = True
        if internal is not None:
            for head in [row, *(v for v in row.get("versions") or [] if v["revision"] == row["revision"])]:
                head.pop("internal", None)
                if internal:
                    head["internal"] = True
        if show_first:
            doc["first"] = schema_id
    store.mutate_json(project_id, FILE, edit, default={})


def version(project_id: str, schema_id: str, revision: int) -> Optional[dict]:
    """One saved version of a diagram; ``None`` for a number that was never present."""
    present = entries(project_id).get(schema_id)
    if present is None or revision >= present["revision"]:     # a line written for a save that did not come to its end is not a version
        return present if present and revision == present["revision"] else None
    found, path = None, store.path_for(project_id) / HISTORY
    if path.is_file():
        with path.open(encoding="utf-8") as lines:
            for line in lines:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("schema") == schema_id and row.get("revision") == revision and isinstance(row.get("diagram"), dict):
                    found = row
    return found


# ── a diagram as a page, an agent or a document gives it ─────────────────────────────────────────────────────────────────────────────────

_LAYER_BY_NAME = tuple((kind, re.compile(text, re.I)) for kind, text in (
    ("phases", r"phase"), ("cooling", r"cool|water|air ?flow"), ("sensor", r"sensor|temperature"), ("signal", r"\bcan\b|signal|radio|data|stop|control"),
    ("shaft", r"shaft|torque|rotation"), ("fixing", r"fixing|mounting|bolt"), ("dc", r"battery|power|\bdc\b|supply|charg|\d\s*v\b")))


def incoming(raw: Any) -> dict:
    """A checked diagram from what a page, an agent or a ``*.diagram.json`` document gives: a block stands in the smallest frame around it, a
    layer gets its kind by its name.  Texts stay as they were written; ``ValueError`` names the place of the first fault."""
    d = copy.deepcopy(_object(raw, "diagram"))
    for i, row in enumerate(_list(d.get("edges"), "edges")):
        row = _object(row, f"edges[{i}]")
        if row.get("mismatch"):                                # written by hand: an open point; the marks of the tab are calculated
            row["open"] = _list(row.get("open"), f"edges[{i}].open") + _list(row["mismatch"], f"edges[{i}].mismatch")
    d = normalize(d)
    for layer in d["layers"]:
        if not layer.get("kind"):
            layer.update(_with({}, kind=next((k for k, p in _LAYER_BY_NAME if p.search(layer["title"])), "")))
    for row in d["nodes"] + d["groups"]:
        if row.get("group") or row.get("placed") is False:
            continue
        around = [g for g in d["groups"] if g is not row and g.get("placed") is not False and g["x"] <= row["x"] and g["y"] <= row["y"] and g["x"] + g["w"] >= row["x"] + row["w"]
                  and g["y"] + g["h"] >= row["y"] + row["h"] and (g["w"], g["h"]) != (row["w"], row["h"])]
        if around:
            row["group"] = min(around, key=lambda g: g["w"] * g["h"])["id"]
    return normalize(d)
