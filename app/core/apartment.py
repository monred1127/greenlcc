"""노후 공동주택 '유지 · 리모델링 · 재건축' 생애주기 비용·탄소 판정기 + 장기수선충당금 진단 (스크리닝용, Streamlit 의존 없음).

산식(연말 현금흐름, 명목 → 현재가치)
  충당금 잔액  B_t = B_0 + Σ(적립단가×12×전용면적합 − 수선비_s),  수선비_t = Σ 수선율×㎡단가×연면적×(1+물가)^t (주기 도래 연도)
  필요 단가    p* = max_t (누적수선비_t − B_0) / (12×전용면적합×t)
  비례율       = (종후자산 총액 − 총사업비) / 종전자산 총액
  권리가액     = 종전자산 평가액 × 비례율,   분담금 = 조합원 분양가 − 권리가액
  PV           = Σ 비용_t / (1+r)^t  (운영비 성장은 economics.annuity_factor 와 같은 (1+g)^(t-1) 규약)
값은 data/apartment_defaults.json 의 편집 가능한 예시이며, 투자·조합 의사결정 자문이 아니다.
"""
import copy
import datetime
import math

from . import db, economics  # noqa: F401  (economics: 운영비 PV 교차검증용 annuity_factor)

PY = 3.3058  # ㎡ per 평


def defaults():
    return db.load("apartment_defaults.json")


def default_inputs():
    return {
        "base_year": datetime.date.today().year,
        "completion_year": 1992, "households": 1000, "unit_area": 59.0, "gfa": None,
        "far_now": 200.0, "far_allowed": 300.0, "site_share": 30.0, "structure": "벽식", "floors": 15,
        "chloride_pct": None, "carbonation_mm": None, "cover_mm": None, "waterproof_last_year": None,
        "fund_rate": 279.0, "fund_balance": 1.5e9, "fund_guideline": 695.3,
        "years": 40, "discount": 0.03, "infl": 0.025, "opex_growth": 0.02,
        "mgmt_cost": 12000.0, "energy_cost": 14000.0,
        "rebuild_cost_py": 900.0, "sale_price_py": 3200.0, "member_price_py": 2900.0, "prior_value": None, "land_price": 800.0,
        "remaining_life": None, "remodel_life_ext": 25, "asset_gain_py": 0.0,
        "rebuild_years": 4.0, "rent_month": 1.0e6, "other_cost_pct": 25.0, "new_unit_area": None,
        "remodel_cost_m2": 1.8e6, "extra_units": 150, "remodel_years": 2.5, "remodel_other_pct": 15.0,
    }


def gross_area(p):
    return p["gfa"] if p.get("gfa") else p["households"] * p["unit_area"] * 1.35


def design_life(p):
    return 50 if p.get("structure", "벽식") == "벽식" else 60


def remaining_life(p):
    """잔여 내용연수(년). 입력이 없으면 설계수명(벽식 50, 라멘·무량판 60) − 경과연수."""
    rl = p.get("remaining_life")
    if rl is None:
        rl = design_life(p) - (p["base_year"] - p["completion_year"])
    return max(0, int(rl))


def residual_share(rem_years, p):
    """선형 잔존가치 비율 = 잔여수명/설계수명 (0~1)."""
    return min(1.0, max(0.0, rem_years / design_life(p)))


def prior_value_hh(p):
    """종전자산 평가액(원/세대): 입력이 없으면 대지지분×토지단가 + 감가된 건물가치(신축 공사비/㎡×세대 연면적×잔존비율)."""
    if p.get("prior_value"):
        return p["prior_value"]
    land = p["site_share"] * p["land_price"] * 1e4
    bld = p["rebuild_cost_py"] * 1e4 / PY * gross_area(p) / p["households"] * residual_share(remaining_life(p), p)
    return land + bld


# ------------------------------------------------------------------ 1. 장기수선
def repair_outflows(items, area, age0, years, infl, t_offset=0, waterproof_age=None):
    """t=1..years 연도별 수선비(명목). out[0]=0. 주기 도래 연도에 수선율×단가×면적×물가지수."""
    out = [0.0] * (years + 1)
    for it in items:
        c = it["cycle"]
        if waterproof_age is not None and it["id"] == "deck_waterproof":
            first = max(1, c - int(waterproof_age))
        else:
            first = c - (int(age0) % c) if int(age0) % c else c
        t = first
        while t <= years:
            out[t] += it["rate"] * it["unit_cost"] * area * (1 + infl) ** (t + t_offset)
            t += c
    return out


def fund_diagnosis(p, rate, items=None):
    """충당금 적립 단가 rate(원/㎡·월)로 적립할 때의 연도별 잔액과 부족 진단."""
    d = defaults()
    items = items or d["repair_items"]
    N, hh = int(p["years"]), p["households"]
    excl = hh * p["unit_area"]
    age = p["base_year"] - p["completion_year"]
    wp = (p["base_year"] - p["waterproof_last_year"]) if p.get("waterproof_last_year") else None
    out = repair_outflows(items, gross_area(p), age, N, p["infl"], waterproof_age=wp)
    inflow = rate * 12 * excl
    bal, rows, cum_out, req = p["fund_balance"], [], 0.0, 0.0
    rows.append({"t": 0, "inflow": 0.0, "outflow": 0.0, "balance": bal})
    first_short = None
    for t in range(1, N + 1):
        cum_out += out[t]
        bal += inflow - out[t]
        rows.append({"t": t, "inflow": inflow, "outflow": out[t], "balance": bal})
        if bal < 0 and first_short is None:
            first_short = t
        req = max(req, (cum_out - p["fund_balance"]) / (12 * excl * t))
    t_min = min(rows, key=lambda r: r["balance"])
    deficit = max(0.0, -t_min["balance"])
    return {"rate": rate, "rows": rows, "first_shortfall_t": first_short,
            "first_shortfall_year": None if first_short is None else p["base_year"] + first_short,
            "min_balance": t_min["balance"], "min_t": t_min["t"], "deficit": deficit,
            "shortfall_hh_nominal": deficit / hh,
            "shortfall_hh_pv": deficit / hh / (1 + p["discount"]) ** t_min["t"] if deficit else 0.0,
            "required_rate": max(0.0, req), "total_outflow": sum(out),
            "levelized_rate": max(0.0, (sum(out) - p["fund_balance"]) / (12 * excl * N))}


# ------------------------------------------------------------------ 2. 재건축 분담금
def rebuild_contribution(p, cost_py=None, far_allowed=None):
    cost_py = p["rebuild_cost_py"] if cost_py is None else cost_py
    far = p["far_allowed"] if far_allowed is None else far_allowed
    hh = p["households"]
    ratio = max(far / p["far_now"], 1.0)
    new_units = max(hh, int(math.floor(hh * ratio + 1e-9)))
    add_units = new_units - hh
    new_gfa = gross_area(p) * ratio
    py_unit = (p.get("new_unit_area") or p["unit_area"]) / PY
    construction = cost_py * 1e4 * new_gfa / PY
    total_cost = construction * (1 + p["other_cost_pct"] / 100)
    member_unit = p["member_price_py"] * 1e4 * py_unit
    member_value = hh * member_unit
    general_value = add_units * p["sale_price_py"] * 1e4 * py_unit
    post_total = member_value + general_value
    pv0 = prior_value_hh(p)
    pre_total = hh * pv0
    prop_ratio = (post_total - total_cost) / pre_total
    rights = pv0 * prop_ratio
    return {"ratio_far": ratio, "new_units": new_units, "add_units": add_units, "new_gfa": new_gfa,
            "construction": construction, "total_cost": total_cost, "member_unit_price": member_unit,
            "post_total": post_total, "pre_total": pre_total, "proportional_rate": prop_ratio,
            "rights_value": rights, "contribution": member_unit - rights}


def rebuild_sensitivity(p, costs=(800, 900, 1100, 1300), fars=None):
    fars = fars or sorted({p["far_now"], p["far_allowed"] - 50, p["far_allowed"], p["far_allowed"] + 50})
    return [{"cost_py": c, "far": f, "contribution": rebuild_contribution(p, c, f)["contribution"],
             "proportional_rate": rebuild_contribution(p, c, f)["proportional_rate"]} for c in costs for f in fars]


def remodel_cost(p):
    lim = defaults()["limits"]["remodel_extra_max_ratio"]
    hh = p["households"]
    add = int(max(0, min(p["extra_units"], math.floor(hh * lim + 1e-9))))
    add_area = add * p["unit_area"] * 1.35
    gross = p["remodel_cost_m2"] * (gross_area(p) + add_area) * (1 + p["remodel_other_pct"] / 100)
    income = add * p["sale_price_py"] * 1e4 * p["unit_area"] / PY
    return {"add_units": add, "add_area": add_area, "gross_cost": gross, "sale_income": income, "net_cost": gross - income}


# ------------------------------------------------------------------ 3. 3안 비교
def _carbon_factor():
    co2 = db.load("factors.json")["co2"]["KR"]
    s = defaults()["carbon"]["elec_share"]
    return s * co2["electricity"] + (1 - s) * co2["gas"]


def compare(p):
    d = defaults()
    cb = d["carbon"]
    N, hh, r = int(p["years"]), p["households"], p["discount"]
    area = gross_area(p)
    area_hh = area / hh
    age = p["base_year"] - p["completion_year"]
    wp = (p["base_year"] - p["waterproof_last_year"]) if p.get("waterproof_last_year") else None
    items = d["repair_items"]
    ef = _carbon_factor()
    kwh_m2 = p["energy_cost"] / cb["kwh_price_krw"]
    dl, rem = design_life(p), remaining_life(p)
    tf = max(1, rem)                      # 유지안의 내용연수 도달(강제 재건축 착수) 연차
    forced = tf <= N
    rc_unit = p["rebuild_cost_py"] * 1e4 / PY          # 신축 공사비 원/㎡ (잔존가치 기준)
    infl_n = (1 + p["infl"]) ** N
    gain_hh = p.get("asset_gain_py", 0.0) * 1e4 * p["unit_area"] / PY   # 자산가치 상승(세대당)
    rb = rebuild_contribution(p)
    tb = max(1, math.ceil(p["rebuild_years"]))
    new_area_hh = rb["new_gfa"] / rb["new_units"]

    def og(t):  # 운영비 성장지수 (annuity_factor 규약)
        return (1 + p["opex_growth"]) ** (t - 1)

    def blank():
        return {k: [0.0] * (N + 1) for k in ("repair", "contribution", "construction", "relocation", "mgmt", "energy", "residual", "asset")}

    def operate(c, start, end, area_one, e_factor):
        for t in range(start + 1, min(end, N) + 1):
            c["mgmt"][t] += p["mgmt_cost"] * area_one * og(t)
            c["energy"][t] += p["energy_cost"] * e_factor * area_one * og(t)

    def spread(arr, total_hh, years_f, growth, infl_for_cost, start=0):
        n = max(1, math.ceil(years_f))
        for k in range(1, n + 1):
            t = start + k
            if t > N:
                break
            arr[t] += total_hh / n * ((1 + p["infl"]) ** t if infl_for_cost else growth(t))

    def rebuild_from(c, start):
        """start년 말 이후 재건축 착수: 분담금·이주비·신축 수선·운영비·잔존가치·자산가치. 신축 운영 연수 반환."""
        spread(c["contribution"], rb["contribution"], p["rebuild_years"], None, True, start)
        spread(c["relocation"], p["rent_month"] * 12 * p["rebuild_years"], p["rebuild_years"], og, False, start)
        done = start + tb
        if done < N:
            rp = repair_outflows(items, new_area_hh, 0, N - done, p["infl"], t_offset=done)
            for t in range(1, N - done + 1):
                c["repair"][t + done] = rp[t]
        operate(c, done, N, new_area_hh, cb["energy_factor_new"])
        if done <= N:
            c["asset"][N] -= gain_hh
            c["residual"][N] -= rc_unit * new_area_hh * infl_n * residual_share(dl - (N - done), p)   # 신축 새 수명 시작
        return max(0, N - done)

    S = {}
    # ① 유지 (내용연수 도달 시 강제 재건축)
    c = blank()
    end = tf if forced else N
    rep = repair_outflows(items, area, age, end, p["infl"], waterproof_age=wp)
    for t in range(1, end + 1):
        c["repair"][t] = rep[t] / hh
    operate(c, 0, end, area_hh, 1.0)
    keep = {"label": "① 유지(장기수선)", "c": c, "units": hh, "embodied_t": 0.0, "extra": {}, "forced_year": None}
    op_kwh = kwh_m2 * area * end
    if forced:
        built = rebuild_from(c, tf)
        keep.update(label="① 유지(내용연수 도달 시 재건축)", units=rb["new_units"], extra=rb, forced_year=p["base_year"] + tf,
                    embodied_t=(cb["demolition_kg_m2"] * area + cb["embodied_new_kg_m2"] * rb["new_gfa"]) / 1000)
        op_kwh += kwh_m2 * cb["energy_factor_new"] * rb["new_gfa"] * built
    else:
        c["residual"][N] -= rc_unit * area_hh * infl_n * residual_share(rem - N, p)
    keep["operational_t"] = op_kwh * ef / 1000
    S["keep"] = keep
    # ③ 재건축 (지금 착수)
    c = blank()
    built = rebuild_from(c, 0)
    S["rebuild"] = {"label": "③ 재건축", "c": c, "units": rb["new_units"],
                    "embodied_t": (cb["demolition_kg_m2"] * area + cb["embodied_new_kg_m2"] * rb["new_gfa"]) / 1000,
                    "operational_t": kwh_m2 * cb["energy_factor_new"] * rb["new_gfa"] * built * ef / 1000, "extra": rb}
    # ② 리모델링
    rm = remodel_cost(p)
    tr = max(1, math.ceil(p["remodel_years"]))
    c = blank()
    spread(c["construction"], rm["net_cost"] / hh, p["remodel_years"], None, True)
    spread(c["relocation"], p["rent_month"] * 12 * p["remodel_years"], p["remodel_years"], og, False)
    if tr < N:
        rp = repair_outflows(items, area, d["remodel_reset_age"], N - tr, p["infl"], t_offset=tr)
        for t in range(1, N - tr + 1):
            c["repair"][t + tr] = rp[t] / hh
    operate(c, tr, N, area_hh, cb["energy_factor_remodel"])
    if tr <= N:
        c["asset"][N] -= gain_hh
        c["residual"][N] -= rc_unit * area_hh * infl_n * residual_share(rem + p.get("remodel_life_ext", 25) - N, p)
    tot_area = area + rm["add_area"]
    S["remodel"] = {"label": "② 리모델링", "c": c, "units": hh + rm["add_units"],
                    "embodied_t": cb["embodied_new_kg_m2"] * cb["remodel_ratio"] * tot_area / 1000,
                    "operational_t": kwh_m2 * cb["energy_factor_remodel"] * tot_area * max(0, N - tr) * ef / 1000, "extra": rm}
    for s in S.values():
        cc = s["c"]
        nom = [sum(cc[k][t] for k in cc) for t in range(N + 1)]
        pv = [nom[t] / (1 + r) ** t for t in range(N + 1)]
        s["nominal"], s["pv"] = nom, pv
        s["cum_nominal"] = [sum(nom[:t + 1]) for t in range(N + 1)]
        s["cum_pv"] = [sum(pv[:t + 1]) for t in range(N + 1)]
        s["npv_hh"] = sum(pv)
        s["pv_by_cat"] = {k: sum(cc[k][t] / (1 + r) ** t for t in range(N + 1)) for k in cc}
        s["carbon_t"] = s["embodied_t"] + s["operational_t"]
        s["carbon_unit_t"] = s["carbon_t"] / s["units"]
        s["total_with_carbon_hh"] = s["npv_hh"] + s["carbon_unit_t"] * cb["carbon_price_krw_per_t"]
    for k in ("remodel", "rebuild"):
        S[k]["crossover_year"] = next((p["base_year"] + t for t in range(1, N + 1) if S["keep"]["cum_pv"][t] > S[k]["cum_pv"][t]), None)
    S["keep"]["crossover_year"] = None
    return S


def recommendation(p, S, fund):
    best = min(S, key=lambda k: S[k]["total_with_carbon_hh"])
    txt = (f"스크리닝 결과, 입력 가정에서 탄소비용(탄소가격 가정 포함) 반영 세대당 총비용이 가장 낮은 안은 '{S[best]['label']}'입니다. ")
    if fund["first_shortfall_year"]:
        txt += f"현재 적립 단가로는 {fund['first_shortfall_year']}년에 장기수선충당금이 부족해집니다. "
    txt += "이 결과는 예시 가정에 따른 1차 선별이며 투자·조합 의사결정 자문이 아닙니다. 안전진단·감정평가·견적으로 값을 교체해 다시 확인하십시오."
    return best, txt


def warnings(p):
    lim = defaults()["limits"]
    w = []
    cl = p.get("chloride_pct")
    if cl is not None and cl > lim["chloride_limit_pct"]:
        w.append(f"염분 함량 {cl:.3f}%가 기준 {lim['chloride_limit_pct']}%를 초과: 철근 부식 위험 (정밀 안전진단 필요)")
    cm, cv = p.get("carbonation_mm"), p.get("cover_mm")
    if cm is not None and cv is not None and cm >= cv:
        w.append(f"중성화 깊이 {cm:g}mm가 피복두께 {cv:g}mm 이상: 철근 위치까지 중성화 진행")
    if p.get("waterproof_last_year"):
        a = p["base_year"] - p["waterproof_last_year"]
        if a > lim["waterproof_warn_years"]:
            w.append(f"지하주차장 상부 방수 교체 후 {a}년 경과(>{lim['waterproof_warn_years']}년): 누수 위험")
    if p["far_allowed"] <= p["far_now"]:
        w.append("허용 용적률이 현재 용적률 이하: 재건축 일반분양분이 없어 분담금이 커질 수 있음")
    if p.get("extra_units", 0) > math.floor(p["households"] * lim["remodel_extra_max_ratio"] + 1e-9):
        w.append(f"리모델링 증축 세대수가 최대 {lim['remodel_extra_max_ratio']:.0%} 한도로 제한되어 계산됨")
    return w


def run_all(p):
    fund_cur = fund_diagnosis(p, p["fund_rate"])
    fund_gl = fund_diagnosis(p, p["fund_guideline"])
    S = compare(p)
    best, text = recommendation(p, S, fund_cur)
    return {"fund_current": fund_cur, "fund_guideline": fund_gl, "rebuild": rebuild_contribution(p),
            "sensitivity": rebuild_sensitivity(p), "scenarios": S, "best": best, "text": text, "warnings": warnings(p)}


def yearly_table(p, res):
    S, fc, fg = res["scenarios"], res["fund_current"]["rows"], res["fund_guideline"]["rows"]
    rows = []
    for t in range(int(p["years"]) + 1):
        r = {"연차": t, "연도": p["base_year"] + t,
             "충당금잔액_현재단가(원)": fc[t]["balance"], "충당금잔액_가이드라인(원)": fg[t]["balance"]}
        for k, s in S.items():
            r[f"{s['label']} 연비용(세대당,원)"] = s["nominal"][t]
            r[f"{s['label']} 누적PV(세대당,원)"] = s["cum_pv"][t]
        rows.append(r)
    return rows
