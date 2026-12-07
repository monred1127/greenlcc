"""비용 계산 독립 검증(에너지 해석과 분리): ① 한전 주택용 누진요금 산식 ↔ 한전 발표 가구 평균 요금, ② 미국 주거 에너지비 ↔ EIA RECS,
③ 기준 공사비 단가 ↔ 실제 프로젝트 공사비(물가 환산은 가정). 결과: outputs/validation/costs.json"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import db, tariff  # noqa: E402

out = []
t = tariff.tariff_data("KR")["electricity"]["residential_low"]
mult = 1 + t["taxes"]["power_fund"] + t["taxes"]["vat"]
for kwh, obs, lab in ((363, 63610, "2024년 8월 주택용 가구당 평균 363 kWh → 평균 요금 63,610원 (한전 발표, 뉴시스 2024-09-09)"),
                      (333, 56110, "2023년 8월 가구당 평균 333 kWh → 약 56,110원 (2024년 대비 7,500원 적다는 동 보도에서 역산)")):
    pred = tariff.kr_resi_month(t, kwh, 7) * mult
    out.append({"항목": "한전 주택용 누진요금(8월, 1가구)", "입력": f"{kwh} kWh", "관측": obs, "프로그램": round(pred), "오차_%": (pred / obs - 1) * 100,
                "출처": lab, "검증수준": "요금 산식 검증(사용량이 주어졌을 때의 요금) - 독립 자료"})
r = json.load(open(os.path.join(ROOT, "outputs", "validation", "resi_after.json"), encoding="utf-8"))
us = next(x for x in r if x["id"] == "US_SFD_RECS")
out.append({"항목": "미국 단독주택 연간 에너지비 ($/m²)", "입력": "RECS 평균 주택(210 m², 재고 수준 가정 입력)", "관측": us["obs"]["cost_m2"], "프로그램": round(us["pred"]["cost_m2"], 2),
            "오차_%": us["err_pct"]["cost_m2"], "출처": "EIA RECS 2020 Table CE1.1: $0.97/ft² ($2,205/가구). 프로그램 요금은 2025~2026 EIA 평균 단가(전력 18.04¢, 가스 $15.34/Mcf)",
            "검증수준": "에너지 사용량 오차(+12.6%)와 2020→2026 요금 상승이 함께 반영된 비교 - 참고 수준"})
D = db.load("defaults.json")["construction_cost_m2"]
for name, obs, year, idx in (("NREL RSF (업무, 2010 준공)", 2783, 2010, 1.55), ("GSA Federal Center South 1202 (업무, 2013)", 3502, 2013, 1.45)):
    pred = D["US"]["office"]
    out.append({"항목": f"미국 업무시설 기준 공사비 $/m² — {name}", "입력": f"실제 ${obs:,}/m² × 물가 환산 {idx} (가정)", "관측": round(obs * idx), "프로그램": pred,
                "오차_%": (pred / (obs * idx) - 1) * 100, "출처": "실제 공사비: 검증 DB(validation_projects.json) / 환산계수: 미국 건설물가 상승을 연 3% 내외로 본 가정(공식 지수 미적용)",
                "검증수준": "경향 확인(고성능 정부 청사 2건, 환산계수 가정) - 검증 완료 아님"})
json.dump(out, open(os.path.join(ROOT, "outputs", "validation", "costs.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for o in out:
    print(f"{o['항목'][:44]:44s} 관측 {o['관측']:>10,} 프로그램 {o['프로그램']:>10,} 오차 {o['오차_%']:+.1f}%")
