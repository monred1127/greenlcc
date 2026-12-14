"""재건축 에너지 절감 예측(core/rebuild_energy.py) 검증.
실행: .venv\\Scripts\\python.exe tests\\test_rebuild_energy.py
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import rebuild_energy as re_  # noqa: E402


def test_decomposition_reproduces_table_cell():
    m = re_.model()
    gu, dec, h = "노원구", "pre1990", "district"
    p = m.predict(gu, 1988, h, indiv_corr=False)
    f = m.gu_factor(gu, h)
    b = m.base[(dec, h)]
    # 손계산: 1월 난방 = (공용+세대 난방 서울 표 1월) x 구 계수
    hand = (b["heating_common_per_m2"][0] + b["heating_unit_per_m2"][0]) * f["난방"]
    assert abs(p["monthly"]["난방"][0] - hand) < 1e-9
    # 서울 표 셀 자체: 지역난방 pre1990 1월 난방공용 = 724원/㎡ (CSV), 세대 난방 2094
    assert abs(b["heating_common_per_m2"][0] - 724.0) < 1.5 and abs(b["heating_unit_per_m2"][0] - 2094.0) < 120
    # 구 계수 1이면 표 셀과 동일
    m.gu_f[("테스트구", h)] = {k: 1.0 for k in re_.ITEMS}
    q = m.predict("테스트구", 1988, h, indiv_corr=False)
    assert abs(q["monthly"]["전기"][0] - (b["elec_common_per_m2"][0] + b["elec_unit_per_m2"][0])) < 1e-9
    del m.gu_f[("테스트구", h)]


def test_negative_clipping_and_interpolation():
    assert re_.clip_nonneg(-5.0) == 0.0 and re_.clip_nonneg(float("nan")) == 0.0
    assert list(re_.clip_nonneg([1.0, -2.0, 3.0])) == [1.0, 0.0, 3.0]
    a = re_.fill_months({12: 12.0, **{i: float(i) for i in range(1, 10)}})
    assert abs(a[9] - 10.0) < 1e-9 and abs(a[10] - 11.0) < 1e-9 and a[0] == 1.0
    m = re_.model()
    for b in m.base.values():
        assert all((v >= 0).all() for v in b.values())


def test_heat_energy_aggregation():
    items = {"난방": 100.0, "급탕": 20.0, "가스": 5.0}
    assert re_.heat_energy(items) == 125.0
    p = re_.model().predict("강남구", 2015, "district")
    mo = p["monthly"]
    assert np.allclose(mo["열에너지"], mo["난방"] + mo["급탕"] + mo["가스"])
    assert np.allclose(mo["합계"], mo["열에너지"] + mo["전기"] + mo["수도"])
    assert abs(p["annual"]["열에너지"] - mo["열에너지"].sum()) < 1e-9


def test_savings_sign_logic():
    s = re_.savings({"a": 10.0, "b": 5.0}, {"a": 4.0, "b": 8.0})
    assert s["a"] == 6.0 and s["b"] == -3.0
    assert re_.sign_label(6) == "절감" and re_.sign_label(-3).startswith("증가") and re_.sign_label(0.0) == "변화 없음"
    res = re_.rebuild_savings("노원구", 1988, "district", "district", 1000, 59.0)
    # 지역난방 구축 -> 신축 지역난방: 난방 절감 양수, 공학 절감도 양수, 합계 = 항목 합
    assert res["sav_data"]["난방"] > 0 and res["sav_eng"]["난방"] > 0
    assert abs(res["sav_data"]["합계"] - (res["sav_data"]["열에너지"] + res["sav_data"]["전기"] + res["sav_data"]["수도"])) < 1e-6
    # 신축은 전기(공용 포함)가 늘어난다 -> 음의 절감 그대로 노출
    assert res["sav_data"]["전기"] < 0 and res["elec_common_note"]
    # 2010+ 단지를 같은 조건으로 재건축 -> 공학 절감 0
    r2 = re_.rebuild_savings("노원구", 2015, "district", "district", 1000, 59.0)
    assert abs(r2["sav_eng"]["합계"]) < 1e-9 and abs(r2["sav_data"]["합계"]) < 1e-9


def test_per_household_conversion():
    assert abs(float(re_.per_household(1000.0, 59.0)) - 59000.0) < 1e-9
    ph, cx = re_.scale({"난방": 100.0}, 59.0, 1000)
    assert ph["난방"] == 5900.0 and cx["난방"] == 5900000.0
    res = re_.rebuild_savings("노원구", 1988, "individual", "district", 1000, 59.0)
    assert abs(res["hh_data"]["합계"] - res["sav_data"]["합계"] * 59.0) < 1e-6
    assert abs(res["cx_data"]["합계"] - res["hh_data"]["합계"] * 1000) < 1e-3


def test_model_loads_real_csv_all_25_gu():
    m = re_.model()
    assert len(m.gus) == 25
    assert m.ols_r2 > 0.3 and m.ols_mape < 40
    for gu in m.gus:
        p = m.predict(gu, 1995, "district")
        assert p["annual"]["합계"] > 0
    assert len(re_.region_table("pre1990", "district")) == 25
    tab, met = re_.validate(m)
    assert len(tab) >= 10 and set(met["항목"]) == set(re_.ITEMS + ["열에너지"])
    assert len(re_.validate(m, exclude_bad_area=False)[0]) == 14
    assert re_.default_post_heat("노원구") in ("district", "individual")


def test_all_gu_heat_decade_finite():
    """25구 x 3 난방 x 4 연대 x (보정 켬/끔): 모든 항목 월별 값이 유한하고 음수가 아니며, 절감 계산도 유한."""
    import itertools
    m = re_.model()
    assert len(m.gus) == 25
    for g, h, d, c in itertools.product(m.gus, re_.HEATS, re_.DECADES, (True, False)):
        p = m.predict(g, re_.DEC_YEAR[d], h, c)
        for k, v in p["monthly"].items():
            assert np.all(np.isfinite(v)) and np.all(v >= 0), (g, h, d, k)
        assert p["annual"]["합계"] > 0
    for g, h, d, ph in itertools.product(m.gus, re_.HEATS, re_.DECADES, re_.HEATS):
        res = re_.rebuild_savings(g, re_.DEC_YEAR[d], h, ph, 500, 59.0)
        for key in ("pv_data", "pv_eng", "cx_data", "cx_eng", "hh_data"):
            assert all(np.isfinite(v) for v in res[key].values()), (g, h, d, ph, key)
        assert np.isfinite(res["co2_reduction_t_complex"]) and np.isfinite(res["co2_reduction_eng_kg_m2"])


def test_oct_nov_interpolation_in_base():
    """10·11월은 9월~12월 선형 보간: a[9]=a8+(a11-a8)/3, a[10]=a8+2(a11-a8)/3. 모든 B 표에서 성립."""
    for b in re_.model().base.values():
        for a in b.values():
            assert abs(a[9] - (a[8] + (a[11] - a[8]) / 3)) < 1e-9 and abs(a[10] - (a[8] + 2 * (a[11] - a[8]) / 3)) < 1e-9
    # 12월 값 없음 -> 마지막 값 유지(보간 불가), 단 값이 하나도 없으면 오류가 아니라 호출자 책임
    a = re_.fill_months({m_: float(m_) for m_ in range(1, 10)})
    assert np.allclose(a[9:], 9.0)


def test_gu_factor_shrinkage():
    """수축: k=0이면 |F-1| 최대, k 매우 크면 모두 1. 기본 k(15)는 그 사이. n이 작은 구일수록 1에 가깝다."""
    base = re_.defaults()

    def build(k):
        d = dict(base)
        d["model"] = dict(base["model"], shrink_k=k)
        orig = re_.defaults
        re_.defaults = lambda: d
        try:
            return re_.Model(re_.load_df())
        finally:
            re_.defaults = orig
    m0, m15, minf = build(0.0), re_.model(), build(1e12)
    for key, f0 in m0.gu_f.items():
        for k, v in f0.items():
            assert abs(minf.gu_f[key][k] - 1.0) < 1e-6
            assert abs(m15.gu_f[key][k] - 1) <= abs(v - 1) + 1e-12
            assert 0.4 <= m15.gu_f[key][k] <= 2.5
    # 수식 재현: 서울 평균 쪽으로 n/(n+k) 만큼만 이동(클립 전 값이 범위 안인 경우)
    for key, f0 in m0.gu_f.items():
        n = m0.gu_n[key]
        for k, v in f0.items():
            if np.isfinite(n) and 0.4 < v < 2.5 and abs(v - 1) > 1e-9:
                w = n / (n + float(base["model"]["shrink_k"]))
                assert abs(m15.gu_f[key][k] - (1 + (v - 1) * w)) < 1e-9


def test_individual_correction_toggle_and_ratio():
    m = re_.model()
    on = m.predict("노원구", 1988, "individual", True, 1.0)
    off = m.predict("노원구", 1988, "individual", False)
    half = m.predict("노원구", 1988, "individual", True, 0.5)
    assert on["corrected"] and not off["corrected"]
    assert on["annual"]["난방"] > off["annual"]["난방"] and on["annual"]["급탕"] >= off["annual"]["급탕"]
    # 보정분은 비율에 선형, 전기·수도·가스는 그대로
    d1 = on["annual"]["난방"] - off["annual"]["난방"]
    d05 = half["annual"]["난방"] - off["annual"]["난방"]
    assert abs(d05 - 0.5 * d1) < 1e-9
    for k in ("전기", "수도", "가스"):
        assert abs(on["annual"][k] - off["annual"][k]) < 1e-12
    # 지역·중앙난방은 보정 영향 없음
    for h in ("district", "central"):
        assert m.predict("노원구", 1988, h, True)["annual"] == m.predict("노원구", 1988, h, False)["annual"]
    # 구 비교 표도 보정·비율을 반영한다(죽은 입력 아님)
    a = re_.region_table("pre1990", "individual", True, 1.0)
    b = re_.region_table("pre1990", "individual", True, 2.0)
    c = re_.region_table("pre1990", "individual", False)
    assert (b["난방"] > a["난방"]).all() and (a["난방"] > c["난방"]).all()
    # 보정 끄면 개별 -> 지역난방 열에너지 절감은 보정 켠 경우보다 작다
    s_on = re_.rebuild_savings("노원구", 1988, "individual", "district", 1000, 59.0, indiv_corr=True)
    s_off = re_.rebuild_savings("노원구", 1988, "individual", "district", 1000, 59.0, indiv_corr=False)
    assert s_off["sav_data"]["열에너지"] < s_on["sav_data"]["열에너지"]


def test_household_vs_m2_units_and_pv_co2():
    r1 = re_.rebuild_savings("서초구", 1995, "central", "district", 800, 59.0, 0.03, 30, 0.02)
    r2 = re_.rebuild_savings("서초구", 1995, "central", "district", 1600, 118.0, 0.03, 30, 0.02)
    # 원/㎡ 값은 면적·세대수와 무관, 세대당은 면적에 비례, 단지·PV는 면적x세대수에 비례
    assert r1["sav_data"] == r2["sav_data"]
    assert abs(r2["hh_data"]["합계"] - 2 * r1["hh_data"]["합계"]) < 1e-6
    assert abs(r2["cx_data"]["합계"] - 4 * r1["cx_data"]["합계"]) < 1e-4
    assert abs(r2["pv_data"]["합계"] - 4 * r1["pv_data"]["합계"]) < 1e-3
    # PV = 연 절감 x 연금계수 (원, 단지 전체)
    af = sum(1.02 ** (t - 1) / 1.03 ** t for t in range(1, 31))
    assert abs(r1["annuity"] - af) < 1e-9
    assert abs(r1["pv_data"]["합계"] - r1["cx_data"]["합계"] * af) < 1e-3
    # 할인율 0, 상승률 0, 1년 -> 연금계수 1 (PV = 1년치)
    r3 = re_.rebuild_savings("서초구", 1995, "central", "district", 800, 59.0, 0.0, 1, 0.0)
    assert abs(r3["annuity"] - 1.0) < 1e-12 and abs(r3["pv_data"]["합계"] - r3["cx_data"]["합계"]) < 1e-6
    # CO2: 비용 -> kWh(예시 단가) -> kg. 손계산(지역난방 후)
    d = re_.defaults()
    p, f = d["unit_prices_won_per_kwh"], re_.db.load("factors.json")["co2"]["KR"]
    b, a = r1["before"]["annual"], r1["after"]["annual"]
    kb = b["열에너지"] / p["gas"] * f["gas"] + b["전기"] / p["electricity"] * f["electricity"]
    ka = a["열에너지"] / p["district_heat"] * f["district_heat"] + a["전기"] / p["electricity"] * f["electricity"]
    assert abs(r1["co2_before"] - kb) < 1e-9 and abs(r1["co2_after"] - ka) < 1e-9
    assert abs(r1["co2_reduction_t_complex"] - (kb - ka) * 59.0 * 800 / 1000) < 1e-6
    # 극단 입력: 면적 0, 세대수 0, 할인율 -100% 이하는 오류
    z = re_.rebuild_savings("서초구", 1995, "central", "district", 0, 0.0)
    assert z["pv_data"]["합계"] == 0.0 and z["co2_reduction_t_complex"] == 0.0
    try:
        re_.rebuild_savings("서초구", 1995, "central", "district", 10, 59.0, -1.0)
        raise AssertionError("discount -100% must raise")
    except ValueError:
        pass


def test_validate_mape_and_exclusions():
    m = re_.model()
    tab, met = re_.validate(m)
    full, _ = re_.validate(m, exclude_bad_area=False)
    cm = m.df[m.df.row_type == "complex_month"].drop_duplicates("complex_id")
    bad = cm[cm.mgmt_area_m2 / cm.households < 40]
    assert len(full) == 14 and len(tab) == 14 - len(bad) and not set(bad.complex_name) & set(tab["단지"])
    for k in re_.ITEMS + ["열에너지"]:
        a, p = tab[f"{k}_실제"].values, tab[f"{k}_모형"].values
        ok = a >= 20
        row = met[met["항목"] == k].iloc[0]
        assert row["표본(실제>=20원)"] == ok.sum()
        if ok.any():
            assert abs(row["MAPE(%)"] - np.mean(np.abs(p[ok] - a[ok]) / a[ok]) * 100) < 1e-9
        else:
            assert np.isnan(row["MAPE(%)"])
    # 캐시된 결과는 호출자가 수정해도 오염되지 않는다
    t1, _ = re_.validate()
    t1.iloc[0, 0] = "x"
    assert re_.validate()[0].iloc[0, 0] != "x"
    # 빈 입력(전부 제외)도 NaN 표로
    import types
    fake = types.SimpleNamespace(df=m.df[m.df.row_type != "complex_month"])
    t0, met0 = re_.validate(fake)
    assert t0.empty and len(met0) == 6 and met0["MAPE(%)"].isna().all()


def test_edge_inputs_and_ols_vectorization():
    m = re_.model()
    # 면적 0 이하 -> log(max(area,1))
    assert np.isfinite(m.ols_total("노원구", 1988, "central", 0.0)) and np.isfinite(m.ols_total("노원구", 1988, "all", 1e7))
    # 벡터화한 설계행렬은 행 단위 구현과 동일
    t = m.total_list
    t = t[t.heating_type.isin(re_.HEATS) & t.approval_decade.isin(re_.DECADES) & t.gu.notna() & (t.mgmt_area_m2 > 0)].head(50)
    X = m._xmat(t.gu.values, t.approval_decade.values, t.heating_type.values, t.mgmt_area_m2.values)
    X2 = np.array([m._xrow(r.gu, r.approval_decade, r.heating_type, r.mgmt_area_m2) for r in t.itertuples()])
    assert np.array_equal(X, X2)
    # 구 효과: 첫 구 0, 나머지 exp(beta)-1
    ge = m.ols_gu_effect()
    assert ge[m.ols_gus[0]] == 0.0 and len(ge) == len(m.ols_gus)
    # 업로드 없음에 해당하는 빈 항목: 결과 CSV는 항상 7행
    res = re_.rebuild_savings("노원구", 1988, "individual", "district", 1000, 59.0)
    assert len(re_.result_csv(res)) == 7


def _neutral_model(gu="테스트구"):
    """구 계수 1(서울 표 그대로)인 가짜 구를 심은 모형 복사 없이 기본 모형을 쓰고, 끝나면 호출자가 제거한다."""
    m = re_.model()
    for h in re_.HEATS:
        m.gu_f[(gu, h)] = {k: 1.0 for k in re_.ITEMS}
    return m


def test_hand_calc_annual_from_raw_csv():
    """원자료 CSV에서 직접 계산한 서울 표(지역난방 2010+) 연 전기·수도 = 1~9월 + 보간 10·11월 + 12월 (원/㎡·년)."""
    import pandas as pd
    df = pd.read_csv(re_.CSV, encoding="utf-8-sig")
    d = df[(df.row_type == "decade_month") & (df.heating_type == "district") & (df.approval_decade == "2010+")].set_index("ym")
    m = _neutral_model()
    try:
        p = m.predict("테스트구", 2015, "district", indiv_corr=False)
        for item, cols in (("전기", ["elec_common_per_m2", "elec_unit_per_m2"]), ("수도", ["water_common_per_m2", "water_unit_per_m2"])):
            v = d[cols].clip(lower=0).sum(axis=1)
            mon = [v[f"2026-{i:02d}"] for i in range(1, 10)]
            v9, v12 = mon[8], v["2025-12"]
            hand = sum(mon) + (v9 + (v12 - v9) / 3) + (v9 + 2 * (v12 - v9) / 3) + v12
            assert abs(p["annual"][item] - hand) < 1e-6 * max(hand, 1), (item, p["annual"][item], hand)
    finally:
        for h in re_.HEATS:
            m.gu_f.pop(("테스트구", h), None)


def test_hand_calc_household_pv_co2_chain():
    """손계산: 세대당 = 원/㎡ x 전용면적, 단지 = x 세대수, PV = 단지 x 연금계수, CO2 t = kg/㎡ x 총 전용면적 / 1000."""
    r = re_.rebuild_savings("노원구", 1988, "district", "district", 1200, 84.0, 0.05, 20, 0.03)
    s = r["sav_data"]["합계"]
    af = sum(1.03 ** (t - 1) / 1.05 ** t for t in range(1, 21))
    assert abs(r["hh_data"]["합계"] - s * 84.0) < 1e-6
    assert abs(r["cx_data"]["합계"] - s * 84.0 * 1200) < 1e-3
    assert abs(r["pv_data"]["합계"] - s * 84.0 * 1200 * af) < 1e-2
    assert abs(r["area_total"] - 84.0 * 1200) < 1e-9
    p = re_.defaults()["unit_prices_won_per_kwh"]
    f = re_.db.load("factors.json")["co2"]["KR"]
    kg_b = r["before"]["annual"]["열에너지"] / p["district_heat"] * f["district_heat"] + r["before"]["annual"]["전기"] / p["electricity"] * f["electricity"]
    kg_a = r["after"]["annual"]["열에너지"] / p["district_heat"] * f["district_heat"] + r["after"]["annual"]["전기"] / p["electricity"] * f["electricity"]
    assert abs(r["co2_reduction_t_complex"] - (kg_b - kg_a) * 84.0 * 1200 / 1000) < 1e-6


def _raises(f, exc=ValueError):
    try:
        f()
    except exc:
        return True
    return False


def test_boundary_input_validation():
    """R3: 잘못된 입력은 조용한 쓰레기값이 아니라 분명한 ValueError."""
    base = dict(gu="노원구", year=1988, heat="individual", post_heat="district", households=1000, unit_area=59.0)

    def rs(**kw):
        return lambda: re_.rebuild_savings(**{**base, **kw})
    assert _raises(rs(households=-5)) and _raises(rs(unit_area=-1.0))
    assert _raises(rs(households=float("nan"))) and _raises(rs(unit_area=float("inf")))
    assert _raises(rs(years=0)) and _raises(rs(years=-3)) and _raises(rs(years=1.5))
    assert _raises(rs(escalation=-1.0)) and _raises(rs(escalation=-2.0)) and _raises(rs(escalation=float("nan")))
    assert _raises(rs(discount=float("nan"))) and _raises(rs(discount=-1.0))
    assert _raises(rs(year=float("nan"))) and _raises(rs(ratio=-0.5)) and _raises(rs(ratio=float("nan")))
    assert _raises(rs(heat="x")) and _raises(rs(post_heat="x")) and _raises(rs(gu="없는구"))
    assert _raises(lambda: re_.region_table("zzz", "district")) and _raises(lambda: re_.region_table("pre1990", "x"))
    assert _raises(lambda: re_.fill_months({}))
    m = re_.model()
    assert _raises(lambda: m.ols_total("노원구", 1988, "district", float("nan")))
    # 경계값은 통과하고 유한
    for kw in (dict(households=0), dict(unit_area=0.0), dict(years=1), dict(years=100), dict(discount=0.0), dict(discount=-0.9),
               dict(discount=50.0), dict(escalation=0.0), dict(escalation=-0.5), dict(households=10 ** 9), dict(unit_area=1e-6)):
        r = re_.rebuild_savings(**{**base, **kw})
        assert all(np.isfinite(v) for v in r["pv_data"].values()) and np.isfinite(r["co2_reduction_t_complex"]), kw


def test_ui_apptest_combinations():
    """R4: 기본 렌더와 비기본 조합 6개가 예외·st.error 없이 렌더. 입력 범위가 코어 검증과 맞는다(상승률 하한 > -100%)."""
    import tempfile
    from streamlit.testing.v1 import AppTest
    app_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
    with tempfile.TemporaryDirectory() as td:
        script = os.path.join(td, "page.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(f"import sys\nsys.path.insert(0, {app_dir!r})\nimport ui_rebuild_energy as u\nu.page_rebuild_energy()\n")
        at = AppTest.from_file(script, default_timeout=120)
        at.run()
        assert not at.exception and not at.error
        es = at.number_input(key="re.es")
        assert es.min is not None and es.min > -100.0 and at.number_input(key="re.dr").min > -100.0
        combos = [dict(yr=1960, hh=10, ua=20.0, dr=-50.0, es=-50.0, corr=False, ratio=0.0),
                  dict(yr=2025, hh=100000, ua=300.0, dr=100.0, es=100.0, corr=True, ratio=5.0),
                  dict(yr=1995, hh=500, ua=84.0, dr=0.0, es=0.0, corr=False, ratio=2.0)]
        for c in combos:
            for key, v in (("re.yr", c["yr"]), ("re.hh", c["hh"]), ("re.ua", c["ua"]), ("re.dr", c["dr"]), ("re.es", c["es"]), ("re.ratio", c["ratio"])):
                at.number_input(key=key).set_value(v)
            at.checkbox(key="re.corr").set_value(c["corr"])
            at.selectbox(key="re.h").select(at.selectbox(key="re.h").options[combos.index(c)])
            at.run()
            assert not at.exception and not at.error, c


REFERENCE_ONLY = {"retrieved", "note", "shrink_note", "min_base_note", "ols_trim_note", "months_note", "sources", "post_heat",
                  "mix_clip_note", "validation_note", "district_note", "_meta", "source"}


def _leaf_keys(d, out=None):
    out = set() if out is None else out
    for k, v in d.items():
        out.add(k)
        if isinstance(v, dict) and k not in ("heating_reduction", "hot_water_reduction", "unit_prices_won_per_kwh"):
            _leaf_keys(v, out)
    return out


def test_json_keys_used_and_no_hardcoded_duplicates():
    """R5: JSON의 모든 키는 코드·화면에서 쓰이거나 참고용 목록에 있고, 화면에 배출계수·임계값 숫자가 중복 하드코딩되지 않는다."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "app", "core", "rebuild_energy.py"), encoding="utf-8").read()
    ui = open(os.path.join(root, "app", "ui_rebuild_energy.py"), encoding="utf-8").read()
    for k in _leaf_keys(re_.defaults()):
        assert k in REFERENCE_ONLY or f'"{k}"' in src + ui, f"JSON 키 {k} 미사용"
    for lit in ("0.4173", "0.2020", "0.1500"):
        assert lit not in ui, f"화면에 배출계수 {lit} 하드코딩"
    assert "40㎡" not in ui.replace("{", "").replace("}", "") or "min_area" in ui
    d = re_.defaults()
    assert d["model"]["mix_clip"] == [0.5, 2.0] and d["model"]["district_min_complexes"] == 3
    assert d["validation"]["min_area_per_household_m2"] == 36 and d["validation"]["mape_floor_won_m2"] == 20
    # JSON 노트의 숫자와 값이 일치
    e = d["engineering"]
    assert (e["heating_reduction"]["1990s"], e["heating_reduction"]["pre1990"], e["heating_reduction"]["2000s"]) == (0.36, 0.39, 0.15)  # v4.7: 2016 KIEAE 논문 도출값


def test_unstable_item_factor_guard_uses_robust_level():
    """R6: 개별난방 난방·급탕은 구 계수 1(기준값이 이미 구 중앙값), 나머지 항목도 계수가 한계에 반 넘게 붙지 않는다."""
    m = re_.model()
    assert all(m.gu_f[(g, "individual")]["난방"] == 1.0 for g in m.gus)
    # 한계에 붙은 계수는 (난방방식, 항목)마다 구의 절반 미만이어야 한다(한계 포화 = 계수가 정보를 잃은 신호)
    for h in re_.HEATS:
        for k in re_.ITEMS:
            pinned = sum(1 for g in m.gus if (g, h) in m.gu_f and m.gu_f[(g, h)][k] in (0.4, 2.5) and m.gu_f[(g, h)][k] != 1.0)
            assert pinned <= len(m.gus) // 2, (h, k, pinned)
    # 신뢰할 수 있는 항목(지역난방 난방)은 여전히 구마다 다르다
    assert len({round(m.gu_f[(g, "district")]["난방"], 6) for g in m.gus if (g, "district") in m.gu_f}) > 5


def test_individual_heating_base_is_robust_and_not_double_counted():
    """개별난방의 관리비 난방·급탕은 세대 직접납부분이 아니라 공용 소액이다. 소수 이상치 단지(강남·동작·송파·용산)가 낀 연대 평균 대신
    구 중앙값을 기반으로 하고, 연대와 무관하며, 구 계수 1이다."""
    m = re_.model()
    for g in m.gus:
        assert m.gu_f[(g, "individual")]["난방"] == 1.0 and m.gu_f[(g, "individual")]["급탕"] == 1.0
    for dec in re_.DECADES:  # 연대 무관
        for c in ("heating_common_per_m2", "heating_unit_per_m2", "hot_water_per_m2"):
            assert np.array_equal(m.base[(dec, "individual")][c], m.base[("pre1990", "individual")][c])
    for g in m.gus:
        off = m.predict(g, 1988, "individual", indiv_corr=False)["monthly"]
        assert off["난방"][:3].max() < 100 and off["난방"][[0, 11]].max() < 100, g  # 겨울(12·1·2월) 100원/㎡·월 미만
        on = m.predict(g, 1988, "individual", indiv_corr=True)
        cen, dis = m.predict(g, 1988, "central")["annual"]["난방"], m.predict(g, 1988, "district")["annual"]["난방"]
        assert on["annual"]["난방"] <= cen and on["annual"]["난방"] <= dis * 1.15 + 1e-9, (g, on["annual"]["난방"], cen, dis)
        # 개별 합 = 소액 공용 난방 + 보정(같은 연대 지역난방 난방 x 비율) 뿐
        d_only = m.predict(g, 1988, "district")["annual"]["난방"]
        rt = re_.defaults()["individual_correction"]["ratio"]  # v4.7: 기본 비율 0.94(이전 1.0)
        assert abs(on["annual"]["난방"] - m.predict(g, 1988, "individual", indiv_corr=False)["annual"]["난방"] - d_only * rt) < 1e-6


def test_numerical_stability_guards():
    """R7: 연금계수 오버플로, 단가 0, 저감률 범위 밖, 회귀 절사 하한 <=0(log), 서울 기준값 NaN은 조용한 inf/NaN 대신 ValueError 또는 안전 처리."""
    base = dict(gu="노원구", year=1988, heat="individual", post_heat="district", households=1000, unit_area=59.0)
    # 할인율 -99%로 1000년: (1+g)^t/(1+r)^t 오버플로 -> inf PV 대신 ValueError
    assert _raises(lambda: re_.rebuild_savings(**base, discount=-0.99, years=1000))
    d = re_.defaults()
    d["unit_prices_won_per_kwh"]["gas"] = 0
    assert _raises(lambda: re_.co2_kg_per_m2({"열에너지": 1.0, "전기": 1.0}, "individual", d))
    d = re_.defaults()
    d["engineering"]["heating_reduction"]["pre1990"] = 1.5
    assert _raises(lambda: re_.engineering_after({"난방": 1.0, "급탕": 1.0, "가스": 1.0, "전기": 1.0, "수도": 1.0}, "pre1990", d))
    # log 하한: 절사 하한 0 이하여도 log(0) = -inf 가 회귀에 들어가지 않는다
    import types
    cfgd = re_.defaults()
    cfgd["model"]["ols_trim_won_m2"] = [0, 15000]
    orig = re_.defaults
    re_.defaults = lambda: cfgd
    try:
        m0 = re_.Model(re_.load_df())
    finally:
        re_.defaults = orig
    assert np.isfinite(m0.beta).all() and np.isfinite(m0.ols_r2)
    # 합계 = 항목 합은 부동소수 오차 내에서 월별 합과 연 합이 일치(반올림 전 합산)
    p = re_.model().predict("노원구", 1988, "individual")
    assert abs(p["annual"]["합계"] - p["monthly"]["합계"].sum()) < 1e-9 * p["annual"]["합계"]


def test_cache_returns_are_isolated():
    """R8: 캐시·공유 객체가 돌려주는 가변 값을 호출자가 고쳐도 다음 호출은 영향받지 않는다. 캐시 키는 모든 입력을 포함한다."""
    import copy
    m = re_.model()
    # 구 계수 dict
    f1 = m.gu_factor("노원구", "district")
    ref = copy.deepcopy(f1)
    f1["난방"] = 999.0
    assert m.gu_factor("노원구", "district") == ref
    # 구 표 (서로 다른 입력으로 두 번 + 첫 결과 변형)
    a = re_.region_table("pre1990", "individual", True, 1.0)
    a_ref = a.copy()
    a.loc[:, "합계"] = -1.0
    a.loc[0, "구"] = "x"
    b = re_.region_table("pre1990", "individual", True, 2.0)
    a2 = re_.region_table("pre1990", "individual", True, 1.0)
    assert a2.equals(a_ref) and not b["난방"].equals(a2["난방"])
    # 검증 표
    t, met = re_.validate()
    t_ref, met_ref = t.copy(), met.copy()
    t.iloc[:, :] = 0
    met.iloc[:, :] = 0
    t2, met2 = re_.validate()
    assert t2.equals(t_ref) and met2.equals(met_ref)
    # 데이터프레임·기본값 JSON
    df = re_.load_df()
    n0 = len(df)
    df.drop(df.index[:10], inplace=True)
    df["gu"] = "x"
    assert len(re_.load_df()) == n0 and (re_.load_df()["gu"] != "x").any()
    d = re_.defaults()
    d["economics"]["discount"] = 9.9
    assert re_.defaults()["economics"]["discount"] != 9.9
    # 예측·절감 결과 변형이 다음 호출에 새지 않는다
    p = m.predict("노원구", 1988, "individual")
    p_ref = {k: v.copy() for k, v in p["monthly"].items()}
    for v in p["monthly"].values():
        v[:] = -5.0
    p["annual"]["합계"] = -1.0
    p2 = m.predict("노원구", 1988, "individual")
    assert all(np.array_equal(p2["monthly"][k], p_ref[k]) for k in p_ref) and p2["annual"]["합계"] > 0
    r1 = re_.rebuild_savings("노원구", 1988, "individual", "district", 1000, 59.0)
    keep = r1["sav_data"]["합계"]
    r1["sav_data"]["합계"] = 0.0
    r1["before"]["annual"]["난방"] = 0.0
    r2 = re_.rebuild_savings("노원구", 1988, "individual", "district", 1000, 59.0)
    assert r2["sav_data"]["합계"] == keep and r2["before"]["annual"]["난방"] > 0
    # 구 목록은 호출자가 고쳐도 모형이 안 바뀐다
    gus = re_.model().gus
    assert isinstance(m.districts(), list) and len(re_.region_table("pre1990", "district")) == len(gus)
    # 비정상 비율은 캐시에 들어가기 전에 거부
    assert _raises(lambda: re_.region_table("pre1990", "district", True, float("nan")))
    assert _raises(lambda: re_.region_table("pre1990", "district", True, -1.0))


def _fuzz_once(rng, m):
    gu = rng.choice(m.gus)
    year = rng.randint(1960, 2025)
    heat, post = rng.choice(re_.HEATS), rng.choice(re_.HEATS)
    hh, ua = rng.randint(0, 6000), rng.choice([0.0, 20.0]) if rng.random() < 0.05 else rng.uniform(20, 200)
    disc, esc = rng.uniform(-0.5, 1.0), rng.uniform(-0.5, 1.0)
    years = rng.randint(1, 60)
    corr, ratio = rng.random() < 0.5, rng.uniform(0, 3)
    r = re_.rebuild_savings(gu, year, heat, post, hh, ua, disc, years, esc, corr, ratio, m)
    keys = re_.ITEMS + ["열에너지", "합계"]
    for side in (r["before"]["annual"], r["after"]["annual"], r["eng_after"]):
        assert all(np.isfinite(side[k]) and side[k] >= 0 for k in keys)
        assert abs(side["열에너지"] - (side["난방"] + side["급탕"] + side["가스"])) < 1e-6 * max(1, side["열에너지"])
        assert abs(side["합계"] - (side["열에너지"] + side["전기"] + side["수도"])) < 1e-6 * max(1, side["합계"])
    assert r["before"]["decade"] == re_.decade_of(year) and r["before"]["corrected"] == (corr and heat == "individual")
    for k in keys:
        assert abs(r["sav_data"][k] - (r["before"]["annual"][k] - r["after"]["annual"][k])) < 1e-9 * max(1, abs(r["sav_data"][k]))
        assert 0 <= r["eng_after"][k] <= r["before"]["annual"][k] * (1 + 1e-12) or k in ("가스", "전기", "수도", "열에너지", "합계")
        assert r["sav_eng"]["난방"] >= -1e-9 and r["sav_eng"]["급탕"] >= -1e-9
        assert abs(r["hh_data"][k] - r["sav_data"][k] * ua) <= 1e-9 * max(1, abs(r["hh_data"][k]))
        assert abs(r["cx_data"][k] - r["hh_data"][k] * hh) <= 1e-9 * max(1, abs(r["cx_data"][k]))
        assert abs(r["pv_eng"][k] - r["cx_eng"][k] * r["annuity"]) <= 1e-9 * max(1, abs(r["pv_eng"][k]))
        for key in ("sav_data", "sav_eng", "hh_data", "cx_data", "pv_data", "pv_eng"):
            assert np.isfinite(r[key][k])
    assert r["annuity"] > 0 and abs(r["co2_reduction_kg_m2"] - (r["co2_before"] - r["co2_after"])) < 1e-9
    assert abs(r["co2_reduction_t_complex"] - r["co2_reduction_kg_m2"] * ua * hh / 1000) < 1e-9 * max(1, abs(r["co2_reduction_t_complex"]))
    if abs(disc - esc) < 1e-12:
        pass
    else:  # 연금계수 단조성: 할인율이 같거나 높고 상승률이 같거나 낮으면 계수는 작거나 같다
        af2 = re_.economics.annuity_factor(disc + 0.01, esc, years)
        assert af2 <= r["annuity"] + 1e-12
    r2 = re_.rebuild_savings(gu, year, heat, post, hh, ua, disc, years, esc, corr, ratio, m)
    assert r2["pv_data"] == r["pv_data"] and r2["co2_reduction_t_complex"] == r["co2_reduction_t_complex"]
    csv = re_.result_csv(r)
    assert len(csv) == 7 and np.isfinite(csv.drop(columns="항목").values.astype(float)).all()
    assert abs(csv.loc[csv["항목"] == "합계", "PV(데이터)_원"].iloc[0] - r["pv_data"]["합계"]) < 1e-6 * max(1, abs(r["pv_data"]["합계"]))


def test_property_fuzz_rebuild_savings():
    """R10: 무작위 유효 입력 250개 — 합계=항목 합, 절감=전-후, 세대당·단지·PV 환산, 공학 저감 방향, 연금계수 단조, 유한성."""
    import random
    rng = random.Random(20261214)
    m = re_.model()
    for _ in range(250):
        _fuzz_once(rng, m)


def test_property_fuzz_region_and_ols():
    """R10: 구 표·구 비교·OLS 총 관리비의 불변식(구 25개, 합계=열+전기+수도, 유한·비음수, 정렬 순서, 면적 단조)."""
    import random
    rng = random.Random(77)
    m = re_.model()
    for _ in range(60):
        dec, h = rng.choice(re_.DECADES), rng.choice(re_.HEATS + ["all"])
        corr, ratio = rng.random() < 0.5, rng.uniform(0, 3)
        t = re_.region_table(dec, h, corr, ratio)
        assert len(t) == 25 and np.isfinite(t.drop(columns="구").values).all() and (t.drop(columns="구").values >= 0).all()
        assert np.allclose(t["합계"], t["열에너지"] + t["전기"] + t["수도"]) and np.allclose(t["열에너지"], t["난방"] + t["급탕"] + t["가스"])
        rc = re_.region_compare(h, corr, ratio)
        col = rc[re_.DEC_LABEL["pre1990"]].values
        assert (np.diff(col) <= 1e-9).all() and len(rc) == 25
        gu, area = rng.choice(m.gus), 10 ** rng.uniform(2, 6)
        o1, o2 = m.ols_total(gu, rng.randint(1960, 2025), rng.choice(re_.HEATS + ["all"]), area), None
        assert np.isfinite(o1) and o1 > 0
        y, hh_ = rng.randint(1960, 2025), rng.choice(re_.HEATS)
        assert m.ols_total(gu, y, hh_, area * 2) < m.ols_total(gu, y, hh_, area)  # 규모 효과(log 면적 계수 < 0)


def test_v47_sourced_defaults():
    """v4.7: 개별난방 보정 비율·지역난방 단가는 출처 있는 값(손계산으로 재현), 출처 없는 값은 예시값 표기."""
    d = re_.defaults()
    ic = d["individual_correction"]
    assert abs(ic["ratio"] - 725340 / 771960) < 0.001 and "todayenergy.kr" in ic["source"]  # 도시가스협회 2014 표본
    assert abs(d["unit_prices_won_per_kwh"]["district_heat"] - 112.32 / 1.163) < 0.05      # KDHC (96.58을 96.6으로 반올림) 112.32원/Mcal
    # 단가 변화가 CO2 환산에 그대로 반영: 지역난방 kWh = 비용 / 단가
    r = re_.rebuild_savings("노원구", 1988, "individual", "district", 1000, 59.0)
    co2 = re_.co2_kg_per_m2(r["after"]["annual"], "district")
    assert abs(co2["열kWh"] - r["after"]["annual"]["열에너지"] / (d["unit_prices_won_per_kwh"]["district_heat"])) < 0.01
    # 단가·할인율·저감률·예시 단지: 출처 값에서 손계산으로 재현
    p = d["unit_prices_won_per_kwh"]
    assert abs(p["gas"] - 22.5268 * 3.6) < 0.05 and p["electricity"] == 159.0
    assert abs(d["economics"]["discount"] - (1.045 * 1.02 - 1)) < 5e-5 and d["economics"]["energy_escalation"] == 0.02
    e = d["engineering"]["heating_reduction"]
    assert abs(e["1990s"] - ((1 - 66.77 / 107.18) + (1 - 80.45 / 121.27)) / 2) < 0.005       # 지역난방·도시가스 평균
    assert abs(e["2000s"] - ((1 - 66.77 / 78.505) + (1 - 80.45 / 94.8)) / 2) < 0.005
    assert abs(e["pre1990"] - (1 - 80.45 / 132.22)) < 0.005 and e["2010+"] == 0.0
    # 화면 첫 값의 구·준공연도·난방방식은 K-apt 단지 목록의 실제 단지(A13971501 상계미도)와 일치, 규모(1,000세대·59㎡)와 재건축 후 난방은 시나리오 예시값
    di, df = d["defaults_input"], re_.load_df()
    row = df[(df.row_type == "complex_month_total_only") & (df.complex_id == "A13971501")].iloc[0]
    assert row.gu == di["gu"] and int(row.approval_year) == di["year"] and row.heating_type == di["heat"]
    assert (di["households"], di["unit_area"], di["post_heat"]) == (600, 87.57, "district")
    assert re_.default_post_heat(di["gu"]) == di["post_heat"]
    # 근거 없는 값이 든 구역(원본 JSON)의 노트는 '예시값'을 밝히고, 출처 있는 구역은 source 를 가진다
    import json
    raw = json.load(open(os.path.join(re_.db.DATA_DIR, "rebuild_energy_defaults.json"), encoding="utf-8"))
    for sec in ("economics__years", "engineering__hot_water", "defaults_input__post"):
        notes = " ".join(str(v) for k, v in raw[sec].items() if k.endswith("note"))
        assert "예시값" in notes, sec
    for sec in ("model__shrink", "model__clip", "model__minbase", "model__district", "model__trim", "validation", "individual_base",
                "individual_correction", "unit_prices_won_per_kwh", "engineering", "economics", "defaults_input"):
        assert "source" in raw[sec] and "예시값" not in raw[sec]["source"], sec
        assert "예시값" not in " ".join(str(v) for k, v in raw[sec].items() if k.endswith("note")), sec  # 출처 구역 노트에 예시값 없음
    assert "model" not in raw  # v4.8: 한계·절사·기준값은 출처가 다른 model__* 구역으로 나눔
    assert re_.defaults()["model"]["district_min_complexes"] == 3 and re_.defaults()["model"]["min_base_won_m2"] == 30
    assert "__" not in "".join(re_.defaults())  # 합쳐서 읽는다
    assert re_.defaults()["model"]["shrink_k"] == 20 and re_.defaults()["economics"]["years"] == 30
    assert re_.defaults()["engineering"]["hot_water_reduction"]["pre1990"] == 0.15
    sc = raw["defaults_input__scale"]  # v4.10: 상계미도 실제 규모(600세대, 87.57㎡); 교차 산식 52,542/600
    assert sc["households"] == 600 and sc["unit_area"] == 87.57 and "52,542" in sc["source"] and "k-apt.go.kr" in sc["source"]
    assert abs(52542.0 / sc["households"] - sc["unit_area"]) < 0.005


def test_reliability_hooks_match_page_core():
    """v4.7: 신뢰성 hooks.run 이 화면과 같은 코어 함수의 머리말 숫자를 돌려준다(기본 입력)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "reliability"))
    import hooks_rebuild_energy as h
    out = h.run(h.default_inputs())
    i = h.default_inputs()
    r = re_.rebuild_savings(i["gu"], i["year"], i["heat"], i["post_heat"], i["households"], i["unit_area"], i["discount"],
                            None, i["escalation"], i["corr"], i["ratio"])
    assert len(out) >= 8 and abs(out["pv_data_total_won"] - r["pv_data"]["합계"]) < 1e-3
    assert abs(out["co2_reduction_t_yr"] - r["co2_reduction_t_complex"]) < 1e-9
    assert abs(out["annuity"] - r["annuity"]) < 1e-12
    for bad in h.invalid_inputs():
        try:
            h.run(bad)
            raise AssertionError(bad)
        except ValueError:
            pass


def test_doc_matches_code_and_defaults():
    """R9: 문서에 적힌 숫자·테스트 개수가 현재 코드·기본값과 일치한다."""
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    doc = open(os.path.join(root, "docs", "rebuild_energy.md"), encoding="utf-8").read()
    m = re_.model()
    d = re_.defaults()
    assert f"{m.ols_n:,}개 단지" in doc and f"R²={m.ols_r2:.2f}" in doc and f"MAPE={m.ols_mape:.1f}%" in doc
    assert f"n/(n+{d['model']['shrink_k']:g})" in doc and f"[{d['model']['factor_clip'][0]}, {d['model']['factor_clip'][1]}]" in doc
    assert f"{d['model']['min_base_won_m2']}원/㎡" in doc
    e, ec, p = d["engineering"], d["economics"], d["unit_prices_won_per_kwh"]
    dec = ["pre1990", "1990s", "2000s", "2010+"]
    assert "/".join(f"{round(e['heating_reduction'][x] * 100)}" for x in dec) in doc
    assert "/".join(f"{round(e['hot_water_reduction'][x] * 100)}" for x in dec) in doc
    assert f"할인율 {ec['discount'] * 100:g}%" in doc and f"상승률 {ec['energy_escalation'] * 100:g}%" in doc
    assert f"전기 {p['electricity']}, 가스 {p['gas']}, 지역난방 {p['district_heat']} 원/kWh" in doc
    f = re_.db.load("factors.json")["co2"]["KR"]
    assert f"{f['electricity']}" in doc and f"{f['gas']:.4f}" in doc and f"{f['district_heat']:.4f}" in doc
    # 검증 지표(12개·14개)
    for excl in (True, False):
        t, met = re_.validate(m, exclude_bad_area=excl)
        for k in ("난방", "급탕", "전기", "수도", "열에너지"):
            v = met[met["항목"] == k].iloc[0]["MAPE(%)"]
            assert f"{k} {v:.0f}" in doc, (excl, k, v)
    # 테스트 개수
    n_tests = len([k for k, v in globals().items() if k.startswith("test_") and callable(v)])
    mt = re.search(r"현재 테스트 (\d+)개", doc)
    assert mt and int(mt.group(1)) == n_tests, (mt and mt.group(1), n_tests)


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
