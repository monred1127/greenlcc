"""노후 공동주택 판정기(core/apartment.py) 검증: 충당금 부족 산식, 비례율·분담금 손계산, 3안 NPV 부호, 경고.
실행: .venv\\Scripts\\python.exe -m pytest tests\\test_apartment.py -q
"""
import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import apartment as apt, economics  # noqa: E402


def base():
    p = apt.default_inputs()
    p["base_year"] = 2026
    return p


def test_fund_shortfall_math():
    p = base()
    p.update(households=100, unit_area=60.0, gfa=8100.0, years=10, completion_year=2026, fund_balance=0.0, infl=0.0, discount=0.0)
    items = [{"id": "x", "name": "x", "cycle": 5, "rate": 1.0, "unit_cost": 1000.0}]
    r = apt.fund_diagnosis(p, 0.0, items)
    # 5년차·10년차에 8,100,000원씩 지출, 적립 0 → 최소잔액 -16,200,000, 최초 부족 5년차
    assert r["first_shortfall_t"] == 5
    assert abs(r["min_balance"] + 16_200_000) < 1
    assert abs(r["shortfall_hh_nominal"] - 162_000) < 1e-6
    # 필요 단가: 10년차 누적 16.2M / (12×6000㎡×10) = 22.5
    assert abs(r["required_rate"] - 22.5) < 1e-9
    ok = apt.fund_diagnosis(p, r["required_rate"] + 0.01, items)
    assert ok["first_shortfall_t"] is None and ok["deficit"] == 0.0


def test_guideline_better_than_current():
    p = base()
    cur, gl = apt.fund_diagnosis(p, p["fund_rate"]), apt.fund_diagnosis(p, p["fund_guideline"])
    assert cur["deficit"] > gl["deficit"]
    assert cur["first_shortfall_year"] is not None
    assert cur["shortfall_hh_pv"] < cur["shortfall_hh_nominal"]


def test_proportional_rate_and_contribution():
    p = base()
    # 100세대, 10평형, 연면적 1000평, 용적률 200→300(신축 150세대·1500평)
    p.update(households=100, unit_area=33.058, gfa=3305.8, far_now=200.0, far_allowed=300.0, rebuild_cost_py=1000.0,
             other_cost_pct=20.0, member_price_py=2000.0, sale_price_py=3000.0, prior_value=1e8, new_unit_area=None)
    r = apt.rebuild_contribution(p)
    assert r["new_units"] == 150 and r["add_units"] == 50
    assert abs(r["total_cost"] - 1.8e10) < 1e5          # 1500평×1000만×1.2
    assert abs(r["post_total"] - 3.5e10) < 1e5          # 100×2억 + 50×3억
    assert abs(r["proportional_rate"] - 1.7) < 1e-6     # (3.5-1.8)/1.0
    assert abs(r["rights_value"] - 1.7e8) < 1e3
    assert abs(r["contribution"] - 3e7) < 1e3           # 2억 - 1.7억


def test_sensitivity_monotonic():
    p = base()
    s = {(x["cost_py"], x["far"]): x["contribution"] for x in apt.rebuild_sensitivity(p)}
    assert s[(1300, 300.0)] > s[(800, 300.0)]
    assert s[(900, 350.0)] < s[(900, 300.0)]


def test_npv_comparison_sanity():
    p = base()
    p["remaining_life"] = 60             # 강제 재건축 없는 순수 유지
    S = apt.compare(p)
    assert all(S[k]["npv_hh"] > 0 for k in S)
    # 재건축 공사비를 크게 올리면 재건축 NPV 증가, 유지 NPV 불변
    q = copy.deepcopy(p)
    q["rebuild_cost_py"] = 1300.0
    S2 = apt.compare(q)
    assert S2["rebuild"]["npv_hh"] > S["rebuild"]["npv_hh"]
    assert abs(S2["keep"]["pv_by_cat"]["repair"] - S["keep"]["pv_by_cat"]["repair"]) < 1e-6   # 잔존가치만 공사비 단가에 연동
    # 신축 내재탄소는 리모델링보다 큼
    assert S["rebuild"]["embodied_t"] > S["remodel"]["embodied_t"] > 0 == S["keep"]["embodied_t"]
    assert S["keep"]["forced_year"] is None
    assert S["keep"]["cum_pv"][-1] == S["keep"]["npv_hh"] or abs(S["keep"]["cum_pv"][-1] - S["keep"]["npv_hh"]) < 1e-6


def test_opex_pv_matches_annuity_factor():
    p = base()
    p.update(years=30, discount=0.05, opex_growth=0.03, remaining_life=60)
    S = apt.compare(p)
    area_hh = apt.gross_area(p) / p["households"]
    exp = (p["mgmt_cost"] + p["energy_cost"]) * area_hh * economics.annuity_factor(0.05, 0.03, 30)
    got = S["keep"]["pv_by_cat"]["mgmt"] + S["keep"]["pv_by_cat"]["energy"]
    assert abs(got - exp) / exp < 1e-9


def test_crossover_when_rebuild_cheap():
    p = base()
    p.update(rebuild_cost_py=800.0, member_price_py=4000.0, sale_price_py=8000.0, remaining_life=60)
    S = apt.compare(p)
    assert S["rebuild"]["npv_hh"] < S["keep"]["npv_hh"]
    assert S["rebuild"]["crossover_year"] is not None


def test_forced_rebuild_year_and_cost():
    p = base()
    p.update(completion_year=1992, structure="벽식")
    assert apt.remaining_life(p) == 16
    S = apt.compare(p)
    assert S["keep"]["forced_year"] == 2042 and "내용연수" in S["keep"]["label"]
    c = S["keep"]["c"]["contribution"]
    assert sum(c[:16]) == 0 and c[17] > 0                   # 16년 말 이후 착수
    now = S["rebuild"]["c"]["contribution"]
    assert c[17] > now[1]                                   # 지연된 만큼 물가 반영
    assert S["keep"]["embodied_t"] > 0
    p["structure"] = "라멘"
    assert apt.remaining_life(p) == 26
    p["remaining_life"] = 5
    assert apt.compare(p)["keep"]["forced_year"] == 2031


def test_residual_value():
    p = base()
    p.update(years=30, remaining_life=30, infl=0.0)       # 유지: 30년 후 수명 종료 → 잔존 0
    S = apt.compare(p)
    assert abs(S["keep"]["pv_by_cat"]["residual"]) < 1e-6 and S["keep"]["forced_year"] == 2056
    p.update(remaining_life=60, structure="벽식")         # 설계수명(50) 이상이면 비율 1로 제한
    assert apt.residual_share(60, p) == 1.0 and apt.residual_share(0, p) == 0.0
    nb = base(); nb["completion_year"] = nb["base_year"]            # 신축 직후 → 잔존 비율 1
    assert apt.residual_share(apt.remaining_life(nb), nb) == 1.0
    # 신축 직후(수명 전량) 건물의 잔존가치 = 신축 공사비 × 연면적 / 세대수 (할인 전)
    q = base()
    q.update(years=10, remaining_life=50, infl=0.0, discount=0.0)
    S = apt.compare(q)
    full = q["rebuild_cost_py"] * 1e4 / apt.PY * apt.gross_area(q) / q["households"]
    assert abs(-S["keep"]["c"]["residual"][10] - full * (40 / 50)) < 1e-3   # 10년 경과 → 40/50
    q["remaining_life"] = 10                              # 분석 말 정확히 수명 종료
    S = apt.compare(q)
    assert S["keep"]["forced_year"] == 2036
    S0 = apt.compare(dict(q, remaining_life=10, years=10, structure="벽식"))
    assert S0["keep"]["forced_year"] == 2036 and S0["rebuild"]["c"]["residual"][10] != 0


def test_asset_gain_default_zero_and_effect():
    p = base()
    a = apt.compare(p)
    q = dict(p, asset_gain_py=500.0)
    b = apt.compare(q)
    assert a["rebuild"]["pv_by_cat"]["asset"] == 0
    assert b["rebuild"]["npv_hh"] < a["rebuild"]["npv_hh"] and b["remodel"]["npv_hh"] < a["remodel"]["npv_hh"]


def test_prior_value_estimate():
    p = base()
    p["prior_value"] = None
    v = apt.prior_value_hh(p)
    land = p["site_share"] * p["land_price"] * 1e4
    assert v > land
    p["prior_value"] = 2e8
    assert apt.prior_value_hh(p) == 2e8


def test_warnings():
    p = base()
    assert apt.warnings(p) == []
    p.update(chloride_pct=0.05, carbonation_mm=40.0, cover_mm=30.0, waterproof_last_year=1998)
    w = " ".join(apt.warnings(p))
    assert "염분" in w and "중성화" in w and "방수" in w
    p.update(chloride_pct=0.04, carbonation_mm=20.0, waterproof_last_year=2010)
    assert apt.warnings(p) == []
    p.update(far_allowed=200.0)
    assert any("용적률" in x for x in apt.warnings(p))


def test_run_all_and_csv():
    p = base()
    R = apt.run_all(p)
    assert R["best"] in ("keep", "remodel", "rebuild") and "자문이 아닙니다" in R["text"]
    assert len(apt.yearly_table(p, R)) == p["years"] + 1


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")
