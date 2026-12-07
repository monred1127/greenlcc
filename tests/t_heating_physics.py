"""EnergyPlus 난방 물리 점검: 내부발열·일사 0, 연속운전 20°C 조건에서 E+ 난방 = UA×도시(degree-hour) 해석해와 비교."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from core import building, weather, eplus, energy

for city, epw in (("US_Washington", "USA_WA_Seattle-Tacoma.Intl.AP.727930_TMYx.2011-2025.epw"), ("KR_Seoul", None)):
    inp = building.default_inputs(city, "office")
    inp["project"]["epw_override"] = os.path.join(os.path.dirname(__file__), "..", "app", "data", "weather", epw) if epw else None
    inp["geometry"].update({"gfa": 6000, "floors": 3, "aspect_ratio": 2.0, "wwr": 0.3})
    inp["envelope"].update({"wall_u": 0.3, "roof_u": 0.2, "floor_u": 0.3, "win_u": 1.7, "shgc": 0.01, "n50": 4.0})
    inp["systems"].update({"epd": 0.0, "lpd": 0.0, "occupants": 1, "hr_eff": 0.0, "hvac_system": "fcu"})
    inp["operation"].update({"op_start": 0, "op_end": 24, "op_days": 365})
    full = building.complete_inputs(inp)
    d = building.make_design(full)
    d["heat_sb"] = d["heat_sp"] = 20.0
    d["cool_sp"] = d["cool_sb"] = 40.0
    wx = weather.load(full["project"]["epw_override"] or weather.epw_path_for_city(city))
    th, lg = eplus.run(d, wx, wx.path, "physics")
    g = d["geo"]
    # 해석해: 외피 UA(외벽·창·지붕) + 침기 + 외기(연속) ; 지중바닥은 별도
    UA = d["wall_u"] * g["wall_area"] + d["win_u"] * g["win_area"] + d["roof_u"] * g["roof_area"]
    persons = g["gfa"] / d["occ_m2_pp"]
    q_oa = (persons * d["oa_lps_person"] + g["gfa"] * d["oa_lps_m2"]) * 3.6
    H_inf = 1200 / 3600 * d["n50"] * 0.05 * g["volume"]
    H_oa = 1200 / 3600 * q_oa
    dh = np.clip(20 - wx.tdb, 0, None).sum()
    ana = (UA + H_inf + H_oa) * dh / 1000
    print(city, "E+ QH %.0f MWh  analytic(UA+inf+OA)·DH %.0f MWh  ratio %.2f   (UA %.0f, Hinf %.0f, Hoa %.0f W/K)" % (
        th["QH_h"].sum() / 1e3, ana / 1e3, th["QH_h"].sum() / ana, UA, H_inf, H_oa), lg["severe"])
