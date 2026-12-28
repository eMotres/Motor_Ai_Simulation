# SPDX-License-Identifier: Apache-2.0
# Copyright (C) MOTRES d.o.o. and contributors
"""Run the SolidCraft command line on a model file and read back what the model consists of.

The program is found by ``$SOLIDCRAFT_CLI`` (a command line, so a wrapper can stand in front of it) or ``solidcraft-cli`` on PATH.  A model is
only ever read here: no call passes ``--save``, and values given with ``params`` live in that one run.

Stdlib only, like the rest of this package.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence

#: the version the models are checked with; another one is reported by the checker, never used silently
PINNED_VERSION = "0.75.0"
DEFAULT_TIMEOUT_S = 600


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


def run(model: str, commands: Sequence[Mapping[str, Any]], params: Optional[Mapping[str, str]] = None, cli: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_S, allow_failed_steps: bool = False) -> List[dict]:
    """The answers to ``commands`` on ``model``; a failed command is an error in words, never a partial answer.  So is a failed step of the
    model's history, unless the caller asks for the answers of such a model (``allow_failed_steps``) to see which steps failed."""
    with tempfile.TemporaryDirectory(prefix="sc_") as tmp:
        script, answer = os.path.join(tmp, "script.json"), os.path.join(tmp, "answer.json")
        with open(script, "w", encoding="utf-8") as fh:
            json.dump({"commands": list(commands)}, fh)
        argv = command_line(cli) + ["run", script, "--in", os.path.abspath(model), "--results", "--quiet", "--json-out", answer]
        argv += ["--allow-errors"] if allow_failed_steps else []
        for name, expression in (params or {}).items():
            argv += ["--param", "%s=%s" % (name, expression)]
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
    return rows


def read_model(model: str, params: Optional[Mapping[str, str]] = None, cli: Optional[str] = None) -> Dict[str, Any]:
    """``{parameters, edges, components, bodies, timeline, sketches, patterns}`` of a model file."""
    graph, comps, doc = run(model, [{"command": "parameters.graph", "params": {}}, {"command": "component.list", "params": {}},
                                    {"command": "document.inspect", "params": {"measure": True}}], params, cli)
    wanted = [t["id"] for t in doc["timeline"] if "Pattern" in str(t.get("type"))]
    patterns = run(model, [{"command": "timeline.inspect", "params": {"feature": i}} for i in wanted], params, cli) if wanted else []
    return {"parameters": doc["params"], "edges": graph["edges"], "components": comps["components"], "bodies": doc["bodies"],
            "timeline": doc["timeline"], "sketches": doc["sketches"], "patterns": patterns}


REFUSED = re.compile(r"step (\d+) \(parameters\.change\): (.+)", re.S)


def probe(model: str, changes: Mapping[str, str], cli: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT_S) -> List[Dict[str, Any]]:
    """What each changed parameter does to the model, every change made alone and taken back: ``[{name, expression, failed, changed}]``.

    ``failed`` = the steps that no longer build, ``changed`` = how many bodies have another volume or box than in the unchanged model.
    A value the program does not take at all has its words in ``refused``; the other changes are then asked again without it."""
    look = {"command": "document.inspect", "params": {"measure": True}}
    commands: List[Dict[str, Any]] = [look]
    for name, expression in changes.items():
        commands += [{"command": "parameters.change", "params": {"name": name, "expression": expression}}, look, {"command": "edit.undo", "params": {}}]
    try:
        rows = run(model, commands, cli=cli, timeout=timeout, allow_failed_steps=True)
    except SolidCraftError as e:
        said = REFUSED.search(str(e))
        at = int(said.group(1)) - 2 if said else -1
        if at < 0 or at % 3 or at // 3 >= len(changes):
            raise
        name = list(changes)[at // 3]
        rest = {k: v for k, v in changes.items() if k != name}
        return [{"name": name, "expression": changes[name], "failed": [], "changed": 0, "refused": said.group(2).strip()}] + (
            probe(model, rest, cli=cli, timeout=timeout) if rest else [])
    base, out = _shape(rows[0]), []
    failed_before = {t["name"] for t in rows[0]["timeline"] if t.get("error")}
    for i, (name, expression) in enumerate(changes.items()):
        doc = rows[2 + 3 * i]
        now = _shape(doc)
        out.append({"name": name, "expression": expression,
                    "failed": [t["name"] for t in doc["timeline"] if t.get("error") and t["name"] not in failed_before],
                    "changed": sum(1 for k in set(base) | set(now) if base.get(k) != now.get(k))})
    return out


def _shape(doc: Mapping[str, Any]) -> Dict[str, tuple]:
    return {b["name"]: (round(b["volume_mm3"], 4), tuple(round(x, 4) for k in ("min", "max") for x in b["bbox"][k])) for b in doc["bodies"]}
