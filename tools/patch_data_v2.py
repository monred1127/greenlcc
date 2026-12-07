"""v2(지도·형상·용도 확장) 데이터 보강: defaults.json / regulations.json / tariffs.json 갱신. 재실행해도 결과가 같다."""
import json
import os

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "data")
ld = lambda n: json.load(open(os.path.join(D, n), encoding="utf-8"))
sv = lambda n, o: json.dump(o, open(os.path.join(D, n), "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# ================================================================= defaults.json
df = ld("defaults.json")
df["_meta"]["version"] = "2026-11-10"
UP = df["use_profiles"]
UP["residential"]["label"] = "공동주택 (Apartment)"
UP["residential"].update({"schedule": "residential", "lpd_factor": 0.5,
                          "epd_by_country": {
                              "KR": {"annual_kwh_m2": 28.0, "status": "추정",
                                     "source": "추정: 가구당 가전·취사 전력 약 2,400 kWh/년 ÷ 전용 85 m² (에너지총조사 가구 전력 소비 수준에서 조명·냉방 제외분, 검토 필요)"},
                              "US": {"annual_kwh_m2": 30.0, "status": "추정", "source": "추정: EIA RECS 가구 가전·기타 전력 수준(공동주택) - 검토 필요"},
                              "NL": {"annual_kwh_m2": 25.0, "status": "추정", "source": "추정: 네덜란드 가구 평균 전력 약 2,500 kWh/년 중 가전분 - 검토 필요"}}})
UP["office"]["schedule"] = "office"
UP["retail"]["schedule"] = "office"
UP["datacenter"]["schedule"] = "24h"
UP["house"] = {
    "label": "단독주택 (Detached house)", "schedule": "residential", "lpd_factor": 0.5,
    "occ_m2_per_person": 37.5, "epd_w_m2": 4.0, "oa_lps_person": 3.5, "oa_lps_m2": 0.15, "dhw_l_m2_day": 1.3,
    "water_l_person_day": 150.0, "op_start": 0, "op_end": 24, "op_days": 365,
    "heat_sp": 20.0, "heat_sb": 18.0, "cool_sp": 26.0, "cool_sb": 28.0,
    "source": "환기: ASHRAE 62.2-2016 (0.15 L/s·m² + 3.5 L/s·인), 급탕: 1인 50 L/일(ΔT 45K) 가정, 재실 4인/150 m², 설정온도 20/26°C - 추정",
    "status": "표준준용(환기) / 추정",
    "epd_by_country": {
        "KR": {"annual_kwh_m2": 20.0, "status": "추정", "source": "추정: 4인 가구 가전·취사 전력 약 3,000 kWh/년 ÷ 150 m² (조명·냉난방 제외) - 검토 필요"},
        "US": {"annual_kwh_m2": 28.0, "status": "추정", "source": "추정: EIA RECS 단독주택 가전·기타 전력 약 6,000 kWh/년 ÷ 약 215 m² - 검토 필요"},
        "NL": {"annual_kwh_m2": 20.0, "status": "추정", "source": "추정: 네덜란드 가구 가전 전력 약 2,400 kWh/년 ÷ 120 m² - 검토 필요"}},
    "misc_kwh_m2": {"value": 0.0, "source": "단독주택: 승강기·공용설비 없음", "status": "가정"}}
UP["education"] = {
    "label": "교육시설 (School)", "schedule": "office", "lpd_factor": 1.1,
    "occ_m2_per_person": 8.0, "epd_w_m2": 6.0, "oa_lps_person": 5.0, "oa_lps_m2": 0.6, "dhw_l_m2_day": 0.2,
    "water_l_person_day": 20.0, "op_start": 8, "op_end": 17, "op_days": 200,
    "heat_sp": 20.0, "heat_sb": 13.0, "cool_sp": 26.0, "cool_sb": 32.0,
    "source": "ASHRAE 62.1-2022 Table 6-1 교실(5 L/s·인 + 0.6 L/s·m²), DOE 프로토타입(Secondary School) 수준 부하밀도 근사, 운영 200일 가정",
    "status": "표준준용(근사) / 추정", "misc_kwh_m2": {"value": 1.0, "source": "추정", "status": "추정"}}
UP["hotel"] = {
    "label": "숙박시설 (Hotel)", "schedule": "residential", "lpd_factor": 0.9,
    "occ_m2_per_person": 25.0, "epd_w_m2": 5.0, "oa_lps_person": 2.5, "oa_lps_m2": 0.3, "dhw_l_m2_day": 2.5,
    "water_l_person_day": 200.0, "op_start": 0, "op_end": 24, "op_days": 365,
    "heat_sp": 21.0, "heat_sb": 18.0, "cool_sp": 25.0, "cool_sb": 28.0,
    "source": "ASHRAE 62.1-2022 호텔 객실(2.5 L/s·인 + 0.3 L/s·m²), 급탕: 객실당 약 100 L/일 ÷ 객실당 연면적 40 m² 가정, DOE 프로토타입(Small Hotel) 수준 근사",
    "status": "표준준용(근사) / 추정", "misc_kwh_m2": {"value": 4.0, "source": "추정(승강기·세탁·주방 일부)", "status": "추정"}}
UP["hospital"] = {
    "label": "의료시설 (Hospital)", "schedule": "24h", "lpd_factor": 1.5,
    "occ_m2_per_person": 20.0, "epd_w_m2": 15.0, "oa_lps_person": 2.5, "oa_lps_m2": 1.5, "dhw_l_m2_day": 2.0,
    "water_l_person_day": 300.0, "op_start": 0, "op_end": 24, "op_days": 365,
    "heat_sp": 22.0, "heat_sb": 22.0, "cool_sp": 24.0, "cool_sb": 24.0,
    "source": "ASHRAE/ASHE 170 병실 외기 2 ACH 수준을 연면적 평균 1.5 L/s·m²로 근사, DOE 프로토타입(Hospital) 수준 부하밀도 근사 - 실별 기준 별도 검토",
    "status": "표준준용(근사) / 추정", "misc_kwh_m2": {"value": 8.0, "source": "추정(승강기·의료가스·멸균 등 일부)", "status": "추정"}}
UP["warehouse"] = {
    "label": "물류시설 (Warehouse/Logistics)", "schedule": "office", "lpd_factor": 0.7,
    "occ_m2_per_person": 200.0, "epd_w_m2": 2.0, "oa_lps_person": 5.0, "oa_lps_m2": 0.3, "dhw_l_m2_day": 0.02,
    "water_l_person_day": 35.0, "op_start": 7, "op_end": 19, "op_days": 300,
    "heat_sp": 15.0, "heat_sb": 10.0, "cool_sp": 28.0, "cool_sb": 35.0,
    "source": "ASHRAE 62.1-2022 창고(5 L/s·인 + 0.3 L/s·m²), 반공조(난방 15°C/냉방 28°C) 상온 창고 가정 - 저온·냉동 창고는 별도 공정부하 입력 필요",
    "status": "표준준용(근사) / 추정", "misc_kwh_m2": {"value": 3.0, "source": "추정(도크·컨베이어·충전 일부)", "status": "추정"}}

KR_T1 = "건축물의 에너지절약설계기준 [별표1] 지역별 건축물 부위의 열관류율표 (국토교통부 고시, 2025.12 개정본 PDF에서 수치 확인. 제2024-421호(2024.8.8 시행)와 동일 수치) - 외기에 직접 면하는 경우"
B = df["baselines"]
B["KR"]["envelope_by_zone"] = {      # 공동주택 외 (비주거·단독주택): 외벽 / 지붕 / 바닥(바닥난방 아닌 경우) / 창
    "중부1": {"wall_u": 0.17, "roof_u": 0.15, "floor_u": 0.17, "win_u": 1.3},
    "중부2": {"wall_u": 0.24, "roof_u": 0.15, "floor_u": 0.20, "win_u": 1.5},
    "남부": {"wall_u": 0.32, "roof_u": 0.18, "floor_u": 0.25, "win_u": 1.8},
    "제주": {"wall_u": 0.41, "roof_u": 0.25, "floor_u": 0.33, "win_u": 2.2}}
B["KR"]["source"] = KR_T1 + " '공동주택 외' 값. 설비 효율·LPD는 국내 일반 설계 관행 기반 추정"
B["KR"]["status"] = "공식(외피) / 추정(설비)"
US = B["US"]["envelope_by_zone"]
for z, (w, r, f, wu, sh) in {"0": (0.70, 0.22, 0.6, 2.84, 0.22), "1": (0.70, 0.27, 0.6, 2.84, 0.23), "2": (0.48, 0.22, 0.6, 2.56, 0.25),
                             "3": (0.44, 0.22, 0.6, 2.38, 0.25), "4": (0.36, 0.18, 0.5, 2.16, 0.36), "5": (0.31, 0.18, 0.4, 2.16, 0.38),
                             "6": (0.28, 0.18, 0.4, 1.93, 0.38), "7": (0.28, 0.16, 0.3, 1.65, 0.40), "8": (0.21, 0.16, 0.3, 1.48, 0.40)}.items():
    US.setdefault(z, {"wall_u": w, "roof_u": r, "floor_u": f, "win_u": wu, "win_shgc": sh})
B["US"]["source"] += " / 기후대 0~8 숫자 키: 90.1-2019 Table 5.5 (철골벽·지붕 상부단열·고정창) IP→SI 환산 근사값(기억 기반 입력, 원문 확인 필요)"

RES_NOTE = "주거 기준설계: 외피는 법규 최소기준, 설비는 국가별 신축 주택 일반 사양 가정(추정)"
df["baselines_resi"] = {
    "KR": {
        "label": "대한민국 주거 기준설계 (에너지절약설계기준 최소 외피 + 콘덴싱 가스보일러·바닥난방 + 개별 에어컨)",
        "envelope_by_zone": {
            "house": B["KR"]["envelope_by_zone"],
            "residential": {"중부1": {"wall_u": 0.15, "roof_u": 0.15, "floor_u": 0.15, "win_u": 0.9},
                            "중부2": {"wall_u": 0.17, "roof_u": 0.15, "floor_u": 0.17, "win_u": 1.0},
                            "남부": {"wall_u": 0.22, "roof_u": 0.18, "floor_u": 0.22, "win_u": 1.2},
                            "제주": {"wall_u": 0.29, "roof_u": 0.25, "floor_u": 0.29, "win_u": 1.6}}},
        "house_floor_note": "단독주택 바닥(바닥난방): 0.15/0.17/0.22/0.29 적용",
        "house_floor_u": {"중부1": 0.15, "중부2": 0.17, "남부": 0.22, "제주": 0.29},
        "win_shgc": 0.55, "wwr": {"house": 0.20, "residential": 0.30}, "n50": 3.0, "lpd_w_m2": 2.5,
        "heating": {"type": "gas_boiler", "eff": 0.92}, "cooling": {"type": "chiller", "cop": 3.5},
        "sfp": {"house": 0.0, "residential": 1.0}, "hr_eff": {"house": 0.0, "residential": 0.7}, "economizer": True,
        "dhw": {"type": "gas", "eff": 0.88}, "hvac_system": "resi",
        "source": KR_T1 + " (단독주택='공동주택 외', 공동주택='공동주택' 값, 바닥은 바닥난방 기준). 설비: 가정용 콘덴싱보일러(대기관리권역법 2020.4 의무화, 효율 92% 수준), "
                  "공동주택 30세대 이상 기계환기 0.5회/h(건축물의 설비기준 등에 관한 규칙 제11조) → 열회수환기 가정, 단독주택 자연환기 가정. " + RES_NOTE,
        "status": "공식(외피) / 추정(설비)"},
    "US": {
        "label": "미국 주거 기준설계 (IECC 2021 처방기준 수준 + 가스 퍼니스·중앙 에어컨)",
        "envelope_by_zone": {z: {"wall_u": w, "roof_u": r, "floor_u": f, "win_u": wu, "win_shgc": sh} for z, (w, r, f, wu, sh) in {
            "0": (0.48, 0.20, 0.36, 2.84, 0.25), "1": (0.48, 0.20, 0.36, 2.84, 0.25), "2": (0.48, 0.15, 0.36, 2.27, 0.25),
            "3": (0.34, 0.15, 0.27, 1.70, 0.25), "4": (0.26, 0.14, 0.27, 1.70, 0.40), "5": (0.26, 0.14, 0.19, 1.70, 0.40),
            "6": (0.26, 0.14, 0.19, 1.70, 0.40), "7": (0.26, 0.14, 0.16, 1.70, 0.40), "8": (0.26, 0.14, 0.16, 1.70, 0.40)}.items()},
        "win_shgc": 0.40, "wwr": {"house": 0.15, "residential": 0.25}, "n50": 3.0, "n50_by_zone": {"0": 5.0, "1": 5.0, "2": 5.0}, "lpd_w_m2": 3.0,
        "heating": {"type": "gas_boiler", "eff": 0.80}, "cooling": {"type": "chiller", "cop": 3.5},
        "sfp": {"house": 0.5, "residential": 1.0}, "hr_eff": {"house": 0.0, "residential": 0.0}, "economizer": True,
        "dhw": {"type": "gas", "eff": 0.65}, "hvac_system": "resi",
        "source": "IECC 2021 Table R402.1.2 최대 U-factor(IP→SI 환산 근사, 기억 기반 입력 - 원문 확인 필요), 기밀 R402.4.1.2(3 ACH50, 기후대 0~2는 5 ACH50), "
                  "가스 퍼니스 AFUE 80%·에어컨 SEER 14 수준(계절 COP 3.5 근사), 가스 온수기 UEF 0.65. 주별 채택 판은 regulations.json US.STATE_CODES 참조. " + RES_NOTE,
        "status": "표준준용(근사) / 추정(설비)"},
    "NL": {
        "label": "네덜란드 주거 기준설계 (BBL 최소 외피 + 전기 히트펌프·열회수환기, 가스 없는 신축)",
        "envelope_by_zone": {"NL": {"wall_u": 0.21, "roof_u": 0.155, "floor_u": 0.26, "win_u": 1.65}},
        "win_shgc": 0.55, "wwr": {"house": 0.22, "residential": 0.30}, "n50": 2.0, "lpd_w_m2": 2.5,
        "heating": {"type": "ashp", "cop": 3.5}, "cooling": {"type": "chiller", "cop": 3.5},
        "sfp": {"house": 1.0, "residential": 1.0}, "hr_eff": {"house": 0.8, "residential": 0.8}, "economizer": True,
        "dhw": {"type": "hp", "eff": 2.5}, "hvac_system": "resi",
        "source": "BBL: Rc 외벽 4.7 / 지붕 6.3 / 바닥 3.7 m²K/W, 창호 U ≤ 1.65. 2018.7 이후 신축 주택 가스 연결 의무 폐지 → 전기 히트펌프·WTW(열회수환기) 일반화 가정. " + RES_NOTE,
        "status": "공식(외피) / 추정(설비)"}}

CC = df["construction_cost_m2"]
CC["KR"].update({"house": 2600000, "education": 2800000, "hotel": 3500000, "hospital": 4500000, "warehouse": 1200000})
CC["US"].update({"house": 2200, "education": 3800, "hotel": 3600, "hospital": 6500, "warehouse": 1400})
CC["NL"].update({"house": 2000, "education": 2400, "hotel": 2600, "hospital": 3800, "warehouse": 900})
for c in CC:
    if "v2 추가 용도" not in CC[c]["source"]:
        CC[c]["source"] += " / v2 추가 용도(단독주택·교육·숙박·의료·물류)도 공개 범위 기반 추정 - 사용자 입력 권장"
sv("defaults.json", df)

# ================================================================= regulations.json
rg = ld("regulations.json")
SB = "Staatsblad 2019, 501 (Besluit van 13 december 2019) tabel 5.1A = Bbl tabel 4.148A, 2021.1.1 시행"
rg["NL"]["BENG"]["limits"] = {
    "office": {"function": "kantoorfunctie", "BENG1": 90, "thr": 1.8, "slope": 30, "BENG2": 40, "BENG3": 30},
    "retail": {"function": "winkelfunctie", "BENG1": 70, "thr": 1.8, "slope": 30, "BENG2": 60, "BENG3": 30},
    "residential": {"function": "woonfunctie - woongebouw", "BENG1": 65, "thr": 1.83, "slope": 30, "slope_base": 55, "slope_from": 1.5,
                    "thr2": 3.0, "base2": 100, "slope2": 50, "BENG2": 50, "BENG3": 40},
    "house": {"function": "andere woonfunctie (grondgebonden woning)", "BENG1": 55, "thr": 1.5, "slope": 30, "thr2": 3.0, "base2": 100, "slope2": 50,
              "BENG2": 30, "BENG3": 50},
    "education": {"function": "onderwijsfunctie", "BENG1": 190, "thr": 1.8, "slope": 30, "BENG2": 70, "BENG3": 40},
    "hotel": {"function": "logiesfunctie in een logiesgebouw", "BENG1": 100, "thr": 1.8, "slope": 35, "BENG2": 130, "BENG3": 40},
    "hospital": {"function": "gezondheidszorgfunctie met bedgebied", "BENG1": 350, "thr": None, "slope": 0, "BENG2": 130, "BENG3": 30},
    "warehouse": None, "datacenter": None}
rg["NL"]["BENG"]["source"] = (SB + ". BENG1은 형태계수 Als/Ag(열손실면적/사용면적)에 따라 완화: 임계값 초과 시 기준값 + 기울기×(Als/Ag − 임계값). "
                              "industriefunctie·overige gebruiksfunctie(물류창고·데이터센터)는 BENG 요건 없음. 열용량이 작은 경량구조 +5 kWh/m² 완화는 미적용")
rg["NL"]["BENG"]["status"] = "공식(Staatsblad 원문 확인) / 프로그램의 BENG 지표값은 NTA 8800 인증 계산이 아닌 근사"
rg["NL"]["MPG"]["limits"].update({"house": 0.8, "education": None, "hotel": None, "hospital": None, "warehouse": None})
rg["NL"]["ENVELOPE"] = {"wall_u": 0.21, "roof_u": 0.155, "floor_u": 0.26, "win_u": 1.65,
                        "source": "BBL(Besluit bouwwerken leefomgeving) 신축 최소 열저항 Rc: 외벽 4.7 / 지붕 6.3 / 바닥 3.7 m²K/W, 창·문 U ≤ 1.65 W/m²K", "status": "공식(요약)"}
rg["KR"]["ENVELOPE"] = {
    "label": "건축물의 에너지절약설계기준 [별표1] 지역별 건축물 부위의 열관류율 (외기 직접, W/m²K 이하)",
    "non_apartment": {"wall_u": {"중부1": 0.17, "중부2": 0.24, "남부": 0.32, "제주": 0.41}, "roof_u": {"중부1": 0.15, "중부2": 0.15, "남부": 0.18, "제주": 0.25},
                      "floor_u": {"중부1": 0.17, "중부2": 0.20, "남부": 0.25, "제주": 0.33}, "floor_u_heated": {"중부1": 0.15, "중부2": 0.17, "남부": 0.22, "제주": 0.29},
                      "win_u": {"중부1": 1.3, "중부2": 1.5, "남부": 1.8, "제주": 2.2}},
    "apartment": {"wall_u": {"중부1": 0.15, "중부2": 0.17, "남부": 0.22, "제주": 0.29}, "roof_u": {"중부1": 0.15, "중부2": 0.15, "남부": 0.18, "제주": 0.25},
                  "floor_u": {"중부1": 0.17, "중부2": 0.20, "남부": 0.25, "제주": 0.33}, "floor_u_heated": {"중부1": 0.15, "중부2": 0.17, "남부": 0.22, "제주": 0.29},
                  "win_u": {"중부1": 0.9, "중부2": 1.0, "남부": 1.2, "제주": 1.6}},
    "regions": {"중부1": "강원특별자치도(고성·속초·양양·강릉·동해·삼척 제외), 경기도(연천·포천·가평·남양주·의정부·양주·동두천·파주), 충청북도(제천), 경상북도(봉화·청송)",
                "중부2": "서울·대전·세종·인천, 강원(고성·속초·양양·강릉·동해·삼척), 경기도(중부1 8개 시·군 제외), 충북(제천 제외), 충남, 경북(봉화·청송·울진·영덕·포항·경주·청도·경산 제외), 전북, 경남(거창·함양), 대구(군위)",
                "남부": "부산, 대구(군위 제외), 울산, 광주, 전남, 경북(울진·영덕·포항·경주·청도·경산), 경남(거창·함양 제외)", "제주": "제주특별자치도"},
    "source": KR_T1 + " 및 비고(지역 구분). 건축물의 설비기준 등에 관한 규칙 제21조(열손실방지)에 따라 적용",
    "status": "공식(별표 PDF 확인) - 최신 고시 번호·시행일은 국가법령정보센터에서 확인 필요"}
rg["KR"]["ZONING"] = {"label": "용도지역별 건폐율·용적률 법정 상한 (국토의 계획 및 이용에 관한 법률 시행령 제84조·제85조)",
                      "source": "국토계획법 시행령 제84조(건폐율)·제85조(용적률) 상한값(기억 기반 입력 - 원문 확인 필요). 실제 한도는 시·군 도시계획조례 및 지구단위계획으로 정함",
                      "status": "공식(법정 상한, 요약) / 조례 한도는 별도 확인"}
ICC_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icode_adoption_2026-04.json")     # parse_icode_chart.py 추출 결과
icc = json.load(open(ICC_JSON, encoding="utf-8")) if os.path.exists(ICC_JSON) else None
if icc:
    ab = {"Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE",
          "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA",
          "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
          "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ",
          "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR",
          "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT",
          "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY"}

    def lab(v):
        v = (v or "").strip()
        if not v:
            return "주 전체 채택 없음(표 공란)"
        if v == "X":
            return "주 전체 의무 아님 - 일부 지자체·기관만 채택(home rule)"
        if v == "specific":
            return "주 자체 코드(State-specific)"
        if v[:2].isdigit() and len(v) == 2:
            return f"IECC 20{v}"
        return v.replace("18 &", "IECC 2018 &") if v.startswith("18 &") else ("ASHRAE " + v if v.startswith("90.1") else v)
    rg["US"]["STATE_CODES"] = {
        "label": "주별 에너지코드 채택 현황 (IECC 주거 / IECC 상업 또는 ASHRAE 90.1)",
        "states": {ab[k]: {"name": k, "residential": lab(v["IECC-R"]), "commercial": lab(v["IECC-C"])} for k, v in icc.items() if k in ab},
        "source": "ICC 'International Codes - Adoption by State' (April 2026) 표를 좌표 기반으로 자동 추출(tools/parse_icode_chart.py). "
                  "주 개정(amendments)·지자체 상향 코드(stretch code)는 미반영. DOE Building Energy Codes Program 주별 현황 페이지는 자동 접근이 차단되어 대조하지 못함",
        "source_url": "https://www.iccsafe.org/adoptions",
        "status": "2차자료(자동 추출) - 인허가 관청(AHJ)에서 적용 판·개정 확인 필요"}
rg["US"]["CODE"]["label"] = "에너지 코드 (ASHRAE 90.1 / IECC - 주·지자체별 채택 판 상이)"
sv("regulations.json", rg)

# ================================================================= tariffs.json
tf = ld("tariffs.json")
tf["_meta"]["updated"] = "2026-11-10"
tf["KR"]["electricity"]["residential_low"] = {
    "label": "한전 주택용 전력(저압) 누진제", "type": "kr_residential",
    "tiers_other": [[200, 910, 120.0], [400, 1600, 214.6], [1e18, 7300, 307.3]],
    "tiers_summer": [[300, 910, 120.0], [450, 1600, 214.6], [1e18, 7300, 307.3]],
    "summer_months": [7, 8], "adders_per_kwh": {"climate_env": 9.0, "fuel_adjust": 5.0},
    "taxes": {"vat": 0.10, "power_fund": 0.027}, "net_metering": True,
    "source": "한전 주택용 전력(저압) 누진 3단계: 기타계절 200/400 kWh, 하계(7~8월) 300/450 kWh, 기본요금 910/1,600/7,300원, 전력량 120.0/214.6/307.3원/kWh "
              "(2023.5.16 이후 동결, 2026년 뉴스·요금계산 자료로 확인한 2차자료). 기후환경 9.0원·연료비조정 +5.0원·전력기금 2.7%·부가세 10%. "
              "슈퍼유저(동·하계 1,000 kWh 초과 736.2원) 요금과 복지할인은 미반영. 태양광은 상계거래(월 단위 순사용량 정산) 가정",
    "base_date": "2023-05-16", "status": "2차자료(요금 수치) - 한전ON 요금표로 확인 권장"}
tf["KR"]["gas_residential"] = {
    "label": "도시가스 주택용(난방·취사) 서울 소매", "per_mj": 22.2954, "fixed_month": 1250, "taxes": {"vat": 0.10},
    "source": "서울 주택용 도시가스 소매요금 22.2954원/MJ (2024.8.1 인상 보도 기준, 이후 변동 미확인). 참고: 삼천리 경기 22.6226원/MJ(2026.9, 2차자료). 기본요금 1,250원/월은 추정",
    "base_date": "2024-08-01", "status": "2차자료 - 공급사 요금표 확인 필요"}
tf["US"]["electricity"]["eia_residential_avg"] = {
    "label": "EIA 주거용 평균 단가 (전국 평균)", "type": "flat", "per_kwh": 0.1804, "basic_per_kw_month": 0.0, "fixed_month": 0.0, "taxes": {},
    "source": "U.S. EIA Electric Power Monthly Table 5.3 - Residential 12개월 이동평균(2026년 8월까지) 18.04¢/kWh (2026.10.23 발표, 잠정치)",
    "source_url": "https://www.eia.gov/electricity/monthly/epm_table_grapher.php?t=epmt_5_3", "base_date": "2026-08",
    "status": "공식 통계(전국 평균) - 실제 유틸리티 요금표 아님"}
tf["US"]["gas_residential"] = {
    "label": "천연가스 주거용 평균 (EIA)", "per_kwh": 0.0505, "fixed_month": 0, "taxes": {},
    "source": "U.S. EIA Natural Gas Prices - Residential 2025 연평균 $15.34/Mcf (1 Mcf ≈ 303.9 kWh 환산), 2026.10.30 발표",
    "source_url": "https://www.eia.gov/dnav/ng/hist/n3010us3A.htm", "base_date": "2025", "status": "공식 통계(전국 평균)"}
tf["NL"]["electricity"]["nl_household"] = {
    "label": "네덜란드 가정용 전력 (공급가 + 에너지세 2026 + 부가세 21%)", "type": "nl_banded",
    "supply_per_kwh": 0.1323, "eb_bands": [[10000, 0.09161], [50000, 0.06671], [10000000, 0.03735], [1e18, 0.00379]],
    "network_per_kw_year": 0.0, "fixed_year": 400.0, "tax_reduction_year": 519.80, "taxes": {"vat": 0.21}, "force_vat": True,
    "source": "CBS StatLine 85592NED '소비자 평균 에너지요금' 2026년 10월(잠정) 변동 공급단가 €0.1601/kWh(부가세 포함 → 제외 €0.1323), "
              "Belastingdienst 에너지세 2026 €0.09161/kWh·감면 €519.80(부가세 제외). 계통·고정비 €400/년(부가세 제외)은 추정",
    "source_url": "https://www.cbs.nl/nl-nl/cijfers/detail/85592NED", "base_date": "2026-10",
    "status": "공식 통계(공급가·에너지세) / 추정(계통요금)"}
tf["NL"]["gas_residential"] = {
    "label": "네덜란드 가정용 가스 (공급가 + 에너지세 2026 + 부가세 21%)", "type": "nl_banded",
    "supply_per_m3": 0.5756, "eb_bands_m3": [[170000, 0.60066], [1000000, 0.33085], [10000000, 0.21396], [1e18, 0.05313]],
    "kwh_per_m3": 9.769, "fixed_year": 220.0, "taxes": {"vat": 0.21}, "force_vat": True,
    "source": "CBS 85592NED 2026년 10월(잠정) 가스 변동 공급단가 €0.6965/m³(부가세 포함 → 제외 €0.5756), Belastingdienst 에너지세 2026 €0.60066/m³. 고정비는 추정",
    "base_date": "2026-10", "status": "공식 통계(공급가·에너지세) / 추정(고정비)"}
sv("tariffs.json", tf)
print("patched")


