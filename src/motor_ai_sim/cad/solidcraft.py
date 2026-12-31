# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Run the SolidCraft command line on a model file and read back what the model consists of.

The program is found by ``$SOLIDCRAFT_CLI`` (a command line, so a wrapper can stand in front of it) or ``solidcraft-cli`` on PATH.  A model is
only ever read here: no call passes ``--save``, and values given with ``params`` live in that one run.

Stdlib only, like the rest of this package.
"""
from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

#: the version the models are checked with; another one is reported by the checker, never used silently
PINNED_VERSION = "0.78.0"
#: earlier versions whose finished copies this one opens unchanged: every stored model was built with both and compared
#: (names, volumes, boxes, centres of mass, faces; 2026-12-31).  Without a line here every copy is made again after an update.
STILL_OPENED = ("0.75.0",)

def same_program(found: Any, wanted: str = PINNED_VERSION) -> bool:
    """A finished copy made by ``found`` serves where ``wanted`` is asked for."""
    return found == wanted or (wanted == PINNED_VERSION and found in STILL_OPENED)


#: what 0.78 writes into the steps of a design saved by an earlier version, only as ``true``: "this pick was stored the old way".  It says how the
#: file is read, no size and no shape: every stored model gives the same bodies with and without it.
OLD_FILE_MARKS = frozenset({"guessed_side_names", "exact_box_pick", "to_guessed_end"})


def without_old_file_marks(value: Any) -> Any:
    """The value without those marks; one that is not ``true`` stays and is compared like any other value."""
    if isinstance(value, dict):
        return {key: without_old_file_marks(item) for key, item in value.items() if not (key in OLD_FILE_MARKS and item is True)}
    return [without_old_file_marks(item) for item in value] if isinstance(value, list) else value


FILES_SCHEMA = "motres-solidcraft-files/1"
WHOLE_PACKING_REVISION = 2
DEFAULT_TIMEOUT_S = 600
JOINTS = {"command": "joint.list", "params": {}}


class SolidCraftError(RuntimeError):
    """The program is missing, stopped, or refused a command; the text says which."""


def command_line(explicit: Optional[str] = None) -> List[str]:
    line = explicit or os.environ.get("SOLIDCRAFT_CLI") or shutil.which("solidcraft-cli")
    if not line:
        raise SolidCraftError("solidcraft-cli was not found: set SOLIDCRAFT_CLI")
    return shlex.split(line)


def version(cli: Optional[str] = None) -> str:
    out = subprocess.run(command_line(cli) + ["--version"], capture_output=True, text=True, timeout=60)
    return (out.stdout or "").strip().split(" ")[-1]


def _results(document: Any) -> List[dict]:
    """The answers of the commands, in order (the program writes a list, or an object around it)."""
    rows = document.get("results") if isinstance(document, dict) else document
    if not isinstance(rows, list):
        raise SolidCraftError("solidcraft-cli gave an answer of an unknown form")
    return [r.get("result", r) if isinstance(r, dict) else r for r in rows]


def read_document(model: str) -> Dict[str, Any]:
    """Read a bounded JSON document from either stored SolidCraft form."""
    with open(model, "rb") as fh:
        raw = fh.read()
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                with z.open("document.json") as part:
                    raw = part.read(MAX_DOCUMENT + 1)
        except (KeyError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error) as e:
            raise SolidCraftError("the model file cannot be read: %s" % e) from None
        if len(raw) > MAX_DOCUMENT:
            raise SolidCraftError("the document in the model file is too large")
    if raw.lstrip()[:1] != b"{":
        return {}
    try:
        document = json.loads(raw)
        return document if isinstance(document, dict) else {}
    except ValueError as e:
        raise SolidCraftError("the model file cannot be read: %s" % e) from None


def _table(model: str) -> Dict[str, Any]:
    """The configuration table of a stored design."""
    return read_document(model).get("configs") or {}


def sizes(model: str, params: Optional[Mapping[str, str]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """How a model is opened at other sizes: ``(commands to run first, further arguments)``.

    A model can hold a table of its own: a row sets the length AND what belongs to it (the screws of that length).  When a row has exactly
    the asked values it is switched on; a value the table does not hold, or no row has, is given to the program as a plain parameter."""
    params = dict(params or {})
    text = lambda v: "".join(str(v).split())
    first: List[Dict[str, Any]] = []
    if params and os.path.isfile(model):                        # a missing model: the program says so itself
        table = _table(model)
        at = {c["param"]: i for i, c in enumerate(table.get("columns") or ()) if "param" in c and c["param"] in params}
        row = next((r for r in table.get("rows") or () if at and all(text(r["cells"][i]) == text(params[n]) for n, i in at.items())), None)
        if row:
            first = [{"command": "config.activate", "params": {"row": row["name"], "refuse_failures": True, "reply": "short"}}]
            params = {n: v for n, v in params.items() if n not in at}
    return first, [x for name, expression in params.items() for x in ("--param", "%s=%s" % (name, expression))]


def run(model: str, commands: Sequence[Mapping[str, Any]], params: Optional[Mapping[str, str]] = None, cli: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_S, allow_failed_steps: bool = False) -> List[dict]:
    """The answers to ``commands`` on ``model``; a failed command is an error in words, never a partial answer.  So is a failed step of the
    model's history, unless the caller asks for the answers of such a model (``allow_failed_steps``) to see which steps failed."""
    first, more = sizes(model, params)
    commands = first + list(commands)
    with tempfile.TemporaryDirectory(prefix="sc_") as tmp:
        script, answer = os.path.join(tmp, "script.json"), os.path.join(tmp, "answer.json")
        with open(script, "w", encoding="utf-8") as fh:
            json.dump({"commands": list(commands)}, fh)
        argv = command_line(cli) + ["run", script, "--in", os.path.abspath(model), "--results", "--quiet", "--json-out", answer]
        argv += ["--allow-errors"] if allow_failed_steps else []
        argv += more
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise SolidCraftError("solidcraft-cli did not finish in %g s" % timeout) from None
        except OSError as e:
            raise SolidCraftError("solidcraft-cli could not be started: %s" % e) from None
        if done.returncode or not os.path.isfile(answer):
            raise SolidCraftError("solidcraft-cli stopped with code %s: %s" % (done.returncode, (done.stderr or "").strip()[-600:]))
        with open(answer, encoding="utf-8") as fh:
            rows = _results(json.load(fh))
    if len(rows) != len(commands):
        raise SolidCraftError("solidcraft-cli answered %d of %d commands" % (len(rows), len(commands)))
    return rows[len(first):]


def read_model(model: str, params: Optional[Mapping[str, str]] = None, cli: Optional[str] = None) -> Dict[str, Any]:
    """``{parameters, edges, components, bodies, timeline, sketches, patterns, joints}`` of a model file."""
    graph, comps, doc, joints = run(model, [{"command": "parameters.graph", "params": {}}, {"command": "component.list", "params": {}},
                                    {"command": "document.inspect", "params": {"measure": True}},
                                    JOINTS], params, cli)
    wanted = [t["id"] for t in doc["timeline"] if "Pattern" in str(t.get("type"))]
    patterns = run(model, [{"command": "timeline.inspect", "params": {"feature": i}} for i in wanted], params, cli) if wanted else []
    return {"parameters": doc["params"], "edges": graph["edges"], "components": comps["components"], "bodies": doc["bodies"],
            "timeline": doc["timeline"], "sketches": doc["sketches"], "patterns": patterns, "joints": _broken_joints(joints)}


#: largest document read out of a packed model file, bytes
MAX_DOCUMENT = 64 * 1024 * 1024
REFUSED = re.compile(r"step (\d+) \(parameters\.change\): (.+)", re.S)


def probe(model: str, changes: Mapping[str, str], cli: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT_S,
          *, params: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """What each changed parameter does to the model, every change made alone and taken back: ``[{name, expression, failed, changed, added, still}]``.

    ``failed`` = the steps that no longer build, ``changed`` = how many bodies have another volume or box than in the unchanged model,
    ``added`` = how many bodies more there are, ``still`` = the bodies that neither moved nor changed.  A joint that lost its place counts as failed.
    ``params`` selects the baseline configuration before the change/undo batch.
    A value the program does not take at all has its words in ``refused``; the other changes are then asked again without it."""
    look = {"command": "document.inspect", "params": {"measure": True}}
    commands: List[Dict[str, Any]] = [look, JOINTS]
    for name, expression in changes.items():
        commands += [{"command": "parameters.change", "params": {"name": name, "expression": expression}}, look, JOINTS, {"command": "edit.undo", "params": {}}]
    try:
        rows = run(model, commands, params=params, cli=cli, timeout=timeout, allow_failed_steps=True)
    except SolidCraftError as e:
        said = REFUSED.search(str(e))
        at = int(said.group(1)) - 3 - len(sizes(model, params)[0]) if said else -1
        if at < 0 or at % 4 or at // 4 >= len(changes):
            raise
        name = list(changes)[at // 4]
        rest = {k: v for k, v in changes.items() if k != name}
        return [{"name": name, "expression": changes[name], "failed": [], "changed": 0, "added": 0, "still": [], "refused": said.group(2).strip()}] + (
            probe(model, rest, cli=cli, timeout=timeout, params=params) if rest else [])
    base, out = _shape(rows[0]), []
    failed_before = {t["name"] for t in rows[0]["timeline"] if t.get("error")} | set(_broken_joints(rows[1]))
    for i, (name, expression) in enumerate(changes.items()):
        doc, joints = rows[3 + 4 * i], _broken_joints(rows[4 + 4 * i])
        now = _shape(doc)
        out.append({"name": name, "expression": expression,
                    "failed": [n for n in [t["name"] for t in doc["timeline"] if t.get("error")] + list(joints) if n not in failed_before],
                    "changed": sum(1 for k in set(base) | set(now) if base.get(k) != now.get(k)),
                    "added": len(now) - len(base), "still": sorted(k for k in base if base[k] == now.get(k))})
    return out


def _broken_joints(answer: Mapping[str, Any]) -> Dict[str, str]:
    """``{joint: why}`` of the joints that do not hold their parts."""
    rows = list(answer.get("errors") or ()) + list(answer.get("conflicts") or ())
    return {str(r.get("name") or r.get("joint")): str(r.get("why") or "the joints contradict each other") for r in
            (r if isinstance(r, dict) else {"name": str(r)} for r in rows)}


def _shape(doc: Mapping[str, Any]) -> Dict[str, tuple]:
    # a surface without a volume (the solder mask of a board) has only its box
    return {b["name"]: (round(b.get("volume_mm3") or 0.0, 4), tuple(round(x, 4) for k in ("min", "max") for x in b["bbox"][k])) for b in doc["bodies"]}
