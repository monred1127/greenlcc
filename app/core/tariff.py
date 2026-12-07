"""에너지 요금 계산 (기본요금·최대수요전력·시간대별 요금·세금 반영).

bill(): 시간별 전력 프로파일 + 월별 연료 → 연간 요금 내역(정밀·보고용)
linear_rates(): 최적화용 선형 근사(용도별 시간대 비중 × 단가)
"""
import numpy as np

from . import db
from .weather import MONTH_OF_HOUR, HOUR_OF_DAY, DAY_OF_YEAR

KR_BILL_MONTHS = [11, 0, 1, 6, 7, 8]   # 12·1·2·7·8·9월 (0-index)


def tariff_data(country):
    return db.load("tariffs.json")[country]


RESI_KEY = {"KR": "residential_low", "US": "eia_residential_avg", "NL": "nl_household"}


def is_resi(inp):
    return bool(inp) and inp.get("project", {}).get("use") in ("house", "residential")


def gas_data(country, inp=None):
    T = tariff_data(country)
    return T["gas_residential"] if is_resi(inp) and "gas_residential" in T else T["gas"]


def kr_resi_month(t, kwh, month0):
    """주택용 누진제 1세대 1개월 요금(기본+전력량, 세금 전). month0: 0~11."""
    tiers = t["tiers_summer"] if (month0 + 1) in t["summer_months"] else t["tiers_other"]
    add = sum(t.get("adders_per_kwh", {}).values())
    basic, energy, prev = tiers[0][1], 0.0, 0.0
    for upper, b, rate in tiers:
        if kwh > prev:
            energy += (min(kwh, upper) - prev) * (rate + add)
            basic = b
        prev = upper
    return basic + energy


def kr_resi_total(t, m_net_total, inp):
    """주택용 누진제 연간 전기요금(세금 포함). m_net_total: 건물 전체 월별 순사용량(kWh, 태양광 상계 후)."""
    pr = (inp or {}).get("prices", {})
    hh = max(int((inp or {}).get("project", {}).get("households") or 1), 1)
    m = np.clip(np.asarray(m_net_total, float), 0, None) / hh
    base = sum(kr_resi_month(t, m[k], k) for k in range(12)) * hh
    return base * (1 + t["taxes"]["power_fund"] + (t["taxes"]["vat"] if pr.get("include_vat", True) else 0))


def kr_resi_marginal(t, kwh, month0):
    tiers = t["tiers_summer"] if (month0 + 1) in t["summer_months"] else t["tiers_other"]
    add = sum(t.get("adders_per_kwh", {}).values())
    return next(rate for upper, _, rate in tiers if kwh <= upper) + add


def choose_elec_tariff(country, peak_kw, inp=None):
    t = tariff_data(country)["electricity"]
    key = (inp or {}).get("prices", {}).get("elec_tariff") if inp else None
    if key and key in t:
        return key
    if is_resi(inp) and RESI_KEY[country] in t:
        return RESI_KEY[country]
    if country == "KR":
        return "general_eul_hvA_opt2" if peak_kw / 0.8 >= 300 else "general_gap1_low"
    if country == "US":
        return "eia_commercial_avg"
    return "nl_business"


def _kr_season(m):
    mm = m + 1
    return "summer" if mm in (6, 7, 8) else ("winter" if mm in (11, 12, 1, 2) else "spring_fall")


def kr_period_hourly(t):
    """8760 시간대 구분(off/mid/peak), 일요일 전일 경부하, 토요일 최대→중간 (KEPCO 기준 근사)."""
    per = np.empty(8760, dtype=object)
    dow = DAY_OF_YEAR % 7
    for i in range(8760):
        m = MONTH_OF_HOUR[i]
        h = HOUR_OF_DAY[i]
        tbl = t["periods"]["winter"] if _kr_season(m) == "winter" else t["periods"]["summer_spring_fall"]
        p = "off" if h in tbl["off"] else ("peak" if h in tbl["peak"] else "mid")
        if dow[i] == 6:
            p = "off"
        elif dow[i] == 5 and p == "peak":
            p = "mid"
        per[i] = p
    return per


_PER_CACHE = {}


def kr_rate_hourly(t):
    key = t["label"]
    if key in _PER_CACHE:
        return _PER_CACHE[key]
    if t["type"] == "tou":
        per = kr_period_hourly(t)
        r = np.array([t["energy"][_kr_season(MONTH_OF_HOUR[i])][per[i]] for i in range(8760)])
    else:
        r = np.array([t["energy"][_kr_season(MONTH_OF_HOUR[i])] for i in range(8760)])
    r = r + sum(t.get("adders_per_kwh", {}).values())
    _PER_CACHE[key] = r
    return r


def _nl_banded(q, bands):
    tot, prev = 0.0, 0.0
    for upper, rate in bands:
        seg = max(0.0, min(q, upper) - prev)
        tot += seg * rate
        prev = upper
        if q <= upper:
            break
    return tot


def bill(country, elec_h, pv_h, fuel_kwh, dh_kwh, inp, water_m3=0.0, tariff_key=None):
    """연간 요금 내역. elec_h: 시간별 전력(kW), pv_h: 시간별 PV(kWh)."""
    T = tariff_data(country)
    pr = inp.get("prices", {}) if inp else {}
    sc = np.minimum(pv_h, elec_h)               # 자가소비
    export = pv_h - sc
    net = elec_h - sc
    monthly_peak = np.array([net[MONTH_OF_HOUR == m].max() for m in range(12)])
    key = tariff_key or choose_elec_tariff(country, monthly_peak.max(), inp)
    t = T["electricity"][key]
    out = {"tariff": t["label"], "tariff_key": key, "currency": T["currency"], "items": {}}
    it = out["items"]
    if pr.get("custom_elec_kwh"):
        it["전력량요금(사용자 단가)"] = net.sum() * pr["custom_elec_kwh"]
        it["기본/수요요금(사용자)"] = (pr.get("custom_demand_kw") or 0) * monthly_peak.sum()
        out["tariff"] = "사용자 지정 단가"
    elif country == "KR" and t["type"] == "kr_residential":
        # 주택용 누진제: 세대별 월 사용량 기준. 태양광은 상계거래(월 순사용량 = 수전 − 잉여, 음수는 0)
        hh = max(int((inp or {}).get("project", {}).get("households") or 1), 1)
        m_net = np.bincount(MONTH_OF_HOUR, weights=elec_h - pv_h, minlength=12)
        m_net = np.clip(m_net, 0, None) / hh
        base = sum(kr_resi_month(t, m_net[m], m) for m in range(12)) * hh
        it[f"주택용 누진요금(기본+전력량, {hh}세대)"] = base
        it["전력산업기반기금"] = base * t["taxes"]["power_fund"]
        if pr.get("include_vat", True):
            it["부가가치세"] = base * t["taxes"]["vat"]
        export = export * 0.0          # 상계 처리했으므로 별도 판매수익 없음
    elif country == "KR":
        rate = kr_rate_hourly(t)
        energy = float((net * rate).sum())
        bd = max(monthly_peak[KR_BILL_MONTHS].max(), monthly_peak.max() * 0.3)
        basic = t["basic_per_kw_month"] * bd * 12
        base = energy + basic
        it["기본요금"] = basic
        it["전력량요금(기후환경·연료비조정 포함)"] = energy
        it["전력산업기반기금"] = base * t["taxes"]["power_fund"]
        if pr.get("include_vat", True):
            it["부가가치세"] = base * t["taxes"]["vat"]
    elif country == "US":
        it["Energy charge"] = net.sum() * t["per_kwh"]
        it["Demand charge"] = t.get("basic_per_kw_month", 0) * monthly_peak.sum()
        it["Fixed charge"] = t.get("fixed_month", 0) * 12
    else:  # NL
        q = float(net.sum())
        hh = max(int((inp or {}).get("project", {}).get("households") or 1), 1) if t.get("force_vat") else 1   # 가정용: 세대(연결)별 구간세·감면
        it["Leveringstarief (공급)"] = q * t["supply_per_kwh"]
        it["Energiebelasting 2026"] = _nl_banded(q / hh, t["eb_bands"]) * hh
        it["Belastingvermindering"] = -t["tax_reduction_year"] * hh
        it["Netbeheer (계통, kW)"] = t["network_per_kw_year"] * monthly_peak.max() + t["fixed_year"] * hh
        if pr.get("include_vat", False) or t.get("force_vat"):
            it["BTW 21%"] = 0.21 * sum(it.values())
    it["PV 잉여전력 판매(-)"] = -export.sum() * T.get("pv_export_per_kwh", 0.0)
    # 연료
    g = gas_data(country, inp)
    if fuel_kwh > 0:
        if pr.get("custom_gas_kwh"):
            it["가스(사용자 단가)"] = fuel_kwh * pr["custom_gas_kwh"]
        elif country == "KR":
            gas = fuel_kwh * 3.6 * g["per_mj"] + g.get("fixed_month", 0) * 12 * (max(int((inp or {}).get("project", {}).get("households") or 1), 1) if is_resi(inp) else 1)
            it["가스요금"] = gas * (1 + (g["taxes"].get("vat", 0) if pr.get("include_vat", True) else 0))
        elif country == "US":
            it["Natural gas"] = fuel_kwh * g["per_kwh"] + g.get("fixed_month", 0) * 12
        else:
            m3 = fuel_kwh / g["kwh_per_m3"]
            vat = 1.21 if g.get("force_vat") else 1.0
            it["Gas levering"] = (m3 * g["supply_per_m3"] + g["fixed_year"]) * vat
            it["Gas energiebelasting"] = _nl_banded(m3, g["eb_bands_m3"]) * vat
    if dh_kwh > 0:
        dh = T["district_heat"]
        it["지역난방/냉방"] = dh_kwh * dh["per_kwh"] + dh.get("fixed_month", 0) * 12
    out["energy_total"] = float(sum(it.values()))
    out["water"] = water_m3 * T["water"]["per_m3"]
    out["peak_kw"] = float(monthly_peak.max())
    out["monthly_peak_kw"] = monthly_peak
    out["pv_self_kwh"] = float(sc.sum())
    out["pv_export_kwh"] = float(export.sum())
    out["net_import_kwh"] = float(net.sum())
    return out


MONTH_STARTS = np.concatenate([[0], np.cumsum(np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]) * 24)[:-1]])


def demand_cost(net_h, coef, mode):
    """수요요금: bill()과 동일한 규칙(월별 최대수요 기반)."""
    mp = np.maximum.reduceat(net_h, MONTH_STARTS)
    if mode == "monthly_sum":
        return coef * mp.sum()
    if mode == "kr":
        return coef * 12 * max(mp[KR_BILL_MONTHS].max(), mp.max() * 0.3)
    return coef * mp.max()


def effective_rates(country, inp, peak_kw):
    """최적화용: 시간별 전력단가 배열(세금 포함 배수), 수요요금 계수, 수요요금 방식."""
    T = tariff_data(country)
    pr = inp.get("prices", {})
    key = choose_elec_tariff(country, peak_kw, inp)
    t = T["electricity"][key]
    if pr.get("custom_elec_kwh"):
        return np.full(8760, pr["custom_elec_kwh"]), (pr.get("custom_demand_kw") or 0), key, "monthly_sum"
    if country == "KR" and t["type"] == "kr_residential":
        # 누진제 선형화: 기준설계의 세대별 월 사용량이 속한 구간의 한계단가(월별 상수). 고정비·구간 이동 오차는 Grid의 상수 보정과 최종 bill()로 정리
        mult = 1 + t["taxes"]["power_fund"] + (t["taxes"]["vat"] if pr.get("include_vat", True) else 0)
        hh = max(int(inp.get("project", {}).get("households") or 1), 1)
        mk = inp.get("_base_monthly_kwh")
        r = np.empty(8760)
        for m in range(12):
            kwh = (mk[m] / hh) if mk is not None else 350.0
            r[MONTH_OF_HOUR == m] = kr_resi_marginal(t, kwh, m) * mult
        return r, 0.0, key, "monthly_sum"
    if country == "KR":
        mult = 1 + t["taxes"]["power_fund"] + (t["taxes"]["vat"] if pr.get("include_vat", True) else 0)
        return kr_rate_hourly(t) * mult, t["basic_per_kw_month"] * mult, key, "kr"
    if country == "US":
        return np.full(8760, t["per_kwh"]), t.get("basic_per_kw_month", 0), key, "monthly_sum"
    if t.get("force_vat"):      # NL 가정용: 1구간 세율 + 부가세
        return np.full(8760, (t["supply_per_kwh"] + t["eb_bands"][0][1]) * 1.21), 0.0, key, "annual_max"
    # NL: 연간 사용량 구간세는 대규모 사용자 기준 한계세율(50MWh~10GWh) 적용 근사
    marg = t["supply_per_kwh"] + t["eb_bands"][2][1]
    return np.full(8760, marg), t["network_per_kw_year"], key, "annual_max"


def fuel_rate(country, inp):
    T = tariff_data(country)
    pr = inp.get("prices", {})
    if pr.get("custom_gas_kwh"):
        return pr["custom_gas_kwh"]
    g = gas_data(country, inp)
    if country == "KR":
        return 3.6 * g["per_mj"] * (1 + (g["taxes"]["vat"] if pr.get("include_vat", True) else 0))
    if country == "US":
        return g["per_kwh"]
    return (g["supply_per_m3"] + g["eb_bands_m3"][0][1]) / g["kwh_per_m3"] * (1.21 if g.get("force_vat") else 1.0)


def dh_rate(country):
    return tariff_data(country)["district_heat"]["per_kwh"]


def water_rate(country):
    return tariff_data(country)["water"]["per_m3"]
