"""ASHRAE 기후 설계조건: EPW 머리말(DESIGN CONDITIONS = ASHRAE Handbook—Fundamentals Ch.14 관측소 값) 해석,
N년 재현기간 극한기온, 습공기 물성, 관측소 대표성(거리·표고차) 검토.

구분 원칙
- '공식'   : EPW 머리말에 수록된 ASHRAE Handbook 설계조건(관측소 장기 관측 통계) - 판(2009/2013/2017/2021/2025) 표기
- '추정'   : 머리말에 값이 없어 TMY 시간별 자료의 백분위수로 계산한 값(대표년 자료이므로 극한값 과소평가 가능)
- 극한기온(N=5/10/20/50년)은 설비 용량(피크부하) 산정용 설계일(Design Day)에만 사용하며, 연간 에너지 해석(8,760시간)은
  항상 TMY/EPW 시간별 자료를 사용한다(극한기온을 연중 적용하지 않음).
"""
import math

import numpy as np

HEAT_KEYS = ["coldest_month", "db996", "db990", "dp996", "hr996", "mcdb_dp996", "dp990", "hr990", "mcdb_dp990",
             "ws004_cm", "mcdb_ws004", "ws010_cm", "mcdb_ws010", "mcws_db996", "pcwd_db996"]
COOL_KEYS = ["hottest_month", "db_range", "db004", "mcwb_db004", "db010", "mcwb_db010", "db020", "mcwb_db020",
             "wb004", "mcdb_wb004", "wb010", "mcdb_wb010", "wb020", "mcdb_wb020", "mcws_db004", "pcwd_db004",
             "dp004", "hr_dp004", "mcdb_dp004", "dp010", "hr_dp010", "mcdb_dp010", "dp020", "hr_dp020", "mcdb_dp020",
             "enth004", "mcdb_enth004", "enth010", "mcdb_enth010", "enth020", "mcdb_enth020"]


def _f(x):
    try:
        return float(x)
    except Exception:
        return None


def gumbel_factor(n):
    """ASHRAE HOF Ch.14 식: Tn = M ± F·s,  F = -(√6/π)·(0.5772 + ln ln(n/(n-1)))"""
    return -math.sqrt(6) / math.pi * (0.5772 + math.log(math.log(n / (n - 1.0))))


def parse_design_conditions(epw_path):
    """EPW 2번째 줄(DESIGN CONDITIONS) → dict. 값이 없으면 {'available': False}."""
    with open(epw_path, encoding="latin-1") as f:
        f.readline()
        line = f.readline().strip()
    parts = [p.strip() for p in line.split(",")]
    out = {"available": False, "raw": line}
    if len(parts) < 10 or parts[0].upper() != "DESIGN CONDITIONS" or parts[1] in ("0", ""):
        return out
    try:
        ih, ic, ie = parts.index("Heating"), parts.index("Cooling"), parts.index("Extremes")
    except ValueError:
        return out
    out["source"] = parts[2]
    yr = [t for t in parts[2].replace("-", " ").split() if t.isdigit() and len(t) == 4]
    out["edition"] = yr[0] if yr else ""
    hv, cv, ev = parts[ih + 1:ic], parts[ic + 1:ie], parts[ie + 1:]
    heat = {k: _f(v) for k, v in zip(HEAT_KEYS, hv)}
    cool = {k: _f(v) for k, v in zip(COOL_KEYS, cv)}
    ext = {}
    e = [_f(v) for v in ev]
    if len(e) >= 27:        # 2017판 이후: WS×3, DB(평균 최저·최고, 표준편차×2, n=5/10/20/50), WB(동일 구성); 연최대 WB는 Cooling 끝
        ext.update(ws010=e[0], ws025=e[1], ws050=e[2], db_min_mean=e[3], db_max_mean=e[4], db_min_sd=e[5], db_max_sd=e[6])
        for j, n in enumerate((5, 10, 20, 50)):
            ext[f"db_min_n{n}"], ext[f"db_max_n{n}"] = e[7 + 2 * j], e[8 + 2 * j]
        ext.update(wb_min_mean=e[15], wb_max_mean=e[16], wb_min_sd=e[17], wb_max_sd=e[18])
        for j, n in enumerate((5, 10, 20, 50)):
            ext[f"wb_min_n{n}"], ext[f"wb_max_n{n}"] = e[19 + 2 * j], e[20 + 2 * j]
        if len(cv) > len(COOL_KEYS):
            ext["wb_max"] = _f(cv[len(COOL_KEYS)])
    elif len(e) >= 16:      # 2009/2013판: WS×3, 연최대 WB, DB 평균 최저·최고, 표준편차×2, n=5/10/20/50
        ext.update(ws010=e[0], ws025=e[1], ws050=e[2], wb_max=e[3], db_min_mean=e[4], db_max_mean=e[5], db_min_sd=e[6], db_max_sd=e[7])
        for j, n in enumerate((5, 10, 20, 50)):
            ext[f"db_min_n{n}"], ext[f"db_max_n{n}"] = e[8 + 2 * j], e[9 + 2 * j]
    else:
        return out
    if heat.get("db996") is None or cool.get("db004") is None:
        return out
    out.update(available=True, heating=heat, cooling=cool, extremes=ext)
    return out


# ------------------------------------------------------------------ 습공기
def psat(t):
    """포화수증기압 Pa (Magnus)."""
    return 610.94 * math.exp(17.625 * t / (t + 243.04))


def hum_ratio(t_dp, p=101325.0):
    pw = psat(t_dp)
    return 0.622 * pw / max(p - pw, 1.0)


def hum_ratio_from_wb(tdb, twb, p=101325.0):
    ws = 0.622 * psat(twb) / (p - psat(twb))
    return max(((2501 - 2.326 * twb) * ws - 1.006 * (tdb - twb)) / (2501 + 1.86 * tdb - 4.186 * twb), 0.0)


def rel_hum(tdb, w, p=101325.0):
    pw = w * p / (0.622 + w)
    return min(100.0, 100.0 * pw / psat(tdb))


def enthalpy(tdb, w):
    return 1.006 * tdb + w * (2501 + 1.86 * tdb)       # kJ/kg


def std_pressure(elev):
    return 101325.0 * (1 - 2.25577e-5 * elev) ** 5.2559


def state_point(tdb, twb, elev=0.0):
    p = std_pressure(elev)
    w = hum_ratio_from_wb(tdb, twb, p)
    return {"tdb": tdb, "twb": twb, "w_g_kg": w * 1000, "rh": rel_hum(tdb, w, p), "h_kj_kg": enthalpy(tdb, w)}


# ------------------------------------------------------------------ 종합
def estimate_from_hourly(wx):
    """머리말에 설계조건이 없을 때: 시간별 자료 백분위수(추정)."""
    t = wx.tdb
    from .energy import wetbulb
    wb = wetbulb(t, wx.rh)
    heat = {"db996": float(np.percentile(t, 0.4)), "db990": float(np.percentile(t, 1.0)),
            "coldest_month": int(np.argmin(wx.monthly_mean(t))) + 1}
    cool = {"hottest_month": int(np.argmax(wx.monthly_mean(t))) + 1}
    for tag, q in (("004", 99.6), ("010", 99.0), ("020", 98.0)):
        thr = np.percentile(t, q)
        m = t >= thr
        cool["db" + tag], cool["mcwb_db" + tag] = float(thr), float(wb[m].mean())
        thw = np.percentile(wb, q)
        cool["wb" + tag], cool["mcdb_wb" + tag] = float(thw), float(t[wb >= thw].mean())
    d = t.reshape(365, 24)
    hm = cool["hottest_month"]
    from .weather import MONTH_OF_HOUR
    dm = d[MONTH_OF_HOUR.reshape(365, 24)[:, 0] == hm - 1]
    cool["db_range"] = float((dm.max(axis=1) - dm.min(axis=1)).mean())
    return heat, cool


def design_summary(wx, epw_path=None):
    """화면·보고서·설계일 해석용 설계조건 종합. 각 값에 status(공식/추정)를 붙인다."""
    dc = parse_design_conditions(epw_path or wx.path)
    hdd18 = float(np.clip(18.3 - wx.tdb, 0, None).sum() / 24)
    cdd10 = float(np.clip(wx.tdb - 10, 0, None).sum() / 24)
    cdd18 = float(np.clip(wx.tdb - 18.3, 0, None).sum() / 24)
    out = {"station": wx.city, "wmo": wx.wmo, "lat": wx.lat, "lon": wx.lon, "elev": wx.elev, "tz": wx.tz,
           "data_source": wx.source, "hdd18": hdd18, "cdd10": cdd10, "cdd18": cdd18,
           "hdd_note": "HDD18.3·CDD10·CDD18.3은 EPW(대표년) 시간별 자료로 계산",
           "annual_mean_t": float(wx.tdb.mean()), "annual_mean_rh": float(wx.rh.mean())}
    if dc["available"]:
        out.update(status="공식(ASHRAE Handbook 수록값, EPW 머리말)", source=dc["source"], edition=dc["edition"],
                   heating=dc["heating"], cooling=dc["cooling"], extremes=dc["extremes"])
    else:
        heat, cool = estimate_from_hourly(wx)
        out.update(status="추정(EPW 시간별 자료 백분위수 - ASHRAE 수록값 없음)", source="EPW hourly percentile", edition="",
                   heating=heat, cooling=cool, extremes={})
    ex = out["extremes"]
    # N년 극한: 수록값이 없고 평균·표준편차가 있으면 Gumbel 식으로 산정(계산값)
    if ex.get("db_min_mean") is not None:
        for n in (5, 10, 20, 50):
            F = gumbel_factor(n)
            ex.setdefault(f"db_min_n{n}", ex["db_min_mean"] - F * ex["db_min_sd"])
            ex.setdefault(f"db_max_n{n}", ex["db_max_mean"] + F * ex["db_max_sd"])
    out["extremes_available"] = ex.get("db_min_n50") is not None
    c = out["cooling"]
    pts = {}
    for tag, lab in (("004", "0.4%"), ("010", "1%"), ("020", "2%")):
        if c.get("db" + tag) is not None and c.get("mcwb_db" + tag) is not None:
            pts[lab] = state_point(c["db" + tag], c["mcwb_db" + tag], wx.elev)
    out["cooling_points"] = pts
    return out


def design_options(ds):
    """사용자가 선택할 수 있는 난방·냉방 설계 외기조건 목록."""
    h, c, e = ds["heating"], ds["cooling"], ds["extremes"]
    heat = [("99.6%", h.get("db996"), "ASHRAE 난방 설계 99.6% (연 35시간 초과 허용)"), ("99%", h.get("db990"), "ASHRAE 난방 설계 99%")]
    cool = [("0.4%", c.get("db004"), c.get("mcwb_db004"), "ASHRAE 냉방 설계 0.4% DB/MCWB"),
            ("1%", c.get("db010"), c.get("mcwb_db010"), "ASHRAE 냉방 설계 1% DB/MCWB"),
            ("2%", c.get("db020"), c.get("mcwb_db020"), "ASHRAE 냉방 설계 2% DB/MCWB")]
    for n in (5, 10, 20, 50):
        if e.get(f"db_min_n{n}") is not None:
            heat.append((f"N={n}년", e[f"db_min_n{n}"], f"{n}년 재현기간 극한 최저 건구온도"))
            # 극한 최고온도와 동시 습구: 0.4% MCWB에 건구 상승분의 1/3을 가산(근사, 추정) - 수록 극한 WB 상한 적용
            mc = c.get("mcwb_db004")
            if mc is not None:
                mc = mc + (e[f"db_max_n{n}"] - c["db004"]) / 3.0
                if e.get(f"wb_max_n{n}") is not None:
                    mc = min(mc, e[f"wb_max_n{n}"])
            cool.append((f"N={n}년", e[f"db_max_n{n}"], mc, f"{n}년 재현기간 극한 최고 건구온도 (동시 습구온도는 추정)"))
    return {"heating": [x for x in heat if x[1] is not None], "cooling": [x for x in cool if x[1] is not None]}


def pick(ds, heat_key="99.6%", cool_key="0.4%"):
    """선택한 설계조건 → 설계일 입력값."""
    op = design_options(ds)
    h = next((x for x in op["heating"] if x[0] == heat_key), op["heating"][0])
    c = next((x for x in op["cooling"] if x[0] == cool_key), op["cooling"][0])
    cm = ds["cooling"]
    return {"heat_key": h[0], "heat_db": h[1], "heat_ws": ds["heating"].get("mcws_db996") or 3.0,
            "cool_key": c[0], "cool_db": c[1], "cool_wb": c[2] if c[2] is not None else c[1] - 8.0,
            "cool_range": cm.get("db_range") or 9.0, "cool_month": int(cm.get("hottest_month") or 7),
            "heat_month": int(ds["heating"].get("coldest_month") or 1), "cool_ws": cm.get("mcws_db004") or 3.0}


def representativeness(site_lat, site_lon, site_elev, st):
    """관측소 대표성: 거리·표고차 평가와 표고 보정 제안(추정, 표준대기 감률 6.5K/km)."""
    from .sitedb import haversine
    dist = haversine(site_lat, site_lon, st["lat"], st["lon"])
    de = None if site_elev is None else site_elev - st["elev"]
    notes, level = [], "양호"
    if dist > 50:
        level = "주의"
        notes.append(f"관측소까지 {dist:.0f} km - 지역 기후 차이(해안/내륙, 도심 열섬) 검토 필요")
    if dist > 150:
        level = "부적합 가능"
    if de is not None and abs(de) > 150:
        level = "주의" if level == "양호" else level
        notes.append(f"표고차 {de:+.0f} m - 기온 약 {-6.5 * de / 1000:+.1f} K 차이 예상(표준대기 감률 6.5 K/km, 추정)")
    if de is not None and abs(de) > 400:
        level = "부적합 가능"
    if not notes:
        notes.append("거리 50 km 이내·표고차 150 m 이내 - 일반적으로 대표성 양호(ASHRAE 지침 수준의 경험적 판단)")
    return {"dist_km": dist, "elev_diff_m": de, "level": level, "notes": notes,
            "lapse_dt": None if de is None else -6.5 * de / 1000.0}
