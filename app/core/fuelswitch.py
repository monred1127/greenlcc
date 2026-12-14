"""에너지비용 충격·연료전환 LCC 스크리닝 (Streamlit 의존 없음).

산식
  난방/냉방/급탕 부하 L_s [kWh_th/yr] = 원단위(kWh_th/㎡·yr) × 연면적 (냉방은 시나리오 냉방부하 배수 적용)
  연료 사용량 = Σ_s L_s / 효율(COP)         (하이브리드: 난방부하의 share 만큼은 2번째 열원)
  연 에너지비 = Σ_연료 사용량 × 단가 × 시나리오 가격배수
  설비용량 kW = 연면적 × 피크부하(W/㎡) / 1000,  capex = 용량 × 원/kW,  보조금 = 보조금률×capex + 정액 (대상 설비만)
  PV(에너지) = 1년차 비용 × economics.annuity_factor(할인율, 에너지상승률, N)   (연말 현금흐름)
  교체: 신설비는 t=0 설치, 수명 L마다 교체(명목 capex×(1+물가)^t), 현재설비는 잔여수명 후 교체
  잔존가치: 마지막 설치설비의 잔여수명 비율 × 설치비, 분석기간 말 차감
  냉매 누설 탄소 [tCO2e/yr] = 용량 kW × 충전량(kg/kW) × 연 누설률 × GWP / 1000
  운영 탄소 = Σ 연료 사용량 × 배출계수 (factors.json KR 우선)
  LCC = capex(순) + PV(에너지+유지) + PV(교체) - PV(잔존) ; 탄소비용 포함 LCC = LCC + PV(탄소가격×배출)
  단순회수기간 = 후보 순 capex / (현재설비 연 운영비 - 후보 연 운영비)
값은 data/fuelswitch_defaults.json 의 편집 가능한 예시이며, 투자·설계 의사결정 자문이 아닙니다.
"""
import copy
import math
import os
from functools import lru_cache

import numpy as np

from . import db, economics, tariff, weather

FUELS = ("gas", "elec", "district")
SERVICES = ("heat", "cool", "dhw")
MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

# v4.4 변경 요약 (자세한 내용·출처는 docs/fuelswitch_lcc.md, data/fuelswitch/prices_v44.json)
#  - price_mode="tariff": 전기(주택용 누진제 / 일반용(갑)Ⅰ 기본요금+계절별, core/tariff.py·tariffs.json), 도시가스(서울 MJ 단가),
#    지역난방(기본요금 원/㎡·월 + 사용요금 원/Mcal 계절별)을 월별 사용량으로 계산. "flat" 이면 기존 단일 평균 단가(원/kWh).
#  - 부하는 서울 EPW 월별 HDD/CDD(난방·냉방), 급탕은 급수온도 근사 가중으로 12개월 배분.
#  - cop_mode="monthly": 월평균 외기온 기반 COP(공기열: 7/-7℃ 정격점 선형보간+제상 감소, 지열: ±5% 이내). "seasonal" 이면 기존 계절 COP.
#  - 시설부담금(계약전력 증설), 냉매 GWP 기준(AR4/AR5/AR6), 불확실성(민감도·몬테카를로).


def _flatten(o):
    """v4.8: JSON 에서 출처가 다른 값을 따로 묶기 위한 '@그룹' 키(예: "@fin": {값..., "source": ...})를
    읽을 때 부모 사전에 합친다(그룹 안의 source/note 는 버림). 코드가 보는 구조는 이전과 같다."""
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if isinstance(k, str) and k.startswith("@") and isinstance(v, dict):
                for kk, vv in v.items():
                    if str(kk).lower() not in ("source", "note", "_note", "sources"):
                        out[kk] = _flatten(vv)
            else:
                out[k] = _flatten(v)
        return out
    if isinstance(o, list):
        return [_flatten(v) for v in o]
    return o


@lru_cache(maxsize=None)
def _flat_cached(name):
    return _flatten(db._load(name))


def defaults():
    return copy.deepcopy(_flat_cached("fuelswitch_defaults.json"))


# 내부 읽기 전용 접근자: db.load 는 호출마다 deepcopy 하므로(몬테카를로에서 호출당 수 ms) 캐시된 원본을 직접 읽는다. 수정 금지.
def _D():
    return _flat_cached("fuelswitch_defaults.json")


def _tariff_kr():
    return db._load("tariffs.json")["KR"]["electricity"]


def v44():
    """v4.4 실요금·냉매·곡선 데이터 (출처 포함)."""
    return copy.deepcopy(_flat_cached("fuelswitch/prices_v44.json"))


def _V():
    return _flat_cached("fuelswitch/prices_v44.json")


@lru_cache(maxsize=8)
def _climate_cached(path):
    wx = weather.load(path)
    base_h, base_c = _V()["climate"]["hdd_base"], _V()["climate"]["cdd_base"]
    t = wx.tdb
    tm = [float(x) for x in wx.monthly_mean(t)]
    hdd = [float(x) for x in np.bincount(weather.MONTH_OF_HOUR, weights=np.clip(base_h - t, 0, None), minlength=12) / 24.0]
    cdd = [float(x) for x in np.bincount(weather.MONTH_OF_HOUR, weights=np.clip(t - base_c, 0, None), minlength=12) / 24.0]
    return {"tm": tm, "hdd": hdd, "cdd": cdd, "source": f"EPW {os.path.basename(path)} (HDD{base_h:g}/CDD{base_c:g})"}


def climate_monthly(epw_path=None):
    """월별 평균 외기온(℃)·HDD·CDD. EPW(기본 서울)에서 계산, 실패하면 예시 월평균기온 근사."""
    V = _V()["climate"]
    try:
        path = epw_path or os.path.join(db.WEATHER_DIR, V["weather_file"])
        return copy.deepcopy(_climate_cached(path))
    except Exception:
        tm = list(V["fallback_month_mean_t"])
        return {"tm": tm, "hdd": [max(0.0, V["hdd_base"] - x) * d for x, d in zip(tm, MONTH_DAYS)],
                "cdd": [max(0.0, x - V["cdd_base"]) * d for x, d in zip(tm, MONTH_DAYS)],
                "source": "예시 월평균기온 근사(EPW 읽기 실패)"}


def _norm(a):
    a = np.clip(np.asarray(a, float), 0, None)
    s = a.sum()
    return (a / s).tolist() if s > 0 else (np.array(MONTH_DAYS) / 365.0).tolist()


def month_weights(clim):
    """연 부하를 12개월로 나누는 비율(합 1). 난방∝HDD, 냉방∝CDD, 급탕∝일수×(45℃-급수온도), 급수온도≈0.5×(월평균+연평균)."""
    C = _V()["climate"]
    tm = np.asarray(clim["tm"], float)
    tmains = C["dhw_mains_blend"] * tm + (1.0 - C["dhw_mains_blend"]) * tm.mean()
    dhw = np.array(MONTH_DAYS) * np.clip(C["dhw_supply_c"] - tmains, C["dhw_min_dt_k"], None)
    return {"heat": _norm(clim["hdd"]), "cool": _norm(clim["cdd"]), "dhw": _norm(dhw)}


def weights_from_monthly(monthly):
    """월별 부하 배열(kWh/월) → 비율. GreenLCC 기준안 해석 결과 연결에 사용."""
    return _norm(monthly)


@lru_cache(maxsize=1)
def _emission_cached():
    d = _D()["emission_fallback"]
    ef = {"elec": d["elec"], "gas": d["gas"], "district": d["district"]["value"]}
    try:
        k = db._load("factors.json")["co2"]["KR"]
        ef = {"elec": k.get("electricity", ef["elec"]), "gas": k.get("gas", ef["gas"]),
              "district": k.get("district_heat", ef["district"])}
    except Exception:
        pass
    # 요금·보일러 효율은 총발열량(HHV) 기준이고 배출계수(IPCC 56.1 kg/GJ x 3.6 = 0.202)는 순발열량(LHV) 기준이므로
    # 가스 kWh(HHV)에 맞게 NCV/GCV 로 환산한다(v4.7, 약 -9.6%).
    hv = _V()["gas"]["heating_value"]
    ef["gas"] = ef["gas"] * hv["ncv_mj_per_nm3"] / hv["gcv_mj_per_nm3"]
    return ef


def emission_factors():
    """연료별 배출계수 kgCO2e/kWh. factors.json(KR) 우선, 없으면 JSON 예비값."""
    return dict(_emission_cached())


def default_inputs(building_type="apartment"):
    D = _D()
    V = _V()
    bt = D["building_types"][building_type]
    e = D["economics"]
    clim = climate_monthly()
    systems = copy.deepcopy(D["systems"])
    for s in systems:
        if s["refrigerant"] in V["gwp"]:
            s["gwp"] = V["gwp"][s["refrigerant"]][V["gwp"]["default_basis"]]
    dflt = D["defaults"]
    return {
        "building_type": building_type, "area": float(dflt["area_m2"]),
        "price_mode": "tariff", "cop_mode": "monthly", "gwp_basis": V["gwp"]["default_basis"],
        "elec_tariff_key": V["elec_tariff"]["apartment"] if building_type == "apartment" else V["elec_tariff"]["default_nonres"],
        "include_vat": True, "district_season": "seasonal",
        "gross_area_per_hh": V["elec_tariff"]["gross_area_per_household_m2"],
        "non_hvac_kwh_hh_month": V["elec_tariff"]["non_hvac_kwh_per_household_month"],
        "facility_won_per_kw": V["facility_charge"]["won_per_kw"],
        "climate": clim, "weights": month_weights(clim), "load_source": "예시 원단위",
        "cop_scale": 1.0, "capex_scale": 1.0, "leak_scale": 1.0, "price_mult": {"gas": 1.0, "elec": 1.0, "district": 1.0},
        "loads": {"heat": bt["heat"], "cool": bt["cool"], "dhw": bt["dhw"]},
        "peak_w_m2": bt["peak_w_m2"],
        "current": dflt["current"], "candidates": [c for c in dflt["candidates"] if c != dflt["current"]],
        "years": e["years"], "discount": e["discount"], "infl": e["infl"], "energy_esc": e["energy_esc"],
        "carbon_price": e["carbon_price"], "carbon_esc": e["carbon_esc"],
        "current_remaining_life": e["current_remaining_life"],
        "subsidy_pct": 0.0, "subsidy_won": 0.0,
        "prices": {k: v["won_per_kwh"] for k, v in D["prices"].items()},
        "systems": systems,
        "scenarios": copy.deepcopy(D["scenarios"]),
    }


def get_system(p, sid):
    for s in p["systems"]:
        if s["id"] == sid:
            return s
    raise KeyError(sid)


def capacity_kw(p):
    return p["area"] * p["peak_w_m2"] / 1000.0


def loads_kwh(p, cooling_mult=1.0):
    a = p["area"]
    return {"heat": p["loads"]["heat"] * a, "cool": p["loads"]["cool"] * a * cooling_mult, "dhw": p["loads"]["dhw"] * a}


def energy_by_fuel(sysd, loads, p=None):
    """설비가 부하를 처리하는 데 쓰는 연료별 연간 사용량(kWh/yr, 계절 COP 기준). 전기=전력, 가스=연료열량, 지역난방=열.
    p 를 주면 COP 배수(cop_scale)를 monthly_cops(계절 모드)와 같이 적용한다."""
    sc = (lambda fuel, eff: _scale_eff(p, fuel, eff)) if p is not None else (lambda fuel, eff: eff)
    out = {f: 0.0 for f in FUELS}
    s2 = _share(sysd)
    out[sysd["heat_fuel"]] += loads["heat"] * (1 - s2) / sc(sysd["heat_fuel"], sysd["heat_eff"])
    if s2 > 0:
        out[sysd["hybrid_fuel"]] += loads["heat"] * s2 / sc(sysd["hybrid_fuel"], sysd["hybrid_eff"])
    out[sysd["dhw_fuel"]] += loads["dhw"] / sc(sysd["dhw_fuel"], sysd["dhw_eff"])
    out[sysd["cool_fuel"]] += loads["cool"] / sc(sysd["cool_fuel"], sysd["cool_eff"])
    return out


def refrigerant_leak_t(sysd, kw):
    """연간 냉매 누설 탄소 tCO2e/yr."""
    return kw * sysd["charge_kg_per_kw"] * sysd["leak_pct"] / 100.0 * sysd["gwp"] / 1000.0


def apply_gwp_basis(p, basis):
    """냉매 GWP를 IPCC 평가보고서 기준(ar4/ar5/ar6)으로 설정 (표에 없는 냉매는 그대로)."""
    G = _V()["gwp"]
    p["gwp_basis"] = basis
    for s in p["systems"]:
        if s["refrigerant"] in G:
            s["gwp"] = G[s["refrigerant"]][basis]
    return p


# ---------------------------------------------------------------- 월별 COP
def ashp_cop(T, c=None):
    """공기열 히트펌프 난방 COP(월평균 외기온 T℃): 7℃/-7℃ 정격점 선형보간·외삽, 5℃ 미만 제상 감소계수."""
    c = c or _V()["cop_curves"]["ashp"]
    cop = c["cop_lo"] + (c["cop_hi"] - c["cop_lo"]) * (T - c["t_lo"]) / (c["t_hi"] - c["t_lo"])
    cop = min(max(cop, c["cop_min"]), c["cop_max"])
    return cop * (c["defrost_factor"] if T < c["defrost_below"] else 1.0)


def gshp_factor(T):
    g = _V()["cop_curves"]["gshp"]
    return min(max(1 + g["slope_per_k"] * (T - g["t_ref"]), g["clip"][0]), g["clip"][1])


def chiller_factor(T):
    C = _V()["cop_curves"]
    return min(max(1 + C["cool_slope_per_k"] * (C["cool_t_ref"] - T), C["cool_clip"][0]), C["cool_clip"][1])


def _share(sysd):
    """보조열원 난방분담 0~1 (None/NaN 안전)."""
    try:
        v = float(sysd.get("hybrid_share", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return min(1.0, max(0.0, v)) if v == v else 0.0


def _scale_eff(p, fuel, eff):
    return eff * p.get("cop_scale", 1.0) if (fuel == "elec" and eff > 1.5) else eff


def _seasonal_norm(shape, load_w, eff):
    """모양(shape)을 부하가중 조화평균(=계절 COP)이 eff가 되도록 정규화."""
    s, w = np.asarray(shape, float), np.asarray(load_w, float)
    if w.sum() <= 0:
        return [eff] * 12
    scop = w.sum() / (w / s).sum()
    return (s * eff / scop).tolist()


def monthly_cops(p, sysd):
    """월별 COP/효율. cop_mode='seasonal' 이면 모두 상수(기존 방식). 반환: heat, hyb, dhw, cool 각 12개."""
    tm, W = p["climate"]["tm"], p["weights"]
    mode, model = p.get("cop_mode", "monthly"), sysd.get("cop_model")
    heat = [_scale_eff(p, sysd["heat_fuel"], sysd["heat_eff"])] * 12
    hyb = [_scale_eff(p, sysd["hybrid_fuel"], sysd["hybrid_eff"])] * 12
    dhw = [_scale_eff(p, sysd["dhw_fuel"], sysd["dhw_eff"])] * 12
    cool = [_scale_eff(p, sysd["cool_fuel"], sysd["cool_eff"])] * 12
    if mode != "monthly":
        return {"heat": heat, "hyb": hyb, "dhw": dhw, "cool": cool}
    shape = [ashp_cop(t) for t in tm] if model == "ashp" else ([gshp_factor(t) for t in tm] if model == "gshp" else None)
    if shape is not None:
        if sysd["heat_fuel"] == "elec":
            # 입력 난방 COP(heat_eff)가 부하가중 계절 COP가 되도록 곡선 모양만 쓴다(공기열 v4.5, 지열 v4.6; hybrid·급탕·냉방과 동일)
            heat = _seasonal_norm(shape, W["heat"], heat[0])
        if sysd["hybrid_fuel"] == "elec" and _share(sysd) > 0:
            hyb = _seasonal_norm(shape, W["heat"], hyb[0])
        if sysd["dhw_fuel"] == "elec":
            dhw = _seasonal_norm(shape, W["dhw"], dhw[0])
    if sysd["cool_fuel"] == "elec":
        cshape = [1.0] * 12 if model == "gshp" else [chiller_factor(t) for t in tm]
        cool = _seasonal_norm(cshape, W["cool"], cool[0])
    return {"heat": heat, "hyb": hyb, "dhw": dhw, "cool": cool}


def energy_monthly(p, sysd, loads):
    """월별 연료 사용량 {fuel: [12]} (kWh). loads: 연간 열부하 {heat,cool,dhw} kWh_th."""
    W, C = p["weights"], monthly_cops(p, sysd)
    s2 = _share(sysd)
    out = {f: [0.0] * 12 for f in FUELS}
    for m in range(12):
        h = loads["heat"] * W["heat"][m]
        out[sysd["heat_fuel"]][m] += h * (1 - s2) / C["heat"][m]
        if s2 > 0:
            out[sysd["hybrid_fuel"]][m] += h * s2 / C["hyb"][m]
        out[sysd["dhw_fuel"]][m] += loads["dhw"] * W["dhw"][m] / C["dhw"][m]
        out[sysd["cool_fuel"]][m] += loads["cool"] * W["cool"][m] / C["cool"][m]
    return out


def seasonal_cop(p, sysd, service="heat"):
    """연간 부하가중 계절 COP(월별 모델의 결과)."""
    C = monthly_cops(p, sysd)
    key = {"heat": "heat", "dhw": "dhw", "cool": "cool"}[service]
    w = np.asarray(p["weights"][service], float)
    return float(w.sum() / (w / np.asarray(C[key])).sum())


def _ashp_design_cop(p, eff):
    """공기열 설계점(-7℃) 난방 COP: 곡선 모양을 부하가중 계절 COP=eff 로 정규화한 값(제상 포함)."""
    shape = [ashp_cop(t) for t in p["climate"]["tm"]]
    w = np.asarray(p["weights"]["heat"], float)
    scop = w.sum() / (w / np.asarray(shape)).sum() if w.sum() > 0 else eff
    return ashp_cop(_V()["cop_curves"]["ashp"]["t_lo"]) * eff / scop


def elec_peak_kw(p, sysd):
    """설비의 전기 피크(kW) 근사: 난방(전기식이면 열용량÷설계 COP: 공기열은 -7℃ 설계점, 제상 반영; 보조열원 전기분은 합산)과 냉방(열용량÷냉방 COP) 중 큰 값."""
    kw = capacity_kw(p)
    monthly = p.get("cop_mode", "monthly") == "monthly"
    model = sysd.get("cop_model") if monthly else None
    s2 = _share(sysd)
    heat_kw = 0.0
    if sysd["heat_fuel"] == "elec":
        cd = _ashp_design_cop(p, _scale_eff(p, "elec", sysd["heat_eff"])) if model == "ashp" else \
            sysd["heat_eff"] * (_V()["cop_curves"]["gshp"]["clip"][0] if model == "gshp" else 1.0) * (p.get("cop_scale", 1.0) if sysd["heat_eff"] > 1.5 else 1.0)
        heat_kw += kw * (1 - s2) / cd
    if s2 > 0 and sysd["hybrid_fuel"] == "elec":
        cd = _ashp_design_cop(p, _scale_eff(p, "elec", sysd["hybrid_eff"])) if model == "ashp" else _scale_eff(p, "elec", sysd["hybrid_eff"])
        heat_kw += kw * s2 / cd
    cool_kw = kw * _V()["facility_charge"]["peak_cool_ratio"] / _scale_eff(p, "elec", sysd["cool_eff"]) if sysd["cool_fuel"] == "elec" else 0.0
    return max(heat_kw, cool_kw)


# ---------------------------------------------------------------- 요금 계산
def households(p):
    return max(1, int(p["area"] / max(p.get("gross_area_per_hh", 100.0), 1.0) + 0.5))   # 반올림(0.5 올림: 은행가 반올림이면 250㎡->2, 350㎡->4)


def _resi(p):
    return p.get("building_type") == "apartment"


def elec_bill(p, elec_m, peak_kw):
    """전기 증분요금(원/년): 설비 전력(월별 kWh) 추가로 늘어나는 요금. 세금(기금 2.7%, 부가세 10%) 포함.
    주택용 누진제: 세대별 월 사용량(비냉난방 기본부하 + 설비분/세대수)로 누진 구간 적용 후 (기본부하만일 때와의) 차이.
    일반용(갑): 전력량요금(계절별 + 기후환경·연료비조정) + 기본요금(설비 전기 피크 kW × 원/kW·월 × 12)."""
    t = _tariff_kr()[p["elec_tariff_key"]]
    mult = 1 + t["taxes"]["power_fund"] + (t["taxes"]["vat"] if p.get("include_vat", True) else 0.0)
    if t["type"] == "kr_residential":
        hh = households(p)
        base = p["non_hvac_kwh_hh_month"]
        tot = sum(tariff.kr_resi_month(t, base + elec_m[m] / hh, m) - tariff.kr_resi_month(t, base, m) for m in range(12)) * hh
        return tot * mult
    add = sum(t.get("adders_per_kwh", {}).values())
    season = {mm: s for s, ms in t["seasons"].items() for mm in ms}
    energy = sum(elec_m[m] * (t["energy"][season[m + 1]] + add) for m in range(12))
    return (energy + t["basic_per_kw_month"] * peak_kw * 12) * mult


def gas_bill(p, gas_m):
    g = _V()["gas"]["residential" if _resi(p) else "commercial"]
    q = sum(gas_m)
    if q <= 0:
        return 0.0
    fixed = g["fixed_month"] * 12 * (households(p) if _resi(p) else 1)
    return (q * _V()["gas"]["mj_per_kwh"] * g["per_mj"] + fixed) * (1 + (g["vat"] if p.get("include_vat", True) else 0.0))


def district_bill(p, dh_m):
    D = _V()["district"]
    if sum(dh_m) <= 0:
        return 0.0
    vat = 1 + (D["residential"]["vat"] if p.get("include_vat", True) else 0.0)
    if not _resi(p):
        return sum(dh_m) * D["commercial_won_per_kwh"] * vat
    r = D["residential"]
    rates = r["usage_won_per_mcal"]
    cost = 0.0
    for m in range(12):
        mm = m + 1
        if p.get("district_season", "seasonal") == "seasonal":
            k = "winter" if mm in r["season_months"]["winter"] else ("summer" if mm in r["season_months"]["summer"] else "spring_fall")
        else:
            k = "flat"
        cost += dh_m[m] / r["kwh_per_mcal"] * rates[k]
    return (cost + r["basic_won_per_m2_month"] * p["area"] * 12) * vat


def fuel_bills(p, sysd, en_m, peak_kw=None):
    """연료별 연간 요금(원, 가격배수 1). flat 모드는 기존 평균 단가×사용량."""
    if p.get("price_mode", "tariff") == "flat":
        return {f: sum(en_m[f]) * p["prices"][f] for f in FUELS}
    return {"elec": elec_bill(p, en_m["elec"], elec_peak_kw(p, sysd) if peak_kw is None else peak_kw) if sum(en_m["elec"]) > 0 else 0.0,
            "gas": gas_bill(p, en_m["gas"]), "district": district_bill(p, en_m["district"])}


def effective_prices(p, sysd, loads):
    """참고: 설비별 연료 평균 실효단가(원/kWh) = 요금 ÷ 사용량."""
    en_m = energy_monthly(p, sysd, loads)
    b = fuel_bills(p, sysd, en_m)
    return {f: (b[f] / sum(en_m[f]) if sum(en_m[f]) > 0 else None) for f in FUELS}


def asset_pv(capex, life, years, first_year, rate, infl):
    """교체비 PV, 잔존가치 PV.
    first_year: 첫 (재)설치 연도. 0이면 t=0 설치(초기비용은 별도 계상), 현재설비는 잔여수명.
    교체비는 설치 시점 명목가(capex×(1+infl)^t), 잔존가치는 마지막 설치설비의 잔여수명 비율."""
    life = max(1, int(life))
    pv_repl = 0.0
    y = int(first_year)
    last = y - life if y > 0 else 0  # 마지막 설치 연도 (현재설비는 과거에 설치된 것으로 환산)
    while y < years:
        if y > 0:
            pv_repl += capex * (1 + infl) ** y / (1 + rate) ** y
        last = y
        y += life
    frac = min(1.0, max(0.0, (last + life - years) / life))      # 잔여수명 비율 0~1 (잔여수명>수명 같은 비현실 입력에도 설치비를 넘지 않음)
    resid = capex * (1 + infl) ** max(last, 0) * frac
    return pv_repl, resid / (1 + rate) ** years


def subsidy_amount(p, sysd, capex):
    if not sysd.get("subsidy_eligible"):
        return 0.0
    return min(capex, capex * p.get("subsidy_pct", 0.0) / 100.0 + p.get("subsidy_won", 0.0))


def _validate(p, sysd):
    """도메인 밖 입력은 ZeroDivisionError/무의미한 값 대신 명확한 ValueError."""
    for k in ("area", "peak_w_m2", "years", "discount", "infl", "energy_esc", "carbon_price", "carbon_esc", "capex_scale", "cop_scale", "leak_scale"):
        v = p.get(k, 1.0)
        if v is None or not math.isfinite(float(v)):
            raise ValueError(f"{k} 가 유한한 숫자가 아닙니다.")
    if not all(math.isfinite(float(v)) for v in p["loads"].values()):
        raise ValueError("열부하 원단위가 유한한 숫자가 아닙니다.")
    for k in ("gross_area_per_hh", "non_hvac_kwh_hh_month", "facility_won_per_kw", "subsidy_pct", "subsidy_won"):
        v = p.get(k, 0.0)
        if v is None or not math.isfinite(float(v)):
            raise ValueError(f"{k} 가 유한한 숫자가 아닙니다.")
        if float(v) < 0:
            raise ValueError(f"{k} 는 음수일 수 없습니다.")
    if p.get("price_mode", "tariff") == "flat":
        for f, v in p["prices"].items():
            if v is None or not math.isfinite(float(v)) or float(v) < 0:
                raise ValueError(f"단가({f})는 유한한 0 이상의 수여야 합니다.")
    for k in ("infl", "energy_esc", "carbon_esc"):
        if float(p[k]) < -1.0:
            raise ValueError(f"{k} 는 -100% 이상이어야 합니다.")
    if float(p["carbon_price"]) < 0:
        raise ValueError("탄소가격은 음수일 수 없습니다.")
    if int(p["years"]) < 1:
        raise ValueError("분석기간은 1년 이상이어야 합니다.")
    if p["discount"] <= -1.0:
        raise ValueError("할인율은 -100%보다 커야 합니다.")
    if p["area"] < 0 or p["peak_w_m2"] < 0:
        raise ValueError("연면적·피크부하는 음수일 수 없습니다.")
    if min(p["loads"].values()) < 0:
        raise ValueError("열부하 원단위는 음수일 수 없습니다.")
    if p.get("cop_scale", 1.0) <= 0 or p.get("capex_scale", 1.0) < 0 or p.get("leak_scale", 1.0) < 0:
        raise ValueError("COP 배수는 0보다 커야 하고 설치비·누설 배수는 음수일 수 없습니다.")
    for k in ("heat_eff", "dhw_eff", "cool_eff") + (("hybrid_eff",) if _share(sysd) > 0 else ()):
        if not sysd[k] > 0:
            raise ValueError(f"{sysd['id']}: {k} 는 0보다 커야 합니다.")


def evaluate(p, sid, scen, role="candidate"):
    """한 설비 × 한 시나리오 평가. scen: {gas, elec, district, cooling_load}. role: 'current'(이미 설치) / 'candidate'(t=0 교체)."""
    sysd = get_system(p, sid)
    _validate(p, sysd)
    n, r, g = int(p["years"]), p["discount"], p["infl"]
    kw = capacity_kw(p)
    L = loads_kwh(p, scen.get("cooling_load", 1.0))
    en_m = energy_monthly(p, sysd, L)
    en = {f: float(sum(en_m[f])) for f in FUELS}
    ef = emission_factors()
    pm = p.get("price_mult", {})
    mult = {f: scen.get(f, 1.0) * pm.get(f, 1.0) for f in FUELS}
    af_e = economics.annuity_factor(r, p["energy_esc"], n)
    af_m = economics.annuity_factor(r, g, n)
    af_c = economics.annuity_factor(r, p["carbon_esc"], n)
    pk = elec_peak_kw(p, sysd)
    bill1 = fuel_bills(p, sysd, en_m, pk)  # 연료별 연 요금, 시나리오·전역 가격배수 적용 전
    cost_f = {f: bill1[f] * mult[f] for f in FUELS}
    pv_f = {f: cost_f[f] * af_e for f in FUELS}  # 배수 1 기준이 아니라 시나리오 반영 PV
    pv_f_unit = {f: bill1[f] * pm.get(f, 1.0) * af_e for f in FUELS}  # 시나리오 배수 1 기준 PV (손익분기 계산용)
    capex_gross = kw * sysd["capex_per_kw"] * p.get("capex_scale", 1.0)
    # 계약전력 증설 시설부담금: 후보 전기 피크 - 현재 설비 전기 피크 (양수분)
    if role == "current":
        facility = 0.0
    else:
        cur_pk = elec_peak_kw(p, get_system(p, p["current"]))
        facility = max(0.0, pk - cur_pk) * p.get("facility_won_per_kw", 0.0)
    if role == "current":
        sub, capex_net, first = 0.0, 0.0, min(max(1, int(p["current_remaining_life"])), max(1, int(sysd["life"])))   # 잔여수명은 수명을 넘지 못함
    else:
        sub = subsidy_amount(p, sysd, capex_gross)
        capex_net, first = capex_gross - sub + facility, 0
    maint1 = capex_gross * sysd["maint_pct"] / 100.0
    pv_maint = maint1 * af_m
    pv_repl, pv_resid = asset_pv(capex_gross, sysd["life"], n, first, r, g)
    energy1 = sum(cost_f.values())
    op_t = sum(en[f] * ef[f] for f in FUELS) / 1000.0
    ref_t = refrigerant_leak_t(sysd, kw) * p.get("leak_scale", 1.0)
    carbon_t = op_t + ref_t
    pv_carbon_cost = carbon_t * p["carbon_price"] * af_c
    lcc = capex_net + sum(pv_f.values()) + pv_maint + pv_repl - pv_resid
    return {
        "id": sid, "name": sysd["name"], "role": role,
        "energy_kwh": en, "energy_monthly": en_m, "facility": facility, "elec_peak_kw": pk,
        "energy_cost_by_fuel": cost_f, "energy_cost": energy1, "maint": maint1,
        "annual_cost": energy1 + maint1,
        "capex_gross": capex_gross, "subsidy": sub, "capex_net": capex_net,
        "pv_energy": sum(pv_f.values()), "pv_energy_unit_by_fuel": pv_f_unit, "pv_maint": pv_maint,
        "pv_repl": pv_repl, "pv_resid": pv_resid,
        "lcc": lcc, "pv_carbon_cost": pv_carbon_cost, "lcc_c": lcc + pv_carbon_cost,
        "op_carbon_t": op_t, "ref_carbon_t": ref_t, "carbon_t": carbon_t, "carbon_life_t": carbon_t * n,
        "kw": kw, "pv_other": pv_maint + pv_repl - pv_resid,
    }


def payback_years(cand, cur):
    """단순회수기간(년): 후보 순 capex / 연 운영비 절감. 절감이 없으면 None, capex<=0 이고 절감이면 0."""
    saving = cur["annual_cost"] - cand["annual_cost"]
    if saving <= 0:
        return None
    return max(0.0, cand["capex_net"]) / saving


def run_all(p):
    """시나리오 × (현재 + 후보) 결과 행 목록."""
    rows = []
    for sc in p["scenarios"]:
        cur = evaluate(p, p["current"], sc, "current")
        entries = [cur] + [evaluate(p, c, sc, "candidate") for c in p["candidates"] if c != p["current"]]
        rank_of = {x["id"]: i + 1 for i, x in enumerate(sorted(entries, key=lambda e: e["lcc_c"]))}
        for e in entries:
            e = dict(e)
            e["scenario"], e["scenario_id"] = sc["label"], sc["id"]
            e["rank"] = rank_of[e["id"]]
            e["payback"] = None if e["role"] == "current" else payback_years(e, cur)
            e["dlcc_vs_current"] = e["lcc_c"] - cur["lcc_c"]
            rows.append(e)
    return rows


def lcc_at(res, mults, carbon=True):
    """가격배수 mults({gas,elec,district}) 하에서 LCC 재계산 (LCC는 가격배수에 대해 선형)."""
    energy = sum(res["pv_energy_unit_by_fuel"][f] * mults.get(f, 1.0) for f in FUELS)
    v = res["capex_net"] + energy + res["pv_other"]
    return v + res["pv_carbon_cost"] if carbon else v


def breakeven_map(p, cand_id, scen=None, gas_pct=None, elec_pct=None):
    """후보 vs 현재 ΔLCC(탄소비용 포함, 음수=전환 유리) 격자.
    평시 가격 대비 가스·전기 가격 변화율 격자, 지역난방 가격은 평시. 냉방부하 배수만 scen에서 가져옴."""
    D = _D()["map"]
    gas_pct = gas_pct if gas_pct is not None else D["gas_changes_pct"]
    elec_pct = elec_pct if elec_pct is not None else D["elec_changes_pct"]
    cur, cand = base_evals(p, cand_id, scen)
    z = [[lcc_at(cand, {"gas": 1 + gp / 100.0, "elec": 1 + ep / 100.0}) - lcc_at(cur, {"gas": 1 + gp / 100.0, "elec": 1 + ep / 100.0})
          for gp in gas_pct] for ep in elec_pct]
    return {"gas_pct": list(gas_pct), "elec_pct": list(elec_pct), "dlcc": z, "cand": cand, "cur": cur}


def base_evals(p, cand_id, scen=None):
    """평시 가격·scen 냉방부하 배수에서 (현재설비, 후보) evaluate 결과 쌍. breakeven_gas 에 evals= 로 넘겨 반복 계산을 피한다."""
    base = {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": (scen or {}).get("cooling_load", 1.0)}
    return evaluate(p, p["current"], base, "current"), evaluate(p, cand_id, base, "candidate")


def _eff_unit_price(res, fuel, default):
    """결과의 연료 실효단가(원/kWh, 시나리오 배수 제외·전역 배수 포함) = 연료비 ÷ 사용량. 사용량 0이면 None."""
    q = res["energy_kwh"][fuel]
    return res["energy_cost_by_fuel"][fuel] / q if q > 0 else default


def breakeven_gas(p, cand_id, elec_mult=1.0, scen=None, evals=None):
    """전기가격 배수 elec_mult에서 ΔLCC=0이 되는 가스가격 배수와 가스/전기 단가비.
    반환: {gas_mult, gas_pct, price_ratio, direction} 또는 후보와 현재의 가스 민감도가 같으면 None.
    단가비는 실효단가(요금제 모드면 누진·기본요금 포함 요금÷사용량; 가스=현재설비, 전기=후보(없으면 현재설비))로 계산하고,
    사용량이 없으면 단일 평균 단가 입력(prices)으로 대체한다."""
    cur, cand = evals if evals is not None else base_evals(p, cand_id, scen)
    d0 = lcc_at(cand, {"elec": elec_mult}) - lcc_at(cur, {"elec": elec_mult})
    slope = cand["pv_energy_unit_by_fuel"]["gas"] - cur["pv_energy_unit_by_fuel"]["gas"]
    if abs(slope) < 1e-9:
        return None
    gm = 1.0 - d0 / slope
    pg = _eff_unit_price(cur, "gas", _eff_unit_price(cand, "gas", p["prices"]["gas"]))
    pe = _eff_unit_price(cand, "elec", _eff_unit_price(cur, "elec", p["prices"]["elec"]))
    den = elec_mult * pe
    ratio = gm * pg / den if den > 0 else None            # 전기단가 0(또는 배수 0)이면 단가비 정의 불가
    return {"gas_mult": gm, "gas_pct": (gm - 1) * 100.0, "price_ratio": ratio, "base_price_ratio": pg / pe if pe > 0 else None,
            "direction": "가스가격이 이 수준 이상이면 전환 유리" if slope < 0 else "가스가격이 이 수준 이하이면 전환 유리"}

def table_rows(rows):
    """CSV/표용 평탄화."""
    out = []
    for e in rows:
        out.append({
            "시나리오": e["scenario"], "순위(탄소비용 포함 LCC)": e["rank"], "설비": e["name"],
            "구분": "현재" if e["role"] == "current" else "후보",
            "연 에너지비(원)": round(e["energy_cost"]), "연 유지보수비(원)": round(e["maint"]),
            "순 초기비용(원)": round(e["capex_net"]), "보조금(원)": round(e["subsidy"]), "시설부담금(원)": round(e["facility"]),
            "LCC(원)": round(e["lcc"]), "탄소비용 포함 LCC(원)": round(e["lcc_c"]),
            "현재설비 대비 ΔLCC(원)": round(e["dlcc_vs_current"]),
            "운영탄소(tCO2e/yr)": round(e["op_carbon_t"], 2), "냉매누설탄소(tCO2e/yr)": round(e["ref_carbon_t"], 2),
            "총탄소(tCO2e/yr)": round(e["carbon_t"], 2),
            "단순회수기간(년)": None if e["payback"] is None else round(e["payback"], 1),
        })
    return out


def emission_info():
    """UI 표시용: 전력 배출계수 값과 출처(factors.json KR) 및 v4.4 확인 메모."""
    ef = emission_factors()
    src = ""
    try:
        src = db.load("factors.json")["co2"]["KR"].get("source", "")
    except Exception:
        pass
    return {"factors": ef, "source": src, "check": dict(_V()["emission_source"])}      # 캐시된 원본이 아닌 복사본


# ---------------------------------------------------------------- GreenLCC 기준안 해석 결과 연결
_DHW_LABEL = {"dhw_g": "급탕(가스)", "dhw_e": "급탕(전기)", "dhw_dh": "급탕(지역난방)"}   # energy.EU_LABEL 과 동일


def loads_from_baseline(res, dhw_eff=None):
    """GreenLCC 기준안 해석 결과(res: design.simulate 반환, st.session_state['base_res'])에서 열부하를 추출.
    design.simulate 구조: annual{site_kwh,eui}, geo{gfa}, thermal{heat_kwh,cool_kwh}(연 열부하 kWh_th), monthly{한글 용도명: 월별 kWh},
    key{dhw_type,dhw_eff}. 난방·냉방은 thermal 연간값, 급탕은 용도별 최종에너지(급탕(가스)/(전기)/(지역난방))×효율로 열부하 환산
    (가스·전기는 해석에 쓴 key.dhw_eff, 지역난방 0.95; 없으면 JSON baseline_link.dhw_eff). 연면적 = geo.gfa.
    월별 난방·냉방 분포는 이 결과에 없으므로 monthly 에는 급탕만 담고(없는 월 분포는 기후 HDD/CDD 유지) 반환.
    (구형/시험용 구조: monthly 에 QH·QC·dhw_g/dhw_e/dhw_dh 월별 배열 + site_kwh/eui 가 최상위에 있는 경우도 지원.)
    반환: {area, loads(kWh_th/㎡·yr), monthly{heat?,cool?,dhw?}(kWh/월)} 또는 None."""
    try:
        mon = res["monthly"]
        eff = dict(_D()["baseline_link"]["dhw_eff"])
        eff.update(dhw_eff or {})
        if "QH" in mon and "QC" in mon:                       # 구형 구조(월별 열부하 제공)
            area = float(res["site_kwh"]) / float(res["eui"])
            heat_m, cool_m = np.asarray(mon["QH"], float), np.asarray(mon["QC"], float)
            heat_y, cool_y = float(heat_m.sum()), float(cool_m.sum())
            dhw_m = sum(np.asarray(mon[k], float) * eff[k] for k in ("dhw_g", "dhw_dh", "dhw_e") if k in mon)
            monthly = {"heat": heat_m.tolist(), "cool": cool_m.tolist()}
        else:                                                  # design.simulate 실제 구조
            area = float((res.get("geo") or {}).get("gfa") or 0.0)
            if area <= 0:
                area = float(res["annual"]["site_kwh"]) / float(res["annual"]["eui"])
            heat_y, cool_y = float(res["thermal"]["heat_kwh"]), float(res["thermal"]["cool_kwh"])
            key = res.get("key") or {}
            for k in ("dhw_g", "dhw_e"):                       # 해석에 쓴 급탕 효율/COP 로 환산
                if key.get("dhw_eff"):
                    eff[k] = float(key["dhw_eff"])
            dhw_m = sum(np.asarray(mon[lab], float) * eff[k] for k, lab in _DHW_LABEL.items() if lab in mon)
            monthly = {}
        dhw_arr = np.broadcast_to(np.asarray(dhw_m, float), (12,)).copy()
        if not all(np.isfinite(v) for v in (area, heat_y, cool_y, dhw_arr.sum())) or heat_y < 0 or cool_y < 0 or dhw_arr.min() < 0:
            return None
        if area <= 0 or (heat_y + cool_y + dhw_arr.sum()) <= 0:
            return None
        monthly["dhw"] = dhw_arr.tolist()
        return {"area": area, "loads": {"heat": heat_y / area, "cool": cool_y / area, "dhw": float(dhw_arr.sum()) / area},
                "monthly": monthly, "dhw_eff": {k: float(v) for k, v in eff.items()}}
    except Exception:
        return None


def apply_baseline(p, base):
    """loads_from_baseline 결과를 입력 p에 적용(부하 원단위·월 배분). 월 분포가 없는 항목은 기존(기후 기반) 분포 유지."""
    p["area"] = base["area"]
    p["loads"] = dict(base["loads"])
    w = dict(p["weights"])
    w.update({k: weights_from_monthly(v) for k, v in base["monthly"].items()})
    p["weights"] = w
    p["load_source"] = "GreenLCC 기준안 해석 결과"
    return p


# ---------------------------------------------------------------- 불확실성
LEVERS = ("gas", "elec", "cop", "capex", "discount")
LEVER_LABEL = {"gas": "가스 가격", "elec": "전기 가격", "cop": "히트펌프 COP", "capex": "설치비", "discount": "할인율", "leak": "냉매 누설률"}


def set_lever(p, name, level):
    """p의 복사본에서 레버 하나를 값(level: 배수 또는 할인율)으로 설정."""
    q = copy.copy(p)   # 얕은 복사: 바꾸는 값(price_mult 사전·스칼라)만 새로 만들고 나머지(systems 등)는 읽기 전용으로 공유
    q["price_mult"] = dict(p["price_mult"])
    if name == "gas":
        q["price_mult"]["gas"] *= level
    elif name == "elec":
        q["price_mult"]["elec"] *= level
    elif name == "cop":
        q["cop_scale"] *= level
    elif name == "capex":
        q["capex_scale"] *= level
    elif name == "leak":
        q["leak_scale"] *= level
    elif name == "discount":
        q["discount"] = level
    return q


def lever_range(p, name):
    """레버의 (저, 기준, 고). 가격·COP·설치비·누설은 사용자 값에 곱하는 배수, 할인율은 사용자가 넣은 할인율을 중심으로
    JSON 폭(기본 2/4/6% = 기준 ±2%p)을 옮긴 절대값(-100% 초과로 하한)."""
    U = _V()["uncertainty"]
    lo, mid, hi = U[{"gas": "gas_price_mult", "elec": "elec_price_mult", "cop": "cop_mult", "capex": "capex_mult",
                     "discount": "discount", "leak": "leak_pct_mult"}[name]]
    if name == "discount":
        d = float(p["discount"])
        return (max(d + (lo - mid), -0.99), d, d + (hi - mid))
    return (lo, mid, hi)


def rank_normal(p, scen=None):
    """평시(또는 scen) 시나리오에서 현재+후보 탄소비용 포함 LCC 순위 목록 [(id, lcc_c)]."""
    sc = scen or {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": 1.0}
    ents = [evaluate(p, p["current"], sc, "current")] + [evaluate(p, c, sc, "candidate") for c in p["candidates"] if c != p["current"]]
    return sorted([(e["id"], e["lcc_c"]) for e in ents], key=lambda x: x[1])


def sensitivity(p, levers=LEVERS, scen=None):
    """한 번에 하나씩 저/고 값을 바꿔 LCC 1위가 바뀌는지 확인.
    반환: {base:[(id,lcc)], rows:[{lever,label,low,high,winner_low,winner_base,winner_high,changed,
           best_cand, dlcc_low, dlcc_base, dlcc_high}]} - dlcc = (기준 1위 후보 LCC - 현재설비 LCC), 음수=전환 유리."""
    base = rank_normal(p, scen)
    cur = p["current"]
    best = next((i for i, _ in base if i != cur), None)

    def dl(q):
        r = dict(rank_normal(q, scen))
        return (r[best] - r[cur]) if best else 0.0
    rows = []
    for name in levers:
        lo, mid, hi = lever_range(p, name)
        ql, qh = set_lever(p, name, lo), set_lever(p, name, hi)
        rl, rh = rank_normal(ql, scen), rank_normal(qh, scen)
        rows.append({"lever": name, "label": LEVER_LABEL[name], "low": lo, "high": hi,
                     "winner_low": rl[0][0], "winner_base": base[0][0], "winner_high": rh[0][0],
                     "changed": len({rl[0][0], base[0][0], rh[0][0]}) > 1,
                     "best_cand": best, "dlcc_low": dl(ql), "dlcc_base": dl(p), "dlcc_high": dl(qh)})
    return {"base": base, "rows": rows, "best_cand": best}


def monte_carlo(p, n=200, seed=7, levers=LEVERS, scen=None):
    """레버 5개(+냉매 누설)를 삼각분포(저/기준/고)로 동시에 흔든 몬테카를로. 반환: win_share{id: 확률}, lcc 분위수{id: (p10,p50,p90)}, p_switch_better(1위 후보가 현재보다 LCC 낮을 확률)."""
    rng = np.random.default_rng(seed)
    wins, lccs = {}, {}
    better = 0
    best_ids = [p["current"]] + [c for c in p["candidates"] if c != p["current"]]
    base_best = next((i for i, _ in rank_normal(p, scen) if i != p["current"]), None)
    names = list(dict.fromkeys(list(levers) + ["leak"]))      # 냉매 누설은 항상 포함(중복 레버는 한 번만)
    ranges = {name: lever_range(p, name) for name in names}
    for _ in range(n):
        q = p
        for name in names:
            lo, mid, hi = ranges[name]
            v = float(rng.triangular(lo, mid, hi))
            q = set_lever(q, name, v)
        r = rank_normal(q, scen)
        wins[r[0][0]] = wins.get(r[0][0], 0) + 1
        d = dict(r)
        for i in best_ids:
            lccs.setdefault(i, []).append(d[i])
        if base_best and d[base_best] < d[p["current"]]:
            better += 1
    return {"n": n, "win_share": {k: v / n for k, v in wins.items()},
            "lcc_pct": {k: tuple(float(x) for x in np.percentile(v, [10, 50, 90])) for k, v in lccs.items()},
            "p_switch_better": better / n, "best_cand": base_best}
