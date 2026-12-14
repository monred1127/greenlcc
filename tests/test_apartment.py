"""노후 공동주택 판정기(core/apartment.py) 검증: 충당금 부족 산식, 비례율·분담금 손계산, 3안 NPV 부호, 경고.
실행: .venv\\Scripts\\python.exe tests\\test_apartment.py   (스크립트 직접 실행)
"""
import copy
import math
import os
import random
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
    # v4.4: 단가가 별표1+논문 기반으로 낮아져 기본 적립(279원)은 부족이 늦다. 적립을 낮춰 비교 구조만 검증
    p = base()
    p["fund_rate"], p["fund_guideline"] = 100.0, 285.0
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
    assert all(S[k]["npv_hh"] > 0 for k in apt.CASES)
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
    assert apt.remaining_life(p) == apt.defaults()["design_life"]["라멘"] - 34 == 16      # v4.10: 구조별 설계수명 차등 근거가 없어 EN 1990 50년으로 통일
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


def test_annex1_items_and_sources():
    d = apt.defaults()
    it = {x["id"]: x for x in d["repair_items"]}
    # 공동주택관리법 시행규칙 별표1(2024.12.27) 주기·수선율
    assert (it["elevator"]["cycle"], it["elevator"]["rate"]) == (15, 1.0)
    assert (it["elevator_rope"]["cycle"],) == (5,)
    assert (it["exterior_paint"]["cycle"], it["exterior_paint"]["rate"]) == (8, 1.0)
    assert (it["roof_waterproof"]["cycle"], it["roof_waterproof"]["rate"]) == (15, 1.0)
    assert (it["water_pipe"]["cycle"], it["water_pipe"]["rate"]) == (15, 1.0)
    assert (it["drain_pipe"]["cycle"], it["drain_pipe"]["rate"]) == (10, 0.1)
    assert (it["parking_floor_part"]["cycle"], it["parking_floor_part"]["rate"]) == (5, 0.1)
    assert all(x.get("source") and x["unit_cost"] > 0 for x in d["repair_items"])
    assert abs(d["fund_benchmarks"]["national_avg_2024"] - 279.0) < 1e-9
    # 공사비 보정 배율은 단가에 선형
    a = apt.repair_items(dict(repair_cost_mult=1.0))[0]["unit_cost"]
    b = apt.repair_items(dict(repair_cost_mult=2.0))[0]["unit_cost"]
    assert abs(b - 2 * a) < 1e-9


def test_partial_superseded_by_full():
    items = [{"id": "p", "cycle": 5, "rate": 0.1, "unit_cost": 100.0, "superseded_by": "f"},
             {"id": "f", "cycle": 15, "rate": 1.0, "unit_cost": 1000.0}]
    out = apt.repair_outflows(items, 1.0, 0, 30, 0.0)
    assert abs(out[5] - 10) < 1e-9 and abs(out[10] - 10) < 1e-9 and abs(out[20] - 10) < 1e-9
    assert abs(out[15] - 1000) < 1e-9 and abs(out[30] - 1000) < 1e-9     # 15·30년차는 전면교체만


def test_rechobi_brackets_and_relief():
    assert apt.rechobi_charge(8e7) == 0 and apt.rechobi_charge(5e7) == 0
    assert abs(apt.rechobi_charge(1.5e8) - 9e6) < 1                      # 5천만×10% + 2천만×20%
    assert abs(apt.rechobi_charge(3.0e8) - 6e7) < 1                      # 5·5·5·5천만 + 2천만×50%
    assert apt.holding_relief(5) == 0 and abs(apt.holding_relief(6) - 0.1) < 1e-12 and abs(apt.holding_relief(9) - 0.4) < 1e-12
    assert apt.holding_relief(10) == 0.5 and apt.holding_relief(15) == 0.6 and apt.holding_relief(25) == 0.7


def test_rechobi_excess_formula():
    p = base()
    p.update(households=100, unit_area=33.058, gfa=3305.8, far_now=200.0, far_allowed=300.0, rebuild_cost_py=1000.0,
             other_cost_pct=20.0, member_price_py=2000.0, sale_price_py=3000.0, prior_value=1e8, new_unit_area=None,
             rc_start_value=1e8, rc_period_years=5, rc_normal_rate=0.0, premium_pct=0.0)
    rb = apt.rebuild_contribution(p)
    rc = apt.rechobi(p, rb)
    # 종료 = 100×2억 + 50×3억 = 3.5e10, 개시 = 1e10, 정상상승 0, 개발비용 1.8e10 → 초과 7e9 → 1인 7천만 → 면제
    assert abs(rc["end_total"] - 3.5e10) < 1e5 and abs(rc["excess_total"] - 7e9) < 1e5
    assert rc["charge_hh"] == 0
    q = dict(p, rc_normal_rate=0.0, member_price_py=3000.0)               # 종료 +1e10 → 1인 1.7억
    rc = apt.rechobi(q, apt.rebuild_contribution(q))
    assert abs(rc["excess_per_member"] - 1.7e8) < 1e4
    assert abs(rc["charge_avg"] - apt.rechobi_charge(1.7e8)) < 1e-6 and abs(rc["charge_avg"] - 1.3e7) < 1e4   # 5천만×10% + 4천만×20%
    r2 = apt.rechobi(dict(q, rc_one_house=True, rc_holding_years=20), apt.rebuild_contribution(q))
    assert abs(r2["charge_hh"] - 0.3 * rc["charge_avg"]) < 1e-6
    r3 = apt.rechobi(dict(q, rc_normal_rate=0.05), apt.rebuild_contribution(q))   # 정상상승분 증가 → 초과이익 감소
    assert r3["excess_total"] < rc["excess_total"]


def test_rechobi_in_rebuild_case():
    p = base()
    p.update(remaining_life=60, member_price_py=4500.0, sale_price_py=6000.0, prior_value=1.0e8, rc_start_value=1.0e8)
    on = apt.compare(p)
    off = apt.compare(dict(p, rc_on=False))
    assert on["rechobi"]["charge_hh"] > 0
    assert on["rebuild"]["pv_by_cat"]["rechobi"] > 0 and off["rebuild"]["pv_by_cat"]["rechobi"] == 0
    assert on["rebuild"]["npv_hh"] > off["rebuild"]["npv_hh"]
    assert abs(on["keep"]["npv_hh"] - off["keep"]["npv_hh"]) < 1e-6 and abs(on["remodel"]["npv_hh"] - off["remodel"]["npv_hh"]) < 1e-6
    rel = apt.compare(dict(p, rc_one_house=True, rc_holding_years=20))
    assert rel["rebuild"]["npv_hh"] < on["rebuild"]["npv_hh"]


def test_special_act_far_and_public_contribution():
    p = base()
    p.update(households=1000, far_now=200.0, far_allowed=300.0)
    r0 = apt.rebuild_contribution(p)
    assert r0["public_units"] == 0 and r0["sale_units"] == r0["add_units"]
    q = dict(p, special_on=True, far_special=400.0, far_avg=250.0, pc_low=20.0, pc_high=60.0)
    r = apt.rebuild_contribution(q)
    # 증가분 200%p 중 평균(250)까지 50%p×20% + 초과 150%p×60% = 100/200×... = (10+90)/200 = 50%
    assert abs(r["public_rate"] - 50.0) < 1e-9 and r["new_units"] == 2000 and r["public_units"] == 500 and r["sale_units"] == 500
    assert r["general_value"] < apt.rebuild_contribution(dict(q, pc_low=0.0, pc_high=0.0))["general_value"]
    d = apt.rebuild_contribution(dict(p, special_on=True))      # 기본: 법정상한 300% × 1.5 = 450%
    assert abs(d["far_applied"] - 450.0) < 1e-9


def test_post_rebuild_premium():
    p = base()
    p["remaining_life"] = 60
    a = apt.compare(p)
    assert a["rebuild"]["pv_by_cat"]["asset"] == 0
    b = apt.compare(dict(p, premium_pct=10.0))
    assert b["rebuild"]["npv_hh"] < a["rebuild"]["npv_hh"] and b["rebuild"]["pv_by_cat"]["asset"] < 0
    assert abs(b["keep"]["npv_hh"] - a["keep"]["npv_hh"]) < 1e-6
    c = apt.compare(dict(p, remodel_premium_pct=10.0))
    assert c["remodel"]["npv_hh"] < a["remodel"]["npv_hh"] and abs(c["rebuild"]["npv_hh"] - a["rebuild"]["npv_hh"]) < 1e-6


def test_deterioration_raises_structural_cost():
    p = base()
    p["remaining_life"] = 60
    a = apt.compare(p)
    assert a["structural"]["total"] == 0
    q = dict(p, chloride_pct=0.06, carbonation_mm=40.0, cover_mm=30.0)
    b = apt.compare(q)
    sr = apt.structural_repair(q)
    dd = apt.defaults()["deterioration"]
    assert abs(sr["share"] - (dd["chloride_share"] + dd["carbonation_share"])) < 1e-12
    assert abs(sr["total"] - sr["share"] * dd["section_repair_cost_m2"] * apt.gross_area(q)) < 1e-3
    assert b["keep"]["pv_by_cat"]["repair"] > a["keep"]["pv_by_cat"]["repair"]
    assert b["remodel"]["pv_by_cat"]["repair"] > a["remodel"]["pv_by_cat"]["repair"]
    assert abs(b["rebuild"]["npv_hh"] - a["rebuild"]["npv_hh"]) < 1e-6        # 재건축은 철거하므로 구조 보수 없음
    only_c = apt.structural_repair(dict(p, chloride_pct=0.03, carbonation_mm=20.0, cover_mm=30.0))
    assert only_c["total"] == 0
    assert apt.structural_repair(dict(q, deterioration_on=False))["total"] == 0


def test_safety_grade_remaining_life():
    p = base()
    auto = apt.remaining_life(p)
    f = apt.defaults()["deterioration"]["grade_life_factor"]
    assert auto == 16
    for g in "ABCDE":
        assert apt.remaining_life(dict(p, safety_grade=g)) == int(16 * f[g])
    assert apt.remaining_life(dict(p, safety_grade="E")) == 0
    assert apt.remaining_life(dict(p, safety_grade="E", remaining_life=30)) == 30      # 직접 입력 우선
    assert apt.compare(dict(p, safety_grade="E"))["keep"]["forced_year"] == 2027


def test_uncertainty_ranges():
    p = base()
    U = apt.uncertainty(p)
    S = apt.compare(p)
    assert [r["var"] for r in U["rows"]] == ["할인율", "공사비", "분양가", "시세 프리미엄", "잔여수명", "수선비 수준"]
    assert all(abs(U["base"][k] - S[k]["npv_hh"]) < 1e-6 for k in apt.CASES)
    rows = {r["var"]: r for r in U["rows"]}
    assert rows["공사비"]["high"]["rebuild"] > rows["공사비"]["low"]["rebuild"]
    assert rows["공사비"]["high"]["keep"] > rows["공사비"]["low"]["keep"]
    assert rows["분양가"]["high"]["rebuild"] < rows["분양가"]["low"]["rebuild"]
    assert rows["시세 프리미엄"]["high"]["rebuild"] < rows["시세 프리미엄"]["low"]["rebuild"]
    assert rows["잔여수명"]["high"]["keep"] != rows["잔여수명"]["low"]["keep"]
    assert rows["수선비 수준"]["high"]["keep"] > rows["수선비 수준"]["low"]["keep"]
    assert U["cheapest_base"] in apt.CASES and all(isinstance(r["changes"], bool) for r in U["rows"])


def test_required_rate_calibration():
    vals = apt.required_rates()
    assert len(vals) >= 4 and min(vals) == 81.7 and max(vals) == 628.8
    assert abs(apt.required_rate_median() - 349.5) < 1e-9           # (308+391)/2
    # 보정 후 새 건물 40년 실질 평균 필요 적립이 문헌 중앙값과 일치
    items = apt.repair_items(dict(repair_cost_mult=1.0))
    got = sum(apt.repair_outflows(items, apt.defaults()["area"]["gfa_per_exclusive"], 0, 40, 0.0)) / (12 * 40)
    assert abs(got - apt.required_rate_median()) < 1e-6
    assert abs(apt.required_rate_reference() - 349.5 * apt.defaults()["repair_cost_multiplier"]) < 1e-9
    assert apt.calibration_factor(dict(repair_calib=2.0)) == 2.0
    assert apt.calibration_factor(None, 81.7) < apt.calibration_factor() < apt.calibration_factor(None, 628.8)


def test_v45_area_basis_remodel_uses_gfa_ratio():
    # 연면적을 직접 넣으면 증축 세대 연면적도 같은 세대당 연면적(연면적/세대수)을 쓴다(기존: 전용×1.67 고정)
    p = base()
    p.update(households=1000, unit_area=59.0, gfa=100000.0, extra_units=100)
    rm = apt.remodel_cost(p)
    assert rm["add_units"] == 100 and abs(rm["add_area"] - 100 * 100000.0 / 1000) < 1e-6
    q = dict(p, gfa=None)
    assert abs(apt.remodel_cost(q)["add_area"] - 100 * 59.0 * 1.67) < 1e-6      # 기본(연면적 자동)은 종전과 동일


def test_v45_rechobi_total_excludes_individual_relief():
    p = base()
    p.update(households=100, unit_area=33.058, gfa=3305.8, far_now=200.0, far_allowed=300.0, rebuild_cost_py=1000.0,
             other_cost_pct=20.0, member_price_py=3000.0, sale_price_py=3000.0, prior_value=1e8, new_unit_area=None,
             rc_start_value=1e8, rc_period_years=5, rc_normal_rate=0.0, premium_pct=0.0)
    r = apt.rechobi(dict(p, rc_one_house=True, rc_holding_years=20), apt.rebuild_contribution(p))
    assert r["charge_avg"] > 0 and abs(r["charge_hh"] - 0.3 * r["charge_avg"]) < 1e-6
    assert abs(r["charge_total"] - r["charge_avg"] * 100) < 1e-6                    # 감면은 내 세대만


def test_v45_zero_prior_value_and_area_edges():
    p = base()
    p.update(land_price=0.0, remaining_life=0)
    assert apt.prior_value_hh(p) == 0.0
    r = apt.rebuild_contribution(p)
    assert r["rights_value"] == 0.0 and abs(r["contribution"] - r["member_unit_price"]) < 1e-6
    apt.run_all(p)                                                               # 0 나눗셈 없이 끝나야 함
    q = base(); q.update(unit_area=0.0)
    f = apt.fund_diagnosis(q, 100.0)
    assert f["required_rate"] == 0.0 and f["levelized_rate"] == 0.0
    # 준공연도가 기준연도보다 미래여도(경과연수 < 0) 첫 수선은 신축과 같은 주기
    it = {"id": "x", "cycle": 5, "rate": 1.0, "unit_cost": 1.0}
    assert apt.repair_outflows([it], 1.0, -3, 10, 0.0) == apt.repair_outflows([it], 1.0, 0, 10, 0.0)


def test_v45_defaults_copy_and_cached_items_isolated():
    d = apt.defaults()
    d["repair_items"][0]["unit_cost"] = -1.0
    d["rechobi"]["exempt"] = 0
    assert apt.defaults()["repair_items"][0]["unit_cost"] > 0 and apt.defaults()["rechobi"]["exempt"] == 8e7
    a = apt.repair_items()
    a[0]["unit_cost"] = -1.0
    assert apt.repair_items()[0]["unit_cost"] > 0


def test_v45_uncertainty_discount_row_matches_full_recompute():
    p = base()
    p.update(remaining_life=20, discount=0.03)
    U = apt.uncertainty(p)
    row = {r["var"]: r for r in U["rows"]}["할인율"]
    for side, r in (("low", 0.02), ("high", 0.04)):
        S = apt.compare(dict(p, discount=r))
        for k in apt.CASES:
            assert abs(row[side][k] - S[k]["npv_hh"]) <= 1e-9 * abs(S[k]["npv_hh"])
    S0 = apt.compare(p)
    U2 = apt.uncertainty(p, S0)                                                  # 기준값을 넘겨도 같은 결과
    assert U2["base"] == U["base"] and U2["rows"][1]["high"] == U["rows"][1]["high"]
    assert apt.uncertainty(dict(p, discount=0.0))["rows"][0]["low_label"] == "0.0%"      # v4.6: 낮은 쪽이 기준(0%)을 넘지 않음(종전 0.1%)


def test_v45_forced_rebuild_timing_and_horizon_edges():
    p = base()
    p.update(remaining_life=10, years=40, rebuild_years=4.0, discount=0.0, infl=0.0)
    S = apt.compare(p)
    c = S["keep"]["c"]
    assert S["keep"]["forced_year"] == 2036
    assert sum(c["contribution"][:11]) == 0 and abs(sum(c["contribution"]) - S["rebuild"]["c"]["contribution"][1] * 4) < 1e-6
    assert all(c["mgmt"][t] == 0 for t in range(11, 15)) and c["mgmt"][15] > 0         # 공사 4년(11~14년차) 동안 운영비 없음
    assert c["rechobi"][14] == S["rebuild"]["c"]["rechobi"][4] and all(c["rechobi"][t] == 0 for t in range(0, 14))
    assert all(c["repair"][t] == 0 for t in range(11, 15))                              # 철거·공사 중 수선 없음
    # 분석기간 1년 + 즉시 강제: 착수만 하고 준공 전 → 재초환·잔존가치·자산가치 없음
    q = dict(p, years=1, remaining_life=0)
    Sq = apt.compare(q)
    assert Sq["keep"]["forced_year"] == 2027 and sum(Sq["keep"]["c"]["rechobi"]) == 0 and sum(Sq["keep"]["c"]["residual"]) == 0
    assert all(abs(Sq[k]["cum_pv"][-1] - Sq[k]["npv_hh"]) < 1e-6 for k in apt.CASES)
    apt.run_all(dict(p, years=1, discount=0.0))


def test_v45_partial_skip_only_when_same_year_and_item_ids_exist():
    d = apt.defaults()
    ids = {x["id"] for x in d["repair_items"]}
    assert all(x["superseded_by"] in ids for x in d["repair_items"] if x.get("superseded_by"))
    items = apt.repair_items(dict(repair_calib=1.0, repair_cost_mult=1.0))
    out = apt.repair_outflows(items, 1.0, 0, 30, 0.0)
    it = {x["id"]: x for x in items}
    # 15년차: 바닥 부분수리(5년 주기)는 전면교체와 겹쳐 생략, 그 외 항목은 유지
    part15 = it["parking_floor_part"]["rate"] * it["parking_floor_part"]["unit_cost"]
    no_skip = [dict(x, superseded_by=None) for x in items]
    out2 = apt.repair_outflows(no_skip, 1.0, 0, 30, 0.0)
    assert abs((out2[15] - out[15]) - part15) < 1e-9 and abs((out2[30] - out[30]) - part15) < 1e-9
    assert abs(out2[10] - out[10]) < 1e-12 and abs(out2[20] - out[20]) < 1e-12
    # 준공 12년 경과: 부분수리 3·8·13년차, 전면교체 3·18년차 → 3년차만 생략
    o12 = apt.repair_outflows([dict(x) for x in items if x["id"].startswith("parking_floor")], 1.0, 12, 20, 0.0)
    full, part = it["parking_floor_full"]["unit_cost"], part15
    assert abs(o12[3] - full) < 1e-9 and abs(o12[8] - part) < 1e-9 and abs(o12[13] - part) < 1e-9 and abs(o12[18] - full) < 1e-9


def test_v45_sensitivity_consistent_with_special_act():
    p = base()
    p.update(special_on=True, far_special=400.0, far_avg=250.0, pc_low=20.0, pc_high=60.0)
    head = apt.rebuild_contribution(p)
    s = {(x["cost_py"], x["far"]): x for x in apt.rebuild_sensitivity(p)}
    assert abs(s[(900, 400.0)]["contribution"] - head["contribution"]) < 1e-6          # 표의 기준 칸 = 헤드라인 분담금
    assert abs(s[(900, 400.0)]["proportional_rate"] - head["proportional_rate"]) < 1e-12
    q = dict(p, special_on=False, far_allowed=400.0)
    assert apt.rebuild_contribution(q)["contribution"] != head["contribution"]       # 공공기여가 실제로 반영됨

def test_v46_units_hand_calculation_headlines():
    # 기본 입력(1000세대, 전용 59㎡, 연면적 1.67배, 용적률 200→300, 벽식 1992 준공, 2026 기준)을 평(3.3058㎡)·만원 단위로 손계산
    p = base()
    PY = 3.3058
    hh, ua = 1000, 59.0
    gfa = hh * ua * 1.67
    new_gfa = gfa * 1.5
    total_cost = 900e4 * new_gfa / PY * 1.25
    member = 2900e4 * ua / PY
    post = hh * member + 500 * 3200e4 * ua / PY                         # 신축 1500세대 중 일반분양 500
    pv0 = 30 * 800 * 1e4 + 900e4 / PY * gfa / hh * (16 / 50)             # 대지지분×토지단가 + 감가 건물가치(잔여 16/50년)
    prop = (post - total_cost) / (hh * pv0)
    r = apt.rebuild_contribution(p)
    assert abs(r["proportional_rate"] - prop) < 1e-12
    assert abs(r["contribution"] - (member - pv0 * prop)) < 1e-3
    # 리모델링 운영탄소: 에너지비/130원/kWh × ×0.85 × 연면적(증축 포함) × (40-공사 3년) × 배출계수(전력·가스 50:50, kg/kWh) / 1000
    S = apt.compare(p)
    ef = 0.296 * 0.4173 + 0.704 * 0.202
    tot = gfa + 150 * gfa / hh
    assert abs(S["remodel"]["operational_t"] - 14000 / 130 * 0.85 * tot * 37 * ef / 1000) < 1e-6
    assert abs(S["remodel"]["embodied_t"] - 500 * 0.35 * tot / 1000) < 1e-9
    assert abs(S["rebuild"]["embodied_t"] - (40 * gfa + 500 * new_gfa) / 1000) < 1e-9


def test_v46_sensitivity_contains_headline_case():
    # 입력 공사비가 고정 격자(800/900/1100/1300)에 없어도 표에 기준 행이 있어 헤드라인 분담금과 일치해야 한다
    p = base_with(rebuild_cost_py=1000.0)
    head = apt.rebuild_contribution(p)["contribution"]
    s = {(x["cost_py"], x["far"]): x["contribution"] for x in apt.rebuild_sensitivity(p)}
    assert abs(s[(1000.0, p["far_allowed"])] - head) < 1e-6
    assert (900, 300.0) in s and (1300, 300.0) in s                    # 기존 격자는 유지


def test_v46_json_keys_used_or_reference_only():
    import json
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    d = json.load(open(os.path.join(root, "app", "data", "apartment_defaults.json"), encoding="utf-8"))
    src = open(os.path.join(root, "app", "core", "apartment.py"), encoding="utf-8").read()
    assert "reference_only" in d["_meta"]
    ref = {("required_rate_sources",), ("fund_benchmarks", "seoul_avg_2024"), ("fund_benchmarks", "required_ref_kieae2016"), ("uncertainty", "repair_level"), ("repair_cost_calibration", "source"), ("area", "source")}
    for k, v in d.items():
        if k == "_meta" or k.endswith("_note") or k == "repair_items":
            continue
        assert f'"{k}"' in src, f"JSON 최상위 키 {k} 를 코드가 읽지 않음"
        if isinstance(v, dict):
            for k2 in v:
                if k2.endswith("note") or (k, k2) in ref or (k,) in ref:
                    continue
                assert f'"{k2}"' in src, f"JSON {k}.{k2} 를 코드가 읽지 않음(참고용이면 reference_only 에 명시)"
    for k in ("id", "cycle", "rate", "unit_cost", "superseded_by"):
        assert f'"{k}"' in src
    for it in d["repair_items"]:
        assert set(it) <= {"id", "name", "cycle", "rate", "unit_cost", "superseded_by", "source"}


def test_v46_holding_relief_follows_json_table():
    # JSON holding_relief 표가 실제로 계산에 쓰인다(표를 바꾸면 감면율이 바뀜)
    dd = apt.defaults()
    tbl = dict(dd["rechobi"]["holding_relief"], **dd["rechobi_assumed"]["holding_relief_interp"])
    for y in (0, 5, 5.9, 6, 7, 8.5, 9, 9.99, 10, 14, 15, 19, 20, 40):
        keys = [int(k) for k in tbl if int(k) <= y]
        want = tbl[str(max(keys))] if keys else 0.0
        assert abs(apt.holding_relief(y) - want) < 1e-12, y
    apt._D()["rechobi"]["holding_relief"]["6"] = 0.25
    try:
        assert abs(apt.holding_relief(6) - 0.25) < 1e-12
    finally:
        apt._D()["rechobi"]["holding_relief"]["6"] = 0.10
    assert abs(apt.holding_relief(6) - 0.10) < 1e-12


def test_v46_defaults_come_from_json_and_ui_agrees():
    d = apt.defaults()
    p = apt.default_inputs()
    assert p["fund_rate"] == d["fund_benchmarks"]["national_avg_2024"]
    assert p["remodel_life_ext"] == d["remodel_life_ext_years"]
    assert apt.design_life({"structure": "벽식"}) == d["design_life"]["벽식"] and apt.design_life({"structure": "무량판"}) == d["design_life"]["무량판"]
    assert abs(apt.gross_area({"households": 10, "unit_area": 60.0}) - 10 * 60.0 * d["area"]["gfa_per_exclusive"]) < 1e-9
    # 화면 위젯의 초기값이 core 기본 입력/JSON 과 같다
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
    from streamlit.testing.v1 import AppTest

    def page():
        import sys
        import ui_apartment
        ui_apartment.page_apartment({})
    at = AppTest.from_function(page, default_timeout=300)
    at.run()
    assert not at.exception
    w = {x.key: x.value for x in list(at.number_input) + list(at.selectbox) + list(at.checkbox)}
    pct = {"apt.dr": "discount", "apt.if": "infl", "apt.og": "opex_growth"}
    mp = {"apt.cy": "completion_year", "apt.hh": "households", "apt.ua": "unit_area", "apt.fl": "floors", "apt.fn": "far_now", "apt.fa": "far_allowed",
          "apt.ss": "site_share", "apt.st": "structure", "apt.fr": "fund_rate", "apt.fb": "fund_balance", "apt.yr": "years",
          "apt.mc": "mgmt_cost", "apt.ec": "energy_cost", "apt.rc": "rebuild_cost_py", "apt.sp": "sale_price_py", "apt.mp": "member_price_py",
          "apt.ry": "rebuild_years", "apt.rm": "rent_month", "apt.oc": "other_cost_pct", "apt.lp": "land_price", "apt.mm": "remodel_cost_m2",
          "apt.eu": "extra_units", "apt.mry": "remodel_years", "apt.mo": "remodel_other_pct", "apt.rx": "remodel_life_ext", "apt.ag": "asset_gain_py"}
    for k, key in mp.items():
        assert w[k] == p[key], (k, w[k], p[key])
    for k, key in pct.items():
        assert abs(w[k] / 100 - p[key]) < 1e-12, k
    assert w["apt.rcn"] == d["rechobi_assumed"]["period_years"] and abs(w["apt.rcr"] / 100 - d["rechobi_assumed"]["normal_rate"]) < 1e-12
    assert w["apt.slc"] == d["special_act"]["legal_cap_far"] and w["apt.sfa"] == d["special_act_assumed"]["far_avg"]
    assert w["apt.pcl"] == d["special_act"]["rate_low"] and w["apt.pch"] == d["special_act"]["rate_high"]
    assert w["apt.pp"] == d["premium"]["rebuild_pct"] and w["apt.rpp"] == d["premium"]["remodel_pct"]
    assert w["apt.rc1"] is False and w["apt.rcon"] is True and w["apt.det"] is True and w["apt.sa"] is False


def test_v46_contribution_neutral_inputs_are_documented_in_ui():
    # 전 세대 동일 가정이라 세대당 분담금 = (총사업비 - 일반분양수입)/세대수 → 조합원 분양가·종전평가액·토지단가·대지지분은 분담금에 무관(비례율·재초환에만 영향)
    p = base()
    c0 = apt.rebuild_contribution(p)
    for kw in (dict(member_price_py=4000.0), dict(prior_value=3e8), dict(land_price=1500.0), dict(site_share=60.0)):
        r = apt.rebuild_contribution(dict(p, **kw))
        assert abs(r["contribution"] - c0["contribution"]) < 1e-3, kw
    assert abs(c0["contribution"] - (c0["total_cost"] - c0["general_value"]) / p["households"]) < 1e-3
    assert apt.rebuild_contribution(dict(p, land_price=1500.0))["proportional_rate"] != c0["proportional_rate"]   # 비례율은 변함
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
    from streamlit.testing.v1 import AppTest

    def page():
        import ui_apartment
        ui_apartment.page_apartment({})
    at = AppTest.from_function(page, default_timeout=300)
    at.run()
    helps = {x.key: (x.help or "") for x in at.number_input}
    for k in ("apt.mp", "apt.pv", "apt.lp", "apt.ss"):
        assert "분담금" in helps[k], k


def test_v46_negative_opening_balance_is_a_shortfall_year_zero():
    # 초기 잔액이 음수면(미납·차입 등) t=0 부터 부족이다. deficit > 0 이면 최초 부족 연도도 있어야 한다.
    p = base_with(fund_balance=-1e8)
    f = apt.fund_diagnosis(p, 5000.0)                      # 적립이 커서 1년차에는 잔액이 양수로 돌아선다
    assert f["rows"][1]["balance"] > 0 and f["deficit"] == 1e8
    assert f["first_shortfall_t"] == 0 and f["first_shortfall_year"] == p["base_year"]
    ok = apt.fund_diagnosis(base_with(fund_balance=0.0), 5000.0)
    assert ok["deficit"] == 0.0 and ok["first_shortfall_t"] is None


def test_v46_uncertainty_discount_low_never_above_base():
    for r in (-0.03, 0.0, 0.0005, 0.005, 0.03):
        p = base_with(discount=r, remaining_life=60)
        row = {x["var"]: x for x in apt.uncertainty(p)["rows"]}["할인율"]
        lo, hi = float(row["low_label"].rstrip("%")) / 100, float(row["high_label"].rstrip("%")) / 100
        assert lo <= r + 5e-4 and hi >= r - 5e-4 and lo <= hi, (r, lo, hi)


def test_v46_forced_rebuild_unfinished_at_horizon_gets_prorata_residual_and_carbon():
    # v4.5 미결: 강제 재건축이 분석기간 뒤에 끝나면 잔존가치·내재탄소가 0/전량이었다 → 기간 내 공정률만큼 반영
    p = base_with(remaining_life=8, years=10, rebuild_years=4.0, discount=0.0, infl=0.0)
    S = apt.compare(p)
    k = S["keep"]
    assert k["forced_year"] == p["base_year"] + 8
    rb = k["extra"]
    new_area_hh = rb["new_gfa"] / rb["new_units"]
    full = p["rebuild_cost_py"] * 1e4 / apt.PY * new_area_hh                 # 신축 직후 잔존가치(세대당)
    prog = (10 - 8) / 4                                                      # 착공 8년 말, 공사 4년 중 2년 진행
    assert abs(-k["c"]["residual"][10] - full * prog) < 1e-3
    assert abs(k["c"]["rechobi"][10]) == 0 and abs(sum(k["c"]["asset"])) == 0       # 준공 전이므로 재초환·시세 프리미엄은 없다
    gfa = apt.gross_area(p)
    assert abs(k["embodied_t"] - (40 * gfa + 500 * rb["new_gfa"] * prog) / 1000) < 1e-9
    assert sum(k["c"]["contribution"]) > 0 and abs(sum(k["c"]["contribution"]) - rb["contribution"] * prog) < 1e-3
    # 정확히 기간 말 착공이면 진행 0: 잔존가치·내재탄소(신축분) 없음, 철거만
    q = apt.compare(base_with(remaining_life=10, years=10, discount=0.0, infl=0.0))["keep"]
    assert sum(q["c"]["residual"]) == 0 and abs(q["embodied_t"] - 40 * gfa / 1000) < 1e-9
    # 준공이 기간 안이면 종전 결과와 같다(기본 입력)
    d = apt.compare(base())["keep"]
    assert d["embodied_t"] == (40 * gfa + 500 * d["extra"]["new_gfa"]) / 1000
    # 재건축안이 기간보다 길게 걸려도 같은 규칙(공사비는 진행분만, 잔존가치도 진행분만)
    r = apt.compare(base_with(years=10, rebuild_years=20.0, discount=0.0, infl=0.0))["rebuild"]
    rbx = r["extra"]
    assert abs(sum(r["c"]["contribution"]) - rbx["contribution"] * 0.5) < 1e-3
    assert abs(-r["c"]["residual"][10] - p["rebuild_cost_py"] * 1e4 / apt.PY * rbx["new_gfa"] / rbx["new_units"] * 0.5) < 1e-3


def test_v46_remodel_longer_than_horizon_prorata():
    p = base_with(years=10, remodel_years=20.0, remaining_life=60, discount=0.0, infl=0.0)
    S = apt.compare(p)["remodel"]
    area_hh = apt.gross_area(p) / p["households"]
    full = p["rebuild_cost_py"] * 1e4 / apt.PY * area_hh
    old, new = (60 - 10) / 50, 1.0                                          # 기존 건물 잔존 비율(1로 제한) / 연장 후
    assert abs(-S["c"]["residual"][10] - full * min(1.0, old)) < 1e-3       # 아직 기존 건물: 잔존 가치는 기존 수명 기준
    assert abs(sum(S["c"]["asset"])) == 0                                   # 준공 전: 시세 프리미엄 없음
    prog = 10 / 20
    rm = S["extra"]
    assert abs(S["embodied_t"] - 500 * 0.35 * (apt.gross_area(p) + rm["add_area"]) * prog / 1000) < 1e-9
    q = apt.compare(base_with(years=10, remodel_years=20.0, remaining_life=20, discount=0.0, infl=0.0))["remodel"]
    old_q = (20 - 10) / 50
    new_q = (20 + 25 - 10) / 50
    assert abs(-q["c"]["residual"][10] - full * (old_q + prog * (new_q - old_q))) < 1e-3


def _scribble(x):
    """결과 객체의 모든 가변 컨테이너 안 숫자를 망가뜨린다(캐시 오염 검사용)."""
    if isinstance(x, dict):
        for k in list(x):
            if isinstance(x[k], (dict, list)):
                _scribble(x[k])
            elif isinstance(x[k], (int, float)) and not isinstance(x[k], bool):
                x[k] = -123456.789
    elif isinstance(x, list):
        for i, v in enumerate(x):
            if isinstance(v, (dict, list)):
                _scribble(v)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                x[i] = -123456.789


def test_v46_cache_isolation_second_call_unaffected_by_mutating_first():
    a, b = base(), base_with(households=500, unit_area=84.0, discount=0.05, repair_cost_mult=1.0)
    ref_b = apt.run_all(b)
    ref_a = apt.run_all(a)
    R1 = apt.run_all(a)
    _scribble(R1)
    assert apt.run_all(a)["scenarios"]["keep"]["npv_hh"] == ref_a["scenarios"]["keep"]["npv_hh"]
    assert apt.run_all(b) == ref_b and apt.run_all(a) == ref_a
    d1 = apt.defaults()
    _scribble(d1)
    assert apt.defaults()["rechobi"]["exempt"] == 8e7 and apt.run_all(a) == ref_a
    r1 = apt.repair_items(a)
    _scribble(r1)
    assert apt.repair_items(a)[0]["unit_cost"] > 0 and apt.run_all(a) == ref_a
    p1 = apt.default_inputs()
    p1["households"] = -1
    assert apt.default_inputs()["households"] == 1000
    # 불확실성 표의 base 가 행마다 같은 dict 를 가리키지 않는다(한 곳을 고쳐도 다른 곳이 안 변함)
    U = apt.uncertainty(a)
    U["rows"][0]["base"]["keep"] = 0.0
    assert U["rows"][1]["base"]["keep"] != 0.0 and U["base"]["keep"] != 0.0
    # 입력 dict 는 계산이 바꾸지 않는다
    snap = copy.deepcopy(a)
    apt.run_all(a)
    assert a == snap
    # 캐시 키: 보정 배율·공사비 배율이 다르면 항목 단가가 다르다
    assert apt.repair_items(dict(repair_cost_mult=1.0))[0]["unit_cost"] != apt.repair_items(dict(repair_cost_mult=2.0))[0]["unit_cost"]
    assert apt.repair_items(dict(repair_calib=1.0, repair_cost_mult=1.0))[0]["unit_cost"] != apt.repair_items(dict(repair_calib=3.0, repair_cost_mult=1.0))[0]["unit_cost"]


def test_v46_doc_matches_code_numbers():
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    doc = open(os.path.join(root, "docs", "apartment_lcc.md"), encoding="utf-8").read()
    d = apt.defaults()
    assert f"{len(d['repair_items'])}개 항목" in doc and "28개 항목" not in doc                  # 수선 항목 수
    src = open(os.path.join(root, "tests", "test_apartment.py"), encoding="utf-8").read()
    n = len(re.findall(r"^def test_", src, flags=re.M))
    m = re.search(r"테스트 총 (\d+)개", doc)
    assert m and int(m.group(1)) == n, (m and m.group(1), n)                                      # 문서의 테스트 개수
    for needle in (f"{apt.required_rate_median():g}", f"{d['repair_cost_multiplier']:g}", f"{d['rechobi']['exempt'] / 1e7:g}천만원",
                   f"{d['carbon']['kwh_price_krw']}원/kWh", f"{d['deterioration']['section_repair_cost_m2'] / 1e4:g}만원/㎡", f"{apt.calibration_factor():.2f}"):
        assert needle in doc, needle
    assert "pytest" not in open(os.path.join(root, "tests", "test_apartment.py"), encoding="utf-8").read().split('"""')[1]


def test_v46_uncertainty_premium_row_brackets_user_premium():
    # 시세 프리미엄 행의 낮음~높음이 입력 프리미엄(예: 20%, -5%)을 포함해 기준값이 범위 안에 있어야 한다
    for kw in (dict(premium_pct=20.0, remodel_premium_pct=30.0), dict(premium_pct=-5.0, remodel_premium_pct=-10.0), dict(premium_pct=8.0, remodel_premium_pct=3.0), {}):
        p = base_with(remaining_life=10, **kw)
        row = {x["var"]: x for x in apt.uncertainty(p)["rows"]}["시세 프리미엄"]
        for k in apt.CASES:
            lo, hi = sorted((row["low"][k], row["high"][k]))
            assert lo - 1e-3 <= row["base"][k] <= hi + 1e-3, (kw, k)
    row0 = {x["var"]: x for x in apt.uncertainty(base())["rows"]}["시세 프리미엄"]
    assert row0["low_label"] == "0%" and row0["high_label"] == "15%"             # 기본(프리미엄 0)은 종전과 같다


# ---- v4.6 property fuzz: random.Random(seed) 로 유효 입력 200벌 → 주 진입점(run_all)의 불변식
def _fuzz_inputs(rng):
    p = apt.default_inputs(); p["base_year"] = 2026
    hh = rng.randint(10, 5000); ua = rng.uniform(20, 150)
    p.update(households=hh, unit_area=ua, completion_year=rng.randint(1955, 2026),
             far_now=rng.uniform(50, 400), site_share=rng.uniform(5, 80), structure=rng.choice(["벽식", "라멘", "무량판"]),
             years=rng.randint(10, 60), discount=rng.uniform(-0.03, 0.10), infl=rng.uniform(-0.02, 0.08), opex_growth=rng.uniform(-0.02, 0.06),
             mgmt_cost=rng.uniform(0, 30000), energy_cost=rng.uniform(0, 40000), rebuild_cost_py=rng.uniform(800, 1300),
             sale_price_py=rng.uniform(1000, 8000), member_price_py=rng.uniform(1000, 8000), rebuild_years=rng.uniform(0.5, 8),
             rent_month=rng.uniform(0, 3e6), other_cost_pct=rng.uniform(0, 50), land_price=rng.uniform(0, 3000),
             remodel_cost_m2=rng.uniform(5e5, 3e6), extra_units=rng.randint(0, int(hh * 0.3)), remodel_years=rng.uniform(0.5, 6),
             remodel_other_pct=rng.uniform(0, 30), fund_rate=rng.uniform(0, 800), fund_balance=rng.uniform(-2e8, 1e10))
    p["far_allowed"] = p["far_now"] + rng.uniform(-30, 300) if rng.random() < .9 else rng.uniform(50, 600)
    p["far_allowed"] = max(50.0, p["far_allowed"])
    if rng.random() < .3: p["gfa"] = hh * ua * rng.uniform(1.1, 1.8)
    if rng.random() < .3: p["remaining_life"] = rng.randint(0, 80)
    if rng.random() < .3: p["safety_grade"] = rng.choice("ABCDE")
    if rng.random() < .3: p.update(chloride_pct=rng.uniform(0, 0.1), carbonation_mm=rng.uniform(0, 60), cover_mm=rng.uniform(10, 60))
    if rng.random() < .3: p["waterproof_last_year"] = rng.randint(1980, 2026)
    if rng.random() < .3: p["prior_value"] = rng.uniform(1e7, 1e9)
    if rng.random() < .3: p["rc_start_value"] = rng.uniform(1e7, 1e9)
    if rng.random() < .3: p.update(special_on=True, far_special=rng.choice([None, rng.uniform(100, 700)]), far_avg=rng.uniform(100, 400), pc_low=rng.uniform(0, 50), pc_high=rng.uniform(0, 80))
    if rng.random() < .3: p.update(rc_one_house=True, rc_holding_years=rng.uniform(0, 30))
    if rng.random() < .3: p["rc_on"] = False
    if rng.random() < .3: p.update(premium_pct=rng.uniform(-20, 40), remodel_premium_pct=rng.uniform(-20, 40), asset_gain_py=rng.uniform(0, 1500))
    if rng.random() < .2: p["new_unit_area"] = rng.uniform(30, 120)
    if rng.random() < .3: p["fund_guideline"] = rng.uniform(0, 900)
    if rng.random() < .2: p["deterioration_on"] = False
    if rng.random() < .2: p["remodel_life_ext"] = rng.randint(0, 40)
    return p

def _close(a, b, tol=1e-7):
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))

def _fuzz_check(p):
    errs = []
    R = apt.run_all(p)
    S = R["scenarios"]; N = int(p["years"])
    for k, s in S.items():
        cc = s["c"]
        tot_nom = sum(sum(v) for v in cc.values())
        if not _close(sum(s["nominal"]), tot_nom): errs.append(f"{k} nominal != sum cats")
        if not _close(s["npv_hh"], sum(s["pv"])) or not _close(s["npv_hh"], sum(s["pv_by_cat"].values())): errs.append(f"{k} npv != sum parts")
        if not _close(s["cum_pv"][-1], s["npv_hh"]) or not _close(s["cum_nominal"][-1], sum(s["nominal"])): errs.append(f"{k} cum")
        for cat in ("repair", "relocation", "mgmt", "energy", "rechobi"):
            if min(cc[cat]) < -1e-6 and not (cat=="repair" and p["infl"]<0): errs.append(f"{k} {cat} negative {min(cc[cat])}")
        if max(cc["residual"]) > 1e-6: errs.append(f"{k} residual positive")
        ag = p.get("asset_gain_py", 0) >= 0
        if max(cc["asset"]) > 1e-6 and ag and (p.get("premium_pct") or 0) >= 0 and (p.get("remodel_premium_pct") or 0) >= 0: errs.append(f"{k} asset positive")
        if not _close(s["carbon_t"], s["embodied_t"] + s["operational_t"]) or s["carbon_t"] < -1e-9: errs.append(f"{k} carbon")
        if not _close(s["total_with_carbon_hh"], s["npv_hh"] + s["carbon_t"] / s["units"] * apt.defaults()["carbon"]["carbon_price_krw_per_t"]): errs.append(f"{k} total_with_carbon")
        if s["units"] <= 0: errs.append("units")
        if len(s["nominal"]) != N + 1: errs.append("len")
    best = min(apt.CASES, key=lambda k: S[k]["total_with_carbon_hh"])
    if R["best"] != best: errs.append("best != argmin")
    for k in ("remodel", "rebuild"):
        cy = S[k]["crossover_year"]
        want = next((p["base_year"] + t for t in range(1, N + 1) if S["keep"]["cum_pv"][t] > S[k]["cum_pv"][t]), None)
        if cy != want: errs.append("crossover")
    f = R["fund_current"]
    rows = f["rows"]
    if len(rows) != N + 1: errs.append("fund rows")
    for t in range(1, N + 1):
        if not _close(rows[t]["balance"], rows[t-1]["balance"] + rows[t]["inflow"] - rows[t]["outflow"]): errs.append("fund balance recursion"); break
    if (f["deficit"] > 0) != (f["first_shortfall_t"] is not None): errs.append(f"fund deficit/first mismatch {f['deficit']} {f['first_shortfall_t']}")
    if f["deficit"] < 0 or f["required_rate"] < 0 or f["levelized_rate"] < 0: errs.append("fund neg")
    if not _close(f["min_balance"], min(r["balance"] for r in rows)): errs.append("min_balance")
    if f["deficit"] > 0 and f["shortfall_hh_pv"] > f["shortfall_hh_nominal"] + 1e-9 and p["discount"] >= 0: errs.append("pv>nominal")
    fr = apt.fund_diagnosis(dict(p, fund_balance=max(0.0, p["fund_balance"])), f["required_rate"] * 1.0000001 + 1e-6)
    if f["required_rate"] + 1e-9 < f["levelized_rate"]: errs.append("levelized>required")
    hi_rate = apt.fund_diagnosis(p, p["fund_rate"] * 1.1 + 1)
    if hi_rate["deficit"] > f["deficit"] + 1e-6: errs.append("deficit not monotone in rate")
    hi_bal = apt.fund_diagnosis(dict(p, fund_balance=p["fund_balance"] + 1e8), p["fund_rate"])
    if hi_bal["deficit"] > f["deficit"] + 1e-6: errs.append("deficit not monotone in balance")
    if S["keep"]["forced_year"] is not None and S["keep"]["forced_year"] != p["base_year"] + max(1, apt.remaining_life(p)): errs.append("forced year")
    if (S["keep"]["forced_year"] is not None) != (max(1, apt.remaining_life(p)) <= N): errs.append("forced flag")
    if fr["deficit"] > 1e-3 * max(1, p["households"]): 
        errs.append(f"required_rate insufficient: deficit {fr['deficit']}")
    fl = R["fund_guideline"]
    if fl["rate"] != (p["fund_guideline"] if p.get("fund_guideline") is not None else apt.required_rate_reference()): errs.append("guideline rate")
    rb = R["rebuild"]
    if rb["new_units"] < p["households"] or rb["add_units"] != rb["new_units"] - p["households"]: errs.append("units")
    if rb["sale_units"] + rb["public_units"] != rb["add_units"] or rb["sale_units"] < 0: errs.append("sale+public")
    if not (0 <= rb["public_rate"] <= 100): errs.append("public_rate")
    if not _close(rb["proportional_rate"] * rb["pre_total"], rb["post_total"] - rb["total_cost"]) and rb["pre_total"] > 0: errs.append("prop rate identity")
    if not _close(rb["contribution"], rb["member_unit_price"] - rb["rights_value"]): errs.append("contribution identity")
    rc = R["rechobi"]
    if rc["charge_hh"] > rc["charge_avg"] + 1e-6 or rc["charge_hh"] < 0 or not (0 <= rc["relief"] <= 0.7 + 1e-12): errs.append("rechobi")
    if rc["charge_avg"] < 0 or rc["excess_per_member"] < 0: errs.append("rechobi neg")
    # sensitivity monotone in cost
    sens = {}
    for x in R["sensitivity"]: sens.setdefault(x["far"], []).append((x["cost_py"], x["contribution"]))
    for far, lst in sens.items():
        lst.sort()
        for a, b in zip(lst, lst[1:]):
            if b[1] < a[1] - 1e-6: errs.append("sens cost monotone"); break
    # uncertainty
    U = R["uncertainty"]
    for row in U["rows"]:
        if row["var"] != "시세 프리미엄": continue
        for k in apt.CASES:
            lo, hi = sorted((row["low"][k], row["high"][k]))
            if not (lo - 1e-6 * max(1, abs(lo)) <= row["base"][k] <= hi + 1e-6 * max(1, abs(hi))):
                errs.append(f"unc {row['var']} {k} base not between low/high ({row['low'][k]:.4g},{row['base'][k]:.4g},{row['high'][k]:.4g})")
        if row["cheapest_base"] != min(row["base"], key=row["base"].get): errs.append("cheapest_base")
    if apt.remaining_life(p) < 0 or not (0 <= apt.residual_share(apt.remaining_life(p), p) <= 1): errs.append("life")
    if len(apt.yearly_table(p, R)) != N + 1: errs.append("table")
    return errs


def test_v46_property_fuzz_invariants():
    for seed, n in ((20261214, 120), (7, 80)):
        rng = random.Random(seed)
        for i in range(n):
            p = _fuzz_inputs(rng)
            errs = _fuzz_check(p)
            assert not errs, (seed, i, errs[:3])


def test_v46_nan_and_inf_inputs_raise_value_error():
    for k in ("households", "unit_area", "gfa", "far_now", "far_allowed", "site_share", "fund_balance", "fund_rate", "discount", "infl", "opex_growth",
              "mgmt_cost", "energy_cost", "rebuild_cost_py", "sale_price_py", "member_price_py", "rent_month", "other_cost_pct", "remodel_cost_m2",
              "remodel_years", "rebuild_years", "asset_gain_py", "premium_pct", "years", "rc_normal_rate", "rc_period_years", "prior_value", "land_price"):
        for bad in (float("nan"), float("inf"), float("-inf")):
            assert _raises_value_error(lambda: apt.run_all(base_with(**{k: bad}))), (k, bad)
    apt.run_all(base_with(fund_balance=0.0))


def test_v46_ui_discloses_unfinished_forced_rebuild_and_invalid_input_message():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
    from streamlit.testing.v1 import AppTest

    def page():
        import ui_apartment
        ui_apartment.page_apartment({})
    at = AppTest.from_function(page, default_timeout=300)
    at.run()
    assert not any("공정률" in i.value for i in at.info)                      # 기본: 준공이 기간 안
    nr = {w.key: w for w in at.number_input}
    nr["apt.rl"].set_value(38).run()                                           # 38년 후 착공 + 공사 4년 → 기간(40년) 뒤 준공
    assert not at.exception and any("공정률" in i.value for i in at.info)
    # 코어가 ValueError 를 내는 입력(예: 안전진단 외 허용 범위를 벗어난 값)은 예외 대신 안내 문구
    import ui_apartment
    try:
        ui_apartment.apt.run_all(dict(base(), discount=-1.0))
    except ValueError:
        pass
    else:
        raise AssertionError("ValueError 기대")


def _raises_value_error(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def _finite(x):
    if isinstance(x, float):
        return math.isfinite(x)
    if isinstance(x, dict):
        return all(_finite(v) for v in x.values())
    if isinstance(x, (list, tuple)):
        return all(_finite(v) for v in x)
    return True


def test_v46_invalid_inputs_raise_value_error():
    # v4.5 미결: 할인율 ≤ -100% 가 0 나눗셈(ZeroDivisionError)이었다. 이제 명시적 ValueError.
    for bad in (dict(discount=-1.0), dict(discount=-2.0), dict(discount=1e9), dict(infl=-1.0), dict(infl=50.0), dict(opex_growth=-1.5),
                dict(households=0), dict(years=0), dict(years=-3), dict(years=500), dict(far_now=0.0), dict(far_allowed=0.0),
                dict(safety_grade="Z"), dict(structure="x"), dict(unit_area=-5.0), dict(gfa=-1000.0), dict(rebuild_years=-1.0),
                dict(remodel_years=-2.0), dict(rent_month=-1e6), dict(other_cost_pct=-100.0), dict(rc_period_years=-1),
                dict(special_on=True, pc_low=200.0), dict(prior_value=-1e8)):
        assert _raises_value_error(lambda: apt.run_all(base_with(**bad))), bad
        assert _raises_value_error(lambda: apt.compare(base_with(**bad))), bad
    assert _raises_value_error(lambda: apt.fund_diagnosis(base_with(discount=-1.0), 100.0))
    assert _raises_value_error(lambda: apt.rebuild_contribution(base_with(far_now=0.0)))
    apt.run_all(base_with(discount=-0.99))             # 경계 안쪽은 그대로 계산


def base_with(**kw):
    p = base()
    p.update(kw)
    return p


def test_v46_boundaries_finite_and_no_unexpected_exception():
    cases = [dict(households=1), dict(households=10**9), dict(households=1e-6), dict(unit_area=0.0), dict(unit_area=1e-6), dict(unit_area=1e9),
             dict(years=1), dict(years=60), dict(discount=0.0), dict(discount=-0.5), dict(discount=0.3), dict(infl=0.0), dict(infl=1.0),
             dict(far_allowed=1e9), dict(gfa=1e-6), dict(gfa=1e9), dict(rebuild_years=0.0), dict(rebuild_years=1e-6), dict(rebuild_years=100.0),
             dict(remodel_years=0.0), dict(remodel_years=100.0), dict(remaining_life=0), dict(remaining_life=1000), dict(remaining_life=0, years=1),
             dict(completion_year=2040), dict(completion_year=1800), dict(extra_units=10**9), dict(fund_balance=-1e9), dict(fund_balance=1e15),
             dict(fund_rate=0.0), dict(sale_price_py=0.0, member_price_py=0.0), dict(rebuild_cost_py=0.0), dict(rebuild_cost_py=1e9),
             dict(remodel_cost_m2=0.0), dict(energy_cost=0.0), dict(mgmt_cost=0.0), dict(rc_period_years=0), dict(rc_period_years=100),
             dict(rc_one_house=True, rc_holding_years=1000), dict(special_on=True, far_special=100.0), dict(special_on=True, far_legal_cap=0.0),
             dict(special_on=True, far_avg=1e9), dict(waterproof_last_year=2100), dict(waterproof_last_year=1), dict(site_share=0.0, land_price=0.0),
             dict(new_unit_area=1e-6), dict(premium_pct=-99.0), dict(asset_gain_py=1e9), dict(remodel_life_ext=-100), dict(rent_month=0.0)]
    for st in ("벽식", "라멘", "무량판"):
        for g in (None, "A", "B", "C", "D", "E"):
            for y in (1, 10, 60):
                cases.append(dict(structure=st, safety_grade=g, years=y))
    for c in cases:
        R = apt.run_all(base_with(**c))
        assert _finite(R), c


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")


