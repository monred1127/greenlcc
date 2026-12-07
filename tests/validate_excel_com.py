"""Excel COM으로 보고서 수식을 재계산해 프로그램 NPV와 대조 (시스템 Python + pywin32로 실행)."""
import json
import os
import sys

import win32com.client as win32

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
xp = os.path.join(ROOT, "outputs", "_validate.xlsx")
ref = json.load(open(os.path.join(ROOT, "outputs", "_validate_npv.json"), encoding="utf-8"))
xl = win32.DispatchEx("Excel.Application")
xl.Visible = False
xl.DisplayAlerts = False
lines = []
try:
    wb = xl.Workbooks.Open(xp)
    xl.CalculateFull()
    ws = wb.Worksheets("현금흐름")
    used = ws.UsedRange
    nrow = used.Rows.Count
    found = 0
    bad = 0
    for r in range(1, nrow + 1):
        if ws.Cells(r, 1).Value == "NPV":
            f_npv = ws.Cells(r, 2).Value
            p_npv = ws.Cells(r, 8).Value
            irr = ws.Cells(r, 4).Value
            ok = abs(f_npv - p_npv) <= max(1.0, abs(p_npv) * 1e-6)
            found += 1
            bad += 0 if ok else 1
            lines.append(f"| {'✅' if ok else '❌'} | 현금흐름 블록 행{r}: Excel 수식 NPV vs 프로그램 NPV | {f_npv:,.0f} vs {p_npv:,.0f}, IRR {irr} |")
    ws2 = wb.Worksheets("비교표")
    lines.append(f"| {'✅' if bad == 0 and found else '❌'} | Excel 재계산 NPV 일치 블록 수 | {found - bad}/{found} |")
    wb.Close(False)
finally:
    xl.Quit()
open(os.path.join(ROOT, "docs", "_validate_excel.md"), "w", encoding="utf-8").write("\n".join(lines))
print("\n".join(lines[-3:]))
