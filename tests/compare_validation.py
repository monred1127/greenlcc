"""개선 전/후 검증 결과 비교 → 오차율·MAE·MAPE, 검증보고서 표(Markdown), Excel, validation_summary.json."""
import json
import os

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VD = os.path.join(ROOT, "outputs", "validation")
VDB = json.load(open(os.path.join(ROOT, "app", "data", "validation_projects.json"), encoding="utf-8"))
B = json.load(open(os.path.join(VD, "before.json"), encoding="utf-8"))["projects"]
A = json.load(open(os.path.join(VD, "after.json"), encoding="utf-8"))["projects"]
SB = json.load(open(os.path.join(VD, "scores_before.json"), encoding="utf-8"))
SA = json.load(open(os.path.join(VD, "scores_after.json"), encoding="utf-8"))

rows = []   # (project, role, metric, status, observed, before_q, after_q, before_d, after_d, unc_p10, unc_p90)
for p in VDB["projects"]:
    pid, obs = p["id"], p["observed"]
    def g(R, mode, key):
        r = R.get(f"{pid}|{mode}", {})
        if "error" in r or not r:
            return None
        if key == "pue":
            return r.get("pue_dc") or r.get("pue")
        if key in ("electricity", "gas"):
            return r["elec_eui"] if key == "electricity" else r["fuel_eui"]
        return r.get(key)
    for key, okey in (("site_eui", "site_eui"), ("site_eui", "site_eui_design"), ("pue", "pue"),
                      ("electricity", "electricity"), ("gas", "gas")):
        if okey not in obs:
            continue
        o = obs[okey]
        ua = A.get(f"{pid}|detailed", {}).get("unc", {})
        rows.append({"project": pid, "name": p["name"], "role": p["role"], "kind": p["kind"], "metric": okey, "status": o["status"],
                     "observed": o["value"], "unit": o.get("unit", ""),
                     "before_quick": g(B, "quick", key), "after_quick": g(A, "quick", key),
                     "before_detailed": g(B, "detailed", key), "after_detailed": g(A, "detailed", key),
                     "p10": ua.get("p10") if key == "site_eui" else None, "p90": ua.get("p90") if key == "site_eui" else None})
    if "end_use" in obs or "end_use_design" in obs:
        eu = obs.get("end_use") or obs.get("end_use_design")
        for k, v in eu["values"].items():
            kk = {"fans": "fans", "plug": "plug", "process_it": "process_it", "other": "other"}.get(k, k)
            def ge(R, mode):
                r = R.get(f"{pid}|{mode}", {})
                if not r or "error" in r:
                    return None
                e = r["end_use"]
                if k == "cooling" and pid == "KR_MEDIUM_OFFICE_STAT":
                    return e["cooling"] + e["pumps"]
                return e.get(kk)
            rows.append({"project": pid, "name": p["name"], "role": p["role"], "kind": p["kind"], "metric": "end_use:" + k,
                         "status": eu["status"], "observed": v, "unit": "kWh/m²·yr",
                         "before_quick": ge(B, "quick"), "after_quick": ge(A, "quick"),
                         "before_detailed": ge(B, "detailed"), "after_detailed": ge(A, "detailed"), "p10": None, "p90": None})


def err(pred, obs):
    return None if pred is None or obs in (None, 0) else (pred - obs) / obs * 100


for r in rows:
    for c in ("before_quick", "after_quick", "before_detailed", "after_detailed"):
        r["err_" + c] = err(r[c], r["observed"])
    r["in_band"] = (r["p10"] <= r["observed"] <= r["p90"]) if r["p10"] is not None else None


def stats(sel, col):
    e = [r["err_" + col] for r in sel if r["err_" + col] is not None]
    a = [abs(r[col] - r["observed"]) for r in sel if r[col] is not None]
    if not e:
        return None
    return {"n": len(e), "MAPE_%": float(np.mean(np.abs(e))), "MBE_%": float(np.mean(e)), "MAE": float(np.mean(a)),
            "max_abs_err_%": float(np.max(np.abs(e)))}


summary = {}
groups = {
    "EUI 실측 개별건물(RSF·FCS)": [r for r in rows if r["metric"] == "site_eui" and r["kind"] == "building" and "실측" in r["status"]],
    "EUI 실측통계(KR·NL·US)": [r for r in rows if r["metric"] == "site_eui" and r["kind"] == "statistic"],
    "EUI 전체 실측(설계값 제외)": [r for r in rows if r["metric"] == "site_eui"],
    "EUI 보정용(calibration)": [r for r in rows if r["metric"] == "site_eui" and r["role"] == "calibration"],
    "EUI 별도검증(holdout)": [r for r in rows if r["metric"] == "site_eui" and r["role"] == "holdout"],
    "용도별(end-use) 전체": [r for r in rows if r["metric"].startswith("end_use")],
    "PUE": [r for r in rows if r["metric"] == "pue"],
}
for gname, sel in groups.items():
    summary[gname] = {c: stats(sel, c) for c in ("before_quick", "after_quick", "before_detailed", "after_detailed")}

# 프로그램 표시용 모델오차 요약(개선 후)
vs = {"quick": stats(groups["EUI 전체 실측(설계값 제외)"], "after_quick"),
      "detailed": stats(groups["EUI 전체 실측(설계값 제외)"], "after_detailed"),
      "holdout_detailed": stats(groups["EUI 별도검증(holdout)"], "after_detailed"),
      "source": "tests/compare_validation.py — 실제 건물 2건·실측통계 3건(설계값 The Edge 제외)의 사이트 EUI 비교",
      "updated": "2026-11-01"}
json.dump(vs, open(os.path.join(ROOT, "app", "data", "validation_summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# 점수·공사비
def gmae(S):
    m = S["gseed_mix_vs_bench"]
    return float(np.mean([abs(v["program"] - v["bench"]) for v in m.values()]))
score_tbl = {c: (SB["gseed_mix_vs_bench"][c]["program"], SA["gseed_mix_vs_bench"][c]["program"], SA["gseed_mix_vs_bench"][c]["bench"])
             for c in SA["gseed_mix_vs_bench"]}
kats = SA["kats"]
prem = {g: (SB["premium_us"].get(f"LEED_v41|{g}"), SA["premium_us"].get(f"LEED_v41|{g}"), SA["premium_us"].get(f"LEED_v5|{g}"), kats[g]) for g in kats}
res = {"rows": rows, "summary": summary, "gseed_mae": (gmae(SB), gmae(SA)), "score_tbl": score_tbl, "premium": prem}
json.dump(res, open(os.path.join(VD, "comparison.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)

# Markdown
f = lambda v, d=1: "-" if v is None else (f"{v:,.{d}f}")
md = ["### 프로젝트별 비교 (사이트 EUI kWh/m²·yr, PUE)", "",
      "| 프로젝트 | 역할 | 지표 | 기준값(상태) | 개선전 간편 | 개선전 정밀 | 개선후 간편 | 개선후 정밀 | 오차 전→후(정밀) | 불확실성 P10–P90 | 범위 내 |",
      "|---|---|---|---|---|---|---|---|---|---|---|"]
for r in rows:
    if r["metric"].startswith("end_use"):
        continue
    md.append(f"| {r['name'][:38]} | {r['role']} | {r['metric']} | {f(r['observed'], 3 if r['metric']=='pue' else 1)} ({r['status']}) | "
              f"{f(r['before_quick'], 3 if r['metric']=='pue' else 1)} | {f(r['before_detailed'], 3 if r['metric']=='pue' else 1)} | "
              f"{f(r['after_quick'], 3 if r['metric']=='pue' else 1)} | {f(r['after_detailed'], 3 if r['metric']=='pue' else 1)} | "
              f"{f(r['err_before_detailed'])}% → {f(r['err_after_detailed'])}% | "
              f"{f(r['p10'],0)}–{f(r['p90'],0) if r['p90'] else '-'} | {'-' if r['in_band'] is None else ('예' if r['in_band'] else '아니오')} |")
md += ["", "### 용도별 비교 (kWh/m²·yr)", "", "| 프로젝트 | 용도 | 기준값(상태) | 개선전 정밀 | 개선후 정밀 | 오차 전→후 |", "|---|---|---|---|---|---|"]
for r in rows:
    if r["metric"].startswith("end_use"):
        md.append(f"| {r['project']} | {r['metric'][8:]} | {f(r['observed'])} ({r['status']}) | {f(r['before_detailed'])} | {f(r['after_detailed'])} | "
                  f"{f(r['err_before_detailed'])}% → {f(r['err_after_detailed'])}% |")
md += ["", "### 오차 지표 요약", "", "| 그룹 | 모드 | n | MAPE 전→후 | MBE(편향) 전→후 | MAE 전→후 |", "|---|---|---|---|---|---|"]
for gname, s in summary.items():
    for mode in ("quick", "detailed"):
        b, a = s[f"before_{mode}"], s[f"after_{mode}"]
        if not a:
            continue
        md.append(f"| {gname} | {'간편' if mode=='quick' else '정밀'} | {a['n']} | {f(b and b['MAPE_%'])}% → {f(a['MAPE_%'])}% | "
                  f"{f(b and b['MBE_%'])}% → {f(a['MBE_%'])}% | {f(b and b['MAE'])} → {f(a['MAE'])} |")
md += ["", "### G-SEED 분야별 평균 득점 (실제 인증 4,704건 통계 대비, 등급분포 가중)", "",
       "| 분야 | 개선 전 | 개선 후 | 실제 평균 |", "|---|---|---|---|"]
for c, (b, a, bench) in score_tbl.items():
    md.append(f"| {c} | {b:.2f} | {a:.2f} | {bench} |")
md.append(f"| **MAE** | **{res['gseed_mae'][0]:.2f}** | **{res['gseed_mae'][1]:.2f}** | |")
md += ["", "### 공사비 할증(추가 초기투자비 / 기준 공사비, %) — 미국 업무시설 vs Kats(2003)", "",
       "| 등급 | LEED v4.1 개선 전 | LEED v4.1 개선 후 | LEED v5 개선 후 | Kats 2003 (LEED 2.x, 33건) |", "|---|---|---|---|---|"]
for g_, (b, a, a5, k) in prem.items():
    md.append(f"| {g_} | {f(b,2)} | {f(a,2)} | {f(a5,2)} | {k} |")
open(os.path.join(ROOT, "docs", "_validation_tables.md"), "w", encoding="utf-8").write("\n".join(md))

# Excel
wb = Workbook()
ws = wb.active
ws.title = "비교표"
hdr = ["프로젝트", "역할", "지표", "상태", "기준값", "단위", "개선전 간편", "개선전 정밀", "개선후 간편", "개선후 정밀",
       "오차% 개선전 간편", "오차% 개선전 정밀", "오차% 개선후 간편", "오차% 개선후 정밀", "P10", "P90", "범위 내"]
ws.append(hdr)
for c in ws[1]:
    c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="2E6B4F")
for r in rows:
    ws.append([r["name"], r["role"], r["metric"], r["status"], r["observed"], r["unit"], r["before_quick"], r["before_detailed"],
               r["after_quick"], r["after_detailed"], r["err_before_quick"], r["err_before_detailed"], r["err_after_quick"],
               r["err_after_detailed"], r["p10"], r["p90"], r["in_band"]])
ws2 = wb.create_sheet("요약지표")
ws2.append(["그룹", "모드", "n", "MAPE%", "MBE%", "MAE", "최대오차%"])
for gname, s in summary.items():
    for k, v in s.items():
        if v:
            ws2.append([gname, k, v["n"], v["MAPE_%"], v["MBE_%"], v["MAE"], v["max_abs_err_%"]])
ws3 = wb.create_sheet("출처")
ws3.append(["프로젝트", "역할", "출처", "URL", "미확인 항목"])
for p in VDB["projects"]:
    for s in p["sources"]:
        ws3.append([p["name"], p["role"], s["label"], s["url"], "; ".join(p["unknown"])])
ws4 = wb.create_sheet("입력값")
ws4.append(["프로젝트", "항목", "값", "상태"])
for p in VDB["projects"]:
    for sec, dd in p["inputs"].items():
        for k, v in dd.items():
            st = p["input_status"].get(f"{sec}.{k}") or p["input_status"].get(sec) or "기본값/가정"
            ws4.append([p["name"], f"{sec}.{k}", str(v), st])
wb.save(os.path.join(ROOT, "outputs", "validation", "검증비교표.xlsx"))
print("\n".join(md[:40]))
print(json.dumps(summary, ensure_ascii=False, indent=1, default=float)[:3000])
