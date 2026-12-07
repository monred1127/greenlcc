"""검증 DB의 실제 프로젝트를 예제 입력(JSON)으로 저장하고, 실측값을 넣어 분석·보고서(Excel/PDF)를 생성."""
import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import analysis, building, db, inputs_io, reports  # noqa: E402

VDB = json.load(open(os.path.join(ROOT, "app", "data", "validation_projects.json"), encoding="utf-8"))
OUT = os.path.join(ROOT, "outputs", "real_projects")
os.makedirs(OUT, exist_ok=True)
MEAS = {  # 공개 실측값 → 보정 평가 입력 (연간 총량 또는 전력/가스 분리)
    "US_RSF": {"annual_site_kwh": 111.7 * 20624},
    "US_FCS1202": {"annual_site_kwh": 105.0 * 19417},
    "NL_CBS_OFFICE_STAT": {"annual_elec_kwh": 81.2 * 4000, "annual_fuel_kwh": 94.8 * 4000},
    "KR_MEDIUM_OFFICE_STAT": {"annual_elec_kwh": 126.78 * 6000, "annual_fuel_kwh": 0.0},
    "US_ESTAR_MEDIAN": {"annual_site_kwh": 212.3 * 10000},
}
n = 5
summary = []
for p in VDB["projects"]:
    inp = building.default_inputs(p["inputs"]["project"]["city_id"], p["inputs"]["project"]["use"])
    for sec, dd in p["inputs"].items():
        inp.setdefault(sec, {}).update(copy.deepcopy(dd))
    if (inp["project"].get("epw_override") or "") == db.city(inp["project"]["city_id"])["epw"]:
        inp["project"]["epw_override"] = None     # 도시 기본 EPW와 같으면 대체 지정 불필요(공식 기후대 사용)
    if p["id"] in MEAS:
        inp["measured"] = dict(building.default_inputs()["measured"], **MEAS[p["id"]])
    inp["project"]["name"] = p["name"] + " [실제 프로젝트 검증]"
    fn = f"{n:02d}_실제_{p['id']}"
    n += 1
    open(os.path.join(ROOT, "examples", fn + ".json"), "w", encoding="utf-8").write(inputs_io.to_json(inp))
    R = analysis.run_analysis(inp)
    open(os.path.join(OUT, fn + ".xlsx"), "wb").write(reports.excel_report(R))
    open(os.path.join(OUT, fn + ".pdf"), "wb").write(reports.pdf_report(R))
    cal = R.get("calibration")
    row = {"id": p["id"], "eui": R["user_baseline"]["site_kwh"] / inp["geometry"]["gfa"], "unc": (R["uncertainty"]["eui_p10"], R["uncertainty"]["eui_p90"]),
           "cal_before": cal and cal["before"], "cal_after": cal and cal["after"], "cal_params": cal and cal["params"],
           "rec": (R["recommendation"] or {}).get("best_label"),
           "options": [(o["scheme"], o["grade"], round(o.get("score_final", 0), 1) if o.get("feasible") else None,
                        round(o["capex_inc"]) if o.get("feasible") else None,
                        round(o["ind"][20]["simple_payback"], 1) if o.get("feasible") and o["ind"][20]["simple_payback"] != float("inf") else None,
                        "; ".join(o.get("reasons", []))[:80]) for o in R["options"]],
           "currency": R["currency"], "lcc": [(o["scheme"], o["grade"], round(o["ind"][10]["lcc"]), round(o["ind"][20]["lcc"]), round(o["ind"][30]["lcc"]))
                                             for o in R["options"] if o.get("feasible")]}
    summary.append(row)
    print(fn, "EUI %.1f" % row["eui"], "calib", cal and (round(cal["before"]["NMBE_%"], 1), round(cal["after"]["NMBE_%"], 1)), "rec", row["rec"])
json.dump(summary, open(os.path.join(ROOT, "outputs", "validation", "real_project_runs.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)
