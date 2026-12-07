"""인증 점수 분포(G-SEED 실제 인증 4,704건 통계)와 공사비 할증(Kats 2003) 대비 검증.
사용: python validate_scores_costs.py <app_dir> <tag>"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "app")
TAG = sys.argv[2] if len(sys.argv) > 2 else "after"
sys.path.insert(0, APP)
from core import analysis, building, scoring  # noqa: E402

VDB = json.load(open(os.path.join(ROOT, "app", "data", "validation_projects.json"), encoding="utf-8"))
out = {"tag": TAG}


def cat_scores(o, inp):
    ctx = scoring.scheme_context(o["scheme"], inp)
    conv, cat = ctx["conv"], {c["id"]: c["cat"] for c in ctx["credits"]}
    res = {}
    for src in (o["energy_credit_pts"], o["site_credit_pts"]):
        for cid, p in src.items():
            res[cat[cid]] = res.get(cat[cid], 0) + p * conv[cid] / scoring.UNIT
    for m in o["measures"]:
        res[cat[m["id"]]] = res.get(cat[m["id"]], 0) + m["pts"] * conv[m["id"]] / scoring.UNIT
    return res


# 1) G-SEED: 서울 업무시설(기본 입력) 등급별 분야 점수
inp = building.default_inputs("KR_Seoul", "office")
inp["cert"]["schemes"] = ["GSEED_2016"]
R = analysis.run_analysis(inp)
bench = VDB["score_benchmarks"][0]
gs = {}
for o in R["options"]:
    if o.get("feasible"):
        gs[o["grade"]] = {"total": o["score_final"], "cats": cat_scores(o, R["inputs"])}
out["gseed"] = gs
# 분야별 '등급 평균'과 통계 비교(통계는 전 등급 혼합 평균 → 프로그램 4개 등급을 실제 등급분포(60.8/13.6/23.8/1.8%)로 가중)
wts = {"일반(그린4등급)": 0.6082, "우량(그린3등급)": 0.1356, "우수(그린2등급)": 0.2381, "최우수(그린1등급)": 0.0181}
cats = bench["category_avg_office"]
mix = {}
for g, w in wts.items():
    if g in gs:
        for c, v in gs[g]["cats"].items():
            mix[c] = mix.get(c, 0) + v * w
out["gseed_mix_vs_bench"] = {c: {"program": round(mix.get(c, 0), 2), "bench": cats.get(c), "max": bench["category_max"].get(c)} for c in cats}

# 2) 공사비 할증: 미국 시카고 업무시설(예제4 입력) LEED v4.1 등급별 공사비 대비 추가비 %
ex = json.load(open(os.path.join(ROOT, "examples", "04_업무시설_시카고_간편.json"), encoding="utf-8"))
ex["cert"]["schemes"] = ["LEED_v41", "LEED_v5"]
R2 = analysis.run_analysis(ex)
prem = {}
for o in R2["options"]:
    if o.get("feasible"):
        prem[f"{o['scheme']}|{o['grade']}"] = round(o["capex_inc"] / R2["inputs"]["cost"]["construction_cost"] * 100, 2)
out["premium_us"] = prem
out["kats"] = VDB["cost_premium_benchmarks"][0]["premium_pct"]
fn = os.path.join(ROOT, "outputs", "validation", f"scores_{TAG}.json")
json.dump(out, open(fn, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)
print(json.dumps({k: out[k] for k in ("gseed_mix_vs_bench", "premium_us", "kats")}, ensure_ascii=False, indent=1))
