"""PDF 보고서 표(reportlab) 공용 함수: 모든 칸의 글자를 칸 너비에 맞춰 줄바꿈해 칸을 넘치지 않게 한다.

이전 방식은 16~18자 이하 글자를 줄바꿈 없는 일반 문자열로 넣어, 좁은 칸(예: '공식(외피) / 추정(설비)', '냉방 0.4% DB/MCWB')이
옆 칸이나 표 밖으로 넘쳤다(2026-11-24 확인). 한글은 띄어쓰기가 없어도 줄바꿈되도록 wordWrap='CJK' 를 쓴다.
"""
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, Table, TableStyle

HDR = colors.HexColor("#2E6B4F")
PAD = 2.5          # 칸 좌우 여백(pt)


def _styles(font):
    body = ParagraphStyle(f"tb{font}", fontName="Malgun", fontSize=font, leading=font * 1.28, wordWrap="CJK",
                          textColor=colors.HexColor("#222222"))
    head = ParagraphStyle(f"th{font}", parent=body, fontName="MalgunB", textColor=colors.white)
    return body, head


def cell(v, style):
    if isinstance(v, Paragraph) or hasattr(v, "wrap") and not isinstance(v, str):
        return v                                    # 이미 Paragraph·Image 등 흐름 객체
    if v is None:
        return ""
    s = v if isinstance(v, str) else (f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else str(v))
    return Paragraph(escape(s).replace("\n", "<br/>"), style)


def wrap_long_cells(wb):
    """Excel: 칸 너비보다 긴 글자 칸에 줄바꿈을 켜서 옆 칸으로 넘치거나 잘리지 않게 한다(한글은 글자당 약 1.8 너비).
    병합된 칸·수식은 건드리지 않는다."""
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter
    for ws in wb.worksheets:
        merged = {c for rng in ws.merged_cells.ranges for row in ws.iter_rows(min_row=rng.min_row, max_row=rng.max_row,
                                                                              min_col=rng.min_col, max_col=rng.max_col) for c in row}
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if not isinstance(v, str) or v.startswith("=") or c in merged:
                    continue
                w = ws.column_dimensions[get_column_letter(c.column)].width or 8.43
                need = sum(1.8 if ord(ch) > 0x2E80 else 1.0 for ch in v)
                if need > w * 0.95 or "\n" in v:
                    al = c.alignment
                    c.alignment = Alignment(wrap_text=True, vertical="top", horizontal=al.horizontal)
    return wb


def table(data, widths, font=7, header=True, zebra=True):
    """data: 행 목록(첫 행 = 제목줄). widths: 칸 너비(pt). 모든 칸을 줄바꿈 가능한 문단으로 바꾼 Table."""
    body, head = _styles(font)
    rows = [[cell(c, head if (header and i == 0) else body) for c in r] for i, r in enumerate(data)]
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#BBBBBB")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("LEFTPADDING", (0, 0), (-1, -1), PAD), ("RIGHTPADDING", (0, 0), (-1, -1), PAD),
          ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    if header:
        st.append(("BACKGROUND", (0, 0), (-1, 0), HDR))
    if zebra:
        st.append(("ROWBACKGROUNDS", (0, 1 if header else 0), (-1, -1), [colors.white, colors.HexColor("#F3F7F5")]))
    t.setStyle(TableStyle(st))
    return t
