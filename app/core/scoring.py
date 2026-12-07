"""인증제도별 점수 산정.

- 에너지·물 연계 항목: 설계안 지표(Grid.M)로부터 벡터 계산
- 비에너지 항목: 이행 비용이 드는 조치(measure) → 다중선택 배낭(DP)으로 '목표 점수 달성 최소비용 조합' 산출
- 입지(site) 항목: 사용자 입지 수준(우수/보통/불리)에 따라 일정 비율 인정(검토 필요 표시)
- 필수항목/최소요건은 강제 포함, 미충족 시 해당 등급 '달성 불가'
"""
import numpy as np

from . import costs, db

SITE_FRAC = {"good": 0.8, "avg": 0.5, "poor": 0.2}
UNIT = 100  # 점수 1점(또는 1%) = 100 단위


def scheme_context(sid, inp):
    s = db.schemes()[sid]
    use = inp["project"]["use"]
    ptype = inp["project"]["project_type"]
    country = inp["project"]["country"]
    applicable = country in s["countries"]
    app_note = s["uses"].get(use, "검토 필요")
    if not applicable:
        app_note = f"적용 불가: {s['label']}은(는) {', '.join(s['countries'])} 소재 건축물 대상"
    elif app_note.startswith("적용 불가"):
        applicable = False
    if "grades_by_type" in s:
        res = "res" if use in ("residential", "house") else "nonres"
        grades = s["grades_by_type"][f"{'existing' if ptype == 'existing' else 'new'}_{res}"]
    else:
        grades = s["grades"]
    credits = []
    for c in s["credits"]:
        if ptype == "new" and c.get("new_construction") is False:
            continue
        credits.append(c)
    # 점수 환산계수
    if s["scoring"] == "normalized":
        base_max = sum(c["max"] for c in credits if not c.get("bonus"))
        conv = {c["id"]: (UNIT * (1.0 if c.get("bonus") else 100.0 / base_max)) for c in credits}
    elif s["scoring"] == "weighted":
        # 분야별 가중치: BREEAM-NL(%) / G-SEED(분야 배점, 합 100점) - 분야 득점률 × 분야 가중치
        w = s["category_weights"]
        catmax = {}
        for c in credits:
            if not c.get("bonus") and c["cat"] != "INN":
                catmax[c["cat"]] = catmax.get(c["cat"], 0) + c["max"]
        conv = {c["id"]: UNIT * (1.0 if (c["cat"] == "INN" or c.get("bonus")) else w[c["cat"]] / catmax[c["cat"]])
                for c in credits}
    else:
        conv = {c["id"]: float(UNIT) for c in credits}
    return {"id": sid, "scheme": s, "family": s["family"], "grades": grades, "credits": credits, "conv": conv,
            "applicable": applicable, "app_note": app_note, "renovation": ptype == "existing"}


def _map_threshold(x, mp):
    out = np.zeros_like(x, dtype=float)
    for thr, pts in mp:
        out = np.where(x >= thr, pts, out)
    return out


def energy_points(ctx, G, inp):
    """에너지·물 연계 항목 점수(원점수) {credit_id: array(n)}."""
    M = G.M
    pts = {}
    use = inp["project"]["use"]
    from .regulations import beng_limits
    lim = beng_limits(use, inp) or {}
    for c in ctx["credits"]:
        k = c["kind"]
        mx = c["max"]
        if k == "energy_pct":
            p = _map_threshold(M["energy_pct"], c["map"])
        elif k == "renewable_pct":
            p = _map_threshold(M["renew_pct"], c["map"])
        elif k == "peak_reduction":
            p = _map_threshold(M["peak_red_pct"], c["map"])
        elif k == "electrification":
            # elec_status: 3=난방·급탕 모두 무연소, 2=난방만, 1=급탕만, 0=없음
            p = np.array([c["map"][str(int(v))] for v in M["elec_status"]], dtype=float)
        elif k == "leed5_energy":
            ap = getattr(G, "appg", None)
            if ap and c.get("bpf"):
                ukey = use if use in c["bpf"] else "other"
                bpf = c["bpf"][ukey].get(ap["cz"], c["bpf"][ukey].get(ap["cz"][0] + "A", 0.6))
                pit = (ap["BBUE"] + bpf * (ap["BBP"] - ap["BBUE"])) / ap["BBP"]
                M["leed5_pct_excl"] = 100 * (1 - (M["src_excl"] / ap["BBP"]) / pit)
                M["leed5_pct_incl"] = 100 * (1 - (M["src_incl"] / ap["BBP"]) / pit)
                G.leed5_pit = pit
            else:
                M["leed5_pct_excl"], M["leed5_pct_incl"] = M["src_excl_pct"], M["src_incl_pct"]
            p = np.maximum(_map_threshold(M["leed5_pct_excl"], c["map_excl"]), _map_threshold(M["leed5_pct_incl"], c["map_incl"]))
        elif k == "leed5_renew_t1":
            p = np.maximum(_map_threshold(M["pv_w_m2_a3"], c["map_capacity"]), _map_threshold(M["renew_pct"], c["map_pct"]))
        elif k == "leed5_peak":
            p = ((M["q50"] <= c["q50_max"]).astype(float) + M["erv_ok"] + _map_threshold(M["peak_red_pct"], c["map_peak"]))
        elif k == "water":
            p = _map_threshold(M["water_red"] + 1e-6, c["map"])
            if c.get("alt_water_bonus"):
                p = np.where((M["rainwater"] > 0) & (p > 0), p + c["alt_water_bonus"], p)
            if c.get("weighted"):
                p = p * mx
        elif k == "bems":
            p = np.where(M["bems"] > 0, c["map"]["1"], c["map"]["0"]).astype(float)
        elif k == "shading":
            p = np.where(M["shading"] > 0, c["map"]["1"], c["map"]["0"]).astype(float)
        elif k == "lighting_ctrl":
            p = np.array([c["map"][str(int(v))] for v in M["lpd_level"]], dtype=float)
        elif k == "rainwater":
            p = np.where(M["rainwater"] > 0, c["map"]["1"], c["map"]["0"]).astype(float)
        elif k == "low_carbon_source":
            ht = M["heat_type"]
            p = np.select([ht == "gshp", ht == "ashp"], [c["map"]["gshp"], c["map"]["ashp"]], c["map"]["none"]) * mx
        elif k == "kr_energy_grade":
            p = np.array([c["map"].get(g, 0.0) for g in M["kr_grade"]]) * mx
        elif k == "kr_renewable":
            ratio = M["pv_kwh"] * 2.75 / np.maximum(M["kr_primary"] * G.base["geo"]["cond_area"] + M["pv_kwh"] * 2.75, 1) * 100
            p = _map_threshold(ratio, c["map"]) * mx
        elif k == "zeb_bonus":
            p = np.array([c["map"].get(z, 0) if z else 0 for z in M["zeb"]], dtype=float)
        elif k == "beng2_reduction":
            ref = lim.get("BENG2", 40)
            red = (1 - M["beng2"] / ref) * 100
            mp = c["map_renovation"] if ctx["renovation"] else c["map"]
            p = _map_threshold(red, mp)
            beng1_ok = M["beng1"] <= lim.get("BENG1", 90) * (1 - c.get("beng1_min_reduction", 0) / 100)
            p = np.where(beng1_ok, p, 0.0)
        elif k == "beng2_negative":
            p = np.zeros(G.n)
            for thr, v in c["map"]:
                p = np.where(M["beng2"] <= thr, v, p)
        else:
            continue
        pts[c["id"]] = np.minimum(p, mx)
    return pts


def measure_options(ctx, G, inp):
    """비용이 드는 비에너지 항목의 레벨별 (점수단위, 초기비용, 연간유지비, 항목내역)."""
    country = inp["project"]["country"]
    retro = db.load("costs.json")["existing_building_retrofit_mult"] if ctx["renovation"] else 1.0
    ovr = inp["cost"].get("unit_overrides") or {}
    items_db = db.load("costs.json")["items"]
    opts = []
    for c in ctx["credits"]:
        if c["kind"] != "measure":
            continue
        if c.get("requires_approval") and not inp["cert"].get("allow_approval_credits"):
            continue      # 심의·승인이 필요한 항목은 비용만으로 확보할 수 없으므로 기본 제외
        lvls = []
        for lv in c["levels"]:
            cap, maint, det, full = 0.0, 0.0, [], []
            for iid, qm in lv["items"]:
                cst, it = costs.item_cost(iid, qm, country, G.q, retro, ovr, annual_mwh=G.q.get("site_mwh", 0.0))
                full.append({"name": it["name"], "cost": cst, "iid": iid, "qm": qm, "annual": bool(it.get("annual")),
                             "maint_pct": it.get("maint_pct", 0.0)})
                if it.get("annual"):          # 연간 반복비용(재생에너지 조달 등) → 유지비로 처리
                    maint += cst
                    det.append((it["name"] + " (연간)", cst))
                    continue
                cap += cst
                maint += cst * it.get("maint_pct", 0.0)
                det.append((it["name"], cst))
            lvls.append({"pts": lv["pts"], "units": int(round(lv["pts"] * ctx["conv"][c["id"]])), "capex": cap,
                         "maint": maint, "items": det, "items_full": full, "annual_only": cap == 0 and maint > 0})
        opts.append({"credit": c, "levels": lvls})
    return opts


def site_points(ctx, inp):
    f = SITE_FRAC.get(inp.get("site", {}).get("quality", "avg"), 0.5)
    pts = {}
    for c in ctx["credits"]:
        if c["kind"] == "site":
            pts[c["id"]] = round(c["max"] * f * 2) / 2 if ctx["family"] != "GSEED" else round(c["max"] * f, 1)
    return pts


def prereq_costs(ctx, G, inp):
    country = inp["project"]["country"]
    retro = db.load("costs.json")["existing_building_retrofit_mult"] if ctx["renovation"] else 1.0
    ovr = inp["cost"].get("unit_overrides") or {}
    rows, total, maint = [], 0.0, 0.0
    seen = {}
    for p in ctx["scheme"].get("prereqs", []):
        for iid, qm in p.get("items", []):
            seen[iid] = max(seen.get(iid, 0), qm)
    for iid, qm in seen.items():
        cst, it = costs.item_cost(iid, qm, country, G.q, retro, ovr)
        rows.append((f"[필수] {it['name']}", cst))
        total += cst
        maint += cst * it.get("maint_pct", 0.0)
    return total, maint, rows, seen


class DP:
    """다중선택 배낭: 목표 점수단위 이상 달성 최소 (생애주기 환산)비용."""

    def __init__(self, opts, kmax, forced, B_flag, lcc_factor, prereq_items):
        self.opts = [o for o in opts if not (o["credit"].get("requires_B") and not B_flag)]
        self.kmax = kmax
        INF = 1e30
        dp = np.full(kmax + 1, INF)
        dp[0] = 0.0
        self.choice, self.prev = [], []
        for o in self.opts:
            cid = o["credit"]["id"]
            fmin = forced.get(cid, 0)
            new = dp.copy() if fmin <= 0 else np.full(kmax + 1, INF)
            ch = np.full(kmax + 1, -1, dtype=np.int16)
            pv = np.arange(kmax + 1, dtype=np.int32)
            for j, lv in enumerate(o["levels"]):
                if lv["pts"] + 1e-9 < fmin:
                    continue
                # 필수항목에 이미 포함된 동일 항목은 비용 중복 제외(근사: 수량 큰 쪽만 계상)
                c = lv["capex"] + lcc_factor * lv["maint"]
                u = lv["units"]
                cand = np.full(kmax + 1, INF)
                if u <= kmax:
                    cand[u:] = dp[:kmax + 1 - u] + c
                src = np.arange(kmax + 1, dtype=np.int32) - u
                tail_lo = max(kmax - u + 1, 0)
                if tail_lo <= kmax:
                    t = dp[tail_lo:]
                    a = int(np.argmin(t))
                    if t[a] + c < cand[kmax]:
                        cand[kmax] = t[a] + c
                        src[kmax] = tail_lo + a
                better = cand < new
                new = np.where(better, cand, new)
                ch = np.where(better, j, ch)
                pv = np.where(better, src, pv)
            dp = new
            self.choice.append(ch)
            self.prev.append(pv)
        self.dp = dp
        # 접미 최소(≥k 달성)
        suf = dp.copy()
        arg = np.arange(kmax + 1)
        for k in range(kmax - 1, -1, -1):
            if suf[k + 1] < suf[k]:
                suf[k] = suf[k + 1]
                arg[k] = arg[k + 1]
        self.suf, self.arg = suf, arg

    def cost_for(self, need):
        need = np.clip(need, 0, self.kmax).astype(int)
        return self.suf[need]

    def trace(self, need):
        need = int(min(max(need, 0), self.kmax))
        k = int(self.arg[need])
        sel = []
        for i in range(len(self.opts) - 1, -1, -1):
            j = int(self.choice[i][k])
            if j >= 0:
                sel.append((self.opts[i], j))
                k = int(self.prev[i][k])
        return sel[::-1]
