"""실내 열쾌적·공기분포 지표 (자체 구현).

- PMV/PPD : ISO 7730:2005 식 (1)~(5), 부록 D 계산 절차(표면온도 반복 계산)
- DR(드래프트율) : ISO 7730 식 (6)  DR = (34 − ta)(v − 0.05)^0.62 (0.37·v·Tu + 3.14)
- 수직 온도차 불만족률 : ISO 7730 식 (7)  PD = 100 / (1 + exp(5.76 − 0.856·Δta,v))
- ADPI : ASHRAE 113 / ASHRAE Handbook Fundamentals Ch.20 - 유효 드래프트 온도 θ = (tx − tc) − 8(vx − 0.15),
         −1.7 < θ < 1.1 K 이고 vx < 0.35 m/s 인 측정점 비율
- 공기교환 효율(공기연령 기준) : εa = τn / (2·<τ>) (실 평균 공기연령, 0.5 = 완전혼합, 1 = 피스톤 흐름)  ← REHVA Guidebook 2
  재실 영역 공기교환지수 = τn / <τ>재실 (1 = 완전혼합, 1 미만 = 급기 단락·정체) 은 cfd_indoor.analyze 에서 계산
- v4.2(2026-11-24) 문헌 조사 반영 - 아래 함수는 pythermalcomfort 4.8.1(MIT, © 2019 Federico Tartarini) 의 계산 절차를 옮겨
  구현하고, 공개 검증 데이터(validation-data-comfort-models v1.1.0, ASHRAE 55 2017 수록값 등)와 대조해 시험(tests/t_cfd.py):
  · set_tmp        : SET(표준 유효온도), Gagge 2절점 모델 (ASHRAE 55 Normative Appendix)
  · cooling_effect : 상승 기류 냉각효과 CE - SET(tdb,tr,v) = SET(tdb−CE, tr−CE, 0.1 m/s) 가 되는 CE
  · pmv_ashrae     : ASHRAE 55-2023 PMV(기류 0.1 m/s 초과 시 CE 를 공기·복사온도에서 빼고 0.1 m/s 로 계산)
  · solar_gain     : ASHRAE 55 부록 SolarCal(Arens 외 2015) - 창 투과 직달·확산·바닥반사 일사가 재실자에게 주는 ΔMRT
  · adaptive_ashrae / adaptive_en / running_mean : 적응형 쾌적(ASHRAE 55 §5.4: 0.31·Trm+17.8, EN 16798-1: 0.33·Trm+18.8)
"""
import math

import numpy as np


def pmv_ppd(ta, tr, vel, rh, met=1.2, clo=0.5, wme=0.0):
    """ISO 7730 PMV·PPD. ta 공기온도[°C], tr 평균복사온도[°C], vel 상대 기류속도[m/s], rh 상대습도[%].
    배열 입력 가능(numpy broadcasting). 반환 (pmv, ppd)."""
    ta, tr, vel, rh = (np.asarray(x, dtype=float) for x in (ta, tr, vel, rh))
    pa = rh * 10.0 * np.exp(16.6536 - 4030.183 / (ta + 235.0))          # 수증기 분압 [Pa]
    icl = 0.155 * clo                                                   # 의복 열저항 [m²K/W]
    m = met * 58.15
    w = wme * 58.15
    mw = m - w
    fcl = np.where(icl <= 0.078, 1.0 + 1.29 * icl, 1.05 + 0.645 * icl)
    hcf = 12.1 * np.sqrt(np.maximum(vel, 0.0))                          # 강제대류 열전달계수
    taa, tra = ta + 273.0, tr + 273.0
    tcla = taa + (35.5 - ta) / (3.5 * icl + 0.1)                        # 의복 표면온도 초기값
    p1 = icl * fcl
    p2 = p1 * 3.96
    p3 = p1 * 100.0
    p4 = p1 * taa
    p5 = 308.7 - 0.028 * mw + p2 * (tra / 100.0) ** 4
    xn = tcla / 100.0
    xf = xn
    for _ in range(150):
        xf = (xf + xn) / 2.0
        hcn = 2.38 * np.abs(100.0 * xf - taa) ** 0.25                  # 자연대류
        hc = np.maximum(hcf, hcn)
        xn = (p5 + p4 * hc - p2 * xf ** 4) / (100.0 + p3 * hc)
        if np.all(np.abs(xn - xf) < 1.5e-5):
            break
    tcl = 100.0 * xn - 273.0
    hl1 = 3.05e-3 * (5733.0 - 6.99 * mw - pa)                           # 피부 확산
    hl2 = np.where(mw > 58.15, 0.42 * (mw - 58.15), 0.0)                # 발한
    hl3 = 1.7e-5 * m * (5867.0 - pa)                                    # 호흡 잠열
    hl4 = 0.0014 * m * (34.0 - ta)                                      # 호흡 현열
    hl5 = 3.96 * fcl * (xn ** 4 - (tra / 100.0) ** 4)                   # 복사
    hl6 = fcl * hc * (tcl - ta)                                         # 대류
    ts = 0.303 * math.exp(-0.036 * m) + 0.028
    pmv = ts * (mw - hl1 - hl2 - hl3 - hl4 - hl5 - hl6)
    ppd = 100.0 - 95.0 * np.exp(-0.03353 * pmv ** 4 - 0.2179 * pmv ** 2)
    return pmv, ppd


def draft_rate(ta, v, tu=40.0):
    """ISO 7730 DR[%]. ta 국부 공기온도[°C], v 평균 기류속도[m/s], tu 난류강도[%](모르면 40%, 혼합환기 관행값)."""
    ta, v, tu = (np.asarray(x, dtype=float) for x in (ta, v, tu))
    v = np.maximum(v, 0.05)
    dr = (34.0 - ta) * (v - 0.05) ** 0.62 * (0.37 * v * tu + 3.14)
    return np.clip(dr, 0.0, 100.0)


def turbulence_intensity(k, v):
    """난류운동에너지 k[m²/s²]와 평균속도 v 로 Tu[%] = 100·sqrt(2k/3)/v (등방성 가정)."""
    k, v = np.asarray(k, dtype=float), np.asarray(v, dtype=float)
    return 100.0 * np.sqrt(2.0 * np.maximum(k, 0.0) / 3.0) / np.maximum(v, 0.05)


def vertical_pd(dt_head_ankle):
    """ISO 7730 수직 공기온도차(머리 1.1 m − 발목 0.1 m)에 따른 불만족률[%]."""
    d = np.asarray(dt_head_ankle, dtype=float)
    return 100.0 / (1.0 + np.exp(5.76 - 0.856 * d))


def adpi(t, v, t_mean):
    """ASHRAE ADPI[%]: 유효 드래프트 온도(SI) θ = (t − t_mean) − 8(v − 0.15) 이 −1.7~+1.1 K, v < 0.35 m/s 인 비율."""
    t, v = np.asarray(t, dtype=float), np.asarray(v, dtype=float)
    th = (t - t_mean) - 8.0 * (v - 0.15)
    ok = (th > -1.7) & (th < 1.1) & (v < 0.35)
    return float(ok.mean() * 100.0) if ok.size else 0.0


def ventilation_effectiveness(age_mean, age_exhaust):
    """공기연령 기준 환기 효율 εa = τn / (2<τ>), τn(명목 시간상수) = 배기구 공기연령(정상상태)."""
    if not age_mean or age_mean <= 0:
        return None
    return float(age_exhaust / (2.0 * age_mean))


def category(pmv_abs_max):
    """ISO 7730 부록 A 표 A.1 범주(PMV 기준). |PMV|≤0.2 A, ≤0.5 B, ≤0.7 C, 초과 '범주 밖'."""
    for lim, nm in ((0.2, "A"), (0.5, "B"), (0.7, "C")):
        if pmv_abs_max <= lim:
            return nm
    return "범주 밖"


# ISO 7730 범주별 국부 불쾌 한계(표 A.1·A.2·A.3) - 쾌적 판정 기본값
LIMITS = {"A": {"pmv": 0.2, "dr": 10.0, "dt_v": 2.0}, "B": {"pmv": 0.5, "dr": 20.0, "dt_v": 3.0},
          "C": {"pmv": 0.7, "dr": 30.0, "dt_v": 4.0}}


def summarize(T, U, k, T_ankle, T_head, mrt, rh, met, clo, t_mean=None, area_w=None, cat="B", method="iso"):
    """재실 높이(1.1 m) 단면 값 배열로 지표 요약.
    T,U,k: 1.1 m 단면 셀값, T_ankle/T_head: 같은 평면 위치의 0.1 m·1.1 m 온도(수직 온도차),
    mrt: 평균복사온도(스칼라 또는 배열), area_w: 셀 면적 가중치(없으면 균등).
    method: 'iso'(ISO 7730 PMV) 또는 'ashrae'(ASHRAE 55-2023, 상승 기류의 SET 냉각효과 반영 - 천장팬 등)."""
    T, U, k = (np.asarray(x, dtype=float) for x in (T, U, k))
    w = np.ones_like(T) if area_w is None else np.asarray(area_w, dtype=float)
    w = w / w.sum()
    pmv, ppd = (pmv_ashrae(T, mrt, U, rh, met, clo)[:2] if method == "ashrae" else pmv_ppd(T, mrt, U, rh, met, clo))
    tu = turbulence_intensity(k, U)
    dr = draft_rate(T, U, np.clip(tu, 0, 100))
    dtv = np.asarray(T_head, dtype=float) - np.asarray(T_ankle, dtype=float)
    lim = LIMITS[cat]
    ok_pmv = np.abs(pmv) <= lim["pmv"]
    return {"pmv_mean": float((pmv * w).sum()), "pmv_min": float(pmv.min()), "pmv_max": float(pmv.max()),
            "ppd_mean": float((ppd * w).sum()), "pmv_ok_area_pct": float((ok_pmv * w).sum() * 100.0),
            "dr_mean": float((dr * w).sum()), "dr_max": float(dr.max()), "dr_over_area_pct": float(((dr > lim["dr"]) * w).sum() * 100.0),
            "dt_v_max": float(dtv.max()), "dt_v_mean": float((dtv * w).sum()), "pd_vertical_max": float(vertical_pd(dtv.max())),
            "adpi": adpi(T, U, t_mean if t_mean is not None else float((T * w).sum())),
            "t_mean": float((T * w).sum()), "u_mean": float((U * w).sum()), "u_max": float(U.max()),
            "category_limits": lim, "category": cat, "pmv_field": pmv, "dr_field": dr, "pmv_method": method}


# ======================================================================================================
# v4.2 문헌 반영: SET·냉각효과·ASHRAE 55-2023 PMV·SolarCal·적응형 쾌적
# 계산 절차는 pythermalcomfort 4.8.1 (MIT License, Copyright (c) 2019 Federico Tartarini) 을 옮겨 구현했다.
# ======================================================================================================
def _p_sat_torr(t):
    return math.exp(18.6686 - 4030.183 / (t + 235.0))


def set_tmp(tdb, tr, v, rh, met, clo, wme=0.0, body_surface_area=1.8258, p_atm=101325.0, sitting=False, calculate_ce=False):
    """SET(표준 유효온도, °C) - Gagge 2절점 모델(ASHRAE 55 Normative Appendix). 스칼라 입력."""
    vapor_pressure = rh * _p_sat_torr(tdb) / 100.0
    air_speed = max(v, 0.1)
    k_clo, body_weight, met_factor, sbc = 0.25, 70.0, 58.2, 0.000000056697
    c_sw, c_dil, c_str = 170.0, 120.0, 0.5
    t_sk_n, t_cr_n, alfa = 33.7, 36.8, 0.1
    t_bd_n = alfa * t_sk_n + (1 - alfa) * t_cr_n
    m_bl_n = 6.3
    t_skin, t_core, m_bl = t_sk_n, t_cr_n, m_bl_n
    e_skin, e_rsw, e_diff, e_max = 0.1 * met, 0.0, 0.0, 0.0
    w = 0.0
    p_atm_r = p_atm / 101325.0
    r_clo = 0.155 * clo
    f_a_cl = 1.0 + 0.15 * clo
    lr = 2.2 / p_atm_r
    rm = (met - wme) * met_factor
    m = met * met_factor
    e_comfort = max(0.42 * (rm - met_factor), 0.0)
    i_cl = 0.45 if clo > 0 else 1.0
    w_max = 0.59 * air_speed ** -0.08 if clo > 0 else 0.38 * air_speed ** -0.29
    h_cc = max(3.0 * p_atm_r ** 0.53, 8.600001 * (air_speed * p_atm_r) ** 0.53)
    if not calculate_ce and met > 0.85:
        h_cc = max(h_cc, 5.66 * (met - 0.85) ** 0.39)
    h_r = 4.7
    h_t = h_r + h_cc
    r_a = 1.0 / (f_a_cl * h_t)
    t_op = (h_r * tr + h_cc * tdb) / h_t
    q_res = 0.0023 * m * (44.0 - vapor_pressure)
    c_res = 0.0014 * m * (34.0 - tdb)
    rad_area = 0.7 if (sitting and not calculate_ce) else 0.73
    q_sensible = 0.0
    for _ in range(59):
        t_cl = (r_a * t_skin + r_clo * t_op) / (r_a + r_clo)
        for _it in range(151):
            h_r = 4.0 * 0.95 * sbc * ((t_cl + tr) / 2.0 + 273.15) ** 3.0 * rad_area
            h_t = h_r + h_cc
            r_a = 1.0 / (f_a_cl * h_t)
            t_op = (h_r * tr + h_cc * tdb) / h_t
            t_cl_new = (r_a * t_skin + r_clo * t_op) / (r_a + r_clo)
            done = abs(t_cl_new - t_cl) <= 0.01
            t_cl = t_cl_new
            if done:
                break
        q_sensible = (t_skin - t_op) / (r_a + r_clo)
        hf_cs = (t_core - t_skin) * (5.28 + 1.163 * m_bl)
        s_core = m - hf_cs - q_res - c_res - wme
        s_skin = hf_cs - q_sensible - e_skin
        tc_sk = 0.97 * alfa * body_weight
        tc_cr = 0.97 * (1 - alfa) * body_weight
        t_skin += s_skin * body_surface_area / (tc_sk * 60.0)
        t_core += s_core * body_surface_area / (tc_cr * 60.0)
        t_body = alfa * t_skin + (1 - alfa) * t_core
        sk_sig = t_skin - t_sk_n
        warm_sk, colds = max(sk_sig, 0.0), max(-sk_sig, 0.0)
        c_reg = t_core - t_cr_n
        c_warm, c_cold = max(c_reg, 0.0), max(-c_reg, 0.0)
        warm_b = max(t_body - t_bd_n, 0.0)
        m_bl = min(max((m_bl_n + c_dil * c_warm) / (1 + c_str * colds), 0.5), 90.0)
        m_rsw = min(c_sw * warm_b * math.exp(warm_sk / 10.7), 500.0)
        e_rsw = 0.68 * m_rsw
        r_ea = 1.0 / (lr * f_a_cl * h_cc)
        r_ecl = r_clo / (lr * i_cl)
        e_max = (_p_sat_torr(t_skin) - vapor_pressure) / (r_ea + r_ecl)
        if e_max == 0:
            e_max = 0.001
        p_rsw = e_rsw / e_max
        w = 0.06 + 0.94 * p_rsw
        e_diff = w * e_max - e_rsw
        if w > w_max:
            w = w_max
            # ASHRAE 55 표준 원본 코드의 식(p_rsw = w_max/0.94). pythermalcomfort 4.8.1 은 (w_max−0.06)/0.94 로 바꿨으나
            # 검증 기준값(ASHRAE 55 2017 수록 SET)은 원본 식으로 계산된 값이라 원본을 따른다(4 clo 사례에서만 차이).
            p_rsw = w_max / 0.94
            e_rsw = p_rsw * e_max
            e_diff = 0.06 * (1.0 - p_rsw) * e_max
        if e_max < 0:
            e_diff, e_rsw, w = 0.0, 0.0, w_max
        e_skin = e_rsw + e_diff
        m = rm + 19.4 * colds * c_cold
        alfa = 0.0417737 + 0.7451833 / (m_bl + 0.585417)
    q_skin = q_sensible + e_skin
    p_s_sk = _p_sat_torr(t_skin)
    h_c_s = 3.0 * p_atm_r ** 0.53
    if not calculate_ce and met > 0.85:
        h_c_s = max(h_c_s, 5.66 * (met - 0.85) ** 0.39)
    h_c_s = max(h_c_s, 3.0)
    h_t_s = h_c_s + h_r
    r_clo_s = 1.52 / ((met - wme / met_factor) + 0.6944) - 0.1835
    r_cl_s = 0.155 * r_clo_s
    f_a_cl_s = 1.0 + k_clo * r_clo_s
    f_cl_s = 1.0 / (1.0 + 0.155 * f_a_cl_s * h_t_s * r_clo_s)
    i_m_s = 0.45
    i_cl_s = i_m_s * h_c_s / h_t_s * (1 - f_cl_s) / (h_c_s / h_t_s - f_cl_s * i_m_s)
    r_a_s = 1.0 / (f_a_cl_s * h_t_s)
    r_ea_s = 1.0 / (lr * f_a_cl_s * h_c_s)
    r_ecl_s = r_cl_s / (lr * i_cl_s)
    h_d_s = 1.0 / (r_a_s + r_cl_s)
    h_e_s = 1.0 / (r_ea_s + r_ecl_s)
    delta, dx = 0.0001, 100.0
    set_old = round(t_skin - q_skin / h_d_s, 2)
    s = set_old
    while abs(dx) > 0.01:
        e1 = q_skin - h_d_s * (t_skin - set_old) - w * h_e_s * (p_s_sk - 0.5 * _p_sat_torr(set_old))
        e2 = q_skin - h_d_s * (t_skin - (set_old + delta)) - w * h_e_s * (p_s_sk - 0.5 * _p_sat_torr(set_old + delta))
        s = set_old - delta * e1 / (e2 - e1)
        dx = s - set_old
        set_old = s
    return s


def cooling_effect(tdb, tr, vr, rh, met, clo, wme=0.0):
    """ASHRAE 55 상승 기류 냉각효과 CE(K): SET(tdb,tr,vr) = SET(tdb−CE, tr−CE, 0.1) 인 CE. vr ≤ 0.1 이면 0."""
    if vr <= 0.1:
        return 0.0
    from scipy.optimize import brentq
    target = set_tmp(tdb, tr, vr, rh, met, clo, wme, calculate_ce=True)
    f = lambda x: set_tmp(tdb - x, tr - x, 0.1, rh, met, clo, wme, calculate_ce=True) - target
    try:
        return float(brentq(f, 0.0, 40.0))
    except ValueError:
        return 0.0


def pmv_ashrae(tdb, tr, vr, rh, met, clo, wme=0.0):
    """ASHRAE 55-2023 PMV·PPD: vr > 0.1 m/s 이면 냉각효과 CE 를 공기·평균복사온도에서 빼고 0.1 m/s 로 ISO PMV 계산.
    배열 입력 가능 - CE 는 (0.25 K, 0.05 m/s) 단위로 반올림한 조건별로 한 번만 계산(재실 단면 수천 점 처리용)."""
    tdb, tr, vr = np.broadcast_arrays(*(np.asarray(x, dtype=float) for x in (tdb, tr, vr)))
    ce = np.zeros(tdb.shape)
    cache = {}
    for i in np.ndindex(tdb.shape):
        if vr[i] <= 0.1:
            continue
        key = (round(tdb[i] * 4) / 4, round(tr[i] * 4) / 4, round(vr[i] * 20) / 20)
        if key not in cache:
            cache[key] = cooling_effect(key[0], key[1], key[2], rh, met, clo, wme)
        ce[i] = cache[key]
    v_eff = np.where(ce > 0, 0.1, vr)
    return pmv_ppd(tdb - ce, tr - ce, v_eff, rh, met, clo, wme) + (ce,)


# SolarCal 투영면적 계수 fp: 행 = 태양 상대방위 SHARP 0~180°(15° 간격), 열 = 태양고도 0~90°(15° 간격)
_ALT = np.arange(0.0, 91.0, 15.0)
_SHARP = np.arange(0.0, 181.0, 15.0)
_FP_STANDING = np.array([
    [0.35, 0.35, 0.314, 0.258, 0.206, 0.144, 0.082], [0.342, 0.342, 0.31, 0.252, 0.2, 0.14, 0.082],
    [0.33, 0.33, 0.3, 0.244, 0.19, 0.132, 0.082], [0.31, 0.31, 0.275, 0.228, 0.175, 0.124, 0.082],
    [0.283, 0.283, 0.251, 0.208, 0.16, 0.114, 0.082], [0.252, 0.252, 0.228, 0.188, 0.15, 0.108, 0.082],
    [0.23, 0.23, 0.214, 0.18, 0.148, 0.108, 0.082], [0.242, 0.242, 0.222, 0.18, 0.153, 0.112, 0.082],
    [0.274, 0.274, 0.245, 0.203, 0.165, 0.116, 0.082], [0.304, 0.304, 0.27, 0.22, 0.174, 0.121, 0.082],
    [0.328, 0.328, 0.29, 0.234, 0.183, 0.125, 0.082], [0.344, 0.344, 0.304, 0.244, 0.19, 0.128, 0.082],
    [0.347, 0.347, 0.308, 0.246, 0.191, 0.128, 0.082]])
_FP_SITTING = np.array([
    [0.29, 0.324, 0.305, 0.303, 0.262, 0.224, 0.177], [0.292, 0.328, 0.294, 0.288, 0.268, 0.227, 0.177],
    [0.288, 0.332, 0.298, 0.29, 0.264, 0.222, 0.177], [0.274, 0.326, 0.294, 0.289, 0.252, 0.214, 0.177],
    [0.254, 0.308, 0.28, 0.276, 0.241, 0.202, 0.177], [0.23, 0.282, 0.262, 0.26, 0.233, 0.193, 0.177],
    [0.216, 0.26, 0.248, 0.244, 0.22, 0.186, 0.177], [0.234, 0.258, 0.236, 0.227, 0.208, 0.18, 0.177],
    [0.262, 0.26, 0.224, 0.208, 0.196, 0.176, 0.177], [0.28, 0.26, 0.21, 0.192, 0.184, 0.17, 0.177],
    [0.298, 0.256, 0.194, 0.174, 0.168, 0.168, 0.177], [0.306, 0.25, 0.18, 0.156, 0.156, 0.166, 0.177],
    [0.3, 0.24, 0.168, 0.152, 0.152, 0.164, 0.177]])


def _fp(alt, sharp, sitting=True):
    tab = _FP_SITTING if sitting else _FP_STANDING
    alt, sharp = min(max(alt, 0.0), 90.0), min(max(sharp, 0.0), 180.0)
    i = min(int(sharp // 15), 11)
    j = min(int(alt // 15), 5)
    a1, a2, s1, s2 = _ALT[j], _ALT[j + 1], _SHARP[i], _SHARP[i + 1]
    return (tab[i, j] * (s2 - sharp) * (a2 - alt) + tab[i + 1, j] * (sharp - s1) * (a2 - alt)
            + tab[i, j + 1] * (s2 - sharp) * (alt - a1) + tab[i + 1, j + 1] * (sharp - s1) * (alt - a1)) / ((s2 - s1) * (a2 - a1))


def solar_gain(sol_altitude, sharp, sol_radiation_dir, sol_transmittance, f_svv, f_bes, asw=0.7, sitting=True, floor_reflectance=0.6):
    """ASHRAE 55 SolarCal: 창을 통과한 일사가 재실자에게 주는 유효 복사 열류 ERF(W/m²)와 평균복사온도 상승 ΔMRT(K).
    sol_altitude 태양고도°, sharp 재실자 정면 기준 태양 상대방위°(0=정면), sol_radiation_dir 법선면 직달 일사 W/m²,
    sol_transmittance 창(+차양) 일사 투과율, f_svv 재실자가 보는 하늘 형태계수, f_bes 직달 일사에 노출된 신체 비율(0~1)."""
    i_diff = 0.2 * sol_radiation_dir
    f_eff = 0.696 if sitting else 0.725
    fp = _fp(sol_altitude, sharp, sitting)
    e_diff = f_eff * f_svv * 0.5 * sol_transmittance * i_diff
    e_dir = f_eff * fp * sol_transmittance * f_bes * sol_radiation_dir
    e_ref = f_eff * f_svv * 0.5 * sol_transmittance * (sol_radiation_dir * math.sin(math.radians(sol_altitude)) + i_diff) * floor_reflectance
    erf = (e_diff + e_dir + e_ref) * (asw / 0.95)
    return erf, erf / (6.0 * f_eff)


def f_svv(w, h, d):
    """SolarCal 하늘 형태계수 f_svv: 재실자가 창(폭 w × 높이 h, 거리 d)을 통해 보는 하늘 비율(pythermalcomfort environment/f_svv.py 와 같은 식)."""
    return (math.degrees(math.atan(h / (2 * d))) * math.degrees(math.atan(w / (2 * d)))) / 16200.0


def running_mean(daily_means_newest_first, alpha=0.8):
    """적응형 쾌적용 일평균 외기온 지수가중 이동평균(EN 16798-1 권장 α=0.8, ASHRAE 55 는 0.6~0.9)."""
    c = [alpha ** i for i in range(len(daily_means_newest_first))]
    return sum(a * b for a, b in zip(c, daily_means_newest_first)) / sum(c)


def adaptive_ashrae(t_rm, v=0.1, t_op=None):
    """ASHRAE 55 §5.4 적응형 쾌적: Tcmf = 0.31·Trm + 17.8, 80% 범위 ±3.5 K, 90% ±2.5 K.
    운영온도 25 °C 이상에서 기류 0.6/0.9/1.2 m/s 이상이면 상한 +1.2/+1.8/+2.2 K. Trm 10~33.5 °C 밖이면 None."""
    if not (10.0 <= t_rm <= 33.5):
        return None
    t = 0.31 * t_rm + 17.8
    ce = 0.0 if (t_op is not None and t_op < 25.0) else (2.2 if v >= 1.2 else 1.8 if v >= 0.9 else 1.2 if v >= 0.6 else 0.0)
    return {"tmp_cmf": t, "low_80": t - 3.5, "up_80": t + 3.5 + ce, "low_90": t - 2.5, "up_90": t + 2.5 + ce}


def adaptive_en(t_rm, v=0.1, t_op=None):
    """EN 16798-1 적응형 쾌적: Θc = 0.33·Θrm + 18.8, 범주 I −3/+2, II −4/+3, III −5/+4 K. Θrm 10~30 °C 밖이면 None."""
    if not (10.0 <= t_rm <= 30.0):
        return None
    t = 0.33 * t_rm + 18.8
    ce = 0.0 if (t_op is not None and t_op < 25.0) else (2.2 if v >= 1.2 else 1.8 if v >= 0.9 else 1.2 if v >= 0.6 else 0.0)
    return {"tmp_cmf": t, "low_i": t - 3, "up_i": t + 2 + ce, "low_ii": t - 4, "up_ii": t + 3 + ce, "low_iii": t - 5, "up_iii": t + 4 + ce}


def hourly_running_mean(tdb_hourly, alpha=0.8, days=7):
    """EPW 8,760시간 건구온도 → 시간별 적응형 기준 이동평균 외기온(전날까지 days 일, 첫 주는 연말 자료로 이어 붙임)."""
    d = np.asarray(tdb_hourly, dtype=float).reshape(365, 24).mean(axis=1)
    ext = np.concatenate([d[-days:], d])
    rm = np.array([running_mean(list(ext[k:k + days][::-1]), alpha) for k in range(365)])
    return np.repeat(rm, 24)