"""AI 데이터센터 사전검토(core/datacenter.py) 검증: PUE/TUE 손계산, 랙 밀도 필터, 폐열 환산, 지연비용, 점검표 지역 기준, 건물 전환,
v4.4 추가: EPW 시간별 외기냉방·습구온도, 산업용(을) 시간대 요금·기본요금, 불확실성, 점검표 공식 구조 참고표, 배출계수 출처.
실행: .venv\\Scripts\\python.exe tests\\test_datacenter.py
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import datacenter as dc  # noqa: E402
from core import weather as wxm  # noqa: E402


def base(**kw):
    p = dc.default_inputs()
    p.update(kw)
    return p


def _opt(i, design, econ, fan, thr=None, maxr=30.0, heat=0.0, load=7.5, wue=1.0, capex=10.0, basis="dry"):
    return {"id": i, "name": i, "cool_design": design, "cool_econ": econ, "econ_threshold_c": thr, "fan_share": fan, "econ_basis": basis,
            "wue_l_kwh": wue, "capex_eok_per_mw": capex, "max_rack_kw": maxr, "heat_share": heat, "load_kn_m2": load}


def test_pue_tue_hand_example():
    # v4.4: 기본 요금 모드가 한전 산업용(을)로 바뀌어, 단일단가 손계산 검증은 tariff_mode='flat'으로 명시
    p = base(it_mw=10.0, util=1.0, other_loss=0.10, tariff=100.0, grid_factor=0.5, tariff_mode="flat")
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
    # 대체(fallback) 정규분포 근사는 그대로 유지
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


def test_epw_hourly_economizer_hand_count():
    wx = dc.get_wx(base())
    assert wx is not None and len(wx["tdb"]) == 8760 and "서울" in dc.stations()[0]["label"] + "".join(s["label"] for s in dc.stations())
    thr = 12.0
    n = int((wx["tdb"] <= thr).sum())
    p = base(other_loss=0.08, it_mw=10.0, util=1.0)
    r = dc.eval_cooling(_opt("a", 0.40, 0.12, 0.1, thr), p)
    assert abs(r["econ_fraction"] - n / 8760) < 1e-12
    # PUE = 1 + (n×0.12 + (8760-n)×0.40)/8760 + 0.08
    assert abs(r["pue"] - (1 + (n * 0.12 + (8760 - n) * 0.40) / 8760 + 0.08)) < 1e-9
    assert "EPW" in r["basis"] and 1500 < n < 4500          # 서울 TMYx: 12℃ 이하 시간이 연 1/5~1/2
    # 낮은 기준온도 → 적은 시간, 기준 -50℃ → 0, 60℃ → 8760
    assert dc.eval_cooling(_opt("a", .4, .1, .1, -50.0), p)["econ_fraction"] == 0.0
    assert dc.eval_cooling(_opt("a", .4, .1, .1, 60.0), p)["econ_fraction"] == 1.0
    # EPW 끄면 정규분포 대체
    f = dc.eval_cooling(_opt("a", 0.40, 0.12, 0.1, thr), base(use_epw=False))
    assert "정규분포" in f["basis"] and 0 < f["econ_fraction"] < 1
    # 부산·제주 등 다른 관측소 선택이 반영됨(제주가 서울보다 따뜻 → 12℃ 이하 시간 적음)
    jeju = next(s["id"] for s in dc.stations() if "Jeju" in s["id"])
    rj = dc.eval_cooling(_opt("a", 0.40, 0.12, 0.1, thr), base(station=jeju))
    assert rj["econ_fraction"] < r["econ_fraction"] and len(dc.stations()) >= 7


def test_wet_bulb_and_waterside_basis():
    assert abs(float(dc.wet_bulb(20.0, 50.0)) - 13.7) < 0.3            # Stull(2011) 논문 예: 20℃·RH50% → 약 13.7℃
    assert abs(float(dc.wet_bulb(30.0, 99.0)) - 30.0) < 1.0            # 포화에 가까우면 건구와 거의 같음
    wx = dc.get_wx(base())
    assert (wx["twb"] <= wx["tdb"] + 1e-9).all()
    dry = dc.eval_cooling(_opt("d", 0.4, 0.1, 0.1, 20.0, basis="dry"), base())
    wet = dc.eval_cooling(_opt("w", 0.4, 0.1, 0.1, 20.0, basis="wet"), base())
    assert wet["econ_fraction"] > dry["econ_fraction"] and "습구" in wet["basis"] and "건구" in dry["basis"]
    assert int((wx["twb"] <= 20.0).sum()) / 8760 == wet["econ_fraction"]


def test_rack_density_filter():
    d = dc.defaults()
    p = base(rack_kw=80.0)
    rows = dc.compare_cooling(p, d=d)
    ok = {r["id"] for r in rows if r["suitable"]}
    assert ok == {"dlc", "dlc_evap", "immersion"}                     # v4.4: 증발식 DLC 옵션 추가로 5종
    rec = dc.recommend_cooling(rows)
    assert rec["id"] in ok
    low = dc.compare_cooling(base(rack_kw=15.0), d=d)
    assert all(r["suitable"] for r in low)
    assert dc.recommend_cooling(low)["id"] in ("air_chiller", "air_econ")      # 15kW: 액체냉각은 과설계 범위
    assert dc.recommend_cooling(dc.compare_cooling(base(rack_kw=40.0), d=d))["id"] in ("dlc", "dlc_evap", "immersion")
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
    # v4.4: 확보기간 배율(불확실성)과 계통 단가 연동
    r3 = {r["id"]: r for r in dc.eval_power(base(lead_scale=0.6, grid_cost_won_kwh=180.0), 1000.0)}
    assert r3["grid"]["lead_months"] == 36 and r3["grid"]["cost_won_kwh"] == 180.0 and r3["ppa"]["cost_won_kwh"] == 195.0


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


def test_checklist_official_structure_reference():
    chk = dc.run_all(base())["checklist"]
    of = chk["official"]
    num = lambda rows: sum(float(w) for _, w in rows if w.replace(".", "").isdigit())
    assert num(of["technical"]) == 55 and num(of["non_technical"]) == 45          # 기술 55 + 비기술 45
    names = [n for n, _ in of["technical"] + of["non_technical"]]
    assert "전력공급 여유" in names and "전력이용밀도" in names and "전력자립도" in names
    assert "매뉴얼" in chk["placeholder"] and "교체" in chk["placeholder"] and "고시" in chk["pass_source"]
    assert chk["in_scope_10mw"] is True and dc.run_all(base(it_mw=5.0))["checklist"]["in_scope_10mw"] is False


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


def test_tariff_hourly_rates_hand_check():
    d = dc.defaults()
    tid = "hvA_opt2"
    r = dc.rate_hourly(tid, d)
    add = 9.0 + 5.0
    assert len(r) == 8760
    M, H, DW = wxm.MONTH_OF_HOUR + 1, wxm.HOUR_OF_DAY, wxm.DAY_OF_YEAR % 7

    def at(month, hour, dow):
        i = int(np.where((M == month) & (H == hour) & (DW == dow))[0][0])
        return r[i]
    assert abs(at(7, 16, 1) - (229.0 + add)) < 1e-9          # 여름 평일 16시 = 최대부하
    assert abs(at(7, 3, 1) - (116.0 + add)) < 1e-9           # 경부하(22~08시)
    assert abs(at(7, 12, 1) - (163.8 + add)) < 1e-9          # 2026 개편: 11~15시는 중간부하로 이동
    assert abs(at(7, 19, 1) - (229.0 + add)) < 1e-9          # 2026 개편: 18~21시는 최대부하로 이동
    assert abs(at(1, 10, 1) - (204.6 + add)) < 1e-9          # 겨울 09~12시 최대부하
    assert abs(at(1, 13, 1) - (164.0 + add)) < 1e-9          # 겨울 중간부하
    assert abs(at(7, 16, 6) - (116.0 + add)) < 1e-9          # 일요일 전일 경부하(tariff.py 규칙)
    assert abs(at(7, 16, 5) - (163.8 + add)) < 1e-9          # 토요일 최대부하 → 중간부하
    assert abs(at(4, 12, 5) - (133.4 * 0.5 + add)) < 1e-9    # 봄 토요일 11~14시 50% 할인
    assert abs(at(4, 12, 1) - (133.4 + add)) < 1e-9          # 평일은 할인 없음
    # 선택Ⅲ는 기본요금이 더 비싸고 전력량요금은 더 싸다
    o = d["tariff"]["options"]
    assert o["hvA_opt1"]["basic_per_kw_month"] < o["hvA_opt2"]["basic_per_kw_month"] < o["hvA_opt3"]["basic_per_kw_month"]
    assert dc.rate_hourly("hvA_opt1", d).mean() > dc.rate_hourly("hvA_opt3", d).mean()
    assert o["hvB_opt2"]["estimated"] is True and o["hvA_opt2"]["estimated"] is False


def test_tariff_cost_basic_plus_energy():
    d = dc.defaults()
    p = base(tariff_id="hvA_opt2", include_vat=False)
    kw = np.full(8760, 10000.0)                              # 10MW 일정 부하
    pue_h = np.full(8760, 1.0)
    c = dc.tariff_cost(kw, 10000.0, pue_h, p, d)
    rate = dc.rate_hourly("hvA_opt2", d)
    expect = ((kw * rate).sum() + 10000.0 * 8320.0 * 12) * 1.027
    assert abs(c["total_won"] - expect) < 1.0
    assert abs(c["basic_won"] - 10000.0 * 8320.0 * 12 * 1.027) < 1.0
    assert abs(c["monthly_eok"].sum() * 1e8 - c["total_won"]) < 1.0 and len(c["monthly_eok"]) == 12
    v = dc.tariff_cost(kw, 10000.0, pue_h, dict(p, include_vat=True), d)
    assert abs(v["total_won"] / c["total_won"] - 1.1) < 1e-9
    s = dc.tariff_cost(kw, 10000.0, pue_h, dict(p, tariff_scale=1.1), d)
    assert abs(s["total_won"] / c["total_won"] - 1.1) < 1e-9
    # 계약전력은 설계 IT 부하 × 최대 PUE
    c2 = dc.tariff_cost(kw * 1.2, 10000.0, np.full(8760, 1.2), p, d)
    assert abs(c2["contract_kw"] - 12000.0) < 1e-9
    # 평균단가: 한전 요금표 모드는 단일단가 170원 가정과 다르고 대략 150~230원/kWh 범위
    r_k = dc.eval_cooling(_opt("a", .4, .4, .1), base(tariff_id="hvA_opt2"))
    assert 150 < r_k["avg_won_kwh"] < 230 and r_k["basic_eok"] > 0
    r_f = dc.eval_cooling(_opt("a", .4, .4, .1), base(tariff_mode="flat"))
    assert r_f["basic_eok"] == 0 and r_f["avg_won_kwh"] == base()["tariff"]


def test_hourly_pue_changes_monthly_cost():
    r = dc.eval_cooling(_opt("a", 0.40, 0.10, 0.1, 15.0), base(it_mw=10.0, util=1.0))
    m = r["monthly_mwh"]
    assert len(m) == 12 and abs(m.sum() - r["mwh"]) < 1e-6
    assert m[0] / 31 < m[7] / 31              # 겨울 외기냉방으로 1월 일평균 전력이 8월보다 낮음
    assert r["pue_min"] < r["pue_max"] and abs(r["monthly_cost_eok"].sum() - r["cost_eok"]) < 1e-9


def test_grid_factor_source_and_ndc_scenario():
    gi = dc.grid_factor_info()
    assert abs(gi["value"] - dc.grid_factor()) < 1e-12 and gi["source"] and "2023" in gi["year"]
    sc = dc.defaults()["grid_scenarios"]["ndc2030"]
    assert sc["low"] < sc["base"] < sc["high"] < gi["value"] and "Energies" in sc["note"] and "mdpi.com" in sc["note"]


def test_uncertainty_ranges():
    p = base()
    R = dc.run_all(p)
    U = R["uncertainty"]
    keys = {u["key"] for u in U["oat"]}
    assert keys == {"util", "other_loss", "tariff_scale", "lead_scale", "grid_factor"}
    for u in U["oat"]:
        assert u["전기료_낮음"] <= R["selected"]["cost_eok"] + 1e-9 <= u["전기료_높음"] + 2e-9
        assert u["탄소_낮음"] <= R["selected"]["carbon_t"] + 1e-6 <= u["탄소_높음"] + 2e-6
    by = {u["key"]: u for u in U["oat"]}
    assert by["util"]["전기료_낮음"] < by["util"]["전기료_높음"]
    assert abs(by["tariff_scale"]["전기료_낮음"] / R["selected"]["cost_eok"] - 0.9) < 1e-9
    assert abs(by["tariff_scale"]["전기료_높음"] / R["selected"]["cost_eok"] - 1.1) < 1e-9
    assert by["tariff_scale"]["탄소_낮음"] == by["tariff_scale"]["탄소_높음"]              # 요금은 탄소에 영향 없음
    assert by["grid_factor"]["전기료_낮음"] == by["grid_factor"]["전기료_높음"]
    assert abs(by["grid_factor"]["탄소_낮음"] / R["selected"]["carbon_t"] - 0.294 / p["grid_factor"]) < 1e-9
    assert by["lead_scale"]["지연비용_낮음"] < by["lead_scale"]["지연비용_높음"]
    cb = U["combined"]
    assert cb["낮음"]["cost_eok"] < cb["기준"]["cost_eok"] < cb["높음"]["cost_eok"]
    assert cb["낮음"]["carbon_t"] < cb["기준"]["carbon_t"] < cb["높음"]["carbon_t"]
    assert dc.run_all(p, with_uncertainty=False)["uncertainty"] is None


def test_uncertainty_brackets_user_inputs():
    # v4.5: 낮음/높음 절대 범위(0.5~0.9 등)가 사용자 입력 밖이면 낮음<=기준<=높음이 깨지던 문제
    p = base(util=1.0, other_loss=0.20, grid_factor=0.50)
    R = dc.run_all(p)
    for u in R["uncertainty"]["oat"]:
        assert u["낮음"] <= u["기준"] + 1e-12 <= u["높음"] + 2e-12, u["key"]
        assert u["전기료_낮음"] <= R["selected"]["cost_eok"] + 1e-9 <= u["전기료_높음"] + 2e-9, u["key"]
        assert u["탄소_낮음"] <= R["selected"]["carbon_t"] + 1e-6 <= u["탄소_높음"] + 2e-6, u["key"]
    cb = R["uncertainty"]["combined"]
    assert cb["낮음"]["cost_eok"] <= cb["기준"]["cost_eok"] <= cb["높음"]["cost_eok"]
    assert cb["낮음"]["pue"] <= cb["기준"]["pue"] <= cb["높음"]["pue"]


def test_flat_tariff_honors_tariff_scale():
    # v4.5: 단일단가(수동) 모드에서 불확실성의 '전기요금 단가 배율'이 죽은 입력이던 문제
    o = _opt("a", 0.4, 0.4, 0.1)
    a = dc.eval_cooling(o, base(tariff_mode="flat", tariff=100.0))
    b = dc.eval_cooling(o, base(tariff_mode="flat", tariff=100.0, tariff_scale=1.1))
    assert abs(b["cost_eok"] / a["cost_eok"] - 1.1) < 1e-12 and abs(b["avg_won_kwh"] - 110.0) < 1e-9
    U = dc.run_all(base(tariff_mode="flat"))["uncertainty"]["oat"]
    t = next(u for u in U if u["key"] == "tariff_scale")
    assert t["전기료_낮음"] < t["전기료_높음"]


def test_wet_bulb_domain_and_rate_cache():
    # 습구온도: 입력 영역(-20~50℃, RH 5~99%) 밖에서도 유한하고 건구 이하
    t, rh = np.meshgrid(np.arange(-40, 61, 5.0), np.array([0.0, 5, 50, 99, 100, 120]))
    tw = dc.wet_bulb(t, rh)
    assert np.isfinite(tw).all() and (tw <= t + 1e-12).all()
    # 시간별 요금 배열은 캐시되어 같은 객체를 돌려주되 수정 불가(캐시 오염 방지)
    a, b = dc.rate_hourly("hvA_opt2"), dc.rate_hourly("hvA_opt2")
    assert a is b and not a.flags.writeable
    scaled = dc.rate_hourly("hvA_opt2") * 1.1
    assert abs(dc.rate_hourly("hvA_opt2")[0] * 1.1 - scaled[0]) < 1e-12


def test_run_all_defaults_and_csv():
    R = dc.run_all(dc.default_inputs())
    assert R["recommended"]["id"] in ("dlc", "dlc_evap", "immersion")
    assert 1.05 < R["selected"]["pue"] < 1.6 and R["selected"]["tue"] < R["selected"]["pue"] * 1.1
    assert len(R["cooling"]) == 5 and len(R["power"]) == 4
    assert R["heat"]["households"] > 0
    # 계통 전원안 단가가 산업용(을) 계산 평균단가로 연동됨
    g = next(r for r in R["power"] if r["id"] == "grid")
    assert abs(g["cost_won_kwh"] - R["selected"]["avg_won_kwh"]) < 1e-9 and abs(g["energy_cost_eok"] - R["selected"]["cost_eok"]) < 1e-6
    rows = dc.csv_rows(R)
    assert len(rows) == 5 + 4 + 5 + 5          # v4.4: 냉각 5종, 불확실성 5행 추가


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
