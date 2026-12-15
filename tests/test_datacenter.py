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
    assert abs(h["offset_t"] - 26280 * 0.1301) < 1e-6           # v4.9: 한국지역난방공사 수도권 연계지사 36,136 kgCO2/TJ × 0.0036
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
    assert not any(v.get("estimated") for v in o.values())      # v4.11: 한전 2026-04-16 종합표 원표로 고압B 확정
    # 한전 원표 대조값(고압B 선택Ⅰ·Ⅱ·Ⅲ 여름 최대부하, 선택Ⅱ 겨울 경부하, 기본요금)
    assert (o["hvB_opt1"]["energy"]["summer"]["peak"], o["hvB_opt2"]["energy"]["summer"]["peak"], o["hvB_opt3"]["energy"]["summer"]["peak"]) == (242.9, 239.1, 237.5)
    assert o["hvB_opt2"]["energy"]["winter"]["off"] == 134.6
    assert (o["hvB_opt1"]["basic_per_kw_month"], o["hvB_opt2"]["basic_per_kw_month"], o["hvB_opt3"]["basic_per_kw_month"]) == (6630.0, 7380.0, 8190.0)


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


def test_r1_flat_monthly_cost_units():
    # v4.6 R1: 단일단가 모드 월별 전기요금이 1000배 작게(1e11) 나오던 단위 오류. 월 합 = 연 전기료(억원)
    r = dc.eval_cooling(_opt("a", 0.40, 0.10, 0.1, 15.0), base(it_mw=10.0, util=1.0, tariff_mode="flat", tariff=100.0))
    assert abs(r["monthly_cost_eok"].sum() - r["cost_eok"]) < 1e-9 and len(r["monthly_cost_eok"]) == 12
    assert abs(r["monthly_cost_eok"].sum() - r["mwh"] * 1000 * 100.0 / 1e8) < 1e-9

def _slow_rate(tid, d):
    """독립 구현: 일·시 단위 반복문으로 시간별 전력량요금(원/kWh). 벡터화 구현(_rate_calc)과 비교용."""
    tc = d["tariff"]
    e = tc["options"][tid]["energy"]
    mdays = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    out = []
    day = 0
    for m, nd in enumerate(mdays, start=1):
        for _ in range(nd):
            dow = day % 7
            for h in range(24):
                season = "winter" if m in (11, 12, 1, 2) else ("summer" if m in (6, 7, 8) else "spring_fall")
                per = tc["periods"]["winter" if season == "winter" else "summer_spring_fall"]
                band = "off" if h in per["off"] else ("peak" if h in per["peak"] else "mid")
                if dow == 6:
                    band = "off"
                elif dow == 5 and band == "peak":
                    band = "mid"
                r = e[season][band]
                if dow in (5, 6) and m in tc["weekend_discount"]["months"] and h in tc["weekend_discount"]["hours"]:
                    r *= tc["weekend_discount"]["factor"]
                out.append(r + 9.0 + 5.0)
            day += 1
    return np.array(out)


def test_r2_headline_hand_calc_kepco_and_units():
    d = dc.defaults()
    for tid in ("hvA_opt1", "hvA_opt2", "hvA_opt3", "hvB_opt1", "hvB_opt2", "hvB_opt3"):
        assert np.max(np.abs(_slow_rate(tid, d) - dc.rate_hourly(tid, d))) < 1e-9, tid
    # 헤드라인 1: IT 10MW 가동률 100%, 냉각·기타 0 -> PUE=1 일정. 연 전기료(억원) = [Σ rate_t × 10,000kW + 10,000kW × 기본요금 × 12] × 1.027 / 1e8
    p = base(it_mw=10.0, util=1.0, other_loss=0.0, tariff_id="hvA_opt2", include_vat=False)
    r = dc.eval_cooling(_opt("z", 0.0, 0.0, 0.0), p)
    expect = (_slow_rate("hvA_opt2", d).sum() * 10000.0 + 10000.0 * 8320.0 * 12) * 1.027 / 1e8
    assert abs(r["cost_eok"] - expect) < 1e-9 * expect and abs(r["pue"] - 1.0) < 1e-12
    assert abs(r["mwh"] - 87600.0) < 1e-6                       # 10MW × 8760h
    # 헤드라인 2: 기본 입력 20MW × 70% × 8760 × PUE -> MWh, 탄소(t) = MWh × kg/kWh, 물(m3) = IT MWh × L/kWh, 폐열 = IT MWh × 회수율 × 이용률
    R = dc.run_all(dc.default_inputs(), with_uncertainty=False)
    S = R["selected"]
    it_mwh = 20.0 * 0.7 * 8760
    assert abs(S["it_mwh"] - it_mwh) < 1e-9 and abs(S["mwh"] - it_mwh * S["pue"]) < 1e-6
    opt = next(o for o in d["cooling_options"] if o["id"] == S["id"])
    assert abs(S["carbon_t"] - it_mwh * S["pue"] * dc.grid_factor()) < 1e-6
    assert abs(S["water_m3"] - it_mwh * opt["wue_l_kwh"]) < 1e-6
    assert abs(R["heat"]["mwh_th"] - it_mwh * opt["heat_share"] * 0.7) < 1e-6
    assert abs(R["heat"]["households"] - R["heat"]["mwh_th"] / d["waste_heat"]["household"]["mwh_th_per_household_year"]) < 1e-9
    assert abs(S["capex_eok"] - 20.0 * opt["capex_eok_per_mw"]) < 1e-9
    crf15 = 0.06 * 1.06 ** 20 / (1.06 ** 20 - 1)      # 6%(예시값), 20년
    assert abs(S["capex_ann_eok"] - S["capex_eok"] * crf15) < 1e-9

def _raises(fn, exc=ValueError):
    try:
        fn()
    except exc:
        return True
    except Exception as e:      # noqa: BLE001
        raise AssertionError(f"기대한 {exc.__name__} 대신 {type(e).__name__}: {e}")
    return False


def _finite(x):
    if isinstance(x, dict):
        return all(_finite(v) for v in x.values())
    if isinstance(x, (list, tuple)):
        return all(_finite(v) for v in x)
    if isinstance(x, np.ndarray):
        return x.dtype.kind != "f" or bool(np.isfinite(x).all())
    if isinstance(x, float):
        return bool(np.isfinite(x))
    return True


def test_r3_boundaries_and_validation():
    # 0·아주 작은 값·아주 큰 값은 예외 없이 유한한 결과
    for k, vals in {"it_mw": (0.0, 1e-6, 1e9), "util": (0.0, 1e-6, 1.0), "rack_kw": (0.0, 1e-6, 1e9), "gfa_m2": (0.0, 1e-6, 1e9),
                    "grid_spare_mw": (0.0, 1e9), "other_loss": (0.0, 1e-6, 5.0), "tariff_scale": (0.0, 1e9), "grid_factor": (0.0, 1e9),
                    "target_months": (0.0, 1e9), "monthly_margin_eok": (0.0, 1e9), "mwh_th_per_hh": (0.0, 1e-6, 1e9), "heat_util": (0.0, 1.0)}.items():
        for v in vals:
            for extra in ({}, {"tariff_mode": "flat"}, {"use_epw": False}):
                assert _finite(dc.run_all(base(**{k: v}, **extra))), (k, v, extra)
    # 11개 관측소 전부, 지역·요금제·전원안·냉각방식 전부
    sts = dc.stations()
    assert len(sts) == 11
    for s in sts:
        assert _finite(dc.run_all(base(station=s["id"])))
    d = dc.defaults()
    for region in ("수도권", "비수도권"):
        for tid in d["tariff"]["options"]:
            for o in d["cooling_options"]:
                for po in d["power_options"]:
                    assert _finite(dc.run_all(base(region=region, tariff_id=tid, cooling_id=o["id"], power_id=po["id"], convert=True), with_uncertainty=False))
    # 음수·비유한·범위 밖 비율·알 수 없는 값 -> ValueError (조용히 음수 비용을 내지 않는다)
    for k, v in (("it_mw", -5.0), ("util", 1.5), ("util", -0.1), ("rack_kw", -1.0), ("other_loss", -0.1), ("tariff", -1.0), ("grid_factor", -1.0),
                 ("heat_util", 2.0), ("ppa_share", -1.0), ("it_mw", float("nan")), ("sigma_c", 0.0), ("target_months", -3.0), ("region", "서울"),
                 ("tariff_id", "zzz"), ("cooling_id", "zzz")):
        assert _raises(lambda: dc.run_all(base(**{k: v}))), (k, v)
    assert _raises(lambda: dc.run_all(base(), [])) and _raises(lambda: dc.run_all(base(), None, []))
    assert _raises(lambda: dc.crf(0.06, 0)) and abs(dc.crf(0.06, 1) - 1.06) < 1e-12 and dc.crf(0.0, 10) == 0.1
    assert abs(dc.crf(1e9, 15) - 1e9) / 1e9 < 1e-6 and abs(dc.crf(0.06, 1000) - 0.06) < 1e-9
    assert _raises(lambda: dc.hours_below("수도권", 10.0, sigma=0.0))
    bad = _opt("b", 0.4, 0.1, 1.0)                                  # 서버 팬 비중 100% -> ITUE 정의 불가
    assert _raises(lambda: dc.eval_cooling(bad, base()))
    assert _raises(lambda: dc.eval_cooling(_opt("b", -0.4, 0.1, 0.1), base()))
    # 기간 1년/최대: 자산 수명 1년·1000년
    for yrs in (1, 1000):
        dd = dc.defaults()
        dd["general"]["asset_life_years"] = yrs
        r = dc.eval_cooling(_opt("a", 0.4, 0.4, 0.1), base(), dd)
        assert np.isfinite(r["capex_ann_eok"]) and r["capex_ann_eok"] >= r["capex_eok"] * 0.06 - 1e-9
    # 할인율 0% / 극단값
    for rate in (0.0, 1e-9, 0.5, 10.0):
        dd = dc.defaults()
        dd["general"]["discount_rate"] = rate
        assert np.isfinite(dc.eval_cooling(_opt("a", 0.4, 0.4, 0.1), base(), dd)["total_ann_eok"])
    # 불확실성 가동률이 이미 100% 이상 쪽(1.0)이어도 높음 <= 1
    R = dc.run_all(base(util=1.0))
    assert all(u["높음"] <= 1.0 + 1e-12 for u in R["uncertainty"]["oat"] if u["key"] == "util")

def test_r4_ui_combinations():
    # v4.6 R4: AppTest 로 모든 선택지(관측소 11·요금제 4·전원 4·냉각 6·지역 2·라디오 2·체크박스)를 한 번 이상 실행, 예외·st.error 없음
    from streamlit.testing.v1 import AppTest
    src = "import sys\nsys.path.insert(0, %r)\nimport ui_datacenter\nui_datacenter.page_datacenter()\n" % os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")

    def go(acts):
        at = AppTest.from_string(src, default_timeout=120)
        at.run()
        for kind, key, val in acts:
            w = getattr(at, kind)(key=key)
            w.select_index(val) if kind == "selectbox" and isinstance(val, int) else w.set_value(val)
            at.run()
        assert not at.exception and not at.error, (acts, [e.value for e in at.exception], [e.value for e in at.error])
        return at
    at0 = go([])
    n = {k: len(at0.selectbox(key=k).options) for k in ("dc.st", "dc.ti", "dc.pw", "dc.sel", "dc.rg")}
    assert n == {"dc.st": 11, "dc.ti": 6,"dc.pw": 4, "dc.sel": 6, "dc.rg": 2}
    gm1 = at0.radio(key="dc.gm").options[1]
    for k, cnt in n.items():
        for i in range(cnt):
            go([("selectbox", k, i)])
    go([("radio", "dc.tmode", "단일단가(수동)"), ("radio", "dc.gm", gm1), ("selectbox", "dc.rg", 1), ("selectbox", "dc.sel", 5)])
    go([("selectbox", "dc.ti", 0), ("checkbox", "dc.vat", True), ("checkbox", "dc.cv", True), ("checkbox", "dc.hc", False), ("checkbox", "dc.rd", False)])
    go([("number_input", "dc.it", 0.5), ("number_input", "dc.rk", 10.0), ("number_input", "dc.ut", 10.0), ("number_input", "dc.gfa", 100.0), ("number_input", "dc.gs", 0.0)])
    go([("number_input", "dc.it", 500.0), ("number_input", "dc.rk", 150.0), ("number_input", "dc.ut", 100.0), ("number_input", "dc.ol", 0.0), ("selectbox", "dc.pw", 1), ("number_input", "dc.ps", 100.0)])
    go([("radio", "dc.tmode", "단일단가(수동)"), ("number_input", "dc.tf", 0.0), ("selectbox", "dc.pw", 2)])
    go([("number_input", "dc.tm", 0.0), ("number_input", "dc.mm", 0.0), ("number_input", "dc.hu", 0.0), ("number_input", "dc.hh", 0.5), ("selectbox", "dc.sel", 2)])
    go([("selectbox", "dc.pw", 3), ("checkbox", "dc.cv", True), ("number_input", "dc.hm", 2.0), ("number_input", "dc.ld", 1.0), ("selectbox", "dc.sel", 4)])

def test_r5_json_code_consistency():
    d = dc.defaults()
    i, u, g = d["inputs"], d["uncertainty"], d["general"]
    p = dc.default_inputs()
    assert (p["it_mw"], p["util"], p["gfa_m2"], p["grid_spare_mw"], p["ppa_share"]) == (i["it_mw"], i["util"], i["gfa_m2"], i["grid_spare_mw"], i["ppa_share"])
    # 같은 값이 JSON 여러 곳에 있는 경우 서로 일치
    # v4.9: 중복 숫자 삭제 — 불확실성 배열의 가운데(기준) 값은 null, PPA 비중은 inputs.ppa_share 하나
    assert all(u[k][1] is None for k in ("util", "other_loss", "tariff_scale", "lead_scale", "grid_factor"))
    assert u["grid_factor"][0] == d["grid_scenarios"]["ndc2030"]["base"] and u["grid_factor"][2] == d["grid_scenarios"]["previous_official"]["value"]
    assert "renewable_share" not in next(o for o in d["power_options"] if o["id"] == "ppa")
    ppa = next(r for r in dc.run_all(dict(p, ppa_share=i["ppa_share"]), with_uncertainty=False)["power"] if r["id"] == "grid_ppa" or r["id"] == "ppa")
    assert abs(ppa["clean_share"] - i["ppa_share"]) < 1e-12
    assert abs(g["grid_factor_fallback"] - dc.grid_factor()) < 1e-12
    assert d["_meta"]["checklist_label"] == d["checklist"]["label"]
    assert abs(sum(d["checklist"]["weights"].values()) - 100.0) < 1e-9
    assert d["climate"]["default_station"] in [s["id"] for s in dc.stations(d)]
    names = d["climate"]["station_names_ko"]
    assert all(any(("_" + k) in s["id"] or s["id"].split("_")[2].startswith(k) for s in dc.stations(d)) for k in names)
    assert all(not s["label"].startswith(s["id"].split("_")[2].split(".")[0]) or "WMO" in s["label"] for s in dc.stations(d))
    assert len({s["label"] for s in dc.stations(d)}) == 11                  # 수원 공항/기상대 등 라벨이 서로 구분됨
    # 냉각방식 행에 코드가 읽는 모든 키가 있고 값 범위가 유효
    for o in d["cooling_options"]:
        for k in ("id", "name", "cool_design", "cool_econ", "econ_threshold_c", "econ_basis", "fan_share", "wue_l_kwh", "capex_eok_per_mw",
                  "min_rack_kw", "max_rack_kw", "heat_share", "load_kn_m2"):
            assert k in o, (o["id"], k)
        dc.validate_option(o)
        assert o["min_rack_kw"] <= o["max_rack_kw"] and o["cool_econ"] <= o["cool_design"] and o["econ_basis"] in ("dry", "wet")
    # 요금제: 계절·부하대 단가가 모두 있고 최대 >= 중간 >= 경부하
    for tid, t in d["tariff"]["options"].items():
        for s in ("summer", "spring_fall", "winter"):
            assert t["energy"][s]["off"] <= t["energy"][s]["mid"] <= t["energy"][s]["peak"], (tid, s)
    # 화면 기본 입력이 default_inputs 와 일치 (AppTest 기본 렌더)
    from streamlit.testing.v1 import AppTest
    src = "import sys\nsys.path.insert(0, %r)\nimport ui_datacenter\nui_datacenter.page_datacenter()\n" % os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
    at = AppTest.from_string(src, default_timeout=120).run()
    nv = {k: at.number_input(key=k).value for k in ("dc.it", "dc.rk", "dc.ut", "dc.gfa", "dc.gs", "dc.ol", "dc.ps", "dc.tm", "dc.mm", "dc.hu", "dc.hh", "dc.hm", "dc.ld")}
    assert abs(nv["dc.it"] - p["it_mw"]) < 1e-12 and abs(nv["dc.rk"] - p["rack_kw"]) < 1e-12 and abs(nv["dc.ut"] / 100 - p["util"]) < 1e-12
    assert nv["dc.gfa"] == p["gfa_m2"] and nv["dc.gs"] == p["grid_spare_mw"] and abs(nv["dc.ol"] - p["other_loss"]) < 1e-12
    assert abs(nv["dc.ps"] / 100 - p["ppa_share"]) < 1e-12 and nv["dc.tm"] == p["target_months"] and nv["dc.mm"] == p["monthly_margin_eok"]
    assert abs(nv["dc.hu"] / 100 - p["heat_util"]) < 1e-12 and nv["dc.hh"] == p["mwh_th_per_hh"]
    assert nv["dc.hm"] == p["height_m"] and nv["dc.ld"] == p["load_kn_m2"]
    assert abs(at.number_input(key="dc.gf.현행(공표값)").value - p["grid_factor"]) < 1e-12
    cap = " ".join(c.value for c in at.caption)
    assert "기후환경 9원" in cap and "연료비조정 5원" in cap and "전력기금 2.7%" in cap          # 화면 문구가 JSON 값에서 만들어짐

def test_r6_monotonic_perturbation():
    # v4.6 R6: 입력을 ±10% 바꾸면 관련 출력이 기대 방향으로 움직이고, 죽은 입력이 없다
    def out(**kw):
        R = dc.run_all(base(cooling_id="dlc", **kw), with_uncertainty=False)
        S = R["selected"]
        return {"cost": S["cost_eok"], "carbon": S["carbon_t"], "water": S["water_m3"], "pue": S["pue"], "capex": S["capex_ann_eok"],
                "delay": R["power_selected"]["delay_cost_eok"], "heat": R["heat"]["mwh_th"], "hh": R["heat"]["households"], "off": R["heat"]["offset_t"]}
    b = base()
    expect = {"it_mw": {"cost": 1, "carbon": 1, "water": 1, "capex": 1, "heat": 1, "hh": 1, "off": 1},
              "util": {"cost": 1, "carbon": 1, "water": 1, "heat": 1},
              "other_loss": {"cost": 1, "carbon": 1, "pue": 1},
              "tariff_scale": {"cost": 1}, "grid_factor": {"carbon": 1}, "lead_scale": {"delay": 1},
              "target_months": {"delay": -1}, "monthly_margin_eok": {"delay": 1},
              "mwh_th_per_hh": {"hh": -1}, "heat_util": {"heat": 1, "hh": 1, "off": 1}}
    for k, eff in expect.items():
        lo, hi = out(**{k: b[k] * 0.9}), out(**{k: b[k] * 1.1})
        for m, sgn in eff.items():
            assert sgn * (hi[m] - lo[m]) > 0, (k, m, lo[m], hi[m])
    # 단일단가 모드의 단가, 폴백(EPW 없음) 모드의 sigma_c 도 반응
    assert out(tariff_mode="flat", tariff=153.0)["cost"] < out(tariff_mode="flat", tariff=187.0)["cost"]
    assert out(use_epw=False, sigma_c=4.5)["cost"] != out(use_epw=False, sigma_c=5.5)["cost"]
    # 건물 전환 입력(층고·하중)은 convert 켰을 때만 판정이 바뀐다
    lo = dc.run_all(base(convert=True, height_m=4.0), with_uncertainty=False)["building"]
    hi = dc.run_all(base(convert=True, height_m=4.4), with_uncertainty=False)["building"]
    assert lo["height_status"] == "warn" and hi["height_status"] == "pass"
    assert dc.run_all(base(convert=False))["building"] is None
    # 점검표: 연면적↑ → 밀도 점수↑, 계통 여유↑ → 점수↑ (구간을 넘는 크기로)
    c = lambda **kw: dc.run_all(base(cooling_id="dlc", **kw), with_uncertainty=False)["checklist"]["total"]
    assert c(gfa_m2=10000.0) < c(gfa_m2=60000.0) and c(grid_spare_mw=5.0) < c(grid_spare_mw=100.0)
    # 냉각방식 표 값
    d = dc.defaults()
    for key, sgn, met in (("cool_design", 1, "pue"), ("cool_econ", 1, "pue"), ("econ_threshold_c", -1, "pue"), ("fan_share", 1, "tue"),
                          ("wue_l_kwh", 1, "water_m3"), ("capex_eok_per_mw", 1, "capex_eok"), ("heat_share", 1, "mwh_th")):
        vals = []
        for f in (0.9, 1.1):
            opts = [dict(o) for o in d["cooling_options"]]
            o = next(o for o in opts if o["id"] == "dlc")
            o[key] = o[key] * f
            R = dc.run_all(base(cooling_id="dlc"), opts, with_uncertainty=False)
            vals.append(R["heat"]["mwh_th"] if met == "mwh_th" else R["selected"][met])
        assert sgn * (vals[1] - vals[0]) > 0, (key, vals)

def test_r7_numerical_stability():
    # 자본회수계수: 큰 할인율·긴 기간 오버플로 없음, 작은 r 은 1/n 으로 연속, 기존 식과 1e-9 상대오차 내 일치
    for r, n in ((0.06, 15), (0.0, 15), (0.5, 40), (0.001, 30)):
        ref = 1.0 / n if r == 0 else r * (1 + r) ** n / ((1 + r) ** n - 1)
        assert abs(dc.crf(r, n) - ref) <= 1e-9 * ref, (r, n)
    assert dc.crf(10.0, 1000) == 10.0 and np.isfinite(dc.crf(1e300, 1000)) and abs(dc.crf(1e-12, 15) * 15 - 1.0) < 1e-9
    assert abs(dc.crf(1e-12, 15) - dc.crf(0.0, 15)) < 1e-9
    # 월별 합 = 연 합 (12월 마지막 시간까지 포함), 연말 시간 인덱스
    r = dc.eval_cooling(_opt("a", 0.40, 0.10, 0.1, 15.0), base(it_mw=10.0, util=1.0))
    assert abs(r["monthly_mwh"].sum() - r["mwh"]) < 1e-9 * r["mwh"] and r["monthly_mwh"][11] > 0 and len(r["pue_h"]) == 8760
    assert np.isfinite(r["pue_h"]).all() and abs(float(np.mean(r["pue_h"])) - r["pue"]) < 1e-15
    # 요금 배열: 8760 전부 양수·유한, 1월 1일 0시(첫 시간)와 12월 31일 23시(마지막 시간)가 요금표에 포함
    for tid in dc.defaults()["tariff"]["options"]:
        rt = dc.rate_hourly(tid)
        assert len(rt) == 8760 and np.isfinite(rt).all() and (rt > 0).all()
    # IT 부하 0 이면 비용·탄소 0, 평균단가 0(0 나눗셈 없음), 점검표도 유한
    z = dc.run_all(base(it_mw=0.0))
    assert z["selected"]["cost_eok"] == 0.0 and z["selected"]["avg_won_kwh"] == 0.0 and np.isfinite(z["checklist"]["total"])
    # 연면적 0 → 밀도 무한대 대신 최저 점수 구간, 계통 여유 0
    assert np.isfinite(dc.run_all(base(gfa_m2=0.0))["checklist"]["total"])
    # 불확실성은 사용자 정의 전원안 목록(계통 없음 포함)에서도 동작
    po = [o for o in dc.defaults()["power_options"] if o["id"] != "grid"]
    R = dc.run_all(base(power_id="sofc"), None, po)
    assert np.isfinite(R["uncertainty"]["combined"]["높음"]["delay_cost_eok"])

def test_r8_cache_isolation():
    import copy
    # EPW 캐시: 호출자가 배열·dict 를 고치려 해도(읽기 전용) 다음 계산이 오염되지 않고, weather.load 캐시와 메모리를 공유하지 않는다
    w1 = dc.get_wx(base())
    ref = w1["tdb"].copy()
    for arr in (w1["tdb"], w1["twb"]):
        assert not arr.flags.writeable
        try:
            arr[:] = 99.0
            raise AssertionError("읽기 전용 배열이 수정됨")
        except ValueError:
            pass
    w1["label"] = "오염"
    w2 = dc.get_wx(base())
    assert w2["label"] != "오염" and np.array_equal(w2["tdb"], ref)
    import os as _os
    assert not np.shares_memory(wxm.load(_os.path.join(dc.db.WEATHER_DIR, w2["file"])).tdb, w2["tdb"])
    # 결과 객체를 고쳐도 다음 호출이 영향받지 않음 (입력이 다른 두 호출 + 같은 입력 재호출)
    pa, pb = base(it_mw=10.0, util=1.0, station=dc.stations()[0]["id"]), base(it_mw=30.0, util=0.5, station=dc.stations()[-1]["id"])
    o = _opt("a", 0.40, 0.12, 0.1, 15.0)
    a1 = dc.eval_cooling(o, pa)
    a1_ref = copy.deepcopy(a1)
    a1["pue_h"][:] = 0.0
    a1["monthly_cost_eok"][:] = -1.0
    a1["monthly_mwh"][:] = -1.0
    b = dc.eval_cooling(o, pb)
    a2 = dc.eval_cooling(o, pa)
    assert a2["pue"] == a1_ref["pue"] and np.array_equal(a2["pue_h"], a1_ref["pue_h"]) and np.array_equal(a2["monthly_cost_eok"], a1_ref["monthly_cost_eok"])
    assert b["mwh"] != a2["mwh"]                                    # 입력이 다르면 결과도 다르다(캐시 키에 입력 반영)
    # 요금 배열 캐시: 읽기 전용이고 외부 d(내용 동일)로 불러도 같은 값, 내용이 다르면 별도 계산
    d = dc.defaults()
    r0 = dc.rate_hourly("hvA_opt2").copy()
    assert np.array_equal(dc.rate_hourly("hvA_opt2", d), r0)
    d2 = dc.defaults()
    d2["tariff"]["adders_per_kwh"]["fuel_adjust"] = 105.0
    r2 = dc.rate_hourly("hvA_opt2", d2)
    assert abs(r2[0] - r0[0] - 100.0) < 1e-9 and np.array_equal(dc.rate_hourly("hvA_opt2"), r0)       # 캐시 키: 요금표 내용
    try:
        dc.rate_hourly("hvA_opt2")[0] = 0.0
        raise AssertionError("요금 캐시가 수정됨")
    except ValueError:
        pass
    # defaults()/grid_factor_info() 는 매번 새 복사본
    x = dc.defaults()
    x["general"]["discount_rate"] = 9.9
    x["cooling_options"][0]["fan_share"] = 0.9
    assert dc.defaults()["general"]["discount_rate"] == 0.06 and dc.defaults()["cooling_options"][0]["fan_share"] == 0.10
    # run_all 은 입력 p, 냉각방식 목록을 바꾸지 않는다
    p, opts = base(), copy.deepcopy(dc.defaults()["cooling_options"])
    p0, opts0 = copy.deepcopy(p), copy.deepcopy(opts)
    dc.run_all(p, opts)
    assert p == p0 and opts == opts0
    R1 = dc.run_all(base(it_mw=10.0))
    R1["selected"]["pue_h"][:] = 0.0
    R1["cooling"][0]["pue_h"][:] = 0.0
    assert dc.run_all(base(it_mw=10.0))["selected"]["pue_h"].min() > 1.0

def _fuzz_inputs(rng, sts, d):
    p = dc.default_inputs()
    p.update(it_mw=rng.choice([rng.uniform(0.5, 5), rng.uniform(5, 100), rng.uniform(100, 600)]), util=rng.uniform(0.1, 1.0),
             rack_kw=rng.uniform(d["rack"]["min_kw"], d["rack"]["max_kw"]), region=rng.choice(["수도권", "비수도권"]),
             gfa_m2=rng.choice([rng.uniform(100, 1e4), rng.uniform(1e4, 1e6)]), grid_spare_mw=rng.choice([0.0, rng.uniform(0, 500)]),
             other_loss=rng.uniform(0, 0.3), station=rng.choice(sts), use_epw=rng.random() < 0.9,
             tariff_mode=rng.choice(["kepco", "kepco", "flat"]), tariff_id=rng.choice(list(d["tariff"]["options"])), include_vat=rng.random() < 0.5,
             tariff=rng.uniform(50, 400), tariff_scale=rng.uniform(0.5, 1.5), lead_scale=rng.uniform(0.3, 2.0), grid_factor=rng.uniform(0.0, 1.0),
             target_months=rng.uniform(0, 120), monthly_margin_eok=rng.uniform(0, 10), heat_util=rng.uniform(0, 1), mwh_th_per_hh=rng.uniform(0.5, 20),
             convert=rng.random() < 0.5, height_m=rng.uniform(2, 8), load_kn_m2=rng.uniform(1, 30),
             cooling_id=rng.choice([None] + [o["id"] for o in d["cooling_options"]]), power_id=rng.choice([o["id"] for o in d["power_options"]]),
             ppa_share=rng.uniform(0, 1), has_heat_customer=rng.random() < 0.7, replace_district_heat=rng.random() < 0.7)
    return p


def _rel(a, b, tol=1e-9):
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def test_r10_property_fuzz():
    import random
    d = dc.defaults()
    sts = [s["id"] for s in dc.stations(d)]
    for seed, n in ((20261214, 120), (7, 100), (11, 100)):
        rng = random.Random(seed)
        for i in range(n):
            p = _fuzz_inputs(rng, sts, d)
            R = dc.run_all(p)
            tag = (seed, i)
            S, U, c, h = R["selected"], R["uncertainty"], R["checklist"], R["heat"]
            for r in R["cooling"]:
                assert min(r["cost_eok"], r["carbon_t"], r["water_m3"], r["capex_eok"], r["mwh"]) >= 0, tag
                assert _rel(r["total_ann_eok"], r["cost_eok"] + r["capex_ann_eok"]) and 0 <= r["econ_fraction"] <= 1, tag
                assert r["pue_min"] - 1e-12 <= r["pue"] <= r["pue_max"] + 1e-12 and r["pue"] >= 1 + p["other_loss"] - 1e-12 and r["tue"] >= r["pue"] - 1e-12, tag
                assert _rel(r["monthly_cost_eok"].sum(), r["cost_eok"]) and _rel(r["monthly_mwh"].sum(), r["mwh"]), tag
                assert _rel(r["avg_won_kwh"] * r["mwh"] * 1000 / 1e8, r["cost_eok"]) and _rel(r["mwh"], r["it_mwh"] * r["pue"]), tag
                assert _rel(r["carbon_t"], r["mwh"] * p["grid_factor"]) and _rel(r["water_m3"], r["it_mwh"] * r["wue"]), tag
                assert r["suitable"] == (p["rack_kw"] <= r["max_rack_kw"]) and r["in_range"] == (r["suitable"] and p["rack_kw"] >= r["min_rack_kw"]), tag
                if p["tariff_mode"] == "kepco":
                    assert _rel(r["contract_kw"], p["it_mw"] * 1000 * r["pue_max"]), tag
            ok = [r for r in R["cooling"] if r["in_range"]]
            if ok:
                assert R["recommended"]["in_range"] and _rel(R["recommended"]["total_ann_eok"], min(r["total_ann_eok"] for r in ok), 1e-12), tag
            else:
                assert R["recommended"] is None, tag
            for r in R["power"]:
                assert r["delay_months"] >= 0 and r["delay_cost_eok"] >= 0 and r["energy_cost_eok"] >= 0 and 0 <= r["clean_share"] <= 1, tag
                assert _rel(r["delay_cost_eok"], max(0.0, r["lead_months"] - p["target_months"]) * p["monthly_margin_eok"]), tag
                assert _rel(r["energy_cost_eok"], S["mwh"] * 1000 * r["cost_won_kwh"] / 1e8), tag
            assert h["mwh_th"] >= 0 and 0 <= h["heat_ratio"] <= 1 and h["offset_t"] >= 0 and h["households"] >= 0, tag
            if not p["has_heat_customer"]:
                assert h["households"] == 0 and h["offset_t"] == 0, tag
            assert _rel(c["total"], sum(i["점수"] * i["배점비중"] for i in c["items"]) / sum(i["배점비중"] for i in c["items"]))
            assert all(0 <= i["점수"] <= 100 for i in c["items"]) and 0 <= c["total"] <= 100 and c["passed"] == (c["total"] >= c["pass_line"]), tag
            assert (R["building"] is not None) == bool(p["convert"]), tag
            for u in U["oat"]:
                assert u["낮음"] <= u["기준"] + 1e-12 <= u["높음"] + 2e-12, (tag, u["key"])
                assert u["전기료_낮음"] <= S["cost_eok"] * (1 + 1e-9) + 1e-9 and S["cost_eok"] <= u["전기료_높음"] * (1 + 1e-9) + 1e-9, (tag, u["key"])
                assert u["탄소_낮음"] <= S["carbon_t"] * (1 + 1e-9) + 1e-9 and S["carbon_t"] <= u["탄소_높음"] * (1 + 1e-9) + 1e-9, (tag, u["key"])
            cb = U["combined"]
            for k in ("cost_eok", "carbon_t", "delay_cost_eok", "pue"):
                assert cb["낮음"][k] <= cb["기준"][k] * (1 + 1e-9) + 1e-9 and cb["기준"][k] <= cb["높음"][k] * (1 + 1e-9) + 1e-9, (tag, k)
            assert _rel(cb["기준"]["cost_eok"], S["cost_eok"]) and _rel(cb["기준"]["carbon_t"], S["carbon_t"]), tag


def test_r10_no_heat_customer_means_no_households():
    # v4.6 R10: 열수요처가 없는데 난방 세대·탄소 상쇄가 계속 계산되던 문제 (회수 열량만 남기고 세대·상쇄는 0)
    p = base(it_mw=10.0, util=1.0, heat_util=0.5, mwh_th_per_hh=8.0, has_heat_customer=False)
    opt = _opt("l", 0.2, 0.2, 0.04, heat=0.6)
    row = dc.eval_cooling(opt, p)
    h = dc.waste_heat(p, row, opt)
    assert abs(h["mwh_th"] - 26280.0) < 1e-6 and h["households"] == 0.0 and h["offset_t"] == 0.0
    h2 = dc.waste_heat(dict(p, has_heat_customer=True), row, opt)
    assert abs(h2["households"] - 3285.0) < 1e-9 and abs(h2["offset_t"] - 26280 * 0.1301) < 1e-6

def test_r9_doc_matches_code_and_json():
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    doc = open(os.path.join(root, "docs", "datacenter_precheck.md"), encoding="utf-8").read()
    d = dc.defaults()
    n_tests = sum(1 for k, v in globals().items() if k.startswith("test_") and callable(v))
    m = re.search(r"tests/test_datacenter\.py` 검증 (\d+)건", doc)
    assert m and int(m.group(1)) == n_tests, (m and m.group(1), n_tests)
    m = re.search(r"\| 최종 \| 전체 \| (\d+)/(\d+) \|", doc)
    assert m and int(m.group(1)) == int(m.group(2)) == n_tests, "v4.6 표의 최종 테스트 수"
    g, t, ck = d["general"], d["tariff"], d["checklist"]
    assert f"할인율 {g['discount_rate']*100:g}%, {g['asset_life_years']}년" in doc
    assert f"MWh_th ÷ {d['waste_heat']['household']['mwh_th_per_household_year']:g}" in doc
    assert f"통과점수 수도권 {ck['pass_score']['수도권']:g} / 비수도권 {ck['pass_score']['비수도권']:g}" in doc
    assert f"기후환경 {t['adders_per_kwh']['climate_env']:g}원" in doc and f"연료비조정 {t['adders_per_kwh']['fuel_adjust']:g}원" in doc and f"전력기금 {t['fund_rate']*100:g}%" in doc
    assert f"{dc.grid_factor():.4f}" in doc
    sc = d["grid_scenarios"]["ndc2030"]
    assert f"{sc['low']:.3f}~{sc['high']:.3f}, 기준 {sc['base']:.3f}" in doc
    assert f"{len(dc.stations(d))}개 관측소" in doc
    assert f"UPS·배전 손실 {g['other_loss_per_it']:g}" in doc
    # 산식 문장이 코드와 같은 구조: 계약전력 = IT 설계부하 × 최대 PUE, 지연비용, 폐열, 자본회수계수
    for s in ("IT 설계부하 × 최대 PUE", "max(0, 확보개월 - 목표개월) × 월 손실 마진", "IT 에너지 × 회수율 × 이용률", "TUE = PUE × ITUE", "ITUE = 1/(1 - 서버 팬 비중)"):
        assert s in doc, s

def test_v47_json_groups_flatten_and_pinned_defaults():
    # v4.7: JSON 을 sourced/assumed 로 나눠 적었지만 코드가 읽는 평평한 구조와 (WUE·설비투자·월평균 외기온을 뺀) 모든 값은 v4.6 과 같다.
    d = dc.defaults()
    by = {o["id"]: o for o in d["cooling_options"]}
    v46 = {  # id: (cool_design, cool_econ, econ_threshold_c, econ_basis, fan_share, min, max, heat_share, load)
        "air_chiller": (0.40, 0.40, None, "dry", 0.10, 0.0, 30.0, 0.0, 7.5), "air_econ": (0.40, 0.12, 12.0, "dry", 0.10, 0.0, 30.0, 0.0, 7.5),
        "dlc": (0.22, 0.06, 22.0, "dry", 0.04, 30.0, 140.0, 0.60, 12.0), "dlc_evap": (0.20, 0.06, 24.0, "wet", 0.04, 30.0, 140.0, 0.55, 12.0),
        "immersion": (0.10, 0.05, 25.0, "dry", 0.0, 50.0, 150.0, 0.70, 16.0)}
    assert set(by) == set(v46)
    for i, exp in v46.items():
        o = by[i]
        got = (o["cool_design"], o["cool_econ"], o["econ_threshold_c"], o["econ_basis"], o["fan_share"], o["min_rack_kw"], o["max_rack_kw"], o["heat_share"], o["load_kn_m2"])
        assert got == exp, (i, got)
        assert "sourced" not in o and "assumed" not in o and o["source"] and "http" in o["source"], i
    # v4.7 에서 출처 값으로 바꾼 값(LBNL 2024 그림 4.4 판독, Terrapin 2026 두 자료 교차 × 환율 1,422.16원)
    wue = {"air_chiller": 2.9, "air_econ": 1.3, "dlc": 0.05, "dlc_evap": 2.0, "immersion": 0.05}
    cap = {"air_chiller": 24.9, "air_econ": 24.9, "dlc": 42.7, "dlc_evap": 42.7, "immersion": 49.8}
    for i in by:
        assert by[i]["wue_l_kwh"] == wue[i] and by[i]["capex_eok_per_mw"] == cap[i], i
    # 설비투자는 냉각 시스템만이므로 MW당 24.9억 = 1.75백만 달러 × 1,422.16원 (범위 중간값)
    assert abs(1.75 * 1422.16 / 100 - 24.9) < 0.05 and abs(3.0 * 1422.16 / 100 - 42.7) < 0.05 and abs(3.5 * 1422.16 / 100 - 49.8) < 0.05
    assert d["general"]["grid_factor_fallback"] == 0.4173 and "sourced" not in d["general"]
    mm = d["climate"]["monthly_mean_c"]
    assert set(mm) == {"수도권", "비수도권"} and all(len(v) == 12 for v in mm.values())
    assert _raises(lambda: dc.run_all(base(region="source"))) and _raises(lambda: dc.run_all(base(region="values")))
    # EPW 월평균과 JSON 값이 어긋나지 않는다(수도권 서울 EPW 와 ±1.5℃ 이내)
    import glob
    from core import db
    wx = dc.get_wx(base())
    days = dc.MONTH_DAYS
    i0 = 0
    for m, nd in enumerate(days):
        seoul = float(np.mean(wx["tdb"][i0:i0 + nd * 24]))
        assert abs(seoul - mm["수도권"][m]) < 1.5, (m, seoul, mm["수도권"][m])
        i0 += nd * 24


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
