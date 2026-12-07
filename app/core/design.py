"""설계안(기준안·대안) 1개의 실제 열해석과 대안 간 비교.

simulate(): 입력 → 기준설계 생성 → EnergyPlus 연간 해석(정밀) 또는 간편모델 → 설비 변환 → 요금 → 법규 지표 → 설계일 최대부하
compare(): 기준안 대비 대안의 증감 공사비(성능 변화량 × 단가), 에너지비 절감, 10·20·30년 LCC·NPV·회수기간

※ 옵션을 바꿀 때마다 고정 절감률을 곱하는 방식이 아니라 변경된 설계안 전체를 다시 해석한다(조치 간 상호작용 반영).
"""
import copy
import os
import time

import numpy as np

from . import building, climate, costs, db, economics, energy, eplus, ess, grid, regulations, tariff, weather

KEYS = ["wall_u", "roof_u", "floor_u", "win_u", "shgc", "n50", "lpd", "light_ctrl", "epd", "heat_type", "heat_eff", "cool_type",
        "cool_cop", "sfp", "hr_eff", "hr_type", "dcv", "economizer", "dhw_type", "dhw_eff", "pv_kwp", "ess_kwh", "bems", "shading",
        "hvac_system", "heat_sp", "cool_sp", "heat_sb", "cool_sb", "op_start", "op_end", "op_days", "occ_m2_pp", "oa_lps_person",
        "oa_lps_m2", "process_kw", "water_level"]
GEO_KEYS = ["gfa", "floors", "h", "L", "W", "footprint", "wall_area", "win_area", "roof_area", "envelope_area", "volume",
            "orientation", "shape", "wwr", "cond_area", "site_area"]


def _np(o):
    if isinstance(o, np.ndarray):
        return [float(x) for x in o]
    if isinstance(o, (np.floating, np.integer)):
        return float(o)
    if isinstance(o, dict):
        return {k: _np(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_np(v) for v in o]
    return o


def simulate(inp_raw, mode=None, sizing=True, label="", log=None):
    """설계안 1개 해석. mode: 'detailed'(EnergyPlus) / 'quick'. 반환 dict는 JSON 저장 가능."""
    t0 = time.time()
    say = log or (lambda m: None)
    inp = building.complete_inputs(copy.deepcopy(inp_raw))
    mode = mode or inp["project"].get("mode", "detailed")
    epw = weather.resolve_epw(inp["project"])[0]
    wx = weather.load(epw)
    d = building.make_design(inp)
    thq = energy.thermal_quick(d, wx)
    th, ep_log, src = dict(thq), None, "간편모델(월간 열수지 추정)"
    if mode == "detailed" and db.eplus_exe():
        say("EnergyPlus 연간 해석 중…")
        th_e, ep_log = eplus.run(d, wx, epw, "alt", keep=False)
        if th_e is not None:
            for k in ("QH_h", "QC_h", "light_h", "equip_h", "zones"):
                th[k] = th_e[k]
            src = "EnergyPlus " + (db.eplus_version() or "").replace("EnergyPlus, Version ", "")
        else:
            say("EnergyPlus 해석 실패 → 간편모델 결과 사용: " + "; ".join(ep_log["errors"][-2:]))
    hourly = energy.plant(d, wx, th)
    S = energy.summarize(d, hourly, wx, inp)
    elec_h, pv_h, ess_stats = S["elec_h"], S["pv_h"], None
    if d.get("ess_kwh", 0) > 0:
        peak0 = float(np.maximum(elec_h - pv_h, 0).max())
        inp["_base_monthly_kwh"] = [float(v) for v in energy.to_monthly(np.maximum(elec_h - pv_h, 0))]
        rates_h = tariff.effective_rates(d["country"], inp, peak0)[0]
        rte = db.load("measures.json")["continuous"]["ess"]["round_trip"]
        elec_h, pv_h, ess_stats = ess.dispatch(elec_h, pv_h, rates_h, d["ess_kwh"], d.get("ess_kw"), rte)
    persons = d["geo"]["gfa"] / d["occ_m2_pp"]
    wm3 = persons * d["water_l_person_day"] * d["op_days"] / 1000.0 * (1 - d.get("water_reduction", 0))
    B = tariff.bill(d["country"], elec_h, pv_h, S["fuel_kwh"], S["dh_kwh"], inp, wm3)
    an = dict(S["annual"])
    if ess_stats:
        an["misc_e"] = an.get("misc_e", 0.0) + ess_stats["loss_kwh"]         # 충방전 손실은 기타 전력으로 계상
        S["elec_kwh"] += ess_stats["loss_kwh"]
        S["site_kwh"] += ess_stats["loss_kwh"]
    mb = grid.metric_block(d, an, S["pv_kwh"], inp, db.load("factors.json"), thq["peak_heat_kw"] + thq["peak_cool_kw"], wm3)
    kr_thr = db.load("regulations.json")["KR"]["EFF_GRADE"]["thresholds"]
    mb.update(kr_grade=grid.kr_grade(mb["kr_primary"], kr_thr), zeb=grid.zeb_grade(mb["zeb_ratio"]), bems=int(d.get("bems", False)))
    regs = regulations.check(inp, mb, label or "설계안")
    gfa = d["geo"]["gfa"]
    peak = {"quick_heat_kw": thq["peak_heat_kw"], "quick_cool_kw": thq["peak_cool_kw"],
            "annual_heat_kw": float(th["QH_h"].max()), "annual_cool_kw": float(th["QC_h"].max()),
            "elec_peak_kw": B["peak_kw"]}
    ds = climate.design_summary(wx)
    cond = climate.pick(ds, inp["project"].get("design_heat", "99.6%"), inp["project"].get("design_cool", "0.4%"))
    if sizing and mode == "detailed" and db.eplus_exe() and d["use"] != "datacenter":
        say(f"설계일 최대부하 해석 중(난방 {cond['heat_key']} {cond['heat_db']:.1f}°C / 냉방 {cond['cool_key']} {cond['cool_db']:.1f}°C)…")
        sz = eplus.design_day_loads(d, wx, epw, cond)
        if sz["ok"]:
            peak.update(design_heat_kw=sz["peak_heat_kw"], design_cool_kw=sz["peak_cool_kw"], design_cool_sens_kw=sz["peak_cool_sens_kw"],
                        design_source="EnergyPlus 설계일(SizingPeriod:DesignDay)")
        else:
            peak["design_error"] = "; ".join(sz["errors"][:2])
    if "design_heat_kw" not in peak:
        # 간편식: 선택한 설계 외기온도로 정상상태 열손실, 냉방은 TMY 기준 간편 피크를 설계온도차로 보정(추정)
        tmin, tmax = wx.design_temps()
        H = thq["H_tr"] + thq["H_ve"]
        peak.update(design_heat_kw=thq["peak_heat_kw"] + H * (tmin - cond["heat_db"]) / 1000.0,
                    design_cool_kw=thq["peak_cool_kw"] + H * (cond["cool_db"] - tmax) / 1000.0,
                    design_source="간편식(정상상태 열손실, 추정)")
    peak["cond"] = cond
    q = costs.quantities(d, {"peak_heat_kw": peak["design_heat_kw"], "peak_cool_kw": peak["design_cool_kw"], "oa_m3h": thq["oa_m3h"]})
    eu = {energy.EU_LABEL[k]: an[k] for k in energy.ALL_EU if an.get(k, 0) > 1e-6}
    res = {
        "ok": True, "label": label, "source": src, "elapsed_s": round(time.time() - t0, 1),
        "eplus": None if not ep_log else {k: ep_log.get(k) for k in ("ok", "warnings", "severe", "elapsed_s", "errors")},
        "key": {k: d.get(k) for k in KEYS}, "geo": {k: d["geo"].get(k) for k in GEO_KEYS},
        "use": d["use"], "country": d["country"], "currency": db.CURRENCY[d["country"]], "symbol": db.CURRENCY_SYMBOL[d["country"]],
        "annual": {"site_kwh": S["site_kwh"], "elec_kwh": S["elec_kwh"], "fuel_kwh": S["fuel_kwh"], "dh_kwh": S["dh_kwh"],
                   "pv_kwh": S["pv_kwh"], "eui": S["site_kwh"] / gfa, "net_eui": (S["site_kwh"] - S["pv_kwh"]) / gfa},
        "end_use": eu, "monthly": {energy.EU_LABEL[k]: S["monthly"][k] for k in energy.ALL_EU if an.get(k, 0) > 1e-6},
        "monthly_pv": S["monthly"]["pv"],
        "thermal": {"heat_kwh": float(th["QH_h"].sum()), "cool_kwh": float(th["QC_h"].sum()),
                    "heat_kwh_m2": float(th["QH_h"].sum()) / gfa, "cool_kwh_m2": float(th["QC_h"].sum()) / gfa},
        "peak": peak, "bill": {"tariff": B["tariff"], "items": B["items"], "energy_total": B["energy_total"], "water": B["water"]},
        "energy_cost": B["energy_total"], "water_cost": B["water"], "co2_t": mb["co2_t"],
        "metrics": {k: mb[k] for k in ("kr_primary", "kr_grade", "zeb_ratio", "zeb", "beng1", "beng2", "beng3", "renew_pct", "elec_status")},
        "regs": regs, "construction_cost": inp["cost"]["construction_cost"], "quant": q, "ess": ess_stats,
        "pue": S.get("pue"), "pue_dc": S.get("pue_dc"),
        "assumptions": inp["_assumptions"], "weather": wx.summary(),
        "econ": {"discount_rate": inp["econ"]["discount_rate"], "inflation": inp["econ"]["inflation"],
                 "escalation": inp["econ"].get("escalation", "esc2"), "custom_escalation": inp["econ"].get("custom_escalation", 0.03)},
        "project_type": inp["project"]["project_type"],
    }
    return _np(res)


# ------------------------------------------------------------------ 증감 공사비
def capex_delta(base, alt):
    """기준안(base) 대비 대안(alt)의 증감 공사비 내역. 반환: (rows, components) - rows: (항목, 물량, 단위, 단가, 금액)."""
    C = db.load("measures.json")["continuous"]
    c = alt["country"]
    retro = db.load("costs.json")["existing_building_retrofit_mult"] if alt.get("project_type") == "existing" else 1.0
    kb, ka, gb, ga, qa = base["key"], alt["key"], base["geo"], alt["geo"], alt["quant"]
    rows, comps = [], []

    def add(name, qty, unit, price, life_key, maint_key=None, life=None, maint=None):
        amt = qty * price * retro
        if abs(amt) < 1e-6:
            return
        rows.append((name, qty, unit, price, amt))
        comps.append({"name": name, "capex": amt, "life": life or C["life"].get(life_key, 99),
                      "maint_pct": maint if maint is not None else C["maint_pct"].get(maint_key or "", 0.0), "replace_fraction": 1.0})

    dR = lambda ub, ua: 1.0 / max(ua, 0.03) - 1.0 / max(ub, 0.03)
    add("외벽 단열 성능 변경 (U %.3f→%.3f)" % (kb["wall_u"], ka["wall_u"]), ga["wall_area"] * dR(kb["wall_u"], ka["wall_u"]), "m²·(m²K/W)", C["wall_R"][c], "envelope")
    add("지붕 단열 성능 변경 (U %.3f→%.3f)" % (kb["roof_u"], ka["roof_u"]), ga["roof_area"] * dR(kb["roof_u"], ka["roof_u"]), "m²·(m²K/W)", C["roof_R"][c], "envelope")
    add("바닥 단열 성능 변경 (U %.3f→%.3f)" % (kb["floor_u"], ka["floor_u"]), ga["roof_area"] * dR(kb["floor_u"], ka["floor_u"]), "m²·(m²K/W)", C["floor_R"][c], "envelope")
    add("창호 열관류율 변경 (U %.2f→%.2f)" % (kb["win_u"], ka["win_u"]), ga["win_area"] * (kb["win_u"] - ka["win_u"]), "m²·ΔU", C["win_dU"][c], "envelope")
    add("창호 SHGC 변경 (%.2f→%.2f)" % (kb["shgc"], ka["shgc"]), ga["win_area"] * max(kb["shgc"] - ka["shgc"], 0.0), "m²·ΔSHGC", C["win_dSHGC"][c], "envelope")
    add("기밀 성능 변경 (n50 %.1f→%.1f)" % (kb["n50"], ka["n50"]), ga["envelope_area"] * (kb["n50"] - ka["n50"]), "m²·Δn50", C["airtight"][c], "envelope")
    add("창면적 증감 (WWR %.2f→%.2f)" % (gb["wwr"], ga["wwr"]), ga["win_area"] - gb["win_area"], "m²", C["win_vs_wall"][c], "envelope")
    add("외벽 면적 증감 (형태·층수·층고 변경)", (ga["wall_area"] + ga["win_area"]) - (gb["wall_area"] + gb["win_area"]), "m²", C["wall_area"][c], "envelope")
    add("지붕·기초 면적 증감", ga["roof_area"] - gb["roof_area"], "m²", C["roof_area"][c], "envelope")
    if abs(ga["gfa"] - gb["gfa"]) > 1e-6:
        unit = base["construction_cost"] / gb["gfa"]
        rows.append(("연면적 증감 (기준 공사비 단가 적용)", ga["gfa"] - gb["gfa"], "m²", unit, (ga["gfa"] - gb["gfa"]) * unit))
        comps.append({"name": "연면적 증감", "capex": (ga["gfa"] - gb["gfa"]) * unit, "life": 99, "maint_pct": 0.0, "replace_fraction": 1.0})
    if ka["shading"] != kb["shading"]:
        add("외부 차양", (1 if ka["shading"] else -1) * ga["win_area"] * C["shading"]["fraction"], "m²", C["shading"][c], "shading", "shading")
    # 열원
    kwh_, kwc = qa["kw_heat"], qa["kw_cool"]
    hb, ha = kb["heat_type"], ka["heat_type"]
    if ha != hb:
        if ha in ("ashp", "gshp"):
            add("난방 열원 변경 → " + building.HEAT_TYPES[ha], qa["kw_hp"], "kW", C["to_" + ha][c] - (C["to_" + hb][c] if hb in ("ashp", "gshp") else 0), "gshp" if ha == "gshp" else "plant", "to_" + ha)
        elif ha == "electric":
            add("난방 열원 변경 → 전기히터", kwh_, "kW", C["to_electric"][c] - (C["to_" + hb][c] if hb in ("ashp", "gshp") else 0), "plant")
        elif hb in ("ashp", "gshp"):
            add("난방 열원 변경 → " + building.HEAT_TYPES[ha] + " (히트펌프 대비 감액)", qa["kw_hp"], "kW", -C["to_" + hb][c], "plant")
        else:
            rows.append(("난방 열원 변경 → " + building.HEAT_TYPES[ha] + " (단가 DB 없음 - 증감비 0으로 처리, 견적 필요)", kwh_, "kW", 0.0, 0.0))
    else:
        if ha == "gas_boiler":
            add("보일러 효율 변경 (%.2f→%.2f)" % (kb["heat_eff"], ka["heat_eff"]), kwh_ * (ka["heat_eff"] - kb["heat_eff"]) / C["boiler_eff"]["per"], "kW·단계", C["boiler_eff"][c], "plant")
        elif ha in ("ashp", "gshp"):
            add("히트펌프 COP 변경 (%.2f→%.2f)" % (kb["heat_eff"], ka["heat_eff"]), kwh_ * (ka["heat_eff"] / kb["heat_eff"] - 1) / C["hp_cop"]["per"], "kW·단계", C["hp_cop"][c], "plant")
    if ka["cool_type"] == kb["cool_type"] == "chiller":
        add("냉방 COP 변경 (%.2f→%.2f)" % (kb["cool_cop"], ka["cool_cop"]), kwc * (ka["cool_cop"] / kb["cool_cop"] - 1) / C["cool_cop"]["per"], "kW·단계", C["cool_cop"][c], "plant")
    # 환기
    add("열회수 환기 효율 변경 (%.2f→%.2f)" % (kb["hr_eff"], ka["hr_eff"]), qa["oa_lps"] * (ka["hr_eff"] - kb["hr_eff"]) / C["hr"]["per"], "L/s·단계", C["hr"][c], "vent", "hr")
    if bool(ka["dcv"]) != bool(kb["dcv"]):
        add("수요제어환기(DCV)", (1 if ka["dcv"] else -1) * qa["oa_lps"], "L/s", C["dcv"][c], "vent", "dcv")
    if bool(ka["economizer"]) != bool(kb["economizer"]) and alt["use"] not in building.RESI_USES:
        add("외기냉방(이코노마이저)", (1 if ka["economizer"] else -1) * qa["oa_lps"], "L/s", C["economizer"][c], "vent")
    # 조명·급탕·전기
    if kb["lpd"] > 0:
        add("조명밀도 변경 (%.1f→%.1f W/m²)" % (kb["lpd"], ka["lpd"]), ga["gfa"] * (1 - ka["lpd"] / kb["lpd"]) / C["lpd"]["per"], "m²·단계", C["lpd"][c], "light")
    add("조명 제어 변경 (사용률 %.2f→%.2f)" % (kb["light_ctrl"], ka["light_ctrl"]), ga["gfa"] * (kb["light_ctrl"] - ka["light_ctrl"]) / C["light_ctrl"]["per"], "m²·단계", C["light_ctrl"][c], "light", "light_ctrl")
    if ka["dhw_type"] != kb["dhw_type"]:
        if ka["dhw_type"] == "hp":
            add("히트펌프 급탕", qa["kw_dhw"], "kW", C["dhw_hp"][c], "dhw", "dhw_hp")
        elif kb["dhw_type"] == "hp":
            add("급탕 방식 변경 (히트펌프 대비 감액)", qa["kw_dhw"], "kW", -C["dhw_hp"][c], "dhw")
    add("태양광 발전 용량 변경 (%.1f→%.1f kWp)" % (kb["pv_kwp"], ka["pv_kwp"]), ka["pv_kwp"] - kb["pv_kwp"], "kWp", C["pv"][c], "", life=C["pv"]["life"], maint=C["pv"]["maint_pct"])
    add("에너지저장장치 ESS (%.0f→%.0f kWh)" % (kb["ess_kwh"] or 0, ka["ess_kwh"] or 0), (ka["ess_kwh"] or 0) - (kb["ess_kwh"] or 0), "kWh", C["ess"][c], "", life=C["ess"]["life"], maint=C["ess"]["maint_pct"])
    wa, wb = int(ka.get("water_level") or 0), int(kb.get("water_level") or 0)
    if wa != wb:
        WL = db.load("measures.json")["axes"]["W"]["levels"]
        price = (WL[wa].get("cost", {}).get(c, {}).get("gfa_m2", 0) if wa else 0) - (WL[wb].get("cost", {}).get(c, {}).get("gfa_m2", 0) if wb else 0)
        add("절수 설비 변경 → " + WL[wa]["name"], ga["gfa"], "m²", price, "light", life=15, maint=WL[wa].get("maint_pct", 0.0))
    if bool(ka["bems"]) != bool(kb["bems"]):
        bc = C["bems"][c]
        amt = ga["gfa"] * bc["gfa_m2"] + bc["fixed"] * min(1.0, ga["gfa"] / 3000.0)
        sgn = 1 if ka["bems"] else -1
        rows.append(("BEMS(주택은 HEMS) + 계량", ga["gfa"], "m²", sgn * amt / ga["gfa"], sgn * amt * retro))
        comps.append({"name": "BEMS", "capex": sgn * amt * retro, "life": C["life"]["bems"], "maint_pct": C["maint_pct"]["bems"], "replace_fraction": 0.6})
    return rows, comps


def econ_of(res, scenario=None):
    e = res["econ"]
    sc = scenario or e["escalation"]
    rate = {"freeze": 0.0, "esc2": 0.02, "esc5": 0.05, "custom": e.get("custom_escalation", 0.03)}[sc]
    return {"discount_rate": e["discount_rate"], "inflation": e["inflation"], "escalation_rate": rate, "scenario": sc}


def compare(base, alt, years=(10, 20, 30)):
    """기준안 대비 대안의 경제성. 반환: {'rows','capex_inc','saving','ind':{n: {...}}}"""
    rows, comps = capex_delta(base, alt)
    capex_inc = sum(r[4] for r in rows)
    maint = sum(cp["capex"] * cp["maint_pct"] for cp in comps)
    opt = {"capex_inc": capex_inc, "energy_cost": alt["energy_cost"], "water_cost": alt["water_cost"], "maint_inc": maint, "components": comps}
    b = {"energy_cost": base["energy_cost"], "water_cost": base["water_cost"]}
    econ = econ_of(base)
    out = {"rows": rows, "capex_inc": capex_inc, "maint_inc": maint, "energy_saving": base["energy_cost"] - alt["energy_cost"],
           "energy_saving_kwh": base["annual"]["site_kwh"] - alt["annual"]["site_kwh"],
           "co2_saving_t": base["co2_t"] - alt["co2_t"], "ind": {}}
    for n in years:
        ind = economics.indicators(opt, b, econ, n, base["construction_cost"])
        out["ind"][n] = {k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in ind.items() if k != "cashflow"}
        out["ind"][n]["simple_payback"] = None if not np.isfinite(ind["simple_payback"]) else ind["simple_payback"]
        out["ind"][n]["disc_payback"] = None if not np.isfinite(ind["disc_payback"]) else ind["disc_payback"]
    return _np(out)


def lcc_alone(res, years=(10, 20, 30)):
    """설계안 단독의 LCC(공사비 + 에너지·물 비용 현재가치)."""
    econ = econ_of(res)
    out = {}
    for n in years:
        afe = economics.annuity_factor(econ["discount_rate"], econ["escalation_rate"], n)
        afi = economics.annuity_factor(econ["discount_rate"], econ["inflation"], n)
        out[n] = res["construction_cost"] + res["energy_cost"] * afe + res["water_cost"] * afi
    return out
