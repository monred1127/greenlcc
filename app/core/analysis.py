"""분석 파이프라인: 입력 보완 → 기준설계 → (정밀: EnergyPlus 보정) → 조합 평가 → 법규 기준안 →
인증 등급별 최적 조합 → 최종 검증(정밀: EnergyPlus 재해석) → 요금·LCC·민감도 → 추천."""
import copy
import os
import time

import numpy as np

from . import building, costs, db, economics, energy, eplus, grid, optimizer, regulations, scoring, tariff, uncertainty, weather
from .scoring import UNIT

DISCLAIMER = ("본 결과는 사전 인증 가능성 및 사업성 검토용입니다. 인증 등급의 최종 취득 여부는 공인 인증기관"
              "(USGBC/GBCI, 한국 녹색건축 인증기관, DGBC)의 심사에 따라 결정됩니다. 단가·일부 점수구간은 추정값을 포함합니다.")


class Log:
    def __init__(self, cb=None):
        self.items, self.cb = [], cb

    def __call__(self, msg, level="info", frac=None):
        self.items.append({"t": time.strftime("%H:%M:%S"), "level": level, "msg": msg})
        if self.cb:
            self.cb(msg, frac)


def econ_params(inp, scenario=None):
    ec = inp["econ"]
    sc = scenario or ec.get("escalation", "esc2")
    rates = {"freeze": 0.0, "esc2": 0.02, "esc5": 0.05, "custom": ec.get("custom_escalation", 0.03)}
    return {"discount_rate": ec["discount_rate"], "inflation": ec["inflation"], "escalation_rate": rates[sc],
            "scenario": sc}


def evaluate(d, wx, inp, th_quick, th_ep=None, label=""):
    """설계안 1개의 최종 에너지·요금·지표."""
    th = dict(th_quick)
    if th_ep is not None:
        for k in ("QH_h", "QC_h", "light_h", "equip_h", "zones"):
            th[k] = th_ep.get(k)
    hourly = energy.plant(d, wx, th)
    S = energy.summarize(d, hourly, wx, inp)
    persons = d["geo"]["gfa"] / d["occ_m2_pp"]
    wm3 = persons * d["water_l_person_day"] * d["op_days"] / 1000.0 * (1 - d.get("water_reduction", 0))
    B = tariff.bill(d["country"], S["elec_h"], S["pv_h"], S["fuel_kwh"], S["dh_kwh"], inp, wm3)
    an = S["annual"]
    mb = grid.metric_block(d, an, S["pv_kwh"], inp, db.load("factors.json"),
                           th_quick["peak_heat_kw"] + th_quick["peak_cool_kw"], wm3)
    kr_thr = db.load("regulations.json")["KR"]["EFF_GRADE"]["thresholds"]
    mb.update({"kr_grade": grid.kr_grade(mb["kr_primary"], kr_thr), "zeb": grid.zeb_grade(mb["zeb_ratio"]),
               "bems": int(d.get("bems", False)), "shading": int(d.get("shading", False)),
               "lpd_level": d["levels"].get("L", 0), "water_red": d.get("water_reduction", 0) * 100,
               "rainwater": int(d.get("rainwater", False)), "heat_type": d["heat_type"],
               "energy_cost": B["energy_total"], "water_cost": B["water"], "bill": B, "summary": S,
               "label": label, "source": "EnergyPlus" if th_ep is not None else "간편모델"})
    return mb


class Mini:
    """최종 검증용 소형 Grid (scoring.energy_points 재사용)."""

    def __init__(self, rows, base, ref, appg=None):
        self.base, self.n, self.appg = base, len(rows), appg
        keys = ["energy_cost", "co2_t", "renew_pct", "peak_th", "elec_status", "water_red", "bems", "shading",
                "lpd_level", "rainwater", "pv_kwh", "kr_primary", "beng1", "beng2", "site_kwh", "src_excl", "src_incl",
                "q50", "erv_ok", "pv_w_m2_a3"]
        self.M = {k: np.array([r[k] for r in rows], dtype=float) for k in keys}
        self.M["heat_type"] = np.array([r["heat_type"] for r in rows])
        self.M["kr_grade"] = np.array([r["kr_grade"] for r in rows])
        self.M["zeb"] = np.array([r["zeb"] or "" for r in rows])
        cp = (1 - self.M["energy_cost"] / ref["energy_cost"]) * 100
        gp = (1 - self.M["co2_t"] / max(ref["co2_t"], 1e-9)) * 100
        self.M["energy_pct"] = 0.5 * (cp + gp)
        self.M["peak_red_pct"] = (1 - self.M["peak_th"] / ref["peak_th"]) * 100
        self.M["src_excl_pct"] = (1 - self.M["src_excl"] / ref["src_excl"]) * 100
        self.M["src_incl_pct"] = (1 - self.M["src_incl"] / ref["src_excl"]) * 100


def run_analysis(inp_raw, progress=None):
    t0 = time.time()
    log = Log(progress)
    inp = building.complete_inputs(copy.deepcopy(inp_raw))
    country = inp["project"]["country"]
    mode = inp["project"].get("mode", "quick")
    epw = weather.resolve_epw(inp["project"])[0]
    wx = weather.load(epw)
    log(f"기상데이터: {os.path.basename(epw)}", frac=0.02)
    base = building.make_design(inp)
    th_b = energy.thermal_quick(base, wx)
    calib, ep_logs, th_e = None, [], None
    if mode == "detailed":
        if not db.eplus_exe():
            log("EnergyPlus를 찾을 수 없어 간편 모드로 전환합니다.", "error")
            mode = "quick"
        else:
            log("EnergyPlus 기준설계 해석 중 (간편모델 보정용)…", frac=0.05)
            th_e, lg = eplus.run(base, wx, epw, "baseline")
            ep_logs.append(dict(lg, design="기준설계(보정용)"))
            if th_e is None:
                log("EnergyPlus 기준설계 해석 실패 → 간편 모드로 계속: " + "; ".join(lg["errors"][-3:]), "error")
                mode = "quick"
            else:
                qh, qc = th_b["QH_m"].sum(), th_b["QC_m"].sum()
                calib = {"heat": float(np.clip(th_e["QH_h"].sum() / qh, 0.1, 10)) if qh > 1 else 1.0,
                         "cool": float(np.clip(th_e["QC_h"].sum() / qc, 0.1, 10)) if qc > 1 else 1.0}
                log(f"보정계수: 난방 {calib['heat']:.2f}, 냉방 {calib['cool']:.2f} (EnergyPlus/간편모델)", frac=0.1)
    log("설계개선 조합 평가 중…", frac=0.12)
    G = grid.Grid(inp, base, wx, calib, progress=(lambda a, b: log(f"조합 평가 {a}/{b}", frac=0.12 + 0.3 * a / b))
                  if progress else None, th_ref=th_e if mode == "detailed" else None)
    log(f"{G.n:,}개 설계 조합 평가 완료", frac=0.42)
    legal, legal_rules = regulations.legal_mask(G, inp)
    lcc_n = int(inp["cert"].get("lcc_years", 20))
    econ = econ_params(inp)
    _, lcc_inc0, _, _ = optimizer.lcc_vectors(G, econ, lcc_n, G.base_idx)
    # 법규 충족 기준안 = 법규를 만족하는 최소 초기투자비 조합(동률 시 LCC 최소) - 인증 미취득 시의 합리적 설계
    legal_idx = int(np.argmin(np.where(legal, G.M["capex"] + 1e-6 * lcc_inc0, np.inf)))
    if legal_idx != G.base_idx:
        log("법규 충족을 위해 기준설계 보완: " + building.levels_label(G.rows[legal_idx]["levels"], G.axes), "warn")
    # 인증별 최적화
    schemes_res = []
    sel = inp["cert"].get("schemes") or list(db.schemes().keys())
    for k, sid in enumerate(sel):
        log(f"{db.schemes()[sid]['label']} 등급별 최적 조합 탐색…", frac=0.45 + 0.15 * k / max(len(sel), 1))
        schemes_res.append(optimizer.optimize_scheme(sid, G, inp, econ, legal, legal_idx,
                                                     inp["cert"].get("objective", "lcc"), lcc_n))
    # 최종 검증(정밀: EnergyPlus 재해석)
    final = {}

    def finalize(indices, frac0=0.62):
        new = sorted(set(indices) - set(final))
        if not new:
            return
        designs = {i: building.apply_levels(base, G.rows[i]["levels"], G.axes) for i in new}
        thq = {i: energy.thermal_quick(designs[i], wx, calib) for i in new}
        th_ep = {}
        if mode == "detailed":
            log(f"EnergyPlus 최종 해석 {len(new)}개 설계안 실행 중(병렬)…", frac=frac0)
            res = eplus.run_many([(i, designs[i]) for i in new], epw, wx,
                                 progress=lambda a, b: log(f"EnergyPlus {a}/{b} 완료", frac=frac0 + 0.25 * a / b))
            for i, (th, lg) in res.items():
                ep_logs.append(dict(lg, design=building.levels_label(G.rows[i]["levels"], G.axes)))
                if th is not None:
                    th_ep[i] = th
                else:
                    log(f"EnergyPlus 해석 실패(설계안 {i}) → 간편모델 결과 사용", "error")
        for i in new:
            f = evaluate(designs[i], wx, inp, thq[i], th_ep.get(i), building.levels_label(G.rows[i]["levels"], G.axes))
            f.update(capex_measures=G.rows[i]["capex"], maint_measures=G.rows[i]["maint"], levels=G.rows[i]["levels"],
                     low_carbon_mat=False)
            final[i] = f

    targets = [G.base_idx, legal_idx] + [g["idx"] for s in schemes_res for g in s["grades"] if g.get("feasible")]
    finalize(targets)
    user_f, legal_f = final[G.base_idx], final[legal_idx]
    base_construction = inp["cost"]["construction_cost"]

    def build_option(s, g):
        ctx = s["ctx"]
        keys = sorted(final)
        mini = Mini([final[k] for k in keys], base, user_f, G.appg)
        Efin = scoring.energy_points(ctx, mini, inp)
        bonus_ids = {c["id"] for c in ctx["credits"] if c.get("bonus")}
        if True:
            i = g["idx"]
            f = final[i]
            p = keys.index(i)
            use_bonus = s["family"] != "GSEED" or g["grade"] in ctx["scheme"].get("bonus_grades", [])
            e_units = sum(v[p] * ctx["conv"][cid] for cid, v in Efin.items() if use_bonus or cid not in bonus_ids)
            score_final = (e_units + g["site_score"] * UNIT + g["measure_score"] * UNIT) / UNIT
            # 공동 상한(cap_group) 적용: 예) LEED v5 EAc4 Tier1 + Tier3 합산 최대 5점
            for c in ctx["credits"]:
                if c.get("cap_group") and c["kind"] != "measure" and c["id"] in Efin:
                    grp_pts = Efin[c["id"]][p] + sum(m["pts"] for m in g["measures"]
                                                     if next((cc for cc in ctx["credits"] if cc["id"] == m["id"]), {}).get("cap_group") == c["cap_group"])
                    score_final -= max(0.0, grp_pts - c["group_max"]) * ctx["conv"][c["id"]] / UNIT
            achieved = score_final + 1e-6 >= g["min"]
            mins_ok, mins_fail = True, []
            for cid, mn in (next((gg for gg in ctx["grades"] if gg["name"] == g["grade"]), {}).get("mins", {}) or {}).items():
                if cid in Efin and Efin[cid][p] < mn - 1e-9:
                    mins_ok = False
                    mins_fail.append(f"{cid} {float(Efin[cid][p]):.0f} < 최소 {mn}")
            comps = []
            for comp in G.components(i):
                lv_legal = G.rows[legal_idx]["levels"].get(comp["axis"], 0)
                if comp["level"] != lv_legal:
                    comp = dict(comp, capex=comp["capex"] - G.level_capex[(comp["axis"], lv_legal)])
                    comps.append(comp)
            capex_inc = (f["capex_measures"] - legal_f["capex_measures"]) + g["ne_capex"] + g["prereq_capex"] + g["fee_total"]
            opt = {"capex_inc": capex_inc, "energy_cost": f["energy_cost"], "water_cost": f["water_cost"],
                   "maint_inc": (f["maint_measures"] - legal_f["maint_measures"]) + g["ne_maint"] + g["prereq_maint"],
                   "green_power": g["green_power_annual"], "components": comps,
                   "recert_interval": g["recert_interval"], "recert_cost": g["recert_cost"]}
            basee = {"energy_cost": legal_f["energy_cost"], "water_cost": legal_f["water_cost"]}
            ind = {n: economics.indicators(opt, basee, econ, n, base_construction) for n in (10, 20, 30)}
            scen = {}
            for sc in ("freeze", "esc2", "esc5", "custom"):
                e2 = econ_params(inp, sc)
                r = economics.indicators(opt, basee, e2, lcc_n, base_construction)
                scen[sc] = {"npv": r["npv"], "lcc": r["lcc"], "disc_payback": r["disc_payback"], "rate": e2["escalation_rate"]}
            seq = optimizer.improvement_sequence(G, legal_idx, G.rows[i]["levels"], econ, lcc_n)
            site_share = g["site_score"] / max(g["min"], 1)
            margin = score_final - g["min"]
            est_share = sum(1 for m in g["measures"] if m.get("status")) / max(len(g["measures"]), 1)
            feas = float(np.clip(0.55 + margin / 10.0, 0.05, 0.95) * (1 - 0.4 * site_share) * (1.0 if mode == "detailed" else 0.9))
            if not achieved or not mins_ok:
                feas *= 0.3
            return {
                "scheme": s["id"], "scheme_label": s["label"], "family": s["family"], "version": s["version"],
                "grade": g["grade"], "feasible": True, "achieved_final": bool(achieved and mins_ok), "mins_fail": mins_fail, "min": g["min"],
                "score_screen": g["score"], "score_final": score_final, "energy_score": e_units / UNIT,
                "site_score": g["site_score"], "measure_score": g["measure_score"],
                "energy_credit_pts": {cid: float(v[p]) for cid, v in Efin.items()},
                "site_credit_pts": g["site_credit_pts"], "measures": g["measures"], "prereq_rows": g["prereq_rows"],
                "fee_rows": g["fee_rows"], "levels": G.rows[i]["levels"], "design_label": f["label"], "idx": i,
                "capex_breakdown": {
                    "설계개선(에너지·물)": f["capex_measures"] - legal_f["capex_measures"],
                    "비에너지 인증항목": g["ne_capex"], "필수조건 이행": g["prereq_capex"], "인증 수수료·컨설팅": g["fee_total"]},
                "measure_rows": [r for comp in G.components(i) for r in comp["rows"]],
                "capex_inc": capex_inc, "capex_total": base_construction + capex_inc,
                "energy_cost": f["energy_cost"], "water_cost": f["water_cost"],
                "energy_saving": legal_f["energy_cost"] - f["energy_cost"], "water_saving": legal_f["water_cost"] - f["water_cost"],
                "maint_inc": opt["maint_inc"], "green_power": opt["green_power"],
                "recert_interval": g["recert_interval"], "recert_cost": g["recert_cost"],
                "site_kwh": f["site_kwh"], "elec_kwh": f["elec_kwh"], "fuel_kwh": f["fuel_kwh"], "pv_kwh": f["pv_kwh"],
                "eui": f["site_kwh"] / base["geo"]["gfa"], "co2_t": f["co2_t"],
                "saving_pct": (1 - f["site_kwh"] / legal_f["site_kwh"]) * 100,
                "ind": ind, "scenarios": scen, "sequence": seq, "feasibility": feas, "final": f,
                "margin": margin, "note": g.get("note", ""), "opt_in": opt,
            }

    options = []
    for s in schemes_res:
        if not s["applicable"]:
            for gr in s["ctx"]["grades"]:
                options.append({"scheme": s["id"], "scheme_label": s["label"], "family": s["family"], "grade": gr["name"],
                                "feasible": False, "applicable": False, "reasons": [s["app_note"]], "min": gr["min"]})
            continue
        for g in s["grades"]:
            if not g.get("feasible"):
                options.append({"scheme": s["id"], "scheme_label": s["label"], "family": s["family"], "grade": g["grade"],
                                "feasible": False, "reasons": g["reasons"], "min": g["min"]})
                continue
            o = build_option(s, g)
            # 최종 검증에서 목표 미달 시: 부족분+0.5점 여유를 요구하여 재탐색 (최대 2회)
            tries = 0
            excl = [g["idx"]]
            while not o["achieved_final"] and tries < 2:
                tries += 1
                short = max(o["score_screen"] - o["score_final"], o["min"] - o["score_final"], 0) + 0.5 * tries
                why = (f"최종 검증 점수 {o['score_final']:.1f} < {o['min']}" if o["score_final"] + 1e-6 < o["min"]
                       else f"최종 점수 {o['score_final']:.1f} ≥ {o['min']}이나 최소요건 미달({', '.join(o['mins_fail'])})")
                log(f"{s['label']} {g['grade']}: {why} → 보강 조합 재탐색", "warn")
                r2 = optimizer.optimize_scheme(s["id"], G, inp, econ, legal, legal_idx, inp["cert"].get("objective", "lcc"), lcc_n,
                                               only_grade=g["grade"], extra_units=short * UNIT, exclude_idx=excl)
                g2 = r2["grades"][0] if r2["grades"] else None
                if not g2 or not g2.get("feasible"):
                    break
                finalize([g2["idx"]], 0.88)
                o2 = build_option(s, g2)
                o2["repaired"] = f"1차 조합이 최종 검증에서 미달하여 재탐색({tries}회)"
                excl.append(g2["idx"])
                o = o2
            options.append(o)
    rec = recommend(options, inp, lcc_n)
    # 간접편익(선택)
    for o in options:
        if o.get("feasible"):
            o["indirect"] = indirect(o, inp, econ, lcc_n)
    reg_rows = regulations.check(inp, user_f, "사용자 입력 기준설계") + regulations.check(inp, legal_f, "법규 충족 기준안")
    # 입력 불확실성(기본값 의존도 반영)과 실측 보정
    log("입력 불확실성 분석(몬테카를로) 중…", frac=0.93)
    unc = uncertainty.input_uncertainty(base, inp, wx, calib, n=200, scale_to=user_f["site_kwh"] / base["geo"]["gfa"])
    unc.pop("samples", None)
    valid = db.load("validation_summary.json") if os.path.exists(os.path.join(db.DATA_DIR, "validation_summary.json")) else None
    if valid:
        unc["model_error"] = valid.get(mode)
    cal = None
    meas = inp.get("measured") or {}
    if meas.get("monthly_elec_kwh") or meas.get("annual_elec_kwh") or meas.get("annual_site_kwh"):
        cal = uncertainty.calibrate(base, inp, wx, calib, meas, n=200)
        cal.pop("design", None)
    out = {
        "inputs": inp, "inputs_raw": copy.deepcopy(inp_raw), "mode": mode, "calib": calib, "weather": wx.summary(), "epw": epw,
        "base_design": base, "grid_n": G.n, "axes": {a: G.axes[a]["label"] for a in G.axis_names},
        "user_baseline": user_f, "legal_baseline": legal_f, "legal_rules": legal_rules,
        "legal_label": building.levels_label(G.rows[legal_idx]["levels"], G.axes),
        "legal_capex": legal_f["capex_measures"] - user_f["capex_measures"],
        "schemes": [{k: v for k, v in s.items() if k != "ctx"} for s in schemes_res],
        "options": options, "recommendation": rec, "regulations": reg_rows,
        "eplus_logs": ep_logs, "log": log.items, "elapsed_s": round(time.time() - t0, 1),
        "lcc_years": lcc_n, "econ": econ, "quantities": G.q, "disclaimer": DISCLAIMER,
        "currency": db.CURRENCY[country], "symbol": db.CURRENCY_SYMBOL[country],
        "reliability": reliability(inp, mode, cal),
        "assumptions": inp["_assumptions"],
        "uncertainty": unc, "calibration": cal, "appg": G.appg,
    }
    log(f"분석 완료 ({out['elapsed_s']}초)", frac=1.0)
    return out


def indirect(o, inp, econ, n):
    ec = inp["econ"]
    rent = ec.get("rent_m2_year")
    if not ec.get("indirect") or not rent:
        return None
    area = inp["geometry"]["gfa"] * 0.8
    prem = {"LEED": ec.get("rent_premium_pct", 3.0), "GSEED": ec.get("rent_premium_pct", 3.0) * 0.5,
            "BREEAM-NL": ec.get("rent_premium_pct", 3.0)}[o["family"]] / 100.0
    af = economics.annuity_factor(econ["discount_rate"], econ["inflation"], n)
    pv = rent * area * prem * af
    return {"rent_premium_pv": pv, "npv_with_indirect": o["ind"][n]["npv"] + pv,
            "note": "임대료 프리미엄은 객관적 입증이 어려운 간접편익으로, 확정 수익이 아닌 선택적 시나리오입니다."}


def reliability(inp, mode, cal=None):
    """입력 충실도 + 실측 검증 여부. 실제 프로젝트 검증에서 입력이 충실해도 EUI 오차가 약 24%였으므로
    '높음'은 월별 실측 12개월로 ASHRAE Guideline 14 기준을 만족한 경우에만 부여한다."""
    a = inp["_assumptions"]
    n_est = sum(1 for x in a if "추정" in str(x["상태"]))
    keys = {"외벽 열관류율 U (W/m²K)", "창호 열관류율 U (W/m²K)", "난방방식", "냉방 COP (계절 평균 기준)", "조명밀도 LPD (W/m²)",
            "기기발열 EPD (W/m²)", "기준 공사비 (총액)"}
    missing = [x["항목"] for x in a if x["항목"] in keys]
    g14_ok = bool(cal and cal["after"] and cal["after"].get("pass"))
    if mode == "detailed" and len(missing) <= 1:
        level = "높음" if g14_ok else "보통"
    else:
        level = "보통" if len(missing) <= 3 else "낮음"
    if missing:
        advice = "핵심 입력(외피 U값, 설비 효율, 조명·기기 부하, 공사비)을 실제 설계값으로 입력하고 정밀 모드로 재분석하면 신뢰도가 높아집니다."
    elif not g14_ok:
        advice = "주요 입력이 제공되었습니다. 12개월 월별 실측 사용량을 입력해 ASHRAE Guideline 14 기준을 만족하면 '높음'이 됩니다. 단가는 견적으로 교체하세요."
    else:
        advice = "월별 실측으로 보정되어 ASHRAE Guideline 14 기준을 만족합니다. 단가는 견적으로 교체하세요."
    return {"level": level, "n_defaults": len(a), "n_estimates": n_est, "missing_key_inputs": missing, "g14_pass": g14_ok,
            "mode": "정밀(EnergyPlus)" if mode == "detailed" else "간편(월간 열수지 추정모델)", "advice": advice}


CRIT = [("capex_inc", "추가 초기투자비", -1), ("opex", "연간 운영비", -1), ("payback", "투자회수기간", -1),
        ("lcc", "생애주기비용", -1), ("saving_pct", "에너지 절감률", 1), ("co2_t", "탄소배출량", -1),
        ("feasibility", "인증 취득 가능성", 1)]
# 기본 가중치: '경제적으로 가장 유리한' 등급 추천 목적에 맞게 경제성 지표 비중 75%, 환경·취득가능성 25% (화면에서 변경 가능)
DEFAULT_W = {"capex_inc": 0.15, "opex": 0.10, "payback": 0.15, "lcc": 0.35, "saving_pct": 0.05, "co2_t": 0.05, "feasibility": 0.15}


def recommend(options, inp, n, weights=None):
    w = weights or inp["cert"].get("weights") or DEFAULT_W
    cands = [o for o in options if o.get("feasible")]
    if not cands:
        return None
    vals = {}
    for o in cands:
        o["opex"] = o["energy_cost"] + o["water_cost"] + o["maint_inc"] + o["green_power"]
        pb = o["ind"][n]["simple_payback"]
        o["payback"] = pb if np.isfinite(pb) else 99.0
        o["lcc"] = o["ind"][n]["lcc"]
    for key, _, sgn in CRIT:
        v = np.array([o[key] for o in cands], dtype=float)
        if key == "feasibility":
            vals[key] = np.clip(v, 0, 1)        # 이미 0~1 지표 → 절대값 사용(작은 차이 과대평가 방지)
            continue
        lo, hi = v.min(), v.max()
        norm = np.ones_like(v) if hi - lo < 1e-12 else (v - lo) / (hi - lo)
        vals[key] = norm if sgn > 0 else 1 - norm
    score = sum(w.get(k, 0) * vals[k] for k, _, _ in CRIT)
    for o, s in zip(cands, score):
        o["rec_score"] = float(s)
    order = np.argsort(-score)
    best = cands[int(order[0])]
    by = {}
    for key, label, sgn in CRIT:
        j = int(np.argmax(vals[key]))
        by[label] = f"{cands[j]['scheme_label']} {cands[j]['grade']}"
    return {"best": f"{best['scheme']}|{best['grade']}", "best_label": f"{best['scheme_label']} — {best['grade']}",
            "ranking": [f"{cands[int(k)]['scheme']}|{cands[int(k)]['grade']}" for k in order], "by_criterion": by,
            "weights": w}
