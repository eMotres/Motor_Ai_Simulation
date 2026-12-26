"""Our internal free text never reaches the factory (owner 2026-12-15, through the coordinator: a factory member read the 3-D passport note
of a catalog motor through the production's motor view).

Payloads a production serves that are built from catalog results or passports - the stored motor view and its field payloads, the bench-test
model block - carry the saved summaries almost whole, and those hold free-text notes written by us or by an agent: the passport's
``note`` / ``inherited_note``, a duty's ``note``, ``*_note`` remarks of a solve (``dq_note``, ``steady_state_note``, ``mesh.note`` ...),
``notes`` lists, ``*_reason`` sentences, history lines.  For a member whose production role is ``oem`` (and who is not a global admin)
:func:`for_factory` removes them, recursively; numbers, flags, codes and the short basis labels (``torque_basis``, ``fidelity``,
``method``) stay.  Every other caller gets the payload unchanged (the same object).

The rule is by KEY, so a new note field is caught by its name: a key ending in ``note`` / ``notes`` / ``remark(s)`` / ``comment(s)`` /
``history``; a ``reason`` key only when it holds a sentence (codes such as ``other_point`` have no space and stay); and any string that
carries an e-mail address."""
from __future__ import annotations

import re
from typing import Any, List, Optional, Tuple

_NOTE_KEY = re.compile(r"(?:^|[_.])(?:note|notes|remark|remarks|comment|comments|history)$", re.I)
_REASON_KEY = re.compile(r"(?:^|[_.])reason$", re.I)
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,}")


#: the narrow set for payloads whose OTHER notes and reasons are our generated explanations (the bench-test comparison): only the keys that
#: carry text copied from a passport, a stored duty or a record
PASSPORT_KEYS = frozenset({"note", "inherited_note", "simulation_note"})


def _drop(key: str, value: Any, keys: Optional[frozenset] = None) -> bool:
    if keys is not None:
        return key in keys or (isinstance(value, str) and bool(_EMAIL.search(value)))
    if _NOTE_KEY.search(key):
        return True
    if _REASON_KEY.search(key) and isinstance(value, str) and " " in value.strip():
        return True
    return isinstance(value, str) and bool(_EMAIL.search(value))


def strip(value: Any, path: str = "", removed: Optional[List[str]] = None, keys: Optional[frozenset] = None) -> Tuple[Any, List[str]]:
    """A copy of ``value`` without internal free text, and the paths that were removed (for tests and the audit of this rule).  ``keys``:
    drop exactly these keys (and e-mail strings) instead of the general rule."""
    removed = [] if removed is None else removed
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            p = "%s.%s" % (path, k) if path else str(k)
            if _drop(str(k), v, keys):
                removed.append(p)
                continue
            out[k] = strip(v, p, removed, keys)[0]
        return out, removed
    if isinstance(value, list):
        out_l = []
        for i, v in enumerate(value):
            if isinstance(v, str) and _EMAIL.search(v):
                removed.append("%s[%d]" % (path, i))
                continue
            out_l.append(strip(v, "%s[%d]" % (path, i), removed, keys)[0])
        return out_l, removed
    return value, removed


def is_factory(user: Optional[dict], production: Optional[dict]) -> bool:
    """A member whose production role is ``oem`` and who is not a global admin."""
    from motor_ai_sim.production import access
    if not user or access.is_admin(user):
        return False
    return access.is_member(str(user.get("email") or ""), production or {}) == "oem"


def for_factory(user: Optional[dict], production: Optional[dict], payload: Any) -> Any:
    """``payload`` without internal free text for the factory; unchanged (the same object) for everybody else."""
    return strip(payload)[0] if is_factory(user, production) else payload
