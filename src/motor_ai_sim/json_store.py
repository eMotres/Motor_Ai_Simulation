"""Read-latest → merge → atomic-write for the small JSON stores under config/.

Why this exists.  ``motor_presets.json`` and ``motor_catalog.json`` were each
edited by the pattern "load the whole file into a dict, change one entry, write
the whole dict back".  Between the load and the write anything else can touch
that file — a second request on the uvicorn threadpool, an optimizer subprocess,
a text editor, ``git checkout`` — and the write does not merge with it, it
REPLACES it.  The other writer's entry does not conflict; it silently ceases to
exist.  That is the same failure as serving a stale cache, one layer down: a
decision made from a copy of the world that has since moved on.

The rule here is that the copy a write is built from must be read at WRITE time,
under a lock, and only the target key may be touched::

    mutate_json(path, lambda d: d.__setitem__(pid, preset))

The mutator receives the freshly-re-read document and edits it in place, so an
entry added by someone else after our first read survives.  The write itself is
temp-file + ``os.replace`` — atomic on both POSIX and Windows — so a concurrent
READER can never catch the file mid-truncate and parse it as empty (which, for a
store whose loader falls back to ``{}`` on a parse error, would erase it on the
next save).

Locks are keyed by the resolved path, so two modules that write the same file
(presets.py and catalog.py both write the catalog) share one lock without having
to know about each other.

READING FOR DISPLAY and READING FOR A WRITE are two different things.  A page may
show an unreadable store as empty (``read_json``); a write must never START from
that empty document, because it would replace everything the file still holds with
the one new entry.  ``mutate_json`` therefore reads with ``read_json_strict``: only
a missing (or empty) file is an empty store, anything else is
:class:`StoreUnreadable` and the file stays as it is.  A module that keeps its own
"load, change, save" pair uses ``load_dict`` / ``save_dict``: the empty document that
stands for a store nobody could read is marked, and ``save_dict`` refuses it.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, TypeVar

from motor_ai_sim.file_lock import StoreLock

log = logging.getLogger(__name__)

T = TypeVar("T")

# ``os.replace`` retry budget.  On Windows a rename fails with PermissionError
# while ANY other handle is open on the destination — and these stores are read
# on request paths, so a concurrent reader (or an editor, or the virus scanner)
# is normal, not exceptional.  Measured 2026-09-03: two
# ``motor_catalog.json.tmp -> motor_catalog.json`` PermissionErrors, and BOTH
# writes were simply lost.  10 tries with exponential backoff ≈ 1.9 s, which is
# far longer than a reader holds the file.
_REPLACE_TRIES = 10
_REPLACE_BACKOFF_S = 0.05
_REPLACE_BACKOFF_MAX_S = 0.25

# A read for a write that fails is tried again before it is refused: an editor or
# a copy may be half way through the file (waits 0.05 + 0.1 + 0.2 s).
_STRICT_READ_TRIES = 4
_STRICT_READ_WAIT_S = 0.05


class StoreUnreadable(OSError):
    """The store file exists, but it cannot be read or parsed.  Nothing was written."""

# path -> lock.  Guarded by _LOCKS_GUARD so two threads racing to create the
# lock for the same file cannot end up with one lock each (which would lock
# nothing at all).
_LOCKS: Dict[str, StoreLock] = {}
_LOCKS_GUARD = threading.Lock()


def lock_for(path: Path) -> StoreLock:
    """The one lock guarding this file, shared by every module that writes it."""
    key = str(Path(path).resolve())
    with _LOCKS_GUARD:
        lk = _LOCKS.get(key)
        if lk is None:
            lk = StoreLock(key)               # cross-process in a multi-process deployment (deploy stage 2)
            _LOCKS[key] = lk
        return lk


def read_json(path: Path, default: Any = None) -> Any:
    """Parse the file, or return ``default`` if it is missing/corrupt.

    Never raises: these stores are read on request paths where a broken file
    must degrade to "empty", not to a 500 for every endpoint that touches it.
    """
    p = Path(path)
    if not p.exists():
        return default
    try:
        from motor_ai_sim import fscache as _fsc     # parsed once per version of the file, a fresh copy each
        return _fsc.read_json(p)
    except Exception as e:  # noqa: BLE001
        log.warning("could not parse %s (%s) — treating as empty", p, e)
        return default


def read_json_strict(path: Path, default: Any = None, *, tries: int = _STRICT_READ_TRIES) -> Any:
    """The document a WRITE is built from.

    ``default`` only when there is nothing to lose: the file does not exist, or it
    is empty.  Every other failure (no permission, too many open files, an I/O
    error, a document that does not parse) raises :class:`StoreUnreadable`, so the
    caller cannot write an empty document over the one that is still there.
    """
    p = Path(path)
    last: Optional[BaseException] = None
    for attempt in range(max(1, tries)):
        if attempt:
            time.sleep(_STRICT_READ_WAIT_S * 2 ** (attempt - 1))
        try:
            text = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            return default
        except (OSError, UnicodeDecodeError) as exc:
            last = exc
            continue
        if not text.strip():
            last = None
            continue
        try:
            return json.loads(text)
        except ValueError as exc:
            last = exc
    if last is None:
        return default
    log.error("%s exists but cannot be read (%s: %s); it is left as it is and "
              "no change is written to it", p, type(last).__name__, last)
    raise StoreUnreadable(
        "%s cannot be read (%s); nothing was changed" % (p.name, type(last).__name__)
    ) from last


class UnreadDocument(dict):
    """The empty document that stands for a store which exists and could NOT be read.
    A page may show it; :func:`save_dict` refuses it."""


def load_dict(path: Path) -> dict:
    """The store's document, for showing it and for "load, change, save".

    No file = ``{}``.  A file that cannot be read, or that holds something else than
    one JSON object, = an empty :class:`UnreadDocument`: never an exception for a
    page, and never the start of a write.
    """
    try:
        doc = read_json_strict(path, {}, tries=2)
    except StoreUnreadable:
        return UnreadDocument()
    if not isinstance(doc, dict):
        log.error("%s does not hold a JSON object; it is left as it is", path)
        return UnreadDocument()
    return doc


def save_dict(path: Path, doc: dict, *, indent: int = 1, sort_keys: bool = False) -> None:
    """Write a document that came from :func:`load_dict` (or a new one), atomically."""
    if isinstance(doc, UnreadDocument):
        raise StoreUnreadable("%s could not be read; nothing was changed" % Path(path).name)
    atomic_write_text(path, json.dumps(doc, indent=indent, ensure_ascii=False, sort_keys=sort_keys))


def _temp_path(p: Path) -> Path:
    """A temporary name of its own for every write.  One shared ``<name>.tmp`` lets two
    writers (two processes, or two threads without the lock) rename each other's half."""
    return p.with_name("%s.%d.%s.tmp" % (p.name, os.getpid(), secrets.token_hex(4)))


def atomic_write_json(path: Path, data: Any, *, indent: int = 2) -> None:
    """``data`` as JSON through :func:`atomic_write_text`."""
    atomic_write_text(path, json.dumps(data, indent=indent, ensure_ascii=False))


def atomic_write_text(path: Path, text: str) -> None:
    """Write via temp file + replace, so a reader never sees a partial document.

    The replace is RETRIED, and if it still cannot happen the document is
    written in place instead.  A lost write is the worst outcome available
    here: the caller has already merged its change into the latest document
    (see ``mutate_json``) and believes it is saved, so a silently dropped
    ``os.replace`` erases an edit AND reports success.  A torn read, which the
    in-place fallback risks for a reader that is mid-parse, is recoverable (the
    next read sees the whole document) and it happens under ``lock_for(path)``, so
    no other writer in THIS process can be interleaved with it.  The fallback is
    logged as a WARNING naming the file, because "your catalog was written the
    unsafe way" is something the owner has to be able to find afterwards.

    A write that fails (a full disk) raises, leaves the old document in place and
    takes its unfinished temporary file away.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = _temp_path(p)
    from motor_ai_sim.private_files import write_private_text
    try:
        write_private_text(tmp, text)       # 0600 — audit 2026-09-29 #9
        last: Optional[BaseException] = None
        delay = _REPLACE_BACKOFF_S
        for attempt in range(1, _REPLACE_TRIES + 1):
            try:
                os.replace(tmp, p)
                if attempt > 1:
                    log.info("%s: os.replace succeeded on attempt %d "
                             "(the file was locked by another reader)",
                             p.name, attempt)
                return
            except PermissionError as e:  # Windows: destination handle open
                last = e
                if attempt < _REPLACE_TRIES:
                    time.sleep(delay)
                    delay = min(_REPLACE_BACKOFF_MAX_S, delay * 2)
        # Still locked after the whole budget: write in place rather than lose the
        # document.  Under the store lock, so this process cannot be racing itself.
        with lock_for(p):
            p.write_text(text, encoding="utf-8")
        log.warning("%s: os.replace stayed locked after %d tries (%s) — wrote the "
                    "document IN PLACE under the store lock instead of losing it; "
                    "a reader parsing the file at that instant may have seen it "
                    "truncated and will recover on the next read",
                    p, _REPLACE_TRIES, last)
    finally:
        try:
            tmp.unlink()                    # gone after a successful replace
        except OSError:
            pass


def mutate_json(path: Path, mutator: Callable[[Any], Optional[Any]], *,
                default: Any = None, indent: int = 2) -> Any:
    """Re-read under the lock, apply ``mutator`` to the LATEST document, write it.

    ``mutator`` may edit the document in place (return ``None``) or return the
    document to write.  Its input is never a snapshot the caller took earlier —
    that is the whole point.  A store that exists but cannot be read is refused
    with :class:`StoreUnreadable` and left untouched (``read_json_strict``).

    Returns the document that was written, so a caller that needs to report what
    it ended up with does not have to read the file a third time.
    """
    with lock_for(path):
        doc = read_json_strict(path, default if default is not None else {})
        out = mutator(doc)
        if out is None:
            out = doc
        atomic_write_json(path, out, indent=indent)
        return out
