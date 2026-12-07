import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from core import building, analysis, reports, inputs_io

city = sys.argv[1] if len(sys.argv) > 1 else "KR_Seoul"
use = sys.argv[2] if len(sys.argv) > 2 else "office"
mode = sys.argv[3] if len(sys.argv) > 3 else "quick"
inp = building.default_inputs(city, use)
inp["project"]["mode"] = mode
R = analysis.run_analysis(inp)
out = os.path.join(os.path.dirname(__file__), "..", "outputs")
os.makedirs(out, exist_ok=True)
t = time.time()
x = reports.excel_report(R)
open(os.path.join(out, f"test_{city}_{use}.xlsx"), "wb").write(x)
p = reports.pdf_report(R)
open(os.path.join(out, f"test_{city}_{use}.pdf"), "wb").write(p)
tpl = inputs_io.template_xlsx(inp)
open(os.path.join(out, "template_test.xlsx"), "wb").write(tpl)
back = inputs_io.from_xlsx(tpl)
assert back["geometry"]["gfa"] == inp["geometry"]["gfa"], back["geometry"]
print("ok", len(x), len(p), "%.1fs" % (time.time() - t))
