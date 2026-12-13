"""저탄소 자재·CBAM 비교기(core/materials.py) 검증: 수량×원단위 합, 감축비용, 운반 90분 경고, CBAM 노출, 빠른 채우기.
실행: .venv\\Scripts\\python.exe tests\\test_materials.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import materials as mt  # noqa: E402


def inp():
    p = mt.default_inputs()
    p["concrete_km"] = 0.0
    p["steel_km"] = 0.0
    return p


def test_quantity_times_factor():
    p = inp()
    p["boq"].update(rmc24=100.0, rebar=10.0)
    s = mt.scenario(p, {"rmc24": "base", "rebar": "bfbof"})
    # 100㎥×246 + 10t×2320 = 24,600 + 23,200 kg = 47.8 t  (v4.4: EPD 평균·worldsteel 값으로 변경)
    assert abs(s["a13_t"] - 47.8) < 1e-9 and s["a4_t"] == 0.0
    assert abs(s["cost"] - (100 * 91400 + 10 * 914000)) < 1e-6
    assert abs(s["carbon_price_cost"] - 47.8 * p["kets"] * p["pass_through"]) < 1e-6


def test_transport_a4():
    p = inp()
    p["boq"].update(rmc24=100.0)
    p["concrete_km"] = 20.0
    s = mt.scenario(p, {"rmc24": "base"})
    assert abs(s["a4_t"] - 100 * 20 * p["concrete_factor"] / 1000) < 1e-12


def test_abatement_cost_hand_example():
    # 비용 +200만원, 감축 4t → 50만원/tCO2e. 감축 없음 → None
    assert abs(mt.abatement_cost(2_000_000, 4.0) - 500_000) < 1e-6
    assert mt.abatement_cost(1000, 0.0) is None and mt.abatement_cost(1000, -1.0) is None
    p = inp()
    p["boq"].update(rmc24=100.0)
    R = mt.evaluate(p)
    r = next(x for x in R["rows"] if x["대안"] == "고로슬래그 30% 대체")
    # 100㎥: 탄소 24.6t→18.6t 감축 6t, 비용 +2000×100 = 200,000 → 33,333원/t
    assert abs(r["탄소감축(tCO2e)"] - 6.0) < 1e-9
    assert abs(r["탄소 1t 감축비용(원/tCO2e)"] - 200000 / 6.0) < 1e-6
    costs = [x["탄소 1t 감축비용(원/tCO2e)"] for x in R["ranking"]]
    assert costs == sorted(costs) and len(costs) == 3


def test_transport_90min_warning():
    assert mt.transport_minutes(60, 40) == 90.0
    assert mt.transport_warning(60, 40, 90) is None          # 정확히 90분은 경고 없음
    assert mt.transport_warning(61, 40, 90) is not None      # 초과 시 경고
    assert mt.transport_warning(30, 40, 90) is None


def test_cbam_exposure_formula():
    # 내재 100t, 벤치마크 1.0×50t×무상 0.5=25t → 과세 75t × 10만원 × 수입 100% = 750만원
    assert abs(mt.cbam_exposure(100.0, 1.0, 50.0, 0.5, 100_000) - 7_500_000) < 1e-6
    # 기납부 3만원 차감, 수입비중 40%: 75 × 70,000 × 0.4
    assert abs(mt.cbam_exposure(100.0, 1.0, 50.0, 0.5, 100_000, 30_000, 0.4) - 75 * 70_000 * 0.4) < 1e-6
    # 무상할당이 내재배출보다 크면 0
    assert mt.cbam_exposure(10.0, 1.0, 50.0, 1.0, 100_000) == 0.0


def test_cbam_only_steel_cement():
    p = inp()
    p["boq"].update(rmc24=100.0, rebar=10.0)
    p["export_share"] = 1.0
    s = mt.scenario(p, {"rmc24": "base", "rebar": "bfbof"})
    cb = {l["item_id"]: l["CBAM노출(원)"] for l in s["lines"]}
    assert cb["rmc24"] == 0.0 and cb["rebar"] > 0
    eaf = mt.scenario(p, {"rmc24": "base", "rebar": "eaf"})
    assert eaf["cbam"] < s["cbam"]


def test_quickfill():
    q = mt.quickfill(10000, "apartment_rc")
    assert abs(q["rmc24"] - 8500) < 1e-9 and abs(q["rebar"] - 1000) < 1e-9
    o = mt.quickfill(10000, "office_steel")
    assert abs(o["section"] - 1200) < 1e-9 and abs(o["rmc24"] - 6000) < 1e-9


def test_default_package_and_edit():
    p = mt.default_inputs()
    assert p["selection"]["rebar"] == "eaf"                 # 수소환원(future)은 기본 패키지에서 제외
    rows = mt.alt_rows(p["items"])
    rows[0]["kg_per_unit"] = 123.0
    new = mt.apply_alt_rows(p["items"], rows)
    assert new[0]["alternatives"][0]["kg_per_unit"] == 123.0 and p["items"][0]["alternatives"][0]["kg_per_unit"] == 246


DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "materials")


def test_cbam_year_schedule():
    d = mt.defaults()
    assert mt.free_share_for_year(2026, d) == 0.975 and mt.free_share_for_year(2030, d) == 0.515
    assert mt.free_share_for_year(2034, d) == 0.0 and mt.free_share_for_year(2040, d) == 0.0 and mt.free_share_for_year(2020, d) == 0.975
    sh = [mt.free_share_for_year(y, d) for y in range(2026, 2035)]
    assert sh == sorted(sh, reverse=True)
    # 무상할당이 줄수록 CBAM 비용 증가, 2034년엔 내재배출 전부 과세
    c26 = mt.cbam_exposure(100.0, 1.0, 50.0, mt.free_share_for_year(2026, d), 100_000)
    c34 = mt.cbam_exposure(100.0, 1.0, 50.0, 0.0, 100_000)
    assert c26 < c34 and abs(c34 - 100 * 100_000) < 1e-6


def test_kets_passthrough_domestic_and_cbam_separate():
    assert abs(mt.kets_passthrough(100.0, 20000, 0.5) - 1_000_000) < 1e-6
    p = inp()
    p["boq"].update(rebar=10.0)
    p["export_share"] = 0.0
    s = mt.scenario(p, {"rebar": "bfbof"})
    assert s["cbam"] == 0.0                                # 수출 없으면 CBAM 0 (국내 건설은 CBAM 비대상)
    R = mt.evaluate(p)
    assert all(abs(r["비용+K-ETS 전가(원)"] - (r["총 자재비(원)"] + r["K-ETS 전가 추정(원)"])) < 1e-6 for r in R["rows"])  # CBAM은 합계 제외


def test_transport_onsite_and_ks():
    assert mt.transport_warning(60, 40, 90, onsite_min=0) is None
    w = mt.transport_warning(60, 40, 90, onsite_min=10)
    assert w is not None and "KS F 4009" in w
    assert mt.transport_warning(60, 40, 120, onsite_min=10) is None  # 외기 25℃ 미만 120분 기준


def test_parse_generic_boq():
    df = mt.read_boq_file(os.path.join(DATA, "generic_boq.csv"))
    r = mt.parse_boq(df)
    assert r["format"] == "generic"
    q = r["qty"]
    assert abs(q["rmc24"] - 1200) < 1e-9 and abs(q["rmc30"] - 300) < 1e-9
    assert abs(q["rebar"] - 97.5) < 1e-9                    # 85.5 t + 12,000 kg
    assert abs(q["section"] - 40) < 1e-9 and abs(q["cement"] - 15) < 1e-9 and abs(q["formwork"] - 3000) < 1e-9
    un = {x["원본명"] for x in r["unmapped"]}
    assert "단열재" in un and "콘크리트 타설(펌프카)" in un   # 단위 '식'은 변환 불가 → 미매핑


def test_parse_revit_takeoff():
    df = mt.read_boq_file(os.path.join(DATA, "revit_takeoff.csv"))
    r = mt.parse_boq(df)
    assert r["format"] == "revit"
    q = r["qty"]
    assert abs(q["rmc24"] - 150.5) < 1e-9 and abs(q["rmc30"] - 40) < 1e-9   # C35 → 30MPa급
    assert abs(q["rebar"] - 2.0 * 7.85) < 1e-9 and abs(q["section"] - 7.85) < 1e-9
    un = {x["원본명"] for x in r["unmapped"]}
    assert un == {"Wood - Dimensional Lumber", "Glass"}
    # 사용자 지정: 목재 5㎥ → 거푸집(㎡)은 단위 불일치라 제외, 유리 → 형강(㎥→t 환산) 적용
    a = mt.assign_unmapped(r["unmapped"], {x["row"]: ("section" if x["원본명"] == "Glass" else "formwork") for x in r["unmapped"]})
    assert abs(a["section"] - 0.5 * 7.85) < 1e-9 and "formwork" not in a


def test_concrete_strength_parse():
    assert mt.concrete_item_from_text("레미콘 25-24-150") == ("rmc24", True)
    assert mt.concrete_item_from_text("25-40-150")[0] == "rmc40"
    assert mt.concrete_item_from_text("Concrete C30")[0] == "rmc30"
    assert mt.concrete_item_from_text("콘크리트") == ("rmc24", False)


def test_sensitivity_and_mc():
    p = inp()
    p["boq"].update(rmc24=1000.0, rebar=100.0)
    S = mt.sensitivity(p)
    names = [r["변수"] for r in S["rows"]]
    assert len(names) == 4
    ef = S["rows"][0]
    assert ef["내재탄소 낮음"] < S["base"]["총 내재탄소(tCO2e)"] < ef["내재탄소 높음"] or ef["내재탄소 낮음"] <= ef["내재탄소 높음"]
    kets = next(r for r in S["rows"] if r["변수"].startswith("K-ETS"))
    assert kets["K-ETS 전가 낮음(원)"] < kets["K-ETS 전가 높음(원)"]
    M = mt.monte_carlo_ranking(p)
    assert M["n"] == mt.defaults()["uncertainty"]["n_mc"] and M["rows"]
    for r in M["rows"]:
        if r["P50"] is not None:
            assert r["P10"] <= r["P50"] <= r["P90"] and r["순위 최소"] <= r["순위 최대"]
    assert M["pkg_mac"][0] <= M["pkg_mac"][1] <= M["pkg_mac"][2]

# ---------------------------------------------------------------- v4.5 검토 추가 테스트
def _df(rows, cols):
    import pandas as pd
    return pd.DataFrame(rows, columns=cols)


def test_cbam_year_interpolation_and_gaps():
    d = mt.defaults()
    assert abs(mt.free_share_for_year(2026.5, d) - (0.975 + 0.95) / 2) < 1e-12      # 소수 연도는 선형 보간
    assert mt.free_share_for_year(None, d) == mt.free_share_for_year(d["cbam"]["year"], d)
    assert mt.free_share_for_year("2030", d) == 0.515
    d["cbam"]["free_share_by_year"].pop("2031")                                      # 표에 빠진 연도(2031)는 이웃 연도 보간
    assert abs(mt.free_share_for_year(2031, d) - (0.515 + 0.265) / 2) < 1e-12


def test_num_formats():
    n = mt._num
    assert n("1,234.5") == 1234.5 and n("12.5 m³") == 12.5 and n(".5") == 0.5 and n("1.2E+3") == 1200.0
    assert n("(1,200)") == -1200.0 and n("１,２００") == 1200.0                       # 회계식 음수·전각 숫자
    assert n(None) is None and n("") is None and n("-") is None and n(float("nan")) is None
    assert n(float("inf")) is None and n(True) is None and n("약 85.5 t") == 85.5
    assert n(7) == 7.0


def test_unit_normalization():
    u = mt._norm_unit
    assert u("M3") == "㎥" and u("m³") == "㎥" and u("㎥") == "㎥" and u("㎥(루베)") == "㎥" and u("루베") == "㎥"
    assert u("TON") == "t" and u("T") == "t" and u("톤") == "t" and u("㎏") == "kg" and u("KG") == "kg" and u("Ｋｇ") == "kg"
    assert u("㎡") == "㎡" and u("M2") == "㎡" and u("식") == "식" and u(None) == "" and u(float("nan")) == ""


def test_generic_headers_with_spaces_and_priority():
    # '품 명/규 격/단 위/수 량' 처럼 글자 사이 공백, 맨 왼쪽 '공종'이 있어도 '품명' 열을 이름으로 사용
    df = _df([["철근콘크리트공사", "이형철근", "SD400 HD13", "t", "1,250.5", 1000, 5],
              ["", "", "", "", "", "", ""],
              ["", "레미콘", "25-24-150", "M3", "300", 91400, 1]],
             ["공종", "품 명", "규 격", "단 위", "수 량", "단가", "금액"])
    r = mt.parse_boq(df)
    assert r["format"] == "generic"
    assert abs(r["qty"]["rebar"] - 1250.5) < 1e-9 and abs(r["qty"]["rmc24"] - 300) < 1e-9


def test_reinforced_concrete_is_concrete_not_rebar():
    assert mt.map_keyword("철근콘크리트 25-24-150") == "rmc" and mt.map_keyword("무근 콘크리트") == "rmc"
    assert mt.map_keyword("이형철근 SD400") == "rebar" and mt.map_keyword("Reinforced Concrete C30") == "rmc"
    df = _df([["철근콘크리트", "25-30-150", "㎥", 120]], ["품명", "규격", "단위", "수량"])
    r = mt.parse_boq(df)
    assert abs(r["qty"]["rmc30"] - 120) < 1e-9 and not r["unmapped"]


def test_concrete_strength_glued_to_korean():
    assert mt.concrete_item_from_text("레미콘25-40-150") == ("rmc40", True)           # 한글 바로 뒤 숫자(\b 로는 못 읽음)
    assert mt.concrete_item_from_text("콘크리트 30MPA")[0] == "rmc30"
    assert mt.concrete_item_from_text("fck=240kgf") == ("rmc24", False)               # kgf 단위는 강도 미상


def test_qty_cell_carries_unit_and_subtotal_and_blank_rows():
    df = _df([["이형철근", "", "", "85.5 t"], ["철근 소계", "", "t", 999], [None, None, None, None],
              ["", "", "", 12], ["시멘트", "", "kg", "15,000"]],
             ["품명", "규격", "단위", "수량"])
    r = mt.parse_boq(df)
    assert abs(r["qty"]["rebar"] - 85.5) < 1e-9 and abs(r["qty"]["cement"] - 15.0) < 1e-9
    assert [s["원본명"] for s in r["skipped"]] == ["철근 소계"]                          # 소계 행은 이중 계상 방지로 제외
    assert [u["원본명"] for u in r["unmapped"]] == ["(품명 없음)"] and r["unmapped"][0]["수량"] == 12   # 이름 없는 수량 행은 숨기지 않음
    assert mt.parse_boq(_df([], ["품명", "규격", "단위", "수량"]))["qty"] == {}
    assert mt.parse_boq(_df([], ["a", "b"]))["format"] == "unknown"


def test_excel_with_title_rows_and_text_numbers():
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "표지"
    ws.append(["OO 신축공사"])
    ws2 = wb.create_sheet("내역서")
    ws2.append(["OO 신축공사 물량내역서"])
    ws2.append([])
    ws2.append(["품 명", "규 격", "단 위", "수 량"])
    ws2.append(["이형철근", "SD400", "t", "1,200.5"])        # 텍스트 서식 숫자
    ws2.append([None, None, None, None])
    ws2.append(["레미콘", "25-27-150", "㎥", 3500])
    buf = io.BytesIO()
    wb.save(buf)
    r = mt.parse_boq(mt.read_boq_file(buf.getvalue(), "boq.xlsx"))
    assert r["format"] == "generic" and abs(r["qty"]["rebar"] - 1200.5) < 1e-9 and abs(r["qty"]["rmc24"] - 3500) < 1e-9


def test_read_boq_file_empty_and_bytes():
    for raw in (b"", b"   \n"):
        try:
            mt.read_boq_file(raw, "x.csv")
        except ValueError as e:
            assert "빈 파일" in str(e)
        else:
            raise AssertionError("빈 파일은 ValueError")
    df = mt.read_boq_file("품명,규격,단위,수량\n레미콘,25-24-150,㎥,10\n".encode("cp949"), "x.csv")
    assert mt.parse_boq(df)["qty"] == {"rmc24": 10.0}


def test_revit_units_ft3_and_steel_to_t():
    df = _df([["Concrete C30", "100 CF", "0 SF"], ["Steel, Structural", "10 m³", "0 m²"], ["Formwork Slab", "0", "1,000 SF"]],
             ["Material: Name", "Material: Volume", "Material: Area"])
    r = mt.parse_boq(df)
    assert abs(r["qty"]["rmc30"] - 100 * 0.028316846592) < 1e-9
    assert abs(r["qty"]["section"] - 10 * 7.85) < 1e-9                                # 강재 체적 × 7.85 t/㎥
    assert abs(r["qty"]["formwork"] - 1000 * 0.09290304) < 1e-9
    df = _df([["Rebar", 2.0]], ["Material: Name", "Material: Volume (ft³)"])
    assert abs(mt.parse_boq(df)["qty"]["rebar"] - 2.0 * 0.028316846592 * 7.85) < 1e-9  # 열 이름의 단위


def test_apply_alt_rows_ignores_blank_nan_negative():
    p = mt.default_inputs()
    rows = mt.alt_rows(p["items"])
    rows[0]["kg_per_unit"] = float("nan")
    rows[0]["unit_cost"] = -5
    rows[0]["name"] = ""
    rows[1]["kg_per_unit"] = "1,234"
    new = mt.apply_alt_rows(p["items"], rows)
    a0, a1 = new[0]["alternatives"][0], new[0]["alternatives"][1]
    assert a0["kg_per_unit"] == 246 and a0["unit_cost"] == 91400 and a0["name"].startswith("일반 레미콘")
    assert a1["kg_per_unit"] == 1234.0


def test_default_package_all_future_and_quickfill_negative():
    items = [{"id": "x", "name": "x", "unit": "t", "alternatives": [{"id": "a", "kg_per_unit": 2, "future": True},
                                                                      {"id": "b", "kg_per_unit": 1, "future": True}]}]
    assert mt.default_package(items) == {"x": "b"}
    assert all(v == 0 for v in mt.quickfill(-100, "apartment_rc").values())


def test_kets_range_contains_input_and_sensitivity():
    p = inp()
    p["boq"].update(rmc24=1000.0, rebar=100.0)
    p["kets"] = 60000.0                                   # kets_high(35,000) 밖의 입력값
    S = mt.sensitivity(p)
    k = next(r for r in S["rows"] if r["변수"].startswith("K-ETS"))
    assert k["K-ETS 전가 낮음(원)"] < S["base"]["K-ETS 전가 추정(원)"] <= k["K-ETS 전가 높음(원)"] + 1e-6
    assert abs(k["K-ETS 전가 높음(원)"] - S["base"]["K-ETS 전가 추정(원)"]) < 1e-6


def test_ket_and_cbam_totals_independent():
    # CBAM 입력(연도 무상할당·수출비중·EU가)을 바꿔도 프로젝트 합계(자재비·탄소·K-ETS 전가·비용+K-ETS)는 변하지 않는다
    p = inp()
    p["boq"].update(rmc24=500.0, rebar=50.0, section=20.0, cement=10.0)
    a = mt.evaluate(p)
    p2 = dict(p, free_share=0.0, export_share=1.0, eu_eur=500.0, origin_paid=0.0)
    p3 = dict(p, export_share=0.0)
    b, c = mt.evaluate(p2), mt.evaluate(p3)
    keys = ["총 내재탄소(tCO2e)", "총 자재비(원)", "K-ETS 전가 추정(원)", "비용+K-ETS 전가(원)"]
    for ra, rb, rc in zip(a["rows"], b["rows"], c["rows"]):
        assert all(ra[k] == rb[k] == rc[k] for k in keys)
    assert b["base"]["cbam"] > a["base"]["cbam"] > c["base"]["cbam"] == 0.0


def test_monte_carlo_deterministic_and_n300():
    p = inp()
    p["boq"].update(rmc24=1000.0, rebar=100.0)
    d = mt.defaults()
    assert d["uncertainty"]["n_mc"] == 300
    m1, m2 = mt.monte_carlo_ranking(p), mt.monte_carlo_ranking(p)
    assert m1 == m2 and m1["n"] == 300
    q = mt.default_inputs()                               # 물량 0 → 빈 결과(오류 없음)
    m0 = mt.monte_carlo_ranking(q)
    assert m0["rows"] == [] and m0["pkg_mac"] is None
    # 원본 입력을 변형하지 않는다(얕은 사본 최적화 회귀 방지)
    before = [a["kg_per_unit"] for it in p["items"] for a in it["alternatives"]]
    mt.monte_carlo_ranking(p)
    mt.sensitivity(p)
    assert before == [a["kg_per_unit"] for it in p["items"] for a in it["alternatives"]]


def test_decimal_comma_and_title_lines_csv():
    assert mt._num("85,5") == 85.5 and mt._num("0,75") == 0.75 and mt._num("1,234") == 1234.0 and mt._num("1,234,567") == 1234567.0
    df = mt.read_boq_file("품명;규격;단위;수량\n이형철근;SD400;t;85,5\n레미콘;25-24-150;m3;100\n".encode("utf-8"), "x.csv")
    assert mt.parse_boq(df)["qty"] == {"rebar": 85.5, "rmc24": 100.0}                # 85,5 가 855 로 읽히면 10배 오류
    txt = "OO 공사 내역서\n\n작성일,2026-12-14\n품명,규격,단위,수량\n이형철근,SD400,t,85.5\n"
    assert mt.parse_boq(mt.read_boq_file(txt.encode("cp949"), "x.csv"))["qty"] == {"rebar": 85.5}   # 제목 줄이 앞에 있는 CSV


def test_nan_and_bad_quantities_do_not_poison_totals():
    p = inp()
    p["boq"].update(rmc24=float("nan"), rebar=10.0, section=float("inf"), cement=-5.0, formwork="1,200")
    R = mt.evaluate(p)
    assert abs(R["base"]["a13_t"] - (10 * 2320 + 1200 * 8) / 1000) < 1e-9      # NaN·inf·음수 수량은 0, 문자열 '1,200'은 1200
    assert all(v == v for r in R["rows"] for v in r.values() if isinstance(v, float))
    assert mt.monte_carlo_ranking(p)["pkg_mac"] is not None


def test_korean_revit_and_mixed_dtypes():
    import numpy as np
    csv = '"재료: 이름","재료: 체적","재료: 면적"\n"콘크리트 C27","1,200.50 m³","10 m²"\n"철근","3 m³","0"\n"유리","2 m³","5 m²"\n,,\n'
    r = mt.parse_boq(mt.read_boq_file(csv.encode("utf-8"), "r.csv"))
    assert r["format"] == "revit" and abs(r["qty"]["rmc24"] - 1200.5) < 1e-9 and abs(r["qty"]["rebar"] - 3 * 7.85) < 1e-9
    assert [u["원본명"] for u in r["unmapped"]] == ["유리"]
    df = _df([["철근", "SD400", "TON", np.int64(5)], ["레미콘", "24MPa", "㎥", np.float64(10.5)], ["시멘트", None, "KG", "2,000"],
              [None, None, None, np.nan]], ["품명", "규격", "단위", "수량"])
    assert mt.parse_boq(df)["qty"] == {"rebar": 5.0, "rmc24": 10.5, "cement": 2.0}


def test_zero_and_tiny_quantities():
    p = inp()
    R = mt.evaluate(p)                                    # 물량 0
    assert R["base"]["total_t"] == 0.0 and R["ranking"] == [] and R["package"]["감축률(%)"] == 0.0 and R["warning"] is None
    p["boq"].update(rmc24=1e-9)
    R = mt.evaluate(p)
    assert R["base"]["total_t"] > 0 and all(r["감축률(%)"] == r["감축률(%)"] for r in R["rows"])


if __name__ == "__main__":
    n = 0
    for k, v in sorted(globals().items()):
        if k.startswith("test_") and callable(v):
            v()
            n += 1
            print("OK", k)
    print(f"OK {n} tests")
