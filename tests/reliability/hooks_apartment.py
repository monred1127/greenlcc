"""신뢰성 채점용 hooks: 노후 공동주택 판정기(core/apartment.py, ui_apartment.page_apartment).
채점기(tools/reliability_score.py)가 불러 쓴다. 계약은 채점기 머리말 참고.
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APP = os.path.join(ROOT, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

from core import apartment as apt  # noqa: E402

BASE_YEAR = 2026
PY = 3.3058


def default_inputs():
    p = apt.default_inputs()
    p["base_year"] = BASE_YEAR            # 해가 바뀌어도 같은 결과가 나오게 고정
    return p


def run(inputs):
    """화면(page_apartment)과 같은 core.run_all 의 헤드라인 숫자."""
    R = apt.run_all(inputs)
    S, fc, fg, rb, rc = R["scenarios"], R["fund_current"], R["fund_guideline"], R["rebuild"], R["rechobi"]
    n = int(inputs["years"])
    out = {
        "fund_first_shortfall_t": float(fc["first_shortfall_t"] if fc["first_shortfall_t"] is not None else n + 1),
        "fund_deficit": fc["deficit"],
        "fund_required_rate": fc["required_rate"],
        "fund_levelized_rate": fc["levelized_rate"],
        "fund_total_outflow": fc["total_outflow"],
        "fund_guideline_deficit": fg["deficit"],
        "rebuild_proportional_rate": rb["proportional_rate"],
        "rebuild_rights_value": rb["rights_value"],
        "rebuild_contribution": rb["contribution"],
        "rebuild_new_units": float(rb["new_units"]),
        "rebuild_construction_cost_py": rb["construction"] / (rb["new_gfa"] / PY) / 1e4,
        "rebuild_sale_units": float(rb["sale_units"]),
        "rechobi_excess_per_member": rc["excess_per_member"],
        "rechobi_charge_avg": rc["charge_avg"],
        "rechobi_charge_hh": rc["charge_hh"],
        "best_index": float(apt.CASES.index(R["best"])),
    }
    for k in apt.CASES:
        out[f"npv_{k}"] = S[k]["npv_hh"]
        out[f"carbon_{k}"] = S[k]["carbon_t"]
        out[f"total_with_carbon_{k}"] = S[k]["total_with_carbon_hh"]
    return out


# ---------------------------------------------------------------- 무작위 입력
def _u(rng, a, b):
    return rng.uniform(a, b)


def _opt(rng, f, p_none=0.4):
    return None if rng.random() < p_none else f()


def random_inputs(rng):
    """화면 위젯이 허용하는 범위 전체(모서리 포함)에서 뽑는다. 위젯에 없는 코어 입력은 코어 검증 범위."""
    p = default_inputs()
    by = rng.choice([2024, 2025, 2026, 2027, 2030])
    p["base_year"] = by
    p["completion_year"] = rng.randint(1950, by)
    hh = rng.choice([10, 50, 200, 1000, 3000, 5000, rng.randint(10, 5000)])
    p["households"] = hh
    ua = rng.choice([20.0, 59.0, 84.0, 150.0, _u(rng, 20, 150)])
    p["unit_area"] = ua
    p["floors"] = rng.randint(1, 60)
    p["far_now"] = rng.choice([50.0, 400.0, _u(rng, 50, 400)])
    p["far_allowed"] = rng.choice([50.0, 600.0, _u(rng, 50, 600)])
    p["site_share"] = _u(rng, 1, 100)
    p["structure"] = rng.choice(["벽식", "라멘", "무량판"])
    p["gfa"] = _opt(rng, lambda: max(100.0, hh * ua * _u(rng, 1.0, 1.8)), 0.6)
    p["remaining_life"] = _opt(rng, lambda: rng.randint(0, 100), 0.5)
    p["chloride_pct"] = _opt(rng, lambda: _u(rng, 0.001, 0.3), 0.5)
    p["carbonation_mm"] = _opt(rng, lambda: _u(rng, 1, 60), 0.5)
    p["cover_mm"] = _opt(rng, lambda: _u(rng, 1, 80), 0.5)
    p["waterproof_last_year"] = _opt(rng, lambda: rng.randint(1980, by), 0.5)
    p["safety_grade"] = rng.choice([None, "A", "B", "C", "D", "E"])
    p["deterioration_on"] = rng.random() < 0.7
    p["fund_rate"] = rng.choice([0.0, 800.0, _u(rng, 0, 800)])
    p["fund_balance"] = rng.choice([0.0, 2e10, _u(rng, 0, 2e10)])
    p["fund_guideline"] = _opt(rng, lambda: _u(rng, 0, 1000), 0.5)
    p["years"] = rng.choice([10, 60, rng.randint(10, 60)])
    p["discount"] = rng.choice([-0.05, 0.30, _u(rng, -0.05, 0.30)])
    p["infl"] = rng.choice([-0.5, 1.0, _u(rng, -0.5, 1.0)]) if rng.random() < 0.2 else _u(rng, -0.02, 0.08)
    p["opex_growth"] = rng.choice([-0.5, 1.0, _u(rng, -0.5, 1.0)]) if rng.random() < 0.2 else _u(rng, -0.02, 0.08)
    p["mgmt_cost"] = _u(rng, 0, 50000)
    p["energy_cost"] = _u(rng, 0, 50000)
    p["rebuild_cost_py"] = rng.choice([800.0, 1300.0, _u(rng, 800, 1300)])
    p["sale_price_py"] = _u(rng, 0, 8000)
    p["member_price_py"] = _u(rng, 0, 8000)
    p["prior_value"] = _opt(rng, lambda: _u(rng, 1e6, 3e9), 0.5)
    p["land_price"] = _u(rng, 0, 3000)
    p["remodel_life_ext"] = rng.randint(0, 60)
    p["asset_gain_py"] = _u(rng, -1000, 3000)
    p["rebuild_years"] = rng.choice([0.0, 8.0, _u(rng, 0, 8)])
    p["rent_month"] = _u(rng, 0, 3e6)
    p["other_cost_pct"] = _u(rng, 0, 60)
    p["new_unit_area"] = _opt(rng, lambda: _u(rng, 20, 150), 0.6)
    p["remodel_cost_m2"] = _u(rng, 0, 4e6)
    p["extra_units"] = rng.choice([0, 500, rng.randint(0, 500)])
    p["remodel_years"] = rng.choice([0.0, 8.0, _u(rng, 0, 8)])
    p["remodel_other_pct"] = _u(rng, 0, 50)
    p["repair_cost_mult"] = _opt(rng, lambda: _u(rng, 0.5, 3.0), 0.6)
    p["repair_calib"] = _opt(rng, lambda: _u(rng, 0.5, 5.0), 0.6)
    p["premium_pct"] = _opt(rng, lambda: _u(rng, -99, 60), 0.4)
    p["remodel_premium_pct"] = _opt(rng, lambda: _u(rng, -99, 60), 0.4)
    p["rc_on"] = rng.random() < 0.7
    p["rc_start_value"] = _opt(rng, lambda: _u(rng, 0, 2e9), 0.5)
    p["rc_period_years"] = _opt(rng, lambda: _u(rng, 1, 10), 0.4)
    p["rc_normal_rate"] = _opt(rng, lambda: _u(rng, -0.5, 1.0), 0.5)
    p["rc_one_house"] = rng.random() < 0.4
    p["rc_holding_years"] = rng.randint(0, 40)
    p["special_on"] = rng.random() < 0.4
    p["far_legal_cap"] = _opt(rng, lambda: _u(rng, 100, 600), 0.4)
    p["far_special"] = _opt(rng, lambda: _u(rng, 100, 900), 0.5)
    p["far_avg"] = _opt(rng, lambda: _u(rng, 100, 400), 0.4)
    p["pc_low"] = _opt(rng, lambda: _u(rng, 0, 100), 0.4)
    p["pc_high"] = _opt(rng, lambda: _u(rng, 0, 100), 0.4)
    return p


def input_keys():
    return list(default_inputs().keys())


def invalid_inputs():
    base = default_inputs()
    bad = [dict(households=0), dict(years=0), dict(discount=-1.5), dict(far_now=0.0), dict(structure="초고층"),
           dict(safety_grade="Z"), dict(unit_area=-5.0), dict(pc_low=150.0), dict(years=500), dict(infl=20.0)]
    return [dict(base, **b) for b in bad]


# ---------------------------------------------------------------- 독립 손계산
def _items():
    """JSON 원본: 수선 항목(주기·수선율) + 출처별 단가 묶음(repair_unit_costs)을 id 로 합친다."""
    with open(os.path.join(APP, "data", "apartment_defaults.json"), encoding="utf-8") as f:
        d = json.load(f)
    cost = {}
    for g in d["repair_unit_costs"]:
        cost.update(g["values"])
    return [dict(it, unit_cost=cost[it["id"]]) for it in d["repair_items"]]


def _hand_outflow(gfa, years):
    """별표1 수선 항목(JSON 원단가, 배율 1, 물가 0, 신축 age 0): t 가 주기의 배수인 해에 수선율×단가×연면적. 부분수리는 전면교체 연도에 생략."""
    items = _items()
    out = [0.0] * (years + 1)
    for t in range(1, years + 1):
        due = {it["id"] for it in items if t % it["cycle"] == 0}
        for it in items:
            if it["id"] in due and not (it.get("superseded_by") in due):
                out[t] += it["rate"] * it["unit_cost"] * gfa
    return out


def _hand_fund(hh, ua, years, rate, bal0):
    gfa = hh * ua * 1.67
    out = _hand_outflow(gfa, years)
    excl = hh * ua
    bal, first, minb, cum, req = bal0, None, bal0, 0.0, 0.0
    for t in range(1, years + 1):
        cum += out[t]
        bal += rate * 12 * excl - out[t]
        if bal < 0 and first is None:
            first = t
        minb = min(minb, bal)
        req = max(req, (cum - bal0) / (12 * excl * t))
    return {"first": first if first is not None else years + 1, "deficit": max(0.0, -minb), "req": max(0.0, req),
            "total": sum(out), "out": out, "gfa": gfa}


def _case(**kw):
    p = default_inputs()
    p.update(kw)
    return p


def _factor():
    with open(os.path.join(APP, "data", "factors.json"), encoding="utf-8") as f:
        c = json.load(f)["co2"]["KR"]
    share = 0.296        # 전력 비중: 162.3 kWh/㎡·a 중 전기 48.0 (이왕제 외 2014)
    return share * c["electricity"] + (1 - share) * c["gas"]


def _rebuild_hand(hh, ua, far_now, far_to, cost_py, other_pct, sale_py, pc_rate=0.0):
    gfa = hh * ua * 1.67
    ratio = max(far_to / far_now, 1.0)
    new_units = max(hh, int(math.floor(hh * ratio + 1e-9)))
    sale_units = int(math.floor((new_units - hh) * (1 - pc_rate / 100) + 1e-9))
    new_gfa = gfa * ratio
    cost = cost_py * 1e4 * new_gfa / PY * (1 + other_pct / 100)
    general = sale_units * sale_py * 1e4 * ua / PY
    return {"new_units": new_units, "sale_units": sale_units, "new_gfa": new_gfa, "cost": cost, "general": general, "gfa": gfa}


def _hand_charge(x):
    """재초환 부과: 면제 8천만원 초과분에 5천만원 단위 10/20/30/40/50% (1.3/1.8/2.3/2.8억 구간)."""
    edges = [8e7, 1.3e8, 1.8e8, 2.3e8, 2.8e8]
    rates = [0.10, 0.20, 0.30, 0.40, 0.50]
    tot = 0.0
    for i, r in enumerate(rates):
        lo = edges[i]
        hi = edges[i + 1] if i + 1 < len(edges) else float("inf")
        if x > lo:
            tot += (min(x, hi) - lo) * r
    return tot


def oracle_cases():
    cases = []
    # 1~3. 충당금: 100세대·전용 60㎡, 신축, 물가 0, 단가 배율 1, 적립 30원/㎡·월, 잔액 0, 20년
    fk = dict(households=100, unit_area=60.0, completion_year=BASE_YEAR, years=20, fund_rate=30.0, fund_balance=0.0,
              infl=0.0, discount=0.0, repair_cost_mult=1.0, repair_calib=1.0, remaining_life=100)
    f = _hand_fund(100, 60.0, 20, 30.0, 0.0)
    how_f = "별표1 항목 JSON 원단가를 t%주기==0 인 해에 수선율×단가×연면적(100×60×1.67)으로 합산(부분수리는 전면교체 해 생략)하고, 잔액=적립×12×전용합−수선비를 해마다 누적"
    cases.append(dict(inputs=_case(**fk), output_key="fund_first_shortfall_t", expected=f["first"], rtol=0.01, how=how_f + "; 첫 음수 잔액 연차"))
    cases.append(dict(inputs=_case(**fk), output_key="fund_deficit", expected=f["deficit"], rtol=0.01, how=how_f + "; 최소 잔액의 음수분"))
    cases.append(dict(inputs=_case(**fk), output_key="fund_required_rate", expected=f["req"], rtol=0.01,
                      how=how_f + "; 필요 단가 = max_t 누적수선비/(12×전용합×t)"))
    # 4. 유지안 세대당 NPV(할인·물가·성장 0, 잔존가치 비율 1): Σ수선/세대수 + (관리+에너지)×세대 연면적×N − 신축공사비/㎡×세대 연면적
    area_hh = 100 * 60.0 * 1.67 / 100
    keep = f["total"] / 100 + (12000.0 + 14000.0) * area_hh * 20 - 900 * 1e4 / PY * area_hh
    cases.append(dict(inputs=_case(**fk, opex_growth=0.0), output_key="npv_keep", expected=keep, rtol=0.01,
                      how="NPV_keep = Σ수선비/세대수 + (관리비+에너지비)×세대 연면적(81㎡)×20년 − (평당 공사비×1e4/3.3058)×세대 연면적×1(잔여수명 100년이라 잔존비율 1)"))
    # 5. 유지안 탄소: 에너지비/130원·kWh × 연면적 × N × 배출계수(전력·가스 50:50)/1000
    ef = _factor()
    cases.append(dict(inputs=_case(**fk, opex_growth=0.0), output_key="carbon_keep", expected=14000.0 / 130 * 10020.0 * 20 * ef / 1000, rtol=0.01,
                      how="tCO2e = (에너지비 14000원/㎡/130원·kWh) × 연면적 10020㎡ × 20년 × (0.296×전력계수+0.704×가스계수)/1000 (factors.json KR)"))
    # 6. 재건축 3안 탄소: (철거 40 × 연면적 + 신축 500 × 신축연면적)/1000 + 운영(에너지 ×116.00/175.89, 준공 4년 후 16년)
    new_gfa = 10020.0 * 1.5
    rb = (40 * 10020.0 + 500 * new_gfa) / 1000 + 14000.0 / 130 * (116.00 / 175.89) * new_gfa * 16 * ef / 1000
    cases.append(dict(inputs=_case(**fk, opex_growth=0.0, rebuild_years=4.0), output_key="carbon_rebuild", expected=rb, rtol=0.01,
                      how="내재탄소 (40×8100 + 500×15030)/1000 + 운영탄소 14000/130×(116.00/175.89=0.6595)×15030×(20−4)년×ef/1000"))
    # 7~8. 분담금·비례율: 1000세대·59㎡, 용적률 200→300, 공사비 900만원/평, 기타 25%, 일반분양 3200만원/평, 종전평가 10억
    hand = _rebuild_hand(1000, 59.0, 200.0, 300.0, 900.0, 25.0, 3200.0)
    contrib = (hand["cost"] - hand["general"]) / 1000
    cases.append(dict(inputs=_case(prior_value=1e9), output_key="rebuild_contribution", expected=contrib, rtol=0.01,
                      how="분담금 = 조합원 분양가 − 권리가액 = (총사업비 − 일반분양수입)/세대수; 총사업비 = 900만원×1e4×(79650×1.5)/3.3058×1.25, 일반분양 = 500세대×3200만원×(59/3.3058)"))
    member = 2900.0 * 1e4 * 59.0 / PY
    prop = (1000 * member + hand["general"] - hand["cost"]) / (1000 * 1e9)
    cases.append(dict(inputs=_case(prior_value=1e9), output_key="rebuild_proportional_rate", expected=prop, rtol=0.01,
                      how="비례율 = (종후자산 − 총사업비)/종전자산 = (1000×조합원분양가 + 일반분양수입 − 총사업비)/(1000×10억)"))
    # 9. 특별법: 용적률 450%, 평균 200% 초과 구간 → 공공기여 55%, 일반분양 = floor(1250×0.45)
    cases.append(dict(inputs=_case(special_on=True, far_special=450.0), output_key="rebuild_sale_units", expected=math.floor(1250 * 0.45), rtol=0.01,
                      how="신축 세대수 1000×450/200=2250, 증가 1250세대, 증가분이 모두 평균 용적률(200%) 초과 구간이라 공공기여 pc_high 55% → 일반분양 floor(1250×0.45)"))
    # 10. 재초환: 개시 3억/세대, 8년 3%, 프리미엄 40%, 1세대1주택 12년 보유(감면 50%)
    h2 = _rebuild_hand(1000, 59.0, 200.0, 300.0, 900.0, 25.0, 3200.0)
    start, n, r = 3e8, 8, 0.03
    end_total = 1000 * member * 1.4 + h2["general"]
    excess = (end_total - (1000 * start * (1 + (1 + r) ** n - 1) + h2["cost"])) / 1000
    chg = _hand_charge(excess) * 0.5
    cases.append(dict(inputs=_case(prior_value=1e9, rc_start_value=3e8, rc_period_years=8, rc_normal_rate=0.03, premium_pct=40.0, rc_one_house=True, rc_holding_years=12),
                      output_key="rechobi_charge_hh", expected=chg, rtol=0.01,
                      how="초과이익/인 = [세대수×조합원분양가×1.4 + 일반분양수입 − (개시가액×세대수×1.03^8 + 총사업비)]/세대수; 부과 = 구간별 누진(면제 8천만원, 1.3/1.8/2.3/2.8억에서 10~50%); 12년 보유 감면 50%"))
    return cases


# ---------------------------------------------------------------- 외부 실측·문헌 대조
def benchmarks():
    """출처 확인한 공개 수치(2026-12-14 열람)와 같은 조건의 run() 결과. 실패한 것도 지우지 않는다."""
    d = apt.defaults()
    area = 1000 * 59.0 * d["area"]["gfa_per_exclusive"]
    out = []
    # 1. 신축 공동주택 건축 자재 투입 내재탄소: 27개 단지 평균 445,412 g-CO2/㎡(공동주택 동). 철거 가정분을 빼서 자재분만 비교
    r = run(_case(far_allowed=200.0, energy_cost=0.0))
    emb = (r["carbon_rebuild"] * 1000 - d["carbon"]["demolition_kg_m2"] * area) / area
    out.append(dict(label="신축 공동주택 내재탄소(자재 투입, kgCO2e/㎡)", model=emb, observed=445.4, tolerance=0.30,
                    source="최두성·전흥찬(2013) KIEAE 13(5):79-88, 27개 공동주택 단지 445,412 g-CO2/㎡ https://koreascience.kr/article/JAKO201301369228070.pdf"))
    # 2. 탄소가격: 2024년 1~8월 배출권 평균 9,167원/t (환경부 온실가스종합정보센터 2024 배출권거래제 운영결과보고서, 경향신문 인용)
    r = run(_case())
    price = (r["total_with_carbon_rebuild"] - r["npv_rebuild"]) / (r["carbon_rebuild"] / r["rebuild_new_units"])
    out.append(dict(label="탄소가격 가정(원/tCO2e) vs K-ETS 2024.1~8월 평균", model=price, observed=9167.0, tolerance=0.30,
                    source="경향신문 2025.4.9 (환경부 온실가스종합정보센터 2024 배출권거래제 운영결과보고서) https://www.khan.co.kr/article/202504090600111/amp"))
    # 3. 정비사업 공사비(만원/평). 관측 연도가 달라 건설공사비지수(한국건설기술연구원, 2020=100)로 2026년 7월 수준에 맞춘 값을 observed 로 쓰고 원래 값도 함께 기록한다.
    #    지수: 2023년 127.9, 2024년 130.1 (CERIK 2025-03호 https://www.cerik.re.kr/uploads/report/2976/ ), 2026년 7월 138.59 (CERIK 월간 건설시장동향 2026-09호 https://www.cerik.re.kr/uploads/report/3128/ )
    idx_now, idx23, idx24 = 138.59, 127.9, 130.1
    out.append(dict(label="재건축 공사비 기본값(만원/평) vs 하나감정평가법인 중동 분석 800(2024) → 2026.7 환산", model=r["rebuild_construction_cost_py"],
                    observed=800.0 * idx_now / idx24, observed_original=800.0, index_ratio=idx_now / idx24, tolerance=0.30,
                    source="세계일보 2024.11.28 박세준 '헌집 줄게, 새집 다오?' (하나감정평가법인) https://www.segye.com/newsView/20241128517529 ; 지수 https://www.cerik.re.kr/uploads/report/3128/"))
    out.append(dict(label="재건축 공사비 기본값(만원/평) vs 정비사업 2023 평균 687.5 → 2026.7 환산", model=r["rebuild_construction_cost_py"],
                    observed=687.5 * idx_now / idx23, observed_original=687.5, index_ratio=idx_now / idx23, tolerance=0.30,
                    source="시대신문 2024.6.13 김성아 (주거환경연구원, 2023년 평균 정비사업 공사비 3.3㎡당 687만5천원) https://www.sidae.com/article/2024061207004313048 ; 지수 https://www.cerik.re.kr/uploads/report/2976/"))    # 4. 에너지 원단위: 대전 지역난방 31개 단지 전용면적 기준 총 162.3 kWh/㎡·a. 모델: 에너지비/130원·kWh × (연면적/전용)
    q = _case(remaining_life=100)
    r = run(q)
    ef = _factor()
    kwh_excl = r["carbon_keep"] * 1000 / ef / (q["years"] * q["households"] * q["unit_area"])
    out.append(dict(label="공동주택 에너지 원단위(kWh/㎡·a, 전용면적 기준)", model=kwh_excl, observed=162.3, tolerance=0.30,
                    source="이왕제 외(2014) 설비공학논문집 26(10):474-480 https://doi.org/10.6110/KJACR.2014.26.10.474"))
    return out

# ---------------------------------------------------------------- 화면 조합
def _set(at, kind, key, value):
    getattr(at, kind)(key=key).set_value(value)


def ui_cases():
    def special(at):
        _set(at, "checkbox", "apt.sa", True)
        _set(at, "number_input", "apt.fa", 400.0)
        at.run()

    def degraded(at):
        _set(at, "selectbox", "apt.sg", "D")
        _set(at, "number_input", "apt.cl", 0.08)
        _set(at, "number_input", "apt.cb", 30.0)
        _set(at, "number_input", "apt.cv", 20.0)
        at.run()

    def frame(at):
        _set(at, "selectbox", "apt.st", "라멘")
        _set(at, "number_input", "apt.yr", 60)
        _set(at, "number_input", "apt.rl", 20)
        at.run()

    def holding(at):
        _set(at, "checkbox", "apt.rc1", True)
        at.run()                                  # 보유기간 입력은 체크 후에 활성화된다
        _set(at, "number_input", "apt.rch", 12)
        _set(at, "number_input", "apt.pp", 30.0)
        _set(at, "number_input", "apt.pv", 3e8)
        at.run()

    def gfa_and_fund(at):
        _set(at, "checkbox", "apt.gfa_on", True)
        _set(at, "number_input", "apt.fr", 120.0)
        _set(at, "number_input", "apt.fb", 0.0)
        _set(at, "number_input", "apt.wp", 2000)
        at.run()

    def no_rechobi(at):
        _set(at, "checkbox", "apt.rcon", False)
        _set(at, "checkbox", "apt.det", False)
        _set(at, "number_input", "apt.dr", 0.0)
        _set(at, "number_input", "apt.eu", 400)
        at.run()

    def invalid(at):
        _set(at, "number_input", "apt.fn", 50.0)
        _set(at, "number_input", "apt.if", -50.0)
        _set(at, "number_input", "apt.ry", 0.0)
        at.run()

    return [special, degraded, frame, holding, gfa_and_fund, no_rechobi, invalid]

