"""자동 최적화·법규 검토 테스트: 단독주택(경기)·업무시설(시카고)에서 목표별 최적 조합, 파레토, 상호작용, EnergyPlus 검증."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import building, codecheck, design, optimize  # noqa: E402

f = lambda v: "-" if v is None else f"{v:,.0f}"
for city, use, gfa, fl in (("KR_Seoul", "house", 150.0, 2), ("US_Chicago", "office", 8000.0, 5), ("NL_Amsterdam", "residential", 4000.0, 5)):
    inp = building.default_inputs(city, use)
    inp["project"]["mode"] = "detailed"
    inp["geometry"].update(gfa=gfa, floors=fl)
    t0 = time.time()
    ctx = optimize.run(inp)
    print(f"\n=== {city} {use} {gfa:.0f} m²: {ctx['G'].n:,} combos in {time.time()-t0:.1f}s, legal {int(ctx['legal'].sum()):,}, rules {ctx['rules']}")
    m = optimize.feasible(ctx)
    for ob in optimize.OBJECTIVES:
        mm = optimize.feasible(ctx, min_save_pct=20) if ob == "capex" else m
        i = optimize.pick(ctx, ob, mm)
        if i is None:
            print(f"  {ob:8s} 해 없음")
            continue
        d = optimize.describe(ctx, i)
        print(f"  {ob:8s} {d['label'][:70]:70s} 투자 {f(d['capex_inc']):>13s} 순절감/년 {f(d['saving']):>11s} 절감 {d['save_pct']:5.1f}% 회수 {('%.1f' % d['payback']) if d['payback'] else '-':>5s} LCC20Δ {f(d['lcc20_inc']):>13s}")
    i = optimize.pick(ctx, "lcc20", m)
    v = optimize.verify(ctx, i)
    print("  verify:", v["source"], "요금차 %.2f%% 에너지차 %.2f%%" % (v["diff_cost_pct"], v["diff_kwh_pct"]), "warn", v["eplus_warn"])
    idx, front = optimize.pareto(ctx, m)
    print("  pareto pts", len(idx), "front", len(front))
    it = optimize.interaction(ctx, "E", 2, "H", 1)
    print("  interaction E2+H1: 단독합 %s vs 동시 %s (%.1f%%)" % (f(it["sum_saving"]), f(it["ab"]["saving"]), it["interaction_pct"]))
    base = design.simulate(inp, sizing=False)
    rows = codecheck.check(ctx["inp"], base, None, {"name": "제2종일반주거지역", "bcr": 60, "far": 250} if city.startswith("KR") else None)
    print("  codecheck:", codecheck.summary(rows))
    for r in rows:
        print("    ", r["분야"], "|", r["항목"][:34], "|", r["설계값"], "|", r["기준"][:30], "|", r["판정"])
    alt = optimize.to_inputs(ctx, i)
    a = design.simulate(alt, sizing=False)
    c = design.compare(base, a)
    print("  to_inputs → design: 절감 %s (grid %s), 증감공사비 %s (grid %s)" % (f(c["energy_saving"]), f(optimize.describe(ctx, i)["energy_saving"]), f(c["capex_inc"]), f(optimize.describe(ctx, i)["capex_inc"])))
