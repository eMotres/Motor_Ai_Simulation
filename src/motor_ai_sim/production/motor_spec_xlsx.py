"""The motor specification table as an Excel file: an EXPORT of what the system generates (never an input), in the layout of the factory's own sheet -
one vertical table, label | value - with the Chinese beside each label.
File name by the production standard ``<Part>_<Motor>_<kind>_<rev>``: Part ``Motor_specification``, kind ``spec``, rev ``rev<production revision>``."""
from __future__ import annotations

import re
from typing import Any, Dict

from motor_ai_sim.production import motor_spec

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _slug(text: Any) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^\w.\-]+", "_", str(text or ""), flags=re.UNICODE)).strip("_")


def file_name(table: Dict[str, Any]) -> str:
    motor = _slug("%s %s" % (table.get("die"), table.get("config")))
    return "Motor_specification_%s_spec_rev%s.xlsx" % (motor, _slug(table.get("revision")) or "1.0")


def _both(en: str, zh: str) -> str:
    return en if (not zh or zh == en) else "%s / %s" % (en, zh)


def value_of(row: Dict[str, Any]) -> Any:
    """The cell value of a row: the number, the text (cooling system with its Chinese), or the reason it is empty."""
    if row.get("value") is None:
        return _both(row["status_en"], row["status_zh"]) if row.get("status") else None
    if row["key"] == "cooling":
        return _both(str(row["value"]), str(row.get("value_zh") or ""))
    return row["value"]


def build_workbook(table: Dict[str, Any]) -> bytes:
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from motor_ai_sim.spreadsheet_text import force_text_cells

    wb = Workbook()
    ws = wb.active
    ws.title = "Motor specification"
    head = PatternFill("solid", fgColor="1F2937")
    ws.column_dimensions["A"].width = 58
    ws.column_dimensions["B"].width = 34

    label = table.get("motor_label") or {"en": "Motor", "zh": "电机"}
    ws.append([_both(label["en"], label["zh"]), table.get("designation") or "%s / %s" % (table.get("die"), table.get("config"))])
    ws.append(["Revision / 版本", "%s (%s)" % (table.get("revision"), table.get("generated_at"))])
    spec = table.get("spec")
    if spec:                                 # the shown configuration is not the as-built one: the file says which it shows
        ws.append(["Specification / 规格", _both(spec["label"]["en"], spec["label"]["zh"])])
    for cell in ws[1]:
        cell.font = Font(bold=True, size=12)
    for index, section in enumerate(table["sections"]):
        title = section.get("title")
        if index:
            ws.append([])                    # the factory's sheet has a blank row between its parts
        if title:
            ws.append([_both(title["en"], title["zh"]), None])
            for cell in ws[ws.max_row]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = head
        for row in section["rows"]:
            ws.append([_both(row["en"], row["zh"]), value_of(row)])
            ws.cell(row=ws.max_row, column=2).alignment = Alignment(horizontal="right")
    notes = motor_spec.build_notes(table)
    if notes:
        ws.append([])
        for note in notes:
            ws.append([_both(note["en"], note["zh"])])
            ws.cell(row=ws.max_row, column=1).font = Font(italic=True, color="92400E")
            ws.cell(row=ws.max_row, column=1).alignment = Alignment(wrap_text=True, vertical="top")
    force_text_cells(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
