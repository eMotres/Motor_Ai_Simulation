"""The tree of projects: a project may be a part of another project (owner 2026-12-24: a main project, its subprojects, their own
subprojects, "a tree with several levels").

Stored as ``project["parent_project"] = "<id>"`` ONLY for a project that has a parent: the key absent is a main project, so every
earlier project stays byte-identical.  The link only arranges the list: it grants nothing, a caller sees the parent only when the
caller may open it (``shown``), and members, files and specifications stay each project's own."""
from __future__ import annotations

from typing import Any, Callable, Optional

KEY = "parent_project"
MAX_LEVELS = 8                  # a main project is level 1


def of(project: Any) -> str:
    """The id of the parent, '' for a main project."""
    value = project.get(KEY) if isinstance(project, dict) else None
    return value.strip() if isinstance(value, str) else ""


def parse(value: Any) -> str:
    """A requested parent: '' (or null) = a main project; ``ValueError`` for anything but text."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("parent_project must be a project id")
    return value.strip().lower()


def check(project_id: str, parent: str, projects: list[dict]) -> None:
    """``ValueError`` when ``project_id`` cannot become a part of ``parent``: the parent is missing, it is the project itself or one of
    its own parts, or the tree would get deeper than ``MAX_LEVELS``."""
    if not parent:
        return
    up = {str(p.get("id")): of(p) for p in projects}
    if parent not in up:
        raise ValueError("The parent project does not exist")
    levels, seen, at = 1, set(), parent
    while at and at not in seen:
        if at == project_id:
            raise ValueError("A project cannot be a part of itself or of one of its own parts")
        seen.add(at)
        levels += 1
        at = up.get(at, "")
    children: dict[str, list[str]] = {}
    for pid, above in up.items():
        if above:
            children.setdefault(above, []).append(pid)

    def depth(pid: str, path: frozenset) -> int:
        return 1 + max((depth(c, path | {c}) for c in children.get(pid, []) if c not in path), default=0)

    if levels - 1 + depth(project_id, frozenset({project_id})) > MAX_LEVELS:
        raise ValueError(f"The tree of projects has at most {MAX_LEVELS} levels")


def apply(project: dict, parent: str) -> None:
    """Set the parent on a project record in place; a main project carries no key."""
    if parent:
        project[KEY] = parent
    else:
        project.pop(KEY, None)


def shown(project: dict, load: Callable[[str], Optional[dict]], may_view: Callable[[dict], bool]) -> str:
    """The parent this caller may know about: '' when there is none, it is gone, or the caller cannot open it."""
    parent = of(project)
    record = load(parent) if parent else None
    return parent if record is not None and may_view(record) else ""
