"""신뢰성 채점용 hooks: 저탄소 자재·CBAM 비교기(materials). 계약은 tools/reliability_score.py 머리말.

run() 은 화면(page_materials)과 같은 core.materials 함수(default_inputs → evaluate)를 쓴다.
입력은 평평한 dict: 품목별 수량(q_*), 품목별 선택 대안(sel_*), 운송·가격·CBAM 스칼라.
"""
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import materials as mt  # noqa: E402

_D = mt.defaults()
_ITEMS = [it["id"] for it in _D["items"]]
_ALTS = {it["id"]: [a["id"] for a in it["alternatives"]] for it in _D["items"]}
_YEARS = sorted(int(k) for k in _D["cbam"]["free_share_by_year"])
_SCALARS = ["concrete_km", "steel_km", "speed_kmh", "limit_min", "onsite_min", "concrete_factor", "steel_factor",
            "kets", "eu_eur", "fx", "pass_through", "export_share", "origin_paid"]


def default_inputs():
    p = mt.default_inputs()
    q = mt.quickfill(_D["quickfill"]["default_gfa_m2"], "apartment_rc", _D)       # 화면 첫 진입 상태(RC 공동주택 10,000㎡)
    d = {f"q_{i}": float(q.get(i, 0.0)) for i in _ITEMS}
    d.update({f"sel_{i}": p["selection"][i] for i in _ITEMS})
    d.update({k: float(p[k]) for k in _SCALARS})
    d["cbam_year"] = p["cbam_year"]
    d["free_share_pct"] = None            # None = 연도표 값 사용(화면 기본), 숫자 = 사용자가 고친 값(%)
    return d


def input_keys():
    return list(default_inputs())


def _page_inputs(x):
    p = mt.default_inputs()
    p["boq"] = {i: x[f"q_{i}"] for i in _ITEMS}
    p["selection"] = {i: x[f"sel_{i}"] for i in _ITEMS}
    for k in _SCALARS:
        p[k] = x[k]
    p["cbam_year"] = x["cbam_year"]
    fs = x.get("free_share_pct")
    p["free_share"] = mt.free_share_for_year(x["cbam_year"], _D) if fs is None else fs / 100.0
    return p


def run(inputs):
    p = _page_inputs(inputs)
    mt.validate_inputs(p)
    R = mt.evaluate(p)
    b, pk = R["base"], R["package"]
    mac = pk["탄소 1t 감축비용(원/tCO2e)"]
    return {
        "base_total_t": b["total_t"], "base_a13_t": b["a13_t"], "base_a4_t": b["a4_t"], "base_cost": b["cost"],
        "pkg_total_t": pk["총 내재탄소(tCO2e)"], "pkg_a13_t": pk["A1-A3(tCO2e)"], "pkg_cost": pk["총 자재비(원)"],
        "pkg_extra_cost": pk["추가비용(원)"], "pkg_reduction_pct": pk["감축률(%)"],
        "pkg_mac": 0.0 if mac is None else mac, "kets_base": b["carbon_price_cost"], "kets_pkg": pk["K-ETS 전가 추정(원)"],
        "cbam_base": b["cbam"], "cbam_pkg": pk["EU수출 CBAM(원, 참고)"], "free_share": p["free_share"],
    }


def random_inputs(rng):
    x = {}
    for i in _ITEMS:
        x[f"q_{i}"] = 0.0 if rng.random() < 0.15 else 10 ** rng.uniform(0, 6)       # 0 ~ 100만 단위(㎥·t·㎡)
        x[f"sel_{i}"] = rng.choice(_ALTS[i])
    x["concrete_km"] = rng.uniform(0, 300)
    x["steel_km"] = rng.uniform(0, 1500)
    x["speed_kmh"] = rng.uniform(5, 100)
    x["limit_min"] = rng.uniform(30, 180)         # 화면은 90/120 두 값, 코어는 임의 한계를 받는다
    x["onsite_min"] = rng.uniform(0, 180)
    x["concrete_factor"] = rng.uniform(0, 3)
    x["steel_factor"] = rng.uniform(0, 1)
    x["kets"] = rng.uniform(0, 100000)
    x["eu_eur"] = rng.uniform(0, 300)
    x["fx"] = rng.uniform(500, 3000)
    x["pass_through"] = rng.uniform(0, 1)
    x["export_share"] = rng.uniform(0, 1)
    x["origin_paid"] = rng.uniform(0, 100000)
    x["cbam_year"] = rng.choice(_YEARS)
    x["free_share_pct"] = None if rng.random() < 0.5 else rng.uniform(0, 100)
    if not any(x[f"q_{i}"] > 0 for i in _ITEMS):
        x["q_rmc24"] = 100.0
    return x


def invalid_inputs():
    base = default_inputs()
    out = []
    for k, v in (("q_rmc24", -5.0), ("speed_kmh", 0.0), ("pass_through", 1.5), ("export_share", -0.1), ("fx", 0.0),
                 ("free_share_pct", float("nan")), ("sel_rebar", "없는대안"), ("kets", float("inf"))):
        d = dict(base)
        d[k] = v
        out.append(d)
    return out


def _case(expected, key, how, **kw):
    x = default_inputs()
    x.update(kw)
    return {"inputs": x, "output_key": key, "expected": expected, "rtol": 0.01, "how": how}


def oracle_cases():
    """손계산(문서 산식, 숫자는 문서에 적힌 값을 직접 적음; core 를 부르지 않는다)."""
    # 기본 입력(벽식 평균, Roh 2018): 레미콘 24MPa 7,500 ㎥(0.75×10,000), 철근 999.2 t(0.09992×10,000)
    a13_base = 7500 * 246 / 1000 + 999.2 * 601 / 1000                      # 1,845 + 600.52(한국 전기로 철근 EPD) = 2,445.52 t
    a4 = (7500 * 30 * 0.85 + 999.2 * 100 * 0.363) / 1000                 # 191.25 + 36.27 = 227.52 t
    pkg_a13 = 7500 * 125 / 1000 + 999.2 * 601 / 1000                     # 슬래그 50% + 철근은 기준 그대로(601이 최저)
    base_cost = 7500 * 91400 + 999.2 * 914000
    extra = 7500 * (95400 - 91400)                                       # 철근은 바뀌지 않아 추가비용 없음
    cases = [
        _case(a13_base + a4, "base_total_t", "총 = Σ수량×원단위/1000 + A4(레미콘 ㎥×km×0.85 + 철근 t×km×0.363)/1000"),
        _case(pkg_a13 + a4, "pkg_total_t", "패키지(rmc24 slag50=125, rebar 기준 eaf_kr=601) A1-A3 + 같은 A4"),
        _case(base_cost, "base_cost", "자재비 = 7500×91,400 + 999.2×914,000"),
        _case(extra, "pkg_extra_cost", "추가비용 = 7500×(95,400-91,400) (철근 대안은 기준과 같음)"),
        _case(extra / (a13_base + a4 - pkg_a13 - a4), "pkg_mac", "감축비용 = 추가비용 / (기준 탄소 - 패키지 탄소)"),
        _case(a13_base * 26450 * 1.0, "kets_base", "K-ETS 전가 = A1-A3 × 26,450 × 전가율 1.0 (A4 제외)"),
    ]
    # 운송: 레미콘 100 ㎥, 50 km → 100×50×0.85/1000 = 4.25 t (철근 0)
    z = {f"q_{i}": 0.0 for i in _ITEMS}
    z1 = {k: v for k, v in z.items() if k != "q_rmc24"}
    z2 = {k: v for k, v in z.items() if k != "q_cement"}
    cases.append(_case(4.25, "base_a4_t", "A4 = 100㎥ × 50km × 0.85 / 1000", **z1, q_rmc24=100.0, concrete_km=50.0))
    # CBAM: 시멘트 100 t 기준안(815), 벤치마크 0.666, 2030년 무상할당 51.5%, EU 70€×1500(입력으로 고정), 수출 100%
    emb = 100 * 815 / 1000
    free = 0.666 * 100 * 0.515
    cases.append(_case((emb - free) * 70 * 1500, "cbam_base", "CBAM = (81.5 - 0.666×100×0.515) × (70×1500) × 1", **z2, q_cement=100.0,
                       cbam_year=2030, eu_eur=70.0, fx=1500.0))
    # CBAM: BF-BOF 철근 1,000 t(2,320 t), 벤치마크 1.364, 2026년 무상 97.5%, EU 70€×1500
    cases.append(_case((2320.0 - 1.364 * 1000 * 0.975) * 70 * 1500, "cbam_pkg", "CBAM = (2320 - 1.364×1000×0.975) × (70×1500)",
                       **{k: v for k, v in z.items() if k != "q_rebar"}, q_rebar=1000.0, sel_rebar="bfbof", eu_eur=70.0, fx=1500.0,
                       cbam_year=2026))
    return cases


def _bench(label, observed, tol, source, key, scale=1.0, meta=None, **kw):
    x = default_inputs()
    x.update({f"q_{i}": 0.0 for i in _ITEMS})
    x.update(kw)
    row = {"label": label, "model": run(x)[key] * scale, "observed": observed, "tolerance": tol, "source": source}
    row.update(meta or {"boundary": "whole building" if "공동주택" in label or "아파트" in label else "material"})
    return row


def _qbench(label, model, observed, source, meta):
    """물량 원단위 대조: 모형 값은 화면 '빠른 채우기'가 쓰는 core.materials.quickfill 결과."""
    return {"label": label, "model": model, "observed": observed, "tolerance": 0.30, "source": source, **meta}


ROH18 = "https://mdpi.com/2071-1050/10/6/1693 (Roh·Tae·Kim 2018, Sustainability 10(6):1693, doi 10.3390/su10061693)"
KIM21 = "https://mdpi.com/2071-1050/13/5/2898 (Sustainability 13(5):2898, doi 10.3390/su13052898, 생산 단계만)"
HONG10 = "https://koreascience.kr/article/JAKO201026039609506.pdf (Hong 외 2010, 한국건축시공학회 논문집 10(1):57-, Green Frame 공동주택 물량·CO2 비교, 지상부 골조 평균)"
ROH_PART_WALL = {"boundary": "concrete+rebar production only (derived from paper Tables 3 and 6)", "paper_total": 418.0,
                 "gap_reason": "물량은 같게 맞췄고(논문 Table 3) 격차는 전부 배출계수 차이: 논문 레미콘 409 kgCO2e/㎥·철근 0.438 kgCO2e/kg(논문 Table 6) 대 모형 EPD 246·0.601. 계수 기준(2018 논문 LCI 대 2019-21 EPD)이 달라 경계를 더 맞출 수 없음(v4.9 확인)",
                 "paper_share_note": "논문은 전 단계 합계 418 중 생산 단계 67.96~90.04%라고만 보고, 재료별 GWP 몫은 그림으로만 제시",
                 "compared_portion": "0.77×409.0 + 98.13×0.438 = 357.9 (직접 계산)"}
ROH_PART_FLAT = {"boundary": "concrete+rebar production only (derived from paper Tables 3 and 6)", "paper_total": 357.0,
                 "paper_share_note": "논문은 전 단계 합계 357 중 생산 단계 최대 90.04%(GWP, 무량판 타워)라고만 보고",
                 "compared_portion": "0.58×409.0 + 158.4×0.438 = 306.6 (직접 계산)"}
Q_META = {"boundary": "quantity intensity (지상부 골조; Hong은 철근+철골 합, 논문 본문 '기초 및 지하부를 제외한 지상부의 물량만' 계산, 판상형 연구 모델; Roh 2018 범위는 불명확)",
          "unit_check": "단위 문제는 아님: tonf(1,000 kgf)≈t(질량)이라 0.061 tonf/㎡=61 kg/㎡, 모형 철근 0.09992 t/㎡=99.92 kg/㎡. 면적 기준: Roh는 연면적(gross floor area) 명시, Hong은 대상 단지 연면적 9,788~10,643㎡만 표로 싣고 ㎡당 분모(연면적/전용)를 명시하지 않음. Hong은 철근+철골 합이라 철근만인 모형과 비교하면 격차가 오히려 과소평가됨. 경계를 맞출 방법이 없어 실패 그대로 둠(v4.9)"}
OPC_EPD = "https://news.nate.com/view/20260721n22993 (뉴시스 2026-07-21, 아세아시멘트 환경성적표지 보도: 1종 OPC 704, 업계 평균 754 kgCO2e/t)"
EP = "https://research.europarl.europa.eu/contents/publications/EPRS/2026/07/EPRS_BRI(2026)789377.html (Directive 2003/87/EC Art.10a(1a))"


def benchmarks():
    """공개된 실측·문헌값과 모형의 대조. 맞지 않는 항목도 그대로 둔다(기준 대안 = 각 품목 첫 대안)."""
    rows = [
        # 한국 공동주택 내재 GWP (kg/㎡). 모형은 A1-A3 + 레미콘·철근만(기준 대안: 일반 레미콘 246, 철근 BF-BOF 2320), 운송 0.
        # 같은 논문의 레미콘+철근 몫만 비교(like-for-like). 논문은 재료별 GWP 몫을 표로 주지 않아, 논문 자신의 Table 3 물량 × Table 6 계수
        # (레미콘 409 kgCO2e/㎥, 철근 0.438 kgCO2e/kg)로 생산 단계 레미콘+철근 GWP를 계산해 observed 로 쓴다(논문 보고값 아님, 직접 계산).
        _bench("[레미콘+철근 몫] 벽식 판상형: 0.77㎥×409 + 98.13kg×0.438 = 357.9 kgCO2e/㎡", 0.77 * 409.0 + 98.13 * 0.438, 0.30, ROH18, "base_a13_t",
               scale=1000.0, meta=ROH_PART_WALL, q_rmc24=0.77, q_rebar=0.09813, concrete_km=0.0, steel_km=0.0),
        _bench("[레미콘+철근 몫] 무량판 타워형: 0.58㎥×409 + 158.4kg×0.438 = 306.6 kgCO2e/㎡", 0.58 * 409.0 + 158.4 * 0.438, 0.30, ROH18, "base_a13_t",
               scale=1000.0, meta=ROH_PART_FLAT, q_rmc24=0.58, q_rebar=0.1584, concrete_km=0.0, steel_km=0.0),
        # 물량 원단위: 화면 빠른채우기(Roh 2018 평균) vs 다른 연구(Hong 외 2010, 지상부 골조: 벽식 0.614㎥/㎡·0.061 tonf/㎡, 무량판 0.561·0.068; 철근+철골 합)
        _qbench("물량: 벽식 콘크리트 0.614 ㎥/㎡ (Hong 외 2010) vs 빠른채우기 벽식", mt.quickfill(1, "apartment_rc", _D)["rmc24"], 0.614, HONG10, Q_META),
        _qbench("물량: 벽식 철근+철골 0.061 tonf/㎡ (Hong 외 2010) vs 빠른채우기 벽식 철근", mt.quickfill(1, "apartment_rc", _D)["rebar"], 0.061, HONG10, Q_META),
        _qbench("물량: 무량판 콘크리트 0.561 ㎥/㎡ (Hong 외 2010) vs 빠른채우기 무량판", mt.quickfill(1, "apartment_flat", _D)["rmc24"], 0.561, HONG10, Q_META),
        _qbench("물량: 무량판 철근+철골 0.068 tonf/㎡ (Hong 외 2010) vs 빠른채우기 무량판 철근", mt.quickfill(1, "apartment_flat", _D)["rebar"], 0.068, HONG10, Q_META),
        _bench("한국 공동주택 벽식 판상형 내재 GWP 418 kgCO2e/㎡ (레미콘 0.77㎥/㎡, 철근 98.13 kg/㎡)", 418.0, 0.30, ROH18, "base_a13_t",
               scale=1000.0, q_rmc24=0.77, q_rebar=0.09813, concrete_km=0.0, steel_km=0.0),
        _bench("한국 공동주택 무량판 타워형 내재 GWP 357 kgCO2e/㎡ (0.58㎥/㎡, 158.4 kg/㎡)", 357.0, 0.30, ROH18, "base_a13_t",
               scale=1000.0, q_rmc24=0.58, q_rebar=0.1584, concrete_km=0.0, steel_km=0.0),
        _bench("한국 아파트 APT-A(벽식) 생산단계 491 kgCO2e/㎡ vs 화면 빠른채우기 벽식(0.75㎥+0.09992t/㎡)", 491.0, 0.30, KIM21, "base_a13_t",
               scale=1000.0, q_rmc24=0.75, q_rebar=0.09992, concrete_km=0.0, steel_km=0.0),
        _bench("한국 아파트 APT-B(보-기둥) 생산단계 474 kgCO2e/㎡ vs 빠른채우기", 474.0, 0.30, KIM21, "base_a13_t",
               scale=1000.0, q_rmc24=0.75, q_rebar=0.09992, concrete_km=0.0, steel_km=0.0),
        _bench("한국 아파트 APT-C(무량판) 생산단계 510 kgCO2e/㎡ vs 빠른채우기", 510.0, 0.30, KIM21, "base_a13_t",
               scale=1000.0, q_rmc24=0.75, q_rebar=0.09992, concrete_km=0.0, steel_km=0.0),
        # 한국 EPD 인증 철근 평균 481 kgCO2e/t (2024-10, 현대제철 보도: 자사 451). 모형의 전기로 철근(국제 평균 700)과 대조.
        _bench("한국 EPD 인증 철근 평균 0.481 kgCO2e/kg vs 모형 전기로 철근(worldsteel 국제 평균 0.70)", 481.0, 0.30,
               "https://www.hyundaimotorgroup.com/ko/news/CONT0000000000165912 (현대제철 보도, 2024-10 기준 환경성적표지 인증 철근 평균)",
               "pkg_a13_t", scale=1000.0, q_rebar=1.0, sel_rebar="eaf", concrete_km=0.0, steel_km=0.0),
        _bench("한국 EPD 인증 철근 평균 0.481 kgCO2e/kg vs v4.7 기준 철근(대한제강 EPD 0.601)", 481.0, 0.30,
               "https://www.hyundaimotorgroup.com/ko/news/CONT0000000000165912 (현대제철 보도, 2024-10 기준 환경성적표지 인증 철근 평균)",
               "base_a13_t", scale=1000.0, q_rebar=1.0, concrete_km=0.0, steel_km=0.0),
        _bench("현대제철 철근 EPD 0.451 kgCO2e/kg vs v4.7 기준 철근(0.601)", 451.0, 0.30,
               "https://www.hyundaimotorgroup.com/ko/news/CONT0000000000165912 (현대제철 보도, 2024-10 기준)",
               "base_a13_t", scale=1000.0, q_rebar=1.0, concrete_km=0.0, steel_km=0.0),
        # v4.10: 독립 논문(Wang·Tae 2025, EPD 인증 한국 자재 기준 56개 공동주택 평균 A1-A3). 논문 값은 전 자재(레미콘·철근 외 포함) 합이라
        # 모형(레미콘+철근)은 하한에 가깝다. 물량은 논문 Table 7(레미콘 2184.72 kg/㎡, 철근 63.64 kg/㎡), 밀도 2.35 t/㎥는 모형 가정.
        # 같은 논문의 LCI DB 기준 477 kgCO2e/㎡는 배출계수 체계가 모형(EPD)과 달라 비교하지 않았다(note 참조).
        _bench("한국 공동주택 56개 평균 기준건물 EPD 자재 A1-A3 296 kgCO2e/㎡ (Wang·Tae 2025) vs 모형(레미콘 2184.72 kg/㎡, 철근 63.64 kg/㎡)", 296.0, 0.30,
               "https://mdpi.com/2076-3417/15/12/6533 (Wang·Tae 2025, Appl. Sci. 15(12):6533, doi 10.3390/app15126533, Section 6.1)",
               "base_a13_t", scale=1000.0, q_rmc24=2184.72 / 2350.0, q_rebar=0.06364, concrete_km=0.0, steel_km=0.0,
               meta={"boundary": "concrete+rebar subset of all-material A1-A3 (EPD average products)",
                     "note": "같은 논문의 LCI DB 기준 기준건물 477 kgCO2e/㎡는 EPD 계수가 아니라 비교에서 제외(같은 출처 분할 방지); 논문 값에는 다른 자재가 포함돼 모형은 과소 방향"}),
        _bench("한국 EPD 인증 형강 평균 1.76 kgCO2e/kg (현대제철 보도) vs 모형 형강 기준(v4.10: 한국 EPD 평균 1.76)", 1760.0, 0.30,
               "https://www.hyundaimotorgroup.com/ko/news/CONT0000000000165912 (현대제철 보도, 검색 요약으로만 확인)",
               "base_a13_t", scale=1000.0, q_section=1.0, concrete_km=0.0, steel_km=0.0),
        _bench("현대제철 H형강 EPD 0.555 kgCO2e/kg vs 모형 형강 전기로 국제평균 0.70", 555.0, 0.30,
               "https://www.hyundaimotorgroup.com/ko/news/CONT0000000000165912 (현대제철 보도, 검색 요약으로만 확인)",
               "pkg_a13_t", scale=1000.0, q_section=1.0, sel_section="eaf", concrete_km=0.0, steel_km=0.0),
        _bench("한국 시멘트 산업 톤당 배출 720 kg (2022, 시멘트 산업 보도; 집계 주체 미명시, 블렌디드 포함 평균) vs OPC 815", 720.0, 0.30,
               "https://v.daum.net/v/20240711160310433 (시멘트 산업 탄소중립 보도 2024-07-11)", "base_a13_t",
               scale=1000.0, q_cement=1.0, concrete_km=0.0, steel_km=0.0),
        # v4.9 추가(독립 자료, 같은 경계: 시멘트 1종 A1-A3 kgCO2e/t). 모형 OPC 0.815는 2011 세계 평균 인용값이고, 관측은 한국 업계 평균 EPD 754.
        _bench("한국 시멘트 업계 평균 1종 OPC 환경성적표지 754 kgCO2e/t (아세아시멘트 보도 2026-07) vs 모형 OPC 815(2011 세계 평균 인용)", 754.0, 0.30,
               OPC_EPD, "base_a13_t", scale=1000.0, q_cement=1.0, concrete_km=0.0, steel_km=0.0,
               meta={"boundary": "material (cement 1종 OPC, 업계 평균 EPD, 2차 보도)"}),
        _bench("NRMCA 2014 업계 평균 EPD, 2,501~3,000 psi 레미콘 337 kgCO2e/㎥ vs 24MPa 일반 246", 337.0, 0.30,
               "https://www.buildinggreen.com/newsbrief/industry-average-impacts-concrete-revealed-epd", "base_a13_t",
               scale=1000.0, q_rmc24=1.0, concrete_km=0.0, steel_km=0.0),
        _bench("NRMCA 2014 같은 EPD, 플라이애시 30~39% 265 kgCO2e/㎥ vs 슬래그 30% 대체 186 (대체재 종류 다름)", 265.0, 0.30,
               "https://www.buildinggreen.com/newsbrief/industry-average-impacts-concrete-revealed-epd", "pkg_a13_t",
               scale=1000.0, q_rmc24=1.0, sel_rmc24="slag30", concrete_km=0.0, steel_km=0.0),
        _bench("CBAM 무상할당 잔존 2027년 95% (CBAM 계수 5%)", 0.95, 0.01, EP, "free_share", q_rmc24=1.0, cbam_year=2027),
        _bench("CBAM 무상할당 잔존 2030년 51.5% (CBAM 계수 48.5%)", 0.515, 0.01, EP, "free_share", q_rmc24=1.0, cbam_year=2030),
        _bench("CBAM 무상할당 잔존 2033년 14% (CBAM 계수 86%)", 0.14, 0.01, EP, "free_share", q_rmc24=1.0, cbam_year=2033),
    ]
    return rows


def ui_cases():
    def set_num(at, key, v):
        at.number_input(key=key).set_value(v)

    def c1(at):                                  # 먼 공장·낮은 속도 → 운반시간 경고
        set_num(at, "mat.ckm", 200.0)
        set_num(at, "mat.spd", 10.0)
        at.run()
        assert at.warning

    def c2(at):                                  # 업무 철골 채우기
        at.button(key="mat.qf1").click()
        at.run()

    def c3(at):                                  # 패키지: 철근 BF-BOF, 시멘트 슬래그시멘트
        at.selectbox(key="mat.sel.rebar").set_value("bfbof")
        at.selectbox(key="mat.sel.cement").set_value("slagcem")
        at.run()

    def c4(at):                                  # CBAM 2033, 수출 50%
        at.selectbox(key="mat.cbam_year").set_value(2033)
        at.run()
        set_num(at, "mat.exp", 50.0)
        at.run()

    def c5(at):                                  # K-ETS 가격·전가율
        set_num(at, "mat.kets", 5000.0)
        set_num(at, "mat.pt", 50.0)
        at.run()

    def c6(at):                                  # 외기 25℃ 미만(120분)
        at.selectbox(key="mat.temp").select_index(1)
        at.run()

    def c7(at):                                  # EU 가격·환율·기납부 탄소가격, 철강 운송
        set_num(at, "mat.eu", 120.0)
        set_num(at, "mat.fx", 1400.0)
        set_num(at, "mat.paid", 20000.0)
        set_num(at, "mat.skm", 400.0)
        at.run()

    return [c1, c2, c3, c4, c5, c6, c7]
