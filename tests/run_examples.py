"""예제 프로젝트 전체 실행 → outputs/ 에 Excel·PDF 보고서 저장, 요약 출력."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import analysis, inputs_io, reports  # noqa

out = os.path.join(ROOT, "outputs", "examples")
os.makedirs(out, exist_ok=True)
ex_dir = os.path.join(ROOT, "examples")
summary = []
for fn in sorted(os.listdir(ex_dir)):
    if not fn.endswith(".json"):
        continue
    inp = inputs_io.from_json(open(os.path.join(ex_dir, fn), encoding="utf-8").read())
    t = time.time()
    R = analysis.run_analysis(inp)
    base = fn[:-5]
    open(os.path.join(out, base + ".xlsx"), "wb").write(reports.excel_report(R))
    open(os.path.join(out, base + ".pdf"), "wb").write(reports.pdf_report(R))
    rec = R["recommendation"]
    n = R["lcc_years"]
    ok_ep = sum(1 for l in R["eplus_logs"] if l.get("ok"))
    line = f"## {base}\n- 모드: {R['reliability']['mode']}, 소요 {R['elapsed_s']}초, EnergyPlus 성공 {ok_ep}/{len(R['eplus_logs'])}, 조합 {R['grid_n']:,}개"
    if R["calib"]:
        line += f", 보정계수 난방 {R['calib']['heat']:.2f}/냉방 {R['calib']['cool']:.2f}"
    ub, lb = R["user_baseline"], R["legal_baseline"]
    gfa = R["inputs"]["geometry"]["gfa"]
    line += f"\n- 기준설계 EUI {ub['site_kwh'] / gfa:.0f} kWh/m²·년 → 법규 충족 기준안 {lb['site_kwh'] / gfa:.0f} ({R['legal_label']})"
    if "pue" in ub["summary"]:
        line += f"\n- 데이터센터 계산 PUE: 기준 {ub['summary']['pue']:.2f} (입력 목표 {R['inputs']['datacenter'].get('pue_target')})"
    line += f"\n- 추천: {rec['best_label'] if rec else '없음'}\n\n| 인증·등급 | 점수(최종/기준) | 추가투자비 | 연간 에너지 절감 | 단순회수 | NPV{n} | 비고 |\n|---|---|---|---|---|---|---|"
    for o in R["options"]:
        if not o.get("feasible"):
            line += f"\n| {o['scheme']} {o['grade']} | - | - | - | - | - | {'; '.join(o.get('reasons', []))[:90]} |"
            continue
        i = o["ind"][n]
        line += (f"\n| {o['scheme']} {o['grade']} | {o['score_final']:.1f}/{o['min']} | {R['symbol']}{o['capex_inc']:,.0f} | "
                 f"{R['symbol']}{o['energy_saving']:,.0f} | {i['simple_payback']:.1f} | {R['symbol']}{i['npv']:,.0f} | "
                 f"{'' if o['achieved_final'] else '정밀해석 후 재검토'} |")
    summary.append(line)
    print(line, "\n")
open(os.path.join(ROOT, "docs", "_examples.md"), "w", encoding="utf-8").write("\n\n".join(summary))
