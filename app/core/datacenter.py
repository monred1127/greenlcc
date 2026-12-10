"""AI 데이터센터 사전검토 — 전력·냉각·물·탄소·비용·전원조달·폐열·입지 점검 (스크리닝용, Streamlit 의존 없음).

산식
  외기냉방 비율 f = Σ_월 (월시간 × Φ((T_기준 - T_월평균)/σ)) / 8760   (Φ = 정규분포 누적)
  냉각전력/IT   = f × cool_econ + (1-f) × cool_design
  PUE           = 1 + 냉각전력/IT + 기타손실/IT
  ITUE          = 1 / (1 - 서버팬비중)        (IT전력 중 팬이 차지하는 몫을 빼야 순수 연산전력)
  TUE           = PUE × ITUE
  IT 에너지     = IT부하(MW) × 가동률 × 8760,  설비 에너지 = IT 에너지 × PUE
  전력지연비용  = max(0, 전원확보개월 - 목표개월) × 월 손실마진
  폐열          = IT 에너지 × 회수율 × 이용률 (MWh_th),  세대수 = MWh_th / (MWh_th/세대·년)
값은 data/datacenter_defaults.json 의 편집 가능한 예시이며 투자·설계·인허가 자문이 아니다.
"""
import math

from . import db

HOURS = 8760.0
MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def defaults():
    return db.load("datacenter_defaults.json")


def grid_factor():
    """kgCO2e/kWh (= tCO2e/MWh). factors.json KR 전력계수, 실패 시 JSON 대체값."""
    try:
        return float(db.load("factors.json")["co2"]["KR"]["electricity"])
    except Exception:
        return float(defaults()["general"]["grid_factor_fallback"])


def default_inputs():
    d = defaults()
    g = d["general"]
    return {
        "it_mw": 20.0, "rack_kw": d["rack"]["default_kw"], "util": 0.7, "region": "수도권",
        "tariff": g["tariff_won_kwh"], "grid_factor": grid_factor(),
        "convert": False, "height_m": d["building"]["default_height_m"], "load_kn_m2": d["building"]["default_load_kn_m2"],
        "cooling_id": None, "power_id": "grid", "ppa_share": 0.5,
        "target_months": d["delay"]["target_months"], "monthly_margin_eok": d["delay"]["monthly_margin_eok"],
        "heat_util": d["waste_heat"]["utilization"], "mwh_th_per_hh": d["waste_heat"]["mwh_th_per_household_year"],
        "replace_district_heat": True, "has_heat_customer": True,
        "gfa_m2": 20000.0, "grid_spare_mw": 30.0,
        "other_loss": g["other_loss_per_it"], "sigma_c": d["climate"]["sigma_c"],
    }


# ------------------------------------------------------------------ 1. 외기냉방
def _phi(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def hours_below(region, threshold_c, d=None, sigma=None):
    """월평균 외기온 + 정규분포 가정으로 외기온이 threshold_c 이하인 연간 시간 추정."""
    d = d or defaults()
    cl = d["climate"]
    sigma = cl["sigma_c"] if sigma is None else sigma
    means = cl["monthly_mean_c"][region]
    h = 0.0
    for m, days in zip(means, MONTH_DAYS):
        h += days * 24 * _phi((threshold_c - m) / sigma)
    return h


def econ_fraction(region, threshold_c, d=None, sigma=None):
    if threshold_c is None:
        return 0.0
    return min(1.0, hours_below(region, threshold_c, d, sigma) / HOURS)


# ------------------------------------------------------------------ 2. 냉각방식 비교
def crf(rate, years):
    if rate <= 0:
        return 1.0 / years
    return rate * (1 + rate) ** years / ((1 + rate) ** years - 1)


def suitable(opt, rack_kw):
    return rack_kw <= opt["max_rack_kw"]


def eval_cooling(opt, p, d=None):
    d = d or defaults()
    g = d["general"]
    f = econ_fraction(p["region"], opt.get("econ_threshold_c"), d, p.get("sigma_c"))
    cool = f * opt["cool_econ"] + (1 - f) * opt["cool_design"]
    pue = 1.0 + cool + p["other_loss"]
    itue = 1.0 / (1.0 - opt["fan_share"])
    tue = pue * itue
    it_mwh = p["it_mw"] * p["util"] * HOURS
    mwh = it_mwh * pue
    cost = mwh * 1000.0 * p["tariff"] / 1e8                    # 억원/년
    carbon = mwh * p["grid_factor"]                             # tCO2e/년 (kg/kWh = t/MWh)
    water = it_mwh * opt["wue_l_kwh"]                           # m3/년 (L/kWh = m3/MWh)
    capex = p["it_mw"] * opt["capex_eok_per_mw"]                # 억원
    cap_ann = capex * crf(g["discount_rate"], g["asset_life_years"])
    return {"id": opt["id"], "name": opt["name"], "econ_fraction": f, "cooling_per_it": cool, "pue": pue, "itue": itue, "tue": tue,
            "it_mwh": it_mwh, "mwh": mwh, "cost_eok": cost, "carbon_t": carbon, "water_m3": water,
            "wue": water / it_mwh if it_mwh else 0.0, "capex_eok": capex, "capex_ann_eok": cap_ann,
            "total_ann_eok": cost + cap_ann, "suitable": suitable(opt, p["rack_kw"]),
            "in_range": suitable(opt, p["rack_kw"]) and p["rack_kw"] >= opt.get("min_rack_kw", 0.0),
            "max_rack_kw": opt["max_rack_kw"], "min_rack_kw": opt.get("min_rack_kw", 0.0)}


def compare_cooling(p, opts=None, d=None):
    d = d or defaults()
    opts = opts if opts is not None else d["cooling_options"]
    return [eval_cooling(o, p, d) for o in opts]


def recommend_cooling(rows):
    """랙 밀도가 권장 범위(min~max)에 드는 방식 중 연 총비용(전기료+설비 연환산)이 가장 낮은 것. 없으면 None."""
    ok = [r for r in rows if r["suitable"] and r["in_range"]]
    return min(ok, key=lambda r: r["total_ann_eok"]) if ok else None


# ------------------------------------------------------------------ 3. 전원 조달
def lead_months(po, region):
    ly = po["lead_years"]
    return (ly[region] if isinstance(ly, dict) else ly) * 12.0


def delay_cost(lead_m, target_m, monthly_margin_eok):
    delay = max(0.0, lead_m - target_m)
    return delay, delay * monthly_margin_eok


def eval_power(p, mwh, opts=None, d=None):
    d = d or defaults()
    opts = opts if opts is not None else d["power_options"]
    rows = []
    for po in opts:
        kind = po["carbon_kind"]
        if kind == "grid":
            cf, share = p["grid_factor"], 0.0
        elif kind == "grid_ppa":
            sh = p.get("ppa_share", po.get("renewable_share", 0.5))
            cf, share = p["grid_factor"] * (1 - sh), sh
        else:
            cf, share = po["carbon_kg_kwh"], po.get("self_share") or 0.0
        lm = lead_months(po, p["region"])
        dm, dc = delay_cost(lm, p["target_months"], p["monthly_margin_eok"])
        cost = mwh * 1000.0 * po["cost_won_kwh"] / 1e8
        rows.append({"id": po["id"], "name": po["name"], "cost_won_kwh": po["cost_won_kwh"], "carbon_kg_kwh": cf,
                     "clean_share": share, "lead_months": lm, "delay_months": dm, "delay_cost_eok": dc,
                     "energy_cost_eok": cost, "carbon_t": mwh * cf})
    return rows


# ------------------------------------------------------------------ 4. 폐열
def waste_heat(p, row, opt, d=None):
    d = d or defaults()
    mwh_th = row["it_mwh"] * opt["heat_share"] * p["heat_util"]
    hh = mwh_th / p["mwh_th_per_hh"] if p["mwh_th_per_hh"] > 0 else 0.0
    dh = d["general"]["district_heat_factor"]
    offset = mwh_th * dh if p.get("replace_district_heat", True) else 0.0   # kg/kWh = t/MWh
    return {"mwh_th": mwh_th, "households": hh, "offset_t": offset, "heat_ratio": mwh_th / row["it_mwh"] if row["it_mwh"] else 0.0}


# ------------------------------------------------------------------ 5. 기존 건물 전환
def building_check(p, opt, d=None):
    d = d or defaults()
    b, rk = d["building"], d["rack"]
    req = opt["load_kn_m2"]
    if p["rack_kw"] >= rk["high_density_kw"]:
        req = max(req, rk["high_density_load_kn_m2"])
    h_ok = p["height_m"] >= b["min_height_m"]
    l_ok = p["load_kn_m2"] >= req
    return {"height_status": "pass" if h_ok else "warn", "height_note": f"층고 {p['height_m']:.2f}m / 기준 {b['min_height_m']:.1f}m 이상",
            "load_status": "pass" if l_ok else "warn", "load_required": req,
            "load_note": f"허용하중 {p['load_kn_m2']:.1f}kN/㎡ / 요구 {req:.1f}kN/㎡",
            "overall": "pass" if (h_ok and l_ok) else "warn"}


# ------------------------------------------------------------------ 6. 전력계통영향평가 사전점검표
def _band(v, table, ascending_threshold=True):
    """ascending_threshold=True: v <= 상한이면 점수. False: v >= 하한이면 점수."""
    for lim, sc in table:
        if (v <= lim) if ascending_threshold else (v >= lim):
            return sc
    return table[-1][1]


def checklist(p, row, power_row, heat, d=None):
    d = d or defaults()
    c = d["checklist"]
    w = c["weights"]
    fac_mw = p["it_mw"] * row["pue"]
    dens = fac_mw * 1e6 / p["gfa_m2"] if p["gfa_m2"] > 0 else 1e9              # W/㎡ (설계 최대, 가동률 미반영)
    s_dens = _band(dens, c["density_w_m2"], True)
    ratio = p["grid_spare_mw"] / fac_mw if fac_mw > 0 else 0.0
    s_grid = _band(ratio, c["grid_margin_ratio"], False)
    s_reg = c["region_score"][p["region"]]
    s_ren = min(100.0, power_row["clean_share"] / c["renewable_full_share"] * 100.0)
    s_heat = min(100.0, heat["heat_ratio"] / c["heat_full_ratio"] * 100.0)
    if not p.get("has_heat_customer", True):
        s_heat *= 0.0
    items = [
        ("전력이용밀도", s_dens, w["density"], f"설비 {fac_mw:,.1f}MW ÷ 연면적 {p['gfa_m2']:,.0f}㎡ = {dens:,.0f}W/㎡"),
        ("계통 접속 여유", s_grid, w["grid_margin"], f"인근 여유 {p['grid_spare_mw']:,.1f}MW / 소요 {fac_mw:,.1f}MW = {ratio:.2f}배"),
        ("지역", s_reg, w["region"], f"{p['region']} (계통 혼잡 가정 점수)"),
        ("재생/자가발전 비중", s_ren, w["renewable"], f"선택 전원 비중 {power_row['clean_share']*100:.0f}% (만점 {c['renewable_full_share']*100:.0f}%)"),
        ("폐열활용", s_heat, w["heat"], f"회수열 / IT에너지 = {heat['heat_ratio']*100:.0f}%" + ("" if p.get("has_heat_customer", True) else " (열수요처 없음 → 0점)")),
    ]
    wsum = sum(i[2] for i in items)
    total = sum(i[1] * i[2] for i in items) / wsum
    pass_line = c["pass_score"][p["region"]]
    return {"items": [{"항목": n, "점수": s, "배점비중": wt, "비고": note} for n, s, wt, note in items],
            "total": total, "pass_line": pass_line, "passed": total >= pass_line, "label": c["label"]}


# ------------------------------------------------------------------ 7. 종합
def run_all(p, opts=None, power_opts=None):
    d = defaults()
    opts = opts if opts is not None else d["cooling_options"]
    rows = compare_cooling(p, opts, d)
    rec = recommend_cooling(rows)
    sel_id = p.get("cooling_id") or (rec["id"] if rec else rows[-1]["id"])
    sel = next(r for r in rows if r["id"] == sel_id)
    sel_opt = next(o for o in opts if o["id"] == sel_id)
    pw = eval_power(p, sel["mwh"], power_opts, d)
    pw_sel = next((r for r in pw if r["id"] == p["power_id"]), pw[0])
    heat = waste_heat(p, sel, sel_opt, d)
    chk = checklist(p, sel, pw_sel, heat, d)
    bld = building_check(p, sel_opt, d) if p.get("convert") else None
    warns = []
    if not sel["suitable"]:
        warns.append(f"{sel['name']}은(는) 랙당 {p['rack_kw']:.0f}kW 밀도에 적합하지 않습니다(예시 한계 {sel['max_rack_kw']:.0f}kW).")
    if rec is None:
        warns.append("입력한 랙 밀도를 감당하는 냉각방식이 목록에 없습니다.")
    return {"cooling": rows, "recommended": rec, "selected": sel, "power": pw, "power_selected": pw_sel, "heat": heat,
            "checklist": chk, "building": bld, "warnings": warns}


def csv_rows(R):
    out = []
    for r in R["cooling"]:
        out.append({"구분": "냉각", "방식": r["name"], "적합": "Y" if r["suitable"] else "N", "PUE": round(r["pue"], 3), "TUE": round(r["tue"], 3),
                    "전력량(MWh/년)": round(r["mwh"]), "전기료(억원/년)": round(r["cost_eok"], 2), "탄소(tCO2e/년)": round(r["carbon_t"]),
                    "물(m3/년)": round(r["water_m3"]), "설비투자(억원)": round(r["capex_eok"], 1), "연 총비용(억원)": round(r["total_ann_eok"], 2)})
    for r in R["power"]:
        out.append({"구분": "전원", "방식": r["name"], "전기료(억원/년)": round(r["energy_cost_eok"], 2), "탄소(tCO2e/년)": round(r["carbon_t"]),
                    "확보기간(개월)": r["lead_months"], "지연(개월)": r["delay_months"], "지연비용(억원)": round(r["delay_cost_eok"], 1)})
    for it in R["checklist"]["items"]:
        out.append({"구분": "점검표(참고용)", "방식": it["항목"], "점수": round(it["점수"], 1), "비고": it["비고"]})
    return out
