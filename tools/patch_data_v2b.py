"""주거 모델 검증에 따른 기본값 보강(재실밀도·인원 기준 급탕·냉방 가동률·가전 부하). 재실행해도 결과가 같다."""
import json
import os

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "data", "defaults.json")
d = json.load(open(P, encoding="utf-8"))
UP = d["use_profiles"]
UP["residential"]["occ_m2_per_person"] = 45.0
UP["residential"]["occ_note"] = "세대당 연면적 약 112 m²(전용 84 m², 전용률 75%) ÷ 평균 가구원 2.5인 가정(추정). 거주 인원을 입력하면 그 값을 사용"
for u in ("house", "residential"):
    UP[u]["dhw_l_person_day"] = 50.0
    UP[u]["dhw_note"] = "주거 급탕: 1인 50 L/일(45K 승온) - 면적이 아니라 인원 기준(주거 급탕 설계 통상 범위 40~60 L/인·일, 추정)"
UP["residential"]["epd_by_country"]["KR"].update(annual_kwh_m2=22.0, status="추정(통계 정합)",
    source="추정: 한전 주택용 가구당 월평균 사용량 333~363 kWh(2023·2024년 8월, 한전 발표)와 정합하도록 세대당 가전·취사 전력 약 2,500 kWh/년 ÷ 세대당 연면적 112 m²")
UP["residential"]["epd_by_country"]["NL"].update(annual_kwh_m2=18.0, status="추정(통계 정합)",
    source="추정: CBS 81528NED 아파트 전력 공급량 약 2,000 kWh/호(2019~2021)에서 조명·환기분을 뺀 가전분 ÷ 호당 연면적 약 90 m²")
UP["house"]["epd_by_country"]["NL"].update(annual_kwh_m2=18.0, status="추정(통계 정합)",
    source="추정: CBS 81528NED 단독주택 전력 공급량 약 4,060 kWh/호(2019~2021)에서 조명·펌프분을 뺀 가전분 ÷ 170 m²(면적 가정)")
R = d["baselines_resi"]
for c, (v, src) in {"KR": (0.5, "한국 1인당 냉방 전력 191.5 kWh(2022, 보도 인용)가 '전 공간 26°C 상시 냉방' 모델값의 약 절반 → 거주자가 일부 공간·시간만 냉방하는 행태를 가동률 0.5로 반영(실측통계 기반 추정)"),
                    "US": (1.0, "중앙 냉방(central AC) 상시 온도제어 가정"),
                    "NL": (0.5, "네덜란드 주택은 냉방 보급률이 낮고 부분 사용 - 추정")}.items():
    R[c]["cool_use_frac"] = v
    R[c]["cool_use_source"] = src
json.dump(d, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("ok")
