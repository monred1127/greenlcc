import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from core import building, weather, grid

for city, use in (("KR_Seoul", "office"), ("NL_Amsterdam", "office"), ("US_Chicago", "office"), ("KR_Seoul", "datacenter")):
    inp = building.complete_inputs(building.default_inputs(city, use))
    d = building.make_design(inp)
    wx = weather.load(weather.epw_path_for_city(city))
    t = time.time()
    G = grid.Grid(inp, d, wx)
    b = G.rows[G.base_idx]
    print(city, use, "combos", G.n, "time %.1fs" % (time.time() - t))
    print("  base: EUI %.0f kWh/m2  cost %.0f  co2 %.0f t  KRprim %.0f grade %s  BENG2 %.0f BENG3 %.0f  peak %.0f kW" % (
        b["site_kwh"] / d["geo"]["gfa"], b["energy_cost"], b["co2_t"], b["kr_primary"], b["kr_grade"], b["beng2"], b["beng3"], b["peak_kw"]))
    i = G.M["energy_pct"].argmax()
    r = G.rows[i]
    print("  max saving combo", building.levels_label(r["levels"], G.axes), "%.1f%%  capex %.0f" % (G.M["energy_pct"][i], r["capex"]))
