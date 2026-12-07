import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from core import building, weather, energy, eplus

inp = building.complete_inputs(building.default_inputs("KR_Seoul", "office"))
d = building.make_design(inp)
wx = weather.load(weather.epw_path_for_city("KR_Seoul"))
t = time.time()
th, log = eplus.run(d, wx, weather.epw_path_for_city("KR_Seoul"), "smoke")
print("log", {k: v for k, v in log.items() if k != "stdout_tail"})
if th is None:
    print(log.get("stdout_tail"))
    sys.exit(1)
q = energy.thermal_quick(d, wx)
print("E+  QH %.0f  QC %.0f  light %.0f equip %.0f kWh" % (th["QH_h"].sum(), th["QC_h"].sum(), th["light_h"].sum(), th["equip_h"].sum()))
print("Qck QH %.0f  QC %.0f  light %.0f equip %.0f kWh" % (q["QH_m"].sum(), q["QC_m"].sum(), q["light_h"].sum(), q["equip_h"].sum()))
# meter check (multiplier)
import glob, re
tbl = glob.glob(os.path.join(log["run_dir"], "eplustbl.htm"))
print("table", tbl[:1])
mtr = os.path.join(log["run_dir"], "eplusmtr.csv")
if os.path.exists(mtr):
    print(open(mtr).read()[:400])
