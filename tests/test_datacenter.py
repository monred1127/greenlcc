"""AI 데이터센터 사전검토(core/datacenter.py) 검증: PUE/TUE 손계산, 랙 밀도 필터, 폐열 환산, 지연비용, 점검표 지역 기준, 건물 전환.
실행: .venv\\Scripts\\python.exe tests\\test_datacenter.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import datacenter as dc  # noqa: E402


def base(**kw):
    p = dc.default_inputs()
    p.update(kw)
    return p


def _opt(i, design, econ, fan, thr=None, maxr=30.0, heat=0.0, load=7.5, wue=1.0, capex=10.0):
    return {"id": i, "name": i, "cool_design": design, "cool_econ": econ, "econ_threshold_c": thr, "fan_share": fan,
            "wue_l_kwh": wue, "capex_eok_per_mw": capex, "max_rack_kw": maxr, "heat_share": heat, "load_kn_m2": load}


def test_pue_tue_hand_example():
    p = base(it_mw=10.0, util=1.0, other_loss=0.10, tariff=100.0, grid_factor=0.5)
    air = dc.eval_cooling(_opt("a", 0.50, 0.50, 0.10), p)
    liq = dc.eval_cooling(_opt("l", 0.20, 0.20, 0.04), p)
    assert abs(air["pue"] - 1.60) < 1e-9 and abs(liq["pue"] - 1.30) < 1e-9
    assert abs(air["tue"] - 1.60 / 0.9) < 1e-9 and abs(liq["tue"] - 1.30 / 0.96) < 1e-9
    pue_gain = 1 - liq["pue"] / air["pue"]          # 18.75%
    tue_gain = 1 - liq["tue"] / air["tue"]          # 약 23.8% (팬 전력 제거분이 추가로 반영됨)
    assert tue_gain > pue_gain
    # 에너지·비용·탄소·물: 10MW × 8760h × PUE
    assert abs(air["mwh"] - 10 * 8760 * 1.6) < 1e-6
    assert abs(air["cost_eok"] - 10 * 8760 * 1.6 * 1000 * 100 / 1e8) < 1e-9
    assert abs(air["carbon_t"] - 10 * 8760 * 1.6 * 0.5) < 1e-6
    assert abs(air["water_m3"] - 10 * 8760 * 1.0) < 1e-6


def test_economizer_fraction_and_pue():
    d = dc.defaults()
    h_cold = dc.hours_below("수도권", -30.0, d)
    h_hot = dc.hours_below("수도권", 60.0, d)
    assert h_cold < 1 and abs(h_hot - 8760) < 1
    assert dc.hours_below("수도권", 12.0, d) < dc.hours_below("수도권", 22.0, d)
    assert dc.hours_below("수도권", 12.0, d) < dc.hours_below("비수도권", 12.0, d) + 1500   # 단조·범위 점검
    p = base(other_loss=0.08)
    no_econ = dc.eval_cooling(_opt("a", 0.40, 0.12, 0.1, None), p)
    econ = dc.eval_cooling(_opt("a", 0.40, 0.12, 0.1, 12.0), p)
    assert econ["pue"] < no_econ["pue"] and 0 < econ["econ_fraction"] < 1
    assert abs(no_econ["pue"] - 1.48) < 1e-9


def test_rack_density_filter():
    d = dc.defaults()
    p = base(rack_kw=80.0)
    rows = dc.compare_cooling(p, d=d)
    ok = {r["id"] for r in rows if r["suitable"]}
    assert ok == {"dlc", "immersion"}
    rec = dc.recommend_cooling(rows)
    assert rec["id"] in ok
    low = dc.compare_cooling(base(rack_kw=15.0), d=d)
    assert all(r["suitable"] for r in low)
    assert dc.recommend_cooling(low)["id"] in ("air_chiller", "air_econ")      # 15kW: 액체냉각은 과설계 범위
    assert dc.recommend_cooling(dc.compare_cooling(base(rack_kw=40.0), d=d))["id"] in ("dlc", "immersion")
    assert not any(r["suitable"] for r in dc.compare_cooling(base(rack_kw=40.0), d=d) if r["id"].startswith("air"))
    assert dc.recommend_cooling(dc.compare_cooling(base(rack_kw=150.0), [_opt("x", .4, .4, .1, maxr=30)], d)) is None


def test_waste_heat_equivalence():
    p = base(it_mw=10.0, util=1.0, heat_util=0.5, mwh_th_per_hh=8.0)
    opt = _opt("l", 0.2, 0.2, 0.04, heat=0.6)
    row = dc.eval_cooling(opt, p)
    h = dc.waste_heat(p, row, opt)
    assert abs(h["mwh_th"] - 87600 * 0.6 * 0.5) < 1e-6          # 26,280 MWh_th
    assert abs(h["households"] - 26280 / 8.0) < 1e-6            # 3,285세대
    assert abs(h["offset_t"] - 26280 * 0.15) < 1e-6
    assert dc.waste_heat(dict(p, replace_district_heat=False), row, opt)["offset_t"] == 0.0
    air = dc.waste_heat(p, row, _opt("a", .4, .4, .1, heat=0.0))
    assert air["mwh_th"] == 0.0


def test_delay_cost():
    assert dc.delay_cost(60.0, 24.0, 3.0) == (36.0, 108.0)
    assert dc.delay_cost(18.0, 24.0, 3.0) == (0.0, 0.0)
    p = base(region="수도권", target_months=24, monthly_margin_eok=3.0)
    rows = {r["id"]: r for r in dc.eval_power(p, 100000.0)}
    assert rows["grid"]["lead_months"] == 60 and abs(rows["grid"]["delay_cost_eok"] - 108.0) < 1e-9
    assert rows["gas_turbine"]["delay_cost_eok"] == 0.0 and rows["sofc"]["delay_months"] == 0.0
    pb = base(region="비수도권", target_months=24, monthly_margin_eok=3.0)
    assert abs({r["id"]: r for r in dc.eval_power(pb, 1e5)}["grid"]["delay_cost_eok"] - 36.0 * 3.0 / 3.0) < 1e-9   # 36개월 확보 → 12개월 지연 × 3억
    # PPA 탄소 = 계통 × (1 - 재생 share)
    p2 = base(ppa_share=0.5, grid_factor=0.4)
    r2 = {r["id"]: r for r in dc.eval_power(p2, 1000.0)}
    assert abs(r2["ppa"]["carbon_t"] - 1000 * 0.4 * 0.5) < 1e-9 and r2["ppa"]["clean_share"] == 0.5


def test_checklist_threshold_by_region():
    c = dc.defaults()["checklist"]["pass_score"]
    assert c["수도권"] == 75 and c["비수도권"] == 70
    for region in ("수도권", "비수도권"):
        p = base(region=region, it_mw=20.0, gfa_m2=1e6, grid_spare_mw=1000.0)
        R = dc.run_all(p)
        chk = R["checklist"]
        assert chk["pass_line"] == c[region]
        assert chk["passed"] == (chk["total"] >= c[region])
        assert "공식 평가 아님" in chk["label"] and "2027년 초" in chk["label"] and "2026-11-16" in chk["label"]
    # 여유 없는 계통 + 열수요처 없음 → 점수 하락
    good = dc.run_all(base(grid_spare_mw=1000.0, gfa_m2=1e6))["checklist"]["total"]
    bad = dc.run_all(base(grid_spare_mw=1.0, gfa_m2=1e6, has_heat_customer=False))["checklist"]["total"]
    assert bad < good


def test_building_conversion():
    d = dc.defaults()
    dlc = next(o for o in d["cooling_options"] if o["id"] == "dlc")
    imm = next(o for o in d["cooling_options"] if o["id"] == "immersion")
    ok = dc.building_check(base(height_m=4.5, load_kn_m2=12.0, rack_kw=80.0), dlc)
    assert ok["overall"] == "pass"
    low_h = dc.building_check(base(height_m=4.0, load_kn_m2=12.0), dlc)
    assert low_h["height_status"] == "warn" and low_h["load_status"] == "pass"
    tank = dc.building_check(base(height_m=4.5, load_kn_m2=12.0), imm)       # 액침은 더 무거움
    assert tank["load_status"] == "warn" and tank["load_required"] == 16.0
    hd = dc.building_check(base(height_m=4.5, load_kn_m2=10.0, rack_kw=80.0), next(o for o in d["cooling_options"] if o["id"] == "air_chiller"))
    assert hd["load_required"] == 12.0 and hd["load_status"] == "warn"       # 고밀도 랙은 최소 12kN/㎡
    assert dc.building_check(base(height_m=4.2, load_kn_m2=7.5, rack_kw=20.0), next(o for o in d["cooling_options"] if o["id"] == "air_chiller"))["overall"] == "pass"


def test_run_all_defaults_and_csv():
    R = dc.run_all(dc.default_inputs())
    assert R["recommended"]["id"] in ("dlc", "immersion")
    assert 1.05 < R["selected"]["pue"] < 1.6 and R["selected"]["tue"] < R["selected"]["pue"] * 1.1
    assert len(R["cooling"]) == 4 and len(R["power"]) == 4
    assert R["heat"]["households"] > 0
    rows = dc.csv_rows(R)
    assert len(rows) == 4 + 4 + 5


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
