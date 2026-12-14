"""스크리닝 도구 신뢰성 테스트(100점).

사용법:  .venv\\Scripts\\python.exe tools\\reliability_score.py [도구이름 ...]
결과:    outputs\\validation\\reliability_scores.md, reliability_scores.json

각 도구는 tests\\reliability\\hooks_<이름>.py 에 아래 함수를 둔다(채점기는 이 파일을 고치지 않는다).
  default_inputs() -> dict                 기본 입력
  run(inputs) -> dict[str, float]          핵심 출력(숫자 5개 이상)
  random_inputs(rng) -> dict               유효한 무작위 입력
  input_keys() -> list[str]                random_inputs 가 바꾸는 입력 키
  invalid_inputs() -> list[dict]           ValueError 가 나야 하는 입력(5개 이상)
  oracle_cases() -> list[dict]             독립 손계산: inputs, output_key, expected, rtol, how
  benchmarks() -> list[dict]               외부 실측·문헌 대조: label, model, observed, tolerance, source
  ui_cases() -> list[callable(at)]         AppTest 위젯 조합(5개 이상)

배점
  A 단위 테스트 통과                 15
  B 무작위 입력 강건성(300회)        15   예외·NaN·inf 없음 × 입력 키 변동 범위 × 기본 입력 대비 키 포괄률
  C 잘못된 입력 처리                  5   채점기가 만든 NaN/inf/-1e12 입력과 invalid_inputs → ValueError 또는 유한값
  D 결정성·캐시 안전                  5   같은 입력 같은 결과, 다른 입력 사이에 끼어도 같은 결과, 입력 객체 불변
  E 독립 손계산 대조                 10   5건 이상, rtol 1% 이하만 인정
  F 외부 실측·문헌 대조              20   출처(URL·DOI) 있는 5건 이상, 허용오차 30% 이하만 인정
  G 기본값 출처 표기율               15   JSON 숫자값 중 출처·메모 키에 URL·DOI·법령·고시·규격·EPD·통계가 있는 비율(연도만은 불인정)
  H 화면 렌더링                      10   기본 화면 + 위젯 조합 5개 이상, 예외 없음
  I 설명서                            5   산식·출처·한계·검증·불확실성 절
"""
import copy
import importlib
import json
import math
import os
import random
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(ROOT, "tests", "reliability"))

TOOLS = {
    "apartment": ("ui_apartment", "page_apartment", "apartment_lcc.md"),
    "fuelswitch": ("ui_fuelswitch", "page_fuelswitch", "fuelswitch_lcc.md"),
    "materials": ("ui_materials", "page_materials", "materials_cbam.md"),
    "datacenter": ("ui_datacenter", "page_datacenter", "datacenter_precheck.md"),
    "rebuild_energy": ("ui_rebuild_energy", "page_rebuild_energy", "rebuild_energy.md"),
}
N_FUZZ = 300
# v4.9: 키 이름이 아니라 내용으로 판정한다. 연도·'기준'만 있는 문구는 출처가 아니다(URL·DOI·법령·고시·규격·EPD·통계 필요).
SOURCE_KEYS = {"source", "sources", "src", "ref", "refs", "reference", "references", "출처", "근거", "basis",
               "_source", "citation", "note", "notes", "_note"}
NOTE_KEYS = set()
BAD_SOURCE = re.compile(r"예시값|예시 값|출처 ?미확인|미확인|placeholder|TODO|임의|가정값", re.I)
GOOD_SOURCE = re.compile(r"https?://|doi|10\.\d{4,}/|법\s*제|법률|시행령|시행규칙|고시|지침|규정|KS ?[A-Z]|ISO ?\d|"
                         r"EN ?\d|ASHRAE|IPCC|CIBSE|EPD|통계")


def _finite_outputs(out):
    if not isinstance(out, dict) or len(out) < 5:
        return False
    for v in out.values():
        try:
            if not math.isfinite(float(v)):
                return False
        except Exception:
            return False
    return True


def _same(a, b):
    if a.keys() != b.keys():
        return False
    for k in a:
        x, y = float(a[k]), float(b[k])
        if not (x == y or abs(x - y) <= 1e-9 * max(abs(x), abs(y))):
            return False
    return True


def score_tests(name):
    p = os.path.join(ROOT, "tests", f"test_{name}.py")
    if not os.path.exists(p):
        return 0.0, "테스트 파일 없음"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, p], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=900)
    last = (r.stdout.strip().splitlines() or [""])[-1][:80]
    return (15.0 if r.returncode == 0 else 0.0), f"exit {r.returncode}: {last}"


def score_fuzz(h):
    rng = random.Random(20261214)
    ok, seen, errs = 0, {}, []
    keys = list(h.input_keys())
    for i in range(N_FUZZ):
        inp = h.random_inputs(rng)
        for k in keys:
            v = inp.get(k)
            seen.setdefault(k, set()).add(json.dumps(v, sort_keys=True, default=str))
        try:
            if _finite_outputs(h.run(inp)):
                ok += 1
            elif len(errs) < 3:
                errs.append(f"#{i} 비유한 출력")
        except Exception as e:
            if len(errs) < 3:
                errs.append(f"#{i} {type(e).__name__}: {str(e)[:60]}")
    dflt = h.default_inputs()
    numeric = {k for k, v in dflt.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    covered = [k for k in keys if len(seen.get(k, ())) >= (5 if k in numeric else 2)]
    cov = len(covered) / max(1, len(keys))
    share = min(1.0, len(set(keys) & set(dflt)) / max(1, 0.8 * len(dflt)))
    s = 15.0 * ok / N_FUZZ * cov * share
    return s, f"성공 {ok}/{N_FUZZ}, 변동 키 {len(covered)}/{len(keys)}, 기본입력 포괄 {share:.2f}" + (f"; {errs}" if errs else "")


def score_invalid(h):
    dflt = h.default_inputs()
    cases = []
    for k, v in dflt.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            for bad in (float("nan"), float("inf"), -1e12):
                d = copy.deepcopy(dflt)
                d[k] = bad
                cases.append(("gen", k, d))
    own = list(h.invalid_inputs()) if hasattr(h, "invalid_inputs") else []
    for d in own:
        cases.append(("own", "-", d))
    good, bad_list = 0, []
    for kind, k, d in cases:
        try:
            out = h.run(d)
            passed = kind == "gen" and _finite_outputs(out)
        except ValueError:
            passed = True
        except Exception as e:
            passed = False
            k = f"{k}:{type(e).__name__}"
        if passed:
            good += 1
        elif len(bad_list) < 5:
            bad_list.append(f"{kind}:{k}")
    factor = 1.0 if len(own) >= 5 else len(own) / 5
    s = 5.0 * good / max(1, len(cases)) * factor
    return s, f"{good}/{len(cases)} 처리, 자체 사례 {len(own)}건" + (f"; 실패 {bad_list}" if bad_list else "")


def score_determinism(h):
    d = h.default_inputs()
    snap = copy.deepcopy(d)
    a = h.run(d)
    mutated = json.dumps(d, sort_keys=True, default=str) != json.dumps(snap, sort_keys=True, default=str)
    h.run(h.random_inputs(random.Random(1)))
    b = h.run(copy.deepcopy(snap))
    c = h.run(copy.deepcopy(snap))
    s = (2.5 if _same(a, b) and _same(b, c) else 0) + (2.5 if not mutated else 0)
    return s, f"반복 동일 {_same(a, b) and _same(b, c)}, 입력 불변 {not mutated}"


def score_oracle(h):
    cases = list(h.oracle_cases()) if hasattr(h, "oracle_cases") else []
    good, fails = 0, []
    for c in cases:
        rtol = min(float(c.get("rtol", 0.01)), 0.01)
        try:
            m = float(h.run(c["inputs"])[c["output_key"]])
            e = float(c["expected"])
            if abs(m - e) <= rtol * max(abs(e), 1e-12) and c.get("how"):
                good += 1
            else:
                fails.append(f"{c['output_key']}: {m:.6g} vs {e:.6g}")
        except Exception as ex:
            fails.append(f"{c.get('output_key')}: {type(ex).__name__}")
    s = 10.0 * good / max(5, len(cases))
    return s, f"{good}/{len(cases)} 일치(5건 이상 필요)" + (f"; {fails[:3]}" if fails else "")


def score_bench(h):
    rows = list(h.benchmarks()) if hasattr(h, "benchmarks") else []
    good, detail = 0, []
    valid = 0
    for b in rows:
        src = str(b.get("source", ""))
        if not re.search(r"https?://|doi|10\.\d{4,}/", src, re.I):
            detail.append(f"{b.get('label')}: 출처 URL/DOI 없음")
            continue
        valid += 1
        tol = min(float(b.get("tolerance", 0.3)), 0.30)
        m, o = float(b["model"]), float(b["observed"])
        err = abs(m - o) / max(abs(o), 1e-12)
        if err <= tol:
            good += 1
        else:
            detail.append(f"{b.get('label')}: 오차 {err:.0%} > {tol:.0%}")
    s = 20.0 * good / max(5, valid)
    return s, f"{good}/{valid} 허용오차 이내(출처 있는 5건 이상 필요)" + (f"; {detail[:3]}" if detail else "")


def _json_leaves(obj, ctx_sourced, out, path=""):
    if isinstance(obj, dict):
        here = ctx_sourced
        for k in obj:
            if str(k).lower() in SOURCE_KEYS:
                v = obj[k]
                txt = " ".join(map(str, v)) if isinstance(v, list) else str(v)
                if len(txt) >= 8 and GOOD_SOURCE.search(txt) and not BAD_SOURCE.search(txt):
                    here = True
                elif BAD_SOURCE.search(txt):
                    here = False
        for k in obj:
            if str(k).lower() in NOTE_KEYS:
                v = obj[k]
                txt = " ".join(map(str, v)) if isinstance(v, list) else str(v)
                if BAD_SOURCE.search(txt):
                    here = False
        for k, v in obj.items():
            if str(k).startswith("_") or str(k).lower() in SOURCE_KEYS | NOTE_KEYS:
                continue
            _json_leaves(v, here, out, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _json_leaves(v, ctx_sourced, out, f"{path}[{i}]")
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out.append((path, ctx_sourced))


def score_sources(name):
    files = []
    p = os.path.join(APP, "data", f"{name}_defaults.json")
    if os.path.exists(p):
        files.append(p)
    d = os.path.join(APP, "data", name)
    if os.path.isdir(d):
        files += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json")]
    leaves = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            _json_leaves(json.load(fh), False, leaves)
    if not leaves:
        return 0.0, "JSON 숫자값 없음"
    n_ok = sum(1 for _, s in leaves if s)
    miss = [p for p, s in leaves if not s][:4]
    return 15.0 * n_ok / len(leaves), f"{n_ok}/{len(leaves)} 출처 표기" + (f"; 예: {miss}" if miss else "")


def score_ui(name, h):
    from streamlit.testing.v1 import AppTest
    mod, fn, _ = TOOLS[name]
    script = f"import sys\nsys.path.insert(0, r'{APP}')\nimport {mod}\n{mod}.{fn}()\n"
    cases = [None] + (list(h.ui_cases()) if hasattr(h, "ui_cases") else [])
    good, fails = 0, []
    for i, case in enumerate(cases):
        try:
            at = AppTest.from_string(script, default_timeout=180)
            at.run()
            if case is not None:
                case(at)
            if not at.exception:
                good += 1
            else:
                fails.append(f"#{i} {str(at.exception[0].value)[:60]}")
        except Exception as e:
            fails.append(f"#{i} {type(e).__name__}: {str(e)[:60]}")
    n_extra = len(cases) - 1
    s = 10.0 * good / len(cases) * min(1.0, n_extra / 5)
    return s, f"{good}/{len(cases)} 렌더 성공, 조합 {n_extra}개" + (f"; {fails[:2]}" if fails else "")


def score_doc(name):
    p = os.path.join(ROOT, "docs", TOOLS[name][2])
    if not os.path.exists(p):
        return 0.0, "설명서 없음"
    txt = open(p, encoding="utf-8").read()
    need = {"산식": r"산식|수식|계산식", "출처": r"출처|참고문헌|참고 문헌", "한계": r"한계", "검증": r"검증", "불확실성": r"불확실"}
    have = [k for k, rx in need.items() if re.search(rx, txt)]
    return 5.0 * len(have) / len(need), f"{', '.join(have)}"


def score_tool(name):
    res = {"tool": name, "items": {}}
    t0 = time.time()
    res["items"]["A 단위 테스트"] = score_tests(name)
    try:
        h = importlib.import_module(f"hooks_{name}")
    except Exception as e:
        h = None
        res["hook_error"] = f"{type(e).__name__}: {e}"
    for key, fn in [("B 무작위 강건성", score_fuzz), ("C 잘못된 입력", score_invalid), ("D 결정성", score_determinism),
                    ("E 독립 손계산", score_oracle), ("F 외부 대조", score_bench)]:
        if h is None:
            res["items"][key] = (0.0, "hooks 없음")
            continue
        try:
            res["items"][key] = fn(h)
        except Exception as e:
            res["items"][key] = (0.0, f"채점 중 오류 {type(e).__name__}: {str(e)[:80]}")
    res["items"]["G 기본값 출처"] = score_sources(name)
    try:
        res["items"]["H 화면"] = score_ui(name, h) if h else score_ui(name, type("E", (), {})())
    except Exception as e:
        res["items"]["H 화면"] = (0.0, f"{type(e).__name__}: {str(e)[:80]}")
    res["items"]["I 설명서"] = score_doc(name)
    res["total"] = round(sum(v[0] for v in res["items"].values()), 1)
    res["seconds"] = round(time.time() - t0, 1)
    return res


MAX = {"A 단위 테스트": 15, "B 무작위 강건성": 15, "C 잘못된 입력": 5, "D 결정성": 5, "E 독립 손계산": 10,
       "F 외부 대조": 20, "G 기본값 출처": 15, "H 화면": 10, "I 설명서": 5}


def main(names):
    results = [score_tool(n) for n in names]
    outdir = os.path.join(ROOT, "outputs", "validation")
    os.makedirs(outdir, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M")
    full = set(TOOLS) == set(names)
    lines = [f"# 스크리닝 도구 신뢰성 테스트 ({stamp})", "",
             "채점기: `tools/reliability_score.py` (배점과 규칙은 파일 머리말 참고)", "",
             "| 항목 | 만점 | " + " | ".join(r["tool"] for r in results) + " |",
             "|---|---|" + "---|" * len(results)]
    for k, mx in MAX.items():
        lines.append(f"| {k} | {mx} | " + " | ".join(f"{r['items'][k][0]:.1f}" for r in results) + " |")
    lines.append("| **합계** | 100 | " + " | ".join(f"**{r['total']}**" for r in results) + " |")
    lines += ["", "## 세부"]
    for r in results:
        lines.append(f"### {r['tool']} — {r['total']}점 ({r['seconds']} s)")
        if r.get("hook_error"):
            lines.append(f"- hooks 불러오기 오류: {r['hook_error']}")
        for k, (s, msg) in r["items"].items():
            lines.append(f"- {k}: {s:.1f}/{MAX[k]} — {msg}")
        lines.append("")
    suffix = "" if full else "_" + "_".join(names)
    with open(os.path.join(outdir, f"reliability_scores{suffix}.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    with open(os.path.join(outdir, f"reliability_scores{suffix}.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1, default=str)
    for r in results:
        print(f"{r['tool']:16s} {r['total']:5.1f}  " + "  ".join(f"{k[0]}{v[0]:.1f}" for k, v in r["items"].items()))


if __name__ == "__main__":
    main(sys.argv[1:] or list(TOOLS))
