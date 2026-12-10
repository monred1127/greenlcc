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


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
