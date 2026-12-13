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
    got = sum(apt.repair_outflows(items, 1.35, 0, 40, 0.0)) / (12 * 40)
    assert abs(got - apt.required_rate_median()) < 1e-6
    assert abs(apt.required_rate_reference() - 349.5 * apt.defaults()["repair_cost_multiplier"]) < 1e-9
    assert apt.calibration_factor(dict(repair_calib=2.0)) == 2.0
    assert apt.calibration_factor(None, 81.7) < apt.calibration_factor() < apt.calibration_factor(None, 628.8)


def test_v45_area_basis_remodel_uses_gfa_ratio():
    # 연면적을 직접 넣으면 증축 세대 연면적도 같은 세대당 연면적(연면적/세대수)을 쓴다(기존: 전용×1.35 고정)
    p = base()
    p.update(households=1000, unit_area=59.0, gfa=100000.0, extra_units=100)
    rm = apt.remodel_cost(p)
    assert rm["add_units"] == 100 and abs(rm["add_area"] - 100 * 100000.0 / 1000) < 1e-6
    q = dict(p, gfa=None)
    assert abs(apt.remodel_cost(q)["add_area"] - 100 * 59.0 * 1.35) < 1e-6      # 기본(연면적 자동)은 종전과 동일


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
    assert apt.uncertainty(dict(p, discount=0.0))["rows"][0]["low_label"] == "0.1%"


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

if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for k, v in fns:
        v()
        print("OK ", k)
    print(f"OK: {len(fns)} tests passed")


