"""The members of a zipped document (xlsx, docx) within a limit.

``part`` gives one member, ``repacked`` the whole archive with its members laid down unpacked, for a reader that opens the archive itself
(openpyxl).  Both count the bytes that really come out: the sizes in the header are what the writer states, and ``ZipFile.read`` cuts a member
to its stated size only after it has unpacked it.
"""
from __future__ import annotations

import io
import zipfile
from typing import Union

#: how Office, LibreOffice and WPS pack; the other methods cannot be unpacked in bounded steps by every Python 3.11
METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
MAX_MEMBERS = 5000


def part(zf: zipfile.ZipFile, member: Union[str, zipfile.ZipInfo], limit: int) -> bytes:
    """One member, never unpacked beyond ``limit`` bytes.  ``ValueError``: it states more than that, or is packed in another way;
    ``KeyError``: there is no such member."""
    info = member if isinstance(member, zipfile.ZipInfo) else zf.getinfo(member)
    if info.compress_type not in METHODS:
        raise ValueError("a member is packed in an unusual way")
    if info.file_size > limit:
        raise ValueError("a member is larger than the limit")
    with zf.open(info) as fh:
        return fh.read(info.file_size + 1)          # + 1: also the end of the stream is seen, and its check sum with it


def repacked(data: bytes, limit: int) -> io.BytesIO:
    """The archive with its members laid down unpacked, for a reader that opens it itself: nothing in it can grow any more.  ``ValueError``:
    more than ``limit`` bytes together, or too many members."""
    out, left = io.BytesIO(), limit
    with zipfile.ZipFile(io.BytesIO(data)) as zf, zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as plain:
        if len(zf.infolist()) > MAX_MEMBERS:
            raise ValueError("too many members")
        for name in dict.fromkeys(zf.namelist()):   # a name that is there twice: the last one, as every reader takes it
            content = part(zf, name, left)
            left -= len(content)
            plain.writestr(name, content)
    out.seek(0)
    return out
