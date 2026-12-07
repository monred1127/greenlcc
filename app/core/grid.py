"""설계개선 조합 전수 평가(간편모델 기반 스크리닝).

각 조합은 '하나의 설계안'으로 동시에 계산되므로(열부하→설비→요금 순차 계산) 조치 간 상호작용이
반영되고 개별 절감액을 단순 합산하는 이중계산이 발생하지 않는다.
"""
import itertools

import numpy as np

from . import building, costs, db, energy, tariff, weather
from .energy import ELEC_EU, FUEL_EU


def metric_block(d, an, pv_kwh, inp, factors, peak_th, water_m3):
    """설계안 1개의 인증·법규 관련 지표 (스칼라)."""
    c = d["country"]
    g = d["geo"]
    co2f = factors["co2"][c]
    pf = factors["primary"][c]
    elec = sum(an[k] for k in ELEC_EU)
    fuel = sum(an[k] for k in FUEL_EU)
    dh = an["heat_dh"] + an["dhw_dh"] + an["cool_dc"]
    net_e = max(elec - pv_kwh, 0.0)
    co2 = net_e * co2f["electricity"] + fuel * co2f["gas"] + dh * co2f["district_heat"]
    # KR 1차에너지 (난방·냉방·급탕·조명·환기 5대 용도, 기기 제외)
    kr_e = an["heat_e"] + an["cool_e"] + an["fan_e"] + an["pump_e"] + an["light_e"] + an["dhw_e"]
    if d["use"] == "datacenter":
        kr_e += an["dccool_e"] + an["dcfan_e"]
    kr_prim_cons = kr_e * pf["electricity"] + fuel * pf["gas"] + dh * pf["district_heat"]
    gshp_amb = an["QH"] * (1 - 1 / d["heat_eff"]) if d["heat_type"] == "gshp" else 0.0
    kr_prod = pv_kwh * pf["electricity"] + gshp_amb * pf["gas"]
    cond = g["cond_area"]
    kr_prim = (kr_prim_cons - pv_kwh * pf["electricity"]) / cond if c == "KR" else 0.0
    zeb_ratio = kr_prod / max(kr_prim_cons, 1) * 100
    # NL BENG (NTA 8800 근사): 건물관련 에너지(조명 포함, 기기 제외)
    nl_pf = factors["primary"]["NL"]
    bldg_e = kr_e
    beng1 = (an["QH"] + an["QC"]) / g["gfa"]
    beng2 = ((bldg_e - pv_kwh) * nl_pf["electricity"] + fuel * nl_pf["gas"] + dh * nl_pf["district_heat"]) / g["gfa"]
    amb = 0.0
    if d["heat_type"] in ("ashp", "gshp"):
        amb = an["QH"] * (1 - 1 / d["heat_eff"])
    re = pv_kwh + amb
    fossil = max(bldg_e * nl_pf["electricity"] + fuel + dh - pv_kwh * nl_pf["electricity"], 0.0)
    beng3 = re / max(re + fossil, 1) * 100
    # 연소설비 없음 판정 (LEED v5 EAc1: 열원 COP ≥ 1.8 → 히트펌프만 인정, 전기히터 제외)
    heat_elec = d["heat_type"] in ("ashp", "gshp") or (d["heat_type"] == "electric" and d["use"] == "datacenter")
    dhw_elec = d["dhw_type"] == "hp" or (d["dhw_type"] == "electric" and d["dhw_l_m2_day"] * g["gfa"] * 4.186 * 45 / 3600 / 6 < 10)
    elec_code = 2 * int(heat_elec) + int(dhw_elec)          # 3=전부 무연소, 2=난방만, 1=급탕만, 0=없음
    # LEED v5 미래 1차에너지(전력 2.0, 연료 1.05) - 재생에너지 제외/포함
    src_excl = elec * 2.0 + fuel * 1.05 + dh * 1.2
    src_incl = max(elec - pv_kwh, 0.0) * 2.0 + fuel * 1.05 + dh * 1.2
    q50 = d["n50"] * g["volume"] / g["envelope_area"] / 3.6     # L/s·m² (외피면적당, 50Pa)
    erv_ok = (d.get("hr_type") == "Enthalpy" and d["hr_eff"] >= 0.70) or (d.get("hr_type") == "Sensible" and d["hr_eff"] >= 0.75)
    return {"elec_kwh": elec, "fuel_kwh": fuel, "dh_kwh": dh, "pv_kwh": pv_kwh, "site_kwh": elec + fuel + dh,
            "co2_t": co2 / 1000.0, "kr_primary": kr_prim, "zeb_ratio": zeb_ratio, "beng1": beng1, "beng2": beng2,
            "beng3": beng3, "elec_status": elec_code, "peak_th": peak_th, "water_m3": water_m3,
            "renew_pct": pv_kwh / max(elec + fuel + dh, 1) * 100, "src_excl": src_excl, "src_incl": src_incl,
            "q50": q50, "erv_ok": int(erv_ok),
            "pv_w_m2_a3": d.get("pv_kwp", 0.0) * 1000 / (g["footprint"] * min(3, g["floors"]))}


def kr_grade(prim, thresholds):
    for name, lim in thresholds:
        if prim < lim:
            return name
    return "7"


def zeb_grade(ratio):
    for gname, lim in (("1", 100), ("2", 80), ("3", 60), ("4", 40), ("5", 20)):
        if ratio >= lim:
            return gname
    return None


class Grid:
    """모든 설계개선 조합의 에너지·비용 지표."""

    def _blend(self, th, q0):
        """EnergyPlus 기준안 해석(th_ref)이 있으면 조합별 부하를 '기준안 EnergyPlus 시간별·존별 부하 × (간편모델 조합/기준 월별 비)'로 구성.
        기준안에서는 EnergyPlus 결과와 정확히 일치하고(존별 VAV 재열 포함), 조합의 변화분만 간편모델이 담당한다."""
        ref = self.th_ref
        if ref is None:
            return th
        from .weather import MONTH_OF_HOUR
        out = dict(th)
        zones = ref.get("zones") or []
        znew = [{"QH": z["QH"].copy(), "QC": z["QC"].copy()} for z in zones]
        for key, mk in (("QH", "QH_m"), ("QC", "QC_m")):
            ref_h = ref[key + "_h"]
            new_h = ref_h.copy()
            tot0 = float(q0[mk].sum())
            k_ann = float(ref_h.sum()) / tot0 if tot0 > 1e-6 else 1.0
            for m in range(12):
                idx = MONTH_OF_HOUR == m
                b, c = float(q0[mk][m]), float(th[mk][m])
                ref_m = float(ref_h[idx].sum())
                if b > 0.02 * tot0 / 12 and ref_m > 1e-6:
                    r = c / b
                    new_h[idx] = ref_h[idx] * r
                    for z, zn in zip(zones, znew):
                        zn[key][idx] = z[key][idx] * r
                else:       # 기준안에 부하가 거의 없던 달: 간편모델 증감분(연간 보정비 적용)을 더함
                    add = np.clip((th[key + "_h"][idx] - q0[key + "_h"][idx]) * k_ann, -ref_h[idx], None)
                    new_h[idx] = ref_h[idx] + add
                    if zones:
                        for zn in znew:
                            zn[key][idx] = np.clip(zn[key][idx] + add / len(zones), 0, None)
            out[key + "_h"] = new_h
        out["zones"] = znew or None
        return out

    def __init__(self, inp, base, wx, calib=None, progress=None, th_ref=None):
        self.inp, self.base, self.wx = inp, base, wx
        self.country = base["country"]
        self.axes = building.axes_for(base["use"])
        self.axis_names = list(self.axes.keys())
        self.factors = db.load("factors.json")
        self.th_ref = th_ref
        q0 = energy.thermal_quick(base, wx, None) if th_ref is not None else None
        if th_ref is not None:
            calib = None          # 보정은 _blend가 담당(이중 보정 방지)
        th0 = self._blend(energy.thermal_quick(base, wx, calib), q0)
        self.th_base = th0
        self.q = costs.quantities(base, th0)
        retro = db.load("costs.json")["existing_building_retrofit_mult"] if inp["project"]["project_type"] == "existing" else 1.0
        ovr = inp["cost"].get("unit_overrides") or {}
        # 레벨별 비용
        self.level_rows, self.level_capex, self.level_meta = {}, {}, {}
        for ax in self.axis_names:
            for lv in range(len(self.axes[ax]["levels"])):
                rows = costs.level_cost(ax, lv, self.axes[ax], self.country, self.q, base, retro, ovr)
                self.level_rows[(ax, lv)] = rows
                self.level_capex[(ax, lv)] = sum(r[4] for r in rows)
                self.level_meta[(ax, lv)] = costs.level_meta(ax, lv, self.axes[ax], self.country)
        thermal_axes = [a for a in ("E", "S", "V", "L") if a in self.axes]
        h0 = energy.plant(base, wx, th0)
        S0 = energy.summarize(base, h0, wx, inp)
        peak0 = float(np.maximum(S0["elec_h"] - S0["pv_h"], 0).max())
        inp["_base_monthly_kwh"] = [float(v) for v in energy.to_monthly(np.maximum(S0["elec_h"] - S0["pv_h"], 0))]   # 누진제 선형화용
        rates_h, demand_coef, self.tariff_key, dmode = tariff.effective_rates(self.country, inp, peak0)
        _t = tariff.tariff_data(self.country)["electricity"][self.tariff_key]
        resi_t = _t if (_t.get("type") == "kr_residential" and not inp.get("prices", {}).get("custom_elec_kwh")) else None
        fuel_r = tariff.fuel_rate(self.country, inp)
        dh_r = tariff.dh_rate(self.country)
        water_r = tariff.water_rate(self.country)
        export_r = tariff.tariff_data(self.country).get("pv_export_per_kwh", 0.0)
        pv_unit = energy.pv_yield_h(wx)
        pm = db.load("measures.json")["axes"]["P"]
        kr_thr = db.load("regulations.json")["KR"]["EFF_GRADE"]["thresholds"]
        persons = base["geo"]["gfa"] / base["occ_m2_pp"]
        water_base = persons * base["water_l_person_day"] * base["op_days"] / 1000.0
        rows = []
        combos_t = list(itertools.product(*[range(len(self.axes[a]["levels"])) for a in thermal_axes]))
        other_axes = [a for a in self.axis_names if a not in thermal_axes]
        n_tot = len(combos_t)
        for ti, ct in enumerate(combos_t):
            lv_t = dict(zip(thermal_axes, ct))
            dt = building.apply_levels(base, lv_t, self.axes)
            th = self._blend(energy.thermal_quick(dt, wx, calib), q0)
            peak_th = th["peak_heat_kw"] + th["peak_cool_kw"]
            h_levels = range(len(self.axes["H"]["levels"]))
            dc_levels = [(0, 0)]
            if "C" in self.axes:
                dc_levels = list(itertools.product(range(len(self.axes["C"]["levels"])), range(len(self.axes["U"]["levels"]))))
            for hl in h_levels:
                for (cl, ul) in dc_levels:
                    lv_h = dict(lv_t, H=hl)
                    if "C" in self.axes:
                        lv_h.update(C=cl, U=ul)
                    dh_ = building.apply_levels(base, lv_h, self.axes)
                    hourly = energy.plant(dh_, wx, th)
                    hv_e = hourly["heat_e"] + hourly["cool_e"] + hourly["fan_e"] + hourly["pump_e"]
                    li_e = hourly["light_e"]
                    rest_e = (hourly["equip_e"] + hourly["it_e"] + hourly["ups_e"] + hourly["dccool_e"] + hourly["dcfan_e"]
                              + hourly["process_e"] + hourly["misc_e"])
                    an0 = {k: float(np.sum(v)) for k, v in hourly.items()}
                    dhw_th = (an0["dhw_g"] * dh_["dhw_eff"] if dh_["dhw_type"] == "gas" else
                              an0["dhw_e"] * dh_["dhw_eff"] if dh_["dhw_type"] in ("electric", "hp") else an0["dhw_dh"] * 0.95)
                    dhw_shape = (hourly["dhw_g"] + hourly["dhw_e"] + hourly["dhw_dh"])
                    dhw_shape = dhw_shape / max(dhw_shape.sum(), 1e-9)
                    for lv_rest in itertools.product(*[range(len(self.axes[a]["levels"])) for a in other_axes
                                                       if a not in ("H", "C", "U")]):
                        lv = dict(lv_h)
                        lv.update(dict(zip([a for a in other_axes if a not in ("H", "C", "U")], lv_rest)))
                        b = lv.get("B", 0)
                        b_new = b and not base.get("bems")          # 기준설계에 이미 BEMS가 있으면 중복 절감 없음
                        hv_s = 1 - (self.axes["B"]["levels"][1]["hvac_save"] if b_new else 0)
                        li_s = 1 - (self.axes["B"]["levels"][1]["light_save"] if b_new else 0)
                        b = int(bool(b or base.get("bems")))
                        wl = self.axes["W"]["levels"][lv.get("W", 0)]
                        dred = wl.get("dhw_reduction", 0.0)
                        dl = lv.get("D", 0)
                        dhw_th_l = dhw_th * (1 - dred)
                        if dl:
                            dhw_e_l, dhw_g_l, dhw_dh_l = dhw_th_l / self.axes["D"]["levels"][1]["dhw_cop"], 0.0, 0.0
                        else:
                            dt_ = dh_["dhw_type"]
                            dhw_e_l = dhw_th_l / dh_["dhw_eff"] if dt_ in ("electric", "hp") else 0.0
                            dhw_g_l = dhw_th_l / dh_["dhw_eff"] if dt_ == "gas" else 0.0
                            dhw_dh_l = dhw_th_l / 0.95 if dt_ == "district" else 0.0
                        pl = lv.get("P", 0)
                        kwp = base["pv_kwp"] + (base["geo"]["roof_area"] * self.axes["P"]["levels"][pl]["roof_ratio"] * pm["kwp_per_m2"] if pl else 0.0)
                        pv_h = kwp * pv_unit
                        el_h = hv_e * hv_s + li_e * li_s + rest_e + dhw_e_l * dhw_shape
                        sc = np.minimum(pv_h, el_h)
                        net_h = el_h - sc
                        if resi_t is not None:      # 주택용 누진제: 세대별 월 순사용량으로 정확히 계산(상계거래)
                            ecost = tariff.kr_resi_total(resi_t, np.add.reduceat(el_h - pv_h, tariff.MONTH_STARTS), inp)
                        else:
                            ecost = float(net_h @ rates_h) + tariff.demand_cost(net_h, demand_coef, dmode)
                            ecost -= float((pv_h - sc).sum()) * export_r
                        heat_g = an0["heat_g"] * hv_s
                        heat_dh = an0["heat_dh"] * hv_s
                        ecost += (heat_g + dhw_g_l) * fuel_r + (heat_dh + dhw_dh_l + an0["cool_dc"] * hv_s) * dh_r
                        an = dict(an0)
                        for k in ("heat_e", "cool_e", "fan_e", "pump_e", "heat_g", "heat_dh", "cool_dc"):
                            an[k] = an0[k] * hv_s
                        an["light_e"] = an0["light_e"] * li_s
                        an["dhw_e"], an["dhw_g"], an["dhw_dh"] = dhw_e_l, dhw_g_l, dhw_dh_l
                        dd = dict(dh_)
                        if dl:
                            dd["dhw_type"] = "hp"
                        dd["pv_kwp"] = kwp
                        wm3 = water_base * (1 - wl["reduction"])
                        mb = metric_block(dd, an, float(pv_h.sum()), inp, self.factors, peak_th, wm3)
                        capex = sum(self.level_capex[(a, lv[a])] for a in lv)
                        maint = sum(self.level_capex[(a, lv[a])] * self.level_meta[(a, lv[a])]["maint_pct"] for a in lv)
                        mb.update({"levels": lv, "energy_cost": ecost, "water_cost": wm3 * water_r, "capex": capex,
                                   "maint": maint, "peak_kw": float(net_h.max()), "kwp": kwp,
                                   "heat_type": dd["heat_type"], "lpd_level": lv.get("L", 0), "bems": b,
                                   "shading": lv.get("S", 0), "water_red": wl["reduction"] * 100,
                                   "rainwater": int(bool(wl.get("rainwater"))),
                                   "kr_grade": kr_grade(mb["kr_primary"], kr_thr), "zeb": zeb_grade(mb["zeb_ratio"])})
                        rows.append(mb)
            if progress:
                progress(ti + 1, n_tot)
        # 고정비(기본료·세금감면 등 조합과 무관한 항목)를 정밀 요금계산과 일치시키는 상수 보정
        B0 =tariff.bill(self.country, S0["elec_h"], S0["pv_h"], S0["fuel_kwh"], S0["dh_kwh"], inp, water_base)
        bi0 = next(k for k, r in enumerate(rows) if not any(r["levels"].values()))
        self.cost_offset = B0["energy_total"] - rows[bi0]["energy_cost"]
        for r in rows:
            r["energy_cost"] += self.cost_offset
        self.rows = rows
        self.n = len(rows)
        keys = [k for k in rows[0] if k not in ("levels", "heat_type", "kr_grade", "zeb")]
        self.M = {k: np.array([r[k] for r in rows], dtype=float) for k in keys}
        self.M["heat_type"] = np.array([r["heat_type"] for r in rows])
        self.M["kr_grade"] = np.array([r["kr_grade"] for r in rows])
        self.M["zeb"] = np.array([r["zeb"] or "" for r in rows])
        self.L = {a: np.array([r["levels"].get(a, 0) for r in rows]) for a in self.axis_names}
        # 기준안(모든 레벨 0) 인덱스
        z = np.ones(self.n, bool)
        for a in self.axis_names:
            z &= self.L[a] == 0
        self.base_idx = int(np.argmax(z))
        bi = self.base_idx
        M = self.M
        cost_pct = (1 - M["energy_cost"] / M["energy_cost"][bi]) * 100
        co2_pct = (1 - M["co2_t"] / max(M["co2_t"][bi], 1e-9)) * 100
        M["energy_pct"] = 0.5 * (cost_pct + co2_pct)
        M["cost_pct"], M["co2_pct"] = cost_pct, co2_pct
        M["peak_red_pct"] = (1 - M["peak_th"] / M["peak_th"][bi]) * 100
        M["site_red_pct"] = (1 - M["site_kwh"] / M["site_kwh"][bi]) * 100
        M["src_excl_pct"] = (1 - M["src_excl"] / M["src_excl"][bi]) * 100
        M["src_incl_pct"] = (1 - M["src_incl"] / M["src_excl"][bi]) * 100
        self.q["site_mwh"] = float(M["site_kwh"][bi]) / 1000.0
        self.appg = appendix_g_reference(inp, base, wx, calib)

    def components(self, idx):
        lv = self.rows[idx]["levels"]
        out = []
        for a, l in lv.items():
            if l:
                meta = self.level_meta[(a, l)]
                out.append(dict(meta, axis=a, level=l, name=self.axes[a]["levels"][l]["name"],
                                capex=self.level_capex[(a, l)], rows=self.level_rows[(a, l)]))
        return out

    def find(self, levels):
        mask = np.ones(self.n, bool)
        for a in self.axis_names:
            mask &= self.L[a] == levels.get(a, 0)
        return int(np.argmax(mask))


def appendix_g_reference(inp, base, wx, calib=None):
    """ASHRAE 90.1 Appendix G 기준건물 미래 1차에너지(BBP)와 비규제분(BBUE) - LEED v5 EAc3/EAp2 PI 목표 산정용."""
    use_city = inp["project"]["country"] == "US" and weather.resolve_epw(inp["project"])[1]
    cz = (inp["project"].get("climate_zone") if use_city else None) or wx.ashrae_cz()
    dg = building.appendix_g_design(base, cz)
    thg = energy.thermal_quick(dg, wx, calib)
    hg = energy.plant(dg, wx, thg)
    an = {k: float(np.sum(v)) for k, v in hg.items()}
    elec = sum(an[k] for k in ELEC_EU)
    fuel = sum(an[k] for k in FUEL_EU)
    dh = an["heat_dh"] + an["dhw_dh"] + an["cool_dc"]
    bbp = elec * 2.0 + fuel * 1.05 + dh * 1.2
    bbue = (an["equip_e"] + an["process_e"] + an["it_e"] + an["ups_e"] + an["misc_e"]) * 2.0
    return {"BBP": bbp, "BBUE": bbue, "cz": cz, "site_kwh": elec + fuel + dh}
