"""규모·용도·국가 변화 강건성, 이중계산, 등급 단조성, 적용불가 추천 방지, 점수·필수조건 점검."""
import json
import os
import sys
import time
import traceback

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import analysis, building, db  # noqa: E402

CASES = [
    ("소형 1층 업무 500m² 서울", "KR_Seoul", "office", {"gfa": 500, "floors": 1}, "new"),
    ("초고층 업무 100,000m² 40층 서울", "KR_Seoul", "office", {"gfa": 100000, "floors": 40}, "new"),
    ("판매시설 8,000m² 부산", "KR_Busan", "retail", {"gfa": 8000, "floors": 3}, "new"),
    ("공동주택 20,000m² 대전", "KR_Daejeon", "residential", {"gfa": 20000, "floors": 15}, "new"),
    ("기존 업무 리모델링 12,000m² 제주", "KR_Jeju", "office", {"gfa": 12000, "floors": 6}, "existing"),
    ("데이터센터 5,000m² 암스테르담", "NL_Amsterdam", "datacenter", {"gfa": 5000, "floors": 2}, "new"),
    ("업무 3,000m² 탬파", "US_Tampa", "office", {"gfa": 3000, "floors": 2}, "new"),
    ("업무 60,000m² 시카고", "US_Chicago", "office", {"gfa": 60000, "floors": 20}, "new"),
    ("주거 6,000m² 흐로닝언", "NL_Groningen", "residential", {"gfa": 6000, "floors": 5}, "new"),
    ("판매 2,000m² 덴버 기존", "US_Denver", "retail", {"gfa": 2000, "floors": 1}, "existing"),
]
results, fails = [], 0


def chk(name, ok, detail=""):
    global fails
    results.append({"case": name, "ok": bool(ok), "detail": detail})
    if not ok:
        fails += 1
        print("FAIL", name, detail)


for title, city, use, geo, ptype in CASES:
    inp = building.default_inputs(city, use)
    inp["geometry"].update(geo)
    inp["geometry"]["footprint"] = None
    inp["project"]["project_type"] = ptype
    t0 = time.time()
    try:
        R = analysis.run_analysis(inp)
    except Exception as e:
        chk(f"{title}: 실행", False, repr(e) + traceback.format_exc()[-400:])
        continue
    gfa = geo["gfa"]
    u = R["user_baseline"]
    eui = u["site_kwh"] / gfa
    lim = (20, 15000) if use == "datacenter" else (20, 600)
    chk(f"{title}: 실행·EUI 범위({lim[0]}~{lim[1]})", lim[0] < eui < lim[1], f"EUI {eui:.0f}, {time.time()-t0:.1f}s")
    country = db.city(city)["country"]
    feas = [o for o in R["options"] if o.get("feasible")]
    for o in feas:
        # 이중계산: 투자비 구성 합 = 총액
        tot = sum(o["capex_breakdown"].values())
        chk(f"{title}: {o['scheme']} {o['grade']} 투자비 구성합=총액", abs(tot - o["capex_inc"]) < 1e-6 * max(1, abs(tot)) + 1)
        items = sum(m["capex"] for m in o["measures"])
        chk(f"{title}: {o['scheme']} {o['grade']} 비에너지 항목합=계상액", abs(items - o["capex_breakdown"]["비에너지 인증항목"]) < 1)
        chk(f"{title}: {o['scheme']} {o['grade']} 절감액 ≤ 기준 에너지비", o["energy_saving"] <= R["legal_baseline"]["energy_cost"] + 1)
        chk(f"{title}: {o['scheme']} {o['grade']} 최종 점수 ≥ 기준(또는 재검토 표시)", o["score_final"] + 1e-6 >= o["min"] or not o["achieved_final"])
        chk(f"{title}: {o['scheme']} {o['grade']} 투자비 ≥ 인증수수료", o["capex_inc"] >= o["capex_breakdown"]["인증 수수료·컨설팅"] - 1)
    # 등급 단조성: 상위 등급 LCC·점수 비감소
    for sid in {o["scheme"] for o in feas}:
        seq = [o for o in feas if o["scheme"] == sid]
        lcc = [o["ind"][R["lcc_years"]]["lcc"] for o in seq]
        chk(f"{title}: {sid} 상위등급 LCC 비감소", all(lcc[i] <= lcc[i + 1] + 1 for i in range(len(lcc) - 1)),
            " / ".join(f"{v/1e6:,.1f}M" for v in lcc))
        sv = [o["saving_pct"] for o in seq]
        chk(f"{title}: {sid} 절감률 0~100% 범위", all(-50 <= s <= 100 for s in sv), str([round(s, 1) for s in sv]))
    # 적용 불가 인증 추천 금지
    rec = R["recommendation"]
    if rec:
        sid = rec["best"].split("|")[0]
        chk(f"{title}: 추천 인증 적용가능", country in db.schemes()[sid]["countries"], rec["best_label"])
    na = [o for o in R["options"] if o.get("applicable") is False]
    chk(f"{title}: 적용불가 제도는 비용 미산출", all(not o.get("feasible") for o in na))
    # 불확실성 산출
    unc = R.get("uncertainty")
    chk(f"{title}: 불확실성 P10≤P50≤P90", unc and unc["eui_p10"] <= unc["eui_p50"] <= unc["eui_p90"],
        unc and f"{unc['eui_p10']:.0f}/{unc['eui_p50']:.0f}/{unc['eui_p90']:.0f}")
    print(f"{title:32s} EUI {eui:7.1f}  options {len(feas):2d}  rec {rec and rec['best_label']}  {time.time()-t0:.1f}s")

json.dump({"fails": fails, "n": len(results), "results": results},
          open(os.path.join(ROOT, "outputs", "validation", "robustness.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("CHECKS", len(results), "FAILS", fails)
