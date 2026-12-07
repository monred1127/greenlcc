"""설계 대안 모듈 테스트: 경기도 단독주택 기준안 → 대안(창호·단열·히트펌프·태양광·ESS) EnergyPlus 재해석 → 증감 공사비·LCC 비교."""
import copy
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import building, design  # noqa: E402

inp = building.default_inputs("KR_Seoul", "house")
inp["project"].update(name="경기 단독주택 테스트", mode="detailed")
inp["geometry"].update(gfa=150.0, floors=2)
inp["systems"]["occupants"] = 4
base = design.simulate(inp, label="기준안")
f = lambda v: f"{v:,.0f}"
print("BASE", base["source"], f"{base['elapsed_s']}s", "EUI %.1f" % base["annual"]["eui"], "난방 %.1f 냉방 %.1f kWh/m²" % (base["thermal"]["heat_kwh_m2"], base["thermal"]["cool_kwh_m2"]),
      "전력", f(base["annual"]["elec_kwh"]), "가스", f(base["annual"]["fuel_kwh"]), "요금", f(base["energy_cost"]), "공사비", f(base["construction_cost"]))
print("  peak", {k: (round(v, 2) if isinstance(v, float) else v) for k, v in base["peak"].items() if k != "cond"})
print("  end use", {k: round(v) for k, v in base["end_use"].items()})
print("  bill", {k: round(v) for k, v in base["bill"]["items"].items()})
print("  regs", [(r["항목"], r["판정"]) for r in base["regs"]])
print("  LCC", {n: f(v) for n, v in design.lcc_alone(base).items()})

ALTS = {
    "A1 고성능 창호(U1.0)": {"envelope": {"win_u": 1.0}},
    "A2 외벽 단열 강화(U0.15)": {"envelope": {"wall_u": 0.15}},
    "A3 창호+단열": {"envelope": {"win_u": 1.0, "wall_u": 0.15}},
    "A4 공기열 히트펌프": {"systems": {"heat_type": "ashp", "heat_eff": 3.2}},
    "A5 태양광 3kWp": {"systems": {"pv_kwp": 3.0}},
    "A6 태양광 3kWp + ESS 5kWh": {"systems": {"pv_kwp": 3.0, "ess_kwh": 5.0}},
    "A7 방향 90° 회전": {"geometry": {"orientation": 90.0}},
    "A8 창면적비 0.35": {"geometry": {"wwr": 0.35}},
}
res = {}
for name, ch in ALTS.items():
    i2 = copy.deepcopy(inp)
    for sec, dd in ch.items():
        i2[sec].update(dd)
    a = design.simulate(i2, label=name)
    c = design.compare(base, a)
    res[name] = (a, c)
    i20 = c["ind"][20]
    print(f"{name:28s} EUI {a['annual']['eui']:6.1f} 요금 {f(a['energy_cost']):>10s} 절감 {f(c['energy_saving']):>9s} 증감공사비 {f(c['capex_inc']):>11s} "
          f"회수 {('%.1f' % i20['simple_payback']) if i20['simple_payback'] is not None else '-':>5s}년 NPV20 {f(i20['npv']):>11s} "
          f"피크 난방 {a['peak']['design_heat_kw']:.2f} 냉방 {a['peak']['design_cool_kw']:.2f} kW")
s1 = res["A1 고성능 창호(U1.0)"][1]["energy_saving"]
s2 = res["A2 외벽 단열 강화(U0.15)"][1]["energy_saving"]
s3 = res["A3 창호+단열"][1]["energy_saving"]
print("상호작용: 창호 %s + 단열 %s = %s (단순합) vs 동시 적용 %s" % (f(s1), f(s2), f(s1 + s2), f(s3)))
print("rows A3:", [(r[0], round(r[1], 1), r[2], r[3], round(r[4])) for r in res["A3 창호+단열"][1]["rows"]])
print("ESS:", res["A6 태양광 3kWp + ESS 5kWh"][0]["ess"])
