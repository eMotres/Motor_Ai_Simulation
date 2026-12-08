"""The motor specification table as an Excel file: an EXPORT of what the system generates (never an input), English with the Chinese beside it.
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


def _value(row: Dict[str, Any]) -> Any:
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
    warn = PatternFill("solid", fgColor="FEF3C7")
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 60

    ws.append([_both("Motor specification", "电机规格表")])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([_both("Motor", "电机"), "%s / %s" % (table.get("die"), table.get("config")), "", table.get("designation") or ""])
    ws.append([_both("Revision", "版本"), table.get("revision"), "", _both("Date", "日期") + ": " + str(table.get("generated_at") or "")])
    ws.append([])

    titles = table["block_titles"]
    for key in ("peak", "rated", "data"):
        block = table["blocks"][key]
        t = titles[key]
        duty = block.get("duty") if key != "data" else None
        ws.append([_both(t["en"], t["zh"]), _both("Value", "数值"), _both("Unit", "单位"), _both("Note", "备注")])
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = head
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        notes = []
        if key != "data":
            if duty is None:
                notes.append(_both("no stored duty of this kind", "没有此类已存工况"))
            else:
                notes.append("%s: %s" % (_both("Duty", "工况"), duty["name"]))
                if duty.get("older_build"):
                    notes.append(_both("computed on an older build of this motor", "基于该电机的旧版本计算"))
                if duty.get("low_steps"):
                    notes.append(_both("solved below %d steps per period" % table["min_steps"],
                                       "每周期步数低于 %d" % table["min_steps"]))
        for i, row in enumerate(block["rows"]):
            note = "; ".join(notes) if i == 0 else ""
            if key != "data" and row["key"] in ("power_per_mass_kW_kg", "torque_per_mass_Nm_kg") and table.get("per_mass_basis") == "active":
                note = _both("active parts only (full mass incomplete)", "仅有效部件（整机质量不全）")
            ws.append([_both(row["en"], row["zh"]), _value(row), row["unit"], note])
            if note and i == 0 and (duty or key == "data") and any(s in note for s in ("older build", "below")):
                ws.cell(row=ws.max_row, column=4).fill = warn
            ws.cell(row=ws.max_row, column=2).alignment = Alignment(horizontal="right")
        ws.append([])
    force_text_cells(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
