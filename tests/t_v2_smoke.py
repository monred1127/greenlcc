"""v2 기능 스모크 테스트: 경기도 단독주택(150 m², 2층, 4인) 기준설계 → 간편/EnergyPlus 연간 해석 → 설계일 피크부하, L·U자 평면, STL 분석."""
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import building, climate, db, energy, eplus, shapes, tariff, weather  # noqa: E402


def sim(inp, tag, ep=True):
    inp = building.complete_inputs(inp)
    epw = weather.resolve_epw(inp["project"])[0]
    wx = weather.load(epw)
    d = building.make_design(inp)
    thq = energy.thermal_quick(d, wx)
    out = {}
    for mode in (("quick", "ep") if ep else ("quick",)):
        th = dict(thq)
        if mode == "ep":
            t0 = time.time()
            the, lg = eplus.run(d, wx, epw, tag, keep=False)
            assert the is not None, lg["errors"]
            for k in ("QH_h", "QC_h", "light_h", "equip_h", "zones"):
                th[k] = the[k]
            out["ep_s"], out["ep_warn"], out["ep_severe"] = round(time.time() - t0, 1), lg["warnings"], lg["severe"]
        S = energy.summarize(d, energy.plant(d, wx, th), wx, inp)
        B = tariff.bill(d["country"], S["elec_h"], S["pv_h"], S["fuel_kwh"], S["dh_kwh"], inp)
        gfa = d["geo"]["gfa"]
        out[mode] = {"eui": S["eui"], "heat_kwh_m2": th["QH_h"].sum() / gfa, "cool_kwh_m2": th["QC_h"].sum() / gfa,
                     "elec": S["elec_kwh"], "gas": S["fuel_kwh"], "cost": B["energy_total"], "tariff": B["tariff"]}
    return inp, d, wx, epw, out


inp = building.default_inputs("KR_Seoul", "house")
inp["geometry"].update(gfa=150.0, floors=2)
inp["systems"]["occupants"] = 4
inp, d, wx, epw, out = sim(inp, "house")
print("HOUSE KR:", {k: (round(v, 1) if isinstance(v, float) else v) for k, v in out["quick"].items()})
print("      EP:", {k: (round(v, 1) if isinstance(v, float) else v) for k, v in out["ep"].items()}, out["ep_s"], "s warn", out["ep_warn"], "severe", out["ep_severe"])
print("  design:", {k: d[k] for k in ("wall_u", "roof_u", "floor_u", "win_u", "n50", "lpd", "epd", "heat_type", "heat_eff", "hvac_system", "sfp", "hr_eff")})
ds = climate.design_summary(wx)
for hk, ck in (("99.6%", "0.4%"), ("N=20년", "N=20년"), ("N=50년", "N=50년")):
    c = climate.pick(ds, hk, ck)
    r = eplus.design_day_loads(d, wx, epw, c)
    print(f"  sizing {hk}/{ck}: heat_db {c['heat_db']} cool_db {c['cool_db']}/{c['cool_wb']:.1f} →", r.get("peak_heat_kw"), r.get("peak_cool_kw"), r["errors"])
print("  quick peak:", energy.thermal_quick(d, wx)["peak_heat_kw"], energy.thermal_quick(d, wx)["peak_cool_kw"])

for shp in ("L", "U"):
    i2 = building.default_inputs("KR_Seoul", "office")
    i2["geometry"].update(gfa=6000.0, floors=4, shape=shp)
    i2, d2, _, _, o2 = sim(i2, "shape" + shp)
    zp, ext, mode = shapes.zone_polys(d2["geo"]["poly"])
    print(f"SHAPE {shp}: zones {len(zp)} ({mode}) facades {[(round(a), round(w)) for a, w, _ in d2['geo']['facades']]}",
          "quick EUI %.1f / EP EUI %.1f" % (o2["quick"]["eui"], o2["ep"]["eui"]), "warn", o2["ep_warn"], "severe", o2["ep_severe"])

rep = shapes.analyze_stl(shapes.box_stl(30000, 12000, 9000))
print("STL box(mm):", rep["unit"], rep["unit_candidates"], round(rep["length"], 2), round(rep["width"], 2), round(rep["height"], 2),
      round(rep["footprint_area"], 1), round(rep["volume"], 1), rep["floors_est"], rep["watertight"], rep["warnings"])
for use in ("education", "hotel", "hospital", "warehouse", "residential"):
    for city in ("KR_Seoul", "US_Chicago", "NL_Amsterdam"):
        i3 = building.default_inputs(city, use)
        i3["geometry"].update(gfa=5000.0, floors=4)
        _, _, _, _, o3 = sim(i3, use, ep=False)
        print(f"{use:12s} {city:14s} quick EUI {o3['quick']['eui']:7.1f}  heat {o3['quick']['heat_kwh_m2']:6.1f} cool {o3['quick']['cool_kwh_m2']:6.1f}  {o3['quick']['tariff'][:30]}")
