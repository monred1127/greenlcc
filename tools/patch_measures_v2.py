"""설계 대안(연속 변수)용 단가를 measures.json에 추가: 기존 레벨 단가(E/S/H/V/L/B/D/P)를 성능 변화량당 단가로 환산."""
import json
import os

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "data", "measures.json")
d = json.load(open(P, encoding="utf-8"))
d["continuous"] = {
    "_note": "설계 대안 화면에서 임의로 바꾼 성능값의 증감 공사비 산정용. 기존 설계개선 레벨 단가를 '성능 변화량당 단가'로 환산한 값이며 모두 추정(견적으로 교체 권장). "
             "성능을 기준안보다 낮추면 같은 단가로 감액된다.",
    "wall_R": {"KR": 11000, "US": 13, "NL": 9.5, "unit": "외벽 m²당 · 추가 열저항 1 m²K/W당",
               "basis": "E1~E2 레벨: 외벽 U×0.75(ΔR≈1.39) 15,000원/m² → 약 11,000원/(m²·R)"},
    "roof_R": {"KR": 9000, "US": 10, "NL": 8, "unit": "지붕 m²당 · 추가 열저항 1 m²K/W당", "basis": "E1~E2 레벨 지붕 단가 환산"},
    "floor_R": {"KR": 9000, "US": 10, "NL": 8, "unit": "바닥 m²당 · 추가 열저항 1 m²K/W당", "basis": "지붕 단가 준용(추정)"},
    "win_dU": {"KR": 300000, "US": 100, "NL": 160, "unit": "창 m²당 · 열관류율 1 W/m²K 저감당",
               "basis": "E1: U 1.5→1.3 60,000원/m², E2: →1.0 150,000원/m² → 300,000원/(m²·ΔU)"},
    "win_dSHGC": {"KR": 150000, "US": 120, "NL": 120, "unit": "창 m²당 · SHGC 1.0 저감당", "basis": "저일사 로이코팅 추가비 추정"},
    "airtight": {"KR": 3500, "US": 3.5, "NL": 3.0, "unit": "외피 m²당 · n50 1회/h 저감당", "basis": "E1~E3 레벨 기밀 단가 환산"},
    "win_vs_wall": {"KR": 200000, "US": 250, "NL": 220, "unit": "창면적 증감 m²당(창호-외벽 단가 차)", "basis": "커튼월·창호와 외벽 마감 단가 차이 추정"},
    "wall_area": {"KR": 280000, "US": 320, "NL": 300, "unit": "외벽 면적 증감 m²당", "basis": "외벽(구조 제외 마감·단열) 단가 추정 - 형태·층고 변경 시"},
    "roof_area": {"KR": 180000, "US": 200, "NL": 190, "unit": "지붕·기초 면적 증감 m²당", "basis": "지붕 방수·단열 및 기초 증감 추정 - 층수 변경 시"},
    "shading": {"KR": 180000, "US": 150, "NL": 160, "fraction": 0.75, "unit": "차양 설치 창면적 m²당(창의 75%)", "basis": "S1 레벨"},
    "boiler_eff": {"KR": 40000, "US": 78, "NL": 50, "per": 0.08, "unit": "난방용량 kW당 · 효율 +8%p당", "basis": "H1 레벨(0.87→0.95)"},
    "cool_cop": {"KR": 60000, "US": 55, "NL": 60, "per": 0.25, "unit": "냉방용량 kW당 · COP +25%당", "basis": "H1 레벨"},
    "hp_cop": {"KR": 40000, "US": 78, "NL": 50, "per": 0.2, "unit": "난방용량 kW당 · 히트펌프 COP +20%당", "basis": "H1 레벨"},
    "to_ashp": {"KR": 250000, "US": 450, "NL": 120, "unit": "히트펌프 용량 kW당(보일러 대비 증액)", "basis": "H2 레벨"},
    "to_gshp": {"KR": 1000000, "US": 1300, "NL": 1000, "unit": "히트펌프 용량 kW당(지중열교환기 포함)", "basis": "H3 레벨"},
    "to_electric": {"KR": -30000, "US": -40, "NL": -30, "unit": "난방용량 kW당(보일러 대비 감액)", "basis": "전기히터는 보일러보다 저렴 - 추정"},
    "hr": {"KR": 25000, "US": 20, "NL": 18, "per": 0.70, "unit": "외기량 L/s당 · 열회수 효율 0.70당", "basis": "V1 레벨"},
    "dcv": {"KR": 15000, "US": 12, "NL": 12, "unit": "외기량 L/s당", "basis": "V2−V1 차이"},
    "economizer": {"KR": 5000, "US": 4, "NL": 4, "unit": "외기량 L/s당(댐퍼·제어)", "basis": "추정"},
    "lpd": {"KR": 8000, "US": 8, "NL": 7, "per": 0.25, "unit": "연면적 m²당 · LPD −25%당", "basis": "L1 레벨"},
    "light_ctrl": {"KR": 12000, "US": 12, "NL": 11, "per": 0.2, "unit": "연면적 m²당 · 사용률 −20%당", "basis": "L2−L1 차이"},
    "dhw_hp": {"KR": 1200000, "US": 1000, "NL": 900, "unit": "급탕 용량 kW당", "basis": "D1 레벨"},
    "pv": {"KR": 1500000, "US": 1650, "NL": 581, "unit": "kWp당", "basis": "P 축 단가", "life": 25, "maint_pct": 0.01},
    "ess": {"KR": 600000, "US": 450, "NL": 500, "unit": "kWh당(PCS·설치 포함)", "life": 13, "maint_pct": 0.015, "round_trip": 0.88,
            "basis": "추정: 상업·주택용 리튬이온 ESS 설치비 공개 범위(미국 NREL ATB 상업용 4시간 BESS 약 $400~500/kWh 수준) - 견적 확인 필요"},
    "bems": {"KR": {"gfa_m2": 15000, "fixed": 30000000}, "US": {"gfa_m2": 15, "fixed": 25000}, "NL": {"gfa_m2": 12, "fixed": 20000},
             "unit": "연면적 m²당 + 고정비(연면적 3,000 m² 미만은 비례 축소)", "basis": "B1 레벨"},
    "life": {"envelope": 40, "shading": 20, "plant": 20, "gshp": 25, "vent": 20, "light": 15, "dhw": 15, "bems": 12},
    "maint_pct": {"shading": 0.01, "to_ashp": 0.01, "to_gshp": 0.005, "hr": 0.01, "dcv": 0.015, "light_ctrl": 0.005, "dhw_hp": 0.01, "bems": 0.03}
}
json.dump(d, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("ok")
