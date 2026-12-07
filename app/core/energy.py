"""에너지 계산 엔진.

- 간편 모드: ISO 52016-1/13790 월간 준정상(quasi-steady-state) 열수지 + EPW 시간별 일사로 냉난방 요구량 추정.
  ※ 통계적·공학적 추정모델이며 상세 동적 시뮬레이션과 동일한 정확도가 아님.
- 정밀 모드: EnergyPlus(IdealLoads) 시간별 냉난방 부하 → 동일한 설비 변환(plant) 로직 적용.
- 설비 변환: 열원 효율/COP(외기온도 보정), 송풍기(SFP), 펌프, 조명, 기기, 급탕, PV, 데이터센터 IT/냉각.
"""
import itertools

import numpy as np

from . import building, db
from .weather import MONTH_DAYS, MONTH_OF_HOUR, HOUR_OF_DAY, DAY_OF_YEAR

RHO_CP = 1200.0 / 3600.0   # W/(m³/h·K)
ELEC_EU = ["heat_e", "cool_e", "fan_e", "pump_e", "light_e", "equip_e", "dhw_e", "it_e", "ups_e", "dccool_e", "dcfan_e",
           "process_e", "misc_e"]
FUEL_EU = ["heat_g", "dhw_g"]
DH_EU = ["heat_dh", "dhw_dh", "cool_dc"]
ALL_EU = ELEC_EU + FUEL_EU + DH_EU
EU_LABEL = {"heat_e": "난방(전기)", "cool_e": "냉방", "fan_e": "송풍기", "pump_e": "펌프", "light_e": "조명",
            "equip_e": "기기/콘센트", "dhw_e": "급탕(전기)", "it_e": "IT 장비", "ups_e": "UPS 손실",
            "dccool_e": "서버실 냉각", "dcfan_e": "서버실 송풍(CRAH)", "heat_g": "난방(가스)", "dhw_g": "급탕(가스)",
            "heat_dh": "난방(지역난방)", "dhw_dh": "급탕(지역난방)", "cool_dc": "지역냉방",
            "process_e": "공정·서버실 부하", "misc_e": "기타(승강기·급수 등)"}
HVAC_SYSTEMS = {"vav_reheat": "VAV 재열 (VAV with reheat)", "fcu": "공조기(외기)+팬코일 (DOAS/AHU + FCU)",
                "doas_radiant": "외기전용+복사냉난방 (DOAS + radiant)", "vrf": "외기전용+EHP/VRF (DOAS + VRF)",
                "resi": "주거형: 바닥난방/개별 냉방 (Residential hydronic + split AC)"}


# ---------------------------------------------------------------- 스케줄
def _office_day(r, n, kind):
    """DOE/PNNL 상업용 프로토타입(Medium Office) 시간별 스케줄 형상을 운영시간(시작 기준 r, 운영 n시간)에 맞춰 변환.
    kind: 'wd'(운영일) / 'sat'(토요일 부분운영) / 'off'(휴일)."""
    if kind == "wd":
        if r < -2:
            return 0.0, 0.05, 0.40
        if r == -2:
            return 0.10, 0.10, 0.40
        if r == -1:
            return 0.20, 0.30, 0.40
        if r < n:
            lunch = (r == min(4, n // 2))
            return (0.50, 0.80, 0.80) if lunch else (0.95, 0.90, 0.90)
        k = r - n
        if k == 0:
            return 0.30, 0.50, 0.50
        if k <= 3:
            return 0.10, 0.30, 0.40
        if k <= 5:
            return 0.05, 0.20, 0.40
        return 0.0, 0.05, 0.40
    if kind == "sat":
        if r < -2 or r >= 9:
            return 0.0, 0.05, 0.30
        if r < 0:
            return 0.10, 0.10, 0.30
        if r < 4:
            return 0.30, 0.30, 0.50
        return 0.10, 0.15, 0.35
    return (0.05, 0.05, 0.30) if 0 <= r < 9 else (0.0, 0.05, 0.30)


_SCH_CACHE = {}


def schedules(d):
    """시간별(8760) 재실·조명·기기·공조운전 스케줄.
    비주거: DOE/PNNL Commercial Prototype(Medium Office, ASHRAE 90.1-2019) 스케줄 형상을 사용자 운영시간에 맞춰 이동.
    1월 1일=월요일 가정, 공휴일 미반영."""
    kind = d.get("sched") or ("residential" if d["use"] == "residential" else "office")
    key = (d["use"], kind, d["op_days"], d["op_start"], d["op_end"])
    if key in _SCH_CACHE:
        return _SCH_CACHE[key]
    dow = DAY_OF_YEAR % 7
    if d["op_days"] >= 355:
        opday = np.ones(8760, bool)
    elif d["op_days"] >= 290:
        opday = dow < 6
    elif d["op_days"] >= 230:
        opday = dow < 5
    else:       # 학교 등: 주 5일 + 방학(1·2·8월 일부) 휴무로 연간 운영일수 근사
        opday = (dow < 5) & ~np.isin(MONTH_OF_HOUR, [0, 7]) & ~((MONTH_OF_HOUR == 1) & (DAY_OF_YEAR % 2 == 0))
    h = HOUR_OF_DAY
    if kind == "residential":
        occ = np.select([h < 7, h < 18], [0.95, 0.35], 0.85)
        light = np.select([h < 6, h < 8, h < 18, h < 23], [0.05, 0.5, 0.15, 0.8], 0.1)
        equip = 0.35 + 0.35 * light
        on = np.ones(8760, bool)
    elif d["op_end"] - d["op_start"] >= 24 or d["use"] == "datacenter":
        on = np.ones(8760, bool)
        occ = np.where(opday & (h >= 8) & (h < 18), 0.9, 0.2)
        light = np.where(opday & (h >= 8) & (h < 18), 0.9, 0.3)
        equip = np.ones(8760) * 0.9
    else:
        n = d["op_end"] - d["op_start"]
        occ, light, equip = np.zeros(8760), np.zeros(8760), np.zeros(8760)
        sat_partial = (dow == 5) & ~opday
        for i in range(8760):
            kind = "wd" if opday[i] else ("sat" if sat_partial[i] else "off")
            occ[i], light[i], equip[i] = _office_day(int(h[i]) - d["op_start"], n, kind)
        rel = h - d["op_start"]
        on = opday & (rel >= -1) & (rel < n)
    out = {"occ": occ, "light": light, "equip": equip, "on": on, "opday": opday}
    _SCH_CACHE[key] = out
    return out


def facade_azimuths(orient):
    return {"S": (180 + orient) % 360, "E": (90 + orient) % 360, "N": orient % 360, "W": (270 + orient) % 360}


# ---------------------------------------------------------------- 간편 열수지(월간)
def thermal_quick(d, wx, calib=None):
    """월간 냉난방 요구량(kWh, 현열+잠열)을 계산하고 시간별 프로파일로 분배."""
    g = d["geo"]
    A = g["gfa"]
    sch = schedules(d)
    on = sch["on"].astype(float)
    persons = A / d["occ_m2_pp"]
    # 열관류
    H_tr = (d["wall_u"] * g["wall_area"] + d["win_u"] * g["win_area"] + d["roof_u"] * g["roof_area"]
            + 0.5 * d["floor_u"] * g["ground_area"] + 0.05 * g["envelope_area"])
    n_inf = d["n50"] * 0.05
    H_inf = RHO_CP * n_inf * g["volume"]
    q_oa = (persons * d["oa_lps_person"] + A * d["oa_lps_m2"]) * 3.6     # m³/h (설계)
    dcv = 0.75 if d.get("dcv") else 1.0
    H_oa = RHO_CP * q_oa * dcv * (1 - d["hr_eff"])
    H_oa_full = RHO_CP * q_oa
    # 일사
    shgc = d["shgc"] * d.get("shgc_mult", 1.0) if d.get("shading") else d["shgc"]
    sol_h = np.zeros(8760)
    fsol = d.get("solar_mult", 0.85)           # 비주거: 창틀·오염 0.85 / 주거: 창틀×실내 차폐(building.make_design)
    if g.get("facades"):                       # 임의 평면: 변별 방위각 + 건물 방향
        for az_l, _, win_a in g["facades"]:
            sol_h += win_a * shgc * fsol * wx.poa((az_l + g["orientation"]) % 360, 90)
    else:
        for k, a in facade_azimuths(g["orientation"]).items():
            sol_h += g["win"][k] * shgc * fsol * wx.poa(a, 90)
    # 내부발열(시간별 W)
    light_W = d["lpd"] * A * sch["light"] * d["light_ctrl"] * (1 - d.get("light_save", 0))
    equip_W = d["epd"] * A * sch["equip"]
    process_W = d.get("process_kw", 0.0) * d.get("process_gain_frac", 1.0) * 1000.0 * np.ones(8760)
    people_W = 75.0 * persons * sch["occ"]
    gains_h = sol_h + light_W + equip_W + people_W + process_W
    # 월간 계산
    Cm = 165000.0 * A
    QH, QC = np.zeros(12), np.zeros(12)
    Te_m = wx.monthly_mean(wx.tdb)
    for m in range(12):
        idx = MONTH_OF_HOUR == m
        t = idx.sum()
        f_on = on[idx].mean()
        Hve = H_inf + H_oa * f_on
        Htot = H_tr + Hve
        tau = Cm / Htot / 3600.0
        a = 1 + tau / 15.0
        Qgn = gains_h[idx].sum() / 1000.0
        # 난방
        Ti_h = f_on * d["heat_sp"] + (1 - f_on) * d["heat_sb"]
        Qht = Htot * (Ti_h - Te_m[m]) * t / 1000.0
        if Qht > 0:
            gam = Qgn / Qht
            eta = (1 - gam ** a) / (1 - gam ** (a + 1)) if abs(gam - 1) > 1e-6 else a / (a + 1)
            QH[m] = max(0.0, Qht - eta * Qgn)
        # 냉방
        Ti_c = f_on * d["cool_sp"] + (1 - f_on) * d["cool_sb"]
        Qht_c = Htot * (Ti_c - Te_m[m]) * t / 1000.0
        if Qht_c <= 0:
            QC[m] = Qgn - Qht_c
        else:
            lam = Qht_c / max(Qgn, 1e-9)
            eta_l = (1 - lam ** a) / (1 - lam ** (a + 1)) if abs(lam - 1) > 1e-6 else a / (a + 1)
            QC[m] = max(0.0, Qgn - eta_l * Qht_c)
        if d.get("economizer"):
            te = wx.tdb[idx]
            f_econ = ((te > 5) & (te < 18) & sch["on"][idx]).sum() / max(sch["on"][idx].sum(), 1)
            QC[m] *= (1 - 0.6 * f_econ)
    # 잠열(외기·침기·재실자)
    w_in = 0.0105
    dw = np.clip(wx.w - w_in, 0, None)
    lat_oa = q_oa * dcv * 1.2 / 3600 * 2500 * dw * on * (1 - d.get("hr_lat", 0.0))      # kW
    lat_inf = g["volume"] * n_inf * 1.2 / 3600 * 2500 * dw * on
    lat_ppl = 0.055 * persons * sch["occ"] * (wx.tdb > 15)
    lat_h = lat_oa + lat_inf + lat_ppl
    QC = QC + np.array([lat_h[MONTH_OF_HOUR == m].sum() for m in range(12)])
    if calib:
        QH = QH * calib.get("heat", 1.0)
        QC = QC * calib.get("cool", 1.0)
    # 시간별 분배(요금·피크 산정용)
    te = wx.tdb
    wh = np.clip(18.0 - te, 0, None) * (on + 0.25 * (1 - on)) + 1e-6
    wc = (np.clip(te - 12.0, 0, None) + 0.002 * sol_h / max(g["win_area"], 1)) * (on + 0.05 * (1 - on)) + 1e-6
    QH_h, QC_h = np.zeros(8760), np.zeros(8760)
    for m in range(12):
        idx = MONTH_OF_HOUR == m
        QH_h[idx] = QH[m] * wh[idx] / wh[idx].sum()
        QC_h[idx] = QC[m] * wc[idx] / wc[idx].sum()
    # 설계 피크부하(kW)
    tmin, tmax = wx.design_temps()
    peak_h = (H_tr + H_inf + H_oa_full * (1 - d["hr_eff"])) * (d["heat_sp"] - tmin) / 1000.0
    peak_c = ((H_tr + H_inf + H_oa_full * (1 - d["hr_eff"])) * max(tmax - d["cool_sp"], 0) / 1000.0
              + sol_h.max() / 1000.0 * 0.7 + (d["lpd"] * d["light_ctrl"] + d["epd"]) * A * 0.9 / 1000.0
              + d.get("process_kw", 0.0) * d.get("process_gain_frac", 1.0) + 0.075 * persons + lat_h.max())
    return {"QH_m": QH, "QC_m": QC, "QH_h": QH_h, "QC_h": QC_h,
            "light_h": light_W / 1000.0, "equip_h": equip_W / 1000.0, "on": sch["on"], "zones": None,
            "peak_heat_kw": peak_h, "peak_cool_kw": peak_c, "oa_m3h": q_oa * dcv,
            "H_tr": H_tr, "H_ve": H_inf + H_oa}


# ---------------------------------------------------------------- 설비 변환(시간별)
def hp_cop(cop_rated, te, kind):
    if kind == "gshp":
        return cop_rated * np.clip(1 + 0.004 * (te - 5), 0.95, 1.05)
    return cop_rated * np.clip(1 + 0.025 * (te - 7), 0.55, 1.30)


def chiller_cop(cop, te):
    return cop * np.clip(1 + 0.02 * (30 - te), 0.85, 1.35)


RHOCP_AIR = 1.206   # kJ/(m³·K)
TERMINAL = {"fcu": (0.6, 0.025), "vrf": (0.5, 0.0), "doas_radiant": (0.0, 0.04), "vav_reheat": (0.0, 0.02)}  # (말단 SFP, 펌프비율)


def air_side(d, th, te):
    """공조방식별 2차측 보정: VAV 재열(최소풍량 과냉각→재열), 말단 송풍·펌프 동력.
    VAV: 존별 설계풍량 = 존 최대 현열냉방부하/(ρcp·11K), 최소풍량비 0.3(ASHRAE 90.1 기준값), 급기 13°C.
    존별 부하(EnergyPlus 외주부/내주부 존)가 있으면 존 단위로, 없으면(간편모드) 건물 단일존으로 계산."""
    QH, QC, on = th["QH_h"], th["QC_h"], th["on"].astype(float)
    sysm = d.get("hvac_system", "fcu")
    oa_fan = th["oa_m3h"] / 3600.0 * d["sfp"] * on
    if sysm == "resi":
        # 주거: 바닥난방(보일러/히트펌프) + 개별 에어컨. 환기 공기는 존에 직접 유입(중립 급기 예열 없음), 실내기 송풍은 냉방 COP에 포함.
        # 송풍기 = 환기장치(SFP, 자연환기면 0), 펌프 = 난방 순환펌프(열량의 1.5%, 추정)
        # 냉방 가동률: 거주자가 일부 공간·시간만 냉방하는 행태(기본값은 국가별 실측통계 기반 추정, 사용자 수정 가능). 설계 최대부하에는 적용하지 않음
        return QH, QC * d.get("cool_use_frac", 1.0), oa_fan, 0.015 * QH, 0.0
    if sysm != "vav_reheat":
        # 외기전용공조(DOAS)·공조기 중립 급기: 외기를 열회수 후 18°C까지 예열해 공급(존 부하와 무관).
        # 존 부하계산(IdealLoads)은 외기를 열회수 후 온도로 혼입했으므로, 차이분을 보정:
        #  - 존 난방 시: 전체 난방 = max(존 난방, 예열량)  - 존 냉방 시: 예열량만큼 난방 추가 + 잃어버린 외기냉방만큼 냉방 추가
        t_hr = te + d["hr_eff"] * np.clip(21.0 - te, 0, None)
        qpre = th["oa_m3h"] / 3600.0 * RHOCP_AIR * np.clip(18.0 - t_hr, 0, None) * on
        QH2 = np.where(QH > 0, np.maximum(QH, qpre), QH + qpre)
        QC2 = QC + np.where(QC > 0, qpre, 0.0)
        tsfp, pump = TERMINAL.get(sysm, (0.6, 0.025))
        term = (QC2 / (RHOCP_AIR * 10) + QH2 / (RHOCP_AIR * 15)) * tsfp
        return QH2, QC2, oa_fan + term, pump * (QH2 + QC2), float((QH2 - QH).sum())
    zones = th.get("zones") or [{"QH": QH, "QC": QC}]
    QHe, QCe, flow, extra_tot = np.zeros(8760), np.zeros(8760), np.zeros(8760), 0.0
    quick_cap = None if th.get("zones") else th.get("peak_cool_kw")
    for z in zones:
        qcs = z["QC"] * 0.8
        if quick_cap:
            # 간편 모드: 월 냉방량을 시간별로 나눈 값의 최댓값은 분배 과정의 인공 피크일 수 있다(고단열 건물의 겨울철 소량 냉방이
            # 기온 높은 몇 시간에 몰림). 설계풍량·송풍량은 열평형으로 구한 설계 최대 냉방부하(현열 80%)를 넘지 않게 한다. (2026-11-11 수정)
            qcs = np.minimum(qcs, 0.8 * quick_cap)
        vdes = max(float(qcs.max()), 1e-6) / (RHOCP_AIR * 11.0)
        vmin = 0.3 * vdes
        qmin = vmin * RHOCP_AIR * (22.0 - 13.0) * on
        extra = np.maximum(0.0, qmin - qcs) * on
        QHe += z["QH"] + extra
        free = (te < 13.0) if d.get("economizer") else np.zeros(8760, bool)
        QCe += z["QC"] + extra * (~free)
        flow += np.maximum(vmin * on, qcs / (RHOCP_AIR * 11.0))
        extra_tot += float(extra.sum())
    fan = flow * d["sfp"]
    return QHe, QCe, np.maximum(fan, oa_fan), 0.02 * (QHe + QCe), extra_tot


def plant(d, wx, th, inp_country=None):
    """열부하·조명·기기 시간별 → 최종에너지 용도별 시간별(kWh)."""
    te = wx.tdb
    if d.get("cool_type") == "none":            # 냉방설비 없음: 냉방부하는 처리하지 않음(실내온도 상승 허용)
        z0 = np.zeros(8760)
        th = dict(th, QC_h=z0, zones=[{"QH": z["QH"], "QC": z0} for z in th["zones"]] if th.get("zones") else None)
    QH, QC, fan_h, pump_h, reheat_kwh = air_side(d, th, te)
    hv = 1 - d.get("hvac_save", 0.0)
    out = {k: np.zeros(8760) for k in ALL_EU}
    ht = d["heat_type"]
    if ht == "gas_boiler":
        out["heat_g"] = QH / d["heat_eff"] * hv
    elif ht in ("ashp", "gshp"):
        out["heat_e"] = QH / hp_cop(d["heat_eff"], te, ht) * hv
    elif ht == "district":
        out["heat_dh"] = QH / d["heat_eff"] * hv
    else:
        out["heat_e"] = QH / max(d["heat_eff"], 0.9) * hv
    if d["cool_type"] == "district_cooling":
        out["cool_dc"] = QC * hv
    elif ht == "gshp" and d["levels"].get("H", 0) == 3:
        out["cool_e"] = QC / d["cool_cop"] * hv
    else:
        out["cool_e"] = QC / chiller_cop(d["cool_cop"], te) * hv
    # 송풍기·펌프: 공조방식별(air_side)
    out["fan_e"] = fan_h * hv
    out["pump_e"] = pump_h * hv
    out["light_e"] = th["light_h"]
    out["equip_e"] = th["equip_h"]
    out["process_e"] = d.get("process_kw", 0.0) * np.ones(8760)
    if d.get("misc_kwh_m2"):
        w = np.where(th["on"], 0.7 / max(th["on"].sum(), 1), 0.3 / max((~th["on"]).sum(), 1))
        out["misc_e"] = d["misc_kwh_m2"] * d["geo"]["gfa"] * w
    # 급탕
    g = d["geo"]
    dhw_th_day = d["dhw_l_m2_day"] * g["gfa"] * 4.186 * 45 / 3600.0 * (1 - d.get("dhw_reduction", 0))
    sch_on = th["on"] if d["use"] not in building.ALWAYS_ON_USES else np.ones(8760, bool)
    hrs_per_day = np.maximum(sch_on.reshape(365, 24).sum(axis=1), 1)
    dhw_h = np.where(sch_on, dhw_th_day / np.repeat(hrs_per_day, 24), 0.0)
    dt = d["dhw_type"]
    if dt == "gas":
        out["dhw_g"] = dhw_h / d["dhw_eff"]
    elif dt == "hp":
        out["dhw_e"] = dhw_h / d["dhw_eff"]
    elif dt == "district":
        out["dhw_dh"] = dhw_h / 0.95
    else:
        out["dhw_e"] = dhw_h / d["dhw_eff"]
    # 데이터센터 IT/냉각
    if d["use"] == "datacenter":
        it = d["it_kw"] * d["it_util"] * np.ones(8760)
        ups = it * (1 / d["ups_eff"] - 1)
        q = it + ups
        cop = chiller_cop(d["cool_cop"] * d.get("dc_cop_mult", 1.0) * 1.15, te)
        if d.get("dc_cooling") == "liquid":
            # 온수 직접액체냉각(냉각수 24~32°C): 냉각탑/건식냉각기로 상시 프리쿨링, 습구온도가 (공급온도-4K) 초과 시에만 기계식 보조
            twb = wetbulb(te, wx.rh)
            frac_mech = np.clip((twb - (d["dc_supply_t"] - 4.0)) / 4.0, 0.0, 1.0)
            mech = q * (0.012 + 0.008) * (1 - frac_mech) + q / cop * frac_mech      # 펌프 1.2% + 냉각탑 팬 0.8%
            dcfan = q * 0.005                                                       # 잔여 공랭부(스토리지·네트워크) 송풍
        else:
            mech = q / cop
            if d.get("dc_free_cooling"):
                ts = d["dc_supply_t"]
                full = te < ts - 6
                part = (te >= ts - 6) & (te < ts + 1)
                frac_mech = np.where(full, 0.0, np.where(part, (te - (ts - 6)) / 7.0, 1.0))
                mech = q / cop * frac_mech + q / 25.0 * (1 - frac_mech)
            dcfan = q * (0.04 if d.get("dc_free_cooling") else 0.07)
        out["it_e"], out["ups_e"], out["dccool_e"] = it, ups, mech
        out["dcfan_e"] = dcfan
    out["pv"] = pv_hourly(d, wx)
    out["QH"], out["QC"] = th["QH_h"], th["QC_h"]
    out["reheat_kwh"] = reheat_kwh
    return out


def wetbulb(t, rh):
    """습구온도 근사(Stull 2011, °C)."""
    rh = np.clip(rh, 1, 100)
    return (t * np.arctan(0.151977 * np.sqrt(rh + 8.313659)) + np.arctan(t + rh) - np.arctan(rh - 1.676331)
            + 0.00391838 * rh ** 1.5 * np.arctan(0.023101 * rh) - 4.686035)


def pv_yield_h(wx):
    pm = db.load("measures.json")["axes"]["P"]
    return wx.poa(180, pm["tilt_deg"]) / 1000.0 * pm["performance_ratio"]   # kWh/kWp (시간별)


def pv_hourly(d, wx):
    return d.get("pv_kwp", 0.0) * pv_yield_h(wx)


def to_monthly(h):
    return np.bincount(MONTH_OF_HOUR, weights=h, minlength=12)


def summarize(d, hourly, wx, inp):
    """용도별 월간·연간 집계와 주요 지표."""
    mon = {k: to_monthly(hourly[k]) for k in ALL_EU + ["pv", "QH", "QC"]}
    elec_h = sum(hourly[k] for k in ELEC_EU)
    res = {
        "monthly": mon,
        "annual": {k: float(v.sum()) for k, v in mon.items()},
        "elec_h": elec_h, "pv_h": hourly["pv"],
    }
    an = res["annual"]
    res["elec_kwh"] = sum(an[k] for k in ELEC_EU)
    res["fuel_kwh"] = sum(an[k] for k in FUEL_EU)
    res["dh_kwh"] = an["heat_dh"] + an["dhw_dh"] + an["cool_dc"]
    res["pv_kwh"] = an["pv"]
    res["site_kwh"] = res["elec_kwh"] + res["fuel_kwh"] + res["dh_kwh"]
    res["net_site_kwh"] = res["site_kwh"] - res["pv_kwh"]
    g = d["geo"]
    res["eui"] = res["site_kwh"] / g["gfa"]
    res["net_eui"] = res["net_site_kwh"] / g["gfa"]
    res["peak_kw"] = float((elec_h - hourly["pv"] * 0.0).max())
    res["monthly_peak_kw"] = np.array([elec_h[MONTH_OF_HOUR == m].max() for m in range(12)])
    if d["use"] == "datacenter":
        res["pue"] = res["elec_kwh"] / max(an["it_e"], 1)                    # 건물 전체(부속 사무·조명 포함)
        res["pue_dc"] = (an["it_e"] + an["ups_e"] + an["dccool_e"] + an["dcfan_e"]) / max(an["it_e"], 1)   # 전산설비 경계(ISO/IEC 30134-2 유사)
    return res
