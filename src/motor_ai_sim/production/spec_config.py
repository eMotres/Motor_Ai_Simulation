"""The configuration a production's specification is read from (``spec_config``; design accepted 2026-12-10).

A production record is keyed ``<die>/<config>``: that URL, the project link and every access check stay on the AS-BUILT configuration.
``spec_config`` (in ``production.json``) names ANOTHER configuration of the SAME die whose data the generated specification shows - the
Motor spec tab and its Excel file, the stored motor view, and the headers of the checklist and the BOM.  Empty (absent, null) = the
URL's configuration: nothing changes for a production that never set it, byte for byte.

* set only by a global admin (``PUT /api/production/{die}/{config}/spec_config``), never to a configuration of another die, a missing
  one or an archived one; every change writes a history row (who, when, reason, old, new) in the SAME write as the value;
* FAIL CLOSED: a production record that cannot be read is never written and never read as "no spec configuration" (503); a stored
  spec configuration that has since gone missing or been archived is refused (404 / 409), never silently replaced by the URL's;
* :func:`spec_motor` is THE one resolver; every reader that shows catalog data of the production's motor calls it, and every generated
  file / table header names the shown configuration when it is not the as-built one (:func:`label`).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException

from motor_ai_sim import json_store
from motor_ai_sim.production import models, store

FIELD = "spec_config"
HISTORY_FIELD = "spec_config_history"
REASON_MAX = 200
HISTORY_MAX = 200


def _unreadable() -> HTTPException:
    return HTTPException(status_code=503, detail="The production record cannot be read; its specification configuration is unknown.")


def stored_value(production: Any) -> Optional[str]:
    """The stored ``spec_config``: a name, or None for "the URL's configuration".  A record that is not a readable production (the tolerant
    reader's empty default) or a value of the wrong type fails closed (503)."""
    if not isinstance(production, dict) or not production:
        raise _unreadable()
    value = production.get(FIELD)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise _unreadable()
    return value


def _check_config(die: str, name: str) -> str:
    """``name`` as a configuration of ``die`` that exists and is not archived; raises 422 / 404 / 409 otherwise."""
    from motor_ai_sim import config_archive
    from motor_ai_sim.routes import family
    try:
        name = family._check_name(name, "configuration")
        path = family._cfg_file(family._check_name(die, "die"), name)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="Configuration '%s' of die '%s' was not found." % (name, die))
        raise
    if name == "die" or not path.is_file():
        raise HTTPException(status_code=404, detail="Configuration '%s' of die '%s' was not found." % (name, die))
    if config_archive.is_archived(die, name):                # archived, or the archive store is damaged: fail closed
        raise HTTPException(status_code=409, detail="Configuration '%s' of die '%s' is archived; restore it in the catalog first." % (name, die))
    return name


def spec_motor(production: Any, die: str, config: str) -> Tuple[str, str]:
    """``(die, configuration)`` whose catalog data the production's specification shows.  Default: the URL's own ``(die, config)``, with no
    catalog lookup at all.  A set spec configuration is re-checked on every read (same die, exists, not archived)."""
    value = stored_value(production)
    if value is None or value == config:
        return die, config
    return die, _check_config(die, value)


def label(die: str, as_built: str, shown: str) -> Optional[Dict[str, str]]:
    """The header line naming the shown configuration, English and Chinese; None when it IS the as-built one (nothing is added)."""
    if shown == as_built:
        return None
    return {"en": "Spec: %s (current); as built: %s" % (shown, as_built),
            "zh": "规格：%s（当前）；实际制造：%s" % (shown, as_built)}


def spec_block(die: str, as_built: str, shown: str) -> Optional[Dict[str, Any]]:
    """What a response or a file carries when the shown configuration is not the as-built one; None otherwise (the default adds no key)."""
    text = label(die, as_built, shown)
    if text is None:
        return None
    return {"die": die, "config": shown, "as_built": as_built, "label": text}


def block_for(production: Any, die: str, config: str) -> Optional[Dict[str, Any]]:
    """The header block of a file whose DATA does not depend on the spec configuration (the BOM, the checklist): it only NAMES it.  A
    spec configuration that cannot be resolved right now leaves the block out (the file is still the as-built one's); the spec tab, its
    Excel and the motor view, which read the configuration's data, fail closed instead."""
    try:
        sdie, scfg = spec_motor(production, die, config)
    except HTTPException:
        return None
    return spec_block(sdie, config, scfg)


def history(production: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [h for h in (production.get(HISTORY_FIELD) or []) if isinstance(h, dict)]


def public(production: Any) -> Any:
    """The record as the header / list responses send it: the history stays out (it is read through the spec_config route)."""
    if isinstance(production, dict) and HISTORY_FIELD in production:
        return {k: v for k, v in production.items() if k != HISTORY_FIELD}
    return production


def _strict_read(path) -> Dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        doc = json.loads(raw)
    except (OSError, UnicodeDecodeError, ValueError):
        raise _unreadable()
    if not isinstance(doc, dict) or not doc.get("die"):
        raise _unreadable()
    return doc


def set_spec_config(die: str, config: str, new: Optional[str], *, by: str, reason: str) -> Dict[str, Any]:
    """Store ``new`` (a configuration name of the same die, or None to clear) with its history row, in ONE write of ``production.json``.

    The record is read STRICTLY under the store's lock (an unreadable record is never overwritten - the tolerant reader would turn it into
    an empty document); the check of ``new`` and the write happen under the configuration archive's lifecycle lock, so an archive can not
    interleave.  Returns ``{spec_config, old, row}``."""
    from motor_ai_sim import config_archive
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise HTTPException(status_code=422, detail="A reason is required.")
    if new is not None and not isinstance(new, str):
        raise HTTPException(status_code=422, detail="config is a configuration name or null.")
    new = (new or "").strip() or None
    path = store.path_for(die, config) / "production.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Production not found.")
    with config_archive.lifecycle_lock():
        if new is not None and new != config:
            new = _check_config(die, new)
        with json_store.lock_for(path):
            doc = _strict_read(path)
            old = stored_value(doc)
            stored = None if new == config else new          # the URL's own configuration is the default: stored as empty
            row = {"by": str(by or ""), "at": models._now(), "reason": reason, "old": old, "new": stored}
            if stored is None:
                doc.pop(FIELD, None)
            else:
                doc[FIELD] = stored
            rows = history(doc) + [row]
            doc[HISTORY_FIELD] = rows[-HISTORY_MAX:]
            doc["updated_at"] = row["at"]
            json_store.atomic_write_json(path, doc, indent=2)
    return {"spec_config": stored, "old": old, "row": row}


# ── a configuration RENAME / MOVE and a die RENAME: the spec configuration follows (coordinator 2026-12-10) ─────────────

def _follow_row(old: Optional[str], new: Optional[str], what: str) -> Dict[str, Any]:
    return {"by": "system", "at": models._now(), "reason": ("configuration renamed/moved: %s" % what)[:REASON_MAX], "old": old, "new": new}


def _append(doc: Dict[str, Any], row: Dict[str, Any]) -> None:
    doc[HISTORY_FIELD] = (history(doc) + [row])[-HISTORY_MAX:]


def follow_rename_in(doc: Any, die: str, old_cfg: str, new_cfg: str) -> int:
    """A configuration of ``die`` was RENAMED ``old_cfg`` -> ``new_cfg``: a production record (of that die) whose ``spec_config`` names it is
    retargeted, the ``old`` / ``new`` of its earlier history rows follow too (the trail names configurations that exist), and one history
    row records the rename.  Returns how many values changed (0 = not this record).  Raises 503 for a value of the wrong type."""
    from motor_ai_sim import config_archive
    if not isinstance(doc, dict) or not config_archive.same_name(doc.get("die"), die):
        return 0
    value = stored_value(doc)
    if value is None or not config_archive.same_name(value, old_cfg):
        return 0
    n = 1
    for row in history(doc):
        for k in ("old", "new"):
            if isinstance(row.get(k), str) and config_archive.same_name(row[k], old_cfg):
                row[k] = new_cfg
                n += 1
    doc[FIELD] = new_cfg
    _append(doc, _follow_row(value, new_cfg, "%s/%s -> %s/%s" % (die, old_cfg, die, new_cfg)))
    return n


def note_die_rename_in(doc: Any, old_die: str, new_die: str) -> int:
    """The die was RENAMED: ``spec_config`` names a configuration of the same die, so its VALUE stays; the trail says the key followed
    (one history row).  Returns 1 when a row was added."""
    from motor_ai_sim import config_archive
    if not isinstance(doc, dict) or not (config_archive.same_name(doc.get("die"), old_die) or config_archive.same_name(doc.get("die"), new_die)):
        return 0
    value = stored_value(doc)
    if value is None:
        return 0
    _append(doc, _follow_row(value, value, "%s/%s -> %s/%s" % (old_die, value, new_die, value)))
    return 1


def strict_doc(raw: Optional[bytes]) -> Dict[str, Any]:
    """A ``production.json`` read strictly (503 when it is not a readable production record)."""
    try:
        doc = json.loads((raw or b"").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _unreadable()
    if not isinstance(doc, dict) or not doc.get("die"):
        raise _unreadable()
    return doc


def move_refusal(die: str, cfg: str) -> Optional[str]:
    """Why ``<die>/<cfg>`` cannot MOVE to another die now (None = it can): a spec configuration names a configuration of the SAME die, so it
    cannot follow a move.  Another production of the die reads its specification from it, or its own production reads it from a configuration
    that stays behind.  A production record that cannot be read refuses (fail closed)."""
    from motor_ai_sim import config_archive
    root = store.production_root()
    die_dir = root / store._safe_slug(die)
    if not die_dir.is_dir():
        return None
    for f in sorted(die_dir.glob("*/production.json")):
        try:
            doc = strict_doc(f.read_bytes())
            value = stored_value(doc)
        except (OSError, HTTPException):
            return "the production record %s cannot be read; its specification configuration is unknown" % f.parent.name
        if not config_archive.same_name(doc.get("die"), die) or value is None:
            continue
        own = config_archive.same_name(doc.get("config"), cfg)
        if own:
            return ("the production of '%s/%s' reads its specification from '%s', which stays in die '%s'; clear its specification "
                    "configuration first" % (die, cfg, value, die))
        if config_archive.same_name(value, cfg):
            return ("the production of '%s/%s' reads its specification from '%s'; a specification configuration belongs to the same die, "
                    "so set another one there first" % (die, doc.get("config"), cfg))
    return None
