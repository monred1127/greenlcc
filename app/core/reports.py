"""Excel(수식 포함) 및 PDF 보고서 생성."""
import io
import os
import time

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import building, charts, db, sources
from .energy import ALL_EU, EU_LABEL

HDR = PatternFill("solid", fgColor="2E6B4F")
SUB = PatternFill("solid", fgColor="E8F2EC")
INP = PatternFill("solid", fgColor="FFF6D5")
WF = Font(bold=True, color="FFFFFF")
BF = Font(bold=True)
THIN = Side(style="thin", color="BBBBBB")
SHORT = {"LEED_v5": "LEED v5 BD+C", "LEED_v41": "LEED v4.1 BD+C", "GSEED_2016": "G-SEED 2016", "BREEAM_NL_611": "BREEAM-NL v6.1.1"}


def feasible(R):
    return [o for o in R["options"] if o.get("feasible")]


def _hdr(ws, row, values, fill=HDR, font=WF):
    for j, v in enumerate(values, 1):
        c = ws.cell(row, j, v)
        c.fill, c.font = fill, font
        c.alignment = Alignment(wrap_text=True, vertical="center")


def _widths(ws, widths):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def excel_report(R):
    wb = Workbook()
    inp = R["inputs"]
    cur = R["currency"]
    n = R["lcc_years"]
    opts = feasible(R)
    # 1. 요약
    ws = wb.active
    ws.title = "요약"
    ws["A1"] = "친환경 인증 등급별 초기투자비·생애주기 경제성 분석 보고서"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = R["disclaimer"]
    ws["A2"].alignment = Alignment(wrap_text=True)
    ws.merge_cells("A2:H2")
    ws.row_dimensions[2].height = 45
    info = [("건물명", inp["project"]["name"]), ("위치", db.city(inp["project"]["city_id"])["name"]),
            ("용도", building.USE_LABELS[inp["project"]["use"]]), ("구분", "신축" if inp["project"]["project_type"] == "new" else "기존(리모델링)"),
            ("연면적(m²)", inp["geometry"]["gfa"]), ("분석 모드", R["reliability"]["mode"]),
            ("결과 신뢰도", R["reliability"]["level"]), ("통화", cur), ("작성일", time.strftime("%Y-%m-%d")),
            ("추천 인증·등급", (R["recommendation"] or {}).get("best_label", "-")),
            ("법규 충족 기준안", R["legal_label"]), ("기상데이터", R["weather"]["file"])]
    for k, (a, b) in enumerate(info, 4):
        ws.cell(k, 1, a).font = BF
        ws.cell(k, 2, b)
    _widths(ws, [22, 60, 14, 14, 14, 14, 14, 14])
    # 2. 가정(수식 참조 셀)
    wa = wb.create_sheet("가정")
    _hdr(wa, 1, ["항목", "값", "출처/근거", "상태"])
    ec = R["econ"]
    rows = [("할인율(명목)", ec["discount_rate"], inp["_assumptions"] and "입력/기본값", ""),
            ("물가상승률", ec["inflation"], "입력/기본값", ""),
            ("에너지가격 상승률(선택 시나리오)", ec["escalation_rate"], f"시나리오 {ec['scenario']} - 예측이 아닌 가정", "가정"),
            ("분석기간(년)", n, "", ""),
            ("기준 공사비", inp["cost"]["construction_cost"], "", "")]
    for k, r in enumerate(rows, 2):
        for j, v in enumerate(r, 1):
            wa.cell(k, j, v)
        wa.cell(k, 2).fill = INP
    r0 = len(rows) + 3
    wa.cell(r0, 1, "입력 기본값·가정사항").font = BF
    _hdr(wa, r0 + 1, ["항목", "값", "출처/근거", "상태"])
    for k, a in enumerate(inp["_assumptions"], r0 + 2):
        wa.cell(k, 1, a["항목"]); wa.cell(k, 2, str(a["값"])); wa.cell(k, 3, a["출처/근거"]); wa.cell(k, 4, a["상태"])
    _widths(wa, [36, 18, 90, 16])
    # 3. 입력
    wi = wb.create_sheet("입력")
    _hdr(wi, 1, ["구분", "항목", "값"])
    k = 2
    for sec, d in inp.items():
        if sec.startswith("_") or not isinstance(d, dict):
            continue
        for key, v in d.items():
            wi.cell(k, 1, sec); wi.cell(k, 2, key); wi.cell(k, 3, str(v))
            k += 1
    _widths(wi, [14, 26, 50])
    # 4. 현금흐름(수식)
    wc = wb.create_sheet("현금흐름")
    wc["A1"] = f"인증안별 현금흐름 ({n}년, 연말 기준, 명목). 회색 = 입력값, 나머지 = 수식. 할인율·상승률은 '가정' 시트 참조."
    row = 3
    refs = {}
    for o in opts:
        oi = o["opt_in"]
        cf = o["ind"][n]["cashflow"]
        wc.cell(row, 1, f"{o['scheme_label']} — {o['grade']}").font = Font(bold=True, size=11)
        row += 1
        yr = row
        wc.cell(yr, 1, "연도").font = BF
        wc.cell(yr, 2, "1년차 기준값").font = BF
        for t in range(n + 1):
            wc.cell(yr, 3 + t, t).font = BF
        labels = [("추가 초기투자비", None), ("에너지비용 절감", "esc"), ("상하수도 절감", "inf"), ("추가 유지관리비", "inf"),
                  ("외부 재생에너지 조달", "inf"), ("장비 교체비", "val:replacement"), ("재인증 비용", "val:recert"),
                  ("잔존가치", "val:residual")]
        b1 = {"에너지비용 절감": o["energy_saving"], "상하수도 절감": o["water_saving"], "추가 유지관리비": -o["maint_inc"],
              "외부 재생에너지 조달": -o["green_power"]}
        first = row + 1
        for lab, kind in labels:
            row += 1
            wc.cell(row, 1, lab)
            if lab == "추가 초기투자비":
                c = wc.cell(row, 3, -o["capex_inc"]); c.fill = INP
                for t in range(1, n + 1):
                    wc.cell(row, 3 + t, 0)
            elif kind in ("esc", "inf"):
                c = wc.cell(row, 2, b1[lab]); c.fill = INP
                wc.cell(row, 3, 0)
                ref = "가정!$B$4" if kind == "esc" else "가정!$B$3"
                for t in range(1, n + 1):
                    col = get_column_letter(3 + t)
                    wc.cell(row, 3 + t, f"=$B{row}*(1+{ref})^({col}${yr}-1)")
            else:
                arr = cf[kind.split(":")[1]]
                for t in range(n + 1):
                    c = wc.cell(row, 3 + t, float(arr[t]))
                    c.fill = INP
        last = row
        row += 1
        wc.cell(row, 1, "순현금흐름").font = BF
        net_row = row
        for t in range(n + 1):
            col = get_column_letter(3 + t)
            wc.cell(row, 3 + t, f"=SUM({col}{first}:{col}{last})")
        row += 1
        wc.cell(row, 1, "할인 순현금흐름")
        disc_row = row
        for t in range(n + 1):
            col = get_column_letter(3 + t)
            wc.cell(row, 3 + t, f"={col}{net_row}/(1+가정!$B$2)^{col}${yr}")
        row += 1
        wc.cell(row, 1, "누적 할인 현금흐름")
        for t in range(n + 1):
            col = get_column_letter(3 + t)
            prev = f"+{get_column_letter(2 + t)}{row}" if t else ""
            wc.cell(row, 3 + t, f"={col}{disc_row}{prev}")
        lastcol = get_column_letter(3 + n)
        row += 1
        wc.cell(row, 1, "NPV").font = BF
        wc.cell(row, 2, f"=SUM(C{disc_row}:{lastcol}{disc_row})")
        wc.cell(row, 3, "IRR").font = BF
        wc.cell(row, 4, f"=IFERROR(IRR(C{net_row}:{lastcol}{net_row}),\"n/a\")")
        wc.cell(row, 5, "단순회수(년)").font = BF
        wc.cell(row, 6, f"=IF(D{net_row}>0,-C{first}/D{net_row},\"회수불가\")")
        wc.cell(row, 7, "프로그램 계산 NPV").font = BF
        wc.cell(row, 8, o["ind"][n]["npv"])
        refs[(o["scheme"], o["grade"])] = (f"'현금흐름'!B{row}", f"'현금흐름'!D{row}", f"'현금흐름'!F{row}")
        row += 3
    _widths(wc, [24, 16] + [13] * (n + 1))
    # 5. 비교표
    wcmp = wb.create_sheet("비교표", 1)
    head = ["인증제도", "목표 등급", "점수(최종)", "기준점수", "달성", f"추가 초기투자비({cur})", f"전체 초기투자비({cur})",
            f"연간 에너지비용({cur})", f"연간 에너지 절감액({cur})", f"연간 추가 유지관리비({cur})", "에너지 절감률(%)",
            "EUI(kWh/m²·년)", "CO2(tCO2/년)", "단순회수(년, 수식)", f"NPV {n}년(수식)", "IRR(수식)",
            f"LCC 10년", f"LCC 20년", f"LCC 30년", "취득 가능성", "추천점수", "설계 조합"]
    _hdr(wcmp, 1, head)
    r = 2
    for o in R["options"]:
        if not o.get("feasible"):
            wcmp.cell(r, 1, o["scheme_label"]); wcmp.cell(r, 2, o["grade"]); wcmp.cell(r, 4, o["min"])
            wcmp.cell(r, 5, "적용불가/달성불가"); wcmp.cell(r, 22, "; ".join(o.get("reasons", [])))
            r += 1
            continue
        npv_ref, irr_ref, pb_ref = refs[(o["scheme"], o["grade"])]
        vals = [o["scheme_label"], o["grade"], round(o["score_final"], 2), o["min"], "예" if o["achieved_final"] else "검토필요",
                o["capex_inc"], o["capex_total"], o["energy_cost"], o["energy_saving"], o["maint_inc"], o["saving_pct"],
                o["eui"], o["co2_t"], f"={pb_ref}", f"={npv_ref}", f"={irr_ref}", o["ind"][10]["lcc"], o["ind"][20]["lcc"],
                o["ind"][30]["lcc"], round(o["feasibility"], 2), round(o.get("rec_score", 0), 3), o["design_label"]]
        for j, v in enumerate(vals, 1):
            c = wcmp.cell(r, j, v)
            if isinstance(v, float) and j not in (3, 11, 12, 20, 21):
                c.number_format = "#,##0"
        r += 1
    _widths(wcmp, [34, 16, 10, 9, 10] + [16] * 15 + [10, 10, 70])
    # 6. 투자비 내역(수식)
    wv = wb.create_sheet("투자비내역")
    _hdr(wv, 1, ["인증제도", "등급", "구분", "항목", "물량", "단위", f"단가({cur})", f"금액({cur})", "비고"])
    r = 2
    for o in opts:
        for (nm, qty, unit, price, amt) in o["measure_rows"]:
            wv.append([o["scheme_label"], o["grade"], "설계개선(에너지·물)", nm, qty, unit, price, None, "추정 단가(검토 필요)"])
            wv.cell(r, 8, f"=E{r}*G{r}")
            r += 1
        for m in o["measures"]:
            for nm, cst in m["items"]:
                wv.append([o["scheme_label"], o["grade"], f"비에너지 항목 {m['id']} ({m['pts']}점)", nm, None, None, None, cst, m.get("status", "")])
                r += 1
        for nm, cst in o["prereq_rows"]:
            wv.append([o["scheme_label"], o["grade"], "필수조건", nm, None, None, None, cst, ""])
            r += 1
        for nm, cst in o["fee_rows"]:
            wv.append([o["scheme_label"], o["grade"], "인증 절차", nm, None, None, None, cst, "추정"])
            r += 1
        legal_part = o["capex_breakdown"]["설계개선(에너지·물)"] - sum(x[4] for x in o["measure_rows"])
        wv.append([o["scheme_label"], o["grade"], "법규 기준안 공제", "법규 충족 기준안에 이미 포함된 설계개선 비용(-)", None, None, None,
                   legal_part, "인증 미취득 시에도 법규상 필요한 비용은 증액분에서 제외"])
        r += 1
    for row_ in wv.iter_rows(min_row=2, min_col=5, max_col=8):
        for c in row_:
            c.number_format = "#,##0.0" if c.column == 5 else "#,##0"
    _widths(wv, [32, 14, 26, 46, 10, 9, 13, 16, 26])
    # 7. 에너지
    we = wb.create_sheet("에너지")
    _hdr(we, 1, ["설계안", "용도", "연간(kWh)"] + [f"{m}월" for m in range(1, 13)])
    r = 2
    for lab, f in [("사용자 기준설계", R["user_baseline"]), ("법규 충족 기준안", R["legal_baseline"])] + \
                  [(f"{o['scheme_label']} {o['grade']}", o["final"]) for o in opts]:
        mon = f["summary"]["monthly"]
        for k in ALL_EU + ["pv"]:
            if mon[k].sum() > 0:
                we.append([lab, EU_LABEL.get(k, "태양광 발전"), float(mon[k].sum())] + [float(x) for x in mon[k]])
                r += 1
    _widths(we, [40, 18, 14] + [11] * 12)
    # 8. 점수
    wsx = wb.create_sheet("인증점수")
    _hdr(wsx, 1, ["인증제도", "등급", "항목 ID", "구분", "점수", "비고"])
    for o in opts:
        for cid, p in o["energy_credit_pts"].items():
            wsx.append([o["scheme_label"], o["grade"], cid, "에너지·물 성능 연계(시뮬레이션)", round(p, 2), ""])
        for cid, p in o["site_credit_pts"].items():
            wsx.append([o["scheme_label"], o["grade"], cid, "입지 조건(사용자 입지수준 비율)", p, "검토 필요"])
        for m in o["measures"]:
            wsx.append([o["scheme_label"], o["grade"], m["id"], f"비에너지 이행 항목: {m['name']}", m["pts"], m.get("status", "")])
    _widths(wsx, [34, 16, 10, 50, 8, 16])
    # 9. 법규
    wr = wb.create_sheet("법규검토")
    _hdr(wr, 1, ["설계안", "구분", "항목", "값", "기준", "판정"])
    for x in R["regulations"]:
        wr.append([x["설계안"], x["구분"], x["항목"], x["값"], x["기준"], x["판정"]])
    for x in R["legal_rules"]:
        wr.append(["(적용 규정)", "", x])
    _widths(wr, [22, 12, 36, 30, 40, 16])
    # 10. 출처
    wsrc = wb.create_sheet("근거자료")
    _hdr(wsrc, 1, ["분류", "자료", "출처/URL", "기준일", "상태"])
    for s in sources.collect(R):
        wsrc.append([s["분류"], s["자료"], s["출처"], s.get("기준일", ""), s["상태"]])
    _widths(wsrc, [16, 46, 100, 12, 24])
    # 10-1. 불확실성·검증
    wu = wb.create_sheet("불확실성·검증")
    unc = R.get("uncertainty")
    if unc:
        wu.append(["기준설계 EUI P10", unc["eui_p10"]]); wu.append(["기준설계 EUI P50", unc["eui_p50"]]); wu.append(["기준설계 EUI P90", unc["eui_p90"]])
        wu.append(["에너지비용 P10/P90 (기준 대비 배율)", unc["cost_rel_p10"], unc["cost_rel_p90"]])
        me_ = unc.get("model_error") or {}
        if me_:
            wu.append(["실제 건물 검증 EUI MAPE(%)", me_.get("MAPE_%"), "평균편향(%)", me_.get("MBE_%"), "n", me_.get("n")])
        wu.append([])
        _hdr(wu, wu.max_row + 1, ["입력", "순위상관(EUI)", "기본값 적용"])
        for c in unc["contrib"]:
            wu.append([c["입력"], c["순위상관"], "예" if c["기본값 적용"] else ""])
        wu.append([unc["note"]])
    cal = R.get("calibration")
    if cal:
        wu.append([]); wu.append(["실측 보정(ASHRAE Guideline 14)", cal["after"]["criterion"]])
        wu.append(["보정 전 NMBE%", cal["before"]["NMBE_%"], "CV(RMSE)%", cal["before"]["CVRMSE_%"]])
        wu.append(["보정 후 NMBE%", cal["after"]["NMBE_%"], "CV(RMSE)%", cal["after"]["CVRMSE_%"]])
        for k, v in cal["params"].items():
            wu.append([k, v])
    _widths(wu, [38, 16, 14, 14, 10, 10])
    # 11. 해석 로그
    wl = wb.create_sheet("해석로그")
    _hdr(wl, 1, ["설계안", "성공", "경고 수", "Severe/Fatal", "소요(초)", "실행 폴더", "오류"])
    for lg in R["eplus_logs"]:
        wl.append([lg.get("design"), lg.get("ok"), lg.get("warnings"), lg.get("severe"), lg.get("elapsed_s"), lg.get("run_dir"),
                   " | ".join(lg.get("errors", [])[-3:])])
    for x in R["log"]:
        wl.append([x["t"], x["level"], x["msg"]])
    from .pdftable import wrap_long_cells
    wrap_long_cells(wb)          # 긴 글자 칸 줄바꿈(칸 넘침 방지)
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


# ---------------------------------------------------------------- PDF
def pdf_report(R):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    reg = r"C:\Windows\Fonts\malgun.ttf"
    bold = r"C:\Windows\Fonts\malgunbd.ttf"
    if "Malgun" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Malgun", reg))
        pdfmetrics.registerFont(TTFont("MalgunB", bold if os.path.exists(bold) else reg))
    ss = getSampleStyleSheet()
    P = ParagraphStyle("p", parent=ss["Normal"], fontName="Malgun", fontSize=8.5, leading=12)
    S = ParagraphStyle("s", parent=P, fontSize=7, leading=9.5, textColor=colors.HexColor("#555555"))
    H1 = ParagraphStyle("h1", parent=P, fontName="MalgunB", fontSize=16, leading=22, spaceAfter=6, textColor=colors.HexColor("#1B4D3E"))
    H2 = ParagraphStyle("h2", parent=P, fontName="MalgunB", fontSize=11.5, leading=16, spaceBefore=8, spaceAfter=4, textColor=colors.HexColor("#1B4D3E"))
    inp = R["inputs"]
    sym = R["symbol"]
    n = R["lcc_years"]
    opts = feasible(R)
    ub, lb = R["user_baseline"], R["legal_baseline"]
    gfa = inp["geometry"]["gfa"]

    def money(v):
        return f"{sym}{v:,.0f}"

    def tbl(data, widths, font=7):
        from .pdftable import table          # 모든 칸 줄바꿈(칸 넘침 방지)
        return table(data, widths, font)

    def para_cells(rows):
        return rows                          # tbl 이 모든 칸을 줄바꿈 문단으로 바꾼다

    story = []
    story.append(Paragraph("친환경 인증 등급별 초기투자비 및 생애주기 경제성 검토 보고서", H1))
    story.append(Paragraph(f"{inp['project']['name']} · {db.city(inp['project']['city_id'])['name']} · "
                           f"{building.USE_LABELS[inp['project']['use']]} · 연면적 {gfa:,.0f} m² · 작성일 {time.strftime('%Y-%m-%d')}", P))
    story.append(Spacer(1, 4))
    story.append(Paragraph("<b>※ " + R["disclaimer"] + "</b>", S))
    rec = R["recommendation"]
    story.append(Paragraph("1. 검토 결과 요약", H2))
    if rec:
        best = next(o for o in opts if f"{o['scheme']}|{o['grade']}" == rec["best"])
        i = best["ind"][n]
        story.append(Paragraph(
            f"경제성 종합평가 결과 <b>{rec['best_label']}</b> 이(가) 가장 유리한 것으로 검토되었습니다. "
            f"법규 충족 기준안 대비 추가 초기투자비 {money(best['capex_inc'])}(기준 공사비의 {best['capex_inc'] / inp['cost']['construction_cost'] * 100:.1f}%), "
            f"연간 에너지 절감액 {money(best['energy_saving'])}, 단순 회수기간 {i['simple_payback']:.1f}년, "
            f"{n}년 NPV {money(i['npv'])}, {n}년 LCC 절감 {money(i['lcc_saving'])} 입니다. "
            f"초기투자비 증가액 대비 {n}년 운영비 절감 현재가치가 {'더 큽니다' if i['npv'] > 0 else '작습니다'}.", P))
        story.append(Paragraph("기준별 최적안: " + "; ".join(f"{k}: {v}" for k, v in rec["by_criterion"].items()), S))
    story.append(Paragraph(f"결과 신뢰도: <b>{R['reliability']['level']}</b> ({R['reliability']['mode']}). {R['reliability']['advice']}", S))
    unc = R.get("uncertainty")
    if unc:
        me_ = unc.get("model_error") or {}
        story.append(Paragraph(
            f"<b>불확실성</b>: 기준설계 EUI P10 {unc['eui_p10']:.0f} / P50 {unc['eui_p50']:.0f} / P90 {unc['eui_p90']:.0f} kWh/m²·년, "
            f"에너지비용 {unc['cost_rel_p10']*100-100:+.0f}%~{unc['cost_rel_p90']*100-100:+.0f}% (입력 기본값 의존도 반영 몬테카를로). "
            + (f"실제 건물 검증에서 본 해석모드의 EUI 평균절대오차율 {me_.get('MAPE_%', 0):.0f}%, 평균편향 {me_.get('MBE_%', 0):+.0f}%(n={me_.get('n')}). " if me_ else "")
            + "주요 영향 입력: " + ", ".join(f"{c['입력']}{'(기본값)' if c['기본값 적용'] else ''}" for c in unc["contrib"][:3]), S))
    cal = R.get("calibration")
    if cal:
        story.append(Paragraph(f"<b>실측 보정(ASHRAE Guideline 14)</b>: 보정 전 NMBE {cal['before']['NMBE_%']:+.1f}%·CV(RMSE) {cal['before']['CVRMSE_%']:.1f}% → "
                               f"보정 후 {cal['after']['NMBE_%']:+.1f}%·{cal['after']['CVRMSE_%']:.1f}%. {cal['after']['criterion']}", S))
    # 비교표
    story.append(Paragraph("2. 인증제도·등급별 비교", H2))
    data = [["인증", "등급", "점수/기준", "추가투자비", "연간절감", "회수(년)", f"NPV{n}", f"LCC{n}", "가능성"]]
    done_na = set()
    for o in R["options"]:
        if not o.get("feasible"):
            if o.get("applicable") is False:
                if o["scheme"] in done_na:
                    continue
                done_na.add(o["scheme"])
                cs = ", ".join(db.schemes()[o["scheme"]]["countries"])
                data.append([SHORT.get(o["scheme"], o["scheme"]), "전 등급", "적용 불가", f"{cs} 소재", "건축물 대상", "", "", "", ""])
            else:
                data.append([SHORT.get(o["scheme"], o["scheme"]), o["grade"], f"-/{o['min']}", Paragraph("달성 불가: " + "; ".join(o.get("reasons", []))[:110], S), "", "", "", "", ""])
            continue
        i = o["ind"][n]
        pb = f"{i['simple_payback']:.1f}" if np.isfinite(i["simple_payback"]) else "회수불가"
        data.append([SHORT.get(o["scheme"], o["scheme"]), o["grade"], f"{o['score_final']:.1f}/{o['min']}", money(o["capex_inc"]),
                     money(o["energy_saving"]), pb, money(i["npv"]), money(i["lcc"]), f"{o['feasibility']:.2f}"])
    story.append(tbl(data, [38 * mm, 22 * mm, 17 * mm, 24 * mm, 20 * mm, 13 * mm, 22 * mm, 24 * mm, 12 * mm], 6.5))
    story.append(Paragraph("추가투자비는 '법규 충족 기준안' 대비 증액분(설계개선 + 비에너지 인증항목 + 필수조건 + 인증 수수료·컨설팅). "
                           "취득 가능성은 점수 여유·입지항목 의존도·해석모드 기반 휴리스틱 지표(0~1)이며 확률이 아닙니다.", S))
    # 설계 조건
    story.append(Paragraph("3. 설계 조건 및 기준설계안", H2))
    d = R["base_design"]
    cond = [["항목", "사용자 입력 기준설계", "법규 충족 기준안"],
            ["외벽/지붕/창호 U (W/m²K)", f"{d['wall_u']:.3f} / {d['roof_u']:.3f} / {d['win_u']:.2f}", R["legal_label"][:60]],
            ["SHGC / WWR / n50", f"{d['shgc']:.2f} / {inp['geometry']['wwr']:.2f} / {d['n50']:.1f}", ""],
            ["난방 / 냉방", f"{building.HEAT_TYPES[d['heat_type']]} ({d['heat_eff']}) / COP {d['cool_cop']:.2f}", ""],
            ["LPD / EPD (W/m²)", f"{d['lpd']:.1f} / {d['epd']:.1f}", ""],
            ["EUI (kWh/m²·년)", f"{ub['site_kwh'] / gfa:.1f}", f"{lb['site_kwh'] / gfa:.1f}"],
            ["연간 에너지비용", money(ub["energy_cost"]), money(lb["energy_cost"])],
            ["CO2 (tCO2/년)", f"{ub['co2_t']:.0f}", f"{lb['co2_t']:.0f}"],
            ["적용 요금제", ub["bill"]["tariff"][:40], ""]]
    story.append(tbl(para_cells(cond), [45 * mm, 70 * mm, 70 * mm]))
    for x in R["legal_rules"]:
        story.append(Paragraph("· " + x, S))
    # 그래프
    story.append(PageBreak())
    story.append(Paragraph("4. 비교 그래프", H2))
    W = 180 * mm
    for img, h in ((charts.bar_capex(opts, sym), 72), (charts.bar_energy(opts, lb, gfa), 72), (charts.bar_opex(opts, lb, sym), 72)):
        story.append(Image(img, width=W, height=h * mm))
    story.append(PageBreak())
    for img, h in ((charts.line_cum(opts, n, sym), 76), (charts.bar_lcc(opts, None, sym), 76), (charts.sens(opts, sym), 72)):
        story.append(Image(img, width=W, height=h * mm))
    story.append(PageBreak())
    story.append(Image(charts.scatter(opts, n, sym), width=140 * mm, height=80 * mm))
    if rec:
        story.append(Image(charts.monthly(lb, best["final"]), width=W, height=68 * mm))
        story.append(Paragraph(f"5. 추천안 상세: {rec['best_label']}", H2))
        story.append(Paragraph("설계 조합: " + best["design_label"], P))
        seq = [["순서", "적용 기술", f"추가비용", "연간 절감", f"{n}년 순절감 현재가치", "효과/비용"]]
        for s in best["sequence"]:
            seq.append([s["step"], s["measure"], money(s["capex_add"]), money(s["annual_saving"]), money(s["pv_saving"]),
                        f"{s['ratio']:.2f}" if abs(s["ratio"]) < 1e8 else "-"])
        story.append(Paragraph("우선 적용 기술(비용 대비 효과 순, 각 단계는 이전 단계 적용 상태에서 재계산 → 중복 절감 없음)", S))
        story.append(tbl(seq, [12 * mm, 60 * mm, 26 * mm, 26 * mm, 32 * mm, 18 * mm]))
        story.append(Spacer(1, 4))
        cb = [["구분", "금액"]] + [[k, money(v)] for k, v in best["capex_breakdown"].items()]
        story.append(tbl(cb, [70 * mm, 40 * mm]))
        mrows = [["항목", "점수", "비용"]] + [[Paragraph(f"{m['id']} {m['name']}", S), m["pts"], money(m["capex"])] for m in best["measures"]]
        story.append(Paragraph("비에너지 인증항목(최소비용 조합)", S))
        story.append(tbl(mrows, [110 * mm, 15 * mm, 30 * mm]))
    # 법규
    story.append(PageBreak())
    story.append(Paragraph("6. 법적 의무사항 검토 (자발적 인증과 별도)", H2))
    rr = [["설계안", "항목", "값", "기준", "판정"]] + [[x["설계안"], x["항목"], x["값"], x["기준"], x["판정"]] for x in R["regulations"]]
    story.append(tbl(para_cells(rr), [28 * mm, 42 * mm, 38 * mm, 52 * mm, 20 * mm], 6.5))
    story.append(Paragraph("7. 분석 가정·산식", H2))
    ec = R["econ"]
    story.append(Paragraph(f"할인율 {ec['discount_rate'] * 100:.1f}%, 물가상승률 {ec['inflation'] * 100:.1f}%, 에너지가격 상승률 {ec['escalation_rate'] * 100:.1f}%/년(시나리오: {ec['scenario']}, 예측 아님), 분석기간 10·20·30년.", P))
    for line in ["NPV = −추가투자비 + Σ(에너지절감 + 물절감 − 추가유지관리 − 교체비 − 재생에너지 조달 − 재인증)/(1+r)^t + 잔존가치/(1+r)^N",
                 "LCC = 기준 공사비 + 추가투자비 + Σ(에너지비 + 물값 + 추가 유지관리 + 교체 + 조달 + 재인증)/(1+r)^t − 잔존가치/(1+r)^N (일반 유지관리비는 대안 간 동일하여 제외)",
                 "단순회수기간 = 추가투자비 / 1년차 순절감액, 할인회수기간 = 누적 할인현금흐름 ≥ 0 시점",
                 "에너지 절감은 각 설계안을 하나의 조합으로 동시 계산(열부하→설비→요금)하여 상호작용·중복 절감을 반영"]:
        story.append(Paragraph("· " + line, S))
    story.append(Paragraph("주요 기본값·가정", S))
    aa = [["항목", "값", "출처/근거", "상태"]] + [[a["항목"], str(a["값"])[:20], Paragraph(str(a["출처/근거"])[:160], S), a["상태"]] for a in inp["_assumptions"][:40]]
    story.append(tbl(aa, [40 * mm, 22 * mm, 100 * mm, 18 * mm], 6))
    story.append(Paragraph("8. 근거자료 및 한계", H2))
    src = [["분류", "자료", "상태"]] + [[s["분류"], Paragraph(s["자료"] + " — " + s["출처"][:150], S), s["상태"]] for s in sources.collect(R)]
    story.append(tbl(src, [24 * mm, 130 * mm, 26 * mm], 6))
    for x in sources.LIMITATIONS:
        story.append(Paragraph("· " + x, S))
    bio = io.BytesIO()

    def footer(c, doc):
        c.saveState()
        c.setFont("Malgun", 6.5)
        c.setFillColor(colors.HexColor("#777777"))
        c.drawString(15 * mm, 8 * mm, "GreenLCC 사전검토 보고서 — 인증 최종 여부는 인증기관 심사로 결정됩니다.")
        c.drawRightString(195 * mm, 8 * mm, f"{doc.page}")
        c.restoreState()

    doc = SimpleDocTemplate(bio, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title="친환경 인증 경제성 검토 보고서")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return bio.getvalue()
