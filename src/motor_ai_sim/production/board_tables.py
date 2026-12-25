"""The designators (R1, C5, U3) of the two tables a board is assembled from: the bill of materials (BOM) and the component placement file (CPL).

Read once, when a file set is recorded (``board_sets.record``), so that a part that is ordered but placed nowhere, or placed but not ordered, is said before the
order.  A CSV / TXT (comma, semicolon or tab) or an XLSX whose header names a designator column; anything else gives None = not compared, never a guess."""
from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path
from typing import Any, Iterable, Optional

MAX_BYTES, MAX_ROWS, MAX_REFS, HEADER_ROWS = 5 * 1024 * 1024, 20000, 5000, 30
_HEADERS = {"designator", "designators", "ref", "refs", "refdes", "reference", "references", "referencedesignator", "referencedesignators", "位号", "元件位号", "器件位号"}
#: a column that says "do not place": the row does not count as ordered
_SKIP_HEADERS = {"dnp", "dnf", "donotplace", "donotpopulate", "notfitted"}
_NO = {"", "0", "no", "false", "n", "否"}
_SPLIT = re.compile(r"[,;，；、\s]+")
_REF = re.compile(r"[A-Z][A-Z_]*\d+[A-Z0-9_]*$")
_RANGE = re.compile(r"([A-Z]+)(\d+)-\1(\d+)$")


def _norm(cell: Any) -> str:
    return re.sub(r"[\W_]+", "", str(cell if cell is not None else "").casefold())


def _refs(cell: Any) -> Iterable[str]:
    for word in _SPLIT.split(str(cell if cell is not None else "").upper()):
        span = _RANGE.match(word)
        if span and 0 <= int(span[3]) - int(span[2]) < MAX_REFS:                # R1-R4
            yield from ("%s%d" % (span[1], n) for n in range(int(span[2]), int(span[3]) + 1))
        elif _REF.match(word):
            yield word


def _from_rows(rows: list) -> Optional[list[str]]:
    for i, row in enumerate(rows[:HEADER_ROWS]):
        heads = [_norm(c) for c in row]
        column = next((k for k, h in enumerate(heads) if h in _HEADERS), None)
        if column is None or len(heads) < 2:
            continue
        skip = next((k for k, h in enumerate(heads) if h in _SKIP_HEADERS), None)
        found: set[str] = set()
        for r in rows[i + 1:]:
            if len(r) > column and not (skip is not None and len(r) > skip and str(r[skip] if r[skip] is not None else "").strip().casefold() not in _NO):
                found.update(_refs(r[column]))
            if len(found) > MAX_REFS:
                return None
        return sorted(found) or None
    return None


def _text(data: bytes) -> str:
    for encoding in ("utf-16",) if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def _from_text(data: bytes) -> Optional[list[str]]:
    text = _text(data)
    for delimiter in (",", ";", "\t"):
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
        except csv.Error:
            continue
        found = _from_rows(rows) if len(rows) <= MAX_ROWS else None
        if found:
            return found
    return None


def _from_xlsx(data: bytes) -> Optional[list[str]]:
    from openpyxl import load_workbook

    from motor_ai_sim.production.bom_xlsx import MAX_UNZIPPED_BYTES
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED_BYTES:
            return None
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                rows.append(row)
                if len(rows) > MAX_ROWS:
                    return None
            found = _from_rows(rows)
            if found:
                return found
    finally:
        wb.close()
    return None


def designators(path: Path, name: str) -> Optional[list[str]]:
    """The designators of a BOM or CPL file, sorted; None when the file has no column of them that can be read."""
    ext = Path(name).suffix.lower()
    try:
        if ext not in (".csv", ".txt", ".xlsx") or path.stat().st_size > MAX_BYTES:
            return None
        return (_from_xlsx if ext == ".xlsx" else _from_text)(path.read_bytes())
    except Exception:                                                           # noqa: BLE001 - whatever a person uploaded: a table we cannot read is not compared
        return None


def listed(refs: Iterable[str], most: int = 12) -> str:
    """``R1, R2, … (+30)``, in the order a person counts (R2 before R10)."""
    rows = sorted(refs, key=lambda r: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", r)])
    return ", ".join(rows[:most]) + (" (+%d)" % (len(rows) - most) if len(rows) > most else "")
