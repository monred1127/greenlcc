"""rebuild_energy 신뢰성 hooks (tools/reliability_score.py 가 부른다). 계약은 채점기 머리말 참고.

run() 은 화면(ui_rebuild_energy.page_rebuild_energy)과 같은 코어 함수(rebuild_savings, Model.ols_total)를 부른다.
oracle_cases() 의 기댓값은 코어 함수를 쓰지 않고 CSV 와 문서 산식으로 손계산한다.
benchmarks() 는 K-apt 2026 집계(모형 적합 자료)가 아닌 공개 문헌만 관측값으로 쓴다.
"""
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import rebuild_energy as re_  # noqa: E402

HEATS = ["individual", "central", "district"]
REP_YEAR = {"pre1990": 1985, "1990s": 1995, "2000s": 2005, "2010+": 2015}


def default_inputs():
    d0 = re_.defaults()
    return {"gu": d0["defaults_input"]["gu"], "year": d0["defaults_input"]["year"], "heat": d0["defaults_input"]["heat"],
            "post_heat": d0["defaults_input"]["post_heat"], "households": d0["defaults_input"]["households"],
            "unit_area": d0["defaults_input"]["unit_area"], "discount": d0["economics"]["discount"],
            "escalation": d0["economics"]["energy_escalation"], "corr": d0["individual_correction"]["on"],
            "ratio": d0["individual_correction"]["ratio"]}


def input_keys():
    return list(default_inputs())


def run(inputs):
    """화면과 같은 호출: rebuild_savings(...) + Model.ols_total(...). years 는 화면에 입력이 없어 JSON 값(선택 키로만 받음)."""
    m = re_.model()
    i = inputs
    res = re_.rebuild_savings(i["gu"], i["year"], i["heat"], i["post_heat"], i["households"], i["unit_area"], i["discount"],
                              i.get("years"), i["escalation"], i["corr"], i["ratio"], m)
    ols = m.ols_total(i["gu"], i["year"], i["heat"], i["unit_area"] * i["households"])
    b = res["before"]
    heating = np.asarray(b["monthly"]["난방"], dtype=float)
    return {
        "before_total_won_m2_yr": b["annual"]["합계"],
        "after_total_won_m2_yr": res["after"]["annual"]["합계"],
        "before_heat_won_m2_yr": b["annual"]["열에너지"],
        "before_heating_won_m2_yr": b["annual"]["난방"],
        "before_hot_water_won_m2_yr": b["annual"]["급탕"],
        "before_heating_jan_won_m2": float(heating[0]),
        "before_heating_oct_apr_won_m2": float(heating[[9, 10, 11, 0, 1, 2, 3]].sum()),
        "sav_data_total_won_m2_yr": res["sav_data"]["합계"],
        "sav_eng_heat_won_m2_yr": res["sav_eng"]["열에너지"],
        "hh_sav_data_won_yr": res["hh_data"]["합계"],
        "hh_sav_eng_won_yr": res["hh_eng"]["합계"],
        "pv_data_total_won": res["pv_data"]["합계"],
        "pv_eng_total_won": res["pv_eng"]["합계"],
        "co2_reduction_t_yr": res["co2_reduction_t_complex"],
        "co2_reduction_eng_kg_m2": res["co2_reduction_eng_kg_m2"],
        "annuity": res["annuity"],
        "ols_total_won_m2_month": ols,
    }


def random_inputs(rng):
    """화면 위젯 범위: 세대수 >=10(상한 없음 -> 10~10만), 면적 >=20, 준공 1960~2025, 할인율·상승률 -50~100%, 비율 >=0."""
    gus = re_.model().gus
    return {"gu": rng.choice(gus), "year": rng.randint(1960, 2025), "heat": rng.choice(HEATS),
            "post_heat": rng.choice(HEATS), "households": int(10 ** rng.uniform(1, 5)),
            "unit_area": rng.uniform(20.0, 300.0), "discount": rng.uniform(-0.5, 1.0),
            "escalation": rng.uniform(-0.5, 1.0), "corr": rng.random() < 0.5, "ratio": rng.uniform(0.0, 5.0)}


def invalid_inputs():
    base = default_inputs()
    out = []
    for k, v in (("gu", "없는구"), ("heat", "solar"), ("post_heat", "geothermal"), ("households", -5), ("unit_area", -1.0),
                 ("discount", -1.0), ("escalation", -1.5), ("ratio", -0.1), ("years", 0), ("years", 2.5)):
        d = dict(base)
        d[k] = v
        out.append(d)
    return out


# ---------------------------------------------------------------- 독립 손계산 (코어 함수 미사용)
def _hand_individual_base(col_list):
    """문서 '개별난방 기준값' 산식: 구 집계(개별난방, 단지 수>=30, 1·4·7월)의 음수 0 처리 후 월별 중앙값을
    달력 주기(12개월)로 선형 보간해 12개월 합(원/㎡·년)을 구한다."""
    d = pd.read_csv(os.path.join(ROOT, "app", "data", "kapt_seoul_energy.csv"), encoding="utf-8-sig")
    g = d[(d.row_type == "gu_month") & (d.heating_type == "individual") & (d.n_complexes >= 30)
          & d.ym.isin(["2026-01", "2026-04", "2026-07"])]
    total = 0.0
    for col in col_list:
        v = {}
        for ym, mon in (("2026-01", 1), ("2026-04", 4), ("2026-07", 7)):
            x = g[g.ym == ym][col].fillna(0.0).values
            v[mon] = float(np.median(np.maximum(x, 0.0)))
        for mon in range(1, 13):  # 1->4->7->13(=다음 해 1월)
            if mon <= 4:
                a, b, ma, mb = v[1], v[4], 1, 4
            elif mon <= 7:
                a, b, ma, mb = v[4], v[7], 4, 7
            else:
                a, b, ma, mb = v[7], v[1], 7, 13
            total += a + (b - a) * (mon - ma) / (mb - ma)
    return total


def _hand_annuity(r, g, n):
    """등비수열 합: sum_{t=1..n} (1+g)^(t-1)/(1+r)^t."""
    if abs(r - g) < 1e-15:
        return n / (1 + r)
    q = (1 + g) / (1 + r)
    return (1 - q ** n) / (1 - q) / (1 + r)


_HEAT_RED = {"pre1990": (0.39, 0.15), "1990s": (0.36, 0.10), "2000s": (0.15, 0.05), "2010+": (0.0, 0.0)}  # 문서: 난방/급탕 저감률


def _case(gu, year, key, expected, how, **kw):
    inp = dict(default_inputs(), gu=gu, year=year, heat="individual", corr=False, **kw)
    return {"inputs": inp, "output_key": key, "expected": expected, "rtol": 0.005, "how": how}


def oracle_cases():
    heating = _hand_individual_base(["heating_common_per_m2", "heating_unit_per_m2"])
    hotw = _hand_individual_base(["hot_water_per_m2"])

    def eng_heat(dec):
        hr, wr = _HEAT_RED[dec]
        return heating * hr + hotw * wr

    cases = [
        _case("노원구", 1988, "before_heating_won_m2_yr", heating,
              "개별난방·보정 끔: 난방 = (공용+세대 난방)의 개별난방 구 중앙값 기준(1·4·7월, 단지수>=30, 주기 선형 보간) 12개월 합, 구 계수 1"),
        _case("강서구", 1999, "before_hot_water_won_m2_yr", hotw,
              "개별난방·보정 끔: 급탕 = 급탕 구 중앙값(1·4·7월) 주기 보간 12개월 합, 연대·구 무관"),
        _case("노원구", 1985, "sav_eng_heat_won_m2_yr", eng_heat("pre1990"),
              "공학 절감(열에너지) = 난방 x 39% + 급탕 x 15% (1990년 이전 저감률), 난방·급탕은 위 중앙값 합"),
        _case("마포구", 1995, "sav_eng_heat_won_m2_yr", eng_heat("1990s"),
              "공학 절감(열에너지) = 난방 x 36% + 급탕 x 10% (1990년대)"),
        _case("송파구", 2005, "sav_eng_heat_won_m2_yr", eng_heat("2000s"),
              "공학 절감(열에너지) = 난방 x 15% + 급탕 x 5% (2000년대)"),
        _case("노원구", 1985, "co2_reduction_eng_kg_m2", eng_heat("pre1990") / 81.1 * 0.2020,
              "공학 CO2 감축 = 열 절감(원) / 가스 단가 81.1원/kWh (22.5268원/MJ x 3.6) x 가스 계수 0.2020 kgCO2/kWh (전기 변화 0)"),
        _case("관악구", 1985, "annuity", _hand_annuity(0.07, 0.03, 30),
              "연금계수 = (1/(1+r)) (1-q^n)/(1-q), q=(1+g)/(1+r), r=7%, g=3%, n=30", discount=0.07, escalation=0.03),
        _case("관악구", 1985, "annuity", 30 / 1.04,
              "r=g 이면 각 항이 1/(1+r) -> n/(1+r) = 30/1.04", discount=0.04, escalation=0.04),
        _case("노원구", 1985, "pv_eng_total_won", eng_heat("pre1990") * 59.0 * 1000 * _hand_annuity(0.03, 0.02, 30),
              "PV(공학, 합계) = 열 절감(원/㎡·년) x 전용면적 59 x 1,000세대 x 연금계수(3%, 2%, 30년); 합계 절감은 열에너지 절감과 같음",
              unit_area=59.0, households=1000, discount=0.03, escalation=0.02),
        _case("노원구", 1985, "hh_sav_eng_won_yr", eng_heat("pre1990") * 84.0,
              "세대당 연 절감(공학) = 열 절감(원/㎡·년) x 전용면적 84㎡", unit_area=84.0),
    ]
    return cases


# ---------------------------------------------------------------- 외부 문헌 대조
KDHC_WON_PER_KWH = 112.32 / 1.163  # 지역난방공사 주택용 난방 사용요금 112.32원/Mcal(2024-07~), 1 Mcal = 1.163 kWh (뉴시스 2025-02-26)
SRC_PARK = "박선효 외, 지역난방 공동주택의 단지별 난방사용량 분석 연구, 한국태양에너지학회 2012 춘계, https://koreascience.kr/article/CFKO201230533383484.pdf"
SRC_CHOI = "최석두·이영한, 최근 아파트의 에너지 사용량 특성과 요인 분석, KIEAE Journal 16(6) 2016, https://doi.org/10.12813/kieae.2016.16.6.143"
SRC_GAS = "한국도시가스협회 비교(투데이에너지 2015-06-02), https://www.todayenergy.kr/news/articleView.html?idxno=103939"


def _gangnam_district_mix():
    d = pd.read_csv(os.path.join(ROOT, "app", "data", "kapt_seoul_energy.csv"), encoding="utf-8-sig")
    t = d[(d.row_type == "complex_month_total_only") & (d.gu == "강남구") & (d.heating_type == "district")]
    return (t.approval_decade.value_counts(normalize=True)).to_dict()


def _mean_over_gus(fn):
    return float(np.mean([fn(g) for g in re_.model().gus]))


def _ratio_over_gus(heat, dec_a, dec_b, key="before_heat_won_m2_yr"):
    """서울 25개 구 평균 (dec_b / dec_a) 비. 현재 난방방식 heat, 같은 구·보정 기본값."""
    def one(g):
        a = run(dict(default_inputs(), gu=g, year=REP_YEAR[dec_a], heat=heat))[key]
        b = run(dict(default_inputs(), gu=g, year=REP_YEAR[dec_b], heat=heat))[key]
        return b / a
    return _mean_over_gus(one)


def benchmarks():
    mix = _gangnam_district_mix()  # 강남구 지역난방 단지의 준공연대 구성(3,150개 목록)

    def gangnam(key):
        return sum(w * run(dict(default_inputs(), gu="강남구", year=REP_YEAR[dec], heat="district", corr=False))[key]
                   for dec, w in mix.items())

    octapr_kwh = gangnam("before_heating_oct_apr_won_m2") / KDHC_WON_PER_KWH
    jan_share = gangnam("before_heating_jan_won_m2") / gangnam("before_heating_oct_apr_won_m2")
    # 개별/지역 열에너지 비용비: 2000년대(표본 연식 미공개), 서울 25구 평균, 개별은 보정 켠 기본값
    indiv_over_district = _mean_over_gus(
        lambda g: run(dict(default_inputs(), gu=g, year=2005, heat="individual"))["before_heat_won_m2_yr"]
        / run(dict(default_inputs(), gu=g, year=2005, heat="district"))["before_heat_won_m2_yr"])
    return [
        {"label": "강남구 지역난방 78개 단지 난방사용량(2010-10~2011-04) 98 kWh/㎡", "model": octapr_kwh, "observed": 98.0,
         "tolerance": 0.30, "source": SRC_PARK,
         "note": "모형=강남구 지역난방 단지 연대 구성 가중 난방비(10~4월)/지역난방 사용요금 96.6원/kWh. 관측은 2010-11 사용량, 모형은 2026 비용(요금 기본요금 미포함)"},
        {"label": "강남구 지역난방 1월 난방사용량 비중(24/98 kWh/㎡)", "model": jan_share, "observed": 24.0 / 98.0,
         "tolerance": 0.30, "source": SRC_PARK, "note": "1월 / (10~4월) 난방, 가격 무관 계절 형태"},
        {"label": "지역난방 사용량 2000-04 승인 대비 1995-99 승인 (85.42/107.18)",
         "model": _ratio_over_gus("district", "1990s", "2000s"), "observed": 85.42 / 107.18, "tolerance": 0.30, "source": SRC_CHOI,
         "note": "모형=지역난방 열에너지 2000년대/1990년대 25구 평균(사업승인 5년 구간을 연대로 사상)"},
        {"label": "지역난방 사용량 2010-14 승인 대비 2000-04 승인 (66.77/85.42)",
         "model": _ratio_over_gus("district", "2000s", "2010+"), "observed": 66.77 / 85.42, "tolerance": 0.30, "source": SRC_CHOI,
         "note": "모형=지역난방 열에너지 2010+/2000년대 25구 평균"},
        {"label": "도시가스 열 사용량 2000-04 승인 대비 1995-99 승인 (101.60/121.27)",
         "model": _ratio_over_gus("individual", "1990s", "2000s"), "observed": 101.60 / 121.27, "tolerance": 0.30, "source": SRC_CHOI,
         "note": "모형=개별난방(보정 켬) 열에너지 2000년대/1990년대 25구 평균"},
        {"label": "도시가스 열 사용량 2010-14 승인 대비 2000-04 승인 (80.45/101.60)",
         "model": _ratio_over_gus("individual", "2000s", "2010+"), "observed": 80.45 / 101.60, "tolerance": 0.30, "source": SRC_CHOI,
         "note": "모형=개별난방(보정 켬) 열에너지 2010+/2000년대 25구 평균"},
        {"label": "85㎡ 연 난방비 개별(도시가스) 대비 지역난방 (726,655/1,003,283원, 박희천 인하대 계산)",
         "model": indiv_over_district, "observed": 726655 / 1003283, "tolerance": 0.30, "source": SRC_GAS,
         "note": "모형=개별 열에너지/지역난방 열에너지 2000년대 25구 평균. 기본 보정 비율 0.94는 같은 기사의 협회 표본(725,340/771,960)에서 왔고, 이 값은 다른 계산"},
    ]


# ---------------------------------------------------------------- 화면 조합 (AppTest)
def _sel(at, key, idx):
    at.selectbox(key=key).select_index(idx)


def _ui_central_gangnam(at):
    _sel(at, "re.gu", 0)
    _sel(at, "re.h", 1)
    at.run()


def _ui_district_new(at):
    at.number_input(key="re.yr").set_value(2005)
    at.number_input(key="re.hh").set_value(500)
    _sel(at, "re.h", 2)
    at.run()


def _ui_no_correction_ratio(at):
    at.checkbox(key="re.corr").set_value(False)
    at.number_input(key="re.ratio").set_value(2.0)
    at.run()


def _ui_rates(at):
    at.number_input(key="re.dr").set_value(-10.0)
    at.number_input(key="re.es").set_value(5.0)
    at.run()


def _ui_region_tab(at):
    _sel(at, "re.rh", 1)
    _sel(at, "re.rd", 3)
    at.run()


def _ui_post_individual_big(at):
    at.selectbox(key="re.ph.노원구").select_index(0)
    at.number_input(key="re.ua").set_value(150.0)
    at.number_input(key="re.hh").set_value(3000)
    at.run()


def ui_cases():
    return [_ui_central_gangnam, _ui_district_new, _ui_no_correction_ratio, _ui_rates, _ui_region_tab, _ui_post_individual_big]
