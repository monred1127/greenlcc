"""설계 검토 보고서(Excel·PDF): 부지·기후·기준 설계안·법규 검토·설계 대안 비교·최적화 결과·계산 근거."""
import io
import os
import time

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import building, climate, codecheck, db, design, sources, weather

HDR_FILL = PatternFill("solid", fgColor="2E6B4F")
NOTE = ("본 보고서는 건축 기획·초기설계 단계의 의사결정 지원용 검토 결과입니다. 법규 판정은 인허가 결과를 보장하지 않으며, 공사비·단가의 상당 부분은 추정값입니다. "
        "에너지 해석은 EnergyPlus(IdealLoads 부하 + 설비 후처리) 또는 간편 추정모델 결과로, 실제 사용량과 차이가 날 수 있습니다.")


def _ind(c, n):
    return c["ind"].get(n) or c["ind"].get(str(n))


def _sheet(wb, title, header, rows, widths=None):
    ws = wb.create_sheet(title[:31])
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), HDR_FILL, Alignment(wrap_text=True, vertical="center")
    for r in rows:
        ws.append(list(r))
    for i, w in enumerate(widths or [18] * len(header), 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    return ws


def collect(inp, base, alts, site=None, opt=None, cfd=None):
    """화면 상태 → 보고서용 자료 묶음. cfd: {'outdoor','indoor','verify','extra'} (화면 7 결과, 없으면 생략)."""
    ci = building.complete_inputs(inp)
    wx = weather.load(weather.resolve_epw(ci["project"])[0])
    ds = climate.design_summary(wx)
    codes = codecheck.applicable_codes(ci["project"]["country"], ci["project"]["use"], site)
    chk = codecheck.check(ci, base, site, inp.get("site", {}).get("zoning")) if base else []
    return {"ci": ci, "ds": ds, "codes": codes, "check": chk, "base": base, "alts": alts or {}, "site": site, "opt": opt, "wx": wx,
            "cfd": {k: v for k, v in (cfd or {}).items() if v}}


# ------------------------------------------------------------------ CFD(화면 7) 표
def _pair_rows(label, pair):
    rows = []
    for kind, nm in (("cool", "냉방"), ("heat", "난방")):
        r = (pair or {}).get(kind) or {}
        m, s = r.get("metrics") or {}, r.get("spec") or {}
        if not m.get("ok"):
            continue
        j = r.get("judge") or {}
        cv = r.get("convergence") or {}
        bal = m.get("balance") or {}
        rows.append((label, nm, s.get("zone"), f"{s.get('azimuth', 0):.0f}°", s.get("supply_label"), round(m["t_mean"], 1), round(m["mrt_mean"], 1),
                     round(m["pmv_mean"], 2), round(m["pmv_ok_area_pct"], 0), round(m["dr_max"], 0), round(m["dt_v_max"], 1),
                     None if m.get("vent_eff") is None else round(m["vent_eff"], 2), round(m["adpi"], 0),
                     None if not bal else round(bal["error_pct"], 1), "수렴" if cv.get("ok") else "미수렴(평균장)",
                     "통과" if j.get("ok") else "; ".join(j.get("reasons", []))))
    return rows


PAIR_HDR = ["설계안", "계절", "대표 존", "외벽 방위", "급기 방식", "평균 기온 °C", "평균복사 °C", "평균 PMV", "PMV±0.5 면적 %", "DR 최대 %",
            "수직 온도차 K", "공기교환지수", "ADPI %", "열수지 오차 %", "수렴", "판정"]


def cfd_sheets(wb, D, sym):
    C = D.get("cfd") or {}
    o = C.get("outdoor")
    if o and o.get("ok"):
        rows = []
        for wd, it in sorted(o["per_dir"].items()):
            for f in it.get("facades", []):
                rows.append((f"{float(wd):.0f}°", round(f["azimuth"]), round(f["length"], 1), None if f["cp_mean"] is None else round(f["cp_mean"], 3),
                             None if f["cp_min"] is None else round(f["cp_min"], 3), None if f["cp_max"] is None else round(f["cp_max"], 3),
                             None if it.get("roof_cp") is None else round(it["roof_cp"], 3), it.get("cells"), round(it["meta"]["blockage_pct"], 2),
                             "수렴" if (it.get("convergence") or {}).get("ok") else "미수렴"))
        _sheet(wb, "CFD 실외 풍압계수", ["풍향", "외벽 방위 °", "외벽 길이 m", "Cp 평균", "Cp 최소", "Cp 최대", "지붕 Cp", "셀 수", "폐색률 %", "수렴"], rows,
               [8, 10, 10, 10, 10, 10, 10, 12, 10, 10])
        c = o["comfort"]
        from .cfd_outdoor import LAWSON
        rows = [(f"{k} {lab}", round(c["share_pct"][k], 1)) for th, k, lab in LAWSON]
        rows += [("안전 위험(15 m/s 연 0.022% 초과) 면적", round(c["unsafe_pct"], 1)), ("해석 풍향 대표 시간 %", round(c["covered_pct"], 1)),
                 ("풍향 빈도 가중 최대 ΔCp", round(o["dcp_weighted"], 3)), ("자연환기 가능 시간/년 (" + o["natvent"]["criteria"] + ")", o["natvent"]["hours"]),
                 ("지면 거칠기 z0 m", o["z0"]), ("주변 건물(OSM) 수", o.get("n_surround_total", 0))]
        _sheet(wb, "CFD 실외 풍쾌적", ["항목(Lawson 등급 면적 %)", "값"], rows, [60, 16])
    rows = []
    if C.get("indoor"):
        rows += _pair_rows("현재 설계", C["indoor"])
    V = C.get("verify")
    if V:
        for cd in V["candidates"]:
            rows += _pair_rows(f"후보 {cd['rank']}" + (" ★최종" if cd["idx"] == V.get("final_idx") else ""), cd["cfd"])
    if rows:
        _sheet(wb, "CFD 실내 쾌적", PAIR_HDR, rows, [16, 8, 12, 10, 26, 10, 10, 10, 12, 10, 12, 12, 10, 12, 14, 60])
    if V:
        _sheet(wb, "CFD 후보 검증", ["순위", "구분", "조합", f"추가 투자 {sym}", f"순절감 {sym}/년", "절감률 %", f"20년 LCC 증감 {sym}", "쾌적 판정",
                                   "개선 방향", "최종 제안"],
               [(cd["rank"], cd.get("kind", "상위"), cd["label"], round(cd["capex_inc"]), round(cd["saving"]), round(cd["save_pct"], 1), round(cd["lcc20_inc"]),
                 "통과" if cd["cfd"].get("pass") else "; ".join(cd["cfd"].get("reasons", [])),
                 "; ".join(dict.fromkeys(h for k in ("cool", "heat") for h in ((cd["cfd"].get(k) or {}).get("judge") or {}).get("hints", []))),
                 "★ 최종" if cd["idx"] == V.get("final_idx") else ("조건부" if cd["idx"] == V.get("conditional_idx") else ""))
                for cd in V["candidates"]], [6, 14, 70, 16, 16, 10, 18, 70, 70, 10])
    X = C.get("extra")
    if X and X.get("measures"):
        rows = []
        for m in X["measures"]:
            e20 = (m.get("econ") or {}).get(20) or (m.get("econ") or {}).get("20") or {}
            rows.append((m["name"], None if m.get("capex") is None else round(m["capex"]), None if m.get("saving") is None else round(m["saving"]),
                         None if m.get("kwh_saving") is None else round(m["kwh_saving"]), e20.get("simple_payback") and round(e20["simple_payback"], 1),
                         e20.get("npv") and round(e20["npv"]), m.get("comfort_note", "미확인"), "제안" if m.get("recommend") else "보류", m.get("desc", "")))
        _sheet(wb, "CFD 추가 절약안", ["절약안", f"추가 투자 {sym}", f"연간 순절감 {sym}", "에너지 절감 kWh/년", "단순 회수(년)", f"20년 NPV {sym}", "쾌적 확인(CFD)", "제안", "내용"],
               rows, [40, 16, 16, 16, 12, 16, 50, 8, 90])


def climate_rows(ds):
    h, c, e = ds["heating"], ds["cooling"], ds["extremes"]
    f = lambda v, d=1: "-" if v is None else round(v, d)
    rows = [("난방", "건구온도 99.6%", f(h.get("db996")), "°C"), ("난방", "건구온도 99%", f(h.get("db990")), "°C"),
            ("난방", "노점 99.6% / 절대습도", f"{f(h.get('dp996'))} / {f(h.get('hr996'))}", "°C / g/kg"), ("난방", "최한월", h.get("coldest_month"), "월")]
    for tag, lab in (("004", "0.4%"), ("010", "1%"), ("020", "2%")):
        p = ds["cooling_points"].get(lab, {})
        rows += [("냉방", f"건구 {lab} / 동시 습구(MCWB)", f"{f(c.get('db' + tag))} / {f(c.get('mcwb_db' + tag))}", "°C"),
                 ("냉방", f"  └ 상대습도 / 절대습도 / 엔탈피 ({lab})", f"{f(p.get('rh'), 0)} / {f(p.get('w_g_kg'))} / {f(p.get('h_kj_kg'))}", "% / g/kg / kJ/kg"),
                 ("냉방", f"습구 {lab} / 동시 건구", f"{f(c.get('wb' + tag))} / {f(c.get('mcdb_wb' + tag))}", "°C"),
                 ("냉방", f"노점 {lab} / 절대습도", f"{f(c.get('dp' + tag))} / {f(c.get('hr_dp' + tag))}", "°C / g/kg"),
                 ("냉방", f"엔탈피 {lab}", f(c.get("enth" + tag)), "kJ/kg")]
    rows += [("냉방", "최난월 / 일교차", f"{c.get('hottest_month')} / {f(c.get('db_range'))}", "월 / K"),
             ("풍속", "난방 99.6% 동시 풍속·주풍향", f"{f(h.get('mcws_db996'))} / {f(h.get('pcwd_db996'), 0)}", "m/s / °"),
             ("풍속", "냉방 0.4% 동시 풍속·주풍향", f"{f(c.get('mcws_db004'))} / {f(c.get('pcwd_db004'), 0)}", "m/s / °")]
    for n in (5, 10, 20, 50):
        rows.append(("극한기온", f"N={n}년 최저 / 최고 건구", f"{f(e.get(f'db_min_n{n}'))} / {f(e.get(f'db_max_n{n}'))}", "°C"))
    rows += [("기후지표", "HDD18.3 / CDD10 / CDD18.3", f"{ds['hdd18']:.0f} / {ds['cdd10']:.0f} / {ds['cdd18']:.0f}", "K·일"),
             ("기후지표", "연평균 기온 / 상대습도", f"{ds['annual_mean_t']:.1f} / {ds['annual_mean_rh']:.0f}", "°C / %")]
    return rows


def excel(D):
    ci, base, alts, site, ds = D["ci"], D["base"], D["alts"], D["site"], D["ds"]
    pj, g = ci["project"], ci["geometry"]
    sym = db.CURRENCY_SYMBOL[pj["country"]]
    wb = Workbook()
    ws = wb.active
    ws.title = "요약"
    ws["A1"] = "건축물 초기설계 에너지·경제성 검토 보고서"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = NOTE
    ws["A2"].alignment = Alignment(wrap_text=True)
    ws.merge_cells("A2:D2")
    ws.row_dimensions[2].height = 60
    info = [("프로젝트", pj["name"]), ("위치", db.city(pj["city_id"])["name"]), ("국가", pj["country"]),
            ("좌표(위도, 경도)", f"{site['lat']:.5f}, {site['lon']:.5f}" if site else "-"), ("표고(추정)", f"{site.get('elevation')} m" if site else "-"),
            ("지역·기후대", f"{pj.get('climate_zone')}" + (f" / ASHRAE {site.get('ashrae_cz')}" if site else "")),
            ("기상 관측소", f"{ds['station']} (WMO {ds['wmo']})"), ("기상자료 파일", os.path.basename(D["wx"].path)), ("설계조건 출처", ds["source"]),
            ("용도", building.USE_LABELS[pj["use"]]), ("연면적 m²", g["gfa"]), ("층수 / 층고 m", f"{g['floors']} / {g['floor_height']}"),
            ("평면 형태 / 방향", f"{g.get('shape')} / {g.get('orientation')}°"), ("대지면적 m²", g.get("site_area")), ("해석 방식", base["source"] if base else "-"),
            ("작성일", time.strftime("%Y-%m-%d"))]
    for i, (a, b) in enumerate(info, 4):
        ws.cell(i, 1, a).font = Font(bold=True)
        ws.cell(i, 2, b)
    r0 = len(info) + 5
    if base:
        L = design.lcc_alone(base)
        ws.cell(r0, 1, "기준 설계안 핵심 결과").font = Font(bold=True, size=12)
        kp = [("연간 총에너지 EUI (kWh/m²)", base["annual"]["eui"]), ("난방 요구량 (kWh/m²)", base["thermal"]["heat_kwh_m2"]), ("냉방 요구량 (kWh/m²)", base["thermal"]["cool_kwh_m2"]),
              ("연간 전력 (kWh)", base["annual"]["elec_kwh"]), ("연간 가스·열 (kWh)", base["annual"]["fuel_kwh"] + base["annual"]["dh_kwh"]),
              (f"연간 에너지 요금 ({sym})", base["energy_cost"]), ("최대 난방부하 (kW)", base["peak"]["design_heat_kw"]), ("최대 냉방부하 (kW)", base["peak"]["design_cool_kw"]),
              (f"예상 초기 건축비 ({sym})", base["construction_cost"]), (f"10년 LCC ({sym})", L[10]), (f"20년 LCC ({sym})", L[20]), (f"30년 LCC ({sym})", L[30]),
              ("탄소배출량 (tCO2/년)", base["co2_t"])]
        for i, (a, b) in enumerate(kp, r0 + 1):
            ws.cell(i, 1, a)
            ws.cell(i, 2, round(b, 2)).number_format = "#,##0.0"
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 60
    _sheet(wb, "기준안 사양·가정", ["항목", "값", "출처/근거", "상태"], [(a["항목"], str(a["값"]), a["출처/근거"], a["상태"]) for a in ci["_assumptions"]], [30, 22, 90, 18])
    _sheet(wb, "ASHRAE 기후조건", ["구분", "항목", "값", "단위"], climate_rows(ds) + [("출처", ds["source"], ds["status"], "")], [12, 44, 28, 20])
    _sheet(wb, "적용 법규", ["법규·기준", "내용", "적용 버전·시행일", "출처", "상태"], [tuple(r.values()) for r in D["codes"]], [40, 60, 30, 60, 30])
    if base:
        _sheet(wb, "법규 검토", ["분야", "항목", "설계값", "기준", "판정", "근거"], [(r["분야"], r["항목"], r["설계값"], r["기준"], r["판정"], r["근거"]) for r in D["check"]],
               [12, 44, 26, 34, 22, 70])
        gfa = base["geo"]["gfa"]
        rows = [(k, round(v), round(v / gfa, 2)) for k, v in base["end_use"].items()]
        ws = _sheet(wb, "기준안 에너지", ["용도", "kWh/년", "kWh/m²"], rows, [26, 16, 14])
        n = len(rows) + 1
        ws.cell(n + 1, 1, "합계").font = Font(bold=True)
        ws.cell(n + 1, 2, f"=SUM(B2:B{n})")
        ws.cell(n + 1, 3, f"=SUM(C2:C{n})")
        ws.cell(n + 3, 1, "월별 사용량 (kWh)").font = Font(bold=True)
        ws.append(["용도"] + [f"{m}월" for m in range(1, 13)])
        for k, v in base["monthly"].items():
            ws.append([k] + [round(x) for x in v])
        ws.append(["태양광 발전"] + [round(x) for x in base["monthly_pv"]])
        ws.append([])
        ws.append(["요금 항목", f"금액 ({sym})"])
        for k, v in base["bill"]["items"].items():
            ws.append([k, round(v)])
        ws.append(["합계", round(base["energy_cost"])])
        ws.append(["요금제", base["bill"]["tariff"]])
    if alts:
        hdr = ["설계안", "EUI kWh/m²", "난방 kWh/m²", "냉방 kWh/m²", "최대 난방 kW", "최대 냉방 kW", "전력 kWh", "가스·열 kWh", f"에너지요금 {sym}", f"절감액 {sym}/년",
               f"증감 공사비 {sym}", "단순 회수(년)", f"10년 NPV {sym}", f"20년 NPV {sym}", f"30년 NPV {sym}", f"20년 LCC {sym}", f"30년 LCC {sym}", "CO2 t/년", "변경 내용"]
        row = lambda nm, r, c: [nm, round(r["annual"]["eui"], 1), round(r["thermal"]["heat_kwh_m2"], 1), round(r["thermal"]["cool_kwh_m2"], 1),
                                round(r["peak"]["design_heat_kw"], 1), round(r["peak"]["design_cool_kw"], 1), round(r["annual"]["elec_kwh"]),
                                round(r["annual"]["fuel_kwh"] + r["annual"]["dh_kwh"]), round(r["energy_cost"])] + (
            ["-"] * 9 + [round(r["co2_t"], 1), "-"] if c is None else
            [round(c["energy_saving"]), round(c["capex_inc"]), _ind(c, 20)["simple_payback"] and round(_ind(c, 20)["simple_payback"], 1), round(_ind(c, 10)["npv"]),
             round(_ind(c, 20)["npv"]), round(_ind(c, 30)["npv"]), round(_ind(c, 20)["lcc"]), round(_ind(c, 30)["lcc"]), round(r["co2_t"], 1)])
        rows = [row("기준안", base, None)]
        for nm, a in alts.items():
            rows.append(row(nm, a["res"], a["cmp"]) + ["; ".join(a.get("changes", []))])
        _sheet(wb, "설계 대안 비교", hdr, rows, [26] + [14] * 17 + [80])
        rows = []
        for nm, a in alts.items():
            for r in a["cmp"]["rows"]:
                rows.append((nm, r[0], round(r[1], 3), r[2], r[3], None))
        ws = _sheet(wb, "대안 증감 공사비", ["설계안", "항목", "물량", "단위", "단가", f"금액 {sym} (=물량×단가)"], rows, [26, 50, 14, 16, 16, 22])
        retro = db.load("costs.json")["existing_building_retrofit_mult"] if base.get("project_type") == "existing" else 1.0
        for i in range(2, len(rows) + 2):
            ws.cell(i, 6, f"=C{i}*E{i}*{retro}")
            ws.cell(i, 6).number_format = "#,##0"
    opt = D.get("opt")
    if opt:
        _sheet(wb, "자동 최적화", ["목표", "추천 조합", f"추가 투자 {sym}", f"순절감 {sym}/년", "에너지 절감률 %", "회수기간(년)", f"20년 LCC 증감 {sym}", f"30년 LCC 증감 {sym}",
                               "최대부하 저감 %", "CO2 저감 %"],
               [(o["objective"], o["label"], round(o["capex_inc"]), round(o["saving"]), round(o["save_pct"], 1), o["payback"] and round(o["payback"], 1),
                 round(o["lcc20_inc"]), round(o["lcc30_inc"]), round(o["peak_red_pct"], 1), round(o["co2_red_pct"], 1)) for o in opt],
               [40, 80, 18, 18, 14, 12, 18, 18, 14, 12])
    cfd_sheets(wb, D, sym)
    C = db.load("measures.json")["continuous"]
    rows = [(k, v.get(pj["country"]) if not isinstance(v.get(pj["country"]), dict) else str(v.get(pj["country"])), v.get("unit", ""), v.get("basis", ""), "추정")
            for k, v in C.items() if isinstance(v, dict) and pj["country"] in v]
    _sheet(wb, "단가 근거", ["항목 키", f"단가 ({sym})", "단위", "산정 근거", "상태"], rows, [16, 16, 44, 90, 10])
    _sheet(wb, "한계·유의사항", ["내용"], [(NOTE,)] + [(x,) for x in sources.LIMITATIONS], [160])
    from .pdftable import wrap_long_cells
    wrap_long_cells(wb)          # 긴 글자 칸 줄바꿈(칸 넘침 방지)
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def pdf(D):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from . import charts
    plt = charts.plt
    reg, bold = r"C:\Windows\Fonts\malgun.ttf", r"C:\Windows\Fonts\malgunbd.ttf"
    if "Malgun" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Malgun", reg))
        pdfmetrics.registerFont(TTFont("MalgunB", bold if os.path.exists(bold) else reg))
    ss = getSampleStyleSheet()
    P = ParagraphStyle("p2", parent=ss["Normal"], fontName="Malgun", fontSize=8.5, leading=12)
    S = ParagraphStyle("s2", parent=P, fontSize=7, leading=9.5, textColor=colors.HexColor("#555555"))
    H1 = ParagraphStyle("h12", parent=P, fontName="MalgunB", fontSize=16, leading=22, spaceAfter=6, textColor=colors.HexColor("#1B4D3E"))
    H2 = ParagraphStyle("h22", parent=P, fontName="MalgunB", fontSize=11.5, leading=16, spaceBefore=8, spaceAfter=4, textColor=colors.HexColor("#1B4D3E"))
    ci, base, alts, site, ds = D["ci"], D["base"], D["alts"], D["site"], D["ds"]
    pj, g = ci["project"], ci["geometry"]
    sym = db.CURRENCY_SYMBOL[pj["country"]]
    m_ = lambda v: f"{sym}{v:,.0f}"

    def tbl(data, widths, font=7):
        from .pdftable import table          # 모든 칸 줄바꿈(칸 넘침 방지)
        return table(data, widths, font)

    st = [Paragraph("건축물 초기설계 에너지·경제성 검토 보고서", H1),
          Paragraph(f"{pj['name']} · {db.city(pj['city_id'])['name']} · {building.USE_LABELS[pj['use']]} · 연면적 {g['gfa']:,.0f} m² · 지상 {g['floors']}층 · 작성일 {time.strftime('%Y-%m-%d')}", P),
          Spacer(1, 4), Paragraph("<b>※ " + NOTE + "</b>", S), Paragraph("1. 부지와 기후", H2)]
    rows = [["항목", "내용"]]
    if site:
        rows += [["위치", f"{site.get('display_name', '')[:90]}"], ["좌표 / 표고", f"{site['lat']:.5f}, {site['lon']:.5f} / {site.get('elevation')} m ({site.get('elevation_source', '')[:40]})"],
                 ["관측소 대표성", f"{site.get('station', {}).get('name')} · 거리 {site.get('rep', {}).get('dist_km', 0):.1f} km · {site.get('rep', {}).get('level', '-')}"]]
    rows += [["지역·기후대", str(pj.get("climate_zone")) + (f" / ASHRAE {site.get('ashrae_cz')}" if site else "")],
             ["기상자료(연간 해석)", f"{os.path.basename(D['wx'].path)} — 시간별 대표년 8,760시간"], ["설계조건 출처", f"{ds['source']} ({ds['status']})"]]
    st.append(tbl(rows, [35 * mm, 145 * mm]))
    h, c, e = ds["heating"], ds["cooling"], ds["extremes"]
    f = lambda v: "-" if v is None else f"{v:.1f}"
    st.append(Spacer(1, 4))
    st.append(tbl([["난방 99.6% / 99% DB", "냉방 0.4% DB/MCWB", "냉방 1% DB/MCWB", "냉방 2% DB/MCWB", "N=20년 최저/최고", "N=50년 최저/최고", "HDD18.3 / CDD10"],
                   [f"{f(h.get('db996'))} / {f(h.get('db990'))} °C", f"{f(c.get('db004'))} / {f(c.get('mcwb_db004'))}", f"{f(c.get('db010'))} / {f(c.get('mcwb_db010'))}",
                    f"{f(c.get('db020'))} / {f(c.get('mcwb_db020'))}", f"{f(e.get('db_min_n20'))} / {f(e.get('db_max_n20'))}", f"{f(e.get('db_min_n50'))} / {f(e.get('db_max_n50'))}",
                    f"{ds['hdd18']:.0f} / {ds['cdd10']:.0f}"]], [27 * mm, 27 * mm, 25 * mm, 25 * mm, 26 * mm, 26 * mm, 24 * mm]))
    st.append(Paragraph("극한기온(N년 재현기간)은 설비 용량 산정용 설계일 해석에만 사용하며, 연간 에너지 해석은 시간별 대표년 자료를 사용합니다.", S))
    st.append(Paragraph("2. 기준 설계안 사양 (기본값 제안 포함)", H2))
    keys = ["외벽 열관류율 U (W/m²K)", "지붕 열관류율 U (W/m²K)", "바닥 열관류율 U (W/m²K)", "창호 열관류율 U (W/m²K)", "창호 SHGC", "기밀성능 n50 (1/h)", "창면적비 WWR",
            "난방방식", "난방 효율/COP", "냉방 COP (계절 평균 기준)", "공조방식", "열회수 효율", "급탕방식", "조명밀도 LPD (W/m²)", "기기발열 EPD (W/m²)", "기준 공사비 (총액)"]
    amap = {a["항목"]: a for a in ci["_assumptions"]}
    rows = [["항목", "값", "출처·근거", "상태"]] + [[k, str(amap[k]["값"]), amap[k]["출처/근거"][:150], amap[k]["상태"]] for k in keys if k in amap]
    st.append(tbl(rows, [40 * mm, 22 * mm, 98 * mm, 20 * mm]))
    st.append(Paragraph("표에 없는 항목은 사용자가 직접 입력한 값입니다. 전체 가정 목록은 Excel 보고서 '기준안 사양·가정' 시트에 있습니다.", S))
    if base:
        L = design.lcc_alone(base)
        st.append(Paragraph("3. 기준 설계안 에너지·비용", H2))
        pk = base["peak"]
        st.append(tbl([["EUI kWh/m²", "난방/냉방 요구량 kWh/m²", "전력 kWh", "가스·열 kWh", "에너지 요금/년", "최대 난방/냉방 kW", "초기 건축비", "10/20/30년 LCC"],
                       [f"{base['annual']['eui']:.1f}", f"{base['thermal']['heat_kwh_m2']:.1f} / {base['thermal']['cool_kwh_m2']:.1f}", f"{base['annual']['elec_kwh']:,.0f}",
                        f"{base['annual']['fuel_kwh'] + base['annual']['dh_kwh']:,.0f}", m_(base["energy_cost"]), f"{pk['design_heat_kw']:,.1f} / {pk['design_cool_kw']:,.1f}",
                        m_(base["construction_cost"]), f"{m_(L[10])} / {m_(L[20])} / {m_(L[30])}"]],
                      [17 * mm, 26 * mm, 20 * mm, 20 * mm, 24 * mm, 24 * mm, 24 * mm, 25 * mm]))
        cond = pk["cond"]
        st.append(Paragraph(f"해석: {base['source']} · 최대부하: {pk.get('design_source')} (난방 {cond['heat_key']} {cond['heat_db']:.1f}°C, 냉방 {cond['cool_key']} "
                            f"{cond['cool_db']:.1f}/{cond['cool_wb']:.1f}°C) · 요금제: {base['bill']['tariff']}", S))
        allr = {"기준안": base, **{k: v["res"] for k, v in alts.items()}}
        keys_ = []
        for r in allr.values():
            keys_ += [k for k in r["end_use"] if k not in keys_]
        fig, ax = plt.subplots(figsize=(9, 3.4))
        bot = [0.0] * len(allr)
        for k in keys_:
            vals = [r["end_use"].get(k, 0) / r["geo"]["gfa"] for r in allr.values()]
            ax.bar(range(len(allr)), vals, bottom=bot, label=k)
            bot = [a + b for a, b in zip(bot, vals)]
        ax.set_xticks(range(len(allr)))
        ax.set_xticklabels([n[:14] for n in allr], fontsize=7)
        ax.set_ylabel("kWh/m²·년")
        ax.legend(fontsize=6, ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.12))
        ax.set_title("설계안별 용도별 연간 에너지", fontsize=9)
        st.append(Image(charts._png(fig), width=175 * mm, height=66 * mm))
        st.append(Paragraph("4. 지역 법규 검토 (설계 초기 검토 — 인허가 판단 아님)", H2))
        st.append(tbl([["분야", "항목", "설계값", "기준", "판정"]] + [[r["분야"], r["항목"], r["설계값"], r["기준"], r["판정"]] for r in D["check"]],
                      [18 * mm, 58 * mm, 36 * mm, 40 * mm, 28 * mm]))
    if alts:
        st.append(PageBreak())
        st.append(Paragraph("5. 설계 대안 비교 (기준안 대비)", H2))
        rows = [["설계안", "EUI", "최대 난방/냉방 kW", "에너지요금/년", "절감액/년", "증감 공사비", "단순 회수", "20년 NPV", "30년 NPV", "변경 내용"]]
        rows.append(["기준안", f"{base['annual']['eui']:.1f}", f"{base['peak']['design_heat_kw']:.1f} / {base['peak']['design_cool_kw']:.1f}", m_(base["energy_cost"]), "-", "-", "-", "-", "-", "-"])
        for nm, a in alts.items():
            r, c_ = a["res"], a["cmp"]
            pb = _ind(c_, 20)["simple_payback"]
            rows.append([nm, f"{r['annual']['eui']:.1f}", f"{r['peak']['design_heat_kw']:.1f} / {r['peak']['design_cool_kw']:.1f}", m_(r["energy_cost"]), m_(c_["energy_saving"]),
                         m_(c_["capex_inc"]), "-" if pb is None else f"{pb:.1f}년", m_(_ind(c_, 20)["npv"]), m_(_ind(c_, 30)["npv"]), "; ".join(a.get("changes", []))[:140]])
        st.append(tbl(rows, [24 * mm, 11 * mm, 20 * mm, 20 * mm, 18 * mm, 20 * mm, 12 * mm, 19 * mm, 19 * mm, 22 * mm], 6.5))
        st.append(Paragraph("옵션을 바꿀 때마다 설계안 전체를 다시 열해석한 결과입니다(조치 간 상호작용 반영). NPV = 에너지·물 절감액 현재가치 − 증감 공사비 − 유지관리·교체비 + 잔존가치.", S))
    if D.get("opt"):
        st.append(Paragraph("6. 자동 최적화 결과 (목표별 추천 조합)", H2))
        rows = [["목표", "추천 조합", "추가 투자", "순절감/년", "절감률", "회수", "20년 LCC 증감"]]
        for o in D["opt"]:
            rows.append([o["objective"], o["label"][:120], m_(o["capex_inc"]), m_(o["saving"]), f"{o['save_pct']:.1f}%", "-" if o["payback"] is None else f"{o['payback']:.1f}년", m_(o["lcc20_inc"])])
        st.append(tbl(rows, [36 * mm, 62 * mm, 20 * mm, 18 * mm, 12 * mm, 12 * mm, 20 * mm], 6.5))
    C = D.get("cfd") or {}
    if C:
        from . import cfd_plots
        st.append(PageBreak())
        st.append(Paragraph("7. CFD 환경 검증 (OpenFOAM) - 쾌적성과 에너지 절약 솔루션", H2))
        st.append(Paragraph("실내: 기준층 외주부 대표실(설계일 최대부하 시각, EnergyPlus 경계조건)의 정상상태 RANS(buoyantSimpleFoam, realizable k-ε) 해석으로 "
                            "ISO 7730 PMV/PPD·드래프트율·수직 온도차, ASHRAE 113 ADPI, 공기연령을 평가. 실외: 대기경계층 유입(simpleFoam)으로 외벽 풍압계수와 "
                            "보행자 높이 풍쾌적(Lawson)을 평가(AIJ·COST 732 지침 준용).", S))
        o = C.get("outdoor")
        if o and o.get("ok"):
            st.append(Paragraph("7.1 실외 풍환경", H2))
            st.append(Image(cfd_plots.cp_panel(o), width=150 * mm, height=69 * mm))
            st.append(Image(cfd_plots.lawson_panel(o, o.get("target")), width=110 * mm, height=98 * mm))
            cc = o["comfort"]
            st.append(Paragraph(f"Lawson 등급 면적: " + ", ".join(f"{k} {v:.0f}%" for k, v in cc["share_pct"].items()) +
                                f" · 안전 위험 {cc['unsafe_pct']:.1f}% · 풍향 빈도 가중 최대 ΔCp {o['dcp_weighted']:.2f} · 자연환기 가능 {o['natvent']['hours']:,}시간/년 "
                                f"({o['natvent']['criteria']}) · 해석 풍향 대표 시간 {cc['covered_pct']:.0f}%", S))
        rows = []
        if C.get("indoor"):
            rows += _pair_rows("현재 설계", C["indoor"])
        V = C.get("verify")
        if V:
            for cd in V["candidates"]:
                rows += _pair_rows(f"후보 {cd['rank']}" + ("★" if cd["idx"] == V.get("final_idx") else ""), cd["cfd"])
        if rows:
            st.append(Paragraph("7.2 실내 쾌적성 (ISO 7730 범주 B 기준)", H2))
            st.append(tbl([["설계안", "계절", "급기", "평균 PMV", "PMV±0.5 %", "DR 최대 %", "ΔT 수직 K", "공기교환", "판정"]] +
                          [[r[0], r[1], r[4], r[7], r[8], r[9], r[10], r[11], r[15][:90]] for r in rows],
                          [20 * mm, 10 * mm, 30 * mm, 14 * mm, 15 * mm, 14 * mm, 14 * mm, 14 * mm, 51 * mm], 6.3))
            first = (C.get("indoor") or {}).get("cool") or next((cd["cfd"].get("cool") for cd in (V or {}).get("candidates", []) if cd["cfd"].get("ok")), None)
            if first and first.get("ok"):
                st.append(Image(cfd_plots.plane_panels(first), width=180 * mm, height=46 * mm))
                st.append(Image(cfd_plots.section_panel(first), width=120 * mm, height=66 * mm))
        if V:
            fin = next((cd for cd in V["candidates"] if cd["idx"] == V.get("final_idx")), None)
            cnd = next((cd for cd in V["candidates"] if cd["idx"] == V.get("conditional_idx")), None)
            st.append(Paragraph(f"7.3 최종 제안 (에너지 절약 + 쾌적성 충족, ISO 7730 범주 {V.get('criteria', 'B')})", H2))
            if not fin and cnd:
                hints = "; ".join(dict.fromkeys(h for k in ("cool", "heat") for h in ((cnd["cfd"].get(k) or {}).get("judge") or {}).get("hints", [])))
                st.append(Paragraph(f"<b>조건부 제안: {cnd['label']}</b> - 추가 투자 {m_(cnd['capex_inc'])}, 연간 순절감 {m_(cnd['saving'])}, "
                                    f"20년 LCC 증감 {m_(cnd['lcc20_inc'])}. 남은 부족분: {'; '.join(cnd['cfd'].get('reasons', []))}. 함께 적용할 개선: {hints}", P))
            st.append(Paragraph((f"<b>{fin['label']}</b> ({fin.get('kind', '상위')} 후보) - 추가 투자 {m_(fin['capex_inc'])}, 연간 순절감 {m_(fin['saving'])}, "
                                 f"에너지 절감 {fin['save_pct']:.1f}%, 20년 LCC 증감 {m_(fin['lcc20_inc'])}. 검증한 {len(V['candidates'])}개 후보 중 냉방·난방 쾌적 기준을 "
                                 f"모두 통과한 안 가운데 20년 LCC 최소." + (" " + V["note"].replace("**", "") if V.get("note") else ""))
                                if fin else (V.get("note") or "통과 후보 없음").replace("**", ""), P))
        X = C.get("extra")
        if X and X.get("measures"):
            st.append(Paragraph("7.4 CFD 기반 추가 에너지 절약안", H2))
            rr = [["절약안", "추가 투자", "연간 순절감", "절감 kWh/년", "회수", "쾌적(CFD)", "제안"]]
            for m in X["measures"]:
                e20 = (m.get("econ") or {}).get(20) or (m.get("econ") or {}).get("20") or {}
                rr.append([m["name"], "-" if m.get("capex") is None else m_(m["capex"]), "-" if m.get("saving") is None else m_(m["saving"]),
                           "-" if m.get("kwh_saving") is None else f"{m['kwh_saving']:,.0f}",
                           "-" if not e20.get("simple_payback") else f"{e20['simple_payback']:.1f}년", (m.get("comfort_note") or "미확인")[:70],
                           "제안" if m.get("recommend") else "보류"])
            st.append(tbl(rr, [44 * mm, 20 * mm, 20 * mm, 18 * mm, 12 * mm, 50 * mm, 12 * mm], 6.3))
            st.append(Paragraph("단가는 추정값(app/data/cfd_measures.json). 자연환기 혼합운전은 외기 16~26 °C 운영 시간에 창 개방·냉방 설정온도 27 °C 로 모델링"
                                "(창 자연환기 상태의 실내 CFD 는 수치 안정성 미확보로 미적용), 천장팬은 상승 기류 0.6 m/s 로 냉방 설정온도 +2 K 시 PMV 를 CFD 로 확인.", S))
        st.append(Paragraph("CFD 한계: 정상상태 RANS(시간 변동·박리 과소), 복사 열교환은 평균복사온도로 따로 계산, 재실자 직달 일사 미반영, 대표실 1개로 존을 대표, "
                            "실외는 주변 건물 단순 압출·수목·지형 미반영.", S))
    st.append(Paragraph("적용 법규·기준과 출처", H2))
    st.append(tbl([["법규·기준", "내용", "버전·시행일", "상태"]] + [[r["법규·기준"], r["내용"][:160], r["적용 버전·시행일"], r["상태"][:60]] for r in D["codes"]],
                  [45 * mm, 70 * mm, 35 * mm, 30 * mm], 6.5))
    st.append(Paragraph("분석상 한계", H2))
    for x in sources.LIMITATIONS:
        st.append(Paragraph("• " + x, S))
    bio = io.BytesIO()
    SimpleDocTemplate(bio, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                      title="건축물 초기설계 에너지·경제성 검토 보고서").build(st)
    return bio.getvalue()
