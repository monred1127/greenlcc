"""입력 불확실성 분석(몬테카를로)과 실측 기반 모델 보정(ASHRAE Guideline 14).

- 불확실성: 사용자가 입력하지 않아 기본값이 적용된 항목은 넓은 범위, 입력한 항목은 좁은 범위로 표본을 추출해
  기준설계의 EUI·에너지비용 P10/P50/P90과 결과 분산에 대한 입력별 기여도(순위상관)를 산출한다.
- 보정: 실측 월별(또는 연간) 사용량이 주어지면, 물리적으로 허용되는 범위 내에서 불확실 입력을 조정한 표본 중
  NMBE·CV(RMSE)가 가장 작은 조합을 선택한다(임의 배율 보정계수 미사용). ASHRAE Guideline 14-2014 월별 기준:
  |NMBE| ≤ 5%, CV(RMSE) ≤ 15%.
"""
import copy

import numpy as np

from . import energy, tariff

# (설계값 키, 기본값 적용 시 범위, 사용자 입력 시 범위, 방식) - 'rel': 상대배율, 'abs': 절대가감
PARAMS = [
    ("epd", (0.65, 1.35), (0.85, 1.15), "rel", "기기발열 EPD", "systems.epd"),
    ("lpd", (0.75, 1.25), (0.9, 1.1), "rel", "조명밀도 LPD", "systems.lpd"),
    ("n50", (0.5, 2.0), (0.8, 1.25), "rel", "기밀성능 n50", "envelope.n50"),
    ("wall_u", (0.75, 1.3), (0.9, 1.1), "rel", "외벽 U", "envelope.wall_u"),
    ("win_u", (0.8, 1.2), (0.92, 1.08), "rel", "창호 U", "envelope.win_u"),
    ("occ_m2_pp", (0.7, 1.4), (0.85, 1.15), "rel", "재실밀도", "systems.occupants"),
    ("heat_sp", (-1.5, 1.5), (-1.0, 1.0), "abs", "난방 설정온도", None),
    ("cool_sp", (-1.5, 1.5), (-1.0, 1.0), "abs", "냉방 설정온도", None),
    ("heat_eff", (0.85, 1.1), (0.93, 1.05), "rel", "난방 효율/COP", "systems.heat_eff"),
    ("cool_cop", (0.8, 1.15), (0.92, 1.05), "rel", "냉방 COP", "systems.cool_cop"),
    ("sfp", (0.75, 1.3), (0.9, 1.1), "rel", "송풍기 SFP", "systems.sfp"),
    ("op_hours", (-1.5, 1.5), (-0.5, 0.5), "abs", "운영시간(종료시각)", "operation.op_end"),
]
LABEL_KEYS = {"systems.epd": "기기발열 EPD (W/m²)", "systems.lpd": "조명밀도 LPD (W/m²)", "envelope.n50": "기밀성능 n50 (1/h)",
              "envelope.wall_u": "외벽 열관류율 U (W/m²K)", "envelope.win_u": "창호 열관류율 U (W/m²K)", "systems.occupants": "재실밀도 (m²/인)",
              "systems.heat_eff": "난방 효율/COP", "systems.cool_cop": "냉방 COP (계절 평균 기준)", "systems.sfp": "송풍기 SFP",
              "operation.op_end": "운영 종료시각"}


def defaulted(inp):
    labels = {a["항목"] for a in inp.get("_assumptions", [])}
    return {k for k, lab in LABEL_KEYS.items() if lab in labels}


def sample_designs(base, inp, n=120, seed=7):
    rng = np.random.default_rng(seed)
    dflt = defaulted(inp)
    out, X = [], []
    for _ in range(n):
        d = copy.deepcopy(base)
        row = []
        for key, rd, ru, mode, _, ik in PARAMS:
            lo, hi = rd if (ik is None or ik in dflt) else ru
            v = rng.uniform(lo, hi)
            row.append(v)
            if key == "op_hours":
                if d["op_end"] - d["op_start"] < 24 and d.get("sched", d["use"]) != "residential":
                    d["op_end"] = int(np.clip(round(d["op_end"] + v), d["op_start"] + 4, 24))
            elif key in ("heat_sp", "cool_sp"):
                d[key] = d[key] + v
            elif key == "occ_m2_pp":
                d[key] = d[key] * v
            elif key in d and isinstance(d[key], (int, float)) and (key != "hr_eff"):
                d[key] = d[key] * v
        out.append(d)
        X.append(row)
    return out, np.array(X)


def evaluate_sample(d, wx, inp, calib):
    th = energy.thermal_quick(d, wx, calib)
    hourly = energy.plant(d, wx, th)
    S = energy.summarize(d, hourly, wx, inp)
    B = tariff.bill(d["country"], S["elec_h"], S["pv_h"], S["fuel_kwh"], S["dh_kwh"], inp)
    mon = S["monthly"]
    m_elec = sum(mon[k] for k in energy.ELEC_EU)
    m_fuel = sum(mon[k] for k in energy.FUEL_EU) + mon["heat_dh"] + mon["dhw_dh"] + mon["cool_dc"]
    return {"eui": S["site_kwh"] / d["geo"]["gfa"], "cost": B["energy_total"], "elec": S["elec_kwh"], "fuel": S["fuel_kwh"] + S["dh_kwh"],
            "m_elec": m_elec, "m_fuel": m_fuel}


def input_uncertainty(base, inp, wx, calib=None, n=120, scale_to=None):
    """기준설계 EUI·비용의 불확실성 범위. scale_to: 정밀해석 결과(EUI)로 중앙값을 맞추기 위한 기준값(분포 형상만 사용)."""
    designs, X = sample_designs(base, inp, n)
    res = [evaluate_sample(d, wx, inp, calib) for d in designs]
    eui = np.array([r["eui"] for r in res])
    cost = np.array([r["cost"] for r in res])
    nominal = evaluate_sample(base, wx, inp, calib)
    rel_eui = eui / nominal["eui"]
    rel_cost = cost / nominal["cost"]
    ref_eui = scale_to if scale_to else nominal["eui"]
    # 입력별 기여도: 스피어만 순위상관
    contrib = []
    r_eui = np.argsort(np.argsort(eui))
    for j, p in enumerate(PARAMS):
        rx = np.argsort(np.argsort(X[:, j]))
        rho = float(np.corrcoef(rx, r_eui)[0, 1]) if X[:, j].std() > 0 else 0.0
        contrib.append({"입력": p[4], "순위상관": rho, "기본값 적용": (p[5] in defaulted(inp)) if p[5] else False})
    contrib.sort(key=lambda c: -abs(c["순위상관"]))
    return {
        "n": n,
        "eui_p10": float(np.percentile(rel_eui, 10) * ref_eui), "eui_p50": float(np.percentile(rel_eui, 50) * ref_eui),
        "eui_p90": float(np.percentile(rel_eui, 90) * ref_eui),
        "cost_rel_p10": float(np.percentile(rel_cost, 10)), "cost_rel_p90": float(np.percentile(rel_cost, 90)),
        "contrib": contrib, "samples": (designs, X, res),
        "note": "기본값 항목은 넓은 범위, 입력 항목은 좁은 범위의 균등분포 표본(간편모델·보정계수 적용). 기상(TMY)·요금 변동은 미포함.",
    }


def g14_metrics(pred, meas):
    pred, meas = np.asarray(pred, float), np.asarray(meas, float)
    n = len(meas)
    if n == 0 or meas.mean() == 0:
        return None
    if n >= 12:      # ASHRAE Guideline 14 월별 산식 (자유도 n-1)
        nmbe = (meas - pred).sum() / ((n - 1) * meas.mean()) * 100
        cv = np.sqrt(((meas - pred) ** 2).sum() / (n - 1)) / meas.mean() * 100
    else:            # 연간 자료(전력·연료 등 소수 항목): 합계 편차와 항목별 RMSE 비율(판정용 아님)
        nmbe = (meas.sum() - pred.sum()) / meas.sum() * 100
        cv = np.sqrt(((meas - pred) ** 2).mean()) / meas.mean() * 100
    return {"NMBE_%": float(nmbe), "CVRMSE_%": float(cv), "n": n,
            "pass": bool(abs(nmbe) <= 5 and cv <= 15) if n >= 12 else None,
            "criterion": "ASHRAE Guideline 14-2014 월별: |NMBE| ≤ 5%, CV(RMSE) ≤ 15%" + ("" if n >= 12 else " (월별 12개 자료가 아니므로 판정 불가 - 연간 편차만 참고)")}


def calibrate(base, inp, wx, calib, measured, n=150):
    """실측(월별 전력·연료 또는 연간)에 맞는 물리적 입력 조합 탐색. 반환: 최적 표본 파라미터·적합도."""
    designs, X, res = input_uncertainty(base, inp, wx, calib, n=n)["samples"]
    me, mf = measured.get("monthly_elec_kwh"), measured.get("monthly_fuel_kwh")
    best, best_s = None, 1e18
    for i, r in enumerate(res):
        if me:
            pe = r["m_elec"]
            pred = list(pe) + (list(r["m_fuel"]) if mf else [])
            meas = list(me) + (list(mf) if mf else [])
        elif measured.get("annual_site_kwh") and not measured.get("annual_elec_kwh"):
            pred, meas = [r["elec"] + r["fuel"]], [measured["annual_site_kwh"]]
        else:
            pred = [r["elec"]] + ([r["fuel"]] if measured.get("annual_fuel_kwh") is not None else [])
            meas = [measured.get("annual_elec_kwh") or 0] + ([measured["annual_fuel_kwh"]] if measured.get("annual_fuel_kwh") is not None else [])
        m = g14_metrics(pred, meas)
        s = abs(m["NMBE_%"]) + m["CVRMSE_%"]
        if s < best_s:
            best_s, best = s, (i, m, pred, meas)
    i, m, pred, meas = best
    nominal = evaluate_sample(base, wx, inp, calib)
    if me:
        pred0 = list(nominal["m_elec"]) + (list(nominal["m_fuel"]) if mf else [])
    elif measured.get("annual_site_kwh") and not measured.get("annual_elec_kwh"):
        pred0 = [nominal["elec"] + nominal["fuel"]]
    else:
        pred0 = [nominal["elec"]] + ([nominal["fuel"]] if measured.get("annual_fuel_kwh") is not None else [])
    params = {p[4]: float(X[i, j]) for j, p in enumerate(PARAMS)}
    return {"before": g14_metrics(pred0, meas), "after": m, "params": params, "design": designs[i],
            "note": "물리적 허용범위 내 입력 조합 탐색(임의 배율 보정 아님). 보정에 사용한 기간과 다른 기간 자료로 별도 검증 권장."}
