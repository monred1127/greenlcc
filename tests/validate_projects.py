"""실제 프로젝트 검증 실행기.

사용: python validate_projects.py <app_dir> <tag> [quick|detailed|both]
  app_dir: 검증할 프로그램 버전의 app 폴더 (예: C:\\GreenLCC\\versions\\v1_before_validation\\app 또는 C:\\GreenLCC\\app)
  tag:     결과 파일 이름 (before / after)
결과: C:\\GreenLCC\\outputs\\validation\\<tag>_<mode>.json
"""
import copy
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "app")
TAG = sys.argv[2] if len(sys.argv) > 2 else "after"
MODES = {"quick": ["quick"], "detailed": ["detailed"], "both": ["quick", "detailed"]}[sys.argv[3] if len(sys.argv) > 3 else "both"]
sys.path.insert(0, APP)
from core import analysis, building, db, energy, scoring  # noqa: E402

WEATHER = os.path.join(ROOT, "app", "data", "weather")
VDB = json.load(open(os.path.join(ROOT, "app", "data", "validation_projects.json"), encoding="utf-8"))
OUT = os.path.join(ROOT, "outputs", "validation")
os.makedirs(OUT, exist_ok=True)
SUPPORTS = set(building.default_inputs()["systems"].keys())          # 이 버전이 지원하는 입력 항목


def prepare(p, mode):
    inp = building.default_inputs(p["inputs"]["project"]["city_id"], p["inputs"]["project"]["use"])
    for sec, d in p["inputs"].items():
        inp.setdefault(sec, {})
        for k, v in d.items():
            inp[sec][k] = v
    ep = inp["project"].get("epw_override")
    if ep and not os.path.isabs(ep):
        inp["project"]["epw_override"] = os.path.join(WEATHER, ep)
    inp["project"]["mode"] = mode
    inp["cert"]["schemes"] = [s for s in inp["cert"]["schemes"] if s in db.schemes()]
    notes = []
    s = inp["systems"]
    # 구버전 호환: 지원하지 않는 입력은 사용자가 할 수 있었던 방식(EPD 환산)으로 대체하거나 제외
    if "process_kw" not in SUPPORTS and s.get("process_kw"):
        tmp = building.complete_inputs(copy.deepcopy(inp))
        d = building.make_design(tmp)
        sch = energy.schedules(d)
        eq_h = float(sch["equip"].sum())
        add = s["process_kw"] * 8760 * 1000 / (d["geo"]["gfa"] * eq_h)
        s["epd"] = (s.get("epd") or 10.0) + add
        notes.append(f"process_kw 미지원 → EPD +{add:.1f} W/m² 환산")
        s.pop("process_kw")
    for k in ("occupants", "light_ctrl", "process_kw", "dc_cooling"):
        if k in s and k not in SUPPORTS:
            notes.append(f"{k} 입력 미지원 → 제외")
            s.pop(k)
    return inp, notes


def end_uses(f, gfa):
    a = f["summary"]["annual"]
    g = lambda *ks: sum(a.get(k, 0.0) for k in ks) / gfa
    return {"heating": g("heat_e", "heat_g", "heat_dh"), "cooling": g("cool_e", "cool_dc"), "pumps": g("pump_e"), "fans": g("fan_e"),
            "dhw": g("dhw_e", "dhw_g", "dhw_dh"), "lighting": g("light_e"), "plug": g("equip_e"),
            "process_it": g("it_e", "ups_e", "dccool_e", "dcfan_e", "process_e"), "other": g("misc_e")}


def run():
    res = {"tag": TAG, "app": APP, "time": time.strftime("%Y-%m-%d %H:%M"), "eplus": db.eplus_version(), "projects": {}}
    for mode in MODES:
        for p in VDB["projects"]:
            inp, notes = prepare(p, mode)
            t0 = time.time()
            try:
                R = analysis.run_analysis(inp)
            except Exception as e:
                import traceback
                res["projects"][f"{p['id']}|{mode}"] = {"error": repr(e), "trace": traceback.format_exc()[-1500:]}
                print("ERROR", p["id"], mode, e)
                continue
            gfa = inp["geometry"]["gfa"]
            u = R["user_baseline"]
            S = u["summary"]
            out = {"id": p["id"], "mode": R["mode"], "notes": notes, "elapsed_s": round(time.time() - t0, 1),
                   "site_eui": u["site_kwh"] / gfa, "elec_eui": u["elec_kwh"] / gfa, "fuel_eui": u["fuel_kwh"] / gfa,
                   "dh_eui": u["dh_kwh"] / gfa, "end_use": end_uses(u, gfa), "energy_cost": u["energy_cost"],
                   "energy_cost_m2": u["energy_cost"] / gfa, "currency": R["currency"], "tariff": u["bill"]["tariff"],
                   "co2_t": u["co2_t"], "pue": S.get("pue"), "pue_dc": S.get("pue_dc"), "calib": R["calib"],
                   "eplus_ok": sum(1 for l in R["eplus_logs"] if l.get("ok")), "eplus_n": len(R["eplus_logs"]),
                   "construction_cost_m2_default": None, "reliability": R["reliability"]["level"],
                   "options": []}
            for o in R["options"]:
                if o.get("feasible"):
                    i20 = o["ind"][20]
                    out["options"].append({"scheme": o["scheme"], "grade": o["grade"], "score": o["score_final"], "min": o["min"],
                                           "achieved": o["achieved_final"], "capex_inc": o["capex_inc"],
                                           "capex_pct": o["capex_inc"] / inp["cost"]["construction_cost"] * 100 if inp["cost"].get("construction_cost") else
                                           o["capex_inc"] / R["inputs"]["cost"]["construction_cost"] * 100,
                                           "energy_saving": o["energy_saving"], "saving_pct": o["saving_pct"],
                                           "payback": i20["simple_payback"] if i20["simple_payback"] != float("inf") else None,
                                           "lcc10": o["ind"][10]["lcc"], "lcc20": i20["lcc"], "lcc30": o["ind"][30]["lcc"], "npv20": i20["npv"],
                                           "feasibility": o["feasibility"],
                                           "cat_scores": cat_scores(o, inp)})
                else:
                    out["options"].append({"scheme": o["scheme"], "grade": o["grade"], "infeasible": o.get("reasons")})
            u_ = R.get("uncertainty")
            if u_:
                out["unc"] = {"p10": u_["eui_p10"], "p50": u_["eui_p50"], "p90": u_["eui_p90"],
                              "top": [(c["입력"], round(c["순위상관"], 2)) for c in u_["contrib"][:4]]}
            if R.get("appg"):
                out["appg_cz"] = R["appg"]["cz"]
            out["legal_label"] = R["legal_label"]
            out["recommendation"] = (R["recommendation"] or {}).get("best_label")
            out["construction_cost_m2_used"] = R["inputs"]["cost"]["construction_cost"] / gfa
            out["max_scores"] = max_scores(R, inp)
            res["projects"][f"{p['id']}|{mode}"] = out
            print(f"{p['id']:24s} {mode:8s} EUI {out['site_eui']:7.1f}  PUE {out['pue']}  {notes}")
    fn = os.path.join(OUT, f"{TAG}.json")
    old = json.load(open(fn, encoding="utf-8")) if os.path.exists(fn) else {"projects": {}}
    old["projects"].update(res["projects"])
    res["projects"] = old["projects"]
    json.dump(res, open(fn, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)
    print("saved", fn)


def cat_scores(o, inp):
    """선정 조합의 분야별 득점(최종 점수 체계 단위)."""
    try:
        ctx = scoring.scheme_context(o["scheme"], inp)
    except Exception:
        return None
    conv = ctx["conv"]
    cat = {c["id"]: c["cat"] for c in ctx["credits"]}
    out = {}
    for cid, p in o["energy_credit_pts"].items():
        out[cat[cid]] = out.get(cat[cid], 0) + p * conv[cid] / scoring.UNIT
    for cid, p in o["site_credit_pts"].items():
        out[cat[cid]] = out.get(cat[cid], 0) + p * conv[cid] / scoring.UNIT
    for m in o["measures"]:
        out[cat[m["id"]]] = out.get(cat[m["id"]], 0) + m["pts"] * conv[m["id"]] / scoring.UNIT
    return out


def max_scores(R, inp):
    """현재 입력 조건에서 프로그램이 산정 가능한 최대 점수(최고 성능 조합 + 모든 이행항목)."""
    out = {}
    for s in R["schemes"]:
        if not s["applicable"]:
            continue
        feas = [o for o in R["options"] if o["scheme"] == s["id"] and o.get("feasible")]
        if feas:
            out[s["id"]] = max(o["score_final"] for o in feas)
    return out


if __name__ == "__main__":
    run()
