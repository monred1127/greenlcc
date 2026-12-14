"""노후 공동주택 '유지 · 리모델링 · 재건축' 생애주기 비용·탄소 판정기 + 장기수선충당금 진단 (스크리닝용, Streamlit 의존 없음).

산식(연말 현금흐름, 명목 → 현재가치)
  충당금 잔액  B_t = B_0 + Σ(적립단가×12×전용면적합 − 수선비_s),  수선비_t = Σ 수선율×㎡단가×연면적×(1+물가)^t (주기 도래 연도)
  필요 단가    p* = max_t (누적수선비_t − B_0) / (12×전용면적합×t)
  비례율       = (종후자산 총액 − 총사업비) / 종전자산 총액
  권리가액     = 종전자산 평가액 × 비례율,   분담금 = 조합원 분양가 − 권리가액
  재초환       초과이익 = 종료시점 주택가액 − (개시시점 주택가액 + 정상주택가격상승분 + 개발비용), 조합원 1인 평균으로 구간별 누진 부과(면제 8천만원)
  PV           = Σ 비용_t / (1+r)^t  (운영비 성장은 economics.annuity_factor 와 같은 (1+g)^(t-1) 규약)
값은 data/apartment_defaults.json 의 출처 표기 값(법령·논문) 또는 편집 가능한 예시이며, 투자·조합 의사결정 자문이 아니다.
"""
import copy
import datetime
import math
from functools import lru_cache
from itertools import accumulate

from . import db, economics  # noqa: F401  (economics: 운영비 PV 교차검증용 annuity_factor)

PY = 3.3058  # ㎡ per 평


@lru_cache(maxsize=None)
def _D():
    """내부 계산용 읽기 전용 기본값(캐시, 수정 금지). 외부에는 defaults() 가 복사본을 준다."""
    d = db.load("apartment_defaults.json")
    cost = {}
    for grp in d["repair_unit_costs"]:          # 출처별로 나눈 항목 단가(원/㎡, 2016년 가격)를 항목에 합친다
        cost.update(grp["values"])
    for it in d["repair_items"]:
        it["unit_cost"] = cost[it["id"]]
    d["repair_cost_multiplier"] = d["repair_cost_calibration"]["repair_cost_multiplier"]      # 출처 묶음(repair_cost_calibration.source)에서 꺼내 최상위 키로 쓴다
    d["carbon"].update({k: v for k, v in d["carbon_sourced"].items() if k != "note"})      # 출처가 확인된 탄소 값(carbon_sourced)과 예시값(carbon)을 나눠 두고 합쳐 쓴다
    d["limits"].update({k: v for k, v in d["limits_assumed"].items() if k != "note"})     # 법령 값(limits)과 예시값(limits_assumed)을 출처별로 나눠 두고 합쳐 쓴다
    return d


def defaults():
    return copy.deepcopy(_D())


def default_inputs():
    return {
        "base_year": datetime.date.today().year,
        "completion_year": 1992, "households": 1000, "unit_area": 59.0, "gfa": None,
        "far_now": 200.0, "far_allowed": 300.0, "site_share": 30.0, "structure": "벽식", "floors": 15,
        "chloride_pct": None, "carbonation_mm": None, "cover_mm": None, "waterproof_last_year": None,
        "fund_rate": _D()["fund_benchmarks"]["national_avg_2024"], "fund_balance": 1.5e9, "fund_guideline": None,
        "years": 40, "discount": 0.03, "infl": 0.025, "opex_growth": 0.02,
        "mgmt_cost": 12000.0, "energy_cost": 14000.0,
        "rebuild_cost_py": 900.0, "sale_price_py": 3200.0, "member_price_py": 2900.0, "prior_value": None, "land_price": 800.0,
        "remaining_life": None, "remodel_life_ext": _D()["remodel_life_ext_years"],"asset_gain_py": 0.0,
        "rebuild_years": 4.0, "rent_month": 1.0e6, "other_cost_pct": 25.0, "new_unit_area": None,
        "remodel_cost_m2": 1.8e6, "extra_units": 150, "remodel_years": 2.5, "remodel_other_pct": 15.0,
        # ---- v4.4 (None = apartment_defaults.json 의 값 사용)
        "repair_cost_mult": None, "repair_calib": None, "safety_grade": None, "premium_pct": None, "remodel_premium_pct": None,
        "rc_on": True, "rc_start_value": None, "rc_period_years": None, "rc_normal_rate": None,
        "rc_one_house": False, "rc_holding_years": 0,
        "special_on": False, "far_legal_cap": None, "far_special": None, "far_avg": None, "pc_low": None, "pc_high": None,
        "deterioration_on": True,
    }


def _dv(p, key, section, field):
    """입력이 None 이면 defaults JSON 의 section.field."""
    v = p.get(key)
    return _D()[section][field] if v is None else v


_NONNEG = ("unit_area", "gfa", "site_share", "land_price", "prior_value", "new_unit_area", "rebuild_cost_py", "remodel_cost_m2",
           "mgmt_cost", "energy_cost", "rent_month", "sale_price_py", "member_price_py", "rebuild_years", "remodel_years",
           "rc_period_years", "repair_calib", "repair_cost_mult", "rc_start_value", "chloride_pct")
_RATES = ("discount", "infl", "opex_growth", "rc_normal_rate")      # 연 비율: (-100%, 1000%] — 밖이면 0 나눗셈·오버플로


def validate_inputs(p):
    """계산 전 입력 검사. 물리적으로 불가능한 값은 ValueError(0 나눗셈·NaN·인덱스 오류 대신)."""
    def bad(msg):
        raise ValueError(msg)
    for k, v in p.items():
        if isinstance(v, float) and not math.isfinite(v):
            bad(f"{k}: 숫자가 아니거나 무한대입니다.")
    hh = p.get("households")
    if hh is None or not hh > 0:
        bad("세대수는 0보다 커야 합니다.")
    y = p.get("years")
    if y is None or int(y) < 1 or int(y) > 200:
        bad("분석기간은 1~200년이어야 합니다.")
    for k in _RATES:
        v = p.get(k)
        if v is not None and not (-1.0 < v <= 10.0):
            bad(f"{k}: 연 비율은 -100% 초과 1000% 이하여야 합니다(입력 {v}).")
    for k in ("far_now", "far_allowed"):
        v = p.get(k)
        if v is None or not v > 0:
            bad("용적률은 0보다 커야 합니다.")
    for k in _NONNEG:
        v = p.get(k)
        if v is not None and v < 0:
            bad(f"{k}는 0 이상이어야 합니다(입력 {v}).")
    for k in ("other_cost_pct", "remodel_other_pct", "premium_pct", "remodel_premium_pct"):
        v = p.get(k)
        if v is not None and v <= -100:
            bad(f"{k}는 -100%보다 커야 합니다.")
    g = p.get("safety_grade")
    if g and g not in _D()["deterioration"]["grade_life_factor"]:
        bad(f"안전진단 등급은 {'/'.join(_D()['deterioration']['grade_life_factor'])} 중 하나여야 합니다.")
    if p.get("structure", "벽식") not in ("벽식", "라멘", "무량판"):
        bad("구조는 벽식·라멘·무량판 중 하나여야 합니다.")
    for k in ("pc_low", "pc_high"):
        v = p.get(k)
        if v is not None and not 0 <= v <= 100:
            bad("공공기여율은 0~100%여야 합니다.")


def gross_area(p):
    return p["gfa"] if p.get("gfa") else p["households"] * p["unit_area"] * _D()["area"]["gfa_per_exclusive"]


def design_life(p):
    return _D()["design_life"][p.get("structure", "벽식")]


def remaining_life(p):
    """잔여 내용연수(년). 입력이 없으면 (설계수명 − 경과연수) × 안전진단 등급 배율(없으면 1)."""
    rl = p.get("remaining_life")
    if rl is None:
        rl = design_life(p) - (p["base_year"] - p["completion_year"])
        g = p.get("safety_grade")
        if g:
            rl = rl * _D()["deterioration"]["grade_life_factor"][g]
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
def required_rates():
    return [s["value"] for s in _D()["required_rate_sources"]]


def required_rate_median():
    """문헌 필요 적립 단가(원/㎡·월, 2015~17년 가격)의 중앙값."""
    v = sorted(required_rates())
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


@lru_cache(maxsize=None)
def model_base_rate():
    """보정 전 항목 단가(2016년 가격)로 새 건물을 40년간 수선할 때의 평균 필요 적립(원/㎡·월, 전용면적 기준, 실질)."""
    items = _D()["repair_items"]
    gfa_per_excl = _D()["area"]["gfa_per_exclusive"]
    return sum(repair_outflows(items, gfa_per_excl, 0, 40, 0.0)) / (12 * 40)


def calibration_factor(p=None, target=None):
    """항목 단가 → 문헌 중앙값(또는 target)에 맞추는 단일 배율. p[repair_calib] 가 있으면 우선."""
    if p is not None and p.get("repair_calib") is not None:
        return p["repair_calib"]
    return (required_rate_median() if target is None else target) / model_base_rate()


def required_rate_reference():
    """문헌 중앙값을 2026년 가격으로 보정한 필요 적립 단가 기준(원/㎡·월)."""
    return required_rate_median() * _D()["repair_cost_multiplier"]


def repair_items(p=None):
    """별표1 기반 수선 항목 단가에 공사비 보정 배율(repair_cost_mult)과 문헌 중앙값 보정 배율(calibration)을 곱한 사본."""
    return copy.deepcopy(list(_items_for(p)))


def _repair_mult(p):
    return _D()["repair_cost_multiplier"] if (p is None or p.get("repair_cost_mult") is None) else p["repair_cost_mult"]


def _items_for(p):
    return _scaled_items(_repair_mult(p), calibration_factor(p))


@lru_cache(maxsize=256)
def _scaled_items(m, k):
    """repair_items 의 캐시판(읽기 전용 튜플). 배율 (m, k) 별로 한 번만 계산."""
    return tuple(dict(it, unit_cost=it["unit_cost"] * m * k) for it in _D()["repair_items"])


def _first_year(it, age0, waterproof_age=None):
    c = it["cycle"]
    if waterproof_age is not None and it["id"] == "deck_waterproof":
        return max(1, c - int(waterproof_age))
    age0 = max(0, int(age0))              # 준공 전(음수 경과연수)이면 신축과 같게 본다
    return c - (age0 % c) if age0 % c else c


def repair_outflows(items, area, age0, years, infl, t_offset=0, waterproof_age=None):
    """t=1..years 연도별 수선비(명목). out[0]=0. 주기 도래 연도에 수선율×단가×면적×물가지수.
    item 에 superseded_by 가 있으면 그 항목(전면교체)의 수선연도에는 부분수리를 생략한다."""
    out = [0.0] * (years + 1)
    ev = {}
    for it in items:
        t = _first_year(it, age0, waterproof_age)
        s = set()
        while t <= years:
            s.add(t)
            t += it["cycle"]
        ev[it["id"]] = s
    for it in items:
        skip = ev.get(it.get("superseded_by"), set())
        for t in sorted(ev[it["id"]]):
            if t in skip:
                continue
            out[t] += it["rate"] * it["unit_cost"] * area * (1 + infl) ** (t + t_offset)
    return out


def fund_diagnosis(p, rate, items=None):
    """충당금 적립 단가 rate(원/㎡·월)로 적립할 때의 연도별 잔액과 부족 진단."""
    validate_inputs(p)
    items = items or _items_for(p)
    N, hh = int(p["years"]), p["households"]
    excl = hh * p["unit_area"]
    den = 12 * max(excl, 1e-9)           # 전용면적 0 이어도 0 나눗셈이 나지 않게(적립액은 0)
    age = p["base_year"] - p["completion_year"]
    wp = (p["base_year"] - p["waterproof_last_year"]) if p.get("waterproof_last_year") else None
    out = repair_outflows(items, gross_area(p), age, N, p["infl"], waterproof_age=wp)
    inflow = rate * 12 * excl
    bal, rows, cum_out, req = p["fund_balance"], [], 0.0, 0.0
    rows.append({"t": 0, "inflow": 0.0, "outflow": 0.0, "balance": bal})
    first_short = 0 if bal < 0 else None      # 기초 잔액이 음수면 t=0 부터 부족
    for t in range(1, N + 1):
        cum_out += out[t]
        bal += inflow - out[t]
        rows.append({"t": t, "inflow": inflow, "outflow": out[t], "balance": bal})
        if bal < 0 and first_short is None:
            first_short = t
        req = max(req, (cum_out - p["fund_balance"]) / (den * t))
    t_min = min(rows, key=lambda r: r["balance"])
    deficit = max(0.0, -t_min["balance"])
    return {"rate": rate, "rows": rows, "first_shortfall_t": first_short,
            "first_shortfall_year": None if first_short is None else p["base_year"] + first_short,
            "min_balance": t_min["balance"], "min_t": t_min["t"], "deficit": deficit,
            "shortfall_hh_nominal": deficit / hh,
            "shortfall_hh_pv": deficit / hh / (1 + p["discount"]) ** t_min["t"] if deficit else 0.0,
            "required_rate": max(0.0, req), "total_outflow": sum(out),
            "levelized_rate": max(0.0, (sum(out) - p["fund_balance"]) / (den * N))}


# ------------------------------------------------------------------ 열화 → 구조 보수비
def structural_repair(p):
    """염분 > 한도 또는 중성화 ≥ 피복두께일 때 구조 보수비(원, 전체 단지, 현재가격). 가정 단가(JSON deterioration)."""
    if not p.get("deterioration_on", True):
        return {"total": 0.0, "share": 0.0, "reasons": []}
    d, lim = _D()["deterioration"], _D()["limits"]
    share, why = 0.0, []
    cl = p.get("chloride_pct")
    if cl is not None and cl > lim["chloride_limit_pct"]:
        share += d["chloride_share"]
        why.append("염분")
    cm, cv = p.get("carbonation_mm"), p.get("cover_mm")
    if cm is not None and cv is not None and cm >= cv:
        share += d["carbonation_share"]
        why.append("중성화")
    return {"total": share * d["section_repair_cost_m2"] * gross_area(p), "share": share, "reasons": why}


# ------------------------------------------------------------------ 2. 재건축 분담금 · 재초환
def special_far(p):
    """노후계획도시 특별법 적용 시 허용 용적률(법정상한×1.5, 또는 입력)."""
    sa = _D()["special_act"]
    cap = _dv(p, "far_legal_cap", "special_act", "legal_cap_far")
    return p.get("far_special") or cap * sa["multiplier"]


def public_contribution_rate(p, far):
    """용적률 증가분 중 공공기여(기부채납) 비율(%). 평균 용적률 이하 구간 pc_low, 초과 구간 pc_high 로 가중."""
    far_now = p["far_now"]
    avg = _dv(p, "far_avg", "special_act_assumed", "far_avg")
    lo, hi = _dv(p, "pc_low", "special_act", "rate_low"), _dv(p, "pc_high", "special_act", "rate_high")
    seg_lo = max(0.0, min(far, avg) - far_now)
    seg_hi = max(0.0, far - max(avg, far_now))
    return 0.0 if seg_lo + seg_hi <= 0 else (lo * seg_lo + hi * seg_hi) / (seg_lo + seg_hi)


def holding_relief(years):
    """1세대1주택 장기보유 감면율: JSON rechobi.holding_relief 표(보유연수 하한 → 감면율)에서 보유연수 이하의 가장 큰 구간 값."""
    best = 0.0
    tbl = dict(_D()["rechobi"]["holding_relief"], **_D()["rechobi_assumed"]["holding_relief_interp"])      # 법령 값 + 보간 가정(7·8년)
    for k, v in sorted(((int(k), v) for k, v in tbl.items())):
        if years >= k:
            best = v
    return best


def rechobi_charge(excess_per_member):
    """조합원 1인 평균 초과이익 → 부담금(원, 구간별 누진, 면제 이하 0)."""
    r = _D()["rechobi"]
    x, lo, tot = excess_per_member, r["exempt"], 0.0
    if x <= lo:
        return 0.0
    for b in r["brackets"]:
        up = b["upto"] if b["upto"] is not None else float("inf")
        if x > lo:
            tot += (min(x, up) - lo) * b["rate"]
        lo = up
        if x <= up:
            break
    return tot


def rechobi(p, rb):
    """재건축초과이익환수 부담금. 초과이익 = 종료 − (개시 + 정상상승분 + 개발비용), 조합원 1인 평균."""
    hh = p["households"]
    r = _D()["rechobi"]
    prem = _dv(p, "premium_pct", "premium", "rebuild_pct") / 100
    start_hh = p.get("rc_start_value") or prior_value_hh(p)
    n = min(10, _dv(p, "rc_period_years", "rechobi_assumed", "period_years"))
    rate = _dv(p, "rc_normal_rate", "rechobi_assumed", "normal_rate")
    start_total = hh * start_hh
    normal = start_total * ((1 + rate) ** n - 1)
    end_total = hh * rb["member_unit_price"] * (1 + prem) + rb["general_value"]
    dev = rb["total_cost"]
    excess_total = end_total - (start_total + normal + dev)
    per_member = max(0.0, excess_total / hh)
    avg_charge = rechobi_charge(per_member)
    relief = holding_relief(p.get("rc_holding_years", 0)) if p.get("rc_one_house") else 0.0
    on = bool(p.get("rc_on", True))
    return {"on": on, "start_total": start_total, "normal": normal, "end_total": end_total, "dev_cost": dev,
            "excess_total": excess_total, "excess_per_member": per_member, "charge_avg": avg_charge if on else 0.0,
            "relief": relief, "charge_hh": avg_charge * (1 - relief) if on else 0.0,
            # 감면은 개별 세대 요건이므로 단지 합계(평균 세대 × 세대수)에는 반영하지 않는다
            "charge_total": avg_charge * hh if on else 0.0, "period_years": n, "normal_rate": rate}


def rebuild_contribution(p, cost_py=None, far_allowed=None):
    validate_inputs(p)
    cost_py = p["rebuild_cost_py"] if cost_py is None else cost_py
    if far_allowed is not None:
        far = far_allowed
    elif p.get("special_on"):
        far = special_far(p)
    else:
        far = p["far_allowed"]
    hh = p["households"]
    ratio = max(far / p["far_now"], 1.0)
    new_units = max(hh, int(math.floor(hh * ratio + 1e-9)))
    add_units = new_units - hh
    pc_rate = public_contribution_rate(p, far) if p.get("special_on") else 0.0      # 특례 적용 시 민감도 표(far_allowed 지정)에도 같은 공공기여율
    sale_units = int(math.floor(add_units * (1 - pc_rate / 100) + 1e-9))
    new_gfa = gross_area(p) * ratio
    py_unit = (p.get("new_unit_area") or p["unit_area"]) / PY
    construction = cost_py * 1e4 * new_gfa / PY
    total_cost = construction * (1 + p["other_cost_pct"] / 100)
    member_unit = p["member_price_py"] * 1e4 * py_unit
    member_value = hh * member_unit
    general_value = sale_units * p["sale_price_py"] * 1e4 * py_unit
    post_total = member_value + general_value
    pv0 = prior_value_hh(p)
    pre_total = hh * pv0
    prop_ratio = (post_total - total_cost) / pre_total if pre_total > 0 else 0.0   # 종전자산 0 이면 권리가액 0(분담금=조합원 분양가)
    rights = pv0 * prop_ratio
    return {"ratio_far": ratio, "far_applied": far, "new_units": new_units, "add_units": add_units, "sale_units": sale_units,
            "public_units": add_units - sale_units, "public_rate": pc_rate, "new_gfa": new_gfa,
            "construction": construction, "total_cost": total_cost, "member_unit_price": member_unit,
            "general_value": general_value, "post_total": post_total, "pre_total": pre_total, "proportional_rate": prop_ratio,
            "rights_value": rights, "contribution": member_unit - rights}


def rebuild_sensitivity(p, costs=(800, 900, 1100, 1300), fars=None):
    fa = special_far(p) if p.get("special_on") else p["far_allowed"]               # 특례 적용 시 기준 용적률도 특례 값
    fars = fars or sorted({p["far_now"], fa - 50, fa, fa + 50})
    costs = sorted(set(costs) | {p["rebuild_cost_py"]})        # 입력 공사비 행을 항상 포함(기준 칸 = 헤드라인 분담금)
    out = []
    for c in costs:
        for f in fars:
            r = rebuild_contribution(p, c, f)
            out.append({"cost_py": c, "far": f, "contribution": r["contribution"], "proportional_rate": r["proportional_rate"]})
    return out


def remodel_cost(p):
    lim = _D()["limits"]["remodel_extra_max_ratio"]
    hh = p["households"]
    add = int(max(0, min(p["extra_units"], math.floor(hh * lim + 1e-9))))
    add_area = add * gross_area(p) / hh             # 증축 세대 연면적 = 기존 세대당 연면적(연면적 직접 입력 시에도 같은 기준)
    gross = p["remodel_cost_m2"] * (gross_area(p) + add_area) * (1 + p["remodel_other_pct"] / 100)
    income = add * p["sale_price_py"] * 1e4 * p["unit_area"] / PY
    return {"add_units": add, "add_area": add_area, "gross_cost": gross, "sale_income": income, "net_cost": gross - income}


# ------------------------------------------------------------------ 3. 3안 비교
@lru_cache(maxsize=None)
def _carbon_factor():
    co2 = db.load("factors.json")["co2"]["KR"]
    s = _D()["carbon_mix"]["elec_share"]
    return s * co2["electricity"] + (1 - s) * co2["gas"]


def compare(p):
    validate_inputs(p)
    d = _D()
    cb = d["carbon"]
    N, hh, r = int(p["years"]), p["households"], p["discount"]
    area = gross_area(p)
    area_hh = area / hh
    age = p["base_year"] - p["completion_year"]
    wp = (p["base_year"] - p["waterproof_last_year"]) if p.get("waterproof_last_year") else None
    items = _items_for(p)
    ef = _carbon_factor()
    kwh_m2 = p["energy_cost"] / cb["kwh_price_krw"]
    dl, rem = design_life(p), remaining_life(p)
    tf = max(1, rem)                      # 유지안의 내용연수 도달(강제 재건축 착수) 연차
    forced = tf <= N
    rc_unit = p["rebuild_cost_py"] * 1e4 / PY          # 신축 공사비 원/㎡ (잔존가치 기준)
    infl_n = (1 + p["infl"]) ** N
    asset_py_hh = p.get("asset_gain_py", 0.0) * 1e4 * p["unit_area"] / PY   # 자산가치 상승 입력(세대당, 비물가)
    rb = rebuild_contribution(p)
    rc = rechobi(p, rb)
    pv0 = prior_value_hh(p)
    prem_rb = _dv(p, "premium_pct", "premium", "rebuild_pct") / 100
    prem_rm = _dv(p, "remodel_premium_pct", "premium", "remodel_pct") / 100
    gain_rb = asset_py_hh + prem_rb * rb["member_unit_price"] * infl_n      # 재건축 후 시세 프리미엄(말기 가치)
    gain_rm = asset_py_hh + prem_rm * pv0 * infl_n
    sr = structural_repair(p)
    tb = max(1, math.ceil(p["rebuild_years"]))
    new_area_hh = rb["new_gfa"] / rb["new_units"]

    def og(t):  # 운영비 성장지수 (annuity_factor 규약)
        return (1 + p["opex_growth"]) ** (t - 1)

    def blank():
        return {k: [0.0] * (N + 1) for k in ("repair", "contribution", "construction", "relocation", "mgmt", "energy", "residual", "asset", "rechobi")}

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
        """start년 말 이후 재건축 착수: 분담금·이주비·재초환·신축 수선·운영비·잔존가치·자산가치.
        (신축 운영 연수, 기간 내 공정률)을 반환. 준공이 분석기간 뒤면 공정률(기간 내 공사 연수/공사기간)만큼만 잔존가치를 인정한다."""
        spread(c["contribution"], rb["contribution"], p["rebuild_years"], None, True, start)
        spread(c["relocation"], p["rent_month"] * 12 * p["rebuild_years"], p["rebuild_years"], og, False, start)
        done = start + tb
        if done <= N:
            c["rechobi"][done] += rc["charge_hh"] * (1 + p["infl"]) ** done      # 준공 시 부과
        if done < N:
            rp = repair_outflows(items, new_area_hh, 0, N - done, p["infl"], t_offset=done)
            for t in range(1, N - done + 1):
                c["repair"][t + done] = rp[t]
        operate(c, done, N, new_area_hh, cb["energy_factor_new"])
        prog = 1.0 if done <= N else max(0.0, (N - start) / tb)
        if done <= N:
            c["asset"][N] -= gain_rb
        if prog > 0:        # 준공 후 경과연수 N-done (미준공이면 음수 → 비율 1로 제한) × 공정률
            c["residual"][N] -= rc_unit * new_area_hh * infl_n * residual_share(dl - (N - done), p) * prog
        return max(0, N - done), prog

    S = {}
    # ① 유지 (내용연수 도달 시 강제 재건축)
    c = blank()
    end = tf if forced else N
    rep = repair_outflows(items, area, age, end, p["infl"], waterproof_age=wp)
    for t in range(1, end + 1):
        c["repair"][t] = rep[t] / hh
    c["repair"][1] += sr["total"] / hh * (1 + p["infl"])      # 열화 지표에 따른 구조 보수(1년차)
    operate(c, 0, end, area_hh, 1.0)
    keep = {"label": "① 유지(장기수선)", "c": c, "units": hh, "embodied_t": 0.0, "extra": {}, "forced_year": None}
    op_kwh = kwh_m2 * area * end
    if forced:
        built, prog = rebuild_from(c, tf)
        keep.update(label="① 유지(내용연수 도달 시 재건축)", units=rb["new_units"], extra=rb, forced_year=p["base_year"] + tf,
                    embodied_t=(cb["demolition_kg_m2"] * area + cb["embodied_new_kg_m2"] * rb["new_gfa"] * prog) / 1000)
        op_kwh += kwh_m2 * cb["energy_factor_new"] * rb["new_gfa"] * built
    else:
        c["residual"][N] -= rc_unit * area_hh * infl_n * residual_share(rem - N, p)
    keep["operational_t"] = op_kwh * ef / 1000
    S["keep"] = keep
    # ③ 재건축 (지금 착수)
    c = blank()
    built, prog = rebuild_from(c, 0)
    S["rebuild"] = {"label": "③ 재건축", "c": c, "units": rb["new_units"],
                    "embodied_t": (cb["demolition_kg_m2"] * area + cb["embodied_new_kg_m2"] * rb["new_gfa"] * prog) / 1000,
                    "operational_t": kwh_m2 * cb["energy_factor_new"] * rb["new_gfa"] * built * ef / 1000, "extra": rb}
    # ② 리모델링
    rm = remodel_cost(p)
    tr = max(1, math.ceil(p["remodel_years"]))
    c = blank()
    spread(c["construction"], rm["net_cost"] / hh, p["remodel_years"], None, True)
    spread(c["relocation"], p["rent_month"] * 12 * p["remodel_years"], p["remodel_years"], og, False)
    c["repair"][1] += sr["total"] / hh * (1 + p["infl"])      # 구조 보수는 리모델링에서도 필요(공사 중 선행)
    if tr < N:
        rp = repair_outflows(items, area, d["remodel_reset_age"], N - tr, p["infl"], t_offset=tr)
        for t in range(1, N - tr + 1):
            c["repair"][t + tr] += rp[t] / hh
    operate(c, tr, N, area_hh, cb["energy_factor_remodel"])
    sh_old = residual_share(rem - N, p)
    sh_new = residual_share(rem + p.get("remodel_life_ext", d["remodel_life_ext_years"]) - N, p)
    prog_rm = 1.0 if tr <= N else N / tr                  # 공사가 분석기간 뒤에 끝나면 진행분만큼 연장 수명을 인정
    if tr <= N:
        c["asset"][N] -= gain_rm
    c["residual"][N] -= rc_unit * area_hh * infl_n * (sh_new if prog_rm == 1.0 else sh_old + prog_rm * (sh_new - sh_old))
    tot_area = area + rm["add_area"]
    S["remodel"] = {"label": "② 리모델링", "c": c, "units": hh + rm["add_units"],
                    "embodied_t": cb["embodied_new_kg_m2"] * cb["remodel_ratio"] * tot_area * prog_rm / 1000,
                    "operational_t": kwh_m2 * cb["energy_factor_remodel"] * tot_area * max(0, N - tr) * ef / 1000, "extra": rm}
    disc = [(1 + r) ** t for t in range(N + 1)]
    for s in S.values():
        cc = s["c"]
        nom = [sum(cc[k][t] for k in cc) for t in range(N + 1)]
        pv = [nom[t] / disc[t] for t in range(N + 1)]
        s["nominal"], s["pv"] = nom, pv
        s["cum_nominal"] = list(accumulate(nom))
        s["cum_pv"] = list(accumulate(pv))
        s["npv_hh"] = sum(pv)
        s["pv_by_cat"] = {k: sum(cc[k][t] / disc[t] for t in range(N + 1)) for k in cc}
        s["carbon_t"] = s["embodied_t"] + s["operational_t"]
        s["carbon_unit_t"] = s["carbon_t"] / s["units"]
        s["total_with_carbon_hh"] = s["npv_hh"] + s["carbon_unit_t"] * cb["carbon_price_krw_per_t"]
    for k in ("remodel", "rebuild"):
        S[k]["crossover_year"] = next((p["base_year"] + t for t in range(1, N + 1) if S["keep"]["cum_pv"][t] > S[k]["cum_pv"][t]), None)
    S["keep"]["crossover_year"] = None
    S["rechobi"] = rc
    S["structural"] = sr
    return S


CASES = ("keep", "remodel", "rebuild")


def uncertainty(p, S0=None):
    """주요 입력 6개를 하나씩(OAT) low/high 로 바꿔 3안의 세대당 NPV 범위와 최저비용안 변화를 구한다.
    S0 = 이미 계산한 compare(p) 결과(있으면 재사용). 할인율은 명목 현금흐름이 그대로이므로 재할인만 한다."""
    u = _D()["uncertainty"]

    def npvs(q):
        S = compare(q)
        return {k: S[k]["npv_hh"] for k in CASES}

    S0 = compare(p) if S0 is None else S0
    base = {k: S0[k]["npv_hh"] for k in CASES}
    rm0 = _D()["repair_cost_multiplier"] if p.get("repair_cost_mult") is None else p["repair_cost_mult"]

    def v_discount(s):
        dlt = u["discount"]["low"] if s == "low" else u["discount"]["high"]
        r = p["discount"] + dlt
        if dlt < 0:                       # 낮은 쪽도 기준값을 넘어서지 않게(양수 0.1% 바닥은 기준이 그보다 높을 때만)
            r = max(r, min(p["discount"], 0.001))
        r = max(r, -0.99)
        return ("disc", r), f"{r * 100:.1f}%"

    def v_cost(s):
        k = u["cost_scale"][s]
        q = dict(p, rebuild_cost_py=p["rebuild_cost_py"] * k, remodel_cost_m2=p["remodel_cost_m2"] * k, repair_cost_mult=rm0 * k)
        return q, f"×{k:g}"

    def v_price(s):
        k = u["price_scale"][s]
        q = dict(p, sale_price_py=p["sale_price_py"] * k, member_price_py=p["member_price_py"] * k)
        return q, f"×{k:g}"

    def v_prem(s):
        v = u["premium_pct"][s]
        pick = min if s == "low" else max          # 입력 프리미엄이 범위 밖이면 범위를 넓혀 기준값을 포함
        rb_in, rm_in = _dv(p, "premium_pct", "premium", "rebuild_pct"), _dv(p, "remodel_premium_pct", "premium", "remodel_pct")
        q = dict(p, premium_pct=pick(v, rb_in), remodel_premium_pct=pick(v, rm_in))
        return q, f"{pick(v, rb_in, rm_in):g}%"

    def v_life(s):
        dlt = u["life_years"][s]
        q = dict(p, remaining_life=max(0, remaining_life(p) + dlt))
        return q, f"{dlt:+g}년"

    def v_level(s):
        v = min(required_rates()) if s == "low" else max(required_rates())
        q = dict(p, repair_calib=calibration_factor(None, v))
        return q, f"{v:g}원/㎡·월"

    rows = []
    for name, fn in (("할인율", v_discount), ("공사비", v_cost), ("분양가", v_price), ("시세 프리미엄", v_prem), ("잔여수명", v_life),
                     ("수선비 수준", v_level)):
        row = {"var": name}
        for s in ("low", "high"):
            q, lab = fn(s)
            row[s + "_label"] = lab
            if isinstance(q, tuple):          # 할인율만 바뀜: 명목 흐름 재사용
                row[s] = {k: sum(S0[k]["nominal"][t] / (1 + q[1]) ** t for t in range(len(S0[k]["nominal"]))) for k in CASES}
            else:
                row[s] = npvs(q)
            row["cheapest_" + s] = min(row[s], key=row[s].get)
        row["base"] = dict(base)          # 행마다 별도 사본(한 곳을 고쳐도 다른 행·기준값이 변하지 않게)
        row["cheapest_base"] = min(base, key=base.get)
        row["changes"] = row["cheapest_low"] != row["cheapest_base"] or row["cheapest_high"] != row["cheapest_base"]
        row["swing"] = {k: abs(row["high"][k] - row["low"][k]) for k in CASES}
        rows.append(row)
    return {"base": base, "cheapest_base": min(base, key=base.get), "rows": rows}


def recommendation(p, S, fund):
    best = min(CASES, key=lambda k: S[k]["total_with_carbon_hh"])
    txt = (f"스크리닝 결과, 입력 가정에서 탄소비용(탄소가격 가정 포함) 반영 세대당 총비용이 가장 낮은 안은 '{S[best]['label']}'입니다. ")
    if fund["first_shortfall_year"]:
        txt += f"현재 적립 단가로는 {fund['first_shortfall_year']}년에 장기수선충당금이 부족해집니다. "
    txt += "이 결과는 예시 가정에 따른 1차 선별이며 투자·조합 의사결정 자문이 아닙니다. 안전진단·감정평가·견적으로 값을 교체해 다시 확인하십시오."
    return best, txt


def warnings(p):
    lim = _D()["limits"]
    w = []
    cl = p.get("chloride_pct")
    if cl is not None and cl > lim["chloride_limit_pct"]:
        w.append(f"염분 함량 {cl:.3f}%가 기준 {lim['chloride_limit_pct']}%를 초과: 철근 부식 위험 (정밀 안전진단 필요)")
    cm, cv = p.get("carbonation_mm"), p.get("cover_mm")
    if cm is not None and cv is not None and cm >= cv:
        w.append(f"중성화 깊이 {cm:g}mm가 피복두께 {cv:g}mm 이상: 철근 위치까지 중성화 진행")
    sr = structural_repair(p)
    if sr["total"] > 0:
        w.append(f"열화({'·'.join(sr['reasons'])})로 구조 보수비 {sr['total'] / 1e8:,.1f}억원(현재가격, 가정 단가)을 유지·리모델링안 1년차에 반영")
    if p.get("waterproof_last_year"):
        a = p["base_year"] - p["waterproof_last_year"]
        if a > lim["waterproof_warn_years"]:
            w.append(f"지하주차장 상부 방수 교체 후 {a}년 경과(>{lim['waterproof_warn_years']}년): 누수 위험")
    if p["far_allowed"] <= p["far_now"] and not p.get("special_on"):
        w.append("허용 용적률이 현재 용적률 이하: 재건축 일반분양분이 없어 분담금이 커질 수 있음")
    if p.get("extra_units", 0) > math.floor(p["households"] * lim["remodel_extra_max_ratio"] + 1e-9):
        w.append(f"리모델링 증축 세대수가 최대 {lim['remodel_extra_max_ratio']:.0%} 한도로 제한되어 계산됨")
    return w


def run_all(p):
    fund_cur = fund_diagnosis(p, p["fund_rate"])
    fund_gl = fund_diagnosis(p, p["fund_guideline"] if p.get("fund_guideline") is not None else required_rate_reference())
    S = compare(p)
    best, text = recommendation(p, S, fund_cur)
    return {"fund_current": fund_cur, "fund_guideline": fund_gl, "rebuild": S["rebuild"]["extra"], "rechobi": S["rechobi"],
            "sensitivity": rebuild_sensitivity(p), "scenarios": {k: S[k] for k in CASES}, "structural": S["structural"],
            "uncertainty": uncertainty(p, S), "best": best, "text": text, "warnings": warnings(p)}


def yearly_table(p, res):
    S, fc, fg = res["scenarios"], res["fund_current"]["rows"], res["fund_guideline"]["rows"]
    rows = []
    for t in range(int(p["years"]) + 1):
        r = {"연차": t, "연도": p["base_year"] + t,
             "충당금잔액_현재단가(원)": fc[t]["balance"], "충당금잔액_비교단가(원)": fg[t]["balance"]}
        for k, s in S.items():
            r[f"{s['label']} 연비용(세대당,원)"] = s["nominal"][t]
            r[f"{s['label']} 누적PV(세대당,원)"] = s["cum_pv"][t]
        rows.append(r)
    return rows

