"""AI 데이터센터 사전검토 — 전력·냉각·물·탄소·비용·전원조달·폐열·입지 점검 (스크리닝용, Streamlit 의존 없음).

산식 (v4.4)
  시간별 PUE_t   = 1 + [외기냉방 가능(t) ? cool_econ : cool_design] + 기타손실/IT      (t = 8760시간)
                   외기냉방 가능 = 건구온도(또는 수측 이코노마이저는 습구온도) <= 방식별 기준온도, EPW(TMYx) 시간별 자료
                   EPW가 없으면 월평균 외기온 + 정규분포 근사로 대체(fallback)
  IT 부하        = IT부하(MW) × 가동률 (연중 일정), 설비전력_t = IT 부하 × PUE_t
  PUE(연)        = Σ설비전력 / Σ IT전력 = 평균(PUE_t)
  ITUE = 1/(1-서버팬비중),  TUE = PUE × ITUE
  전기요금       = [Σ 설비전력_t × 단가_t(계절·시간대·부가요금) + 계약전력 × 기본요금 × 12] × (1+전력기금) (× (1+부가세))
                   계약전력 = IT 설계부하 × 연중 최대 PUE_t
  전력지연비용   = max(0, 전원확보개월 - 목표개월) × 월 손실마진
  폐열          = IT 에너지 × 회수율 × 이용률 (MWh_th),  세대수 = MWh_th / (MWh_th/세대·년)
값은 data/datacenter_defaults.json 의 편집 가능한 값이며 출처가 확인된 값만 출처를 적었다. 투자·설계·인허가 자문이 아니다.
"""
import glob
import math
import os
import re
from functools import lru_cache

import numpy as np

from . import db
from . import weather as wxm

HOURS = 8760.0
MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def _flatten(d):
    """JSON 은 출처가 있는 값('sourced')과 예시값('assumed')을 나눠 적는다. 코드는 예전과 같은 평평한 구조로 읽는다:
    cooling_options[i] = id·name·econ_basis + sourced + assumed (두 source 문구는 'source' 하나로 합침),
    general.sourced 는 general 로, climate.monthly_mean.values 는 climate.monthly_mean_c 로 올린다."""
    for o in d.get("cooling_options", []):
        srcs = []
        for grp in ("sourced", "assumed"):
            g = o.pop(grp, None) or {}
            s = g.pop("source", None)
            if s:
                srcs.append(s)
            o.update(g)
        if srcs:
            o["source"] = " / ".join(srcs)
    for k in [k for k in d["general"] if k.startswith("sourced")]:      # v4.9: 출처가 다른 값 묶음마다 sourced_* 로 나눠 적는다
        gs = d["general"].pop(k)
        if isinstance(gs, dict):
            gs.pop("source", None)
            d["general"].update(gs)
    for sec in ("climate", "checklist"):                                   # v4.9: 같은 방식(출처 묶음 'sourced')
        gs = d[sec].pop("sourced", None)
        if gs:
            gs.pop("source", None)
            d[sec].update(gs)
    for k, v in list(d.get("uncertainty", {}).items()):                    # v4.9: grid_factor 는 출처 있는 {range, source} 묶음
        if isinstance(v, dict) and "range" in v:
            d["uncertainty"][k] = v["range"]
    cl = d["climate"]
    mm = cl.pop("monthly_mean", None)
    if mm:
        cl["monthly_mean_c"] = mm["values"]
        cl["monthly_mean_source"] = mm["source"]
    return d


def defaults():
    return _flatten(db.load("datacenter_defaults.json"))


def grid_factor_info():
    """kgCO2e/kWh (= tCO2e/MWh) 값과 출처·연도. factors.json KR 전력계수, 실패 시 JSON 대체값."""
    try:
        f = db.load("factors.json")
        kr = f["co2"]["KR"]
        meta = f.get("co2_meta", {}).get("KR", {})
        return {"value": float(kr["electricity"]), "source": kr.get("source", ""), "year": meta.get("year", ""),
                "scope": meta.get("scope", ""), "origin": "factors.json"}
    except Exception:
        g = defaults()["general"]
        return {"value": float(g["grid_factor_fallback"]), "source": g["grid_factor_note"], "year": "2023년도 전력(소비단)",
                "scope": "", "origin": "datacenter_defaults.json 대체값"}


def grid_factor():
    return grid_factor_info()["value"]


def default_inputs():
    d = defaults()
    g = d["general"]
    t = d["tariff"]
    i = d["inputs"]
    return {
        "it_mw": i["it_mw"], "rack_kw": d["rack"]["default_kw"], "util": i["util"], "region": "수도권",
        "tariff": g["tariff_won_kwh"], "grid_factor": grid_factor(),
        "tariff_mode": t["mode_default"], "tariff_id": t["default_id"], "include_vat": t["include_vat_default"],
        "tariff_scale": 1.0, "lead_scale": 1.0,
        "station": d["climate"]["default_station"], "use_epw": True,
        "convert": False, "height_m": d["building"]["default_height_m"], "load_kn_m2": d["building"]["default_load_kn_m2"],
        "cooling_id": None, "power_id": "grid", "ppa_share": i["ppa_share"],
        "target_months": d["delay"]["target_months"], "monthly_margin_eok": d["delay"]["monthly_margin_eok"],
        "heat_util": d["waste_heat"]["utilization"], "mwh_th_per_hh": d["waste_heat"]["household"]["mwh_th_per_household_year"],
        "replace_district_heat": True, "has_heat_customer": True,
        "gfa_m2": i["gfa_m2"], "grid_spare_mw": i["grid_spare_mw"],
        "other_loss": g["other_loss_per_it"], "sigma_c": d["climate"]["sigma_c"],
    }


# ------------------------------------------------------------------ 1. 기상(EPW) · 외기냉방
def stations(d=None):
    """data/weather 의 한국 EPW 목록 [{id(파일명), label, path}] (기온 가감 변형본 '__dT' 제외)."""
    d = d or defaults()
    names = d["climate"].get("station_names_ko", {})
    out = []
    for path in sorted(glob.glob(os.path.join(db.WEATHER_DIR, "KOR_*.epw"))):
        fn = os.path.basename(path)
        if "__dT" in fn:
            continue
        key = fn.split("_")[2].split(".")[0].split("-")[0] if fn.count("_") >= 2 else fn
        m = re.search(r"\.(\d{6})_", fn)
        tag = {"WS": " 기상대", "AP": " 공항"}.get(fn.split("_")[2].split(".")[1] if "." in fn.split("_")[2] else "", "")
        out.append({"id": fn, "label": f"{names.get(key, key)}{tag} (WMO {m.group(1) if m else '-'})", "path": path})
    return out


def wet_bulb(tdb, rh):
    """Stull(2011) 습구온도 근사 (℃). 적용 영역 RH 5~99%, 건구 -20~50℃ 밖은 경계로 제한해 계산하고 결과는 건구 이하로 한정."""
    rh = np.clip(np.asarray(rh, float), 5.0, 99.0)
    t = np.asarray(tdb, float)
    tc = np.clip(t, -20.0, 50.0)
    tw = (tc * np.arctan(0.151977 * np.sqrt(rh + 8.313659)) + np.arctan(tc + rh) - np.arctan(rh - 1.676331)
          + 0.00391838 * rh ** 1.5 * np.arctan(0.023101 * rh) - 4.686035)
    return np.minimum(tw, t)


@lru_cache(maxsize=16)
def _wx_from_path(path):
    w = wxm.load(path)
    tdb = np.array(w.tdb, float)                     # 복사: weather.load 캐시의 배열과 메모리를 공유하지 않는다
    twb = wet_bulb(tdb, w.rh)
    tdb.flags.writeable = False                      # 캐시 객체는 읽기 전용(호출자가 고쳐도 다음 계산이 오염되지 않음)
    twb.flags.writeable = False
    return {"tdb": tdb, "twb": twb, "label": f"{w.city} (WMO {w.wmo})", "file": os.path.basename(path), "source": w.source}


def get_wx(p, d=None):
    """선택 관측소의 시간별 건구·습구온도. 없거나 use_epw=False 이면 None(→ 정규분포 대체)."""
    if not p.get("use_epw", True):
        return None
    d = d or defaults()
    cand = [p.get("station"), d["climate"]["default_station"]]
    for fn in cand:
        if not fn:
            continue
        path = os.path.join(db.WEATHER_DIR, os.path.basename(fn))
        if os.path.exists(path):
            try:
                return dict(_wx_from_path(path))         # 얕은 복사: 캐시 dict 자체는 바꿀 수 없다(배열은 읽기 전용)
            except Exception:
                continue
    return None


def _phi(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def hours_below(region, threshold_c, d=None, sigma=None):
    """[대체 방식] 월평균 외기온 + 정규분포 가정으로 외기온이 threshold_c 이하인 연간 시간 추정."""
    d = d or defaults()
    cl = d["climate"]
    sigma = cl["sigma_c"] if sigma is None else sigma
    if not sigma > 0:
        raise ValueError(f"sigma_c 는 0보다 커야 합니다: {sigma}")
    means = cl["monthly_mean_c"][region]
    h = 0.0
    for m, days in zip(means, MONTH_DAYS):
        h += days * 24 * _phi((threshold_c - m) / sigma)
    return h


def econ_fraction(region, threshold_c, d=None, sigma=None):
    if threshold_c is None:
        return 0.0
    return min(1.0, hours_below(region, threshold_c, d, sigma) / HOURS)


def econ_mask(opt, wx):
    """시간별 외기냉방 가능 여부(bool 8760). econ_basis='wet' 이면 습구온도, 아니면 건구온도 기준."""
    thr = opt.get("econ_threshold_c")
    if thr is None:
        return np.zeros(8760, bool)
    arr = wx["twb"] if opt.get("econ_basis", "dry") == "wet" else wx["tdb"]
    return arr <= thr


def hourly_pue(opt, p, d=None, wx=None):
    """(PUE_t 배열 8760, 외기냉방 비율, 산정 방식 문구)."""
    d = d or defaults()
    if wx is None:
        f = econ_fraction(p["region"], opt.get("econ_threshold_c"), d, p.get("sigma_c"))
        cool = f * opt["cool_econ"] + (1 - f) * opt["cool_design"]
        return np.full(8760, 1.0 + cool + p["other_loss"]), f, "월평균 외기온 정규분포 근사(EPW 없음)"
    mask = econ_mask(opt, wx)
    cool_h = np.where(mask, opt["cool_econ"], opt["cool_design"])
    basis = "습구" if opt.get("econ_basis", "dry") == "wet" else "건구"
    return 1.0 + cool_h + p["other_loss"], float(mask.mean()), f"EPW 시간별 {basis}온도 ({wx['label']})"


# ------------------------------------------------------------------ 2. 전기요금 (산업용(을))
def tariff_options(d=None):
    d = d or defaults()
    return d["tariff"]["options"]


def rate_hourly(tid, d=None):
    """8760시간 전력량요금(원/kWh, 기후환경·연료비조정 가산 포함, 부가세·기금 제외). 기본 JSON 사용 시 캐시(읽기 전용 배열)."""
    if d is None or d["tariff"] == _tariff0():          # defaults() 는 매번 복사본이라 내용 비교로 캐시 적중 판단
        return _rate_default(tid)
    return _rate_calc(tid, d)


@lru_cache(maxsize=1)
def _tariff0():
    return defaults()["tariff"]


@lru_cache(maxsize=16)
def _rate_default(tid):
    r = _rate_calc(tid, {"tariff": _tariff0()})
    r.flags.writeable = False
    return r


def _rate_calc(tid, d):
    tc = d["tariff"]
    topt = tc["options"][tid]
    month1 = wxm.MONTH_OF_HOUR + 1
    hod = wxm.HOUR_OF_DAY
    dow = wxm.DAY_OF_YEAR % 7                      # tariff.py 와 동일 규칙: 6=일요일, 5=토요일
    winter = np.isin(month1, (11, 12, 1, 2))
    summer = np.isin(month1, (6, 7, 8))
    pw, ps = tc["periods"]["winter"], tc["periods"]["summer_spring_fall"]
    off = np.where(winter, np.isin(hod, pw["off"]), np.isin(hod, ps["off"]))
    peak = np.where(winter, np.isin(hod, pw["peak"]), np.isin(hod, ps["peak"]))
    band = np.where(off, 0, np.where(peak, 2, 1))   # 0 경부하, 1 중간부하, 2 최대부하
    sun, sat = dow == 6, dow == 5
    band = np.where(sun, 0, band)
    band = np.where(sat & (band == 2), 1, band)
    e = topt["energy"]
    tab = np.array([[e[s][b] for b in ("off", "mid", "peak")] for s in ("summer", "spring_fall", "winter")])
    sidx = np.where(summer, 0, np.where(winter, 2, 1))
    base = tab[sidx, band]
    wd = tc["weekend_discount"]
    disc = np.isin(month1, wd["months"]) & np.isin(hod, wd["hours"]) & (sat | sun)
    base = np.where(disc, base * wd["factor"], base)
    return base + sum(tc["adders_per_kwh"].values())


def tariff_cost(fac_kw_h, design_it_kw, pue_h, p, d=None):
    """연간 전기요금. fac_kw_h: 시간별 설비전력(kW). 기본요금은 계약전력(= IT 설계부하 × 최대 PUE) 기준."""
    d = d or defaults()
    tc = d["tariff"]
    tid = p.get("tariff_id") or tc["default_id"]
    topt = tc["options"][tid]
    sc = p.get("tariff_scale", 1.0)
    rate = rate_hourly(tid, d) * sc
    e_h = fac_kw_h * rate                                          # 원
    contract_kw = design_it_kw * float(np.max(pue_h))
    basic_month = contract_kw * topt["basic_per_kw_month"] * sc
    mult = (1.0 + tc["fund_rate"]) * ((1.0 + tc["vat"]) if p.get("include_vat", tc["include_vat_default"]) else 1.0)
    monthly = (np.bincount(wxm.MONTH_OF_HOUR, weights=e_h, minlength=12) + basic_month) * mult
    total = float(monthly.sum())
    mwh = float(fac_kw_h.sum() / 1000.0)
    return {"total_won": total, "energy_won": float(e_h.sum()) * mult, "basic_won": basic_month * 12 * mult,
            "contract_kw": contract_kw, "avg_won_kwh": total / (mwh * 1000.0) if mwh else 0.0,
            "monthly_eok": monthly / 1e8, "monthly_mwh": np.bincount(wxm.MONTH_OF_HOUR, weights=fac_kw_h, minlength=12) / 1000.0,
            "tariff_label": topt["label"], "estimated": bool(topt.get("estimated"))}


# ------------------------------------------------------------------ 3. 냉각방식 비교
_NONNEG = ("it_mw", "rack_kw", "gfa_m2", "grid_spare_mw", "other_loss", "tariff", "tariff_scale", "lead_scale", "grid_factor",
           "target_months", "monthly_margin_eok", "mwh_th_per_hh", "height_m", "load_kn_m2")
_FRACTION = ("util", "heat_util", "ppa_share")


def validate_inputs(p, d=None):
    """명백히 잘못된 입력(음수·비유한·범위 밖 비율·알 수 없는 지역/요금제)은 ValueError. 화면 입력은 이미 이 범위로 제한돼 있다."""
    d = d or defaults()
    for k in _NONNEG + _FRACTION + ("sigma_c",):
        if k in p and p[k] is not None:
            v = p[k]
            if isinstance(v, bool) or not isinstance(v, (int, float, np.integer, np.floating)) or not math.isfinite(v):
                raise ValueError(f"입력 '{k}' 값이 유한한 숫자가 아닙니다: {v!r}")
            if k in _FRACTION and not 0.0 <= v <= 1.0:
                raise ValueError(f"입력 '{k}' 는 0~1 비율이어야 합니다: {v}")
            if k in _NONNEG and v < 0:
                raise ValueError(f"입력 '{k}' 는 0 이상이어야 합니다: {v}")
    if p.get("sigma_c") is not None and p["sigma_c"] <= 0:
        raise ValueError(f"입력 'sigma_c' 는 0보다 커야 합니다: {p['sigma_c']}")
    if "region" in p and p["region"] not in d["climate"]["monthly_mean_c"]:
        raise ValueError(f"알 수 없는 지역: {p['region']!r}")
    tid = p.get("tariff_id")
    if tid and tid not in d["tariff"]["options"]:
        raise ValueError(f"알 수 없는 요금제: {tid!r}")


def validate_option(opt):
    """냉각방식 한 행의 값 범위 점검 (표 편집·JSON 수정 오류 방지)."""
    fs = opt["fan_share"]
    if not (math.isfinite(fs) and 0.0 <= fs < 1.0):
        raise ValueError(f"냉각방식 '{opt.get('id')}' 서버 팬 비중은 0 이상 1 미만이어야 합니다: {fs}")
    for k in ("cool_design", "cool_econ", "wue_l_kwh", "capex_eok_per_mw", "max_rack_kw"):
        v = opt[k]
        if not (math.isfinite(v) and v >= 0):
            raise ValueError(f"냉각방식 '{opt.get('id')}' {k} 는 0 이상의 유한한 값이어야 합니다: {v}")
    if not 0.0 <= opt["heat_share"] <= 1.0:
        raise ValueError(f"냉각방식 '{opt.get('id')}' 폐열 회수율은 0~1 이어야 합니다: {opt['heat_share']}")


def crf(rate, years):
    if years <= 0:
        raise ValueError(f"내용연수는 0보다 커야 합니다: {years}")
    if rate <= 0:
        return 1.0 / years
    return rate / -math.expm1(-float(years) * math.log1p(rate))    # = r(1+r)^n/((1+r)^n-1), 큰 할인율·긴 기간 오버플로와 아주 작은 r 의 자릿수 손실 방지


def suitable(opt, rack_kw):
    return rack_kw <= opt["max_rack_kw"]


def eval_cooling(opt, p, d=None):
    d = d or defaults()
    g = d["general"]
    validate_inputs(p, d)
    validate_option(opt)
    wx = get_wx(p, d)
    pue_h, f, basis = hourly_pue(opt, p, d, wx)
    pue = float(pue_h.mean())
    cool = pue - 1.0 - p["other_loss"]
    itue = 1.0 / (1.0 - opt["fan_share"])
    tue = pue * itue
    it_kw = p["it_mw"] * p["util"] * 1000.0
    it_mwh = p["it_mw"] * p["util"] * HOURS
    fac_kw_h = it_kw * pue_h
    mwh = float(fac_kw_h.sum() / 1000.0)
    if p.get("tariff_mode", "kepco") == "kepco":
        tc = tariff_cost(fac_kw_h, p["it_mw"] * 1000.0, pue_h, p, d)
        cost = tc["total_won"] / 1e8                                 # 억원/년
        extra = {"avg_won_kwh": tc["avg_won_kwh"], "basic_eok": tc["basic_won"] / 1e8, "contract_kw": tc["contract_kw"],
                 "monthly_cost_eok": tc["monthly_eok"], "monthly_mwh": tc["monthly_mwh"], "tariff_label": tc["tariff_label"]}
    else:
        unit = p["tariff"] * p.get("tariff_scale", 1.0)               # 원/kWh (불확실성 배율 반영)
        cost = mwh * 1000.0 * unit / 1e8
        extra = {"avg_won_kwh": unit, "basic_eok": 0.0, "contract_kw": p["it_mw"] * 1000.0 * float(pue_h.max()),
                 "monthly_cost_eok": np.bincount(wxm.MONTH_OF_HOUR, weights=fac_kw_h, minlength=12) * unit / 1e8,
                 "monthly_mwh": np.bincount(wxm.MONTH_OF_HOUR, weights=fac_kw_h, minlength=12) / 1000.0, "tariff_label": "단일단가(수동)"}
    carbon = mwh * p["grid_factor"]                                 # tCO2e/년 (kg/kWh = t/MWh)
    water = it_mwh * opt["wue_l_kwh"]                               # m3/년 (L/kWh = m3/MWh)
    capex = p["it_mw"] * opt["capex_eok_per_mw"]                    # 억원
    cap_ann = capex * crf(g["discount_rate"], g["asset_life_years"])
    out = {"id": opt["id"], "name": opt["name"], "econ_fraction": f, "cooling_per_it": cool, "pue": pue, "itue": itue, "tue": tue,
           "pue_min": float(pue_h.min()), "pue_max": float(pue_h.max()), "pue_h": pue_h, "basis": basis,
           "it_mwh": it_mwh, "mwh": mwh, "cost_eok": cost, "carbon_t": carbon, "water_m3": water,
           "wue": water / it_mwh if it_mwh else 0.0, "capex_eok": capex, "capex_ann_eok": cap_ann,
           "total_ann_eok": cost + cap_ann, "suitable": suitable(opt, p["rack_kw"]),
           "in_range": suitable(opt, p["rack_kw"]) and p["rack_kw"] >= opt.get("min_rack_kw", 0.0),
           "max_rack_kw": opt["max_rack_kw"], "min_rack_kw": opt.get("min_rack_kw", 0.0)}
    out.update(extra)
    return out


def compare_cooling(p, opts=None, d=None):
    d = d or defaults()
    opts = opts if opts is not None else d["cooling_options"]
    return [eval_cooling(o, p, d) for o in opts]


def recommend_cooling(rows):
    """랙 밀도가 권장 범위(min~max)에 드는 방식 중 연 총비용(전기료+설비 연환산)이 가장 낮은 것. 없으면 None."""
    ok = [r for r in rows if r["suitable"] and r["in_range"]]
    return min(ok, key=lambda r: r["total_ann_eok"]) if ok else None


# ------------------------------------------------------------------ 4. 전원 조달
def lead_months(po, region, scale=1.0):
    ly = po["lead_years"]
    return (ly[region] if isinstance(ly, dict) else ly) * 12.0 * scale


def delay_cost(lead_m, target_m, monthly_margin_eok):
    delay = max(0.0, lead_m - target_m)
    return delay, delay * monthly_margin_eok


def eval_power(p, mwh, opts=None, d=None):
    d = d or defaults()
    opts = opts if opts is not None else d["power_options"]
    rows = []
    grid_cost = p.get("grid_cost_won_kwh")          # run_all 이 산업용(을) 계산 평균단가를 넣어 준다
    for po in opts:
        kind = po["carbon_kind"]
        cost_won = po["cost_won_kwh"]
        if kind == "grid":
            cf, share = p["grid_factor"], 0.0
            if grid_cost is not None:
                cost_won = grid_cost
        elif kind == "grid_ppa":
            sh = p.get("ppa_share", d["inputs"]["ppa_share"])       # v4.9: PPA 재생 비중 기본값은 inputs.ppa_share 하나만 둔다
            cf, share = p["grid_factor"] * (1 - sh), sh
            if grid_cost is not None:
                cost_won = grid_cost + po.get("premium_won_kwh", 15.0)
        else:
            cf, share = po["carbon_kg_kwh"], po.get("self_share") or 0.0
        lm = lead_months(po, p["region"], p.get("lead_scale", 1.0))
        dm, dc = delay_cost(lm, p["target_months"], p["monthly_margin_eok"])
        cost = mwh * 1000.0 * cost_won / 1e8
        rows.append({"id": po["id"], "name": po["name"], "cost_won_kwh": cost_won, "carbon_kg_kwh": cf,
                     "clean_share": share, "lead_months": lm, "delay_months": dm, "delay_cost_eok": dc,
                     "energy_cost_eok": cost, "carbon_t": mwh * cf})
    return rows


# ------------------------------------------------------------------ 5. 폐열
def waste_heat(p, row, opt, d=None):
    d = d or defaults()
    mwh_th = row["it_mwh"] * opt["heat_share"] * p["heat_util"]            # 회수(공급 가능) 열량
    cust = p.get("has_heat_customer", True)                                 # 열수요처가 없으면 난방 세대·탄소 상쇄는 0 (회수 가능 열량만 표시)
    hh = mwh_th / p["mwh_th_per_hh"] if (p["mwh_th_per_hh"] > 0 and cust) else 0.0
    dh = d["general"]["district_heat_factor"]
    offset = mwh_th * dh if (p.get("replace_district_heat", True) and cust) else 0.0   # kg/kWh = t/MWh
    return {"mwh_th": mwh_th, "households": hh, "offset_t": offset, "heat_ratio": mwh_th / row["it_mwh"] if row["it_mwh"] else 0.0}


# ------------------------------------------------------------------ 6. 기존 건물 전환
def building_check(p, opt, d=None):
    d = d or defaults()
    b, rk = d["building"], d["rack"]
    req = opt["load_kn_m2"]
    if p["rack_kw"] >= rk["high_density_kw"]:
        req = max(req, rk["high_density_load_kn_m2"])
    h_ok = p["height_m"] >= b["min_height_m"]
    l_ok = p["load_kn_m2"] >= req
    return {"height_status": "pass" if h_ok else "warn", "height_note": f"층고 {p['height_m']:.2f}m / 기준 {b['min_height_m']:.1f}m 이상",
            "load_status": "pass" if l_ok else "warn", "load_required": req,
            "load_note": f"허용하중 {p['load_kn_m2']:.1f}kN/㎡ / 요구 {req:.1f}kN/㎡",
            "overall": "pass" if (h_ok and l_ok) else "warn"}


# ------------------------------------------------------------------ 7. 전력계통영향평가 사전점검표
def _band(v, table, ascending_threshold=True):
    """ascending_threshold=True: v <= 상한이면 점수. False: v >= 하한이면 점수."""
    for lim, sc in table:
        if (v <= lim) if ascending_threshold else (v >= lim):
            return sc
    return table[-1][1]


def checklist(p, row, power_row, heat, d=None):
    d = d or defaults()
    c = d["checklist"]
    w = c["weights"]
    fac_mw = p["it_mw"] * row["pue"]
    dens = fac_mw * 1e6 / p["gfa_m2"] if p["gfa_m2"] > 0 else 1e9              # W/㎡ (설계 최대, 가동률 미반영)
    s_dens = _band(dens, c["density_w_m2"], True)
    ratio = p["grid_spare_mw"] / fac_mw if fac_mw > 0 else 0.0
    s_grid = _band(ratio, c["grid_margin_ratio"], False)
    s_reg = c["region_score"][p["region"]]
    s_ren = min(100.0, power_row["clean_share"] / c["renewable_full_share"] * 100.0)
    s_heat = min(100.0, heat["heat_ratio"] / c["heat_full_ratio"] * 100.0)
    if not p.get("has_heat_customer", True):
        s_heat *= 0.0
    items = [
        ("전력이용밀도", s_dens, w["density"], f"설비 {fac_mw:,.1f}MW ÷ 연면적 {p['gfa_m2']:,.0f}㎡ = {dens:,.0f}W/㎡"),
        ("계통 접속 여유", s_grid, w["grid_margin"], f"인근 여유 {p['grid_spare_mw']:,.1f}MW / 소요 {fac_mw:,.1f}MW = {ratio:.2f}배"),
        ("지역", s_reg, w["region"], f"{p['region']} (계통 혼잡 가정 점수)"),
        ("재생/자가발전 비중", s_ren, w["renewable"], f"선택 전원 비중 {power_row['clean_share']*100:.0f}% (만점 {c['renewable_full_share']*100:.0f}%)"),
        ("폐열활용", s_heat, w["heat"], f"회수열 / IT에너지 = {heat['heat_ratio']*100:.0f}%" + ("" if p.get("has_heat_customer", True) else " (열수요처 없음 → 0점)")),
    ]
    wsum = sum(i[2] for i in items)
    total = sum(i[1] * i[2] for i in items) / wsum
    pass_line = c["pass_score"][p["region"]]
    return {"items": [{"항목": n, "점수": s, "배점비중": wt, "비고": note} for n, s, wt, note in items],
            "total": total, "pass_line": pass_line, "passed": total >= pass_line, "label": c["label"],
            "official": c["official_structure"], "placeholder": c["manual_placeholder"], "pass_source": c["pass_score_source"],
            "in_scope_10mw": fac_mw >= c.get("scope_mw", 10.0)}


# ------------------------------------------------------------------ 8. 불확실성 (한 번에 하나씩 + 전부 낮음/높음)
UNC_PARAMS = [("util", "IT 가동률"), ("other_loss", "UPS·배전 손실(PUE 구성)"), ("tariff_scale", "전기요금 단가 배율"),
              ("lead_scale", "전력 확보 기간 배율(지연개월)"), ("grid_factor", "계통 배출계수")]


def _outcomes(p, opt, d, power_opts=None):
    row = eval_cooling(opt, p, d)
    pw = eval_power(dict(p, grid_cost_won_kwh=row["avg_won_kwh"]), row["mwh"], power_opts, d=d)
    g = next((r for r in pw if r["id"] == "grid"), pw[0])
    return {"cost_eok": row["cost_eok"], "carbon_t": row["carbon_t"], "delay_cost_eok": g["delay_cost_eok"], "pue": row["pue"]}


def _set(p, key, v):
    q = dict(p)
    if key in ("tariff_scale", "lead_scale"):
        q[key] = p.get(key, 1.0) * v
    else:
        q[key] = v
    return q


def uncertainty(p, opt, d=None, power_opts=None):
    """선택 냉각방식 기준 낮음/기준/높음 (연 전기료·탄소·계통 지연비용). 반환: oat 표, combined(전부 낮음/기준/전부 높음)."""
    d = d or defaults()
    cfg = d["uncertainty"]
    base = _outcomes(p, opt, d, power_opts)
    rows = []
    bounds = {}
    for key, _label in UNC_PARAMS:
        lo, _, hi = cfg[key]
        if key in ("util", "other_loss", "grid_factor"):      # 절대값 범위: 사용자 입력이 범위 밖이어도 낮음 <= 기준 <= 높음 유지
            lo, hi = min(lo, p[key]), max(hi, p[key])
        bounds[key] = (lo, hi)
    for key, label in UNC_PARAMS:
        lo, hi = bounds[key]
        a = _outcomes(_set(p, key, lo), opt, d, power_opts)
        b = _outcomes(_set(p, key, hi), opt, d, power_opts)
        shown = (lo, p.get(key), hi) if key in ("util", "other_loss", "grid_factor") else (p.get(key, 1.0) * lo, p.get(key, 1.0), p.get(key, 1.0) * hi)
        rows.append({"key": key, "항목": label, "낮음": shown[0], "기준": shown[1], "높음": shown[2],
                     "전기료_낮음": a["cost_eok"], "전기료_높음": b["cost_eok"], "탄소_낮음": a["carbon_t"], "탄소_높음": b["carbon_t"],
                     "지연비용_낮음": a["delay_cost_eok"], "지연비용_높음": b["delay_cost_eok"],
                     "전기료_폭": abs(b["cost_eok"] - a["cost_eok"]), "탄소_폭": abs(b["carbon_t"] - a["carbon_t"])})
    pl, ph = dict(p), dict(p)
    for key, _ in UNC_PARAMS:
        lo, hi = bounds[key]
        pl = _set(pl, key, lo)
        ph = _set(ph, key, hi)
    return {"oat": rows, "combined": {"낮음": _outcomes(pl, opt, d, power_opts), "기준": base, "높음": _outcomes(ph, opt, d, power_opts)}}


# ------------------------------------------------------------------ 9. 종합
def run_all(p, opts=None, power_opts=None, with_uncertainty=True):
    d = defaults()
    validate_inputs(p, d)
    opts = opts if opts is not None else d["cooling_options"]
    if not opts:
        raise ValueError("냉각방식 목록이 비어 있습니다.")
    if power_opts is not None and not power_opts:
        raise ValueError("전원 조달안 목록이 비어 있습니다.")
    rows = compare_cooling(p, opts, d)
    rec = recommend_cooling(rows)
    sel_id = p.get("cooling_id") or (rec["id"] if rec else rows[-1]["id"])
    sel = next((r for r in rows if r["id"] == sel_id), None)
    if sel is None:
        raise ValueError(f"알 수 없는 냉각방식: {sel_id!r}")
    sel_opt = next(o for o in opts if o["id"] == sel_id)
    pw = eval_power(dict(p, grid_cost_won_kwh=sel["avg_won_kwh"]), sel["mwh"], power_opts, d)
    pw_sel = next((r for r in pw if r["id"] == p["power_id"]), pw[0])
    heat = waste_heat(p, sel, sel_opt, d)
    chk = checklist(p, sel, pw_sel, heat, d)
    bld = building_check(p, sel_opt, d) if p.get("convert") else None
    warns = []
    if not sel["suitable"]:
        warns.append(f"{sel['name']}은(는) 랙당 {p['rack_kw']:.0f}kW 밀도에 적합하지 않습니다(예시 한계 {sel['max_rack_kw']:.0f}kW).")
    if rec is None:
        warns.append("입력한 랙 밀도를 감당하는 냉각방식이 목록에 없습니다.")
    if p.get("use_epw", True) and get_wx(p, d) is None:
        warns.append("EPW 기상파일을 찾지 못해 월평균 외기온 + 정규분포 근사로 대체했습니다.")
    if p.get("tariff_mode", "kepco") == "kepco" and d["tariff"]["options"].get(p.get("tariff_id") or d["tariff"]["default_id"], {}).get("estimated"):
        warns.append("선택한 요금제(고압B)의 전력량요금은 공식 단가표가 아닌 추정값입니다. 한전 고지서·요금표로 교체하세요.")
    unc = uncertainty(p, sel_opt, d, power_opts) if with_uncertainty else None
    return {"cooling": rows, "recommended": rec, "selected": sel, "power": pw, "power_selected": pw_sel, "heat": heat,
            "checklist": chk, "building": bld, "warnings": warns, "uncertainty": unc}


def csv_rows(R):
    out = []
    for r in R["cooling"]:
        out.append({"구분": "냉각", "방식": r["name"], "적합": "Y" if r["suitable"] else "N", "PUE": round(r["pue"], 3), "TUE": round(r["tue"], 3),
                    "외기냉방(%)": round(r["econ_fraction"] * 100, 1),
                    "전력량(MWh/년)": round(r["mwh"]), "전기료(억원/년)": round(r["cost_eok"], 2), "탄소(tCO2e/년)": round(r["carbon_t"]),
                    "물(m3/년)": round(r["water_m3"]), "설비투자(억원)": round(r["capex_eok"], 1), "연 총비용(억원)": round(r["total_ann_eok"], 2)})
    for r in R["power"]:
        out.append({"구분": "전원", "방식": r["name"], "전기료(억원/년)": round(r["energy_cost_eok"], 2), "탄소(tCO2e/년)": round(r["carbon_t"]),
                    "확보기간(개월)": r["lead_months"], "지연(개월)": r["delay_months"], "지연비용(억원)": round(r["delay_cost_eok"], 1)})
    for it in R["checklist"]["items"]:
        out.append({"구분": "점검표(참고용)", "방식": it["항목"], "점수": round(it["점수"], 1), "비고": it["비고"]})
    if R.get("uncertainty"):
        for u in R["uncertainty"]["oat"]:
            out.append({"구분": "불확실성", "방식": u["항목"], "전기료(억원/년)": f"{u['전기료_낮음']:.1f} ~ {u['전기료_높음']:.1f}",
                        "탄소(tCO2e/년)": f"{u['탄소_낮음']:,.0f} ~ {u['탄소_높음']:,.0f}",
                        "지연비용(억원)": f"{u['지연비용_낮음']:.1f} ~ {u['지연비용_높음']:.1f}"})
    return out
