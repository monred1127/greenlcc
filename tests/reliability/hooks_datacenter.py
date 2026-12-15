"""신뢰성 채점기(tools/reliability_score.py)용 hooks — AI 데이터센터 사전검토.

run() 은 화면(page_datacenter)과 같은 core.datacenter.run_all 을 호출하고 화면의 헤드라인 수치를 돌려준다.
oracle_cases 의 기댓값은 이 파일 안에서 손으로 쓴 산식으로만 계산한다(core 함수 호출 없음).
benchmarks 의 observed 는 출처 URL 의 공표값이고, model 은 같은 조건으로 만든 입력을 run() 에 넣은 값이다.
실패한 대조도 지우지 않는다.
"""
import copy
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import datacenter as dc  # noqa: E402

_COOLING_IDS = [None, "air_chiller", "air_econ", "dlc", "dlc_evap", "immersion"]
_POWER_IDS = ["grid", "ppa", "gas_turbine", "sofc"]


def default_inputs():
    return dc.default_inputs()


def input_keys():
    return list(dc.default_inputs().keys())


def run(inputs):
    p = dict(inputs)
    R = dc.run_all(p)
    S, H, C = R["selected"], R["heat"], R["checklist"]
    g = next(r for r in R["power"] if r["id"] == "grid")
    return {
        "pue": S["pue"], "tue": S["tue"], "econ_fraction": S["econ_fraction"], "mwh": S["mwh"],
        "cost_eok": S["cost_eok"], "avg_won_kwh": S["avg_won_kwh"], "carbon_t": S["carbon_t"],
        "water_m3": S["water_m3"], "capex_eok": S["capex_eok"], "total_ann_eok": S["total_ann_eok"],
        "delay_cost_eok": g["delay_cost_eok"], "heat_mwh_th": H["mwh_th"], "heat_households": H["households"],
        "heat_offset_t": H["offset_t"], "checklist_total": C["total"],
    }


def random_inputs(rng):
    p = dc.default_inputs()
    sts = [s["id"] for s in dc.stations()]
    mode = rng.choice(["kepco", "flat"])
    p.update({
        "it_mw": rng.uniform(0.5, 200.0), "rack_kw": rng.uniform(10.0, 150.0), "util": rng.uniform(0.10, 1.0),
        "region": rng.choice(["수도권", "비수도권"]), "tariff": rng.uniform(0.0, 400.0), "grid_factor": rng.uniform(0.0, 1.0),
        "tariff_mode": mode, "tariff_id": rng.choice(list(dc.tariff_options())), "include_vat": rng.choice([True, False]),
        "tariff_scale": rng.uniform(0.5, 1.5), "lead_scale": rng.uniform(0.3, 2.0),
        "station": rng.choice(sts), "use_epw": rng.random() < 0.85,
        "convert": rng.choice([True, False]), "height_m": rng.uniform(2.0, 8.0), "load_kn_m2": rng.uniform(1.0, 30.0),
        "cooling_id": rng.choice(_COOLING_IDS), "power_id": rng.choice(_POWER_IDS), "ppa_share": rng.uniform(0.0, 1.0),
        "target_months": rng.uniform(0.0, 120.0), "monthly_margin_eok": rng.uniform(0.0, 20.0),
        "heat_util": rng.uniform(0.0, 1.0), "mwh_th_per_hh": rng.uniform(0.5, 20.0),
        "replace_district_heat": rng.choice([True, False]), "has_heat_customer": rng.choice([True, False]),
        "gfa_m2": rng.uniform(100.0, 200000.0), "grid_spare_mw": rng.uniform(0.0, 500.0),
        "other_loss": rng.uniform(0.0, 0.3), "sigma_c": rng.uniform(1.0, 10.0),
    })
    return p


def invalid_inputs():
    b = dc.default_inputs()
    return [dict(b, it_mw=-5.0), dict(b, util=1.5), dict(b, region="없는지역"), dict(b, tariff_id="없는요금제"),
            dict(b, grid_factor=float("nan")), dict(b, cooling_id="없는방식"), dict(b, sigma_c=0.0),
            dict(b, heat_util=-0.1), dict(b, other_loss=float("inf"))]


def _base(**kw):
    p = dc.default_inputs()
    p.update(kw)
    return p


def oracle_cases():
    """공랭(CRAH+칠러): 냉각 0.40(외기냉방 없음), 팬 10%, WUE 2.9 L/kWh(LBNL 2024 판독), 설비 24.9억/MW(Terrapin 2026 × 환율). 단일단가 모드 → 기상 무관."""
    cases = []
    # 1 PUE = 1 + 0.40 + 기타손실
    p = _base(cooling_id="air_chiller", rack_kw=20.0, tariff_mode="flat", other_loss=0.10)
    cases.append({"inputs": p, "output_key": "pue", "expected": 1.0 + 0.40 + 0.10, "rtol": 0.01,
                  "how": "PUE = 1 + 냉각 0.40 + 기타손실 0.10 = 1.50 (외기냉방 없는 방식이라 8760시간 동일)"})
    # 2 TUE = PUE / (1 - 팬비중 0.10)
    cases.append({"inputs": p, "output_key": "tue", "expected": 1.50 / (1.0 - 0.10), "rtol": 0.01,
                  "how": "TUE = PUE ÷ (1 - 서버 팬 비중 0.10) = 1.50/0.9"})
    # 3 설비 전력량 = IT MW × 가동률 × 8760 × PUE
    p3 = _base(cooling_id="air_chiller", rack_kw=20.0, tariff_mode="flat", other_loss=0.05, it_mw=12.0, util=0.6)
    mwh = 12.0 * 0.6 * 8760.0 * (1.0 + 0.40 + 0.05)
    cases.append({"inputs": p3, "output_key": "mwh", "expected": mwh, "rtol": 0.01,
                  "how": "MWh = 12MW × 0.6 × 8760h × (1+0.40+0.05)"})
    # 4 단일단가 전기료(억원) = MWh × 1000 × 원/kWh ÷ 1e8
    p4 = _base(cooling_id="air_chiller", rack_kw=20.0, tariff_mode="flat", other_loss=0.08, it_mw=8.0, util=0.8, tariff=150.0)
    mwh4 = 8.0 * 0.8 * 8760.0 * 1.48
    cases.append({"inputs": p4, "output_key": "cost_eok", "expected": mwh4 * 1000.0 * 150.0 / 1e8, "rtol": 0.01,
                  "how": "전기료(억원) = 8×0.8×8760×1.48 MWh × 1000 kWh/MWh × 150원 ÷ 1e8"})
    # 5 탄소 = 전력량 × 계통계수
    p5 = _base(cooling_id="air_chiller", rack_kw=20.0, tariff_mode="flat", other_loss=0.08, it_mw=8.0, util=0.8, grid_factor=0.35)
    cases.append({"inputs": p5, "output_key": "carbon_t", "expected": mwh4 * 0.35, "rtol": 0.01,
                  "how": "tCO2e = 전력량 MWh × 0.35 t/MWh"})
    # 6 물 = IT 에너지 × WUE 1.8
    cases.append({"inputs": p5, "output_key": "water_m3", "expected": 8.0 * 0.8 * 8760.0 * 2.9, "rtol": 0.01,
                  "how": "물(m3) = IT MWh(8×0.8×8760) × WUE 2.9 L/kWh (= m3/MWh)"})
    # 7 연 총비용 = 전기료 + 설비투자 × CRF(6%, 20년)
    r, n = 0.06, 20           # 할인율 6%(예시값), ASHRAE 서비스 수명 하한 20년
    crf = r * (1 + r) ** n / ((1 + r) ** n - 1)
    cases.append({"inputs": p4, "output_key": "total_ann_eok", "expected": mwh4 * 1000.0 * 150.0 / 1e8 + 8.0 * 24.9 * crf, "rtol": 0.01,
                  "how": "총비용 = 전기료 + 8MW×24.9억/MW × r(1+r)^n/((1+r)^n-1), r=6%, n=20"})
    # 8 설비투자
    cases.append({"inputs": p4, "output_key": "capex_eok", "expected": 8.0 * 24.9, "rtol": 0.01, "how": "설비투자 = IT 8MW × 24.9억원/MW"})
    # 9 폐열 세대수(직접 액체냉각): IT MWh × 회수율 0.60 × 이용률 ÷ 세대당 열량
    p9 = _base(cooling_id="dlc", rack_kw=80.0, it_mw=10.0, util=0.5, heat_util=0.6, mwh_th_per_hh=6.0, tariff_mode="flat")
    cases.append({"inputs": p9, "output_key": "heat_households", "expected": 10.0 * 0.5 * 8760.0 * 0.60 * 0.6 / 6.0, "rtol": 0.01,
                  "how": "세대 = IT MWh(10×0.5×8760) × 회수율 0.60 × 이용률 0.6 ÷ 6 MWh_th/세대"})
    # 10 전원 확보 지연비용: 수도권 계통 5년 = 60개월, 목표 24개월 → (60×lead_scale - 24) × 월 마진
    p10 = _base(cooling_id="air_chiller", rack_kw=20.0, tariff_mode="flat", region="수도권", lead_scale=1.0, target_months=24.0, monthly_margin_eok=2.5)
    cases.append({"inputs": p10, "output_key": "delay_cost_eok", "expected": (5.0 * 12.0 - 24.0) * 2.5, "rtol": 0.01,
                  "how": "지연비용 = max(0, 5년×12 - 24개월) × 2.5억원/월 = 36×2.5"})
    return cases


def _bm(cooling, **kw):
    p = _base(cooling_id=cooling, **kw)
    return run(p)


def benchmarks():
    rows = []
    # 1 한전 산업용 평균 판매단가 (2025 연간 181.9원/kWh). 모델: 공랭 20MW·가동률 70%의 평균 요금(기본요금 포함, 고압B 선택Ⅱ 한전 2026-04-16 원표 단가)
    m = _bm("air_chiller", rack_kw=20.0)["avg_won_kwh"]
    rows.append({"label": "한전 산업용 2025 평균 판매단가(원/kWh) vs 모델 평균요금(고압B 선택Ⅱ 한전 2026-04-16 원표 단가, 부가세 제외, 기금 포함)",
                 "model": m, "observed": 181.9, "tolerance": 0.30,
                 "source": "https://www.hankyung.com/article/2026022675027 (한국경제 2026-02-26, 한전 2025년 연간 판매단가: 산업용 181.9원/kWh)"})
    # 2 Uptime 2025 전 세계 평균 PUE 1.54. 모델: 공랭 기본(비독립: 냉각 0.40 은 이 조사의 신규시설 1.48 에서 역산)
    m = _bm("air_chiller", rack_kw=20.0)["pue"]
    rows.append({"label": "Uptime 2025 전 세계 평균 PUE vs 모델 공랭(CRAH+칠러) PUE [기본값 근거와 같은 조사: 독립 아님]",
                 "model": m, "observed": 1.54, "tolerance": 0.30,
                 "source": "https://intelligence.uptimeinstitute.com/resource/uptime-institute-global-data-center-survey-2025"})
    # 3 국내 평균 PUE 약 1.8 (LG CNS 자료, 업계 발언·정확한 조사 연도 미상)
    rows.append({"label": "국내 데이터센터 평균 PUE 약 1.8(업계 자료) vs 모델 공랭 PUE",
                 "model": m, "observed": 1.8, "tolerance": 0.30,
                 "source": "https://www.lg.co.kr/media/release/3840 (LG CNS 보도자료, 연도 미확인 업계 추정)"})
    # 4 Google 2024 전 세계 평균 PUE 1.09. 모델: 증발식 냉각탑 DLC(수측 이코노마이저, 서울 기상)
    m4 = _bm("dlc_evap", rack_kw=80.0)["pue"]
    rows.append({"label": "Google 2024 전 세계 평균 PUE 1.09 vs 모델 DLC(냉각탑·증발식, 서울 기상, 기타손실 0.08)",
                 "model": m4, "observed": 1.09, "tolerance": 0.30,
                 "source": "https://www.datacenters.google/efficiency (Google, 2024년 연평균 PUE 1.09; 2025 Environmental Report)"})
    # 5 네이버 각 춘천 PUE 1.12 (외기냉방). 모델: 공랭+외기냉방, 서울 기상(춘천 EPW 없음 → 더 따뜻한 기후라 불리)
    m5 = _bm("air_econ", rack_kw=20.0)["pue"]
    rows.append({"label": "네이버 각 춘천 PUE 1.12(외기냉각) vs 모델 공랭+외기냉방(서울 기상)",
                 "model": m5, "observed": 1.12, "tolerance": 0.30,
                 "source": "https://navercorp.com/en/service/datacenterGak (NAVER, GAK Chuncheon 1.12 PUE)"})
    # 6 Microsoft 평균 WUE 0.27 L/kWh (2025, 블로그). 모델: DLC 증발식 WUE
    m6 = _bm("dlc_evap", rack_kw=80.0)["water_m3"] / (20.0 * 0.7 * 8760.0)
    # v4.9 경계 점검: 2025년 평균 0.27 은 증발 보조 공랭·건식 설계가 섞인 전 시설 평균이라 '증발식 냉각탑 DLC'와 경계가 다르다.
    #   같은 글의 초기(2000년대 초) 평균 2.3 L/kWh 로 바꾸는 안은 검토했으나, 글이 2.3 의 냉각 방식을 밝히지 않고(추정) 당시 설비는 DLC 도
    #   아니어서 같은 경계라고 볼 근거가 없다. 관측값을 바꾸면 통과를 위한 교체가 되므로 0.27 그대로 두고 실패를 유지한다(검토: 메인 세션).
    rows.append({"label": "Microsoft 평균 WUE 0.27 L/kWh(2025) vs 모델 DLC(냉각탑·증발식) WUE [경계 불일치: 전 시설 평균 대 증발식 전용]",
                 "model": m6, "observed": 0.27, "tolerance": 0.30,
                 "source": "https://blogs.microsoft.com/?p=52563006 (Microsoft Official Blog 2026-06-24, 2025 평균 WUE 0.27 L/kWh; 초기 2.3 L/kWh 는 냉각 방식 미기재라 대조에 쓰지 않음)"})
    # 7 Equinix 2024 증발식 냉각 시설 평균 WUE 1.55 (포트폴리오 전체 0.95). 모델: 공랭(IT 공랭)+외기냉방+수냉 칠러 구성의 WUE.
    # 모델 WUE 는 LBNL 시뮬레이션 판독값이라 다른 출처(운영 실적)와의 대조다.
    m7 = _bm("air_econ", rack_kw=20.0)["water_m3"] / (20.0 * 0.7 * 8760.0)
    rows.append({"label": "Equinix 2024 증발식 냉각 시설 평균 WUE 1.55 L/kWh vs 모델 공랭+외기냉방(수냉 칠러) WUE",
                 "model": m7, "observed": 1.55, "tolerance": 0.30,
                 "source": "https://www.equinix.com/resources/data-sheets/sustainability-data-summary (Equinix Sustainability Data Summary, 2024: 증발식 시설 WUE 1.55, 전체 0.95; 검색 요약으로 확인)"})
    # 8 같은 Microsoft 평균 WUE 0.27 을 건식(물을 거의 쓰지 않는) 구성과 대조 — 위 6번(증발식 DLC)과 별개로 유형을 바꿔 본 것
    m8 = _bm("dlc", rack_kw=80.0)["water_m3"] / (20.0 * 0.7 * 8760.0)
    # v4.9 경계 점검: 0.27 은 전 시설(증발 보조 공랭 포함) 평균이라 건식 전용 구성과 경계가 다르다. Microsoft 의 무증발(zero-water) 설계는
    #   '거의 0'을 목표로만 밝혔고(2024-12 공식 블로그) 수치 실측 공표가 없어 관측값을 바꿀 수 없다. 경계 불일치 상태로 남겨 실패를 유지한다.
    rows.append({"label": "Microsoft 평균 WUE 0.27 L/kWh(2025) vs 모델 DLC(건식 드라이쿨러) WUE [경계 불일치: 전 시설 평균 대 건식 전용]",
                 "model": m8, "observed": 0.27, "tolerance": 0.30,
                 "source": "https://blogs.microsoft.com/?p=52563006 (Microsoft On the Issues, 물 사용 강도 20년 추이, 2025 WUE 0.27 L/kWh)"})
    # 9 냉각 설비투자 교차검증(공랭): Turner & Townsend 2026 미국 60MW 설계 총 건설비 12.08달러/W(TrueLook 인용) × 냉각 비중 15~25%의 중간 20%
    #   = 약 2.42백만 달러/MW. 모델 = 공랭 설비투자(억원/MW) ÷ 환율 1,422.16원/달러. 관측값이 파생값(비중은 Terrapin 안내문)이라 약한 대조.
    fx = 1422.16 / 100.0                                   # 억원 per 백만 달러
    r9 = _bm("air_chiller", rack_kw=20.0)
    rows.append({"label": "공랭 냉각 설비투자: 총 건설비 12.08백만달러/MW(T&T 2026) × 냉각 비중 20%(15~25%의 중간) vs 모델(백만 달러/IT MW) [파생 관측값]",
                 "model": r9["capex_eok"] / 20.0 / fx, "observed": 12.08 * 0.20, "tolerance": 0.30,
                 "source": "https://www.truelook.com/blog/data-center-construction-costs (T&T $12.08/W 인용) ; https://terrapincg.com/news/average-cost-to-build-a-data-center-in-the-usa (냉각 15~25%)"})
    # 10 액침 1MW 블록 가격(공급업체 2.5~3.5백만 달러, 중간 3.0) vs 모델 액침 설비투자. 모델 값의 근거 중 하나와 같은 출처라 독립 아님.
    r10 = _bm("immersion", rack_kw=80.0)
    rows.append({"label": "액침 1MW 블록 2.5~3.5백만 달러(중간 3.0) vs 모델 액침 설비투자 [기본값 근거와 같은 출처: 독립 아님]",
                 "model": r10["capex_eok"] / 20.0 / fx, "observed": 3.0, "tolerance": 0.30,
                 "source": "https://terrapincg.com/news/average-cost-to-build-a-data-center-in-the-usa (Terrapin 2026-08)"})
    # 11 (v4.8) Cushman & Wakefield Data Center Development Cost Guide 2026: 냉각 인프라 = 총 개발비의 12%(그린필드, p.26),
    #    총 개발비 범위 8.9~23.3백만 달러/MW(p.27, 중간 16.1) → 관측 파생값 0.12×16.1 = 1.93백만 달러/MW. Terrapin/TrueLook 과 독립 출처.
    #    경계: 미국·캐나다, 모든 냉각방식 평균(대부분 공랭), 냉각 인프라 전체(모델 경계는 냉각 시스템만, 같은 범위). 파생값이라 약한 대조.
    rows.append({"label": "공랭 냉각 설비투자: C&W 2026 총 개발비 중간 16.1백만달러/MW × 냉각 비중 12% vs 모델(백만 달러/IT MW) [파생 관측값, 독립 출처]",
                 "model": r9["capex_eok"] / 20.0 / fx, "observed": 0.12 * (8.9 + 23.3) / 2.0, "tolerance": 0.30,
                 "source": "https://southfloridaindustrialteam.com/data/Data%20Center%20Construction%20Cost%20Guide%202026.pdf (Cushman & Wakefield, Data Center Development Cost Guide 2026, p.26-27 원문 PDF 확인)"})
    # 12 (v4.8) 감사원 국내 주요 데이터센터 평균 PUE 1.76 (경향신문 2026-08-25 보도, 표본 수 기사에 없음). 모델: 공랭 신규시설 기본.
    #    경계: 국내 노후·소형 포함 평균과 모델 신규시설 설계값이라 모델에 유리하지 않은 방향(모델 PUE 가 낮음).
    rows.append({"label": "감사원 국내 주요 데이터센터 평균 PUE 1.76 vs 모델 공랭(CRAH+칠러) PUE [국내 노후·소형 포함 평균]",
                 "model": m, "observed": 1.76, "tolerance": 0.30,
                 "source": "https://www.khan.co.kr/article/202608252057015 (경향신문 2026-08-25, 감사원 추정 평균 PUE 1.76; 정부 수요전망 2024년 PUE 2.26)"})
    # ---- v4.10: 국내 개별 데이터센터 PUE 3건(같은 냉각 유형 '외기냉방 + 여름 냉동기'). 서로 다른 시설·발행처이며 기본값의 근거와 독립.
    #   모델 = 공랭+외기냉방(air_econ), 기타손실 기본 0.08. 관측값은 바꾸지 않았고 모델 입력도 기상 관측소만 시설 위치에 맞췄다(통과를 위한 조정 아님).
    # 13 KT 목동 IDC 2센터(서울 양천구): 외기도입방식, PUE 1.4(이투데이 2016-10-12, 개관 보도로 '제공'이라고만 써서 실측/설계 구분 불명).
    m13 = _bm("air_econ", rack_kw=20.0)["pue"]
    rows.append({"label": "KT 목동 IDC 2센터 PUE 1.4(외기도입방식, 2016 개관 보도; 실측/설계 불명) vs 모델 공랭+외기냉방(서울 기상)",
                 "model": m13, "observed": 1.4, "tolerance": 0.30,
                 "source": "https://www.etoday.co.kr/news/view/1396219 (이투데이 2016-10-12, KT 목동IDC 2센터: 외기도입방식, PUE 1.4)"})
    # 14 LG CNS 부산 글로벌 클라우드 데이터센터: 빌트업 외기냉방(혹서기 제외 약 8개월), 연평균 PUE 1.39(이투데이 2014-12-15; Uptime Journal 2015-09-02 는 '추정 1.39'로 표기).
    m14 = _bm("air_econ", rack_kw=20.0, station="KOR_PU_Busan-Daecheongdong.WS.471590_TMYx.2011-2025.epw")["pue"]
    rows.append({"label": "LG CNS 부산 데이터센터 연평균 PUE 1.39(외기냉방 약 8개월, 2014 보도; Uptime Journal 은 추정치로 표기) vs 모델 공랭+외기냉방(부산 대청동 기상)",
                 "model": m14, "observed": 1.39, "tolerance": 0.30,
                 "source": "https://www.etoday.co.kr/news/view/1038329 (이투데이 2014-12-15) ; https://journal.uptimeinstitute.com/lg-cns-deploys-custom-cooling-approach-in-korean-data-centers/ (Uptime Institute Journal 2015-09-02: 연평균 추정 1.39)"})
    # 15 삼성SDS 춘천 데이터센터: 외기냉방 + 한여름에만 공랭 냉동기, PUE 1.2(ZDNet Korea·iNews24 2019-09-22; 연평균 명시 없음). 춘천 EPW 가 없어 서울 기상 사용(춘천이 더 서늘하므로 모델 PUE 가 실제보다 높게 나오는 쪽, 즉 모델에 유리하지 않은 방향).
    rows.append({"label": "삼성SDS 춘천 데이터센터 PUE 1.2(외기냉방, 한여름만 냉동기, 2019 개관 보도; 연평균 명시 없음) vs 모델 공랭+외기냉방(서울 기상, 춘천이 더 서늘함)",
                 "model": m13, "observed": 1.2, "tolerance": 0.30,
                 "source": "https://zdnet.co.kr/view/?no=20190922094616 (ZDNet Korea 2019-09-22) ; https://www.inews24.com/view/1209827 (iNews24 2019-09-22, 춘천 1.2·수원 1.5·상암 1.3)"})
    return rows


# ---------------------------------------------------------------- 화면 조합
def _set_num(at, key, v):
    at.number_input(key=key).set_value(v)


def ui_cases():
    def c1(at):
        at.radio(key="dc.tmode").set_value("단일단가(수동)")
        at.run()

    def c2(at):
        at.selectbox(key="dc.rg").select("비수도권")
        at.selectbox(key="dc.sel").select("immersion")
        at.run()

    def c3(at):
        at.checkbox(key="dc.cv").check()
        _set_num(at, "dc.hm", 3.0)
        _set_num(at, "dc.ld", 5.0)
        at.run()

    def c4(at):
        at.selectbox(key="dc.pw").select("gas_turbine")
        at.checkbox(key="dc.hc").uncheck()
        at.checkbox(key="dc.rd").uncheck()
        at.run()

    def c5(at):
        at.selectbox(key="dc.ti").select("hvA_opt1")
        at.checkbox(key="dc.vat").check()
        _set_num(at, "dc.it", 5.0)
        at.run()

    def c6(at):
        at.radio(key="dc.gm").set_value("2030 NDC 전력 배출계수 전망(참고)")
        _set_num(at, "dc.rk", 20.0)
        _set_num(at, "dc.ut", 100.0)
        at.run()

    def c7(at):
        at.selectbox(key="dc.sel").select("air_chiller")
        _set_num(at, "dc.tm", 0.0)
        _set_num(at, "dc.ps", 100.0)
        at.run()

    return [c1, c2, c3, c4, c5, c6, c7]
