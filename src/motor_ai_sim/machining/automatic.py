"""Starts the worker with the owner's list of models that are checked by themselves.

``automatic.json`` in the output folder: {"models": ["prj-…", …]}. Without the file every model is checked, as before.
A model outside the list is checked only when somebody asks for it on its page. This file is not part of
``engine_hash``: changing the list must not recalculate finished parts.
"""
from __future__ import annotations

from pathlib import Path

from . import worker
from .storage import atomic_json, read_json

_all_versions = worker.version_dirs
NOTE = "Checked only on request for now. Press Recalculate."


def version_dirs(model: Path, files: Path, out: Path) -> list[tuple[str, bool]]:
    versions = _all_versions(model, files, out)
    listed = read_json(out / "automatic.json", None)
    if not isinstance(listed, dict) or not isinstance(listed.get("models"), list) or model.name in listed["models"]:
        return versions
    if versions and not versions[0][1]:
        state = out / model.name / versions[0][0] / "state.json"
        if not state.exists():  # else its page would say "waiting" for ever
            atomic_json(state, {"state": "failed", "version": int(versions[0][0][1:]), "error": NOTE})
    return [row for row in versions if row[1]]


def main() -> None:
    worker.version_dirs = version_dirs
    worker.main()


if __name__ == "__main__":
    main()
