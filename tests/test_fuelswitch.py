"""에너지비용 충격·연료전환 LCC (core/fuelswitch.py) 검증: COP 에너지 손계산, 교체 포함 NPV, 손익분기, 냉매 누설 탄소, 시나리오 배수.
실행: .venv\\Scripts\\python.exe tests\\test_fuelswitch.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import fuelswitch as fs  # noqa: E402

NORMAL = {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": 1.0}


def base():
    p = fs.default_inputs()
    p["area"] = 100.0
    p["loads"] = {"heat": 50.0, "cool": 10.0, "dhw": 20.0}
    p["peak_w_m2"] = 50.0  # 5 kW
    # v4.4: 기존 검증(손계산)은 '단일 평균 단가 + 계절 COP' 모드에서 그대로 유지한다. (실요금·월별 COP는 아래 신규 테스트에서 검증)
    p["price_mode"], p["cop_mode"], p["facility_won_per_kw"] = "flat", "seasonal", 0.0
    fs.apply_gwp_basis(p, "ar4")   # 기존 GWP(R410A 2088, R32 675)로 손계산 유지
    return p


def tar():
    """v4.4 실요금·월별 COP 모드(기본값) 입력. 공동주택 1000㎡."""
    p = fs.default_inputs()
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
    assert 0.3 < ef["elec"] < 0.6 and abs(ef["gas"] - 0.202) < 1e-9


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


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
