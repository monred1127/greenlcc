"""인증 등급별 최소 생애주기비용(또는 최소 초기투자비) 설계 조합 탐색."""
import numpy as np

from . import costs, db, economics, regulations, scoring
from .scoring import UNIT


def pv_tables(G, econ, n):
    """축·레벨별 교체비/잔존가치 현재가치."""
    r, i = econ["discount_rate"], econ["inflation"]
    rep = np.zeros(G.n)
    for a in G.axis_names:
        for lv in range(len(G.axes[a]["levels"])):
            cap = G.level_capex[(a, lv)]
            if cap <= 0:
                continue
            meta = G.level_meta[(a, lv)]
            inv = (meta["inverter_year"], meta["inverter_fraction"]) if meta.get("inverter_year") else None
            pr, pres = economics.replacement_pv(cap, meta["life"], meta.get("replace_fraction", 1.0), r, i, n, inv)
            rep[G.L[a] == lv] += pr - pres
    return rep


def lcc_vectors(G, econ, n, ref_idx):
    r, i, e = econ["discount_rate"], econ["inflation"], econ["escalation_rate"]
    AFe, AFi = economics.annuity_factor(r, e, n), economics.annuity_factor(r, i, n)
    M = G.M
    rep = pv_tables(G, econ, n)
    capex_inc = M["capex"] - M["capex"][ref_idx]
    lcc_inc = (capex_inc + AFi * (M["maint"] - M["maint"][ref_idx]) + (rep - rep[ref_idx])
               - AFe * (M["energy_cost"][ref_idx] - M["energy_cost"]) - AFi * (M["water_cost"][ref_idx] - M["water_cost"]))
    return capex_inc, lcc_inc, AFe, AFi


def optimize_scheme(sid, G, inp, econ, legal_mask, ref_idx, objective="lcc", n_lcc=20, only_grade=None, extra_units=0.0,
                    exclude_idx=()):
    ctx = scoring.scheme_context(sid, inp)
    out = {"id": sid, "label": ctx["scheme"]["label"], "family": ctx["family"], "version": ctx["scheme"]["version"],
           "applicable": ctx["applicable"], "app_note": ctx["app_note"], "grades": [], "ctx": ctx}
    if not ctx["applicable"]:
        return out
    country = inp["project"]["country"]
    gfa = G.base["geo"]["gfa"]
    capex_inc, lcc_inc, AFe, AFi = lcc_vectors(G, econ, n_lcc, ref_idx)
    E = scoring.energy_points(ctx, G, inp)
    S = scoring.site_points(ctx, inp)
    opts = scoring.measure_options(ctx, G, inp)
    pre_cost, pre_maint, pre_rows, pre_items = scoring.prereq_costs(ctx, G, inp)
    conv = ctx["conv"]
    bonus_ids = {c["id"] for c in ctx["credits"] if c.get("bonus")}
    site_units = sum(v * conv[k] for k, v in S.items())
    kmax = int(max(g["min"] for g in ctx["grades"]) * UNIT + 50)
    gp_price = db.load("costs.json")["items"]["green_power"]["price"][country]
    for gr in ctx["grades"]:
        gname = gr["name"]
        if only_grade and gname != only_grade:
            continue
        use_bonus = ctx["family"] != "GSEED" or gname in ctx["scheme"].get("bonus_grades", [])
        e_units = np.zeros(G.n)
        for cid, p in E.items():
            if cid in bonus_ids and not use_bonus:
                continue
            e_units += p * conv[cid]
        mask = legal_mask.copy()
        reasons = []
        mins = dict(gr.get("mins", {}))
        for c in ctx["credits"]:
            if c.get("required_min"):
                mins[c["id"]] = max(mins.get(c["id"], 0), c["required_min"])
        forced = {}
        for cid, mn in mins.items():
            if cid in E:
                mask &= E[cid] >= mn - 1e-9
                if not (E[cid] >= mn - 1e-9).any():
                    reasons.append(f"{cid} 최소 {mn}점을 만족하는 에너지/설비 조합이 없음")
            else:
                forced[cid] = mn
        for p in ctx["scheme"].get("prereqs", []):
            if "energy_min" in p:
                mask &= G.M["energy_pct"] >= p["energy_min"]
            if p.get("pi_target") and "leed5_pct_incl" in G.M:
                ok_pi = G.M["leed5_pct_incl"] >= 0
                if not (mask & ok_pi).any():
                    reasons.append("EAp2: Appendix G 기준 PI ≤ PIt를 만족하는 조합 없음")
                mask &= ok_pi
            if "water_min" in p:
                mask &= G.M["water_red"] >= p["water_min"]
        if not use_bonus:
            pass
        fee_total, fee_rows, rc_int, rc_cost = costs.certification_fees(ctx["family"], gname, country, gfa,
                                                                         bool(inp["cert"].get("member")))
        rc_pv = 0.0
        if rc_int:
            rc_pv = sum(rc_cost * (1 + econ["inflation"]) ** y / (1 + econ["discount_rate"]) ** y
                        for y in range(rc_int, n_lcc + 1, rc_int))
        gp_annual = np.zeros(G.n)
        if gr.get("renewable_total_pct"):
            short = np.maximum(G.M["site_kwh"] * gr["renewable_total_pct"] / 100 - G.M["pv_kwh"], 0) / 1000.0
            gp_annual = short * gp_price
        thr = gr["min"] * UNIT + extra_units
        kmax = max(kmax, int(thr) + 50)
        g_opts = opts
        if gr.get("renewable_total_pct"):
            # 100% 재생에너지 조달 비용을 별도(gp_annual)로 계상하므로 Tier 3 조달 항목의 비용은 중복 제외
            g_opts = []
            for o in opts:
                if o["credit"].get("green_power_tier"):
                    o = dict(o, levels=[dict(lv, maint=0.0, items=[(n + " [Platinum 100% 조달에 포함]", 0.0) for n, _ in lv["items"]],
                                             items_full=[dict(it, cost=0.0, name=it["name"] + " [Platinum 100% 조달에 포함]")
                                                         for it in lv.get("items_full", [])])
                                        for lv in o["levels"]])
                g_opts.append(o)
        for ex in exclude_idx:
            mask[ex] = False
        best = None
        for bflag in (0, 1):
            dpo = scoring.DP(g_opts, kmax, forced, bflag, AFi, None)
            sel = mask & (G.M["bems"] == bflag)
            if not sel.any():
                continue
            need = thr - e_units - site_units
            ne_cost = dpo.cost_for(np.ceil(need))
            ok = sel & (ne_cost < 1e29)
            if not ok.any():
                continue
            capex_total = capex_inc + ne_cost + pre_cost + fee_total
            lcc_total = lcc_inc + ne_cost + pre_cost + AFi * pre_maint + fee_total + rc_pv + AFi * gp_annual
            obj = lcc_total if objective == "lcc" else capex_total + 1e-6 * lcc_total
            obj = np.where(ok, obj, np.inf)
            i = int(np.argmin(obj))
            if best is None or obj[i] < best["obj"]:
                best = {"obj": float(obj[i]), "idx": i, "dp": dpo, "need": float(np.ceil(need[i])), "bflag": bflag}
        if best is None:
            if not reasons:
                reasons.append("필수조건·최소요건 또는 목표 점수를 만족하는 조합을 현재 조치 범위에서 찾지 못함")
            out["grades"].append({"grade": gname, "feasible": False, "reasons": reasons, "min": gr["min"]})
            continue
        i = best["idx"]
        selected = best["dp"].trace(best["need"])
        # 동일 이행항목(예: 수도계량, 빗물관리, 저방출자재)이 필수조건·여러 항목에 걸쳐 쓰이면 한 번만(최대 물량) 계상
        ne_capex, ne_maint, ne_units, ne_detail, dedup = 0.0, 0.0, 0.0, [], 0.0
        used = dict(pre_items)
        for o, j in selected:
            lv = o["levels"][j]
            cap_c, items_c = 0.0, []
            for it in lv.get("items_full", []):
                add = max(0.0, it["qm"] - used.get(it["iid"], 0.0))
                used[it["iid"]] = max(used.get(it["iid"], 0.0), it["qm"])
                c_add = it["cost"] * (add / it["qm"] if it["qm"] > 0 else 0.0)
                dedup += it["cost"] - c_add
                if it["annual"]:
                    ne_maint += c_add
                    items_c.append((it["name"] + " (연간)", c_add))
                else:
                    cap_c += c_add
                    ne_maint += c_add * it["maint_pct"]
                    items_c.append((it["name"] + ("" if add >= it["qm"] else " (타 항목과 공유분 제외)"), c_add))
            ne_capex += cap_c
            ne_units += lv["units"]
            ne_detail.append({"id": o["credit"]["id"], "name": o["credit"]["name"], "cat": o["credit"]["cat"],
                              "pts": lv["pts"], "capex": cap_c, "items": items_c,
                              "status": o["credit"].get("status", "")})
        credit_pts = {cid: float(p[i]) for cid, p in E.items() if (use_bonus or cid not in bonus_ids)}
        total_units = e_units[i] + site_units + ne_units
        out["grades"].append({
            "grade": gname, "feasible": True, "min": gr["min"], "idx": i, "levels": G.rows[i]["levels"],
            "score": total_units / UNIT, "energy_score": e_units[i] / UNIT, "site_score": site_units / UNIT,
            "measure_score": ne_units / UNIT, "energy_credit_pts": credit_pts, "site_credit_pts": S,
            "measures": ne_detail, "ne_capex": ne_capex, "ne_maint": ne_maint,
            "prereq_capex": pre_cost, "prereq_maint": pre_maint, "prereq_rows": pre_rows,
            "fee_total": fee_total, "fee_rows": fee_rows, "recert_interval": rc_int, "recert_cost": rc_cost,
            "green_power_annual": float(gp_annual[i]), "objective_value": best["obj"], "dedup_saving": dedup,
            "note": gr.get("note", ""),
        })
    return out


def improvement_sequence(G, start_idx, target_levels, econ, n=20):
    """기준안 → 목표 조합까지 비용 대비 효과(생애주기 순절감/투자비)가 큰 순서로 한 단계씩 적용."""
    r, i, e = econ["discount_rate"], econ["inflation"], econ["escalation_rate"]
    AFe, AFi = economics.annuity_factor(r, e, n), economics.annuity_factor(r, i, n)
    cur = dict(G.rows[start_idx]["levels"])
    seq = []
    while True:
        cands = []
        for a, tl in target_levels.items():
            if cur.get(a, 0) < tl:
                nxt = dict(cur)
                nxt[a] = cur.get(a, 0) + 1 if a not in ("H",) else tl
                j, k = G.find(cur), G.find(nxt)
                dcap = G.M["capex"][k] - G.M["capex"][j]
                dsave = (G.M["energy_cost"][j] - G.M["energy_cost"][k]) * AFe + (G.M["water_cost"][j] - G.M["water_cost"][k]) * AFi \
                    - (G.M["maint"][k] - G.M["maint"][j]) * AFi
                dco2 = G.M["co2_t"][j] - G.M["co2_t"][k]
                ratio = dsave / dcap if dcap > 0 else (1e9 if dsave > 0 else -1e9)
                cands.append((ratio, a, nxt, dcap, dsave, dco2, j, k))
        if not cands:
            break
        cands.sort(key=lambda x: -x[0])
        ratio, a, nxt, dcap, dsave, dco2, j, k = cands[0]
        seq.append({"step": len(seq) + 1, "axis": a, "measure": G.axes[a]["levels"][nxt[a]]["name"],
                    "capex_add": float(dcap), "pv_saving": float(dsave), "ratio": float(ratio),
                    "annual_saving": float(G.M["energy_cost"][j] - G.M["energy_cost"][k]),
                    "co2_reduction_t": float(dco2), "site_kwh_after": float(G.M["site_kwh"][k])})
        cur = nxt
    return seq
