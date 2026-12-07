"""실제 프로젝트 검증 결과(JSON) → docs/실제프로젝트_검증보고서.md 생성. 서술 부분은 NARRATIVE_*.md에서 읽는다."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, "docs")
VD = os.path.join(ROOT, "outputs", "validation")
VDB = json.load(open(os.path.join(ROOT, "app", "data", "validation_projects.json"), encoding="utf-8"))
RUNS = json.load(open(os.path.join(VD, "real_project_runs.json"), encoding="utf-8"))
CMP = json.load(open(os.path.join(VD, "comparison.json"), encoding="utf-8"))
ROB = json.load(open(os.path.join(VD, "robustness.json"), encoding="utf-8")) if os.path.exists(os.path.join(VD, "robustness.json")) else None
tables = open(os.path.join(D, "_validation_tables.md"), encoding="utf-8").read()
narr = lambda n: open(os.path.join(os.path.dirname(__file__), "report_text", n), encoding="utf-8").read().strip()
f = lambda v, d=1: "-" if v is None else f"{v:,.{d}f}"

md = [narr("00_intro.md"), "", "## 1. 검증 대상 프로젝트 및 출처", "",
      "| ID | 프로젝트 | 역할 | 유형 | 인증 | 비교 기준값 | 출처 |", "|---|---|---|---|---|---|---|"]
for p in VDB["projects"]:
    c = p["certification"]
    obs = "; ".join(f"{k} {v['value']} {v.get('unit', '')} ({v['status']})" for k, v in p["observed"].items() if "value" in v)
    src = "<br>".join(f"[{s['label'][:70] + ('…' if len(s['label']) > 70 else '')}]({s['url']})" for s in p["sources"])
    md.append(f"| {p['id']} | {p['name']} | {p['role']} | {p['kind']} | {c['scheme']} {c['grade']} {c['score'] or ''} ({c['status']}) | {obs} | {src} |")
md += ["", "점수·비용 벤치마크:", ""]
for b in VDB["score_benchmarks"] + VDB["cost_premium_benchmarks"]:
    md.append(f"- **{b['name']}** — [{b['source']['label']}]({b['source']['url']}) ({b['status']})")
md += ["", narr("01_not_used.md"), "", "## 2. 프로젝트별 입력값과 미확인 항목", "",
       "상태 구분: 공식·실측(공개자료 확인) / 문헌(2차 인용·역산) / 가정(공개자료 없음, 검증자 설정) / 기본값(프로그램 기본값). 미입력 항목은 프로그램 기본값이 적용되며 불확실성 분석에서 넓은 범위로 처리됩니다.", ""]
for p in VDB["projects"]:
    md += [f"### {p['id']} — {p['name']}", "", "| 입력 | 값 | 상태 |", "|---|---|---|"]
    for sec, dd in p["inputs"].items():
        if sec == "project":
            continue
        for k, v in dd.items():
            if v is None:
                continue
            st = p["input_status"].get(f"{sec}.{k}") or p["input_status"].get(sec) or "가정"
            md.append(f"| {sec}.{k} | {v} | {st} |")
    md += ["", "미확인(입력 불가): " + ", ".join(p["unknown"]), ""]
md += ["## 3. 비교표 (개선 전 v1 ↔ 개선 후, 간편·정밀 모드)", "",
       "개선 전 = `versions/v1_before_validation` 스냅샷(검증 착수 시점 코드·DB), 개선 후 = 현재 프로그램. 같은 입력을 양쪽에 투입(v1이 지원하지 않는 입력은 v1 방식으로 변환: 공정부하 → EPD 합산 등).", "",
       tables.replace("### ", "#### "), ""]

# 프로그램 경제성 결과(실제 프로젝트 예제 실행) - 실측 비교 불가 항목
md += ["## 4. 등급별 초기투자비·절감액·회수기간·LCC (프로그램 결과 — **실측 비교 불가, 미검증**)", "",
       "실제 프로젝트의 등급별 추가공사비·운영비 공개자료가 없어 아래 값은 **검증되지 않은 프로그램 산출값**입니다(미국 업무시설 등급별 할증만 Kats 2003과 경향 비교 — 3-공사비 할증 표).", ""]
for r in RUNS:
    md += [f"### {r['id']} (통화 {r['currency']}) — 추천: {r['rec'] or '없음'}", "",
           "| 제도 | 등급 | 최종점수 | 추가 초기투자비 | 단순회수(년, 20년 기준) | 비고 |", "|---|---|---|---|---|---|"]
    na = []
    for sch, g, sc, cap, pb, why in r["options"]:
        if sc is None and why.startswith("적용 불가"):
            na.append(sch) if sch not in na else None
            continue
        md.append(f"| {sch} | {g} | {f(sc) if sc is not None else '달성 불가'} | {f(cap, 0) if cap is not None else '-'} | {f(pb) if pb is not None else '-'} | {why if sc is None else ''} |")
    if na:
        md += ["", "적용 불가(소재 국가 대상 아님, 비용 미산출): " + ", ".join(na)]
    if r["lcc"]:
        md += ["", "| 제도 | 등급 | LCC 10년 | LCC 20년 | LCC 30년 |", "|---|---|---|---|---|"]
        md += [f"| {a} | {b} | {f(c, 0)} | {f(d, 0)} | {f(e, 0)} |" for a, b, c, d, e in r["lcc"]]
    md.append("")

md += ["## 5. 실측 보정(물리적 범위 탐색) 시연 — ASHRAE Guideline 14 적용성", "",
       "| 프로젝트 | 보정 전 NMBE | 보정 후 NMBE | 자료 수 | G14 판정 | 정밀해석 EUI | 불확실성 P10–P90 |", "|---|---|---|---|---|---|---|"]
for r in RUNS:
    b, a = r["cal_before"], r["cal_after"]
    if not b:
        md.append(f"| {r['id']} | - | - | - | 실측 미입력 | {f(r['eui'])} | {f(r['unc'][0], 0)}–{f(r['unc'][1], 0)} |")
        continue
    md.append(f"| {r['id']} | {f(b['NMBE_%'])}% | {f(a['NMBE_%'])}% | {a['n']} (연간) | 판정 불가(월별 12개 필요) | {f(r['eui'])} | {f(r['unc'][0], 0)}–{f(r['unc'][1], 0)} |")
md += ["", narr("05_calibration.md"), ""]
md += [narr("06_error_eval.md"), "", narr("07_causes.md"), "", narr("08_changes.md"), ""]
if ROB:
    bad = [r["case"] + " " + r["detail"] for r in ROB["results"] if not r["ok"]]
    rob = f"점검 {ROB['n']}건, 실패 {ROB['fails']}건" + ("" if not bad else " — " + "; ".join(bad)[:600])
    md += ["## 9. 강건성 점검 (규모·용도·국가 10개 사례)", "", narr("09_robustness.md").replace("{ROB}", rob), ""]
md += [narr("10_limits.md"), "", narr("11_inputs_needed.md"), ""]
open(os.path.join(D, "실제프로젝트_검증보고서.md"), "w", encoding="utf-8").write("\n".join(md))
print("ok", len("\n".join(md)))
