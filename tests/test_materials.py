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
    assert abs(q["rmc24"] - 7500) < 1e-9 and abs(q["rebar"] - 999.2) < 1e-9      # Roh 2018 벽식 평균 0.75㎥/㎡, 99.92 kg/㎡
    o = mt.quickfill(10000, "office_steel")
    assert abs(o["section"] - 1200) < 1e-9 and abs(o["rmc24"] - 6000) < 1e-9


def test_default_package_and_edit():
    p = mt.default_inputs()
    assert p["selection"]["rebar"] == "eaf_kr"              # 수소환원(future)은 기본 패키지에서 제외, 한국 전기로 EPD 값이 최저(v4.7 기준안)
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
    assert abs(R["base"]["a13_t"] - (10 * 601 + 1200 * 8) / 1000) < 1e-9      # NaN·inf·음수 수량은 0, 문자열 '1,200'은 1200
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


# ---------------------------------------------------------------- v4.6 심층 검토 추가 테스트
def test_r1_unit_in_qty_header_punct_headers_and_string_index():
    r = mt.parse_boq(_df([["이형철근", "SD400", 85.5]], ["품명", "규격", "수량(t)"]))
    assert r["qty"] == {"rebar": 85.5} and not r["unmapped"]                       # 단위 열이 없고 '수량(t)'에만 단위
    r = mt.parse_boq(_df([["레미콘", "25-24-150", 100]], ["품명", "규격", "수량[m3]"]))
    assert r["qty"] == {"rmc24": 100.0}
    r = mt.parse_boq(_df([["이형철근", "SD400", "t", 85.5]], ["Item.", "Spec.", "Unit.", "Qty."]))   # 머리글 끝의 마침표
    assert r["format"] == "generic" and r["qty"] == {"rebar": 85.5}
    r = mt.parse_boq(_df([["Rebar", "SD400", "t", 85.5]], ["Material", "Spec", "Unit", "Qty"]))
    assert r["qty"] == {"rebar": 85.5}
    import pandas as pd
    df = pd.DataFrame([["이형철근", "SD400", "t", 5.0]], columns=["품명", "규격", "단위", "수량"], index=["a"])
    r = mt.parse_boq(df)                                                           # 문자열 인덱스에서도 오류 없음
    assert r["qty"] == {"rebar": 5.0} and isinstance(r["mapped"][0]["row"], int)


def test_r2_hand_calc_headline_numbers():
    # 10,000㎡ RC 공동주택(벽식): 레미콘 7,500㎥ + 철근 999.2t (v4.7 기준안 = 레미콘 EPD 평균·한국 전기로 철근 EPD 601 kgCO2e/t)
    p = mt.default_inputs()
    p["boq"] = mt.quickfill(10000, "apartment_rc")
    s = mt.scenario(p, {it["id"]: it["alternatives"][0]["id"] for it in p["items"]})
    C, R = 7500.0, 999.2
    a13 = C * 246 / 1000 + R * 601 / 1000                       # 1,845 + 600.52 = 2,445.52 tCO2e
    a4 = (C * 30 * 0.85 + R * 100 * 0.363) / 1000               # 191.25 + 36.27 = 227.52 tCO2e
    assert abs(a13 - 2445.5192) < 1e-6 and abs(s["a13_t"] - a13) < 1e-6
    assert abs(s["a4_t"] - a4) < 1e-6 and abs(s["total_t"] - (a13 + a4)) < 1e-6 and abs(s["total_t"] - 2673.04016) < 1e-4
    assert abs(s["cost"] - (C * 91400 + R * 914000)) < 1e-2
    assert abs(s["carbon_price_cost"] - a13 * 26450) < 1e-2
    # 전기로 철근 600.5 t < 무상할당(1.364 × 999.2 × 0.975 = 1,328.8 t)이라 CBAM 0
    assert s["cbam"] == 0.0
    # CBAM(EU 수출): BF-BOF 철근 999.2t(2,318 t), 벤치마크 1.364 × 999.2 × 무상 0.975 무상 → 과세분 × (EU가 × 환율)
    sb = mt.scenario(p, dict({it["id"]: it["alternatives"][0]["id"] for it in p["items"]}, rebar="bfbof"))
    assert abs(sb["cbam"] - (R * 2320 / 1000 - 1.364 * R * 0.975) * p["eu_eur"] * p["fx"]) < 1e-2
    # 슬래그30%+국제평균 전기로 교체 시: 레미콘 (246-186)×7,500/1000 = 450 t 감축, 철근 (601-700)×999.2/1000 = -98.92 t(증가)
    sel = {"rmc24": "slag30", "rebar": "eaf"}
    s2 = mt.scenario(p, dict({it["id"]: it["alternatives"][0]["id"] for it in p["items"]}, **sel))
    assert abs((s["a13_t"] - s2["a13_t"]) - (450.0 - 99.0 * R / 1000)) < 1e-6
    assert abs((s2["cost"] - s["cost"]) - (C * 2000 + R * 50000)) < 1e-2
    assert abs(mt.abatement_cost(s2["cost"] - s["cost"], s["total_t"] - s2["total_t"]) - (C * 2000 + R * 50000) / (450.0 - 99.0 * R / 1000)) < 1e-6


def test_r2_pyeong_and_unit_spellings():
    assert abs(mt.PYEONG_M2 - 3.30578512) < 1e-7
    r = mt.parse_boq(_df([["유로폼 거푸집", "", "평", 1000], ["거푸집", "", "sqm", 10]], ["품명", "규격", "단위", "수량"]))
    assert abs(r["qty"]["formwork"] - (1000 * 400 / 121 + 10)) < 1e-9
    for s in ("Ton", "TONS", "MT", "톤", "t."):
        assert mt._norm_unit(s) == "t", s
    for s in ("CUM", "m^3", "㎥", "M³", "입방미터", "루베"):
        assert mt._norm_unit(s) == "㎥", s


# ---- BOQ 파서 퍼즈(시드 고정): 머리글 순서·한/영 머리글·단위 표기·천 단위 쉼표·빈 행·소계 행·CSV 인코딩·XLSX
import csv  # noqa: E402
import io  # noqa: E402
import random  # noqa: E402

_FZ_NAMES = {
    "rmc24": [("레미콘", "25-24-150"), ("철근콘크리트", "25-24-150"), ("Ready-mix concrete", "C24"), ("콘크리트", "24MPa"), ("레미콘", "25-18-150")],
    "rmc30": [("레미콘", "25-30-150"), ("Concrete", "C30"), ("콘크리트", "30MPa"), ("레미콘", "25-35-150")],
    "rmc40": [("레미콘", "25-40-150"), ("Concrete", "C40"), ("콘크리트", "40MPa")],
    "rebar": [("이형철근", "SD400 HD13"), ("Rebar", "SD500"), ("철근", "HD16"), ("Reinforcing bar", "")],
    "section": [("H형강", "SS275 H-400x200"), ("Structural Steel", "H-beam"), ("철골", "SS400")],
    "cement": [("포틀랜드시멘트", "1종"), ("Cement", "OPC")],
    "formwork": [("유로폼 거푸집", ""), ("Formwork", "slab"), ("합판 거푸집", "")],
}
_FZ_UNITS = {
    "㎥": [("㎥", 1), ("m3", 1), ("M3", 1), ("m³", 1), ("루베", 1), ("CUM", 1), ("입방미터", 1), ("㎥(루베)", 1), ("M^3", 1), ("m 3", 1), ("M3.", 1), ("㎥ ", 1), ("m³ (루베)", 1)],
    "t": [("t", 1), ("ton", 1), ("TON", 1), ("톤", 1), ("Ton", 1), ("kg", 1e-3), ("㎏", 1e-3), ("KG", 1e-3), ("MT", 1), ("tons", 1), ("T", 1), ("t.", 1), ("Kgs", 1e-3), ("KG.", 1e-3), ("톤(ton)", 1)],
    "㎡": [("㎡", 1), ("m2", 1), ("M2", 1), ("m²", 1), ("제곱미터", 1), ("sqm", 1), ("평", 400 / 121), ("SQM", 1), ("m 2", 1), ("M2.", 1), ("㎡ ", 1)],
}
_FZ_UNMAPPED = [("단열재", "압출법 50T", "㎡"), ("Glass", "", "㎡"), ("타일", "", "㎡"), ("펌프카", "", "식")]
_FZ_HEADERS = [
    ("품명", "규격", "단위", "수량"), ("품 명", "규 격", "단 위", "수 량"), ("자재명", "사양", "단위", "물량"),
    ("항목", "규격", "단위", "수량"), ("내역", "규격", "UNIT", "QTY"), ("Description", "Spec", "Unit", "Quantity"),
    ("Item", "Specification", "UOM", "Qty"), ("Item Description", "Spec.", "Unit", "Qty."), ("품명", "규격", "Unit", "Quantity"),
    ("품목", "규격", "단위", "합계수량"), ("공종", "규격", "단위", "수량"),
]
_FZ_EXTRA = [("No", "NO"), ("단가", "Unit Price"), ("금액", "Amount"), ("비고", "Remarks")]
_FZ_SUBTOT = ["[소 계]", "TOTAL:", "총  계", "Subtotal", "소계(철근)", "합계 :", "total", "계", "Sub total (rebar)", "SUB-TOTAL", "소계", "총계", "합계", "Sub Total", "TOTAL", "Grand Total", "철근 소계", "누계", "합 계", "Sub-total"]


def _fuzz_fmt_qty(rng, v, thousands_ok=True):
    mode = rng.choice(["num", "num", "str", "comma", "comma"] if thousands_ok else ["num", "str"])
    if mode == "num":
        return v
    s = f"{v:.2f}".rstrip("0").rstrip(".") if v != int(v) else str(int(v))
    if mode == "str":
        return s
    ip, _, fp = s.partition(".")
    ip = f"{int(ip):,}"
    return ip + ("." + fp if fp else "")


def _fuzz_gen(rng):
    nrows = rng.randint(1, 14)
    hdr = list(rng.choice(_FZ_HEADERS))
    # 공종 열(맨 왼쪽)처럼 이름 앞에 다른 열 / 열 순서 섞기
    order = [0, 1, 2, 3]
    rng.shuffle(order)
    extras = rng.sample(range(len(_FZ_EXTRA)), rng.randint(0, 3))
    lang = rng.choice([0, 1])
    cols = [("name", hdr[0]), ("spec", hdr[1]), ("unit", hdr[2]), ("qty", hdr[3])]
    cols = [cols[i] for i in order]
    for e in extras:
        cols.insert(rng.randint(0, len(cols)), (f"x{e}", _FZ_EXTRA[e][lang]))
    drop_spec = rng.random() < 0.1
    if drop_spec:
        cols = [c for c in cols if c[0] != "spec"]
    rows, truth = [], {}
    unmapped_names = []
    blank_ct = 0
    for _ in range(nrows):
        kind = rng.random()
        if kind < 0.1:
            rows.append({}); blank_ct += 1
            continue
        if kind < 0.2:
            rows.append({"name": rng.choice(_FZ_SUBTOT), "qty": _fuzz_fmt_qty(rng, round(rng.uniform(1, 5000), 2)), "unit": rng.choice(["t", "", "㎥"])})
            continue
        if kind < 0.3:
            nm, sp, u = rng.choice(_FZ_UNMAPPED)
            rows.append({"name": nm, "spec": sp, "unit": u, "qty": _fuzz_fmt_qty(rng, rng.randint(1, 900))})
            unmapped_names.append(nm)
            continue
        item = rng.choice(list(_FZ_NAMES))
        nm, sp = rng.choice(_FZ_NAMES[item])
        unit_t = "㎥" if item.startswith("rmc") else "㎡" if item == "formwork" else "t"
        us, f = rng.choice(_FZ_UNITS[unit_t])
        if item == "formwork" and us == "평":
            pass
        v = round(rng.uniform(0.5, 12000), 2) if f == 1 else round(rng.uniform(100, 90000), 0)
        exp = v * f
        embed = rng.random() < 0.1
        q = _fuzz_fmt_qty(rng, v)
        row = {"name": nm, "spec": sp, "qty": q, "unit": us}
        if embed:
            row["qty"] = f"{_fuzz_fmt_qty(rng, v, True) if not isinstance(q, (int, float)) else q} {us}"
            row["unit"] = ""
        rows.append(row)
        if drop_spec and item.startswith("rmc"):
            item = "rmc24"
        truth[item] = truth.get(item, 0.0) + exp
    return {"cols": cols, "rows": rows, "truth": truth, "unmapped": unmapped_names}


def _fuzz_table(g, rng):
    """list of list cells incl. title lines + header"""
    out = []
    for _ in range(rng.choice([0, 0, 1, 2, 3])):
        out.append([rng.choice(["OO 신축공사 물량내역서", "작성일: 2026-12-14", "Project BOQ"])] + [""] * (len(g["cols"]) - 1))
        if rng.random() < 0.5:
            out.append([""] * len(g["cols"]))
    out.append([c[1] for c in g["cols"]])
    for r in g["rows"]:
        line = []
        for key, _ in g["cols"]:
            if key.startswith("x"):
                line.append(rng.choice(["", 1000, "1,000", "A"]))
            else:
                line.append(r.get(key, ""))
        out.append(line)
    return out


def _fuzz_to_csv(cells, enc, delim):
    sio = io.StringIO()
    w = csv.writer(sio, delimiter=delim, lineterminator="\r\n")
    for r in cells:
        w.writerow(r)
    return sio.getvalue().encode(enc)


def _fuzz_to_xlsx(cells):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in cells:
        ws.append([None if x == "" else x for x in r])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _fuzz_check(seed):
    rng = random.Random(seed)
    g = _fuzz_gen(rng)
    cells = _fuzz_table(g, rng)
    fmt = rng.choice(["utf-8", "utf-8-sig", "cp949", "xlsx"])
    delim = rng.choice([",", ";", "\t"])
    if fmt == "xlsx":
        raw, name = _fuzz_to_xlsx(cells), "b.xlsx"
    else:
        raw, name = _fuzz_to_csv(cells, fmt, delim), "b.csv"
    try:
        r = mt.parse_boq(mt.read_boq_file(raw, name))
    except Exception as e:  # noqa: BLE001
        return f"seed {seed} {fmt} {delim!r} EXC {type(e).__name__}: {e}", cells
    errs = []
    got = r["qty"]
    keys = set(got) | set(g["truth"])
    for k in keys:
        if abs(got.get(k, 0.0) - g["truth"].get(k, 0.0)) > 1e-6 * max(1.0, abs(g["truth"].get(k, 0.0))):
            errs.append(f"{k}: got {got.get(k)} want {g['truth'].get(k)}")
    um = sorted(u["원본명"] for u in r["unmapped"])
    if um != sorted(g["unmapped"]):
        errs.append(f"unmapped {um} want {sorted(g['unmapped'])}")
    if errs:
        return f"seed {seed} {fmt} {delim!r} hdr={[c[1] for c in g['cols']]} " + "; ".join(errs), cells
    return None, cells


def test_r3_boq_parser_fuzz():
    bad = []
    for seed in range(400):
        msg, _ = _fuzz_check(seed)
        if msg:
            bad.append(msg)
    assert not bad, bad[:5]


def _all_finite(o):
    import math
    if isinstance(o, float):
        return math.isfinite(o)
    if isinstance(o, dict):
        return all(_all_finite(v) for v in o.values())
    if isinstance(o, (list, tuple)):
        return all(_all_finite(v) for v in o)
    return True


def test_r3_boundary_scalars_never_nan_or_inf():
    import math
    for key in ("concrete_km", "steel_km", "speed_kmh", "onsite_min", "concrete_factor", "steel_factor", "kets", "eu_eur", "fx",
                "pass_through", "export_share", "origin_paid", "free_share", "limit_min"):
        for v in (0, 1e-6, 1e9, -1, float("nan"), float("inf"), None, "abc"):
            p = mt.default_inputs()
            p["boq"].update(rmc24=1000.0, rebar=100.0, cement=50.0, section=20.0, formwork=500.0)
            p[key] = v
            R = mt.evaluate(p)
            assert _all_finite(R), (key, v)
            S = mt.sensitivity(p)
            assert _all_finite(S), (key, v)
    p = mt.default_inputs()
    p["boq"].update(rmc24=1000.0)
    ref = mt.scenario(p, p["selection"])
    for key in ("concrete_km", "steel_km", "concrete_factor", "steel_factor", "kets"):     # 음수는 0 으로 본다
        q = dict(p, **{key: -5.0})
        z = dict(p, **{key: 0.0})
        assert mt.scenario(q, q["selection"]) == mt.scenario(z, z["selection"])
    p["boq"].update(rmc24=1e308, rebar=1e308)                                              # 오버플로 방지
    assert _all_finite(mt.evaluate(p))
    assert math.isfinite(mt.quickfill(float("inf"), "apartment_rc")["rmc24"])
    assert ref["a13_t"] > 0


def test_r3_transport_warning_bad_speed():
    assert "계산할 수 없습니다" in mt.transport_warning(30, 0, 90)
    assert "계산할 수 없습니다" in mt.transport_warning(30, float("nan"), 90)
    assert mt.transport_warning(60, 40, 90, onsite_min=float("nan")) is None            # NaN 대기시간은 0
    assert mt.transport_warning(60, 40, float("nan")) is None                          # 한계가 NaN 이면 기본 90분
    assert mt.transport_warning(61, 40, None) is not None


def test_r3_number_grouping_variants():
    n = mt._num
    assert n("1.234,5") == 1234.5 and n("1.234.567") == 1234567.0 and n("1 234") == 1234.0 and n("1 234,5") == 1234.5
    assert n("12.345") == 12.345 and n("(1.234,5)") == -1234.5 and n("12 345 678") == 12345678.0
    assert mt._unit_in_text("1.234,5 t") == "t" and mt._scaled_qty("1.234,5 CF", "x", mt._VOL_SCALE)[0] == 1234.5 * 0.028316846592


def test_r3_total_variants_and_empty_inputs():
    for nm in ("TOTAL:", "Total", "[소 계]", "합계 :", "Sub total (rebar)", "계", "SUB-TOTAL", "총  계"):
        r = mt.parse_boq(_df([[nm, "", "t", 999], ["이형철근", "", "t", 5]], ["품명", "규격", "단위", "수량"]))
        assert r["qty"] == {"rebar": 5.0} and len(r["skipped"]) == 1, nm
    import pandas as pd
    assert mt.parse_boq(_df([], ["a"]))["qty"] == {}
    assert mt.parse_boq(pd.DataFrame())["format"] == "unknown"
    assert mt.parse_boq(mt.read_boq_file("품명,규격,단위,수량\n".encode(), "a.csv"))["qty"] == {}
    for raw, nm in ((b"\x00\x01\xff\xfe\x80", "a.csv"), (b"not a zip", "a.xlsx")):
        try:
            mt.read_boq_file(raw, nm)
        except ValueError:
            pass
        else:
            raise AssertionError("깨진 파일은 ValueError")
    r = mt.parse_boq(mt.read_boq_file("품명\n레미콘\n".encode(), "a.csv"))               # 열 하나뿐인 CSV(구분자 판별 불가)도 오류 없음
    assert r["format"] == "generic" and r["qty"] == {}


def test_r3_assign_unmapped_blank_unit_nan_and_encodings():
    a = mt.assign_unmapped([{"row": 0, "수량": 12.0, "단위": ""}, {"row": 1, "수량": float("nan"), "단위": "㎥"}], {0: "rmc24", 1: "rmc24"})
    assert a == {"rmc24": 12.0}                              # 단위 없음 → 지정 품목의 단위, NaN 수량은 제외
    assert mt.sum_qty([{"item_id": "a", "수량": float("nan")}, {"item_id": "a", "수량": 2}]) == {"a": 2.0}
    for enc in ("utf-8", "utf-8-sig", "cp949", "utf-16"):
        raw = "품명,규격,단위,수량\n이형철근,SD400,t,\"1,200\"\n레미콘,25-24-150,㎥,10\n".encode(enc)
        assert mt.parse_boq(mt.read_boq_file(raw, "x.csv"))["qty"] == {"rebar": 1200.0, "rmc24": 10.0}, enc


_UI_SRC = "import sys\nsys.path.insert(0, r'%s')\nimport ui_materials\nui_materials.page_materials()\n" % os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")


def _ui_run(setup=None):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_string(_UI_SRC, default_timeout=120)
    at.run()
    if setup:
        setup(at)
        at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_r4_ui_helpers_none_and_tornado():
    import ui_materials as ui

    class Col:                                          # 입력칸을 지우면 number_input 이 None 을 돌려준다
        def number_input(self, *a, **k):
            return None
    assert ui._n(Col(), "x", "k", 12.5) == 12.5
    fig = ui._tornado([(120.0, 150.0, "a"), (-50.0, -20.0, "b"), (-5.0, 30.0, "c")], 100.0)
    assert fig.layout.barmode == "overlay"              # relative 로 쌓으면 같은 쪽 두 막대가 합쳐져 길이가 틀려 보인다
    ys = {tr.name: list(tr.x) for tr in fig.data}
    assert max(ys["높은 쪽"]) == 50.0 and min(ys["낮은 쪽"]) == -150.0


def test_r4_apptest_default_and_combinations():
    import json
    d = mt.defaults()
    at = _ui_run()
    assert [m.value for m in at.metric][0] == "2,673"                                  # 손계산 2,673.04 tCO2e (v4.7 기준안 = 한국 전기로 철근, 벽식 평균 물량)
    last = {it["id"]: it["alternatives"][-1]["id"] for it in d["items"]}
    first = {it["id"]: it["alternatives"][0]["id"] for it in d["items"]}
    big = {"mat.ckm": 150.0, "mat.spd": 5.0, "mat.onsite": 60.0, "mat.kets": 1e7, "mat.pt": 100.0, "mat.exp": 100.0,
           "mat.fx": 1.0, "mat.eu": 1000.0, "mat.paid": 1e6, "mat.cf": 5.0, "mat.sf": 5.0, "mat.skm": 2000.0}
    zero = {"mat.kets": 0.0, "mat.pt": 0.0, "mat.exp": 0.0, "mat.paid": 0.0, "mat.eu": 0.0, "mat.ckm": 0.0, "mat.skm": 0.0}

    def pick(sel):
        def f(a):
            for k, v in sel.items():
                a.session_state["mat.sel." + k] = v
        return f

    def nums(vals, **extra):
        def f(a):
            for k, v in vals.items():
                a.number_input(key=k).set_value(v)
            for k, v in extra.items():
                a.selectbox(key=k).select(v)
        return f
    _ui_run(pick(last))                                                                # 모든 품목 마지막 대안(future 포함)
    _ui_run(pick(first))                                                               # 패키지 = 기준안 → 감축 없음(1t 비용 '-')
    at = _ui_run(nums(big, **{"mat.temp": "25℃ 미만: 120분", "mat.cbam_year": 2034}))
    assert at.warning and "운반시간" in at.warning[0].value
    _ui_run(nums(zero, **{"mat.cbam_year": 2030}))
    at = _ui_run(lambda a: a.button(key="mat.qf1").click())                            # 업무 철골조 빠른 채우기
    assert [m.value for m in at.metric][0] != "2,673"
    for fn in ("generic_boq.csv", "revit_takeoff.csv"):
        raw = open(os.path.join(DATA, fn), "rb").read()
        at = _ui_run(lambda a: a.file_uploader(key="mat.upload").upload(fn, raw))
        for b in at.button:
            if b.key == "mat.apply_boq":
                b.click().run()
                assert not at.exception
    for nm, raw in (("x.csv", b"\x00\xff\xfe"), ("y.csv", "a,b\n1,2\n".encode()), ("z.csv", b""), ("q.xlsx", b"zip?")):
        at = _ui_run(lambda a: a.file_uploader(key="mat.upload").upload(nm, raw))
        assert at.error and not at.exception                                           # 읽기 실패는 st.error 로만 알린다
    json.dumps(d)


def test_r5_json_keys_used_or_reference_only():
    import re
    d = mt.defaults()
    app = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
    code = open(os.path.join(app, "core", "materials.py"), encoding="utf-8").read() + open(os.path.join(app, "ui_materials.py"), encoding="utf-8").read()
    reference_only = {"_note", "_sources"}                    # 머리말·출처 목록(출처 목록은 화면이 통째로 순회해 표시)
    years = set(d["cbam"]["free_share_by_year"])              # 연도 키는 free_share_by_year 아래 데이터

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield k
                if k not in ("_sources", "free_share_by_year"):
                    yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)
    unused = sorted({k for k in walk(d) if k not in reference_only | years and not re.search(r"[\"']%s[\"']" % re.escape(k), code)})
    assert unused == [], unused                               # 모든 JSON 키는 코드·화면에서 쓰이거나(_note·_sources 는 참고용 머리말)
    assert "_sources" in code and "free_share_by_year" in code


def test_r5_defaults_come_from_json_and_notes_match_numbers():
    d = mt.defaults()
    p = mt.default_inputs()
    t = d["transport"]
    assert (p["limit_min"], p["speed_kmh"], p["concrete_km"], p["steel_km"]) == (t["limit_min"], t["speed_kmh"], t["concrete_km"], t["steel_km"])
    assert t["limit_min_cool"] == 120 and d["quickfill"]["default_gfa_m2"] == 10000
    assert mt._pct_defaults() == (d["uncertainty"]["default_ef_pct"], d["uncertainty"]["default_cost_pct"])
    # v4.9: 슬래그시멘트는 공개 EPD 제품군 평균 601 kgCO2e/t(뉴시스 2026-07-21)와 합의가 102,500원/t(이데일리 2023-09-25).
    # 이전 이론 산정 0.5×815 + 0.5×37.7 = 426 은 공개 평균보다 29% 낮아 교체했다(실제 슬래그 시멘트 단가는 OPC 112,000보다 낮다).
    cem = next(i for i in d["items"] if i["id"] == "cement")
    sc = next(a for a in cem["alternatives"] if a["id"] == "slagcem")
    opc = next(a for a in cem["alternatives"] if a["id"] == "base")
    assert sc["kg_per_unit"] == 601 and sc["unit_cost"] == 102500 and opc["unit_cost"] == 112000
    assert abs(sc["ef_pct"] - (601 - 516) / 601) < 1e-3          # ± = 제품군 평균 대비 최저 EPD(516) 편차
    assert sc["kg_per_unit"] < opc["kg_per_unit"] and sc["unit_cost"] < opc["unit_cost"]
    assert cem["benchmark_t_per_t"] == 0.666                      # 죽은 중복값 0.7(품목 직속)은 v4.9에서 제거: g_bench 0.666이 항상 덮어썼다
    assert d["carbon_price"]["kets_high"] == 30100 and d["cbam"]["year"] == 2026
    # 30·40MPa 슬래그 대안은 노트대로 24MPa 비율(186/246, 125/246) 적용
    byid = {i["id"]: {a["id"]: a for a in i["alternatives"]} for i in d["items"]}
    for r in ("rmc30", "rmc40"):
        b = byid[r]["base"]["kg_per_unit"]
        assert abs(byid[r]["slag30"]["kg_per_unit"] - b * 186 / 246) <= 1.0 and abs(byid[r]["slag50"]["kg_per_unit"] - b * 125 / 246) <= 1.0
        assert abs(byid[r]["co2"]["kg_per_unit"] - b * 0.9) <= 1.0
    # 노트의 단가 프리미엄(+2,000/+4,000/+6,000원, 철강 전기로 +50,000원)과 일치
    for r in ("rmc24", "rmc30"):
        b = byid[r]["base"]["unit_cost"]
        assert [byid[r][k]["unit_cost"] - b for k in ("slag30", "slag50", "co2")] == [2000, 4000, 6000]
    assert byid["rebar"]["eaf"]["unit_cost"] - byid["rebar"]["bfbof"]["unit_cost"] == 50000
    assert byid["section"]["eaf"]["unit_cost"] - byid["section"]["bfbof"]["unit_cost"] == 50000
    assert abs(t["concrete_kg_per_m3_km"] - 0.363 * 2.35) < 0.01                       # 운송계수 노트의 산정식
    # 무상할당 잔존 비중 = 1 - EU CBAM 계수(2.5/5/10/22.5/48.5/61/73.5/86/100%)
    fac = [2.5, 5, 10, 22.5, 48.5, 61, 73.5, 86, 100]
    assert [round(1 - f / 100, 6) for f in fac] == [round(mt.free_share_for_year(y, d), 6) for y in range(2026, 2035)]
    assert 0 < d["carbon_price"]["kets_low"] < d["carbon_price"]["kets_krw_per_t"] <= d["carbon_price"]["kets_high"]


def _mono_base():
    p = mt.default_inputs()
    p["boq"].update(rmc24=1000.0, rmc30=300.0, rmc40=100.0, rebar=100.0, cement=50.0, section=20.0, formwork=500.0)
    p["selection"] = {"rmc24": "slag30", "rmc30": "slag50", "rmc40": "co2", "rebar": "eaf", "section": "eaf", "cement": "slagcem", "formwork": "alform"}
    p["origin_paid"] = 20000.0                              # 기본값 0 은 ±10% 로 변하지 않으므로 0이 아닌 값에서 비교
    p["onsite_min"] = 10.0
    return p


def _mono_out(p):
    R = mt.evaluate(p)
    b, k = R["base"], R["package"]
    return {"base_total": b["total_t"], "base_cost": b["cost"], "base_kets": b["carbon_price_cost"], "base_cbam": b["cbam"],
            "pkg_total": k["총 내재탄소(tCO2e)"], "pkg_cost": k["총 자재비(원)"], "pkg_add": k["추가비용(원)"], "pkg_red": k["감축률(%)"],
            "pkg_kets": k["K-ETS 전가 추정(원)"], "pkg_mac": k["탄소 1t 감축비용(원/tCO2e)"]}


def test_r6_each_input_moves_outputs_in_expected_direction():
    ref = _mono_out(_mono_base())
    # (입력, 증가 시 늘어나야 하는 출력들, 줄어야 하는 출력들, 변하지 않아야 하는 출력들)
    cases = {
        "concrete_km": (["base_total", "pkg_total"], ["pkg_red"], ["base_cost", "base_cbam"]),
        "steel_km": (["base_total", "pkg_total"], ["pkg_red"], ["base_cost"]),
        "concrete_factor": (["base_total", "pkg_total"], ["pkg_red"], ["pkg_cost"]),
        "steel_factor": (["base_total", "pkg_total"], ["pkg_red"], ["pkg_cost"]),
        "kets": (["base_kets", "pkg_kets"], [], ["base_total", "pkg_cost", "pkg_mac", "base_cbam"]),
        "eu_eur": (["base_cbam"], [], ["base_total", "base_kets"]),
        "fx": (["base_cbam"], [], ["base_total", "base_kets"]),
        "origin_paid": ([], ["base_cbam"], ["base_total"]),
        "free_share": ([], ["base_cbam"], ["base_total", "base_kets"]),
        "speed_kmh": ([], [], list(ref)),                    # 경고 판정에만 쓰는 참고용
        "onsite_min": ([], [], list(ref)),
        "limit_min": ([], [], list(ref)),
    }
    for key, (up, down, same) in cases.items():
        lo, hi = _mono_base(), _mono_base()
        v = lo[key]
        lo[key], hi[key] = v * 0.9, v * 1.1
        a, b = _mono_out(lo), _mono_out(hi)
        assert all(a[k] < ref[k] < b[k] for k in up), (key, "up")
        assert all(a[k] > ref[k] > b[k] for k in down), (key, "down")
        assert all(abs(a[k] - ref[k]) < 1e-9 * max(1, abs(ref[k])) and abs(b[k] - ref[k]) < 1e-9 * max(1, abs(ref[k])) for k in same if ref[k] is not None), (key, "same")
    # 지분(0~1)은 100% 로 제한되므로 1.1배 대신 0.9배만 비교
    a = _mono_base()
    a["pass_through"] = 0.9
    assert _mono_out(a)["pkg_kets"] < ref["pkg_kets"]
    a = _mono_base()
    a["export_share"] = 0.9
    assert _mono_out(a)["base_cbam"] < ref["base_cbam"]
    # 수량은 비례 → 총량·비용 비례, 감축률·1t 비용은 불변
    a = _mono_base()
    a["boq"] = {k: v * 1.1 for k, v in a["boq"].items()}
    o = _mono_out(a)
    assert all(abs(o[k] / ref[k] - 1.1) < 1e-9 for k in ("base_total", "base_cost", "pkg_total", "pkg_add", "base_kets"))
    assert abs(o["pkg_red"] - ref["pkg_red"]) < 1e-9 and abs(o["pkg_mac"] - ref["pkg_mac"]) < 1e-6
    # 원단위·단가·벤치마크
    for it_id in ("rmc24", "rebar", "section", "cement", "formwork"):
        lo, hi = _mono_base(), _mono_base()
        for p, f in ((lo, 0.9), (hi, 1.1)):
            for it in p["items"]:
                if it["id"] == it_id:
                    for a in it["alternatives"]:
                        a["kg_per_unit"] *= f
        assert _mono_out(lo)["base_total"] < ref["base_total"] < _mono_out(hi)["base_total"], it_id
        lo, hi = _mono_base(), _mono_base()
        for p, f in ((lo, 0.9), (hi, 1.1)):
            for it in p["items"]:
                if it["id"] == it_id:
                    for a in it["alternatives"]:
                        a["unit_cost"] *= f
        assert _mono_out(lo)["base_cost"] < ref["base_cost"] < _mono_out(hi)["base_cost"], it_id
    lo, hi = _mono_base(), _mono_base()
    for p, f in ((lo, 0.9), (hi, 1.1)):
        for it in p["items"]:
            if it.get("cbam"):
                it["benchmark_t_per_t"] *= f
    assert _mono_out(lo)["base_cbam"] > ref["base_cbam"] > _mono_out(hi)["base_cbam"]
    # ef_pct·cost_pct 는 민감도·몬테카를로 범위에만 영향
    s0, m0 = mt.sensitivity(_mono_base()), mt.monte_carlo_ranking(_mono_base())
    for key in ("ef_pct", "cost_pct"):
        q = _mono_base()
        for it in q["items"]:
            for a in it["alternatives"]:
                a[key] *= 1.1
        assert mt.sensitivity(q)["rows"] != s0["rows"] and mt.monte_carlo_ranking(q)["rows"] != m0["rows"]
        assert _mono_out(q) == ref


def test_r7_numerical_stability():
    # 거의 같은 원단위(상대 1e-15 차이)는 '감축 없음'이지 1e+15 원/t 같은 값이 아니다
    p = mt.default_inputs()
    p["concrete_km"] = p["steel_km"] = 0.0
    p["boq"].update(rmc24=1e9)
    rmc = p["items"][0]
    rmc["alternatives"][1]["kg_per_unit"] = rmc["alternatives"][0]["kg_per_unit"] * (1 + 1e-15)
    R = mt.evaluate(p)
    r = next(x for x in R["rows"] if x["대안"] == rmc["alternatives"][1]["name"])
    assert r["탄소 1t 감축비용(원/tCO2e)"] is None and r["시나리오"] not in [x["시나리오"] for x in R["ranking"]]
    assert mt.abatement_cost(100.0, 5e-13) is None and mt.abatement_cost(100.0, float("nan")) is None
    assert abs(mt.abatement_cost(100.0, 2.0, scale_t=1e3) - 50.0) < 1e-12
    # 무상할당 연도표: 경계·중간·한 해만 있는 표, 단조 감소
    d = mt.defaults()
    assert mt.free_share_for_year(2026, d) == 0.975 and mt.free_share_for_year(2034, d) == 0.0
    assert abs(mt.free_share_for_year(2029.5, d) - (0.775 + 0.515) / 2) < 1e-12
    d["cbam"]["free_share_by_year"] = {"2030": 0.4}
    assert mt.free_share_for_year(2026, d) == 0.4 == mt.free_share_for_year(2040, d)
    # 몬테카를로 횟수 0 이어도 오류 없음
    d = mt.defaults()
    d["uncertainty"]["n_mc"] = 0
    q = _mono_base()
    m = mt.monte_carlo_ranking(q, None, d)
    assert m["n"] == 0 and m["pkg_mac"] is None and m["pkg_reduction_pct"] is None and m["rows"] == []
    # 합계는 반올림 없이 부분합과 일치
    s = mt.scenario(q, q["selection"])
    assert abs(s["a13_t"] - sum(l["A1-A3(tCO2e)"] for l in s["lines"])) < 1e-12 * max(1.0, s["a13_t"])
    assert abs(s["cost"] - sum(l["자재비(원)"] for l in s["lines"])) < 1e-9 * s["cost"]


def test_r8_cached_results_are_not_shared_or_mutable():
    import copy
    import pandas as pd
    import ui_materials as ui
    # core: 반환값을 망가뜨려도 다음 호출·기본값이 오염되지 않는다
    d1 = mt.defaults()
    d1["items"][0]["alternatives"][0]["kg_per_unit"] = -1
    d1["cbam"]["free_share_by_year"].clear()
    assert mt.defaults()["items"][0]["alternatives"][0]["kg_per_unit"] == 246 and mt.defaults()["cbam"]["free_share_by_year"]
    i1 = mt.default_inputs()
    i1["items"][0]["alternatives"][0]["unit_cost"] = 0
    i1["boq"]["rmc24"] = 5
    assert mt.default_inputs()["items"][0]["alternatives"][0]["unit_cost"] == 91400 and mt.default_inputs()["boq"]["rmc24"] == 0.0
    assert mt._fallback()["kets"] == 26450
    try:
        mt._fallback()["kets"] = 1.0
    except TypeError:
        pass
    else:
        raise AssertionError("_fallback 은 읽기 전용이어야 한다")
    p1, p2 = _mono_base(), _mono_base()
    p2["kets"] = 12345.0
    p2["boq"]["rebar"] = 777.0
    ref2 = copy.deepcopy(mt.evaluate(p2))
    r1 = mt.evaluate(p1)
    r1["rows"][0]["총 내재탄소(tCO2e)"] = -1
    r1["base"]["lines"].clear()
    r1["ranking"].clear()
    assert mt.evaluate(p2) == ref2 and mt.evaluate(p1)["rows"][0]["총 내재탄소(tCO2e)"] > 0
    # 입력 dict·DataFrame 은 변형하지 않는다
    snap = copy.deepcopy(p1)
    mt.evaluate(p1), mt.sensitivity(p1), mt.monte_carlo_ranking(p1)
    assert p1 == snap
    df = _df([["이형철근", "SD400", "t", "1,200"], ["", "", "", ""]], ["품명", "규격", "단위", "수량"])
    before = df.copy(deep=True)
    mt.parse_boq(df)
    assert df.equals(before) and list(df.columns) == list(before.columns)
    df2 = pd.DataFrame([["제목"], ["품명", "규격", "단위", "수량"], ["레미콘", "", "㎥", 3]])        # 머리글 승격 경로
    b2 = df2.copy(deep=True)
    assert mt.parse_boq(df2)["qty"] == {"rmc24": 3.0} and df2.equals(b2)
    # UI 의 st.cache_data: 서로 다른 입력은 서로 다른 결과, 결과를 바꿔도 다음 호출은 그대로
    u1 = ui._uncertainty(p1)
    u1_ref = copy.deepcopy(u1)
    u1[0]["rows"].clear()
    u1[1]["rows"].clear()
    assert ui._uncertainty(p1) == u1_ref
    u2 = ui._uncertainty(p2)
    assert u2 != u1_ref and u2[0]["base"]["K-ETS 전가 추정(원)"] != u1_ref[0]["base"]["K-ETS 전가 추정(원)"]
    raw = "품명,규격,단위,수량\n이형철근,SD400,t,10\n".encode()
    a, _ = ui._parse_upload(raw, "a.csv")
    a["qty"]["rebar"] = 999.0
    a["mapped"].clear()
    b, _ = ui._parse_upload(raw, "a.csv")
    c, _ = ui._parse_upload(raw.replace(b"10", b"20"), "a.csv")
    assert b["qty"] == {"rebar": 10.0} and len(b["mapped"]) == 1 and c["qty"] == {"rebar": 20.0}
    assert ui._parse_upload(raw, "a.xlsx")[1] is not None                                    # 같은 바이트라도 파일명(형식)이 다르면 별도 결과


def test_r11_boq_semantic_traps():
    H = ["품명", "규격", "단위", "수량"]
    # 타설·펌프카·양생은 시공 공종이라 자재 물량으로 이중 계상하지 않는다(미매핑에 남겨 사용자가 판단)
    r = mt.parse_boq(_df([["레미콘 펌프카 타설", "", "㎥", 100], ["콘크리트 양생", "", "㎡", 50], ["레미콘", "25-24-150", "㎥", 300]], H))
    assert r["qty"] == {"rmc24": 300.0} and [u["원본명"] for u in r["unmapped"]] == ["레미콘 펌프카 타설", "콘크리트 양생"]
    assert mt.assign_unmapped(r["unmapped"], {0: "rmc24"}) == {"rmc24": 100.0}                 # 사용자가 지정하면 반영
    # 수량 칸에 붙은 단위가 단위 열보다 우선
    assert mt.parse_boq(_df([["이형철근", "SD400", "t", "5000 kg"]], H))["qty"] == {"rebar": 5.0}
    # 범위·백분율·날짜는 수량이 아니다(첫 숫자만 읽어 조용히 틀리지 않게)
    for bad in ("100~200", "100-200", "50%", "2026-12-14", "25-24-150"):
        assert mt._num(bad) is None, bad
    assert mt._num("85.5 t") == 85.5 and mt._num("5-") == 5.0 and mt._num("-5") == -5.0 and mt._num("1,200 - ") == 1200.0
    r = mt.parse_boq(_df([["레미콘", "25-24-150", "㎥", "100~200"]], H))
    assert r["qty"] == {} and r["unmapped"][0]["비고"] == "수량 없음"
    # 동의어
    for nm, key in (("유로폼", "formwork"), ("알루미늄폼 갱폼", "formwork"), ("이형봉강", "rebar"), ("H빔", "section"), ("각형강관", "section"),
                    ("레디믹스트 콘크리트", "rmc"), ("포틀랜드 1종", "cement")):
        assert mt.map_keyword(nm) == key, nm


def test_r13_csv_layout_variants():
    base = "품명,규격,단위,수량\n이형철근,SD400,t,5\n레미콘,25-24-150,㎥,3\n"
    want = {"rebar": 5.0, "rmc24": 3.0}
    variants = {
        "데이터 행 끝 쉼표(칸이 머리글보다 많음)": "품명,규격,단위,수량\n이형철근,SD400,t,5,\n레미콘,25-24-150,㎥,3,\n",
        "초과 칸": "품명,규격,단위,수량\n이형철근,SD400,t,5,기타\n레미콘,25-24-150,㎥,3,기타\n",
        "CR 줄바꿈": base.replace("\n", "\r"),
        "CRLF 줄바꿈": base.replace("\n", "\r\n"),
        "sep= 줄": "sep=,\n" + base,
        "BOM+sep= 줄": "﻿sep=,\r\n" + base.replace("\n", "\r\n"),
        "빈 줄 사이": base.replace("\n", "\n\n"),
        "머리글에도 끝 쉼표": "품명,규격,단위,수량,\n이형철근,SD400,t,5,\n레미콘,25-24-150,㎥,3,\n",
        "전체 따옴표": '"품명","규격","단위","수량"\n"이형철근","SD400","t","5"\n"레미콘","25-24-150","㎥","3"\n',
    }
    for label, text in variants.items():
        for enc in (("utf-8",) if "﻿" in text else ("utf-8", "cp949")):
            assert mt.parse_boq(mt.read_boq_file(text.encode(enc), "x.csv"))["qty"] == want, (label, enc)


def _rand_inputs(rng):
    p = mt.default_inputs()
    for k in p["boq"]:
        p["boq"][k] = rng.choice([0.0, 0.0, rng.uniform(0.0, 50.0), rng.uniform(0, 20000.0), 1e-6, 1e7])
    for it in p["items"]:
        for a in it["alternatives"]:
            a["kg_per_unit"] = rng.choice([a["kg_per_unit"], rng.uniform(0.0, 3000.0), 0.0])
            a["unit_cost"] = rng.choice([a["unit_cost"], rng.uniform(0.0, 2e6), 0.0])
            a["ef_pct"], a["cost_pct"] = rng.uniform(0.0, 1.0), rng.uniform(0.0, 1.0)      # ±100% 초과는 0 으로 잘려 선형이 아님
    p["selection"] = {it["id"]: rng.choice(it["alternatives"])["id"] for it in p["items"]}
    p.update(concrete_km=rng.choice([0.0, rng.uniform(0, 300)]), steel_km=rng.choice([0.0, rng.uniform(0, 3000)]),
             speed_kmh=rng.uniform(5, 100), onsite_min=rng.uniform(0, 120), limit_min=rng.choice([90.0, 120.0]),
             concrete_factor=rng.uniform(0, 3), steel_factor=rng.uniform(0, 1), kets=rng.choice([0.0, rng.uniform(1, 80000)]),
             eu_eur=rng.uniform(0, 200), fx=rng.uniform(900, 2000), pass_through=rng.uniform(0, 1), export_share=rng.uniform(0, 1),
             origin_paid=rng.choice([0.0, rng.uniform(0, 150000)]), cbam_year=rng.uniform(2024, 2036))
    p["free_share"] = mt.free_share_for_year(p["cbam_year"])
    return p


def _check_invariants(p):
    R = mt.evaluate(p)
    assert _all_finite(R)
    items = p["items"]
    active = [it for it in items if mt._qty(p, it) > 0]
    base = R["base"]
    assert abs(base["total_t"] - (base["a13_t"] + base["a4_t"])) <= 1e-9 * max(1.0, base["total_t"])
    assert min(base["a13_t"], base["a4_t"], base["cost"], base["carbon_price_cost"], base["cbam"]) >= 0
    for s in (base,):
        assert abs(s["a13_t"] - sum(l["A1-A3(tCO2e)"] for l in s["lines"])) <= 1e-9 * max(1.0, s["a13_t"])
        assert abs(s["cost"] - sum(l["자재비(원)"] for l in s["lines"])) <= 1e-9 * max(1.0, s["cost"])
        assert abs(s["cbam"] - sum(l["CBAM노출(원)"] for l in s["lines"])) <= 1e-9 * max(1.0, s["cbam"])
    assert len(R["rows"]) == 2 + sum(len(it["alternatives"]) - 1 for it in active)
    assert R["rows"][0]["시나리오"] == "기준안" and R["rows"][-1] is R["package"]
    for r in R["rows"]:
        assert abs(r["총 내재탄소(tCO2e)"] - (r["A1-A3(tCO2e)"] + r["A4 운송(tCO2e)"])) <= 1e-9 * max(1.0, r["총 내재탄소(tCO2e)"])
        assert abs(r["비용+K-ETS 전가(원)"] - (r["총 자재비(원)"] + r["K-ETS 전가 추정(원)"])) <= 1e-9 * max(1.0, r["비용+K-ETS 전가(원)"])
        assert r["총 자재비(원)"] >= 0 and r["K-ETS 전가 추정(원)"] >= 0 and r["EU수출 CBAM(원, 참고)"] >= 0
        assert r["감축률(%)"] <= 100.0 + 1e-9
        assert abs(r["탄소감축(tCO2e)"] - (base["total_t"] - r["총 내재탄소(tCO2e)"])) <= 1e-9 * max(1.0, base["total_t"])
        assert abs(r["추가비용(원)"] - (r["총 자재비(원)"] - base["cost"])) <= 1e-9 * max(1.0, base["cost"])
        m = r["탄소 1t 감축비용(원/tCO2e)"]
        if m is not None:
            assert r["탄소감축(tCO2e)"] > 0 and abs(m - r["추가비용(원)"] / r["탄소감축(tCO2e)"]) <= 1e-9 * max(1.0, abs(m))
    rk = R["ranking"]
    vals = [x["탄소 1t 감축비용(원/tCO2e)"] for x in rk]
    assert vals == sorted(vals) and all(v is not None for v in vals)
    singles = R["rows"][1:-1]
    assert [x["시나리오"] for x in rk] == [x["시나리오"] for x in sorted([s for s in singles if s["탄소 1t 감축비용(원/tCO2e)"] is not None],
                                                                 key=lambda s: s["탄소 1t 감축비용(원/tCO2e)"])]
    # 품목별 가산성: 패키지 감축량·추가비용 = 품목별 단일 교체안의 합 (선택이 기준안인 품목은 0)
    first = {it["id"]: it["alternatives"][0]["id"] for it in items}
    tol = 1e-8 * max(1.0, base["total_t"])
    exp_dt = exp_dc = 0.0
    for it in active:
        sel = p["selection"][it["id"]]
        if sel == first[it["id"]]:
            continue
        name = next(a["name"] for a in it["alternatives"] if a["id"] == sel)
        row = next(r for r in singles if r["품목"] == it["name"] and r["대안"] == name)
        exp_dt += row["탄소감축(tCO2e)"]
        exp_dc += row["추가비용(원)"]
    pdc = R["package"]["추가비용(원)"]
    assert abs(R["package"]["탄소감축(tCO2e)"] - exp_dt) <= tol and abs(pdc - exp_dc) <= 1e-9 * max(1.0, abs(pdc), abs(exp_dc), base["cost"])
    pk = mt.scenario(p, p["selection"])
    assert abs(sum(l["A1-A3(tCO2e)"] for l in R["package_lines"]) - pk["a13_t"]) <= 1e-9 * max(1.0, pk["a13_t"])
    return R


def _check_uncertainty(p):
    R = mt.evaluate(p)
    S = mt.sensitivity(p)
    assert _all_finite(S) and len(S["rows"]) == 4
    for r in S["rows"]:
        lo, hi = r["내재탄소 낮음"], r["내재탄소 높음"]
        base_t = S["base"]["총 내재탄소(tCO2e)"]
        assert lo <= hi + 1e-9 * max(1.0, hi) and lo - 1e-9 * max(1.0, base_t) <= base_t <= hi + 1e-9 * max(1.0, base_t), r["변수"]
        k = (r["K-ETS 전가 낮음(원)"], S["base"]["K-ETS 전가 추정(원)"], r["K-ETS 전가 높음(원)"])
        assert k[0] <= k[1] + 1e-6 * max(1.0, k[1]) and k[1] <= k[2] + 1e-6 * max(1.0, k[2]), r["변수"]
        ac = sorted((r["추가비용 낮음(원)"], r["추가비용 높음(원)"]))
        assert ac[0] - 1e-6 * max(1.0, abs(ac[0])) <= S["base"]["추가비용(원)"] <= ac[1] + 1e-6 * max(1.0, abs(ac[1])), r["변수"]
    M = mt.monte_carlo_ranking(p)
    assert _all_finite(M) and M["n"] == mt.defaults()["uncertainty"]["n_mc"]
    nrank = len([r for r in R["rows"][1:-1]])
    for r in M["rows"]:
        assert 0.0 <= r["K-ETS보다 저렴한 비율(%)"] <= 100.0
        if r["P50"] is not None:
            assert r["P10"] <= r["P50"] + 1e-9 * abs(r["P50"]) and r["P50"] <= r["P90"] + 1e-9 * abs(r["P90"])
        if r["순위 최소"] is not None:
            assert 1 <= r["순위 최소"] <= r["순위 최대"] <= nrank
    p50s = [r["P50"] for r in M["rows"] if r["P50"] is not None]
    assert p50s == sorted(p50s)
    if M["pkg_reduction_pct"]:
        a, b, c = M["pkg_reduction_pct"]
        assert a <= b + 1e-9 and b <= c + 1e-9 and c <= 100.0 + 1e-9
    if M["pkg_mac"]:
        a, b, c = M["pkg_mac"]
        assert a <= b + 1e-9 * abs(b) and b <= c + 1e-9 * abs(c)


def test_r10_property_fuzz_seeded():
    import random
    rng = random.Random(20261214)
    for i in range(240):
        p = _rand_inputs(rng)
        _check_invariants(p)
        if i % 12 == 0:
            _check_uncertainty(p)
    # 새 시드
    rng = random.Random(7)
    for i in range(120):
        _check_invariants(_rand_inputs(rng))


def _doc_text():
    return open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "materials_cbam.md"), encoding="utf-8").read()


def test_r14_doc_test_count_and_round_table():
    import re
    here = open(os.path.abspath(__file__), encoding="utf-8").read()
    n = len(re.findall(r"^def test_\w+\(", here, re.M))
    doc = _doc_text()
    m = re.search(r"최종 테스트 (\d+)개\(`tests/test_materials.py` 총 (\d+)개 함수\)", doc)
    assert m and int(m.group(1)) == int(m.group(2)) <= n, (m and m.groups(), n)      # v4.6 시점 55개, 이후 추가 가능
    sec = doc.split("## v4.6 심층 검토")[1]
    rows = re.findall(r"^\| (\d+) \| .*? \| (\d+)/(\d+) \| (\d+) \|$", sec, re.M)
    assert [int(r[0]) for r in rows] == list(range(1, 15)) and all(r[1] == r[2] for r in rows)
    assert int(rows[-1][1]) == int(m.group(1)) and sum(int(r[3]) for r in rows) == 30
    assert "30건" in sec and rows[-1][3] == "0"


def test_r9_doc_numbers_match_defaults():
    d = mt.defaults()
    doc = _doc_text()
    byid = {i["id"]: {a["id"]: a for a in i["alternatives"]} for i in d["items"]}
    tr, cp, cb = d["transport"], d["carbon_price"], d["cbam"]
    want = {
        "레미콘 25-24-150 평균 원단위": f"{byid['rmc24']['base']['kg_per_unit']:g}",
        "EPD 최소": f"{byid['rmc24']['slag50']['kg_per_unit']:g}",
        "BF-BOF": f"{byid['rebar']['bfbof']['kg_per_unit'] / 1000:g}",
        "scrap-EAF": f"{byid['rebar']['eaf']['kg_per_unit'] / 1000:.2f}",
        "OPC": f"{byid['cement']['base']['kg_per_unit'] / 1000:g}",
        "슬래그시멘트": f"{byid['cement']['slagcem']['kg_per_unit']:g}",
        "레미콘 운송계수": f"{tr['concrete_kg_per_m3_km']:g}",
        "철강 운송계수": f"{tr['steel_kg_per_t_km']:g}",
        "K-ETS": f"{cp['kets_krw_per_t']:,}",
        "철근 단가": f"{byid['rebar']['bfbof']['unit_cost']:,.0f}",
        "레미콘 단가": f"{byid['rmc24']['base']['unit_cost']:,.0f}",
        "K-ETS low": f"{cp['kets_low']:,.0f}",
        "K-ETS high": f"{cp['kets_high']:,.0f}",
        "무상할당 2026": f"{cb['free_share_by_year']['2026'] * 100:g}%",
        "무상할당 2030": f"{cb['free_share_by_year']['2030'] * 100:g}%",
        "몬테카를로": f"{d['uncertainty']['n_mc']}회",
        "강재 밀도": f"{d['boq']['steel_density_t_per_m3']:g}",
        "한계 90": f"{tr['limit_min']:g}분",
        "한계 120": f"{tr['limit_min_cool']:g}분",
        "벤치마크": f"{d['items'][3]['benchmark_t_per_t']:g}",
        "시멘트 벤치마크": f"{d['items'][5]['benchmark_t_per_t']:g}",
        "RC 콘크리트 원단위": f"{d['quickfill']['apartment_rc']['qty_per_m2']['rmc24']:g}㎥/㎡",
        "RC 철근 원단위": f"{d['quickfill']['apartment_rc']['qty_per_m2']['rebar']:.5f} t/㎡",
    }
    missing = {k: v for k, v in want.items() if v not in doc}
    assert not missing, missing
    assert "= 427" not in doc and "슬래그시멘트 427" not in doc                      # 정정 전 값이 남아 있지 않다


def test_v47_validate_inputs_strict():
    import math
    p = mt.default_inputs()
    p["boq"].update(rmc24=10.0)
    assert mt.validate_inputs(p) is p
    bad = [("kets", -1.0), ("kets", float("nan")), ("pass_through", 1.5), ("export_share", -0.1), ("speed_kmh", 0.0),
           ("fx", 0.0), ("concrete_km", math.inf), ("free_share", 2.0), ("kets", "abc")]
    for k, v in bad:
        q = dict(p)
        q[k] = v
        try:
            mt.validate_inputs(q)
        except ValueError:
            continue
        raise AssertionError((k, v))
    for boq in ({"rmc24": -1.0}, {"rmc24": float("nan")}):
        q = dict(p, boq=boq)
        try:
            mt.validate_inputs(q)
            raise AssertionError(boq)
        except ValueError:
            pass
    q = dict(p, selection={"rebar": "없는대안"})
    try:
        mt.validate_inputs(q)
        raise AssertionError("selection")
    except ValueError:
        pass


def test_v47_json_groups_flatten_to_same_shape():
    import json
    raw = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "data", "materials_defaults.json"), encoding="utf-8"))
    a0 = raw["items"][0]["alternatives"][0]
    assert "kg_per_unit" not in a0 and a0["g_ef"]["kg_per_unit"] == 246 and "doi" in a0["g_ef"]["source"]
    d = mt.defaults()
    b = d["items"][0]["alternatives"][0]
    assert b["kg_per_unit"] == 246 and b["unit_cost"] == 91400 and b["ef_pct"] == 0.57 and b["cost_pct"] == 0.09 and not any(k.startswith("g_") for k in b)
    assert d["transport"]["concrete_kg_per_m3_km"] == 0.85 and d["carbon_price"]["kets_krw_per_t"] == 26450
    assert d["cbam"]["free_share_by_year"]["2030"] == 0.515 and d["boq"]["steel_density_t_per_m3"] == 7.85
    assert not any(k.startswith("g_") for sec in d.values() if isinstance(sec, dict) for k in sec)


def test_v47_cbam_free_share_is_one_minus_cbam_factor():
    # Directive 2003/87/EC Art.10a(1a) CBAM 계수(%): 2026 2.5, 2027 5, 2028 10, 2029 22.5, 2030 48.5, 2031 61, 2032 73.5, 2033 86, 2034 100
    factor = {2026: 2.5, 2027: 5, 2028: 10, 2029: 22.5, 2030: 48.5, 2031: 61, 2032: 73.5, 2033: 86, 2034: 100}
    for y, f in factor.items():
        assert abs(mt.free_share_for_year(y) - (1 - f / 100.0)) < 1e-12, y

def test_v410_section_base_is_korean_epd_average():
    # 결함 수정: 형강 기준안이 국제 BF-BOF 2,320 이어서 한국 EPD 평균 1.76 kgCO2e/kg(현대제철 보도, 2024)과 32% 어긋났다.
    p = mt.default_inputs()
    sec = next(it for it in p["items"] if it["id"] == "section")
    assert sec["alternatives"][0]["id"] == "kr_epd" and sec["alternatives"][0]["kg_per_unit"] == 1760
    assert {"bfbof", "eaf", "dri"} <= {a["id"] for a in sec["alternatives"]}
    p["boq"]["section"] = 100.0
    s = mt.scenario(p, {"section": "kr_epd"})
    assert abs(s["a13_t"] - 100 * 1760 / 1000) < 1e-9
    assert mt.defaults()["transport"]["concrete_kg_per_m3_km"] == 0.85       # 분리된 g_emission_concrete 도 같은 모양으로 펼쳐짐


if __name__ == "__main__":
    n = 0
    for k, v in sorted(globals().items()):
        if k.startswith("test_") and callable(v):
            v()
            n += 1
            print("OK", k)
    print(f"OK {n} tests")
