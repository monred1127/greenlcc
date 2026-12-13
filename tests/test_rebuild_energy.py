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
                w = n / (n + 15.0)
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


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
