"""v4 CFD 연동 검증.
1) 열쾌적 지표: ISO 7730 부록 D 표 D.1 의 PMV·PPD 계산 예와 대조, DR·수직온도차 식 손계산 대조
2) OpenFOAM 사전 형식 변환·잔차 해석·수렴 판정 (OpenFOAM 없이 실행)
3) --run : OpenFOAM 실제 실행 (실내 대표실 열수지, 정육면체 풍압계수 벤치마크, 격자 민감도)
실행: .venv\\Scripts\\python.exe tests\\t_cfd.py [--run]
"""
import json
import math
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.stdout.reconfigure(encoding="utf-8")
from core import comfort, foam  # noqa: E402

RUN = "--run" in sys.argv
fails, n, skipped, log = [], 0, [], []


def chk(ok, msg, detail=""):
    global n
    n += 1
    log.append({"ok": bool(ok), "check": msg, "detail": detail})
    print(("OK   " if ok else "FAIL ") + msg + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(msg)


# ---------------------------------------------------------------- 1. PMV/PPD — 공개 검증 데이터와 대조
# 출처: FedericoTartarini/validation-data-comfort-models v1.1.0 ts_pmv_ppd.json (pythermalcomfort 시험 데이터,
#       'ISO 7730 2005' 12건 + 'ASHRAE 55 2017' SI 8건). 허용오차는 그 파일의 tolerance(PMV ±0.1, PPD ±1).
# (ta, tr, v, RH, met, clo, PMV, PPD, 출처)
REF = [(22, 22, 0.1, 60, 1.2, 0.5, -0.8, 16.9, "ISO"), (27, 27, 0.1, 60, 1.2, 0.5, 0.8, 17.3, "ISO"),
       (27, 27, 0.3, 60, 1.2, 0.5, 0.4, 8.9, "ISO"), (23.5, 25.5, 0.1, 60, 1.2, 0.5, -0.0, 5.0, "ISO"),
       (23.5, 25.5, 0.3, 60, 1.2, 0.5, -0.6, 11.4, "ISO"), (19, 19, 0.1, 40, 1.2, 1.0, -0.6, 12.5, "ISO"),
       (23.5, 23.5, 0.3, 40, 1.2, 1.0, 0.1, 5.3, "ISO"), (23.0, 21.0, 0.1, 40, 1.2, 1.0, 0.1, 5.1, "ISO"),
       (23.0, 21.0, 0.3, 40, 1.2, 1.0, -0.2, 5.6, "ISO"), (22.0, 22.0, 0.1, 60, 1.6, 0.5, 0.1, 5.0, "ISO"),
       (27.0, 27.0, 0.1, 60, 1.6, 0.5, 1.2, 33.9, "ISO"), (27.0, 27.0, 0.3, 60, 1.6, 0.5, 0.9, 24.1, "ISO"),
       (19.6, 19.6, 0.1, 86, 1.1, 1.0, -0.5, 9.7, "ASHRAE"), (23.9, 23.9, 0.1, 66, 1.1, 1.0, 0.5, 9.8, "ASHRAE"),
       (25.7, 25.7, 0.1, 15, 1.1, 1.0, 0.5, 10.8, "ASHRAE"), (21.2, 21.2, 0.1, 20, 1.1, 1.0, -0.5, 9.7, "ASHRAE"),
       (23.6, 23.6, 0.1, 67, 1.1, 0.5, -0.5, 9.7, "ASHRAE"), (26.8, 26.8, 0.1, 56, 1.1, 0.5, 0.5, 10.6, "ASHRAE"),
       (27.9, 27.9, 0.1, 13, 1.1, 0.5, 0.5, 10.2, "ASHRAE"), (24.7, 24.7, 0.1, 16, 1.1, 0.5, -0.5, 9.9, "ASHRAE")]
worst = 0.0
for ta, tr, v, rh, met, clo, p_ref, ppd_ref, src in REF:
    p, d = comfort.pmv_ppd(ta, tr, v, rh, met, clo)
    worst = max(worst, abs(float(p) - p_ref))
    chk(abs(float(p) - p_ref) <= 0.1 and abs(float(d) - ppd_ref) <= 1.0,
        f"PMV/PPD {src} 기준값 (ta={ta}, tr={tr}, v={v}, RH={rh}, met={met}, clo={clo})",
        f"PMV {float(p):+.2f} (기준 {p_ref:+.1f}), PPD {float(d):.1f} (기준 {ppd_ref})")
chk(worst <= 0.1, "PMV 최대 오차 ±0.1 이내 (20건)", f"{worst:.3f}")
p, d = comfort.pmv_ppd(np.array([22.0, 27.0]), np.array([22.0, 27.0]), 0.1, 60, 1.2, 0.5)
chk(np.allclose(p, [-0.75, 0.77], atol=0.1), "배열 입력(numpy) 결과가 개별 계산과 같음", f"{np.round(p, 2)}")
_, d0 = comfort.pmv_ppd(25.0, 25.0, 0.1, 50, 1.1, 0.7)
chk(float(d0) >= 5.0, "PPD 최솟값 5% (PMV=0 일 때)", f"{float(d0):.2f}")

# ---------------------------------------------------------------- 1-2. v4.2 SET·냉각효과·SolarCal·적응형 — 공개 검증 데이터
# 출처: validation-data-comfort-models v1.1.0 (ts_set.json 허용오차 0.5, ts_cooling_effect.json 0.1, ts_solar_gain.json 0.1,
#       ts_adaptive_ashrae/en.json 0.1). SET 1~38 = 'ASHRAE 55 2017' 수록값.
SET_D = dict(tdb=25, tr=25, rh=50, v=0.15, met=1, clo=0.5)
SET_REF = [({"tdb": 25, "rh": 10}, 23.3), ({"tdb": 0}, 12.1), ({"tdb": 10}, 16.8), ({"tdb": 15}, 19.2), ({"tdb": 20}, 21.5),
           ({"tdb": 30}, 26.4), ({"tdb": 40}, 34.3), ({"rh": 90}, 24.9), ({"v": 0.1}, 24.0), ({"v": 0.6}, 21.3),
           ({"v": 1.1}, 20.2), ({"v": 3}, 18.6), ({"tr": 10}, 15.3), ({"tr": 40}, 31.6), ({"clo": 0.1}, 20.7), ({"clo": 1}, 27.2),
           ({"clo": 2}, 32.4), ({"clo": 4}, 37.6), ({"met": 0.8}, 23.3), ({"met": 2}, 25.9), ({"met": 4}, 30.5), ({}, 23.8),
           ({"v": 1.1, "met": 2}, 24.0), ({"v": 1.1, "met": 3}, 27.4), ({"v": 1.1, "met": 4}, 30.3),
           ({"v": 1.1, "met": 1.5, "clo": 0.5}, 22.3), ({"v": 1.1, "met": 1.5, "clo": 0.75}, 24.8), ({"v": 1.1, "met": 1.5, "clo": 0.1}, 17.6),
           ({"tdb": 29, "v": 1.1, "met": 1.5}, 25.0), ({"tdb": 27, "v": 1.1, "met": 1.5, "clo": 0.75}, 26.2),
           ({"tdb": 20, "v": 1.1, "met": 1.5, "clo": 0.1}, 13.3), ({"tr": 27, "v": 1.1, "met": 1.5}, 22.9),
           ({"tr": 29, "v": 1.1, "met": 1.5}, 23.5), ({"tr": 31, "v": 1.1, "met": 1.5}, 24.0), ({"tr": 27, "v": 1.3, "met": 1.5}, 22.5),
           ({"tr": 29, "v": 1.5, "met": 1.5}, 22.8), ({"tr": 31, "v": 1.7, "met": 1.5}, 23.1)]
SET_CE = [({"met": 2}, 20.5), ({"met": 3}, 20.9), ({"met": 1.5}, 20.5), ({"met": 1.5, "clo": 0.75}, 23.1), ({"met": 1.5, "clo": 0.1}, 15.6),
          ({"tdb": 29, "met": 1.5}, 23.3), ({"tdb": 27, "met": 1.5, "clo": 0.75}, 24.5), ({"tdb": 20, "met": 1.5, "clo": 0.1}, 11.2),
          ({"tr": 27, "met": 1.5}, 21.1), ({"tr": 29, "met": 1.5}, 21.7), ({"tr": 31, "met": 1.5}, 22.3),
          ({"tr": 27, "v": 1.3, "met": 1.5}, 20.8), ({"tr": 29, "v": 1.5, "met": 1.5}, 21.0), ({"tr": 31, "v": 1.7, "met": 1.5}, 21.3)]
worst = 0.0
for mod, ref in SET_REF:
    a = dict(SET_D, **mod)
    worst = max(worst, abs(comfort.set_tmp(a["tdb"], a["tr"], a["v"], a["rh"], a["met"], a["clo"]) - ref))
for mod, ref in SET_CE:
    a = dict(SET_D, v=1.1, met=2, clo=0.5)
    a.update(mod)
    worst = max(worst, abs(comfort.set_tmp(a["tdb"], a["tr"], a["v"], a["rh"], a["met"], a["clo"], calculate_ce=True) - ref))
chk(worst <= 0.5, f"SET(Gagge 2절점) 검증 데이터 {len(SET_REF) + len(SET_CE)}건(ASHRAE 55 2017 수록 37건 포함) 허용오차 0.5 K", f"최대 오차 {worst:.2f} K")
CE_REF = []
for tt in (10, 20, 30):
    vals = {10: [8.19, 10.94, 12.54, 0, 8.05, 10.77, 12.35, 0, 7.91, 10.6, 12.16],
            20: [0, 5.04, 6.62, 7.51, 0, 4.84, 6.37, 7.24, 0, 4.64, 6.12, 6.97],
            30: [0, 3.64, 4.32, 4.69, 0, 3.55, 4.25, 4.61, 0, 3.4, 4.1, 4.46]}[tt]
    combos = ([(10, 1.1), (10, 2.1), (10, 3.1), (35, 0.1), (35, 1.1), (35, 2.1), (35, 3.1), (60, 0.1), (60, 1.1), (60, 2.1), (60, 3.1)] if tt == 10
              else [(rh, v) for rh in (10, 35, 60) for v in (0.1, 1.1, 2.1, 3.1)])
    CE_REF += [(tt, tt, v, rh, 1, 0.5, ce) for (rh, v), ce in zip(combos, vals)]
CE_REF += [(25, 25, 0.05, 50, 1, 0.6, 0), (25, 25, 0.5, 50, 1, 0.6, 2.17), (27, 25, 0.5, 50, 1, 0.6, 1.85), (29, 25, 0.5, 50, 1, 0.6, 1.63),
           (31, 25, 0.5, 50, 1, 0.6, 1.42), (25, 27, 0.5, 50, 1, 0.6, 2.44), (25, 29, 0.5, 50, 1, 0.6, 2.81), (25, 25, 0.2, 50, 1, 0.6, 0.67),
           (25, 25, 0.8, 50, 1, 0.6, 2.93), (25, 25, 0.0, 50, 1, 0.6, 0), (25, 25, 0.5, 60, 1, 0.6, 2.13), (25, 25, 0.5, 80, 1, 0.6, 2.06),
           (25, 25, 0.5, 20, 1, 0.6, 2.29), (25, 25, 0.5, 60, 1.3, 0.6, 2.84), (25, 25, 0.5, 60, 1.6, 0.6, 3.5),
           (25, 25, 0.5, 60, 1, 0.3, 2.41), (25, 25, 0.5, 60, 1, 1, 2.05)]
errs = [abs(comfort.cooling_effect(t, r, v, rh, m, c) - ce) for t, r, v, rh, m, c, ce in CE_REF]
chk(max(errs) <= 0.1, f"상승 기류 냉각효과 CE 검증 데이터 {len(CE_REF)}건 허용오차 0.1 K", f"최대 오차 {max(errs):.3f} K")
# ts_pmv_ppd.json ASHRAE 상승 기류 3건(airspeed_control false): tdb=tr=[26,24,22], vr=[0.9,0.6,0.3], RH 50, 1.3 met, 0.7 clo
p_ash, d_ash, _ = comfort.pmv_ashrae(np.array([26.0, 24.0, 22.0]), np.array([26.0, 24.0, 22.0]), np.array([0.9, 0.6, 0.3]), 50, 1.3, 0.7)
chk(np.allclose(p_ash, [-0.14, -0.43, -0.57], atol=0.1) and np.allclose(d_ash, [5.4, 8.8, 11.8], atol=1.0),
    "ASHRAE 55-2023 PMV(상승 기류, SET 냉각효과) 검증 데이터 3건", f"PMV {np.round(p_ash, 2)}, PPD {np.round(d_ash, 1)}")
p0, _, ce0 = comfort.pmv_ashrae(25, 25, 0.1, 50, 1.2, 0.5)
chk(float(ce0) == 0.0 and abs(float(p0) - float(comfort.pmv_ppd(25, 25, 0.1, 50, 1.2, 0.5)[0])) < 1e-9, "ASHRAE PMV: 0.1 m/s 이하에서는 냉각효과 0 → ISO PMV 와 같음")
p_fan = float(comfort.pmv_ashrae(28, 28, 0.6, 50, 1.2, 0.5)[0])
p_iso = float(comfort.pmv_ppd(28, 28, 0.6, 50, 1.2, 0.5)[0])
chk(p_fan < p_iso + 1e-9, "상승 기류 0.6 m/s: ASHRAE(SET 냉각효과) PMV ≤ ISO PMV(풍속 직접 대입)", f"ASHRAE {p_fan:+.2f} vs ISO {p_iso:+.2f}")
SG_B = dict(alt=30, sharp=120, idir=800, tsol=0.5, fsvv=0.5, fbes=0.5, asw=0.7, sit=True)
SG = [(dict(alt=45, sharp=0, idir=700, tsol=0.8, fsvv=0.2), 64.9, 15.5), (dict(alt=0), 43.3, 10.4), (dict(alt=60), 63.2, 15.1), (dict(alt=90), 65.3, 15.6),
      (dict(sharp=0), 63.1, 15.1), (dict(sharp=30), 62.4, 14.9), (dict(sharp=60), 60.5, 14.5), (dict(sharp=90), 57.2, 13.7),
      (dict(sharp=150), 51.7, 12.4), (dict(sharp=180), 49.0, 11.7), (dict(sit=False), 59.3, 13.6), (dict(idir=400), 27.4, 6.6),
      (dict(idir=600), 41.1, 9.8), (dict(idir=1000), 68.5, 16.4), (dict(tsol=0.1), 11.0, 2.6), (dict(tsol=0.3), 32.9, 7.9),
      (dict(tsol=0.7), 76.7, 18.4), (dict(fsvv=0.1), 29.3, 7.0), (dict(fsvv=0.3), 42.1, 10.1), (dict(fsvv=0.7), 67.5, 16.2),
      (dict(fbes=0.1), 36.4, 8.7), (dict(fbes=0.3), 45.6, 10.9), (dict(fbes=0.7), 64.0, 15.3), (dict(asw=0.3), 23.5, 5.6),
      (dict(asw=0.5), 39.1, 9.4), (dict(asw=0.9), 70.4, 16.9), (dict(), 54.8, 13.1)]
we = wd = 0.0
for mod, erf_ref, dm_ref in SG:
    a = dict(SG_B, **mod)
    erf, dm = comfort.solar_gain(a["alt"], a["sharp"], a["idir"], a["tsol"], a["fsvv"], a["fbes"], a["asw"], a["sit"])
    we, wd = max(we, abs(round(erf, 1) - erf_ref)), max(wd, abs(round(dm, 1) - dm_ref))
chk(we <= 0.1 and wd <= 0.1, f"SolarCal(ASHRAE 55) ERF·ΔMRT 검증 데이터 {len(SG)}건 허용오차 0.1", f"ERF {we:.2f}, ΔMRT {wd:.2f}")
AD = [(17, 23.1), (25, 25.6), (16, 22.8), (23, 24.9), (20, 24.0)]
chk(all(abs(comfort.adaptive_ashrae(t)["tmp_cmf"] - r) <= 0.1 for t, r in AD) and comfort.adaptive_ashrae(9) is None,
    "ASHRAE 55 적응형 쾌적온도 0.31·Trm+17.8 (검증 데이터 5건, Trm<10 °C 적용 불가)")
a80 = comfort.adaptive_ashrae(16)
chk(a80["low_80"] <= 26 <= a80["up_80"] and not (a80["low_80"] <= 30 <= a80["up_80"]) and not (a80["low_90"] <= 26 <= a80["up_90"]),
    "ASHRAE 적응형 80%/90% 범위 판정(Trm 16: 26 °C 는 80% 만족·90% 불만족, 30 °C 불만족 - 검증 데이터와 같음)")
e20, e28 = comfort.adaptive_en(20), comfort.adaptive_en(28)
chk(abs(e20["tmp_cmf"] - 25.4) < 0.05 and abs(e20["up_i"] - 27.4) < 0.05 and abs(e20["low_iii"] - 20.4) < 0.05 and abs(e28["up_ii"] - 31.0) < 0.05
    and comfort.adaptive_en(9) is None, "EN 16798-1 적응형 범주 I~III 경계(검증 데이터 2건 + 적용 범위)")
chk(abs(comfort.f_svv(1, 1, 1) - math.degrees(math.atan(0.5)) ** 2 / 16200) < 1e-12, "SolarCal 하늘 형태계수 f_svv 식")

# ---------------------------------------------------------------- 2. DR, 수직 온도차, ADPI — 식 손계산
dr = float(comfort.draft_rate(20.0, 0.25, 40.0))
dr_hand = (34 - 20) * (0.25 - 0.05) ** 0.62 * (0.37 * 0.25 * 40 + 3.14)
chk(abs(dr - dr_hand) < 1e-9, "DR = (34−ta)(v−0.05)^0.62(0.37·v·Tu+3.14) 손계산", f"{dr:.2f}%")
chk(float(comfort.draft_rate(24.0, 0.04, 40.0)) == 0.0, "v < 0.05 m/s 이면 DR = 0")
chk(abs(float(comfort.vertical_pd(3.0)) - 100 / (1 + np.exp(5.76 - 0.856 * 3))) < 1e-9, "수직 온도차 3K 불만족률 식", f"{float(comfort.vertical_pd(3.0)):.2f}%")
chk(float(comfort.vertical_pd(3.0)) < 5.0 < float(comfort.vertical_pd(4.0)), "ISO 7730 범주 B 한계(3K)에서 PD < 5%, 4K 에서 초과")
# θ = (t−24) − 8(v−0.15): (24,0.1)→+0.4 만족, (24,0.2)→−0.4 만족, (24,0.4)→ v≥0.35 불만족, (22,0.1)→−1.6 만족 → 75%
chk(comfort.adpi([24.0, 24.0, 24.0, 22.0], [0.1, 0.2, 0.4, 0.1], 24.0) == 75.0, "ADPI: 4점 중 3점 만족 → 75% (손계산)")
chk(comfort.adpi([24.0, 21.0], [0.1, 0.1], 24.0) == 50.0, "ADPI: θ = −2.6 K 인 점은 불만족 → 50%")
chk(comfort.category(0.45) == "B" and comfort.category(0.15) == "A" and comfort.category(0.9) == "범주 밖", "ISO 7730 범주 판정")

# ---------------------------------------------------------------- 3. OpenFOAM 사전 형식·잔차·수렴 판정 (OpenFOAM 불필요)
txt = foam.foam_file("dictionary", "controlDict", {"application": "simpleFoam", "endTime": 500, "writeControl": "timeStep",
                                                   "functions": {"probe": {"type": "probes", "fields": ["U", "T"], "probeLocations": [(1.0, 2.0, 1.1)]}}})
chk("application simpleFoam;" in txt and "probeLocations ((1 2 1.1));" in txt.replace("1.0", "1").replace("2.0", "2"),
    "dict → OpenFOAM 사전 형식(키 값; 중첩 블록, 벡터 목록)", txt.splitlines()[-6].strip())
fake = "\nTime = 1\nsmoothSolver:  Solving for Ux, Initial residual = 1, Final\nsmoothSolver:  Solving for Uy, Initial residual = 0.5, Final\n" \
       "GAMG:  Solving for p_rgh, Initial residual = 1, Final\n" + \
       "".join(f"\nTime = {i}\nsmoothSolver:  Solving for Ux, Initial residual = {10 ** -(i / 50):.3e}, Final\n"
               f"GAMG:  Solving for p_rgh, Initial residual = {10 ** -(i / 70):.3e}, Final\n" for i in range(2, 301))
h = foam.parse_residuals(fake)
chk(len(h["U"]) == 300 and abs(h["U"][0] - 1.0) < 1e-12, "잔차 해석: 반복 300회, Ux·Uy 를 U 로 묶어 최댓값", f"U[0]={h['U'][0]}")
cv = foam.convergence(h)
chk(cv["ok"] and cv["iters"] == 300, "수렴 판정: U 1e-6 < 1e-4, p_rgh 5e-5 < 1e-3 → 수렴", f"{cv['final']}")
cv2 = foam.convergence({"U": [1e-2, 5e-3], "p_rgh": [1e-2]})
chk(not cv2["ok"] and cv2["notes"], "수렴 판정: 잔차 큼 → 미수렴 + 사유", "; ".join(cv2["notes"]))
cv3 = foam.convergence(h, probes={"T1": [24.0] * 50 + [24.0 + 0.5 * (i % 2) for i in range(50)]})
chk(not cv3["ok"], "수렴 판정: 감시점 값이 진동(2%) → 미수렴", "; ".join(cv3["notes"]))
chk(foam.win_to_wsl(r"C:\GreenLCC\runs\cfd\x") == "/mnt/c/GreenLCC/runs/cfd/x", "Windows 경로 → WSL 경로 변환")

# ---------------------------------------------------------------- 4. OpenFOAM 실제 실행 (--run)
st = foam.status(refresh=True)
print("OpenFOAM:", st["message"])
if RUN and st["ok"]:
    import t_cfd_run  # noqa: E402  (실행 시험은 별도 파일 - 실내·실외 모듈 완성 후 추가)
    t_cfd_run.run(chk, skipped)
elif RUN:
    skipped.append("OpenFOAM 실행 시험(설치 안 됨: " + st["message"] + ")")
else:
    skipped.append("OpenFOAM 실행 시험(--run 옵션으로 실행)")

print(f"\n점검 {n}건, 실패 {len(fails)}건" + (f", 건너뜀: {skipped}" if skipped else ""))
os.makedirs(os.path.join(ROOT, "outputs", "validation"), exist_ok=True)
with open(os.path.join(ROOT, "outputs", "validation", "t_cfd.json"), "w", encoding="utf-8") as f:
    json.dump({"n": n, "fails": fails, "skipped": skipped, "log": log}, f, ensure_ascii=False, indent=1)
sys.exit(1 if fails else 0)
