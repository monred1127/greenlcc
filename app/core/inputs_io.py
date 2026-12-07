"""입력값 저장/불러오기(JSON) 및 Excel 입력 템플릿."""
import copy
import io
import json

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from . import building, db

FIELDS = [
    # (section, key, 한국어 항목, 단위, 설명/선택지)
    ("project", "name", "건물명", "", ""),
    ("project", "city_id", "국가·도시 ID", "", "KR_Seoul, KR_Busan, US_Chicago, NL_Amsterdam 등 (cities 시트 참조)"),
    ("project", "use", "건물 용도", "", "office / retail / residential / datacenter"),
    ("project", "project_type", "신축/기존", "", "new / existing"),
    ("project", "public", "공공건축물 여부", "", "TRUE / FALSE"),
    ("project", "mode", "분석 모드", "", "quick(간편) / detailed(정밀, EnergyPlus)"),
    ("geometry", "gfa", "연면적 (필수)", "m²", ""),
    ("geometry", "footprint", "건축면적", "m²", "비우면 연면적/층수"),
    ("geometry", "floors", "지상 층수", "층", ""),
    ("geometry", "floor_height", "층고", "m", ""),
    ("geometry", "cond_ratio", "냉난방면적 비율", "0~1", "냉난방면적/연면적"),
    ("geometry", "aspect_ratio", "평면 장단변비", "", "기본 1.5"),
    ("geometry", "orientation", "건물 방향(장변 기준 회전각)", "°", "0=장변 남향, 90=장변 서향"),
    ("geometry", "wwr", "창면적비 WWR", "0~1", ""),
    ("geometry", "site_area", "대지면적", "m²", ""),
    ("operation", "op_start", "운영 시작 시각", "시", ""),
    ("operation", "op_end", "운영 종료 시각", "시", ""),
    ("operation", "op_days", "연간 운영일수", "일", ""),
    ("envelope", "wall_u", "외벽 열관류율", "W/m²K", ""),
    ("envelope", "roof_u", "지붕 열관류율", "W/m²K", ""),
    ("envelope", "floor_u", "바닥 열관류율", "W/m²K", ""),
    ("envelope", "win_u", "창호 열관류율", "W/m²K", ""),
    ("envelope", "shgc", "창호 SHGC", "", ""),
    ("envelope", "n50", "기밀성능 n50", "1/h", ""),
    ("envelope", "materials", "주요 건축자재·단열 사양", "", "자유기재"),
    ("systems", "heat_type", "난방 방식", "", "gas_boiler / ashp / gshp / district / electric"),
    ("systems", "heat_eff", "난방 효율(보일러 η) 또는 COP", "", ""),
    ("systems", "cool_type", "냉방 방식", "", "chiller / district_cooling"),
    ("systems", "cool_cop", "냉방 COP(EER/3.412)", "", ""),
    ("systems", "cool_iplv", "냉방 IPLV", "", "선택"),
    ("systems", "sfp", "송풍기 SFP", "kW/(m³/s)", ""),
    ("systems", "hr_eff", "열회수 효율", "0~1", ""),
    ("systems", "economizer", "외기냉방(이코노마이저)", "", "TRUE / FALSE"),
    ("systems", "dhw_type", "급탕 방식", "", "gas / electric / hp / district"),
    ("systems", "dhw_eff", "급탕 효율/COP", "", ""),
    ("systems", "lpd", "조명밀도 LPD", "W/m²", ""),
    ("systems", "epd", "기기발열 EPD", "W/m²", ""),
    ("systems", "pv_kwp", "기존 계획 태양광 용량", "kWp", ""),
    ("systems", "heat_cap_kw", "난방 설비용량", "kW", "참고"),
    ("systems", "cool_cap_kw", "냉방 설비용량", "kW", "참고"),
    ("systems", "vent_system", "공조·환기 방식", "", "자유기재"),
    ("systems", "expected_elec_kwh", "예상 연간 전력사용량", "kWh/년", "비교 참고"),
    ("systems", "expected_fuel_kwh", "예상 연간 연료사용량", "kWh/년", "비교 참고"),
    ("datacenter", "it_kw", "IT 설계부하", "kW", "데이터센터만"),
    ("datacenter", "whitespace_m2", "서버실 면적", "m²", ""),
    ("datacenter", "it_utilization", "IT 평균 부하율", "0~1", ""),
    ("datacenter", "ups_eff", "UPS 효율", "0~1", ""),
    ("datacenter", "pue_target", "설계/목표 PUE", "", ""),
    ("datacenter", "supply_temp", "서버실 급기온도", "°C", ""),
    ("cost", "construction_cost", "기준 공사비 총액", "현지통화", "선택"),
    ("prices", "custom_elec_kwh", "자체 계약 전력단가", "현지통화/kWh", "비우면 공식 요금표 적용"),
    ("prices", "custom_demand_kw", "자체 계약 수요요금", "현지통화/kW·월", ""),
    ("prices", "custom_gas_kwh", "자체 계약 가스단가", "현지통화/kWh", ""),
    ("prices", "include_vat", "부가세 포함", "", "TRUE / FALSE"),
    ("econ", "discount_rate", "할인율(명목)", "0~1", ""),
    ("econ", "inflation", "물가상승률", "0~1", ""),
    ("econ", "escalation", "에너지가격 시나리오", "", "freeze / esc2 / esc5 / custom"),
    ("econ", "custom_escalation", "사용자 지정 상승률", "0~1", ""),
    ("econ", "indirect", "간접편익(임대료) 시나리오 포함", "", "TRUE / FALSE"),
    ("econ", "rent_m2_year", "연간 임대료", "현지통화/m²·년", ""),
    ("econ", "rent_premium_pct", "임대료 프리미엄", "%", ""),
    ("site", "quality", "입지 조건(대중교통·주변밀도 등)", "", "good / avg / poor"),
    ("cert", "objective", "최적화 기준", "", "lcc(생애주기비용) / capex(초기투자비)"),
    ("cert", "lcc_years", "LCC 기준 분석기간", "년", "10 / 20 / 30"),
]


def _cast(v):
    if isinstance(v, str):
        s = v.strip()
        if s.upper() in ("TRUE", "FALSE"):
            return s.upper() == "TRUE"
        if s == "":
            return None
        try:
            return float(s) if any(ch in s for ch in ".eE") else int(s)
        except ValueError:
            return s
    return v


def to_json(inp):
    clean = {k: v for k, v in inp.items() if not k.startswith("_")}
    return json.dumps(clean, ensure_ascii=False, indent=2, default=str)


def from_json(txt):
    return building._merge(building.default_inputs(), json.loads(txt))


def template_xlsx(inp=None):
    inp = inp or building.default_inputs()
    wb = Workbook()
    ws = wb.active
    ws.title = "입력(Input)"
    head = ["구분(section)", "키(key)", "항목", "값(value)", "단위", "설명/선택지"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="2E6B4F")
    for sec, key, label, unit, desc in FIELDS:
        v = inp.get(sec, {}).get(key)
        ws.append([sec, key, label, v, unit, desc])
    for r in range(2, ws.max_row + 1):
        ws.cell(r, 4).fill = PatternFill("solid", fgColor="FFF6D5")
    for col, w in zip("ABCDEF", (12, 18, 34, 18, 16, 60)):
        ws.column_dimensions[col].width = w
    ws2 = wb.create_sheet("공간(Spaces)")
    ws2.append(["공간명", "용도(office/retail/residential/datacenter)", "면적(m²)"])
    for s in inp.get("spaces") or []:
        ws2.append([s.get("name"), s.get("use"), s.get("area")])
    ws3 = wb.create_sheet("cities")
    ws3.append(["ID", "국가", "도시", "기후대", "EPW"])
    for c in db.cities():
        ws3.append([c["id"], c["country"], c["name"], c["climate_zone"], c["epw"]])
    ws4 = wb.create_sheet("안내")
    for line in ["노란색 '값' 칸만 입력하세요. 비워 두면 건물 용도·지역·법규 기준의 기본값이 출처와 함께 자동 적용됩니다.",
                 "필수 입력: 연면적(gfa), 국가·도시 ID, 건물 용도.",
                 "저장 후 프로그램 '1. 프로젝트 정보' 화면에서 'Excel 템플릿 불러오기'로 업로드하세요."]:
        ws4.append([line])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def from_xlsx(data):
    wb = load_workbook(io.BytesIO(data), data_only=True)
    ws = wb["입력(Input)"]
    inp = building.default_inputs()
    for row in ws.iter_rows(min_row=2, values_only=True):
        sec, key, _, val = row[:4]
        if sec in inp and isinstance(inp[sec], dict):
            inp[sec][key] = _cast(val) if val is not None else None
    if "공간(Spaces)" in wb.sheetnames:
        sp = []
        for row in wb["공간(Spaces)"].iter_rows(min_row=2, values_only=True):
            if row and row[0] and row[2]:
                sp.append({"name": row[0], "use": row[1] or "office", "area": float(row[2])})
        inp["spaces"] = sp
    return inp
