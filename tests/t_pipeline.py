import os, sys, time, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from core import building, analysis

city = sys.argv[1] if len(sys.argv) > 1 else "KR_Seoul"
use = sys.argv[2] if len(sys.argv) > 2 else "office"
mode = sys.argv[3] if len(sys.argv) > 3 else "quick"
inp = building.default_inputs(city, use)
inp["project"]["mode"] = mode
t = time.time()
R = analysis.run_analysis(inp, progress=None)
print("elapsed", R["elapsed_s"], "mode", R["mode"], "calib", R["calib"])
print("legal rules", R["legal_rules"])
print("legal baseline:", R["legal_label"], "legal capex %.0f" % R["legal_capex"])
ub, lb = R["user_baseline"], R["legal_baseline"]
for nm, b in (("user", ub), ("legal", lb)):
    print(f" {nm}: EUI {b['site_kwh']/inp['geometry']['gfa']:.0f}  cost {b['energy_cost']:,.0f}  co2 {b['co2_t']:.0f}t  krprim {b['kr_primary']:.0f} {b['kr_grade']} zeb {b['zeb_ratio']:.1f}  BENG {b['beng1']:.0f}/{b['beng2']:.0f}/{b['beng3']:.0f}  tariff {b['bill']['tariff']}")
for o in R["options"]:
    if not o["feasible"]:
        print(f"  {o['scheme']:14s} {o['grade']:12s} INFEASIBLE {o['reasons']}")
        continue
    i20 = o["ind"][20]
    print(f"  {o['scheme']:14s} {o['grade']:12s} score {o['score_screen']:.1f}->{o['score_final']:.1f}/{o['min']} ok={o['achieved_final']}  capex+ {o['capex_inc']:,.0f}  save/yr {o['energy_saving']:,.0f}  PB {i20['simple_payback']:.1f}  NPV20 {i20['npv']:,.0f}  LCC20 {i20['lcc']:,.0f}  {o['design_label']}")
print("REC", R["recommendation"]["best_label"] if R["recommendation"] else None)
print("regs", [(r["설계안"], r["항목"], r["판정"]) for r in R["regulations"]])
