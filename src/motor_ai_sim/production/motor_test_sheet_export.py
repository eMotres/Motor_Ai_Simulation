"""The motor test sheet (``motor_test_sheet``) as files the factory fills in: an Excel workbook and an A4 landscape PDF, English and
Chinese on one sheet, one empty column per motor.  EXPORTS of what the system generates, never an input.  File name by the production
standard ``<Part>_<Motor>_<kind>_<rev>``: Part ``Motor_tests``, kind ``tests``, rev ``rev<production revision>``."""
from __future__ import annotations

import re
from typing import Any, Dict, List

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF_MEDIA_TYPE = "application/pdf"

TITLE = ("Motor tests", "整机测试")
HEAD = [("#", "#"), ("Test", "项目"), ("Method", "方法"), ("Expected", "预期值"), ("Limit", "判定")]
SEND_BACK = ("Send MOTRES: this sheet filled in, the oscilloscope pictures of test 7 and photos of each motor.",
             "请发回：填写好的本表、第 7 项示波器截图、每台电机照片。")
SEND_BACK_NO_EMF = ("Send MOTRES: this sheet filled in and photos of each motor.", "请发回：填写好的本表、每台电机照片。")
SIGN = ("Tester: ______________   Date: ______________   Room temperature: ________ °C   Instruments: ____________________",
        "检验人：______________   日期：______________   室温：________ °C   仪器：____________________")


def _slug(text: Any) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^\w.\-]+", "_", str(text or ""), flags=re.UNICODE)).strip("_")


def file_name(sheet: Dict[str, Any], ext: str) -> str:
    motor = _slug("%s %s" % (sheet.get("die"), sheet.get("config")))
    return "Motor_tests_%s_tests_rev%s.%s" % (motor, _slug(sheet.get("revision")) or "1.0", ext)


def send_back(sheet: Dict[str, Any]) -> tuple:
    """What goes back to MOTRES: the oscilloscope pictures of the back-EMF test under the number it has on this sheet."""
    emf = next((r.get("no") for r in sheet.get("rows") or [] if r.get("key") == "emf"), None)
    if emf is None:
        return SEND_BACK_NO_EMF
    return tuple(t.replace("7", str(emf)) for t in SEND_BACK)


def test_text(row: Dict[str, Any]) -> str:
    """The Test cell: the test, and the production's note on it when there is one."""
    out = _both(row.get("test"))
    if row.get("note"):
        out += "\nNote / 备注: " + str(row["note"])
    return out


def _both(d: Any) -> str:
    if not isinstance(d, dict):
        return str(d or "")
    en, zh = str(d.get("en") or ""), str(d.get("zh") or "")
    return en if (not zh or zh == en) else "%s\n%s" % (en, zh)


def expected_text(row: Dict[str, Any]) -> str:
    """The Expected cell: the value, or the reason it is missing; a stale source is said under it."""
    out = _both(row["missing"]) if row.get("missing") else _both(row.get("expected")) or "-"
    if row.get("stale"):
        out += "\n" + _both(row["stale"])
    return out


def limit_text(row: Dict[str, Any]) -> str:
    return _both(row.get("limit"))


def _header_lines(sheet: Dict[str, Any]) -> List[str]:
    motor = sheet.get("designation") or "%s / %s" % (sheet.get("die"), sheet.get("config"))
    q = sheet.get("quantity") or "—"
    conn = ("delta", "三角形") if str(sheet.get("connection") or "").lower().startswith("d") else ("star", "星形")
    lines = ["%s / %s — %s" % (TITLE[0], TITLE[1], motor),
             "Test every motor and fill in one column per motor. Quantity: %s. %s connection, %s poles. Revision %s (%s)."
             % (q, conn[0].capitalize(), sheet.get("poles") or "—", sheet.get("revision"), sheet.get("generated_at")),
             "每台电机都要测试，每台填写一列。数量：%s 台。%s连接，%s 极。版本 %s（%s）。"
             % (q, conn[1], sheet.get("poles") or "—", sheet.get("revision"), sheet.get("generated_at"))]
    lines += [_both(w).replace("\n", " / ") for w in sheet.get("winding_lines") or []]
    for w in sheet.get("warnings") or []:
        lines.append("! " + _both(w).replace("\n", " / "))
    return lines


def build_workbook(sheet: Dict[str, Any]) -> bytes:
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from motor_ai_sim.spreadsheet_text import force_text_cells

    wb = Workbook()
    ws = wb.active
    ws.title = "Motor tests"
    n = int(sheet.get("motor_columns") or 2)
    widths = [5, 30, 38, 34, 30] + [12] * n
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    for line in _header_lines(sheet):
        ws.append([line])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=(ws.max_row == 1), size=13 if ws.max_row == 1 else 10,
                                                      color="92400E" if line.startswith("!") else None)
    ws.append([])
    head = [h[0] if h[0] == h[1] else "%s / %s" % h for h in HEAD] + ["Motor %d / %d 号" % (i + 1, i + 1) for i in range(n)]
    ws.append(head)
    thin = Side(style="thin", color="555555")
    fill = PatternFill("solid", fgColor="E5E7EB")
    for c in ws[ws.max_row]:
        c.font, c.fill, c.border = Font(bold=True), fill, Border(top=thin, bottom=thin, left=thin, right=thin)
    for r in sheet["rows"]:
        ws.append([r["no"], test_text(r), _both(r["method"]), expected_text(r), limit_text(r)] + [None] * n)
        for c in ws[ws.max_row]:
            c.alignment = Alignment(wrap_text=True, vertical="top")
            c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        if r.get("missing"):
            ws.cell(row=ws.max_row, column=4).font = Font(color="B91C1C")
        elif r.get("stale"):
            ws.cell(row=ws.max_row, column=4).font = Font(color="92400E")
    ws.append([])
    for t in (send_back(sheet), SIGN):
        ws.append(["%s\n%s" % t])
        ws.cell(row=ws.max_row, column=1).alignment = Alignment(wrap_text=True)
    for note in sheet.get("notes") or []:
        ws.append([_both(note).replace("\n", " / ")])
        ws.cell(row=ws.max_row, column=1).font = Font(italic=True, color="555555")
    force_text_cells(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_pdf(sheet: Dict[str, Any]) -> bytes:
    """A4 landscape, ReportLab with the embedded CJK font of the production PDFs (``process_pdf``)."""
    import io
    from xml.sax.saxutils import escape
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from motor_ai_sim.production.process_pdf import _register_cjk_font

    font = _register_cjk_font()
    body = ParagraphStyle("b", fontName=font, fontSize=7.0, leading=8.4)
    red = ParagraphStyle("r", parent=body, textColor=colors.HexColor("#B91C1C"))
    amber = ParagraphStyle("a", parent=body, textColor=colors.HexColor("#92400E"))
    title = ParagraphStyle("t", parent=body, fontSize=13, leading=16)
    # the embedded CJK font has no U+2212: a minus sign would vanish ("T − 20" printed as "T  20")
    p = lambda text, st=body: Paragraph(escape(str(text).replace("\u2212", "-")).replace("\n", "<br/>"), st)     # noqa: E731

    n = int(sheet.get("motor_columns") or 2)
    lines = _header_lines(sheet)
    story = [p(lines[0], title), Spacer(1, 2 * mm)]
    story += [p(x, amber if x.startswith("!") else body) for x in lines[1:]]
    story.append(Spacer(1, 2 * mm))
    data = [[p(h[0] if h[0] == h[1] else "%s\n%s" % h) for h in HEAD] + [p("Motor %d\n%d 号" % (i + 1, i + 1)) for i in range(n)]]
    for r in sheet["rows"]:
        st = red if r.get("missing") else amber if r.get("stale") else body
        data.append([p(r["no"]), p(test_text(r)), p(_both(r["method"])), p(expected_text(r), st), p(limit_text(r))] + [""] * n)
    avail = landscape(A4)[0] - 20 * mm
    fixed = [9 * mm, 45 * mm, 64 * mm, 66 * mm, 45 * mm]
    rest = max(14 * mm, (avail - sum(fixed)) / n)
    t = Table(data, colWidths=fixed + [rest] * n, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#555555")),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E5E7EB")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [t, Spacer(1, 2 * mm), p("%s\n%s" % send_back(sheet)), Spacer(1, 1.5 * mm), p("%s\n%s" % SIGN), Spacer(1, 1.5 * mm)]
    story += [p(_both(x).replace("\n", " / "), amber) for x in sheet.get("notes") or []]
    story.append(p("MOTRES | Rev %s | %s" % (sheet.get("revision"), sheet.get("generated_at"))))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm,
                      bottomMargin=10 * mm, title="Motor tests %s" % (sheet.get("designation") or sheet.get("config"))).build(story)
    return buf.getvalue()
