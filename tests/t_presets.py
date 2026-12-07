"""선택값(프리셋) 데이터 점검: 구조·출처 코드·값 범위, 수준별 적용 후 해석 실행(간편 모드), 물리적 방향성 확인.
실행: .venv\\Scripts\\python.exe tests\\t_presets.py
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import building, db, design  # noqa: E402

P = db.load("presets.json")
fails, n = [], 0
BOUNDS = {"geometry.wwr": (0.02, 0.95), "envelope.wall_u": (0.05, 3.0), "envelope.roof_u": (0.05, 3.0), "envelope.floor_u": (0.05, 3.0),
          "envelope.win_u": (0.4, 6.0), "envelope.shgc": (0.1, 0.9), "envelope.n50": (0.3, 15.0), "systems.heat_eff": (0.5, 7.0),
          "systems.cool_cop": (1.5, 9.0), "systems.hr_eff": (0.0, 0.95), "systems.lpd": (0.5, 30.0), "systems.light_ctrl": (0.2, 1.0),
          "systems.cool_use_frac": (0.0, 1.0), "operation.heat_sp": (14.0, 26.0), "operation.cool_sp": (20.0, 30.0), "econ.discount_rate": (0.0, 0.3)}


def chk(ok, msg):
    global n
    n += 1
    if not ok:
        fails.append(msg)


SRC, STS = P["_meta"]["출처"], set(P["_meta"]["상태 구분"])
D = building.default_inputs()
for field, F in P["fields"].items():
    sec, key = field.split(".")
    chk(sec in D and key in D[sec], f"{field}: 입력 구조에 없는 항목")
    chk(field in BOUNDS, f"{field}: 범위 정의 없음")
    chk(bool(F.get("plain")) and bool(F.get("title")), f"{field}: 쉬운 설명/제목 없음")
    for o in F["options"]:
        chk(o["src"] in SRC, f"{field}/{o['name']}: 출처 코드 {o['src']} 없음")
        chk(o["st"] in STS, f"{field}/{o['name']}: 상태 {o['st']} 미정의")
        lo, hi = BOUNDS.get(field, (None, None))
        chk(lo is None or lo <= o["v"] <= hi, f"{field}/{o['name']}: 값 {o['v']} 범위 밖")
        chk(not o.get("c") or set(o["c"]) <= {"KR", "US", "NL"}, f"{field}/{o['name']}: 국가 코드")
        chk(not o.get("k") or o["k"] in building.HEAT_TYPES, f"{field}/{o['name']}: 열원 코드 {o.get('k')}")
for L in P["levels"]:
    for k, v in L["set"].items():
        name, _, cond = k.partition("@")
        chk(name in P["fields"], f"수준 {L['id']}: {name} 항목 없음")
        lo, hi = BOUNDS.get(name, (None, None))
        chk(v is None or lo <= v <= hi, f"수준 {L['id']}: {name}={v} 범위 밖")
        chk(cond in ("", "resi", "nonresi") or cond in building.HEAT_TYPES, f"수준 {L['id']}: 조건 {cond}")
for s in P["starters"]:
    chk(s["use"] in building.USE_LABELS and s["gfa"] >= 20 and s["floors"] >= 1, f"예시 {s['name']}")


def apply(inp, L):
    use = inp["project"]["use"]
    resi = use in building.RESI_USES
    ht = building.complete_inputs(copy.deepcopy(inp))["systems"]["heat_type"]
    for k, v in L["set"].items():
        name, _, cond = k.partition("@")
        if (cond == "resi" and not resi) or (cond == "nonresi" and resi) or (cond and cond not in ("resi", "nonresi") and cond != ht):
            continue
        sec, key = name.split(".")
        inp[sec][key] = v


# 수준별 해석(간편 모드): 실행 오류 없음 + 오래된 건물 > 현행 법규 > 패시브 순으로 난방에너지가 줄어야 한다(물리적 방향성)
CITY = {"KR": "KR_Seoul", "US": None, "NL": None}
for c in db.cities():
    if CITY.get(c["country"]) is None and c["country"] in CITY:
        CITY[c["country"]] = c["id"]
rows = []
for country, city in CITY.items():
    for use in ("house", "office"):
        res = {}
        for L in P["levels"]:
            if L.get("c") and country not in L["c"]:
                continue
            inp = building.default_inputs(city, use)
            inp["geometry"].update({"gfa": 150.0, "floors": 2} if use == "house" else {"gfa": 3000.0, "floors": 5})
            apply(inp, L)
            try:
                r = design.simulate(inp, mode="quick", sizing=False)
                eui = r["annual"]["eui"]
                heat = r["thermal"]["heat_kwh_m2"]
                res[L["id"]] = (eui, heat)
                rows.append((country, use, L["id"], eui, heat))
                chk(eui is not None and eui > 0, f"{country}/{use}/{L['id']}: EUI 없음")
            except Exception as e:  # noqa: BLE001
                chk(False, f"{country}/{use}/{L['id']}: 해석 오류 {e!r}")
        old = [k for k in res if k.endswith("_old") or k == "nl_1965"]
        if old and "auto" in res and "passive" in res and all(res[k][1] is not None for k in (old[0], "auto", "passive")):
            chk(res[old[0]][1] > res["auto"][1] > res["passive"][1],
                f"{country}/{use}: 난방에너지 순서 이상 (오래된 {res[old[0]][1]:.0f} / 현행 {res['auto'][1]:.0f} / 패시브 {res['passive'][1]:.0f})")

print(f"{'국가':4}{'용도':8}{'수준':10}{'EUI':>10}{'난방':>12}")
for r in rows:
    print(f"{r[0]:4}{r[1]:8}{r[2]:10}{(r[3] or 0):10.1f}{(r[4] if r[4] is not None else float('nan')):12.1f}")
print(f"\n점검 {n}건, 실패 {len(fails)}건")
for f in fails:
    print("  FAIL:", f)
json.dump({"checks": n, "fails": fails, "rows": rows}, open(os.path.join(db.ROOT_DIR, "outputs", "validation", "presets_check.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
sys.exit(1 if fails else 0)
