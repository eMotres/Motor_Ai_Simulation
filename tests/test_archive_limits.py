"""An uploaded archive is unpacked by its limit, not by the sizes its header states (``motor_ai_sim.archive_limits``)."""
from __future__ import annotations

import bz2
import io
import struct
import tracemalloc
import zipfile
import zlib

import pytest

from motor_ai_sim import archive_limits as AL

BIG = 96 * 1024 * 1024
SMALL = 24 * 1024 * 1024


def _archive(*members, method: int = zipfile.ZIP_DEFLATED) -> bytes:
    """A zip of the members ``(name, content)``; an int as the content = ``BIG`` zeros behind a header that states so many bytes (and the check
    sum of just those)."""
    files, table = b"", b""
    for name, content in members:
        stated = content if isinstance(content, int) else len(content)
        data = bytes(BIG) if isinstance(content, int) else content
        if method == zipfile.ZIP_DEFLATED:
            c = zlib.compressobj(9, zlib.DEFLATED, -15)
            body = c.compress(data) + c.flush()
        else:
            body = bz2.compress(data)
        n, crc = name.encode(), zlib.crc32(data[:stated])
        table += struct.pack("<4s4B4HL2L5H2L", b"PK\x01\x02", 46, 3, 46, 0, 0, method, 0, 33, crc, len(body), stated, len(n), 0, 0, 0, 0, 0, len(files)) + n
        files += struct.pack("<4s5H3L2H", b"PK\x03\x04", 46, 0, method, 0, 33, crc, len(body), stated, len(n), 0) + n + body
    return files + table + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, len(members), len(members), len(table), len(files), 0)


def _peak(fn):
    """(result or the exception, the most memory it held)"""
    tracemalloc.start()
    try:
        try:
            out = fn()
        except Exception as exc:                            # noqa: BLE001 - the caller looks at it
            out = exc
        return out, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _workbook(rows) -> bytes:
    from openpyxl import Workbook
    wb, buf = Workbook(), io.BytesIO()
    for r in rows:
        wb.active.append(r)
    wb.save(buf)
    return buf.getvalue()


def test_a_member_is_unpacked_no_further_than_it_states():
    with zipfile.ZipFile(io.BytesIO(_archive(("a.xml", 1000)))) as z:
        out, peak = _peak(lambda: AL.part(z, "a.xml", BIG))
    assert out == bytes(1000) and peak < SMALL


def test_a_member_over_the_limit_or_packed_in_another_way_is_refused():
    with zipfile.ZipFile(io.BytesIO(_archive(("a.xml", 5000)))) as z:
        with pytest.raises(ValueError):
            AL.part(z, "a.xml", 4999)
        with pytest.raises(KeyError):
            AL.part(z, "b.xml", 4999)
    data = _archive(("a.xml", 1000), method=zipfile.ZIP_BZIP2)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        with pytest.raises(ValueError):
            AL.part(z, "a.xml", BIG)
    with pytest.raises(ValueError):
        AL.repacked(data, BIG)


def test_a_wrong_check_sum_is_still_seen():
    data = bytearray(_workbook([["a", 1]]))
    with zipfile.ZipFile(io.BytesIO(bytes(data))) as z:
        i = z.getinfo("xl/workbook.xml")
    at = data.rindex(b"PK\x01\x02", 0, data.rindex(b"xl/workbook.xml"))
    data[at + 16] ^= 1                                       # the check sum in the directory
    with pytest.raises(zipfile.BadZipFile), zipfile.ZipFile(io.BytesIO(bytes(data))) as z:
        AL.part(z, i.filename, BIG)


def test_the_repacked_archive_holds_the_same_members():
    data = _workbook([["Part", "Qty"], ["Shaft", 1]])
    with zipfile.ZipFile(io.BytesIO(data)) as a, zipfile.ZipFile(AL.repacked(data, BIG)) as b:
        assert a.namelist() == b.namelist() and all(a.read(n) == b.read(n) for n in a.namelist())
    with zipfile.ZipFile(io.BytesIO(data)) as a:
        whole = sum(i.file_size for i in a.infolist())
    AL.repacked(data, whole)
    with pytest.raises(ValueError):
        AL.repacked(data, whole - 1)


@pytest.mark.parametrize("method", [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2], ids=["deflate", "bzip2"])
def test_the_readers_of_uploads_stay_small(method, tmp_path):
    from openpyxl import load_workbook                       # noqa: F401 - loaded before anything is measured

    from motor_ai_sim.cad import store as CS
    from motor_ai_sim.development.file_structure import valid_docx
    from motor_ai_sim.production import board_tables, bom_xlsx, invoice

    book, strings, cad = (_archive((n, 1000), method=method) for n in ("[Content_Types].xml", "xl/sharedStrings.xml", "Document.xml"))
    sheet, letter = tmp_path / "bom.xlsx", tmp_path / "letter.docx"
    sheet.write_bytes(book)
    letter.write_bytes(_archive(("[Content_Types].xml", 1000), ("_rels/.rels", b"<r/>"), ("word/document.xml", b"<d/>"), method=method))
    # (stated 1000 of packed ~94000 bytes: the ratio of the header looks modest, too)

    out, peak = _peak(lambda: bom_xlsx.parse_workbook(book))
    assert [e["code"] for e in out["errors"]] == ["not_xlsx"] and peak < SMALL
    out, peak = _peak(lambda: board_tables.designators(sheet, "bom.xlsx"))
    assert out is None and peak < SMALL
    out, peak = _peak(lambda: invoice.xlsx_to_text(strings))
    assert isinstance(out, invoice.InvoiceError) and peak < SMALL
    out, peak = _peak(lambda: CS.read_fcstd_cells(io.BytesIO(cad)))
    assert isinstance(out, ValueError) and peak < SMALL
    out, peak = _peak(lambda: valid_docx(letter))
    assert out is False and peak < SMALL


def test_ordinary_workbooks_are_read_as_before(tmp_path):
    from motor_ai_sim.production import board_tables, bom_xlsx, invoice
    data = _workbook([["Part", "Qty", "Material"], ["Shaft", 1, "42CrMo4"], ["Housing", 2, "6061"]])
    got = bom_xlsx.parse_workbook(data)
    assert not got["errors"] and len(got["rows"]) == 2
    assert "Shaft\t1\t42CrMo4" in invoice.xlsx_to_text(data)
    f = tmp_path / "cpl.xlsx"
    f.write_bytes(_workbook([["Designator", "X"], ["R1-R3", 1], ["C5", 2]]))
    assert board_tables.designators(f, "cpl.xlsx") == ["C5", "R1", "R2", "R3"]
