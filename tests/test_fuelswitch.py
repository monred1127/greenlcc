"""에너지비용 충격·연료전환 LCC (core/fuelswitch.py) 검증: COP 에너지 손계산, 교체 포함 NPV, 손익분기, 냉매 누설 탄소, 시나리오 배수.
실행: .venv\\Scripts\\python.exe tests\\test_fuelswitch.py
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import fuelswitch as fs  # noqa: E402

NORMAL = {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": 1.0}


def base():
    p = fs.default_inputs()
    p["area"] = 100.0
    p["loads"] = {"heat": 50.0, "cool": 10.0, "dhw": 20.0}
    p["discount"] = 0.04   # v4.7: 기본 할인율이 6.59%로 바뀌었으나 기존 손계산 시험은 4%로 고정
    p["peak_w_m2"] = 50.0  # 5 kW
    # v4.4: 기존 검증(손계산)은 '단일 평균 단가 + 계절 COP' 모드에서 그대로 유지한다. (실요금·월별 COP는 아래 신규 테스트에서 검증)
    p["price_mode"], p["cop_mode"], p["facility_won_per_kw"] = "flat", "seasonal", 0.0
    fs.apply_gwp_basis(p, "ar4")   # 기존 GWP(R410A 2088, R32 675)로 손계산 유지
    return p


def tar():
    """v4.4 실요금·월별 COP 모드(기본값) 입력. 공동주택 1000㎡."""
    p = fs.default_inputs()
    p["loads"] = {"heat": 50.0, "cool": 15.0, "dhw": 20.0}   # v4.7: 기본 부하·할인율이 문헌값으로 바뀌었으나 기존 손계산 시험은 v4.6 값으로 고정
    p["discount"] = 0.04
    return p


def test_cop_energy_hand_example():
    p = base()
    L = fs.loads_kwh(p)
    assert L == {"heat": 5000.0, "cool": 1000.0, "dhw": 2000.0}
    ehp = fs.get_system(p, "ehp")  # 난방 3.0, 급탕 2.5, 냉방 3.8
    en = fs.energy_by_fuel(ehp, L)
    assert abs(en["elec"] - (5000 / 3.0 + 2000 / 2.5 + 1000 / 3.8)) < 1e-9
    assert en["gas"] == 0.0
    r = fs.evaluate(p, "ehp", NORMAL)
    assert abs(r["energy_cost"] - en["elec"] * 150.0) < 1e-6
    gb = fs.energy_by_fuel(fs.get_system(p, "gas_boiler"), L)  # 가스 7000/0.92, 전기 1000/3.5
    assert abs(gb["gas"] - 7000 / 0.92) < 1e-9 and abs(gb["elec"] - 1000 / 3.5) < 1e-9
    hy = fs.energy_by_fuel(fs.get_system(p, "hybrid"), L)  # 난방 50% EHP(3.2)
    assert abs(hy["elec"] - (2500 / 3.2 + 1000 / 3.8)) < 1e-9 and abs(hy["gas"] - (2500 + 2000) / 0.92) < 1e-9


def test_npv_with_replacement_and_residual():
    # 설치비 100, 수명 10, 25년, 할인 0, 물가 0: 교체 10·20년차 = 200, 마지막 설치 20년차 잔여 5/10 -> 잔존 50
    repl, resid = fs.asset_pv(100.0, 10, 25, 0, 0.0, 0.0)
    assert abs(repl - 200.0) < 1e-9 and abs(resid - 50.0) < 1e-9
    # 할인 10%
    repl, resid = fs.asset_pv(100.0, 10, 25, 0, 0.10, 0.0)
    assert abs(repl - (100 / 1.1 ** 10 + 100 / 1.1 ** 20)) < 1e-9
    assert abs(resid - 50 / 1.1 ** 25) < 1e-9
    # 현재설비: 잔여수명 8, 수명 15, 20년 -> 8년차 교체 1회, 잔여 (8+15-20)/15
    repl, resid = fs.asset_pv(150.0, 15, 20, 8, 0.0, 0.0)
    assert abs(repl - 150.0) < 1e-9 and abs(resid - 150 * 3 / 15) < 1e-9
    # 분석기간보다 수명이 길면 교체 없음, 잔존가치만
    repl, resid = fs.asset_pv(100.0, 30, 20, 0, 0.0, 0.0)
    assert repl == 0.0 and abs(resid - 100 * 10 / 30) < 1e-9


def test_lcc_sum_consistent():
    p = base()
    r = fs.evaluate(p, "ehp", NORMAL)
    tot = r["capex_net"] + r["pv_energy"] + r["pv_maint"] + r["pv_repl"] - r["pv_resid"]
    assert abs(tot - r["lcc"]) < 1e-6
    assert abs(r["lcc_c"] - r["lcc"] - r["pv_carbon_cost"]) < 1e-6
    # 가격배수 1이면 lcc_at 이 evaluate 와 같다
    assert abs(fs.lcc_at(r, {}, carbon=False) - r["lcc"]) < 1e-6


def test_refrigerant_leak_carbon():
    p = base()
    ehp = fs.get_system(p, "ehp")  # 0.35 kg/kW, 4%, GWP 2088, 5 kW
    t = fs.refrigerant_leak_t(ehp, 5.0)
    assert abs(t - 5.0 * 0.35 * 0.04 * 2088 / 1000.0) < 1e-12  # 0.14616
    r = fs.evaluate(p, "ehp", NORMAL)
    assert abs(r["ref_carbon_t"] - 0.14616) < 1e-9
    assert abs(r["carbon_t"] - (r["op_carbon_t"] + r["ref_carbon_t"])) < 1e-12
    assert fs.evaluate(p, "elec_boiler", NORMAL)["ref_carbon_t"] > 0
    p["systems"][2]["gwp"] = 0.0
    assert fs.evaluate(p, "ehp", NORMAL)["ref_carbon_t"] == 0.0


def test_scenario_multipliers():
    p = base()
    lng = next(s for s in p["scenarios"] if s["id"] == "lng_shock")
    heat = next(s for s in p["scenarios"] if s["id"] == "heatwave")
    n0 = fs.evaluate(p, "gas_boiler", NORMAL)
    n1 = fs.evaluate(p, "gas_boiler", lng)
    assert abs(n1["energy_cost_by_fuel"]["gas"] - 1.5 * n0["energy_cost_by_fuel"]["gas"]) < 1e-6
    assert abs(n1["energy_cost_by_fuel"]["elec"] - 1.2 * n0["energy_cost_by_fuel"]["elec"]) < 1e-6
    h = fs.evaluate(p, "gas_boiler", heat)  # 냉방부하 +30%: 냉방 전기만 증가
    assert abs(h["energy_kwh"]["elec"] - 1.3 * n0["energy_kwh"]["elec"]) < 1e-9
    assert h["energy_kwh"]["gas"] == n0["energy_kwh"]["gas"]
    assert [s["id"] for s in p["scenarios"]][:3] == ["normal", "lng_shock", "heatwave"]


def test_subsidy_and_payback():
    p = base()
    g = fs.evaluate(p, "ehp", NORMAL)["capex_gross"]
    p["subsidy_pct"], p["subsidy_won"] = 30.0, 100000.0
    r = fs.evaluate(p, "ehp", NORMAL)
    assert abs(r["subsidy"] - (0.3 * g + 100000.0)) < 1e-6 and abs(r["capex_net"] - (g - r["subsidy"])) < 1e-6
    assert fs.evaluate(p, "gas_boiler", NORMAL)["subsidy"] == 0.0
    cur = fs.evaluate(p, "gas_boiler", NORMAL, "current")
    assert cur["capex_net"] == 0.0
    pb = fs.payback_years(r, cur)
    assert pb is None or abs(pb - r["capex_net"] / (cur["annual_cost"] - r["annual_cost"])) < 1e-9


def test_breakeven_gas_price_favours_heat_pump():
    p = base()
    m = fs.breakeven_map(p, "ehp")
    z = m["dlcc"]
    ie = m["elec_pct"].index(0)
    # 가스가격이 오를수록 ΔLCC(후보-현재)는 감소 = 히트펌프 유리
    row = z[ie]
    assert all(row[i + 1] < row[i] for i in range(len(row) - 1))
    # 전기가격이 오를수록 ΔLCC 증가
    col = [z[i][m["gas_pct"].index(0)] for i in range(len(z))]
    assert all(col[i + 1] > col[i] for i in range(len(col) - 1))
    b = fs.breakeven_gas(p, "ehp")
    assert b is not None and b["price_ratio"] > 0
    cur = fs.evaluate(p, "gas_boiler", NORMAL, "current")
    cand = fs.evaluate(p, "ehp", NORMAL)
    d = fs.lcc_at(cand, {"gas": b["gas_mult"]}) - fs.lcc_at(cur, {"gas": b["gas_mult"]})
    assert abs(d) < 1e-3  # 손익분기에서 ΔLCC = 0
    # 가스가격이 손익분기보다 높으면 EHP 유리, 낮으면 불리
    assert fs.lcc_at(cand, {"gas": b["gas_mult"] * 1.2}) < fs.lcc_at(cur, {"gas": b["gas_mult"] * 1.2})
    assert fs.lcc_at(cand, {"gas": b["gas_mult"] * 0.8}) > fs.lcc_at(cur, {"gas": b["gas_mult"] * 0.8})


def test_run_all_ranking_and_csv_rows():
    p = base()
    rows = fs.run_all(p)
    assert len(rows) == 3 * (1 + len(p["candidates"]))
    for sid in ("normal", "lng_shock", "heatwave"):
        rk = sorted(e["rank"] for e in rows if e["scenario_id"] == sid)
        assert rk == list(range(1, len(rk) + 1))
    assert len(fs.table_rows(rows)) == len(rows)
    # 현재설비는 payback None, 후보는 0 이상 또는 None
    assert all(e["payback"] is None for e in rows if e["role"] == "current")


def test_emission_factors_from_factors_json():
    ef = fs.emission_factors()
    assert 0.3 < ef["elec"] < 0.6 and abs(ef["gas"] - 0.202 * 39.4 / 43.6) < 1e-9   # v4.7: LHV 배출계수를 총발열량 kWh 기준으로 환산(도시가스 43.6/39.4 MJ/N㎥)


# ----------------------------------------------------------------- v4.4 신규 계산 검증
def test_v44_month_weights_and_climate():
    p = tar()
    W = p["weights"]
    for k in ("heat", "cool", "dhw"):
        assert abs(sum(W[k]) - 1.0) < 1e-9 and len(W[k]) == 12
    assert W["heat"][0] > W["heat"][6] and W["heat"][6] < 1e-6      # 겨울(1월)≫여름(7월) 난방
    assert W["cool"][7] > W["cool"][0] and W["cool"][0] < 1e-6      # 8월 냉방, 1월 냉방 없음
    assert 20 < p["climate"]["tm"][7] < 30 and p["climate"]["tm"][0] < 3   # 서울 8월 더움 / 1월 추움
    assert abs(sum(fs.weights_from_monthly([1, 1, 2, 0] + [0] * 8)) - 1) < 1e-12


def test_v44_cop_curve():
    c = fs.v44()["cop_curves"]["ashp"]
    assert abs(fs.ashp_cop(7.0) - c["cop_hi"]) < 1e-9                      # 7℃ 정격점
    assert abs(fs.ashp_cop(-7.0) - c["cop_lo"] * c["defrost_factor"]) < 1e-9   # -7℃: 정격점×제상 감소
    mid = (c["cop_hi"] + c["cop_lo"]) / 2                                   # 0℃ = 선형보간 중간값(<5℃ 제상 감소)
    assert abs(fs.ashp_cop(0.0) - mid * c["defrost_factor"]) < 1e-9
    assert fs.ashp_cop(-3) < fs.ashp_cop(4) < fs.ashp_cop(7) <= fs.ashp_cop(15) <= c["cop_max"]
    assert fs.ashp_cop(30) == c["cop_max"] and fs.ashp_cop(-60) == c["cop_min"] * c["defrost_factor"]
    # 지열은 거의 일정(±5%), 냉방 COP는 외기온이 높을수록 낮음
    assert max(fs.gshp_factor(t) for t in range(-10, 35)) <= 1.05 and min(fs.gshp_factor(t) for t in range(-10, 35)) >= 0.95
    assert fs.chiller_factor(20) > fs.chiller_factor(35)


def test_v44_monthly_cop_energy_consistency():
    p = tar()
    ehp = fs.get_system(p, "ehp")
    C = fs.monthly_cops(p, ehp)
    assert C["heat"][0] < C["heat"][4]            # 1월 COP < 5월 COP (겨울 저하)
    L = fs.loads_kwh(p)
    en = fs.energy_monthly(p, ehp, L)
    hand = sum(L["heat"] * p["weights"]["heat"][m] / C["heat"][m] + L["dhw"] * p["weights"]["dhw"][m] / C["dhw"][m]
               + L["cool"] * p["weights"]["cool"][m] / C["cool"][m] for m in range(12))
    assert abs(sum(en["elec"]) - hand) < 1e-6 and sum(en["gas"]) == 0.0
    # 급탕·냉방은 부하가중 계절 COP가 입력 계절 COP와 같도록 정규화
    assert abs(fs.seasonal_cop(p, ehp, "dhw") - ehp["dhw_eff"]) < 1e-9
    assert abs(fs.seasonal_cop(p, ehp, "cool") - ehp["cool_eff"]) < 1e-9
    # 계절 모드에서는 월별 합계 = 기존 연간 식
    p["cop_mode"] = "seasonal"
    en2 = fs.energy_monthly(p, ehp, L)
    assert abs(sum(en2["elec"]) - fs.energy_by_fuel(ehp, L)["elec"]) < 1e-6
    # 지열은 공기열보다 겨울 COP 저하가 작다
    g = fs.monthly_cops(tar(), fs.get_system(p, "geo_hp"))
    assert max(g["heat"]) / min(g["heat"]) < 1.12


def test_v44_resi_tariff_hand():
    p = tar()
    p["area"], p["non_hvac_kwh_hh_month"], p["gross_area_per_hh"] = 100.0, 200.0, 100.0   # 1세대
    assert fs.households(p) == 1
    # 비냉난방 200 kWh/월 + 설비 100 kWh/월. 기타계절 300kWh: 910/1600 기본, 구간 200/400
    f_other = lambda k: (1600 + 200 * (120 + 14) + (k - 200) * (214.6 + 14)) if k > 200 else 910 + k * 134
    f_sum = lambda k: 910 + k * 134                           # 하계(7~8월) 1구간 300kWh까지
    want = (10 * (f_other(300) - f_other(200)) + 2 * (f_sum(300) - f_sum(200))) * 1.127
    got = fs.elec_bill(p, [100.0] * 12, 0.0)
    assert abs(got - want) < 1e-6, (got, want)
    assert fs.elec_bill(p, [0.0] * 12, 0.0) == 0.0
    # 사용량이 많을수록 평균단가(누진) 상승
    big = fs.elec_bill(p, [400.0] * 12, 0.0) / (400.0 * 12)
    small = fs.elec_bill(p, [50.0] * 12, 0.0) / (50.0 * 12)
    assert big > small


def test_v44_general_gap_tariff_hand():
    p = fs.default_inputs("office")
    assert p["elec_tariff_key"] == "general_gap1_low"
    e = 100.0 * (3 * (132.4 + 14) + 5 * (91.9 + 14) + 4 * (119.0 + 14))      # 계절: 하 6~8(3개월), 춘추 3·4·5·9·10(5), 동 11~2(4)
    want = (e + 6160 * 10.0 * 12) * 1.127
    assert abs(fs.elec_bill(p, [100.0] * 12, 10.0) - want) < 1e-6
    p["include_vat"] = False
    assert abs(fs.elec_bill(p, [100.0] * 12, 10.0) - (e + 6160 * 120) * 1.027) < 1e-6


def test_v44_gas_and_district_bills():
    p = tar()
    p["area"], p["gross_area_per_hh"] = 100.0, 100.0
    q = [100.0] * 12
    want = (1200 * 3.6 * 22.5268 + 1250 * 12) * 1.1
    assert abs(fs.gas_bill(p, q) - want) < 1e-6 and fs.gas_bill(p, [0.0] * 12) == 0.0
    # 지역난방: 기본요금 52.40원/㎡·월 × 100㎡ × 12 + 계절별 사용요금(원/Mcal), Mcal = kWh/1.163
    dh = [0.0] * 12
    dh[0], dh[4], dh[6] = 1163.0, 1163.0, 1163.0         # 1월(동절기), 5월(춘추), 7월(하절기): 각 1000 Mcal
    want = (1000 * (115.59 + 110.04 + 99.02) + 52.40 * 100 * 12) * 1.1
    assert abs(fs.district_bill(p, dh) - want) < 1e-6
    p["district_season"] = "flat"
    assert abs(fs.district_bill(p, dh) - (3000 * 112.32 + 52.40 * 1200) * 1.1) < 1e-6
    p["building_type"] = "office"
    assert abs(fs.district_bill(p, [10.0] * 12) - 120 * 95.0 * 1.1) < 1e-6


def test_v44_tariff_mode_evaluate_and_price_mult():
    p = tar()
    r = fs.evaluate(p, "ehp", NORMAL)
    assert r["energy_cost"] > 0 and abs(r["energy_cost"] - r["energy_cost_by_fuel"]["elec"]) < 1e-6
    # 전기 가격 배수는 전기 요금에 선형
    q = fs.set_lever(p, "elec", 1.3)
    r2 = fs.evaluate(q, "ehp", NORMAL)
    assert abs(r2["energy_cost"] - 1.3 * r["energy_cost"]) < 1e-6
    # lcc_at 은 전역 배수·시나리오 배수 모두에 대해 evaluate와 일치
    lng = next(s for s in p["scenarios"] if s["id"] == "lng_shock")
    rl = fs.evaluate(p, "gas_boiler", lng)
    assert abs(fs.lcc_at(rl, {"gas": 1.5, "elec": 1.2, "district": 1.3}, carbon=False) - rl["lcc"]) < 1e-3
    # 누진제: 전기 난방(전기보일러)은 평균 단가가 평균 가전 수준보다 훨씬 높다
    eb = fs.effective_prices(p, fs.get_system(p, "elec_boiler"), fs.loads_kwh(p))["elec"]
    assert eb > 250


def test_v44_facility_charge_and_peak():
    p = tar()
    kw = fs.capacity_kw(p)
    ehp = fs.get_system(p, "ehp")
    c = fs.v44()["cop_curves"]["ashp"]
    # 난방 -7℃ 설계점이 피크: 곡선 모양을 계절 COP(heat_eff)로 정규화한 설계 COP (v4.5)
    import numpy as np
    shape = np.array([fs.ashp_cop(x) for x in p["climate"]["tm"]]); w = np.array(p["weights"]["heat"])
    scop = w.sum() / (w / shape).sum()
    assert abs(fs.elec_peak_kw(p, ehp) - kw / (c["cop_lo"] * c["defrost_factor"] * ehp["heat_eff"] / scop)) < 1e-9
    cur_pk = fs.elec_peak_kw(p, fs.get_system(p, "gas_boiler"))
    assert abs(cur_pk - kw / 3.5) < 1e-9                                                     # 가스보일러는 냉방 전력만
    r = fs.evaluate(p, "ehp", NORMAL)
    want = (fs.elec_peak_kw(p, ehp) - cur_pk) * p["facility_won_per_kw"]
    assert want > 0 and abs(r["facility"] - want) < 1e-6
    assert abs(r["capex_net"] - (r["capex_gross"] - r["subsidy"] + want)) < 1e-6
    assert fs.evaluate(p, "gas_boiler", NORMAL, "current")["facility"] == 0.0
    # 전기 피크가 더 작은 후보(지열)는 증설분이 0일 수 있음 -> 음수 방지
    assert fs.evaluate(p, "geo_hp", NORMAL)["facility"] >= 0.0


def test_v44_gwp_basis():
    p = tar()
    assert fs.get_system(p, "ehp")["gwp"] == 1923.5 and fs.get_system(p, "gas_boiler")["gwp"] == 677.0   # AR5
    fs.apply_gwp_basis(p, "ar6")
    assert fs.get_system(p, "ehp")["gwp"] == 2256.0 and fs.get_system(p, "gas_boiler")["gwp"] == 771.0
    fs.apply_gwp_basis(p, "ar4")
    assert fs.get_system(p, "ehp")["gwp"] == 2088.0
    # 누설률 배수는 냉매 탄소에 선형
    a = fs.evaluate(p, "ehp", NORMAL)["ref_carbon_t"]
    assert abs(fs.evaluate(fs.set_lever(p, "leak", 2.0), "ehp", NORMAL)["ref_carbon_t"] - 2 * a) < 1e-12


def test_v44_baseline_hook():
    import numpy as np
    qh, qc = np.array([100.0, 80, 40, 10, 0, 0, 0, 0, 0, 10, 40, 90]), np.array([0, 0, 0, 0, 10, 30, 60, 60, 20, 0, 0, 0.0])
    dg = np.full(12, 10.0)
    res = {"monthly": {"QH": qh, "QC": qc, "dhw_g": dg, "dhw_e": np.zeros(12), "dhw_dh": np.zeros(12)},
           "annual": {}, "site_kwh": 5000.0, "eui": 50.0}      # 연면적 100㎡
    b = fs.loads_from_baseline(res)
    assert abs(b["area"] - 100.0) < 1e-9 and abs(b["loads"]["heat"] - qh.sum() / 100) < 1e-9
    assert abs(b["loads"]["dhw"] - 120 * 0.92 / 100) < 1e-9
    p = fs.apply_baseline(tar(), b)
    assert p["area"] == 100.0 and abs(p["weights"]["heat"][0] - 100 / qh.sum()) < 1e-12 and p["load_source"].startswith("GreenLCC")
    assert fs.loads_from_baseline({}) is None


def test_v44_sensitivity_and_monte_carlo():
    p = tar()
    s = fs.sensitivity(p)
    assert [r["lever"] for r in s["rows"]] == list(fs.LEVERS) and s["base"][0][1] <= s["base"][1][1]
    gas = next(r for r in s["rows"] if r["lever"] == "gas")
    assert gas["dlcc_high"] < gas["dlcc_low"]                  # 가스가격이 오를수록 전환 유리
    # 가스가격이 크게 오르면 1위가 바뀐다 (순위 변화 감지)
    hi = fs.rank_normal(fs.set_lever(p, "gas", 3.0))[0][0]
    assert hi != s["base"][0][0] or s["base"][0][0] != "gas_boiler"
    m = fs.monte_carlo(p, n=40, seed=3)
    assert abs(sum(m["win_share"].values()) - 1.0) < 1e-9 and 0.0 <= m["p_switch_better"] <= 1.0
    assert m == fs.monte_carlo(p, n=40, seed=3)                # 재현성
    lo, md, hi_ = m["lcc_pct"][p["current"]]
    assert lo <= md <= hi_


def test_v44_sources_recorded():
    V = fs.v44()
    for k in ("gas", "district", "facility_charge", "gwp", "leak", "emission_source"):
        assert V[k].get("source") or V[k].get("residential", {}).get("source") or V[k].get("checked")
    info = fs.emission_info()
    assert "0.4173" in info["source"] and info["factors"]["elec"] == 0.4173


# ----------------------------------------------------------------- v4.5 검토 추가 테스트
def test_v45_ashp_heat_eff_is_live_in_monthly_mode():
    """월별 모드에서 EHP 난방 COP 입력(heat_eff)이 무시되던 문제: 부하가중 계절 COP가 입력값이 되어야 한다."""
    p = tar()
    ehp = fs.get_system(p, "ehp")
    assert abs(fs.seasonal_cop(p, ehp, "heat") - ehp["heat_eff"]) < 1e-9
    e0 = sum(fs.energy_monthly(p, ehp, fs.loads_kwh(p))["elec"])
    ehp["heat_eff"] = 4.0
    assert abs(fs.seasonal_cop(p, ehp, "heat") - 4.0) < 1e-9
    assert sum(fs.energy_monthly(p, ehp, fs.loads_kwh(p))["elec"]) < e0
    # COP 배수(cop_scale)도 계절 COP에 그대로 반영
    q = fs.set_lever(p, "cop", 0.9)
    assert abs(fs.seasonal_cop(q, ehp, "heat") - 4.0 * 0.9) < 1e-9
    # 겨울 COP < 봄 COP 모양은 유지
    C = fs.monthly_cops(p, ehp)["heat"]
    assert C[0] < C[4]


def test_v45_hybrid_share_none_and_peak_sum():
    p = tar()
    hy = fs.get_system(p, "hybrid")
    hy["hybrid_share"] = None
    assert fs.monthly_cops(p, hy)["heat"][0] == hy["heat_eff"]       # 예외 없이 공유 0 처리
    assert sum(fs.energy_monthly(p, hy, fs.loads_kwh(p))["gas"]) > 0
    # 전기 난방 + 전기 보조열원이 함께 있으면 두 전기 피크는 합산(동시 운전)
    s = dict(fs.get_system(p, "ehp"), hybrid_fuel="elec", hybrid_share=0.4, cool_fuel="gas", cool_eff=0.9)
    kw = fs.capacity_kw(p)
    p["cop_mode"] = "seasonal"
    want = kw * 0.6 / (s["heat_eff"] * 1.0) + kw * 0.4 / s["hybrid_eff"]
    assert abs(fs.elec_peak_kw(p, s) - want) < 1e-9


def test_v45_resi_tiers_per_household_not_whole_building():
    """누진제는 세대 단위: 같은 세대당 사용량이면 세대수가 10배일 때 요금도 정확히 10배, 건물 합산 kWh로 구간을 잡지 않는다."""
    p1, p10 = tar(), tar()
    p1["area"], p10["area"] = 100.0, 1000.0
    assert fs.households(p1) == 1 and fs.households(p10) == 10
    b1 = fs.elec_bill(p1, [300.0] * 12, 0.0)
    b10 = fs.elec_bill(p10, [3000.0] * 12, 0.0)
    s1, s10 = fs.elec_bill(p1, [100.0] * 12, 0.0), fs.elec_bill(p10, [1000.0] * 12, 0.0)
    assert abs(s10 - 10 * s1) < 1e-6
    assert abs(b10 - 10 * b1) < 1e-6
    # 건물 합산(3250+250*10 kWh)으로 구간을 잡았다면 훨씬 비쌌을 것
    t = fs.tariff.tariff_data("KR")["electricity"]["residential_low"]
    whole = sum(fs.tariff.kr_resi_month(t, 250 * 10 + 1000, m) - fs.tariff.kr_resi_month(t, 250 * 10, m) for m in range(12)) * 1.127
    assert whole > 1.3 * s10


def test_v45_breakeven_price_ratio_uses_effective_prices():
    p = tar()
    b = fs.breakeven_gas(p, "ehp")
    cur, cand = fs.base_evals(p, "ehp")
    pg = cur["energy_cost_by_fuel"]["gas"] / cur["energy_kwh"]["gas"]
    pe = cand["energy_cost_by_fuel"]["elec"] / cand["energy_kwh"]["elec"]
    assert abs(b["base_price_ratio"] - pg / pe) < 1e-12 and abs(b["price_ratio"] - b["gas_mult"] * pg / pe) < 1e-12
    assert pe > p["prices"]["elec"]            # 누진·세금 포함 실효 전기단가는 평균 단가 입력(150)보다 높음
    b2 = fs.breakeven_gas(p, "ehp", 1.2, evals=(cur, cand))
    assert abs(b2["price_ratio"] - b2["gas_mult"] * pg / (1.2 * pe)) < 1e-12
    # 평균 단가 모드에서는 입력 단가 비율과 같다
    q = base()
    bq = fs.breakeven_gas(q, "ehp")
    assert abs(bq["base_price_ratio"] - q["prices"]["gas"] / q["prices"]["elec"]) < 1e-12


def test_v45_edge_inputs():
    for years in (1, 2, 30):
        for disc in (0.0, 0.04):
            p = tar()
            p["years"], p["discount"] = years, disc
            rows = fs.run_all(p)
            for e in rows:
                for k in ("lcc", "lcc_c", "capex_net", "pv_repl", "pv_resid", "annual_cost"):
                    assert e[k] == e[k] and abs(e[k]) < 1e13, (years, disc, e["id"], k)
                assert e["pv_resid"] >= 0 and e["pv_repl"] >= 0
    p = tar()
    p["area"] = 1.0   # 아주 작은 면적
    rows = fs.run_all(p)
    assert all(e["lcc_c"] == e["lcc_c"] for e in rows)
    p["area"] = 0.0
    rows = fs.run_all(p)
    assert all(e["lcc_c"] == e["lcc_c"] and e["energy_cost"] == 0.0 for e in rows)
    p["loads"] = {"heat": 0.0, "cool": 0.0, "dhw": 0.0}
    p["area"] = 1000.0
    fs.breakeven_gas(p, "ehp")          # 부하 0이어도 예외 없음
    assert all(e["energy_cost"] == 0.0 for e in fs.run_all(p))


def test_v45_set_lever_does_not_mutate_and_mc_seed():
    import copy
    p = tar()
    snap = copy.deepcopy(p)
    for name in fs.LEVERS + ("leak",):
        fs.set_lever(p, name, 1.37)
    assert p == snap                                       # 얕은 복사 최적화가 원본을 바꾸지 않음
    m1, m2 = fs.monte_carlo(p, n=30, seed=11), fs.monte_carlo(p, n=30, seed=11)
    assert m1 == m2 and p == snap
    assert fs.monte_carlo(p, n=30, seed=12) != m1


def test_v45_district_mcal_and_gas_mj():
    """지역난방 Mcal 환산(1 Mcal=1.163 kWh), 가스 MJ 환산(1 kWh=3.6 MJ)이 JSON 값과 같은 단위인지."""
    V = fs.v44()
    assert abs(V["district"]["residential"]["kwh_per_mcal"] * V["district"]["residential"]["mcal_per_kwh"] - 1.0) < 1e-3
    assert abs(V["district"]["residential"]["kwh_per_mcal"] - 4.186 / 3.6) < 2e-3
    assert V["gas"]["mj_per_kwh"] == 3.6


# ----------------------------------------------------------------- v4.6 심층 검토 추가 테스트
def test_v46_r1_gshp_heat_cop_is_seasonal_input():
    """지열 난방 COP(heat_eff)도 공기열·급탕·냉방처럼 부하가중 계절 COP가 입력값이어야 한다(곡선은 모양만)."""
    p = tar()
    geo = fs.get_system(p, "geo_hp")
    assert abs(fs.seasonal_cop(p, geo, "heat") - geo["heat_eff"]) < 1e-9
    q = fs.set_lever(p, "cop", 0.9)
    assert abs(fs.seasonal_cop(q, geo, "heat") - geo["heat_eff"] * 0.9) < 1e-9
    # 전기저항(COP<=1.5)은 COP 배수 대상이 아니다
    geo2 = dict(geo, heat_eff=1.0)
    assert abs(fs.seasonal_cop(q, geo2, "heat") - 1.0) < 1e-9


def _real_base_res(dhw_type="gas", dhw_eff=0.9):
    """design.simulate() 가 실제로 돌려주는 구조(annual/geo/thermal/monthly[한글 용도명]/key)를 흉내낸 결과."""
    n = 12
    res = {"annual": {"site_kwh": 120000.0, "eui": 120.0}, "geo": {"gfa": 1000.0},
           "thermal": {"heat_kwh": 45000.0, "cool_kwh": 12000.0},
           "key": {"dhw_type": dhw_type, "dhw_eff": dhw_eff},
           "monthly": {"냉방": [1.0] * n, "급탕(가스)": [10.0] * n, "급탕(전기)": [0.0] * n, "급탕(지역난방)": [0.0] * n}}
    if dhw_type != "gas":
        res["monthly"]["급탕(가스)"], res["monthly"]["급탕(전기)"] = [0.0] * n, [10.0] * n
    return res


def test_v46_r1_baseline_hook_real_design_result():
    """GreenLCC 기준안 해석 결과(design.simulate 반환 구조)에서 부하를 읽어야 한다. (v4.5까지는 항상 None 이라 기능이 죽어 있었음)"""
    b = fs.loads_from_baseline(_real_base_res("gas", 0.9))
    assert b is not None and abs(b["area"] - 1000.0) < 1e-9
    assert abs(b["loads"]["heat"] - 45.0) < 1e-9 and abs(b["loads"]["cool"] - 12.0) < 1e-9
    assert abs(b["loads"]["dhw"] - 120 * 0.9 / 1000.0) < 1e-9          # 가스 급탕: 해석에 쓴 효율(0.9)로 열부하 환산
    be = fs.loads_from_baseline(_real_base_res("hp", 2.5))
    assert abs(be["loads"]["dhw"] - 120 * 2.5 / 1000.0) < 1e-9         # 전기(히트펌프) 급탕: 입력 COP 로 환산
    p = fs.apply_baseline(tar(), b)
    assert p["area"] == 1000.0 and p["loads"]["heat"] == 45.0
    assert abs(sum(p["weights"]["heat"]) - 1.0) < 1e-12 and abs(sum(p["weights"]["dhw"]) - 1.0) < 1e-12   # 월별 난방·냉방 분포는 없으니 기후 기반 유지
    assert p["weights"]["heat"][0] > p["weights"]["heat"][6]


def test_v46_r2_headline_hand_numbers():
    """헤드라인 수치 손계산: (1) 공동주택 1000㎡ 가스보일러 연 도시가스 요금(원), (2) EHP 단순 LCC(할인·상승률 0, 요금 평균단가)."""
    p = tar()                                                   # 공동주택 1000㎡, 부하 50/15/20 kWh_th/㎡·yr, 세대수 10
    r = fs.evaluate(p, "gas_boiler", NORMAL, "current")
    gas_kwh = (50.0 + 20.0) * 1000.0 / 0.92                    # 난방+급탕 열부하 70,000 kWh_th ÷ 0.92
    assert abs(r["energy_kwh"]["gas"] - gas_kwh) < 1e-6
    want = (gas_kwh * 3.6 * 22.5268 + 1250.0 * 12 * 10) * 1.1  # kWh→MJ 3.6, 기본요금 세대당 1,250원/월, 부가세 10%
    assert abs(r["energy_cost_by_fuel"]["gas"] - want) < 1e-6
    # (2) EHP: 면적 100㎡, 피크 50 W/㎡ -> 5 kW, 설치비 90만원/kW = 450만원, 유지보수 2.5%/년, 수명 15, 20년, 할인 0
    q = base()
    q["years"], q["discount"], q["infl"], q["energy_esc"], q["carbon_price"] = 20, 0.0, 0.0, 0.0, 0.0
    e = fs.evaluate(q, "ehp", NORMAL)
    capex = 5.0 * 900000.0
    elec = (5000 / 3.0 + 2000 / 2.5 + 1000 / 3.8) * 150.0     # 연 전력비
    maint = capex * 0.025
    lcc = capex + 20 * (elec + maint) + capex - capex * (15 + 15 - 20) / 15      # 15년차 교체 + 잔존(10/15)
    assert abs(e["lcc"] - lcc) < 1e-6, (e["lcc"], lcc)
    assert abs(e["annual_cost"] - (elec + maint)) < 1e-6 and abs(e["kw"] - 5.0) < 1e-12


def test_v46_r2_area_and_unit_scaling():
    """면적을 k배 하면 부하·용량·비용이 정확히 k배(세대수가 정수로 유지되는 범위), 탄소(t)·냉매(t) 단위가 kg→t 로 환산."""
    a, b = tar(), tar()
    a["area"], b["area"] = 1000.0, 3000.0
    ra, rb = fs.evaluate(a, "ehp", NORMAL), fs.evaluate(b, "ehp", NORMAL)
    assert abs(rb["capex_gross"] - 3 * ra["capex_gross"]) < 1e-6 and abs(rb["energy_kwh"]["elec"] - 3 * ra["energy_kwh"]["elec"]) < 1e-6
    assert abs(rb["energy_cost"] - 3 * ra["energy_cost"]) < 1e-6 * ra["energy_cost"]
    assert abs(ra["op_carbon_t"] - ra["energy_kwh"]["elec"] * fs.emission_factors()["elec"] / 1000.0) < 1e-9
    ehp = fs.get_system(a, "ehp")
    assert abs(ra["ref_carbon_t"] - 60.0 * ehp["charge_kg_per_kw"] * ehp["leak_pct"] / 100 * ehp["gwp"] / 1000.0) < 1e-9
    # 탄소비용: 원/tCO2e × t × 연금계수
    af = fs.economics.annuity_factor(a["discount"], a["carbon_esc"], a["years"])
    assert abs(ra["pv_carbon_cost"] - ra["carbon_t"] * a["carbon_price"] * af) < 1e-6


def _raises(exc, fn):
    try:
        fn()
    except exc:
        return True
    return False


def test_v46_r3_invalid_inputs_raise_value_error_not_zerodivision():
    """도메인 밖 입력(효율/COP<=0, 할인율<=-100%, 분석기간<1, 음수 면적·부하)은 명확한 ValueError."""
    def mod(**kw):
        p = tar()
        for k, v in kw.items():
            p[k] = v
        return p
    assert _raises(ValueError, lambda: fs.evaluate(mod(discount=-1.0), "ehp", NORMAL))
    assert _raises(ValueError, lambda: fs.evaluate(mod(years=0), "ehp", NORMAL))
    assert _raises(ValueError, lambda: fs.evaluate(mod(cop_scale=0.0), "ehp", NORMAL))
    assert _raises(ValueError, lambda: fs.evaluate(mod(area=-5.0), "ehp", NORMAL))
    assert _raises(ValueError, lambda: fs.evaluate(mod(loads={"heat": -1.0, "cool": 1.0, "dhw": 1.0}), "ehp", NORMAL))
    p = tar()
    fs.get_system(p, "ehp")["heat_eff"] = 0.0
    assert _raises(ValueError, lambda: fs.evaluate(p, "ehp", NORMAL))
    p = tar()
    fs.get_system(p, "gas_boiler")["cool_eff"] = 0.0
    assert _raises(ValueError, lambda: fs.run_all(p))
    # 경계값(0 면적, 1년, 큰 값)은 그대로 계산된다
    for kw in ({"area": 0.0}, {"years": 1}, {"discount": 0.0}, {"discount": 9.0}, {"energy_esc": -1.0}):
        assert fs.evaluate(mod(**kw), "ehp", NORMAL)["lcc"] == fs.evaluate(mod(**kw), "ehp", NORMAL)["lcc"]


def test_v46_r3_breakeven_zero_electric_price():
    """평균단가 모드에서 전기단가 0원이어도 손익분기 계산이 ZeroDivisionError 없이 단가비 None."""
    q = base()
    q["prices"]["elec"] = 0.0
    b = fs.breakeven_gas(q, "ehp")
    assert b is None or b["price_ratio"] is None or math.isfinite(b["price_ratio"])
    b2 = fs.breakeven_gas(tar(), "ehp", 0.0)          # 전기가격 배수 0
    assert b2 is None or b2["price_ratio"] is None or math.isfinite(b2["price_ratio"])


def test_v46_r3_households_rounding_half_up():
    p = tar()
    got = []
    for a in (150.0, 250.0, 350.0, 450.0):
        p["area"] = a
        got.append(fs.households(p))
    assert got == [2, 3, 4, 5]          # 반올림(0.5는 올림): 은행가 반올림(250㎡->2세대)이면 세대수가 들쭉날쭉


def test_v46_r4_systems_table_blank_cells_are_restored():
    """설비 표에서 셀을 지워 None/NaN/빈 문자열이 되어도 직전 값으로 되돌려 KeyError·NaN 이 나지 않는다."""
    import ui_fuelswitch as ui
    p = fs.default_inputs()
    base_sys = {s["id"]: s for s in p["systems"]}
    models = {s["id"]: s.get("cop_model") for s in p["systems"]}
    recs = []
    for s in p["systems"]:
        r = {k: s[k] for k in ui.SYS_COLS}
        recs.append(r)
    recs[0].update(heat_fuel=None, heat_eff=float("nan"), name="  ", refrigerant=None, life=float("nan"), cool_fuel="steam")
    recs[2].update(hybrid_share=None, capex_per_kw=None, subsidy_eligible=None)
    out = ui.clean_systems(recs, base_sys, models, {})
    assert out[0]["heat_fuel"] == "gas" and out[0]["heat_eff"] == 0.92 and out[0]["name"] == base_sys["gas_boiler"]["name"]
    assert out[0]["refrigerant"] == "R32" and out[0]["life"] == 15 and out[0]["cool_fuel"] == "elec"
    assert out[2]["hybrid_share"] == 0.0 and out[2]["capex_per_kw"] == 900000.0 and out[2]["subsidy_eligible"] is True
    p["systems"] = out
    assert all(e["lcc_c"] == e["lcc_c"] for e in fs.run_all(p))


def _json_keys(o, parent="", skip_children=()):
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if parent not in skip_children:
                out.append((parent, k))
            out += _json_keys(v, k, skip_children)
    elif isinstance(o, list):
        for v in o:
            out += _json_keys(v, parent, skip_children)
    return out


def test_v46_r5_json_keys_are_used_or_reference_only():
    """JSON 의 모든 키는 코드(core+ui)에서 쓰이거나 _meta.reference_only 에 '참고용'으로 명시돼야 한다."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = ""
    for f in ("app/core/fuelswitch.py", "app/ui_fuelswitch.py"):
        with open(os.path.join(root, f), encoding="utf-8") as fh:
            src += fh.read()
    D, V = fs.defaults(), fs.v44()
    ref = set(D["_meta"].get("reference_only", [])) | set(V["_meta"].get("reference_only", []))
    dyn = ("building_types", "prices", "gwp", "usage_won_per_mcal", "season_months", "seasons")   # 행 이름(건물유형·연료·냉매·계절)은 동적 조회
    missing = []
    for name, J in (("defaults", D), ("prices_v44", V)):
        for parent, k in _json_keys(J, "", dyn):
            if k in ("_meta", "reference_only") or k in ref or f'"{k}"' in src or f"'{k}'" in src:
                continue
            missing.append(f"{name}:{parent}.{k}")
    assert not missing, missing
    # 참고용으로 선언된 키가 실제 JSON 에 있는지(오타 방지)
    allk = {k for J in (D, V) for _, k in _json_keys(J)}
    assert ref <= allk, ref - allk


def test_v46_r5_defaults_come_from_json_not_code():
    D, V = fs.defaults(), fs.v44()
    d = D["defaults"]
    p = fs.default_inputs()
    assert p["area"] == d["area_m2"] and p["current"] == d["current"] and p["candidates"] == d["candidates"]
    # 단일 평균 단가 기본값(가스)은 실요금 모드와 같은 단가(MJ 단가 × 3.6 × 부가세)여야 한다
    g = V["gas"]["residential"]
    assert abs(D["prices"]["gas"]["won_per_kwh"] - g["per_mj"] * V["gas"]["mj_per_kwh"] * (1 + g["vat"])) < 0.05
    # 급탕 월 배분 파라미터·지열 설계 COP 하한은 JSON 값을 읽는다(하드코딩 아님)
    clim = fs.climate_monthly()
    w0 = fs.month_weights(clim)["dhw"]
    C = fs._V()["climate"]       # 캐시된 원본(읽기 전용 접근자): 시험에서만 잠시 바꾸고 복원
    old = C["dhw_supply_c"]
    try:
        C["dhw_supply_c"] = 30.0
        w1 = fs.month_weights(clim)["dhw"]
    finally:
        C["dhw_supply_c"] = old
    assert max(abs(a - b) for a, b in zip(w0, w1)) > 1e-4
    q = fs.default_inputs()
    geo = fs.get_system(q, "geo_hp")
    g_cfg = fs._V()["cop_curves"]["gshp"]
    a = fs.elec_peak_kw(q, geo)
    old = list(g_cfg["clip"])
    try:
        g_cfg["clip"] = [0.5, old[1]]
        b = fs.elec_peak_kw(q, geo)
    finally:
        g_cfg["clip"] = old
    assert b > a * 1.5          # 난방 설계 COP = heat_eff × clip 하한 -> 하한을 낮추면 전기 피크 증가 (냉방이 더 크면 변화 없음에 주의: 기본은 난방 피크)


def test_v46_r6_discount_lever_is_relative_to_user_discount():
    """불확실성(민감도·몬테카를로)의 할인율 범위는 사용자가 넣은 할인율을 중심으로 ±2%p 여야 한다.
    (v4.5까지는 절대값 2/4/6%로 덮어써서 할인율 입력을 바꿔도 몬테카를로 결과가 같았다)"""
    p = tar()
    p8 = dict(p, discount=0.08)
    s4, s8 = fs.sensitivity(p), fs.sensitivity(p8)
    r4 = next(r for r in s4["rows"] if r["lever"] == "discount")
    r8 = next(r for r in s8["rows"] if r["lever"] == "discount")
    assert abs(r4["low"] - 0.02) < 1e-12 and abs(r4["high"] - 0.06) < 1e-12        # 기본 4%: 종전과 같은 2/6%
    assert abs(r8["low"] - 0.06) < 1e-12 and abs(r8["high"] - 0.10) < 1e-12
    m4, m8 = fs.monte_carlo(p, n=40, seed=5), fs.monte_carlo(p8, n=40, seed=5)
    assert m4["lcc_pct"] != m8["lcc_pct"]
    # 레버 값 자체: 할인율 레버는 절대값을 설정(set_lever) 하되 범위는 기준 할인율 중심
    lo, mid, hi = fs.lever_range(p8, "discount")
    assert (round(lo, 12), round(mid, 12), round(hi, 12)) == (0.06, 0.08, 0.10)
    assert fs.lever_range(p8, "gas") == tuple(fs.v44()["uncertainty"]["gas_price_mult"])
    # 몬테카를로는 할인율이 -100% 이하가 되지 않도록(음수 할인율 사용자 입력 대비) 하한을 둔다
    pn = dict(p, discount=-0.5)
    lo, mid, hi = fs.lever_range(pn, "discount")
    assert lo > -1.0


def test_v46_r7_residual_never_exceeds_one_asset_and_remaining_life_capped():
    """잔존가치 비율은 0~1. 잔여수명이 수명보다 길게 입력돼도(비현실) 잔존가치가 설치비의 2배가 되지 않는다."""
    repl, resid = fs.asset_pv(100.0, 15, 20, 50, 0.0, 0.0)
    assert repl == 0.0 and 0.0 <= resid <= 100.0 + 1e-9
    p = tar()
    a = fs.evaluate(dict(p, current_remaining_life=15), "gas_boiler", NORMAL, "current")        # 수명 15 = 막 설치한 새 설비
    for rem in (16, 50, 1000):
        b = fs.evaluate(dict(p, current_remaining_life=rem), "gas_boiler", NORMAL, "current")
        assert abs(b["lcc"] - a["lcc"]) < 1e-6 * abs(a["lcc"]) and abs(b["pv_resid"] - a["pv_resid"]) < 1e-6
    # 모든 입력 조합에서 잔존가치 PV <= 설치비 PV 상한(명목 인플레이션 포함 마지막 설치비)
    for yrs in (1, 7, 15, 16, 30):
        for rem in (1, 8, 15, 40):
            q = dict(tar(), years=yrs, current_remaining_life=rem)
            for sid in ("gas_boiler", "ehp", "geo_hp"):
                e = fs.evaluate(q, sid, NORMAL, "current")
                assert 0.0 <= e["pv_resid"] <= e["capex_gross"] * (1 + q["infl"]) ** yrs + 1e-6


def test_v46_r7_nan_inf_inputs_are_rejected():
    for k in ("area", "discount", "years", "carbon_price", "energy_esc", "infl", "peak_w_m2"):
        for bad in (float("nan"), float("inf")):
            p = tar()
            p[k] = bad
            assert _raises((ValueError, OverflowError), lambda: fs.evaluate(p, "ehp", NORMAL)), (k, bad)
    p = tar()
    p["loads"]["heat"] = float("nan")
    assert _raises(ValueError, lambda: fs.evaluate(p, "ehp", NORMAL))


def test_v46_r7_rank_and_zero_slope_breakeven():
    """순위는 id 기준(동일 값 사전 비교에 의존하지 않음), 부하 0 이면 손익분기 없음(None)."""
    p = tar()
    rows = fs.run_all(p)
    for sid in ("normal", "lng_shock", "heatwave"):
        sub = sorted((e for e in rows if e["scenario_id"] == sid), key=lambda e: e["rank"])
        assert [e["lcc_c"] for e in sub] == sorted(e["lcc_c"] for e in sub)
    q = tar()
    q["loads"] = {"heat": 0.0, "cool": 0.0, "dhw": 0.0}
    assert fs.breakeven_gas(q, "ehp") is None


def _scribble(o):
    """결과 객체를 최대한 망가뜨린다(캐시된 원본이 같은 객체라면 이후 호출 결과가 오염됨)."""
    if isinstance(o, dict):
        for k in list(o):
            if isinstance(o[k], (dict, list)):
                _scribble(o[k])
            elif isinstance(o[k], (int, float)) and not isinstance(o[k], bool):
                o[k] = -999.0
            elif isinstance(o[k], str):
                o[k] = "X"
    elif isinstance(o, list):
        for i, v in enumerate(o):
            if isinstance(v, (dict, list)):
                _scribble(v)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                o[i] = -999.0
        if o and not isinstance(o[0], (dict, list)):
            o.append(-1.0)


def test_v46_r8_cached_results_are_never_shared_mutable_state():
    """lru_cache·db._load 캐시가 가변 객체를 그대로 내주면, 호출자가 수정할 때 이후 모든 계산이 조용히 오염된다."""
    import copy
    ref = {"clim": fs.climate_monthly(), "ef": fs.emission_factors(), "info": fs.emission_info(), "def": fs.defaults(),
           "v44": fs.v44(), "inp": fs.default_inputs("office"), "lev": [fs.lever_range(tar(), n) for n in ("gas", "discount")]}
    ref = copy.deepcopy(ref)
    # 첫 번째 결과를 망가뜨린 뒤 같은 인자로 다시 호출 -> 처음과 같아야 한다
    first = {"clim": fs.climate_monthly(), "ef": fs.emission_factors(), "info": fs.emission_info(), "def": fs.defaults(),
             "v44": fs.v44(), "inp": fs.default_inputs("office")}
    for v in first.values():
        _scribble(v)
    again = {"clim": fs.climate_monthly(), "ef": fs.emission_factors(), "info": fs.emission_info(), "def": fs.defaults(),
             "v44": fs.v44(), "inp": fs.default_inputs("office"), "lev": [fs.lever_range(tar(), n) for n in ("gas", "discount")]}
    assert again == ref
    # 결과 객체 안의 가격표·격자 등 내부 사전도 수정해도 다음 계산에 영향 없음
    p = tar()
    m1 = fs.breakeven_map(p, "ehp")
    snap = copy.deepcopy(m1["dlcc"]), list(m1["gas_pct"]), list(m1["elec_pct"])
    _scribble(m1)
    m2 = fs.breakeven_map(p, "ehp")
    assert (m2["dlcc"], m2["gas_pct"], m2["elec_pct"]) == snap
    s1 = fs.sensitivity(p)
    r1 = fs.rank_normal(p)
    _scribble(s1)
    assert fs.rank_normal(p) == r1 and fs.sensitivity(p)["rows"][0]["low"] == fs.lever_range(p, "gas")[0]
    # 다른 입력으로 두 번 호출: 첫 결과를 수정해도 두 번째 결과가 같다
    a, b = tar(), tar()
    b["area"] = 2500.0
    ra = fs.run_all(a)
    rb_ref = copy.deepcopy(fs.run_all(b))
    _scribble(ra)
    assert fs.run_all(b) == rb_ref and fs.run_all(a)[0]["lcc"] == fs.run_all(tar())[0]["lcc"]


def test_v46_r9_doc_numbers_match_defaults_and_test_count():
    """문서에 적힌 숫자는 현재 JSON 기본값과 같고, 문서의 테스트 수는 이 파일의 실제 테스트 수와 같다."""
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "docs", "fuelswitch_lcc.md"), encoding="utf-8") as fh:
        doc = fh.read()
    D, V = fs.defaults(), fs.v44()
    dr = V["district"]["residential"]
    gk = fs.tariff.tariff_data("KR")["electricity"]
    want = [f"{V['gas']['residential']['per_mj']}", f"{V['gas']['commercial']['per_mj']}", f"{V['gas']['residential']['fixed_month']:,.0f}",
            f"{dr['usage_won_per_mcal']['flat']}", f"{dr['usage_won_per_mcal']['winter']}", f"{dr['usage_won_per_mcal']['spring_fall']}",
            f"{dr['usage_won_per_mcal']['summer']}", f"{dr['basic_won_per_m2_month']:.2f}", f"{dr['kwh_per_mcal']}",
            f"{V['facility_charge']['won_per_kw']:,.0f}", f"{gk['general_gap1_low']['basic_per_kw_month']:,.0f}",
            f"{fs.emission_factors()['elec']}", f"{V['elec_tariff']['non_hvac_kwh_per_household_month']:g}",
            f"{V['elec_tariff']['gross_area_per_household_m2']:g}", f"{V['climate']['dhw_supply_c']:g}℃", f"HDD{V['climate']['hdd_base']:g}",
            f"CDD{V['climate']['cdd_base']:g}", f"{V['cop_curves']['ashp']['cop_hi']}/{V['cop_curves']['ashp']['cop_lo']}",
            f"{V['cop_curves']['ashp']['defrost_factor']}", f"{V['gas']['mj_per_kwh']:g} MJ"]
    miss = [w for w in want if w not in doc]
    assert not miss, miss
    n_tests = sum(1 for k, v in globals().items() if k.startswith("test_") and callable(v))
    m = re.search(r"최종 테스트 수: (\d+)개", doc)
    assert m and int(m.group(1)) == n_tests, (m and m.group(1), n_tests)
    # 라운드 표의 라운드 수가 문서 본문에 명시된 수와 같다
    rounds = re.findall(r"^\| (\d+) \|", doc, flags=re.M)
    m2 = re.search(r"총 (\d+)라운드", doc)
    assert m2 and int(m2.group(1)) == len(rounds) == max(int(r) for r in rounds)


def _rand_inputs(rng):
    """유효 범위의 무작위 입력 한 벌(화면에서 만들 수 있는 범위)."""
    bt = rng.choice(["apartment", "office", "school", "retail"])
    p = fs.default_inputs(bt)
    p["price_mode"] = rng.choice(["tariff", "flat"])
    p["cop_mode"] = rng.choice(["monthly", "seasonal"])
    p["area"] = round(10 ** rng.uniform(1.0, 4.7), 1)
    p["peak_w_m2"] = rng.uniform(10, 120)
    p["loads"] = {k: rng.uniform(0.0, 80.0) for k in ("heat", "cool", "dhw")}
    p["years"] = rng.randint(1, 50)
    p["discount"] = rng.uniform(-0.05, 0.15)
    p["infl"], p["energy_esc"], p["carbon_esc"] = rng.uniform(-0.01, 0.06), rng.uniform(-0.02, 0.08), rng.uniform(-0.02, 0.08)
    p["carbon_price"] = rng.choice([0.0, rng.uniform(0, 60000)])
    p["current_remaining_life"] = rng.randint(1, 30)
    p["subsidy_pct"], p["subsidy_won"] = rng.choice([0.0, rng.uniform(0, 80)]), rng.choice([0.0, rng.uniform(0, 5e6)])
    p["facility_won_per_kw"] = rng.choice([0.0, rng.uniform(0, 2e5)])
    p["non_hvac_kwh_hh_month"], p["gross_area_per_hh"] = rng.uniform(0, 500), rng.uniform(30, 200)
    p["include_vat"], p["district_season"] = rng.random() < 0.5, rng.choice(["seasonal", "flat"])
    p["prices"] = {"gas": rng.uniform(40, 200), "elec": rng.uniform(60, 300), "district": rng.uniform(50, 200)}
    p["cop_scale"], p["capex_scale"], p["leak_scale"] = rng.uniform(0.7, 1.3), rng.uniform(0.5, 2.0), rng.uniform(0.0, 3.0)
    p["price_mult"] = {f: rng.uniform(0.5, 2.0) for f in fs.FUELS}
    fs.apply_gwp_basis(p, rng.choice(["ar4", "ar5", "ar6"]))
    for s in p["systems"]:
        for k in ("heat_eff", "dhw_eff", "cool_eff", "hybrid_eff"):
            s[k] *= rng.uniform(0.7, 1.3)
        s["capex_per_kw"] *= rng.uniform(0.5, 2.0)
        s["life"] = rng.randint(3, 40)
        s["maint_pct"] = rng.uniform(0, 6)
        s["leak_pct"] = rng.uniform(0, 10)
        s["hybrid_share"] = rng.choice([s["hybrid_share"], rng.random()])
    ids = [s["id"] for s in p["systems"]]
    p["current"] = rng.choice(ids)
    others = [i for i in ids if i != p["current"]]
    p["candidates"] = rng.sample(others, rng.randint(1, len(others)))
    return p


def _fuzz_run(seed, n_sets):
    """무작위 유효 입력 n_sets 벌에서 run_all·손익분기·민감도·몬테카를로의 불변식(합계=부분합, 순위=값 순서, 비용>=0, 비율 0~100%, 저<=기준<=고)."""
    import random
    rng = random.Random(seed)
    for it in range(n_sets):
        p = _rand_inputs(rng)
        rows = fs.run_all(p)
        n_c = len(p["candidates"])
        assert len(rows) == len(p["scenarios"]) * (1 + n_c)
        ef = fs.emission_factors()
        for sc in p["scenarios"]:
            sub = [e for e in rows if e["scenario_id"] == sc["id"]]
            assert sorted(e["rank"] for e in sub) == list(range(1, len(sub) + 1))
            by_rank = sorted(sub, key=lambda e: e["rank"])
            assert all(by_rank[i]["lcc_c"] <= by_rank[i + 1]["lcc_c"] + 1e-6 * abs(by_rank[i + 1]["lcc_c"]) for i in range(len(by_rank) - 1))
            cur = next(e for e in sub if e["role"] == "current")
            assert cur["dlcc_vs_current"] == 0.0 and cur["payback"] is None and cur["capex_net"] == 0.0 and cur["facility"] == 0.0
            for e in sub:
                vals = [e[k] for k in ("lcc", "lcc_c", "capex_net", "annual_cost", "energy_cost", "pv_energy", "carbon_t", "pv_carbon_cost")]
                assert all(math.isfinite(v) for v in vals), (it, e["id"])
                tol = 1e-9 * max(1.0, abs(e["lcc"]))
                assert abs(e["lcc"] - (e["capex_net"] + e["pv_energy"] + e["pv_maint"] + e["pv_repl"] - e["pv_resid"])) < tol + 1e-6
                assert abs(e["lcc_c"] - e["lcc"] - e["pv_carbon_cost"]) < tol + 1e-6
                assert abs(e["energy_cost"] - sum(e["energy_cost_by_fuel"].values())) < 1e-6 * max(1.0, e["energy_cost"])
                assert abs(e["annual_cost"] - e["energy_cost"] - e["maint"]) < 1e-6 * max(1.0, e["annual_cost"])
                assert abs(e["carbon_t"] - e["op_carbon_t"] - e["ref_carbon_t"]) < 1e-9 * max(1.0, e["carbon_t"])
                assert abs(e["op_carbon_t"] - sum(e["energy_kwh"][f] * ef[f] for f in fs.FUELS) / 1000.0) < 1e-9 * max(1.0, e["op_carbon_t"])
                assert min(e["energy_cost"], e["maint"], e["capex_gross"], e["capex_net"], e["facility"], e["subsidy"], e["pv_repl"], e["pv_resid"],
                           e["pv_carbon_cost"], e["op_carbon_t"], e["ref_carbon_t"], e["pv_maint"]) >= 0.0 or (p["energy_esc"] < 0), (it, e["id"])
                assert -1e-9 <= e["subsidy"] <= e["capex_gross"] + 1e-9 and e["pv_resid"] <= e["capex_gross"] * ((1 + p["infl"]) / (1 + p["discount"])) ** p["years"] * 1.000001 + 1e-6
                assert abs(sum(e["energy_monthly"][f][m] for f in fs.FUELS for m in range(12)) - sum(e["energy_kwh"].values())) < 1e-6 * max(1.0, sum(e["energy_kwh"].values()))
                assert abs(e["dlcc_vs_current"] - (e["lcc_c"] - cur["lcc_c"])) < 1e-6 * max(1.0, abs(e["lcc_c"]))
                if e["role"] != "current" and e["payback"] is not None:
                    assert e["payback"] >= 0.0 and e["annual_cost"] < cur["annual_cost"]
                # lcc_at 은 evaluate 와 일치(시나리오 배수를 그대로 주면)
                mult = {f: sc.get(f, 1.0) for f in fs.FUELS}
                assert abs(fs.lcc_at(e, mult, carbon=True) - e["lcc_c"]) < 1e-6 * max(1.0, abs(e["lcc_c"]))
        assert len(fs.table_rows(rows)) == len(rows)
        assert 0.0 <= p["subsidy_pct"] <= 100.0 and all(0.0 <= fs._share(s) <= 1.0 for s in p["systems"])
        # 손익분기: 해당 가스 배수에서 ΔLCC=0, 방향 문구가 기울기 부호와 일치
        cid = p["candidates"][0]
        b = fs.breakeven_gas(p, cid)
        if b is not None:
            cur_e, cand_e = fs.base_evals(p, cid)
            d = fs.lcc_at(cand_e, {"gas": b["gas_mult"]}) - fs.lcc_at(cur_e, {"gas": b["gas_mult"]})
            assert abs(d) < 1e-6 * max(1.0, abs(fs.lcc_at(cur_e, {})))
            slope = cand_e["pv_energy_unit_by_fuel"]["gas"] - cur_e["pv_energy_unit_by_fuel"]["gas"]
            assert ("이상" in b["direction"]) == (slope < 0)
            assert b["price_ratio"] is None or math.isfinite(b["price_ratio"])
        if it % 6 == 0:
            s = fs.sensitivity(p)
            for r in s["rows"]:
                assert r["low"] <= r["high"] and all(r[k] in [i for i, _ in s["base"]] for k in ("winner_low", "winner_base", "winner_high"))
                lo, mid, hi = fs.lever_range(p, r["lever"])
                assert lo <= mid <= hi
            assert [v for _, v in s["base"]] == sorted(v for _, v in s["base"])
            m = fs.monte_carlo(p, n=12, seed=it)
            assert abs(sum(m["win_share"].values()) - 1.0) < 1e-9 and all(0.0 <= v <= 1.0 for v in m["win_share"].values())
            assert 0.0 <= m["p_switch_better"] <= 1.0
            for lo, md, hi in m["lcc_pct"].values():
                assert lo <= md <= hi and math.isfinite(lo) and math.isfinite(hi)
        if it % 12 == 0:   # 월별 에너지·COP 일관성
            for sd in p["systems"]:
                L = fs.loads_kwh(p)
                em = fs.energy_monthly(p, sd, L)
                assert all(v >= 0 for f in fs.FUELS for v in em[f]) and all(math.isfinite(v) for f in fs.FUELS for v in em[f])
                if p["cop_mode"] == "seasonal":
                    assert abs(sum(sum(em[f]) for f in fs.FUELS) - sum(fs.energy_by_fuel(sd, L, p).values())) < 1e-6 * max(1.0, sum(fs.energy_by_fuel(sd, L, p).values()))
                C = fs.monthly_cops(p, sd)
                assert all(c > 0 and math.isfinite(c) for k in C for c in C[k])


def test_v46_r12_ui_pct_label_accepts_float_grid():
    import ui_fuelswitch as ui
    assert ui._pct_label(25) == "+25%" and ui._pct_label(-20) == "-20%" and ui._pct_label(0) == "+0%"
    assert ui._pct_label(-12.5) == "-12.5%" and ui._pct_label(7.0) == "+7%"       # JSON 격자를 소수로 바꿔도 예외 없음
    m = fs.breakeven_map(tar(), "ehp", gas_pct=[-12.5, 0, 33.3], elec_pct=[0.5, 10])
    assert len(m["dlcc"]) == 2 and len(m["dlcc"][0]) == 3 and all(math.isfinite(v) for r in m["dlcc"] for v in r)


def test_v46_r13_ui_has_no_removed_streamlit_args_and_climate_fallback_ok():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "app", "ui_fuelswitch.py"), encoding="utf-8") as fh:
        assert "use_container_width" not in fh.read()      # 2025-12-31 제거 예고된 인자(width="stretch" 사용)
    c = fs.climate_monthly(os.path.join(root, "no_such_file.epw"))     # EPW 읽기 실패 -> 예시 월평균기온 근사
    assert c["source"].startswith("예시") and len(c["tm"]) == len(c["hdd"]) == len(c["cdd"]) == 12
    assert all(math.isfinite(v) and v >= 0 for v in c["hdd"] + c["cdd"])
    ref = fs.climate_monthly()
    assert abs(sum(c["hdd"]) / sum(ref["hdd"]) - 1) < 0.15 and c["hdd"][0] > c["hdd"][6]      # 근사가 EPW 와 같은 규모
    w = fs.month_weights(c)
    assert all(abs(sum(w[k]) - 1) < 1e-12 for k in w)


def test_v46_r14_independent_year_by_year_cashflow_oracle():
    """evaluate 의 LCC 를 연도별 현금흐름(설치·교체 연도 목록, 연말 할인)으로 독립 재계산한 값과 대조(평균단가·계절 COP 모드, 무작위 입력)."""
    import random
    rng = random.Random(514)
    ef = fs.emission_factors()
    for it in range(150):
        p = _rand_inputs(rng)
        p["price_mode"], p["cop_mode"], p["facility_won_per_kw"] = "flat", "seasonal", 0.0
        sc = rng.choice(p["scenarios"])
        for sid in [p["current"]] + p["candidates"]:
            role = "current" if sid == p["current"] else "candidate"
            e, sd = fs.evaluate(p, sid, sc, role), fs.get_system(p, sid)
            N, r, g, life = int(p["years"]), p["discount"], p["infl"], sd["life"]
            kw = p["area"] * p["peak_w_m2"] / 1000.0
            L = {"heat": p["loads"]["heat"] * p["area"], "cool": p["loads"]["cool"] * p["area"] * sc["cooling_load"], "dhw": p["loads"]["dhw"] * p["area"]}
            eff = lambda fuel, x: x * p["cop_scale"] if (fuel == "elec" and x > 1.5) else x
            s2 = min(1.0, max(0.0, sd["hybrid_share"]))
            use = {f: 0.0 for f in fs.FUELS}
            use[sd["heat_fuel"]] += L["heat"] * (1 - s2) / eff(sd["heat_fuel"], sd["heat_eff"])
            if s2 > 0:
                use[sd["hybrid_fuel"]] += L["heat"] * s2 / eff(sd["hybrid_fuel"], sd["hybrid_eff"])
            use[sd["dhw_fuel"]] += L["dhw"] / eff(sd["dhw_fuel"], sd["dhw_eff"])
            use[sd["cool_fuel"]] += L["cool"] / eff(sd["cool_fuel"], sd["cool_eff"])
            annual_e = sum(use[f] * p["prices"][f] * sc.get(f, 1.0) * p["price_mult"][f] for f in fs.FUELS)
            capex = kw * sd["capex_per_kw"] * p["capex_scale"]
            carbon = (sum(use[f] * ef[f] for f in fs.FUELS) / 1000.0
                      + kw * sd["charge_kg_per_kw"] * sd["leak_pct"] / 100 * sd["gwp"] / 1000 * p["leak_scale"])
            if role == "candidate":
                init, first = capex - (min(capex, capex * p["subsidy_pct"] / 100 + p["subsidy_won"]) if sd["subsidy_eligible"] else 0.0), 0
            else:
                init, first = 0.0, min(max(1, p["current_remaining_life"]), life)
            pv = init
            for t in range(1, N + 1):
                d = (1 + r) ** t
                pv += (annual_e * (1 + p["energy_esc"]) ** (t - 1) + capex * sd["maint_pct"] / 100 * (1 + g) ** (t - 1)
                       + carbon * p["carbon_price"] * (1 + p["carbon_esc"]) ** (t - 1)) / d
            installs = list(range(first, N, life))
            pv += sum(capex * (1 + g) ** y / (1 + r) ** y for y in installs if y > 0)
            if installs:
                price, remaining = capex * (1 + g) ** installs[-1], (installs[-1] + life - N) / life
            else:
                price, remaining = capex, (first - N) / life
            pv -= price * max(0.0, min(1.0, remaining)) / (1 + r) ** N
            assert abs(pv - e["lcc_c"]) <= 1e-9 * max(1.0, abs(pv)), (it, sid, role, pv, e["lcc_c"])


def test_v46_r10_property_fuzz_main_entry_invariants():
    """seed 20261214 로 240벌(라운드 10)."""
    _fuzz_run(20261214, 240)


def test_v46_r11_property_fuzz_second_seed():
    """seed 7 로 240벌(라운드 11, 라운드 10 과 다른 시드)."""
    _fuzz_run(7, 240)


def test_v47_validate_tariff_and_economics_inputs():
    """v4.7: 비유한·음수 요금/보조금/시설부담금/탄소가격, -100% 미만 상승률은 조용한 NaN 대신 ValueError."""
    def mod(**kw):
        p = tar()
        p.update(kw)
        return p
    for kw in ({"non_hvac_kwh_hh_month": float("nan")}, {"gross_area_per_hh": float("inf")}, {"facility_won_per_kw": -1.0},
               {"subsidy_pct": float("nan")}, {"subsidy_won": -5.0}, {"infl": -1e10}, {"energy_esc": float("-inf")},
               {"carbon_esc": -2.0}, {"carbon_price": -1.0}):
        assert _raises(ValueError, lambda kw=kw: fs.evaluate(mod(**kw), "ehp", NORMAL)), kw
    q = mod(price_mode="flat")
    q["prices"] = {"gas": float("nan"), "elec": 150.0, "district": 110.0}
    assert _raises(ValueError, lambda: fs.evaluate(q, "ehp", NORMAL))
    q["prices"] = {"gas": 89.2, "elec": -1.0, "district": 110.0}
    assert _raises(ValueError, lambda: fs.evaluate(q, "ehp", NORMAL))
    assert math.isfinite(fs.evaluate(mod(energy_esc=-1.0, infl=-1.0), "ehp", NORMAL)["lcc"])      # 경계(-100%)는 허용(기존 동작 유지)


def test_v47_emission_fallback_structure_and_value():
    """배출계수 예비값 JSON: district 는 {value, note} 로 분리(출처 있는 elec·gas 와 구분)하고 core 가 value 를 읽는다."""
    d = fs._D()["emission_fallback"]
    assert d["district"]["value"] == 0.15 and "예시값" in d["district"]["note"]
    assert abs(d["gas"] - 56.1 * 3.6 / 1000.0) < 1e-3          # IPCC 2006 56,100 kg/TJ x 3.6 MJ/kWh = 0.2020
    ef = fs.emission_factors()
    assert all(isinstance(v, float) and v > 0 for v in ef.values())


def test_v47_sourced_defaults_load_discount_and_hhv_emission():
    """v4.7 문헌 기반 기본값: 공동주택 난방+급탕 85.0(대전 지역난방 공급면적 기준 2010-12 평균), 명목 할인율=(1+4.5%)(1+2%)-1, 가스 배출계수는 총발열량 kWh 기준."""
    D = fs.defaults()
    a = D["building_types"]["apartment"]
    assert abs(a["heat"] + a["dhw"] - (84.2 + 83.9 + 86.4) / 3) < 0.2
    assert abs(D["economics"]["discount"] - (1.045 * 1.02 - 1)) < 5e-5 and D["economics"]["infl"] == 0.02
    hv = fs.v44()["gas"]["heating_value"]
    ratio = hv["ncv_mj_per_nm3"] / hv["gcv_mj_per_nm3"]
    assert 0.89 < ratio < 0.92 and abs(fs.emission_factors()["gas"] - 0.202 * ratio) < 1e-9
    r = fs.evaluate(tar(), "gas_boiler", NORMAL, "current")
    assert abs(r["op_carbon_t"] - (r["energy_kwh"]["gas"] * 0.202 * ratio + r["energy_kwh"]["elec"] * fs.emission_factors()["elec"]) / 1000.0) < 1e-9


def test_v47_reliability_hook_matches_page_pipeline():
    """신뢰성 훅 run()이 core 파이프라인과 같은 수치를 내고, 기본 입력이 화면 기본값(평시 현재설비 연 운영비)과 일치."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "reliability"))
    import hooks_fuelswitch as h
    out = h.run(h.default_inputs())
    assert len(out) >= 5 and all(math.isfinite(v) for v in out.values())
    rows = fs.run_all(fs.default_inputs())
    cur = next(r for r in rows if r["scenario_id"] == "normal" and r["role"] == "current")
    assert abs(out["current_annual_cost_won"] - cur["annual_cost"]) <= 1e-6 * cur["annual_cost"]
    for c in h.oracle_cases():
        e, m = c["expected"], h.run(c["inputs"])[c["output_key"]]
        assert abs(m - e) <= 0.01 * abs(e), (c["output_key"], m, e)
    assert _raises(ValueError, lambda: h.run({**h.default_inputs(), "area": float("nan")}))


def test_v48_flatten_groups_keep_values_and_structure():
    assert fs._flatten({"a": 1, "@g": {"b": 2, "source": "x 2020"}, "c": [{"@h": {"d": 3}}]}) == {"a": 1, "b": 2, "c": [{"d": 3}]}
    D = fs.defaults()
    assert D["economics"]["discount"] == 0.0659 and D["economics"]["infl"] == 0.02
    s = {x["id"]: x for x in D["systems"]}
    assert s["ehp"]["life"] == 15 and s["elec_boiler"]["life"] == 15
    assert all(not str(k).startswith("@") for k in D["economics"]) and "source" not in s["ehp"]


if __name__ == "__main__":
    fns =[(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")



