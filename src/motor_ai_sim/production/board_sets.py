"""The file set of ONE revision of a circuit board (owner 2026-12-25: the files go into the application first, the order is made from it).

A board is ordered with several files that belong together: Gerber, drill, bill of materials (BOM), component placement (CPL), 3-D model, schematic, notes.
Their names alone do not say what belongs together: a new Gerber is often ordered with the placement file of an earlier letter, because nothing on it moved.  So a
person (or an agent) RECORDS the set: the revision, every file with its role and its sha256, and for a file that carries another revision the mark "not changed".

* A recorded set never changes; another file means another set.  The newest set of a part is its current one.  Older sets stay, for the orders made with them.
* VARIANTS: one board can be assembled in several ways (with / without a sensor).  A file names the variants it belongs to; without any it belongs to all of
  them.  An order takes one variant, chosen by the person.
* An order of a board needs a Gerber file.  Everything else that looks wrong (:func:`check`) is a WARNING the person confirms, and the order keeps what was confirmed.
* The order line carries the mark ``board`` (:func:`for_line`).  A line without it was made before the sets existed and stays as it was."""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any, Optional

from motor_ai_sim.production import board_params, board_tables, categories, models, order as O, store

SETS_FILE = "board_sets.json"
#: what a file of a board is, in the order of the package
ROLES = ("gerber", "drill", "bom", "cpl", "3d", "schematic", "notes")
MAX_FILES, MAX_VARIANTS, MAX_TEXT = 60, 12, 40

_TABLE, _PAPER = (".csv", ".xlsx", ".xls", ".txt"), (".pdf", ".txt", ".md", ".csv", ".xlsx", ".png")
_DRILL_NAME = re.compile(r"\.(drl|xln|exc|ncd)$|(?<![a-z])drill|(?<![a-z])n?pth(?![a-z])", re.I)
#: role -> (the words in the name, the extensions); the first line that fits is proposed
_ROLE_RULES: tuple[tuple[str, "re.Pattern[str]", tuple[str, ...]], ...] = tuple((r, re.compile(p, re.I), e) for r, p, e in (
    ("notes", r"not[\s_-]?fitted|(?<![a-z])dnp(?![a-z])|sha256|readme|(?<![a-z])fab(rication)?(?![a-z])|(?<![a-z])notes?(?![a-z])|assembly", _PAPER),
    ("drill", _DRILL_NAME.pattern, (".drl", ".xln", ".exc", ".ncd", ".zip", ".txt")),
    ("gerber", r"gerber|(?<![a-z])gbr(?![a-z])", (".zip", ".gbr")),
    ("gerber", r"", (".gbr", ".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gbo", ".gtp", ".gbp", ".gko", ".gm1")),
    ("cpl", r"(?<![a-z])(cpl|pnp|pos|centroid|placement)(?![a-z])|pick[\s_-]?(and|n)?[\s_-]?place", _TABLE),
    ("bom", r"(?<![a-z])bom(?![a-z])|bill[\s_-]of[\s_-]materials", _TABLE),
    ("3d", r"", (".step", ".stp")),
    ("schematic", r"schematic|(?<![a-z])sch(?![a-z])", (".pdf",)),
))
_REVISION = re.compile(r"(?<![a-z])rev(?:ision)?[\s_.-]?([0-9]+[a-z0-9]*|[a-z][0-9]*)(?![a-z0-9])|(?<![a-z0-9])v([0-9]+(?:\.[0-9]+)*)(?![a-z0-9])", re.I)


def role_of(name: Any) -> Optional[str]:
    """The role a file name suggests; None when it says nothing.  A proposal: the person sets the role."""
    nm = str(name or "")
    ext = Path(nm.lower()).suffix
    return next((role for role, words, exts in _ROLE_RULES if ext in exts and words.search(nm)), None)


def revision_in(name: Any) -> Optional[str]:
    """The revision a file name carries (``..._rev1c4.zip`` -> ``1c4``); None when it carries none."""
    hits = [a or b for a, b in _REVISION.findall(str(name or ""))]
    return hits[-1].lower() if hits else None


def _plain_revision(text: Any) -> str:
    """``rev 1C4`` / ``v1c4`` / ``1c4`` -> ``1c4``; the page does the same (``boardSets.ts plainRevision``)."""
    return re.sub(r"^(rev(ision)?[\s_.-]*|v(?=\d))", "", str(text or "").strip().lower())


# ── the stored sets ──────────────────────────────────────────────────────────

def sets_of(die: str, config: str, part_id: str) -> list[dict]:
    """The sets of a part, oldest first; the last one is current."""
    return [s for s in (store.load_file(die, config, SETS_FILE) or {}).get("sets") or [] if isinstance(s, dict) and s.get("part_id") == part_id]


def current(die: str, config: str, part_id: str) -> Optional[dict]:
    return next(reversed(sets_of(die, config, part_id)), None)


def variants_of(found: dict) -> list[str]:
    out: list[str] = []
    for f in found.get("files") or []:
        out += [v for v in f.get("variants") or [] if v not in out]
    return out


def files_of(found: dict, variant: str) -> list[dict]:
    return [f for f in found.get("files") or [] if not f.get("variants") or variant in f["variants"]]


def _load(die: str, config: str) -> tuple[list[dict], list[dict]]:
    parts = [p for p in (store.load_file(die, config, "parts.json") or {}).get("parts", []) if isinstance(p, dict)]
    docs = [d for d in (store.load_file(die, config, "documents.json") or {}).get("documents", []) if isinstance(d, dict)]
    return parts, docs


def _current_files(die: str, config: str) -> dict[str, dict]:
    """``{file_id: {"name", "part_ids", "at"}}`` of every file that may go into a set: a current file of this production that goes to a manufacturer - not replaced or
    archived, not internal, no order paper - and is on disk."""
    parts, docs = _load(die, config)
    closed = models.stale_file_ids(docs) | {str(d.get("file_id")) for d in docs if d.get("internal") or d.get("order_id") or d.get("kind") or models.is_certification(d)}
    out: dict[str, dict] = {}

    def add(file_id: Any, name: Any, part_id: Any, at: Any = "") -> None:
        fid = str(file_id or "")
        if not fid or fid in closed or not name or models.is_superseded({"name": name}):
            return
        row = out.setdefault(fid, {"name": str(name), "part_ids": [], "at": str(at or "")})
        if part_id and str(part_id) not in row["part_ids"]:
            row["part_ids"].append(str(part_id))
    for d in docs:
        if not d.get("step_id"):
            add(d.get("file_id"), d.get("name") or d.get("filename"), d.get("part_id"), d.get("uploaded_at"))
    for p in parts:
        for f in [*(p.get("drawing_files") or []), p.get("optional_step")]:
            if isinstance(f, dict):
                add(f.get("file_id"), f.get("name") or (out.get(str(f.get("file_id"))) or {}).get("name"), p.get("id"))
    return {fid: row for fid, row in out.items() if store.read_uploaded_file(die, config, fid) is not None}


def candidates(die: str, config: str, part_id: str) -> list[dict]:
    """The files a person chooses from: every current file of the part, and those of OTHER parts that look like production data of a board (the assembly files often
    hang on another line of the BOM)."""
    out = []
    for fid, row in _current_files(die, config).items():
        role, own = role_of(row["name"]), part_id in row["part_ids"]
        if own or role in ("gerber", "drill", "bom", "cpl", "schematic"):
            out.append({"file_id": fid, "name": row["name"], "role": role, "revision": revision_in(row["name"]), "own": own, "uploaded_at": row["at"]})
    return sorted(out, key=lambda c: (not c["own"], ROLES.index(c["role"]) if c["role"] else len(ROLES), c["name"].casefold()))


def _has_drill(path: Path, name: str) -> bool:
    """Is there a drill file: the file itself, or inside a ZIP."""
    if _DRILL_NAME.search(name) and Path(name).suffix.lower() != ".zip":
        return True
    try:
        with zipfile.ZipFile(path) as zf:
            return any(_DRILL_NAME.search(n) for n in zf.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return False


def _text(value: Any, what: str, required: bool = False) -> str:
    out = " ".join(str(value or "").split())
    if (required and not out) or len(out) > MAX_TEXT:
        raise O.OrderError("bad_form", "%s: 1 to %d characters." % (what, MAX_TEXT))
    return out


def build(die: str, config: str, part_id: str, who: str, body: Any) -> dict:
    """The set of ``{"revision", "assembly": bool, "params"?: {...}, "files": [{"file_id", "role", "variants"?: [name], "unchanged"?: bool}]}`` (``params``:
    :mod:`board_params`), not stored yet.  Only current files of this production; the sha256 is taken here."""
    body = body if isinstance(body, dict) else {}
    parts, _docs = _load(die, config)
    part = next((p for p in parts if p.get("id") == part_id), None)
    if part is None:
        raise O.OrderError("unknown_part", "Part not found.", status=404)
    if str(part.get("kind") or "") == "assembly":
        raise O.OrderError("assembly_part", "An assembly is not ordered as a part; record the set on the board that is ordered.")
    revision = _text(body.get("revision"), "The revision", True)
    params = board_params.clean(body.get("params"), body.get("assembly") is True)
    asked = body.get("files")
    if not isinstance(asked, list) or not asked or len(asked) > MAX_FILES or not all(isinstance(f, dict) for f in asked):
        raise O.OrderError("no_files", "Choose 1 to %d files." % MAX_FILES)
    usable = _current_files(die, config)
    files: list[dict] = []
    for f in asked:
        fid = str(f.get("file_id") or "")
        if fid not in usable:
            raise O.OrderError("not_current", "A chosen file is not a current file of this production (archived, replaced, internal or gone).", status=409)
        if any(x["file_id"] == fid for x in files):
            raise O.OrderError("repeated_file", "A file is chosen twice: %s." % usable[fid]["name"])
        if f.get("role") not in ROLES:
            raise O.OrderError("bad_role", "Choose what this file is: %s." % usable[fid]["name"])
        named = f.get("variants") or []
        if not isinstance(named, list) or len(named) > MAX_VARIANTS:
            raise O.OrderError("bad_form", "variants: a list of names expected.")
        variants = list(dict.fromkeys(_text(v, "The name of a variant", True) for v in named))
        path = store.read_uploaded_file(die, config, fid)
        refs = board_tables.designators(path, usable[fid]["name"]) if f["role"] in ("bom", "cpl") else None
        files.append({"file_id": fid, "name": usable[fid]["name"], "role": f["role"], "sha256": O._sha(path), "variants": variants, "unchanged": f.get("unchanged") is True,
                      **({"drill": True} if f["role"] in ("gerber", "drill") and _has_drill(path, usable[fid]["name"]) else {}),
                      **({"refs": refs} if refs else {})})
    files.sort(key=lambda f: (ROLES.index(f["role"]), f["name"].casefold()))
    new = {"id": models._new_id("bset"), "part_id": part_id, "revision": revision, "assembly": body.get("assembly") is True, **({"params": params} if params else {}), "files": files, "created_at": models._now(), "created_by": who}
    if len(variants_of(new)) > MAX_VARIANTS:
        raise O.OrderError("bad_form", "At most %d variants." % MAX_VARIANTS)
    return new


def _content(s: dict) -> dict:
    """What makes two sets the same; ``refs`` are read from the file, whose sha256 is compared."""
    return {"files": [{k: v for k, v in f.items() if k != "refs"} for f in s.get("files") or []], **{k: s.get(k) for k in ("revision", "assembly", "params")}}


def same(a: dict, b: dict) -> bool:
    return _content(a) == _content(b)


def digest(s: dict) -> str:
    return hashlib.sha256(json.dumps(_content(s), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def record(die: str, config: str, part_id: str, who: str, body: Any, card: Optional[dict] = None, via: str = "") -> dict:
    """Record a set (:func:`build`).  The same set sent twice (a double click) is one set.  ``card`` = the confirmed card of the assistant ``{"id", "digest", "was"}``
    (``was``: the id of the set that was current then, "" = none): only what it showed is written; ``via`` then says so in the audit."""
    new, kept = build(die, config, part_id, who, body), {}
    if card and digest(new) != card["digest"]:
        raise O.OrderError("board_changed", "The files changed since the assistant showed this set. Nothing was recorded; ask for it again.", status=409)

    def put(d):
        rows = d.setdefault("sets", [])
        last = next((s for s in reversed(rows) if isinstance(s, dict) and s.get("part_id") == part_id), None)
        if last is not None and same(last, new):
            kept["set"] = last
            return
        if card and (last or {}).get("id", "") != card["was"]:
            kept["later"] = True
            return
        rows.append({**new, "card": card["id"]} if card else new)
        kept["set"], kept["new"] = new, True
    store.mutate_file(die, config, SETS_FILE, put)
    if kept.get("later"):
        raise O.OrderError("board_changed", "Another file set was recorded since the assistant showed this one. Nothing was recorded; ask for it again.", status=409)
    if kept.get("new"):
        store.append_audit(die, config, models.audit_entry(who, "create", "board_set", new["id"], {
            "part_id": part_id, "revision": new["revision"], "assembly": new["assembly"], **({"params": new["params"]} if new.get("params") else {}),
            "files": [{k: f[k] for k in ("file_id", "name", "role", "sha256", "variants", "unchanged")} for f in new["files"]], **({"via": via} if via else {})}))
    return kept["set"]


# ── what looks wrong ─────────────────────────────────────────────────────────

def _designators(files: list[dict]) -> Optional[tuple[set, set]]:
    """The designators of the ONE BOM and the ONE placement file; None when there is not exactly one of each, or one of them could not be read."""
    tables = [[f for f in files if f["role"] == role] for role in ("bom", "cpl")]
    if any(len(t) != 1 or not t[0].get("refs") for t in tables):
        return None
    return set(tables[0][0]["refs"]), set(tables[1][0]["refs"])


def check(found: dict, variant: str, stale: set) -> list[dict]:
    """The warnings of one variant of a set, ``{"key", "code", "file"?, "refs"?}``; ``key`` is what a person confirms.  ``stale``: the files replaced or archived by now."""
    files = files_of(found, variant)
    count = {r: sum(1 for f in files if f["role"] == r) for r in ROLES}
    out = [{"key": c, "code": c} for c, wrong in (
        ("no_drill", not any(f.get("drill") for f in files)),
        ("no_bom", bool(found.get("assembly")) and not count["bom"]), ("no_cpl", bool(found.get("assembly")) and not count["cpl"]),
        ("several_bom", count["bom"] > 1), ("several_cpl", count["cpl"] > 1)) if wrong]
    refs = _designators(files) if found.get("assembly") else None
    if refs:
        out += [{"key": code, "code": code, "refs": board_tables.listed(odd)} for code, odd in (("not_placed", refs[0] - refs[1]), ("not_in_bom", refs[1] - refs[0])) if odd]
    want = _plain_revision(found.get("revision"))
    for f in files:
        carried = revision_in(f["name"])
        if f["file_id"] in stale:
            out.append({"key": "replaced:" + f["file_id"], "code": "replaced", "file": f["name"]})
        if carried and carried != want and not f.get("unchanged"):
            out.append({"key": "other_revision:" + f["file_id"], "code": "other_revision", "file": f["name"]})
    return out


def has_gerber(found: dict, variant: str) -> bool:
    return any(f["role"] == "gerber" for f in files_of(found, variant))


def view(found: dict, stale: set) -> dict:
    """A set as a page shows it, every variant with its warnings (one variant without a name when the set has none)."""
    def compared(v: str) -> dict:                                         # the two tables were read and name the same parts
        refs = _designators(files_of(found, v)) if found.get("assembly") else None
        return {"placed": len(refs[1])} if refs and refs[0] == refs[1] else {}
    return {**{k: found.get(k) for k in ("id", "part_id", "revision", "assembly", "created_at", "created_by")}, **({"params": found["params"]} if found.get("params") else {}),
            "files": [{**{k: f.get(k) for k in ("file_id", "name", "role", "sha256", "variants", "unchanged")}, "stale": f["file_id"] in stale} for f in found.get("files") or []],
            "variants": [{"name": v, "gerber": has_gerber(found, v), "warnings": check(found, v, stale), **compared(v)} for v in variants_of(found) or [""]]}


# ── the line of an order ─────────────────────────────────────────────────────

def _question(part_id: str, name: Any, reason: str, found: Optional[dict], stale: set) -> dict:
    """What a person has to answer before this board is ordered: ``choose`` a variant, ``confirm`` warnings, ``no_set`` (named like a board, no set), ``newer`` (a
    later set was recorded than the one in the order)."""
    return {"part_id": part_id, "name": O._bilingual(name), "reason": reason, "set": view(found, stale) if found else None}


def _mark(found: Optional[dict], variant: str, confirmed: list) -> dict:
    return {"set_id": found["id"] if found else "", "revision": found["revision"] if found else "", "variant": variant, "assembly": bool(found and found.get("assembly")),
            "confirmed": sorted(confirmed), **({"params": found["params"]} if found and found.get("params") else {})}


def _line_files(found: dict, variant: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"pdf": [], "step": [], "dxf": []}
    for f in files_of(found, variant):
        out.setdefault(f["role"], []).append({k: f[k] for k in ("file_id", "name", "sha256")})
    return out


def for_line(die: str, config: str, part: dict, info: dict, docs: list, choice: Any = None, was: Optional[dict] = None) -> tuple[Optional[dict], Optional[dict], Optional[dict]]:
    """``(mark, files, question)`` of one part of an order.  All None: no board, an ordinary line.  ``choice``: the person's answer ``{"set_id", "variant", "confirmed":
    [keys]}``; ``was``: the mark of the line as it stands in the draft - it keeps ITS set, what is wrong by now is said by :func:`open_question`.
    ``files`` None: the ordinary files of the part.  ``OrderError`` when the board cannot be ordered at all."""
    pid, choice = str(part.get("id")), choice if isinstance(choice, dict) else None
    if choice is None and was is not None:
        kept = next((s for s in sets_of(die, config, pid) if s["id"] == was.get("set_id")), None)
        return dict(was), _line_files(kept, was.get("variant") or "") if kept else None, None
    name, found, stale = O._bilingual(part.get("name")), current(die, config, pid), models.stale_file_ids(docs)
    choice = choice or {}
    confirmed = {str(k) for k in choice.get("confirmed") or []} if isinstance(choice.get("confirmed") or [], list) else set()
    if found is None:
        if info["effective"] != categories.BOARD:
            return None, None, None
        if info["category"] == categories.BOARD:
            raise O.OrderError("board_no_set", "%s: a circuit board is ordered from its recorded file set. Record the set of this revision first." % (name["en"] or name["zh"] or pid))
        if "no_set" in confirmed:                                         # only its NAME says board: the person says it is ordered with the ordinary files
            return _mark(None, "", ["no_set"]), None, None
        return None, None, _question(pid, part.get("name"), "no_set", None, stale)
    variants, variant = variants_of(found), str(choice.get("variant") or "")
    if not any(has_gerber(found, v) for v in variants or [""]):
        raise O.OrderError("board_no_gerber", "%s: the file set of revision %s has no Gerber file; a board is not ordered without it." % (name["en"] or name["zh"] or pid, found["revision"]))
    if (variants and variant not in variants) or (choice.get("set_id") or found["id"]) != found["id"]:
        return None, None, _question(pid, part.get("name"), "choose", found, stale)
    variant = variant if variants else ""
    if not has_gerber(found, variant):
        raise O.OrderError("board_no_gerber", "%s: the variant %s of revision %s has no Gerber file; a board is not ordered without it." % (name["en"] or name["zh"] or pid, variant, found["revision"]))
    wrong = {w["key"] for w in check(found, variant, stale)}
    if wrong - (confirmed if choice.get("set_id") else set()):            # what is confirmed is confirmed for ONE set
        return None, None, _question(pid, part.get("name"), "confirm", found, stale)
    return _mark(found, variant, list(wrong)), _line_files(found, variant), None


def open_question(die: str, config: str, line: dict, docs: list) -> Optional[dict]:
    """What stands between a line of a draft and placing it: a set recorded after the draft was made, or a warning nobody confirmed (a file replaced since)."""
    pid, mark, found = str(line.get("part_id")), line.get("board"), current(die, config, str(line.get("part_id")))
    if found is None:
        return None
    stale = models.stale_file_ids(docs)
    if not mark or mark.get("set_id") != found["id"]:
        return _question(pid, line.get("name"), "newer", found, stale)
    if {w["key"] for w in check(found, mark.get("variant") or "", stale)} - set(mark.get("confirmed") or []):
        return _question(pid, line.get("name"), "confirm", found, stale)
    return None


def open_questions(die: str, config: str, order: dict) -> list[dict]:
    """The questions of a DRAFT; an order that was placed has none."""
    if order.get("status") != "draft" or not (store.load_file(die, config, SETS_FILE) or {}).get("sets"):
        return []
    _parts, docs = _load(die, config)
    return [q for q in (open_question(die, config, ln, docs) for ln in order.get("lines") or []) if q]


def refusal(questions: list[dict]) -> O.OrderError:
    names = ", ".join(q["name"]["en"] or q["name"]["zh"] or q["part_id"] for q in questions)
    return O.OrderError("board_confirm", "Circuit boards need an answer before the order goes on (variant or warnings): %s." % names, status=409, extra={"boards": questions})


def asks(die: str, config: str, part: dict, docs: list) -> tuple[Optional[dict], str]:
    """``(question, why not)``: what a person has to answer before this part goes into an order, or the code why it cannot be ordered at all; ``(None, "")``: nothing."""
    try:
        return for_line(die, config, part, categories.describe(part), docs)[2], ""
    except O.OrderError as exc:
        return None, exc.code


def needs_person(die: str, config: str, part: dict, docs: list) -> bool:
    """Can this part not go into an order without an answer of the person."""
    return asks(die, config, part, docs) != (None, "")


def sheet_text(line: dict) -> str:
    """What the order sheet says about a board line; "" for any other line."""
    mark = line.get("board") or {}
    if not mark.get("set_id"):
        return ""
    out = ["Board revision 电路板版本: %s" % mark["revision"]]
    if mark.get("variant"):
        out.append("Variant 型号: %s" % mark["variant"])
    out.append("With assembly 含贴装" if mark.get("assembly") else "Bare board 仅裸板")
    out += [s for s in [board_params.sheet_line(mark.get("params"))] if s]
    return "\n".join([*out, *("%s: %s" % (role, "; ".join(f["name"] for f in line["files"][role])) for role in ROLES if (line.get("files") or {}).get(role))])
