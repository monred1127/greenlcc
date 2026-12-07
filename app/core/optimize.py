"""목표별 설계 옵션 조합 자동 탐색.

방법: 설계개선 묶음(외피·차양·열원·환기·조명·BEMS·급탕·태양광·절수 …)의 모든 조합(약 1.8~2.8만 개)을 하나의 설계안으로 동시에
계산(grid.Grid: 열부하→설비→요금, 정밀 모드는 EnergyPlus 기준안 해석으로 보정)한 뒤, 법규 최소기준·예산 등 제약을 만족하는 조합 중
목표함수가 가장 좋은 조합을 고른다. 선택된 조합은 EnergyPlus로 다시 해석해 검증한다(verify).
"""
import copy

import numpy as np

from . import analysis, building, db, energy, eplus, grid, optimizer, regulations, weather

OBJECTIVES = {
    "lcc20": "20년 LCC 최소화 (Life-cycle cost)", "lcc30": "30년 LCC 최소화", "capex": "초기투자비 최소화 (목표 절감률 충족·운영비 증가 없음)",
    "energy": "연간 에너지 사용량 최소화 (순 사용량 = 사용량 − 태양광)", "opcost": "연간 운영비 최소화 (에너지+물+유지관리)",
    "peak": "최대 냉난방 부하 최소화", "co2": "탄소배출량 최소화", "payback": "투자금 회수기간 최소화"}


def run(inp_raw, progress=None):
    """조합 전수 평가. 반환 ctx(dict): Grid와 벡터들(세션 보관용, JSON 저장 대상 아님)."""
    say = progress or (lambda m, f=None: None)
    inp = building.complete_inputs(copy.deepcopy(inp_raw))
    mode = inp["project"].get("mode", "quick")
    epw = weather.resolve_epw(inp["project"])[0]
    wx = weather.load(epw)
    base = building.make_design(inp)
    thq = energy.thermal_quick(base, wx)
    calib, th_e = None, None
    if mode == "detailed" and db.eplus_exe():
        say("EnergyPlus 기준안 해석(조합 평가 보정용)…", 0.05)
        th_e, lg = eplus.run(base, wx, epw, "optbase", keep=False)
        if th_e is not None:
            qh, qc = thq["QH_m"].sum(), thq["QC_m"].sum()
            calib = {"heat": float(np.clip(th_e["QH_h"].sum() / qh, 0.1, 10)) if qh > 1 else 1.0,
                     "cool": float(np.clip(th_e["QC_h"].sum() / qc, 0.1, 10)) if qc > 1 else 1.0}
    say("설계 옵션 조합 평가 중…", 0.15)
    G = grid.Grid(inp, base, wx, calib, progress=lambda a, b: say(f"조합 평가 {a}/{b}", 0.15 + 0.75 * a / b), th_ref=th_e)
    legal, rules = regulations.legal_mask(G, inp)
    econ = analysis.econ_params(inp)
    bi = G.base_idx
    V = {}
    for n in (10, 20, 30):
        cap, lcc, AFe, AFi = optimizer.lcc_vectors(G, econ, n, bi)
        V[f"lcc{n}"] = lcc
    M = G.M
    V["capex"] = cap
    V["save"] = (M["energy_cost"][bi] - M["energy_cost"]) + (M["water_cost"][bi] - M["water_cost"]) - (M["maint"] - M["maint"][bi])
    V["opcost"] = M["energy_cost"] + M["water_cost"] + M["maint"]
    V["energy"] = M["site_kwh"] - M["pv_kwh"]
    V["site"] = M["site_kwh"]
    V["peak"] = M["peak_th"]
    V["co2"] = M["co2_t"]
    with np.errstate(divide="ignore", invalid="ignore"):
        V["payback"] = np.where((V["save"] > 0) & (cap > 0), cap / V["save"], np.inf)
    V["save_pct"] = (1 - V["energy"] / max(V["energy"][bi], 1e-9)) * 100
    say(f"{G.n:,}개 조합 평가 완료", 1.0)
    return {"inp": inp, "G": G, "V": V, "legal": legal, "rules": rules, "econ": econ, "wx": wx, "epw": epw, "base": base,
            "calib": calib, "mode": mode, "thq": thq, "currency": db.CURRENCY_SYMBOL[inp["project"]["country"]]}


def feasible(ctx, budget=None, min_save_pct=None, max_payback=None, fixed=None):
    """제약 마스크: 법규 최소기준 + (선택) 예산 상한, 최소 절감률, 최대 회수기간, 고정할 축 레벨."""
    V, G = ctx["V"], ctx["G"]
    m = ctx["legal"].copy()
    if budget is not None:
        m &= V["capex"] <= budget + 1e-6
    if min_save_pct:
        m &= V["save_pct"] >= min_save_pct - 1e-9
    if max_payback:
        m &= (V["payback"] <= max_payback) | (V["capex"] <= 1e-6)
    for ax, lv in (fixed or {}).items():
        if ax in G.L and lv is not None:
            m &= G.L[ax] == lv
    return m


def pick(ctx, objective, mask):
    """목표함수 최적 조합 index(동률이면 초기투자비가 작은 쪽)."""
    V = ctx["V"]
    if not mask.any():
        return None
    key = {"lcc20": V["lcc20"], "lcc30": V["lcc30"], "capex": V["capex"], "energy": V["energy"], "opcost": V["opcost"],
           "peak": V["peak"], "co2": V["co2"], "payback": V["payback"]}[objective]
    if objective == "payback":
        mask = mask & np.isfinite(key)
        if not mask.any():
            return None
    if objective == "capex":            # 투자비만 최소화하면 '에너지는 줄지만 요금은 느는' 조합이 뽑힐 수 있어 운영비가 늘지 않는 조합으로 제한
        mask = mask & (V["save"] >= -1e-6)
        if not mask.any():
            return None
    scale = max(float(np.abs(key[mask & np.isfinite(key)]).max()), 1e-9)
    tie = V["capex"] / max(float(np.abs(V["capex"]).max()), 1e-9) * 1e-7 * scale
    return int(np.argmin(np.where(mask, key + tie, np.inf)))


def describe(ctx, idx):
    G, V = ctx["G"], ctx["V"]
    bi = G.base_idx
    r = G.rows[idx]
    comps = G.components(idx)
    return {"idx": idx, "label": building.levels_label(r["levels"], G.axes), "levels": dict(r["levels"]),
            "capex_inc": float(V["capex"][idx]), "energy_cost": float(G.M["energy_cost"][idx]),
            "saving": float(V["save"][idx]), "energy_saving": float(G.M["energy_cost"][bi] - G.M["energy_cost"][idx]),
            "site_kwh": float(V["site"][idx]), "net_kwh": float(V["energy"][idx]), "save_pct": float(V["save_pct"][idx]),
            "eui": float(V["site"][idx] / ctx["base"]["geo"]["gfa"]), "peak_kw": float(V["peak"][idx]),
            "peak_red_pct": float((1 - V["peak"][idx] / V["peak"][bi]) * 100), "co2_t": float(V["co2"][idx]),
            "co2_red_pct": float((1 - V["co2"][idx] / max(V["co2"][bi], 1e-9)) * 100),
            "payback": None if not np.isfinite(V["payback"][idx]) else float(V["payback"][idx]),
            "lcc10_inc": float(V["lcc10"][idx]), "lcc20_inc": float(V["lcc20"][idx]), "lcc30_inc": float(V["lcc30"][idx]),
            "legal": bool(ctx["legal"][idx]),
            "components": [{"name": c["name"], "capex": c["capex"], "life": c["life"]} for c in comps],
            "rows": [row for c in comps for row in c["rows"]]}


def pareto(ctx, mask, x="capex", y="lcc20", max_pts=4000):
    """산점도용 점들과 파레토 전선(둘 다 작을수록 좋음). 반환: (idx 배열, 전선 idx 배열)."""
    V = ctx["V"]
    idx = np.where(mask)[0]
    xs, ys = V[x][idx], V[y][idx]
    order = np.lexsort((ys, xs))
    front, best = [], np.inf
    for k in order:
        if ys[k] < best - 1e-9:
            front.append(idx[k])
            best = ys[k]
    if len(idx) > max_pts:
        rng = np.random.default_rng(3)
        idx = np.unique(np.concatenate([rng.choice(idx, max_pts, replace=False), np.array(front, dtype=int)]))
    return idx, np.array(front, dtype=int)


def top_table(ctx, objective, mask, n=8):
    V = ctx["V"]
    key = {"lcc20": V["lcc20"], "lcc30": V["lcc30"], "capex": V["capex"], "energy": V["energy"], "opcost": V["opcost"],
           "peak": V["peak"], "co2": V["co2"], "payback": V["payback"]}[objective]
    cand = np.where(mask & np.isfinite(key))[0]
    cand = cand[np.argsort(key[cand], kind="stable")][:n]
    return [describe(ctx, int(i)) for i in cand]


def interaction(ctx, ax_a, lv_a, ax_b, lv_b):
    """두 옵션의 단독 효과와 동시 적용 효과(연간 순절감액·순 에너지)를 비교 - 상호작용 확인용."""
    G, V = ctx["G"], ctx["V"]
    ia, ib, iab = G.find({ax_a: lv_a}), G.find({ax_b: lv_b}), G.find({ax_a: lv_a, ax_b: lv_b})
    bi = G.base_idx
    f = lambda i: {"label": building.levels_label(G.rows[i]["levels"], G.axes), "capex": float(V["capex"][i]), "saving": float(V["save"][i]),
                   "kwh_saving": float(V["energy"][bi] - V["energy"][i]), "lcc20": float(V["lcc20"][i]),
                   "payback": None if not np.isfinite(V["payback"][i]) else float(V["payback"][i])}
    a, b, ab = f(ia), f(ib), f(iab)
    return {"a": a, "b": b, "ab": ab, "sum_saving": a["saving"] + b["saving"],
            "interaction_pct": (ab["saving"] / (a["saving"] + b["saving"]) - 1) * 100 if abs(a["saving"] + b["saving"]) > 1e-9 else 0.0}


def verify(ctx, idx, label=""):
    """선택 조합을 EnergyPlus로 재해석(정밀 모드)해 조합 평가 결과와 비교."""
    G, inp, wx = ctx["G"], ctx["inp"], ctx["wx"]
    d = building.apply_levels(ctx["base"], G.rows[idx]["levels"], G.axes)
    thq = energy.thermal_quick(d, wx, ctx["calib"])
    th_ep, lg = None, None
    if ctx["mode"] == "detailed" and db.eplus_exe():
        th_ep, lg = eplus.run(d, wx, ctx["epw"], "optverify", keep=False)
    f = analysis.evaluate(d, wx, inp, thq, th_ep, label)
    scr = G.rows[idx]
    return {"source": f["source"], "energy_cost": float(f["energy_cost"]), "site_kwh": float(f["site_kwh"]), "co2_t": float(f["co2_t"]),
            "screen_energy_cost": float(scr["energy_cost"]), "screen_site_kwh": float(scr["site_kwh"]),
            "diff_cost_pct": float((f["energy_cost"] / scr["energy_cost"] - 1) * 100) if scr["energy_cost"] else 0.0,
            "diff_kwh_pct": float((f["site_kwh"] / scr["site_kwh"] - 1) * 100) if scr["site_kwh"] else 0.0,
            "eplus_ok": bool(lg and lg.get("ok")), "eplus_warn": lg.get("warnings") if lg else None,
            "regs": regulations.check(inp, f, label or "최적안")}


def to_inputs(ctx, idx):
    """최적 조합을 '설계 대안' 입력(사용자 입력 형식)으로 변환 - 설계 옵션 화면에서 이어서 수정할 수 있게 함."""
    G = ctx["G"]
    d = building.apply_levels(ctx["base"], G.rows[idx]["levels"], G.axes)
    inp = copy.deepcopy({k: v for k, v in ctx["inp"].items() if not k.startswith("_")})
    e, s = inp["envelope"], inp["systems"]
    for k in ("wall_u", "roof_u", "floor_u", "win_u", "n50"):
        e[k] = round(float(d[k]), 4)
    e["shgc"] = round(float(d["shgc"]), 3)
    s.update(heat_type=d["heat_type"], heat_eff=round(float(d["heat_eff"]), 3), cool_cop=round(float(d["cool_cop"]), 3), cool_iplv=None,
             sfp=round(float(d["sfp"]), 3), hr_eff=round(float(d["hr_eff"]), 3), hr_lat=float(d.get("hr_lat") or 0.0) or None,
             dcv=bool(d.get("dcv")), lpd=round(float(d["lpd"]), 3),
             light_ctrl=round(float(d["light_ctrl"]), 3), dhw_type=d["dhw_type"], dhw_eff=round(float(d["dhw_eff"]), 3),
             pv_kwp=round(float(d["pv_kwp"]), 2), shading=bool(d.get("shading")), bems=bool(d.get("bems")),
             water_level=int(G.rows[idx]["levels"].get("W", 0)))
    return inp
