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


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
