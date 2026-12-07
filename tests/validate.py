"""검증 스크립트: 산식·단위·요금·점수·EnergyPlus 정합성 점검 → docs/검증보고서.md 생성."""
import json
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import analysis, building, db, economics, energy, eplus, inputs_io, reports, scoring, tariff, weather  # noqa

lines = ["# GreenLCC 검증 보고서", "", f"실행일시: {time.strftime('%Y-%m-%d %H:%M')}  ", f"EnergyPlus: {db.eplus_version()}", ""]
fails = 0


def check(name, ok, detail=""):
    global fails
    lines.append(f"| {'✅' if ok else '❌'} | {name} | {detail} |")
    if not ok:
        fails += 1
    print(("OK  " if ok else "FAIL"), name, detail)


lines += ["## 1. 경제성 산식", "", "| 결과 | 항목 | 상세 |", "|---|---|---|"]
# 1-1 연금계수: 성장 0, r=5%, 20년 → 12.4622
af = economics.annuity_factor(0.05, 0.0, 20)
check("연금현가계수 (r=5%, g=0, 20년) = 12.4622", abs(af - 12.4622) < 1e-3, f"{af:.4f}")
# 1-2 NPV 수기계산 대조
opt = {"capex_inc": 1000.0, "energy_cost": 800.0, "water_cost": 0.0, "maint_inc": 10.0, "green_power": 0.0, "components": []}
base = {"energy_cost": 1000.0, "water_cost": 0.0}
ec = {"discount_rate": 0.05, "inflation": 0.02, "escalation_rate": 0.03}
ind = economics.indicators(opt, base, ec, 10, 0.0)
hand = -1000 + sum((200 * 1.03 ** (t - 1) - 10 * 1.02 ** (t - 1)) / 1.05 ** t for t in range(1, 11))
check("NPV = 수기계산 (10년, 상승률 3%·물가 2%·할인 5%)", abs(ind["npv"] - hand) < 1e-6, f"{ind['npv']:.4f} vs {hand:.4f}")
check("단순회수기간 = 1000/(200-10) = 5.263", abs(ind["simple_payback"] - 1000 / 190) < 1e-9, f"{ind['simple_payback']:.3f}")
import numpy_financial as npf
irr_hand = npf.irr([-1000] + [200 * 1.03 ** (t - 1) - 10 * 1.02 ** (t - 1) for t in range(1, 11)])
check("IRR = numpy_financial 직접계산", abs(ind["irr"] - irr_hand) < 1e-9, f"{ind['irr'] * 100:.3f}%")
check("NPV = 기준 LCC − 대안 LCC (항등식)", abs(ind["npv"] - ind["lcc_saving"]) < 1e-6, f"{ind['lcc_saving']:.4f}")
# 교체·잔존가치: 수명 15년, 30년 분석 → 15년차 1회 교체, 잔존 0
o2 = dict(opt, components=[{"life": 15, "capex": 100.0, "replace_fraction": 1.0}])
cf = economics.cashflows(o2, base, ec, 30)
check("수명 15년 장비: 15년차 교체(물가반영)·30년 말 잔존가치 0", abs(cf["replacement"][15] + 100 * 1.02 ** 15) < 1e-9 and abs(cf["residual"][30]) < 1e-9,
      f"교체 {cf['replacement'][15]:.2f}, 잔존 {cf['residual'][30]:.2f}")
cf = economics.cashflows(o2, base, ec, 20)
check("수명 15년 장비: 20년 분석 시 잔존가치 = 교체액×10/15", abs(cf["residual"][20] - 100 * 1.02 ** 15 * 10 / 15) < 1e-9, f"{cf['residual'][20]:.2f}")

lines += ["", "## 2. 요금 계산", "", "| 결과 | 항목 | 상세 |", "|---|---|---|"]
inp = building.complete_inputs(building.default_inputs("KR_Seoul", "office"))
flat = np.full(8760, 400.0)   # 400 kW 일정
B = tariff.bill("KR", flat, np.zeros(8760), 0, 0, inp)
t = db.load("tariffs.json")["KR"]["electricity"]["general_eul_hvA_opt2"]
rate = tariff.kr_rate_hourly(t)
energy_hand = (400 * rate).sum()
basic_hand = 8320 * 400 * 12
tot_hand = (energy_hand + basic_hand) * (1 + 0.10 + 0.027)
check("KEPCO 일반용(을) 고압A 선택Ⅱ 400kW 일정부하 연간요금 수기대조", abs(B["energy_total"] - tot_hand) < 1, f"{B['energy_total']:,.0f}원 (평균 {B['energy_total'] / (400 * 8760):.1f}원/kWh)")
per = tariff.kr_period_hourly(t)
check("TOU 시간대 수: 평일 1월 오전 10시 = 최대부하(겨울)", per[24 * 1 + 10] == "peak", per[24 * 1 + 10])
check("TOU 일요일 전시간 경부하", all(per[24 * 6 + h] == "off" for h in range(24)))
inl = building.complete_inputs(building.default_inputs("NL_Amsterdam", "office"))
Bn = tariff.bill("NL", np.full(8760, 50.0), np.zeros(8760), 0, 0, inl)
q = 50 * 8760
eb = 10000 * 0.09161 + 40000 * 0.06671 + (q - 50000) * 0.03735
check("NL 에너지세 2026 구간 누진 계산", abs(Bn["items"]["Energiebelasting 2026"] - eb) < 1e-6, f"€{eb:,.2f}")
Bu = tariff.bill("US", np.full(8760, 100.0), np.zeros(8760), 30388.0, 0, building.complete_inputs(building.default_inputs("US_Chicago", "office")))
check("US 평균단가×사용량 + 가스 $10.98/Mcf 환산", abs(Bu["items"]["Energy charge"] - 876000 * 0.1385) < 1e-6 and abs(Bu["items"]["Natural gas"] - 30388 * 0.0361) < 1e-6,
      f"전력 ${Bu['items']['Energy charge']:,.0f}, 가스 ${Bu['items']['Natural gas']:,.0f}")

lines += ["", "## 3. 에너지 계산 단위·물리 점검", "", "| 결과 | 항목 | 상세 |", "|---|---|---|"]
d = building.make_design(inp)
wx = weather.load(weather.epw_path_for_city("KR_Seoul"))
th = energy.thermal_quick(d, wx)
hr = energy.plant(d, wx, th)
light_hand = d["lpd"] * d["geo"]["gfa"] * energy.schedules(d)["light"].sum() / 1000
check("조명 연간 kWh = LPD×면적×스케줄합/1000", abs(hr["light_e"].sum() - light_hand) < 1e-6, f"{light_hand:,.0f} kWh")
dhw_hand = d["dhw_l_m2_day"] * d["geo"]["gfa"] * 4.186 * 45 / 3600 * 365 / d["dhw_eff"]
check("급탕(운영일 기준) 연간 연료 ≤ 365일 기준 상한", hr["dhw_g"].sum() <= dhw_hand + 1, f"{hr['dhw_g'].sum():,.0f} ≤ {dhw_hand:,.0f} kWh")
y = energy.pv_yield_h(wx).sum()
check("PV 비발전량 900~1,400 kWh/kWp (서울, 경사 20°, PR 0.8)", 900 < y < 1400, f"{y:.0f} kWh/kWp")
wxa = weather.load(weather.epw_path_for_city("NL_Amsterdam"))
ya = energy.pv_yield_h(wxa).sum()
check("PV 비발전량 750~1,050 kWh/kWp (암스테르담)", 750 < ya < 1050, f"{ya:.0f} kWh/kWp")
s = wx.summary()
check("서울 EPW 연평균기온 11~15°C, HDD18 2,300~3,300", 11 < s["annual_mean_t"] < 15 and 2300 < s["hdd18"] < 3300, f"{s['annual_mean_t']}°C, HDD {s['hdd18']}")

lines += ["", "## 4. EnergyPlus 실행 및 간편모델 비교", "", "| 결과 | 항목 | 상세 |", "|---|---|---|"]
comp = []
for city in ("KR_Seoul", "NL_Amsterdam", "US_Chicago"):
    ii = building.complete_inputs(building.default_inputs(city, "office"))
    dd = building.make_design(ii)
    w = weather.load(weather.epw_path_for_city(city))
    the, lg = eplus.run(dd, w, weather.epw_path_for_city(city), "validate_" + city)
    ok = the is not None
    check(f"EnergyPlus 정상 종료 ({city}, Severe 0)", ok and lg["severe"] == 0, f"{lg['elapsed_s']}초, 경고 {lg['warnings']}")
    if ok:
        tq = energy.thermal_quick(dd, w)
        tbl = open(os.path.join(lg["run_dir"], "eplustbl.htm"), encoding="latin-1").read()
        check(f"E+ 조명 kWh = 간편모델 조명 kWh (스케줄·Multiplier 정합) ({city})", abs(the["light_h"].sum() - tq["light_h"].sum()) / tq["light_h"].sum() < 1e-4,
              f"{the['light_h'].sum():,.0f} kWh")
        comp.append((city, the["QH_h"].sum() / dd["geo"]["gfa"], tq["QH_m"].sum() / dd["geo"]["gfa"], the["QC_h"].sum() / dd["geo"]["gfa"], tq["QC_m"].sum() / dd["geo"]["gfa"]))
lines += ["", "간편모델 vs EnergyPlus 냉난방 요구량(kWh/m²·년, 기준설계):", "", "| 도시 | 난방 E+ | 난방 간편 | 냉방 E+ | 냉방 간편 |", "|---|---|---|---|---|"]
for c in comp:
    lines.append(f"| {c[0]} | {c[1]:.1f} | {c[2]:.1f} | {c[3]:.1f} | {c[4]:.1f} |")
lines.append("")
lines.append("→ 간편모델은 내부발열이 큰 업무시설에서 난방을 과대평가하는 경향이 있습니다(층별 단일존·월간 이용효율 근사). "
             "정밀 모드는 EnergyPlus 결과로 보정계수를 산정하고 최종 후보안을 EnergyPlus로 재해석하므로 이 편차가 결과에 남지 않습니다. "
             "간편 모드 결과는 '추정'으로 해석해야 합니다.")

lines += ["", "## 5. 인증 점수·최적화 점검", "", "| 결과 | 항목 | 상세 |", "|---|---|---|"]
for sid, s_ in db.schemes().items():
    tot = sum(c["max"] for c in s_["credits"] if not c.get("bonus") and not c.get("cap_group"))
    groups = {}
    for c in s_["credits"]:
        if c.get("cap_group"):
            groups[c["cap_group"]] = c["group_max"]
    tot += sum(groups.values())
    if s_["family"] == "LEED":
        check(f"{sid} 배점 합계 110점", tot == 110, f"{tot}")
    elif s_["family"] == "BREEAM-NL":
        cats = {}
        for c in s_["credits"]:
            cats[c["cat"]] = cats.get(c["cat"], 0) + c["max"]
        exp = {"MAN": 20, "HEA": 24, "ENE": 29, "TRA": 11, "WAT": 9, "MAT": 18, "WST": 9, "LE": 11, "POL": 12}
        check("BREEAM-NL 업무시설 카테고리별 최대 크레딧 (v6.1.1 Table 6 집계)", all(cats.get(k) == v for k, v in exp.items()), str(cats))
        check("BREEAM-NL 가중치 합 100%", sum(s_["category_weights"].values()) == 100)
    else:
        check("G-SEED 분야 배점(가중치) 합계 100점", sum(s_["category_weights"].values()) == 100, f"항목 원배점 합 {tot}점 → 분야 배점으로 환산")
for city, use in (("KR_Seoul", "office"), ("NL_Amsterdam", "office"), ("US_Chicago", "office")):
    R = analysis.run_analysis(building.default_inputs(city, use))
    for o in R["options"]:
        if o.get("feasible"):
            ok = o["score_final"] + 1e-6 >= o["min"]
            sumc = o["energy_score"] + o["site_score"] + o["measure_score"]
            check(f"{city} {o['scheme']} {o['grade']}: 점수합 일치(공동상한 차감 허용)·기준 충족", ok and sumc + 1e-6 >= o["score_final"],
                  f"{o['score_final']:.2f} ≥ {o['min']}")
    feas = [o for o in R["options"] if o.get("feasible")]
    for fam in {o["scheme"] for o in feas}:
        caps = [o["capex_inc"] for o in feas if o["scheme"] == fam]
        lccs = [o["ind"][20]["lcc"] for o in feas if o["scheme"] == fam]
        check(f"{city} {fam}: 상위 등급일수록 LCC 비감소(최적화 일관성)", all(lccs[k] <= lccs[k + 1] + 1 for k in range(len(lccs) - 1)),
              " / ".join(f"{v / 1e6:,.1f}M" for v in lccs))

lines += ["", "## 6. Excel 보고서 수식 재계산 대조 (Microsoft Excel COM)", "", "| 결과 | 항목 | 상세 |", "|---|---|---|"]
R = analysis.run_analysis(building.default_inputs("KR_Seoul", "office"))
x = reports.excel_report(R)
out = os.path.join(ROOT, "outputs")
os.makedirs(out, exist_ok=True)
xp = os.path.join(out, "_validate.xlsx")
open(xp, "wb").write(x)
lines.append(f"Excel 파일: `{xp}` — 아래 대조는 시스템 Python(pywin32)으로 Excel을 실행해 재계산 후 비교")
json.dump({o["scheme"] + "|" + o["grade"]: o["ind"][R["lcc_years"]]["npv"] for o in R["options"] if o.get("feasible")},
          open(os.path.join(out, "_validate_npv.json"), "w", encoding="utf-8"), ensure_ascii=False)
open(os.path.join(ROOT, "docs", "_validate_part.md"), "w", encoding="utf-8").write("\n".join(lines))
print("FAILS", fails)
