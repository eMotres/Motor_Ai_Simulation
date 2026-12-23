"""Bring NEW cards of a release into the live libraries; every card that is already there stays as it is.

The app reads ``<shared>/materials_library.yaml`` and ``<shared>/bearings_library.yaml`` when they exist, and a deploy does not touch them: a card added in the repo never
reaches the live site by itself.  Without arguments this script only SHOWS, per library and section, the cards the live file lacks and the cards that differ (those are listed,
never written).  ``--add`` names the new cards to bring in and prints a confirmation code; the same command with ``--confirm <code>`` writes them:

    docker exec -w /app deploy-api-green-1 env PYTHONPATH=/app/src python scripts/add_library_cards.py
    ... add_library_cards.py --add steel:Stainless_420 --add bearings:6209-2Z
    ... add_library_cards.py --add steel:Stainless_420 --add bearings:6209-2Z --confirm 3f0c9a12be47

The card is copied as TEXT (its comments come along) to the end of its section.  Before anything is written the result is parsed and compared: the old cards must read back
equal, the new ones must equal the release's.  A copy of each file is left beside it (``<file>.bak-<UTC>``).  The code belongs to this live file and these cards: if either
changed in between, nothing is written.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import importlib.util
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("diff_materials_library", Path(__file__).resolve().parent / "diff_materials_library.py")
_diff = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_diff)

#: the libraries and the sections whose entries are cards (``catalog_units`` is a table of texts, not cards)
LIBRARIES = {"materials_library.yaml": _diff.CATEGORIES, "bearings_library.yaml": ("bearings", "lubricants", "catalog_sources")}
#: Cards that change what an existing machine resolves to (the per-temperature magnet cards they replace are still in use live): not a "new card", the owner decides (#1075).
OWNER_DECIDES = frozenset({("magnet", "F45SH"), ("magnet", "F52SH"), ("magnet", "N45EH"), ("magnet", "N52UH")})

_TOP = re.compile(r"^(?P<key>[A-Za-z_][\w-]*):")
_CARD = re.compile(r"^  (?P<key>[^\s#-].*?):(?:\s|$)")


class Refused(ValueError):
    """Nothing was written; the text says why."""


def release_dir(root: Path = ROOT) -> Path:
    """The release's libraries: ``config/`` in the repo, ``config-seed/`` in the deployed image."""
    for name in ("config", "config-seed"):
        if (root / name / "materials_library.yaml").is_file():
            return root / name
    raise Refused("no release libraries under %s" % root)


def _sections(text: str) -> Dict[str, Tuple[int, int]]:
    """``{section: (first line after the header, end)}`` as indexes into ``text.splitlines(True)``."""
    lines = text.splitlines(True)
    heads = [(i, m.group("key")) for i, m in ((i, _TOP.match(l)) for i, l in enumerate(lines)) if m]
    return {k: (i + 1, heads[n + 1][0] if n + 1 < len(heads) else len(lines)) for n, (i, k) in enumerate(heads)}


def _is_card_text(line: str) -> bool:
    """A line of a card's body: indented deeper than the card's own name (a blank line or a section comment is not)."""
    return bool(line.strip()) and line.startswith("   ")


def card_text(text: str, section: str, name: str) -> str:
    """The card as it is written in the file, with the comment lines directly above it."""
    lines = text.splitlines(True)
    start, end = _sections(text)[section]
    at = [i for i in range(start, end) if (m := _CARD.match(lines[i])) and m.group("key").strip("\"'") == name]
    if len(at) != 1:
        raise Refused("%s:%s is not written as one block in the release file" % (section, name))
    first = last = at[0]
    while first > start and lines[first - 1].startswith("  #"):
        first -= 1
    for i in range(at[0] + 1, end):
        if _CARD.match(lines[i]):
            break
        if _is_card_text(lines[i]):
            last = i
    block = "".join(lines[first:last + 1])
    return block if block.endswith("\n") else block + "\n"


def with_cards(live: str, release: str, cards: List[Tuple[str, str]]) -> str:
    """The live text with the release's blocks of ``cards`` at the end of their sections; every line of the live text is kept."""
    eol = "\r\n" if "\r\n" in live else "\n"
    lines = live.splitlines(True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += eol
    spans = _sections("".join(lines))
    at: Dict[int, List[str]] = {}
    for section, name in cards:
        if section not in spans:
            raise Refused("the live file has no section %s" % section)
        start, end = spans[section]
        while end > start and not _is_card_text(lines[end - 1]) and not _CARD.match(lines[end - 1]):
            end -= 1
        at.setdefault(end, []).append(eol + card_text(release, section, name).replace("\r\n", "\n").replace("\n", eol))
    for i in sorted(at, reverse=True):
        lines[i:i] = at[i]
    return "".join(lines)


def _mapping(text: str) -> Dict[str, Any]:
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise Refused("a library file is not a mapping")
    return data


def _cards(data: Dict[str, Any], section: str) -> Dict[str, Any]:
    return data.get(section) or {}


def _named_sources(card: Any) -> set:
    """Every source id a bearing card names (``src: x`` and ``sources: [x, y]``)."""
    out: set = set()
    if isinstance(card, dict):
        for k, v in card.items():
            if k == "src" and isinstance(v, str):
                out.add(v)
            elif k == "sources" and isinstance(v, list):
                out.update(s for s in v if isinstance(s, str))
            else:
                out |= _named_sources(v)
    return out


def check_choice(live: Dict[str, Any], release: Dict[str, Any], cards: List[Tuple[str, str]]) -> None:
    for section, name in cards:
        if (section, name) in OWNER_DECIDES:
            raise Refused("%s:%s waits for the owner's decision (#1075)" % (section, name))
        if name not in _cards(release, section):
            raise Refused("the release has no card %s:%s" % (section, name))
        if name in _cards(live, section):
            raise Refused("%s:%s is already in the live file; this script never changes an existing card" % (section, name))
        known = _cards(release, "catalog_sources")
        missing = sorted(s for s in _named_sources(release[section][name])
                         if s in known and s not in _cards(live, "catalog_sources") and ("catalog_sources", s) not in cards)
        if missing:
            raise Refused("%s:%s names a source the live file lacks; add too: %s" % (section, name, " ".join("--add catalog_sources:%s" % s for s in missing)))


def check_result(live: Dict[str, Any], release: Dict[str, Any], new_text: str, cards: List[Tuple[str, str]]) -> None:
    """The new text must read back as the old library plus exactly the chosen cards."""
    want = dict(live)
    for section, name in cards:
        want[section] = {**(want[section] or {}), name: release[section][name]}
    if _mapping(new_text) != want:
        raise Refused("the new file would not read back as the old cards plus the chosen ones")


def code_of(parts: List[Tuple[str, bytes, bytes]]) -> str:
    h = hashlib.sha256()
    for name, old, new in parts:
        for b in (name.encode(), hashlib.sha256(old).digest(), hashlib.sha256(new).digest()):
            h.update(b)
    return h.hexdigest()[:12]


def _replace(path: Path, old: bytes, new: bytes, stamp: str) -> Path:
    """Backup beside the file, then one atomic replace; the file keeps its owner and mode."""
    backup = path.with_name("%s.bak-%s" % (path.name, stamp))
    if backup.exists():
        raise Refused("%s exists already" % backup)
    shutil.copy2(path, backup)
    st = path.stat()
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, st.st_mode & 0o7777)
        if (os.stat(tmp).st_uid, os.stat(tmp).st_gid) != (st.st_uid, st.st_gid):
            os.chown(tmp, st.st_uid, st.st_gid)
        if path.read_bytes() != old:
            raise Refused("%s changed while this script ran; nothing was written to it" % path)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return backup


def show(release: Path, shared: Path) -> str:
    out = []
    for lib, sections in LIBRARIES.items():
        if not (shared / lib).is_file():
            out.append("%s: no live copy, the app reads the release's" % lib)
            continue
        new, live = _mapping((release / lib).read_text(encoding="utf-8")), _mapping((shared / lib).read_text(encoding="utf-8"))
        out.append("%s  (release %s, live %s)" % (lib, release, shared))
        for section in sections:
            c = _diff.compare_cards(_cards(new, section), _cards(live, section))
            wait = [n for n in c["only_repo"] if (section, n) in OWNER_DECIDES]
            out.append("  [%s]" % section)
            out.append("    new, can be added: %s" % (", ".join(n for n in c["only_repo"] if n not in wait) or "-"))
            if wait:
                out.append("    new, waits for the owner (#1075): %s" % ", ".join(wait))
            out.append("    only live: %s" % (", ".join(c["only_shared"]) or "-"))
            out.append("    differ, never written: %s" % ("; ".join("%s (%s)" % (n, ", ".join(d["physical"]) or "texts only") for n, d in c["differ"].items()) or "-"))
    return "\n".join(out)


def add(release: Path, shared: Path, cards: List[Tuple[str, str]], confirm: Optional[str]) -> str:
    cards = list(dict.fromkeys(cards))
    parts, done = [], []
    placed: set = set()
    for lib, sections in LIBRARIES.items():
        mine = [c for c in cards if c[0] in sections]
        if not mine:
            continue
        rel_text = (release / lib).read_bytes().decode("utf-8")
        rel = _mapping(rel_text)
        placed.update(mine)
        if not (shared / lib).is_file():
            raise Refused("%s has no live copy: the app reads the release's, nothing to add" % lib)
        old = (shared / lib).read_bytes()
        live = _mapping(old.decode("utf-8"))
        check_choice(live, rel, mine)
        text = with_cards(old.decode("utf-8"), rel_text, mine)
        check_result(live, rel, text, mine)
        parts.append((lib, old, text.encode("utf-8")))
    unknown = [c for c in cards if c not in placed]
    if unknown:
        raise Refused("no library has the section of %s" % ", ".join("%s:%s" % c for c in unknown))
    code = code_of(parts)
    names = ", ".join("%s:%s" % c for c in cards)
    if confirm is None:
        return "would add %s\nnothing written; to write, repeat the command with --confirm %s" % (names, code)
    if confirm != code:
        raise Refused("the code does not belong to this live file and these cards (now %s); nothing written" % code)
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for lib, old, new in parts:
        backup = _replace(shared / lib, old, new, stamp)
        if (shared / lib).read_bytes() != new:
            raise Refused("%s does not read back as written; the copy is %s" % (shared / lib, backup))
        done.append("%s written, copy %s" % (shared / lib, backup))
    return "added %s\n%s" % (names, "\n".join(done))


def _card_arg(value: str) -> Tuple[str, str]:
    section, sep, name = value.partition(":")
    if not sep or not section or not name:
        raise argparse.ArgumentTypeError("write it as section:card, for example steel:Stainless_420")
    return section, name


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--release", help="folder of the release's libraries (default: config/ or config-seed/)")
    ap.add_argument("--shared", help="folder of the live libraries (default: the shared root)")
    ap.add_argument("--add", action="append", type=_card_arg, default=[], metavar="SECTION:CARD")
    ap.add_argument("--confirm", metavar="CODE")
    a = ap.parse_args(argv)
    try:
        release = Path(a.release) if a.release else release_dir()
        if a.shared:
            shared = Path(a.shared)
        else:
            from motor_ai_sim.workspace import shared_root
            shared = Path(str(shared_root()))
        if a.confirm and not a.add:
            raise Refused("--confirm needs the same --add as the run that gave the code")
        print(add(release, shared, a.add, a.confirm) if a.add else show(release, shared))
    except Refused as e:
        print("refused: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
