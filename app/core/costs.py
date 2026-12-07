"""초기투자비(증액분) 산출: 설계개선 묶음 단가 × 물량, 비에너지 인증항목, 인증 절차 비용."""
import numpy as np

from . import db


def quantities(base_design, th_base):
    g = base_design["geo"]
    peak_h, peak_c = th_base["peak_heat_kw"], th_base["peak_cool_kw"]
    q = {
        "wall_m2": g["wall_area"], "roof_m2": g["roof_area"], "win_m2": g["win_area"], "env_m2": g["envelope_area"],
        # 고정비(설계·시운전·BEMS 서버 등)는 연면적 3,000 m² 미만에서 면적 비례로 축소(소규모·주택에 대형 건물 고정비가 붙지 않도록, 추정)
        "gfa_m2": g["gfa"], "site_m2": max(g["site_area"] - g["footprint"], 0.0), "fixed": min(1.0, g["gfa"] / 3000.0),
        "kw_cool": peak_c, "kw_heat": peak_h, "kw_hp": max(peak_h, 0.6 * peak_c),
        "oa_lps": th_base["oa_m3h"] / 3.6,
        "kw_dhw": base_design["dhw_l_m2_day"] * g["gfa"] * 4.186 * 45 / 3600.0 / 6.0,
        "kw_it": base_design.get("it_kw", 0.0),
    }
    return q


def level_cost(axis, lv, ax_def, country, q, base_design, retrofit=1.0, overrides=None):
    """설계개선 레벨 증액비용 내역 [(항목, 물량, 단위, 단가, 금액)]."""
    if lv == 0:
        return []
    overrides = overrides or {}
    m = ax_def["levels"][lv]
    rows = []
    if axis == "P":
        pm = db.load("measures.json")["axes"]["P"]
        kwp = base_design["geo"]["roof_area"] * m["roof_ratio"] * pm["kwp_per_m2"]
        price = overrides.get(f"P.{lv}.kwp", pm["cost"][country]["kwp"])
        rows.append((m["name"] + " 태양광", kwp, "kWp", price, kwp * price * retrofit))
        return rows
    cost = m.get("cost", {}).get(country, {})
    for unit, price in cost.items():
        price = overrides.get(f"{axis}.{lv}.{unit}", price)
        qkey = unit
        if axis == "H" and unit == "kw_heat" and m.get("heat_type") in ("ashp", "gshp"):
            qkey = "kw_hp"
        qty = q.get(qkey, 0.0)
        if axis == "S" and unit == "win_m2":
            qty *= m.get("cost_window_fraction", 1.0)
        rows.append((m["name"], qty, unit, price, qty * price * retrofit))
    return rows


def level_meta(axis, lv, ax_def, country=None):
    if lv == 0:
        return {"life": 99, "maint_pct": 0.0, "replace_fraction": 1.0}
    if axis == "P":
        pm = db.load("measures.json")["axes"]["P"]
        mp = pm.get("maint_pct_by_country", {}).get(country, pm["maint_pct"])
        return {"life": pm["life"], "maint_pct": mp, "replace_fraction": 1.0,
                "inverter_year": pm["inverter_replace_year"], "inverter_fraction": pm["inverter_fraction"]}
    m = ax_def["levels"][lv]
    return {"life": m.get("life", 20), "maint_pct": m.get("maint_pct", 0.0), "replace_fraction": m.get("replace_fraction", 1.0)}


def item_cost(item_id, qty_mult, country, q, retrofit=1.0, overrides=None, annual_mwh=0.0):
    items = db.load("costs.json")["items"]
    it = items[item_id]
    price = (overrides or {}).get(f"item.{item_id}", it["price"][country])
    basis = it["basis"]
    if basis == "gfa":
        qty = q["gfa_m2"]
    elif basis == "site":
        qty = q["site_m2"]
    elif basis == "roof":
        qty = q["roof_m2"]
    elif basis == "kw_cool":
        qty = q["kw_cool"]
    elif basis == "annual_mwh":
        qty = annual_mwh
    else:
        qty = 1.0
    return qty * qty_mult * price * (1.0 if basis == "annual_mwh" else retrofit), it


def fx_from_usd(country):
    fx = db.load("defaults.json")["fx"]
    return {"KR": fx["KRW_per_USD"], "US": 1.0, "NL": fx["EUR_per_USD"]}[country]


def certification_fees(family, grade, country, gfa, member=False):
    """인증 등록·심사·컨설팅 비용(현지 통화). 반환: (총액, 내역, 재인증주기, 재인증비용)."""
    fees = db.load("costs.json")["certification_fees"]
    rows = []
    if family == "LEED":
        f = fees["LEED"]
        fx = fx_from_usd(country)
        who = "member" if member else "nonmember"
        sf = gfa * 10.7639
        tier = next(t for t in f["cert_tiers_sf"] if sf < t["max_sf"])
        cert = max(tier[f"{who}_rate"] * sf, tier[f"{who}_min"])
        cons = (f["consultant_base"] + f["consultant_per_m2"] * gfa) * f["grade_mult"].get(grade, 1.0)
        rows = [(f"LEED 등록비 (Registration, {'회원' if member else '비회원'}) [공식]", f["registration"][who] * fx),
                (f"LEED 인증 심사비 (Certification, ${tier[who + '_rate']}/sf) [공식]", cert * fx),
                ("인증 컨설팅·문서화·에너지모델링 지원 (Consulting) [추정]", cons * fx)]
        recert = (0, 0.0)
    elif family == "GSEED":
        f = fees["GSEED"]
        wage = f["wage_2026"]
        coef = float(np.interp(gfa, [a for a, _ in f["area_coef_nonres"]], [c for _, c in f["area_coef_nonres"]]))
        a_main = sum(wage[k] * n for k, n in f["main_labor_days"].items()) * coef
        a_pre = sum(wage[k] * n for k, n in f["pre_labor_days"].items()) * coef
        review = f["review_fee_per_member"] * f["review_members"]
        main = a_main * (1 + f["tech_exp_ratio"] + f["indirect_ratio"]) + review + f["travel"]
        pre = a_pre * (1 + f["tech_exp_ratio"] + f["indirect_ratio"]) + review
        cons = (f["consultant_base"] + f["consultant_per_m2"] * gfa) * f["grade_mult"].get(grade, 1.0)
        rows = [(f"G-SEED 본인증 심사수수료 (할증계수 {coef:.2f}) [공식 산식]", main),
                ("G-SEED 예비인증 수수료 [공식 산식]", pre), ("인증 컨설팅·문서화 [추정]", cons)]
        recert = (f["recert_interval"], main * f["recert_ratio"])
    else:
        f = fees["BREEAMNL"]
        who = "partner" if member else "nonpartner"
        if gfa < 5000:
            cert = max(f["per_m2_below_5000"][who] * gfa, f["min_fee"])
        elif gfa > 50000:
            cert = min(f["per_m2_above_50000"][who] * gfa, f["max_fee"])
        else:
            cert = next(t[who] for t in f["tiers"] if gfa <= t["max_m2"])
        ass = f["assessor_base"] + f["assessor_per_m2"] * gfa
        cons = (f["consultant_base"] + f["consultant_per_m2"] * gfa) * f["grade_mult"].get(grade, 1.0)
        rows = [(f"DGBC 인증비 (등록비 €600 포함, {'Partner' if member else 'Niet-partner'}) [공식]", cert),
                ("BREEAM-NL Assessor [추정]", ass), ("BREEAM-NL Expert (컨설팅) [추정]", cons)]
        recert = (0, 0.0)
    return sum(r[1] for r in rows), rows, recert[0], recert[1]
