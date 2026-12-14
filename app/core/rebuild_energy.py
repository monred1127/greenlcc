"""서울 재건축 에너지 절감 예측 (스크리닝, Streamlit 의존 없음).

자료: K-apt 공개 관리비 집계(app/data/kapt_seoul_energy.csv). 값은 모두 원/㎡(주거전용면적 기준)이며 '비용'이지 에너지량이 아님.

모형 (곱셈 분해, 항목 k = 난방·급탕·가스·전기·수도)
  기대비용(구 g, 준공연대 d, 난방방식 h, 월 m, 항목 k) = B[d,h,m,k] x F[g,h,k]
  B : 서울 전체 '준공연대 x 난방방식 x 월' 표 (decade_month). 음수는 0으로 clip, 10·11월은 9월~12월 선형 보간.
  F : 구 계수 = (구 평균 / 서울 평균, 같은 난방방식·월) / (그 구의 준공연대 구성이 만드는 기대비)
      을 n/(n+k) 로 서울 평균(1) 쪽에 수축(shrink).
  열에너지 = 난방 + 급탕 + 가스 (난방방식 간 비교용). 개별난방은 세대 직접납부 가스를 (옵션) 지역난방 값 x 비율로 보정.
총 관리비는 3,150개 단지 목록으로 log(원/㎡) ~ 구 + 준공연대 + 난방방식 + log(전용면적) OLS (numpy).
재건축 절감 = 같은 구, 2010+ 준공, 재건축 후 난방방식의 기대비용과의 차이(데이터) / 난방·급탕 저감률(공학 교차검증).
"""
import os
from functools import lru_cache

import numpy as np
import pandas as pd

from . import db, economics

CSV = os.path.join(db.DATA_DIR, "kapt_seoul_energy.csv")
DECADES = ["pre1990", "1990s", "2000s", "2010+"]
DEC_LABEL = {"pre1990": "1990년 이전", "1990s": "1990년대", "2000s": "2000년대", "2010+": "2010년 이후"}
DEC_YEAR = {"pre1990": 1985, "1990s": 1995, "2000s": 2005, "2010+": 2015}
HEATS = ["individual", "central", "district"]
HEAT_LABEL = {"individual": "개별난방", "central": "중앙난방", "district": "지역난방", "all": "전체 평균"}
ITEMS = ["난방", "급탕", "가스", "전기", "수도"]
RAW = {  # 원자료 열 -> (항목)
    "heating_common_per_m2": "난방", "heating_unit_per_m2": "난방", "hot_water_per_m2": "급탕", "gas_per_m2": "가스",
    "elec_common_per_m2": "전기", "elec_unit_per_m2": "전기", "water_common_per_m2": "수도", "water_unit_per_m2": "수도",
}
RAWCOLS = list(RAW)
HEAT_ITEMS = ["난방", "급탕", "가스"]
# ym -> 달력월 (2025-12 ~ 2026-09 만 사용)
USE_YM = {"2025-12": 12, **{f"2026-{m:02d}": m for m in range(1, 10)}}
GU_MONTHS = {"individual": [1, 4, 7], "central": [1, 4, 7], "district": [1, 4, 7], "all": list(range(1, 10)) + [12]}


def _merge_numbers(dst, src):
    """src 의 값(note·source 제외)을 dst 에 깊게 합친다."""
    for k, v in src.items():
        if k in ("note", "source", "sources"):
            continue
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge_numbers(dst[k], v)
        else:
            dst[k] = v


def defaults():
    """JSON 기본값. '구역__부분' 형태의 구역(예: economics__years)은 출처가 다른 값을 따로 표기하려고 나눈 것이며
    여기서 원래 구역(economics)에 합쳐 돌려준다(출처 표기 단위만 다르고 코드는 같은 키를 쓴다)."""
    d = db.load("rebuild_energy_defaults.json")
    for k in [k for k in d if "__" in k]:
        _merge_numbers(d.setdefault(k.split("__")[0], {}), d.pop(k))
    return d


def decade_of(year):
    y = int(year)
    return "pre1990" if y < 1990 else "1990s" if y < 2000 else "2000s" if y < 2010 else "2010+"


# ---------------------------------------------------------------- 기본 헬퍼 (순수 함수)
def clip_nonneg(x):
    """음수(예: 급탕 공용 조정분)·결측은 0으로. 스칼라/배열 모두."""
    a = np.nan_to_num(np.asarray(x, dtype=float), nan=0.0)
    a = np.maximum(a, 0.0)
    return float(a) if a.ndim == 0 else a


def heat_energy(items):
    """열에너지 = 난방 + 급탕 + 가스 (items: 항목->값/배열)."""
    return sum(np.asarray(items[k], dtype=float) for k in HEAT_ITEMS)


def fill_months(by_month):
    """{달력월: 값} (1~9, 12) -> 길이 12 배열(1월~12월). 10·11월은 9월~12월 선형 보간."""
    if not by_month:
        raise ValueError("월별 값이 하나도 없습니다.")
    a = np.full(12, np.nan)
    for m, v in by_month.items():
        a[m - 1] = v
    known = np.array([i for i in range(12) if not np.isnan(a[i])])
    return np.interp(np.arange(12), known, a[known])


def per_household(per_m2, unit_area):
    """원/㎡ -> 원/세대 (세대 전용면적 곱)."""
    return np.asarray(per_m2, dtype=float) * float(unit_area)


def savings(before, after):
    """항목별 절감 = 전 - 후 (양수=절감, 음수=증가). before/after: 항목->값."""
    return {k: before[k] - after[k] for k in before}


def sign_label(v, tol=1.0):
    return "절감" if v > tol else "증가(음의 절감)" if v < -tol else "변화 없음"


# ---------------------------------------------------------------- 데이터 로드·모형 구성
@lru_cache(maxsize=1)
def _load_df_cached():
    return pd.read_csv(CSV, encoding="utf-8-sig")


def load_df():
    """원자료 표의 복사본(호출자가 고쳐도 캐시가 오염되지 않음)."""
    return _load_df_cached().copy()


def _agg_cols(df):
    out = pd.DataFrame(index=df.index)
    for c, k in RAW.items():
        out[c] = clip_nonneg(df[c].values)
    return out


class Model:
    def __init__(self, df=None):
        df = load_df() if df is None else df
        cfg = defaults()
        self.cfg = cfg
        self.df = df
        self.base = {}      # (dec, heat) -> {raw_col: 12-array}
        self.gu_f = {}      # (gu, heat) -> {item: factor}
        self.gu_n = {}      # (gu, heat) -> n
        self._annual_cache = {}
        self._build_base(df)
        self.total_list = df[(df.row_type == "complex_month_total_only")].copy()
        self._build_gu_factors(df)
        self._fit_ols()

    # ---- B 표
    def _build_base(self, df):
        d = df[df.row_type == "decade_month"].copy()
        d = d[d.ym.isin(USE_YM)]
        d["m"] = d.ym.map(USE_YM)
        d[RAWCOLS] = _agg_cols(d)
        for (dec, h), g in d.groupby(["approval_decade", "heating_type"]):
            self.base[(dec, h)] = {c: fill_months(dict(zip(g.m, g[c]))) for c in RAWCOLS}
        self._robust_individual_base(df)

    def _robust_individual_base(self, df):
        """개별난방의 난방·급탕 기준값을 구 중앙값(연대 무관)으로 대체. 이유는 JSON individual_base.note."""
        ib = self.cfg["individual_base"]
        if ib["method"] != "median":
            return
        g = df[(df.row_type == "gu_month") & (df.heating_type == "individual") & (df.n_complexes >= ib["min_gu_complexes"])].copy()
        g["m"] = g.ym.map(USE_YM)
        g = g[g.m.isin(ib["months"])]
        g[RAWCOLS] = _agg_cols(g)
        months = sorted(ib["months"])
        for c in ("heating_common_per_m2", "heating_unit_per_m2", "hot_water_per_m2"):
            med = g.groupby("m")[c].median()
            arr = np.interp(np.arange(1, 13), months, [float(med[mm]) for mm in months], period=12)
            for dec in DECADES:
                if (dec, "individual") in self.base:
                    self.base[(dec, "individual")][c] = arr.copy()

    def annual_mean(self, dec, h, item):
        key = (dec, h, item)
        v = self._annual_cache.get(key)
        if v is None:
            b = self.base[(dec, h)]
            v = self._annual_cache[key] = float(sum(b[c].mean() for c, k in RAW.items() if k == item))
        return v

    # ---- 구 계수
    def _build_gu_factors(self, df):
        cfg = self.cfg["model"]
        K, (lo, hi), minb = cfg["shrink_k"], cfg["factor_clip"], cfg["min_base_won_m2"]
        mix_lo, mix_hi = cfg["mix_clip"]
        g = df[(df.row_type == "gu_month") & df.ym.isin(USE_YM)].copy()
        g["m"] = g.ym.map(USE_YM)
        g[RAWCOLS] = _agg_cols(g)
        tl = self.total_list[self.total_list.heating_type.isin(HEATS)]
        for h in HEATS + ["all"]:
            gh = g[(g.heating_type == h) & g.m.isin(GU_MONTHS[h])]
            if gh.empty:
                continue
            per = gh.groupby("gu").agg(n=("n_complexes", "mean"), **{c: (c, "mean") for c in RAWCOLS})
            seoul = {c: float((per[c] * per.n).sum() / per.n[per[c].notna()].sum()) for c in RAWCOLS}
            tlh = tl if h == "all" else tl[tl.heating_type == h]
            share_all = tlh.approval_decade.value_counts(normalize=True).to_dict()
            for gu, r in per.iterrows():
                sg = tlh[tlh.gu == gu].approval_decade.value_counts(normalize=True).to_dict()
                f = {}
                for k in ITEMS:
                    s_val = sum(seoul[c] for c, kk in RAW.items() if kk == k)
                    g_val = sum(r[c] for c, kk in RAW.items() if kk == k)
                    if h == "individual" and k in ("난방", "급탕") and self.cfg["individual_base"]["method"] == "median":
                        f[k] = 1.0  # 기준값이 이미 구 중앙값
                        continue
                    if not np.isfinite(s_val) or s_val < max(minb, 1e-9) or not np.isfinite(g_val) or not r.n > 0:
                        f[k] = 1.0
                        continue
                    raw = g_val / s_val
                    mix = 1.0
                    if sg:
                        num = sum(sg.get(dec, 0) * self.annual_mean(dec, h, k) for dec in DECADES if (dec, h) in self.base)
                        den = sum(share_all.get(dec, 0) * self.annual_mean(dec, h, k) for dec in DECADES if (dec, h) in self.base)
                        if den > 0 and num > 0:
                            mix = min(max(num / den, mix_lo), mix_hi)
                    adj = raw / mix
                    f[k] = float(min(max(1 + (adj - 1) * r.n / (r.n + K), lo), hi))
                self.gu_f[(gu, h)] = f
                self.gu_n[(gu, h)] = float(r.n)
        self.gus = sorted({gu for gu, _ in self.gu_f})

    def gu_factor(self, gu, h):
        return dict(self.gu_f.get((gu, h)) or {k: 1.0 for k in ITEMS})  # 복사본: 호출자가 고쳐도 모형이 오염되지 않음

    # ---- OLS (총 관리비)
    def _fit_ols(self):
        t = self.total_list
        lo, hi = self.cfg["model"]["ols_trim_won_m2"]
        lo = max(lo, 1.0)  # log(0) = -inf 방지
        t = t[t.heating_type.isin(HEATS) & t.total_mgmt_fee_per_m2.between(lo, hi) & (t.mgmt_area_m2 > 0)
              & t.approval_decade.isin(DECADES) & t.gu.notna()]
        self.ols_gus = sorted(t.gu.unique())
        self.ols_n = len(t)
        X = self._xmat(t.gu.values, t.approval_decade.values, t.heating_type.values, t.mgmt_area_m2.values)
        y = np.log(t.total_mgmt_fee_per_m2.values)
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        self.beta = beta
        pred = X @ beta
        ss = ((y - pred) ** 2).sum()
        self.ols_r2 = float(1 - ss / ((y - y.mean()) ** 2).sum())
        actual = np.exp(y)
        self.ols_mape = float(np.mean(np.abs(np.exp(pred) - actual) / actual) * 100)
        self.ols_names = (["const"] + [f"gu:{g}" for g in self.ols_gus[1:]] + [f"dec:{d}" for d in DECADES[1:]]
                          + [f"heat:{h}" for h in HEATS[1:]] + ["log_area"])

    def _xmat(self, gu, dec, heat, area):
        """설계행렬(벡터화). _xrow 와 같은 열 순서: 상수, 구(첫 구 제외), 연대(첫 연대 제외), 난방(첫 방식 제외), log(면적)."""
        gu, dec, heat = np.asarray(gu), np.asarray(dec), np.asarray(heat)
        cols = [np.ones(len(gu))]
        cols += [(gu == g).astype(float) for g in self.ols_gus[1:]]
        cols += [(dec == d).astype(float) for d in DECADES[1:]]
        cols += [(heat == h).astype(float) for h in HEATS[1:]]
        cols.append(np.log(np.maximum(np.asarray(area, dtype=float), 1.0)))
        return np.column_stack(cols)

    def _xrow(self, gu, dec, heat, area):
        x = [1.0]
        x += [1.0 if gu == g else 0.0 for g in self.ols_gus[1:]]
        x += [1.0 if dec == d else 0.0 for d in DECADES[1:]]
        x += [1.0 if heat == h else 0.0 for h in HEATS[1:]]
        x += [float(np.log(max(area, 1.0)))]
        return x

    def ols_total(self, gu, year, heat, area_total):
        """총 관리비 예측(원/㎡·월, 2026-01 수준; 장기수선충당금 등 포함). heat='all'은 개별난방 기준 근사 불가 -> 개별 사용."""
        if not np.isfinite(area_total):
            raise ValueError("면적이 유한한 수가 아닙니다.")
        h = heat if heat in HEATS else "individual"
        return float(np.exp(np.array(self._xrow(gu, decade_of(year), h, area_total)) @ self.beta))

    def ols_gu_effect(self):
        """구 효과(%) = exp(계수)-1, 첫 구(강남구 등)는 0."""
        out = {self.ols_gus[0]: 0.0}
        for i, g in enumerate(self.ols_gus[1:]):
            out[g] = float(np.exp(self.beta[1 + i]) - 1) * 100
        return out

    def districts(self):
        """지역난방 단지가 3개 이상 있는 구 (재건축 후 지역난방 기본값 판단)."""
        t = self.total_list
        c = t[t.heating_type == "district"].gu.value_counts()
        return sorted(c[c >= self.cfg["model"]["district_min_complexes"]].index)

    # ---- 기대 비용
    def cell(self, gu, dec, heat, indiv_corr=None, ratio=None):
        """(구, 연대, 난방방식) -> {항목: 12개월 원/㎡·월}, 보정 여부 포함."""
        cfg = self.cfg["individual_correction"]
        if indiv_corr is None:
            indiv_corr = cfg["on"]
        ratio = cfg["ratio"] if ratio is None else ratio
        b = self.base[(dec, heat)]
        f = self.gu_factor(gu, heat)
        out = {k: sum(b[c] * f[k] for c, kk in RAW.items() if kk == k) for k in ITEMS}
        corrected = False
        if heat == "individual" and indiv_corr and (dec, "district") in self.base:
            bd = self.base[(dec, "district")]
            fd = self.gu_factor(gu, "district")
            for k in ("난방", "급탕"):
                out[k] = out[k] + ratio * sum(bd[c] * fd[k] for c, kk in RAW.items() if kk == k)
            corrected = True
        return out, corrected

    def components(self, gu, dec, heat):
        """원자료 열 단위 기대비용(구 계수 적용, 보정 없음) {raw_col: 12-array} — 검증용."""
        f = self.gu_factor(gu, heat)
        return {c: self.base[(dec, heat)][c] * f[k] for c, k in RAW.items()}

    def predict(self, gu, year, heat, indiv_corr=None, ratio=None):
        dec = decade_of(year)
        monthly, corrected = self.cell(gu, dec, heat, indiv_corr, ratio)
        monthly["열에너지"] = heat_energy(monthly)
        monthly["합계"] = monthly["열에너지"] + monthly["전기"] + monthly["수도"]
        return {"gu": gu, "decade": dec, "heat": heat, "corrected": corrected, "monthly": monthly,
                "annual": {k: float(v.sum()) for k, v in monthly.items()}}


@lru_cache(maxsize=1)
def model():
    return Model()


def default_post_heat(gu, m=None):
    m = m or model()
    return "district" if gu in m.districts() else "individual"


# ---------------------------------------------------------------- 결과 환산·재건축 절감
def scale(annual, unit_area, households):
    """원/㎡·년 항목 -> 세대당 원/년, 단지 전체 원/년."""
    ph = {k: float(v) * unit_area for k, v in annual.items()}
    return ph, {k: v * households for k, v in ph.items()}


def engineering_after(before_annual, decade, d=None):
    """공학 교차검증: 같은 비용 기준에서 난방·급탕에만 저감률 적용 (그 외 항목은 변화 0으로 둠)."""
    e = (d or defaults())["engineering"]
    for r_ in (e["heating_reduction"][decade], e["hot_water_reduction"][decade]):
        if not 0.0 <= r_ <= 1.0:
            raise ValueError("난방·급탕 저감률은 0~1 사이여야 합니다.")
    after = dict(before_annual)
    after["난방"] = before_annual["난방"] * (1 - e["heating_reduction"][decade])
    after["급탕"] = before_annual["급탕"] * (1 - e["hot_water_reduction"][decade])
    after["열에너지"] = after["난방"] + after["급탕"] + after["가스"]
    after["합계"] = after["열에너지"] + after["전기"] + after["수도"]
    return after


def co2_kg_per_m2(annual, heat, d=None, factors=None):
    """원/㎡·년 비용 -> kgCO2/㎡·년 (예시 단가로 kWh 환산). 열: 지역난방=지역난방 계수, 그 외=가스 계수."""
    d = d or defaults()
    p = d["unit_prices_won_per_kwh"]
    if not all(np.isfinite(p[k]) and p[k] > 0 for k in ("electricity", "gas", "district_heat")):
        raise ValueError("에너지 단가는 0보다 커야 합니다.")
    f = factors or db.load("factors.json")["co2"]["KR"]
    fuel = "district_heat" if heat == "district" else "gas"
    heat_kwh = annual["열에너지"] / p[fuel]
    elec_kwh = annual["전기"] / p["electricity"]
    return {"열": heat_kwh * f[fuel], "전기": elec_kwh * f["electricity"], "열kWh": heat_kwh, "전기kWh": elec_kwh}


def _check_rebuild_inputs(m, gu, year, heat, post_heat, households, unit_area, discount, years, escalation, ratio):
    """잘못된 입력은 조용히 쓰레기값을 내지 않고 ValueError."""
    if gu not in m.gus:
        raise ValueError(f"알 수 없는 자치구: {gu!r}")
    for h in (heat, post_heat):
        if h not in HEATS and h != "all":
            raise ValueError(f"알 수 없는 난방방식: {h!r}")
    if not np.isfinite(year):
        raise ValueError("준공연도가 유한한 수가 아닙니다.")
    for name, v in (("세대수", households), ("평균 전용면적", unit_area)):
        if not np.isfinite(v) or v < 0:
            raise ValueError(f"{name}는 0 이상의 유한한 수여야 합니다.")
    if not np.isfinite(discount) or discount <= -1:
        raise ValueError("할인율은 -100%보다 커야 합니다.")
    if not np.isfinite(escalation) or escalation <= -1:
        raise ValueError("에너지가격 상승률은 -100%보다 커야 합니다.")
    if not np.isfinite(years) or years < 1 or years != int(years):
        raise ValueError("기간은 1 이상의 정수 연수여야 합니다.")
    if ratio is not None and (not np.isfinite(ratio) or ratio < 0):
        raise ValueError("보정 비율은 0 이상이어야 합니다.")


def rebuild_savings(gu, year, heat, post_heat, households, unit_area, discount=None, years=None, escalation=None,
                    indiv_corr=None, ratio=None, m=None):
    d = defaults()
    m = m or model()
    ec = d["economics"]
    discount = ec["discount"] if discount is None else discount
    years = ec["years"] if years is None else years
    escalation = ec["energy_escalation"] if escalation is None else escalation
    _check_rebuild_inputs(m, gu, year, heat, post_heat, households, unit_area, discount, years, escalation, ratio)
    b = m.predict(gu, year, heat, indiv_corr, ratio)
    a = m.predict(gu, DEC_YEAR["2010+"], post_heat, indiv_corr, ratio)
    eng = engineering_after(b["annual"], b["decade"], d)
    keys = ITEMS + ["열에너지", "합계"]
    sav_data = savings({k: b["annual"][k] for k in keys}, {k: a["annual"][k] for k in keys})
    sav_eng = savings({k: b["annual"][k] for k in keys}, {k: eng[k] for k in keys})
    with np.errstate(over="ignore", invalid="ignore"):
        af = economics.annuity_factor(discount, escalation, years)
    if not np.isfinite(af):
        raise ValueError("연금계수가 유한하지 않습니다(할인율·상승률·기간 조합이 너무 극단적).")
    res ={"before": b, "after": a, "eng_after": eng, "sav_data": sav_data, "sav_eng": sav_eng, "annuity": af,
           "unit_area": unit_area, "households": households, "area_total": unit_area * households}
    for name, s in (("data", sav_data), ("eng", sav_eng)):
        res[f"hh_{name}"] = {k: v * unit_area for k, v in s.items()}
        res[f"cx_{name}"] = {k: v * unit_area * households for k, v in s.items()}
        res[f"pv_{name}"] = {k: v * unit_area * households * af for k, v in s.items()}
    # CO2 (데이터 기반 시나리오: 전/후 비용 -> 예시 단가 -> kWh -> 계수)
    cb, ca = co2_kg_per_m2(b["annual"], heat, d), co2_kg_per_m2(a["annual"], post_heat, d)
    res["co2_before"] = cb["열"] + cb["전기"]
    res["co2_after"] = ca["열"] + ca["전기"]
    res["co2_reduction_kg_m2"] = res["co2_before"] - res["co2_after"]
    res["co2_reduction_t_complex"] = res["co2_reduction_kg_m2"] * res["area_total"] / 1000
    ce = co2_kg_per_m2(eng, heat, d)
    res["co2_reduction_eng_kg_m2"] = res["co2_before"] - (ce["열"] + ce["전기"])
    res["elec_common_note"] = sav_data["전기"] < 0
    return res


# ---------------------------------------------------------------- 구 비교
def region_table(decade, heat, indiv_corr=None, ratio=None, m=None):
    if decade not in DECADES:
        raise ValueError(f"알 수 없는 준공 연대: {decade!r}")
    if heat not in HEATS and heat != "all":
        raise ValueError(f"알 수 없는 난방방식: {heat!r}")
    if ratio is not None and (not np.isfinite(ratio) or ratio < 0):
        raise ValueError("보정 비율은 0 이상이어야 합니다.")
    if m is None or m is model():  # 기본 모형이면 캐시(화면 재실행마다 25구 x 예측을 반복하지 않음)
        return _region_table_cached(decade, heat, indiv_corr, ratio).copy()
    return _region_table(decade, heat, indiv_corr, ratio, m)


@lru_cache(maxsize=64)
def _region_table_cached(decade, heat, indiv_corr, ratio):
    return _region_table(decade, heat, indiv_corr, ratio, model())


def _region_table(decade, heat, indiv_corr, ratio, m):
    rows = []
    for gu in m.gus:
        p = m.predict(gu, DEC_YEAR[decade], heat, indiv_corr, ratio)
        rows.append({"구": gu, **{k: p["annual"][k] for k in ITEMS + ["열에너지", "합계"]}})
    return pd.DataFrame(rows)


def region_compare(heat, indiv_corr=None, ratio=None, m=None):
    """구 x (1990년 이전, 1990년대, 2010+) 합계(원/㎡·년), 구 순서는 1990년 이전 큰 순."""
    m = m or model()
    out = pd.DataFrame({"구": m.gus})
    for dec in ("pre1990", "1990s", "2010+"):
        out[DEC_LABEL[dec]] = region_table(dec, heat, indiv_corr, ratio, m)["합계"].values
    return out.sort_values(DEC_LABEL["pre1990"], ascending=False).reset_index(drop=True)


# ---------------------------------------------------------------- 검증 (14개 단지)
def validate(m=None, exclude_bad_area=True):
    """_validate 의 캐시 래퍼(기본 모형만). 표를 복사해 돌려준다."""
    if m is None or m is model():
        t, met = _validate_cached(exclude_bad_area)
        return t.copy(), met.copy()
    return _validate(m, exclude_bad_area)


@lru_cache(maxsize=2)
def _validate_cached(exclude_bad_area):
    return _validate(model(), exclude_bad_area)


def _validate(m, exclude_bad_area):
    """complex_month 14개 단지의 1~9월 항목별 실제(원/㎡·월 평균) vs 모형(관리비 청구분 기준, 개별 보정 끔).
    - 원자료 하위항목(예: 세대 전기)이 전 기간 0이면 '미보고'로 보고, 모형에서도 그 하위항목을 뺌
      (집계 평균이 보고한 단지만의 평균이기 때문).
    - exclude_bad_area: 세대당 전용면적이 JSON validation.min_area_per_household_m2 미만(면적 오류 의심)인 단지 제외.
    반환: (단지표, 항목별 지표 DataFrame)."""
    vc = defaults()["validation"]
    min_area, floor = vc["min_area_per_household_m2"], vc["mape_floor_won_m2"]
    cm = m.df[m.df.row_type == "complex_month"].copy()
    cm["mon"] = cm.ym.str[-2:].astype(int)
    cm = cm[(cm.mon <= 9) & (cm.mgmt_area_m2 > 0)]
    base_cols = ["heating_common", "heating_unit", "hot_water", "gas", "elec_common", "elec_unit", "water_common", "water_unit"]
    recs = []
    for cid, g in cm.groupby("complex_id"):
        r0 = g.iloc[0]
        area = float(r0.mgmt_area_m2)
        hh = float(r0.households) if pd.notna(r0.households) and r0.households else np.nan
        bad = bool(hh and area / hh < min_area)
        if bad and exclude_bad_area:
            continue
        months = sorted(g.mon)
        comps = m.components(r0.gu, decade_of(r0.approval_year), r0.heating_type)
        act = {k: 0.0 for k in ITEMS}
        pr = {k: 0.0 for k in ITEMS}
        for c in base_cols:
            vals = clip_nonneg(g[c].values)
            if vals.sum() <= 0 and c in ("elec_unit", "water_unit", "heating_unit"):
                continue  # 미보고 하위항목
            k = RAW[c + "_per_m2"]
            act[k] += float(vals.mean()) / area
            pr[k] += float(np.mean([comps[c + "_per_m2"][mm - 1] for mm in months]))
        act["열에너지"] = sum(act[k] for k in HEAT_ITEMS)
        pr["열에너지"] = sum(pr[k] for k in HEAT_ITEMS)
        rec = {"단지": r0.complex_name, "구": r0.gu, "준공": int(r0.approval_year), "난방방식": r0.heating_type}
        for k in ITEMS + ["열에너지"]:
            rec[f"{k}_실제"] = act[k]
            rec[f"{k}_모형"] = pr[k]
        recs.append(rec)
    tab = pd.DataFrame(recs)
    rows = []
    if tab.empty:
        return tab, pd.DataFrame([{"항목": k, "MAPE(%)": float("nan"), f"표본(실제>={floor:g}원)": 0, "WAPE(%)": float("nan"),
                                   "평균 실제": float("nan"), "평균 모형": float("nan")} for k in ITEMS + ["열에너지"]])
    for k in ITEMS + ["열에너지"]:
        a, p = tab[f"{k}_실제"].values, tab[f"{k}_모형"].values
        ok = a >= floor
        mape = float(np.mean(np.abs(p[ok] - a[ok]) / a[ok]) * 100) if ok.any() else float("nan")
        wape = float(np.abs(p - a).sum() / a.sum() * 100) if a.sum() > 0 else float("nan")
        rows.append({"항목": k, "MAPE(%)": mape, f"표본(실제>={floor:g}원)": int(ok.sum()), "WAPE(%)": wape,
                     "평균 실제": float(a.mean()), "평균 모형": float(p.mean())})
    return tab, pd.DataFrame(rows)

# ---------------------------------------------------------------- CSV
def result_csv(res):
    b, a, e = res["before"], res["after"], res["eng_after"]
    rows = []
    for k in ITEMS + ["열에너지", "합계"]:
        rows.append({"항목": k, "전_원/㎡·년": b["annual"][k], "후(데이터)_원/㎡·년": a["annual"][k],
                     "후(공학)_원/㎡·년": e[k], "절감(데이터)_원/㎡·년": res["sav_data"][k],
                     "절감(공학)_원/㎡·년": res["sav_eng"][k], "세대당 절감(데이터)_원/년": res["hh_data"][k],
                     "세대당 절감(공학)_원/년": res["hh_eng"][k], "단지 절감(데이터)_원/년": res["cx_data"][k],
                     "단지 절감(공학)_원/년": res["cx_eng"][k], "PV(데이터)_원": res["pv_data"][k], "PV(공학)_원": res["pv_eng"][k]})
    return pd.DataFrame(rows)


