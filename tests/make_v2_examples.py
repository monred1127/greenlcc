"""v2 예제: 경기도 단독주택(150 m², 2층, 4인) - 기준안·대안·최적화·보고서까지 전체 흐름을 실행해 예제 입력과 보고서를 생성."""
import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import building, design, inputs_io, optimize, reports_v2  # noqa: E402

inp = building.default_inputs("KR_Suwon", "house")
inp["project"].update(name="경기도 단독주택 150㎡ (예제)", mode="detailed")
inp["geometry"].update(gfa=150.0, floors=2, site_area=330.0)
inp["systems"]["occupants"] = 4
inp["site"]["zoning"] = {"name": "제1종일반주거지역", "bcr": 60, "far": 200}
open(os.path.join(ROOT, "examples", "12_경기도_단독주택_150m2.json"), "w", encoding="utf-8").write(inputs_io.to_json(inp))
base = design.simulate(inp, label="기준안")
ALTS = {"A1 고성능 창호(U 1.0)": {"envelope": {"win_u": 1.0}}, "A2 외벽 단열 강화(U 0.15)": {"envelope": {"wall_u": 0.15}},
        "A3 창호+단열": {"envelope": {"win_u": 1.0, "wall_u": 0.15}}, "A4 공기열 히트펌프": {"systems": {"heat_type": "ashp", "heat_eff": 3.2}},
        "A5 태양광 3 kWp": {"systems": {"pv_kwp": 3.0}}, "A6 열회수환기(효율 0.75)": {"systems": {"hr_eff": 0.75}}}
alts = {}
for name, ch in ALTS.items():
    i2 = copy.deepcopy(inp)
    for sec, dd in ch.items():
        i2[sec].update(dd)
    r = design.simulate(i2, label=name)
    alts[name] = {"inp": i2, "res": r, "cmp": design.compare(base, r), "changes": [f"{k}={v}" for dd in ch.values() for k, v in dd.items()]}
ctx = optimize.run(inp)
opt = []
for ob, lab in optimize.OBJECTIVES.items():
    i = optimize.pick(ctx, ob, optimize.feasible(ctx, min_save_pct=20.0 if ob == "capex" else None))
    if i is not None:
        opt.append(dict(optimize.describe(ctx, i), objective=lab))
best = optimize.pick(ctx, "lcc20", optimize.feasible(ctx))
vf = optimize.verify(ctx, best)
ai = optimize.to_inputs(ctx, best)
r = design.simulate(ai, label="최적안")
alts["최적안(20년 LCC 최소)"] = {"inp": ai, "res": r, "cmp": design.compare(base, r), "changes": [optimize.describe(ctx, best)["label"]]}
D = reports_v2.collect(inp, base, alts, None, opt)
out = os.path.join(ROOT, "outputs", "examples")
os.makedirs(out, exist_ok=True)
open(os.path.join(out, "12_경기도_단독주택_150m2_설계검토.xlsx"), "wb").write(reports_v2.excel(D))
open(os.path.join(out, "12_경기도_단독주택_150m2_설계검토.pdf"), "wb").write(reports_v2.pdf(D))
s = base["symbol"]
summ = {"base": {"eui": base["annual"]["eui"], "heat": base["thermal"]["heat_kwh_m2"], "cool": base["thermal"]["cool_kwh_m2"], "elec": base["annual"]["elec_kwh"],
                 "gas": base["annual"]["fuel_kwh"], "cost": base["energy_cost"], "peak_h": base["peak"]["design_heat_kw"], "peak_c": base["peak"]["design_cool_kw"],
                 "capex": base["construction_cost"], "lcc": design.lcc_alone(base), "bill": base["bill"]["items"], "source": base["source"]},
        "alts": {k: {"eui": v["res"]["annual"]["eui"], "cost": v["res"]["energy_cost"], "saving": v["cmp"]["energy_saving"], "capex_inc": v["cmp"]["capex_inc"],
                     "payback": v["cmp"]["ind"][20]["simple_payback"], "npv20": v["cmp"]["ind"][20]["npv"], "npv30": v["cmp"]["ind"][30]["npv"],
                     "peak_h": v["res"]["peak"]["design_heat_kw"], "peak_c": v["res"]["peak"]["design_cool_kw"]} for k, v in alts.items()},
        "opt": [{k: o[k] for k in ("objective", "label", "capex_inc", "saving", "save_pct", "payback", "lcc20_inc")} for o in opt],
        "verify": {k: vf[k] for k in ("source", "diff_cost_pct", "diff_kwh_pct")}, "n_combos": ctx["G"].n}
json.dump(summ, open(os.path.join(ROOT, "outputs", "validation", "example_house.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)
print("BASE EUI %.1f 난방 %.1f 냉방 %.1f 전력 %.0f 가스 %.0f 요금 %s%.0f 최대부하 %.2f/%.2f kW" % (summ["base"]["eui"], summ["base"]["heat"], summ["base"]["cool"], summ["base"]["elec"],
                                                                                 summ["base"]["gas"], s, summ["base"]["cost"], summ["base"]["peak_h"], summ["base"]["peak_c"]))
for k, v in summ["alts"].items():
    print(f"  {k:26s} EUI {v['eui']:6.1f} 절감 {v['saving']:>10,.0f} 증감공사비 {v['capex_inc']:>11,.0f} 회수 {('%.1f' % v['payback']) if v['payback'] else '-':>5s} NPV20 {v['npv20']:>12,.0f}")
for o in summ["opt"]:
    print(f"  [{o['objective'][:18]}] {o['label'][:60]} 투자 {o['capex_inc']:,.0f} 절감 {o['saving']:,.0f}/년")
print("verify", summ["verify"])
