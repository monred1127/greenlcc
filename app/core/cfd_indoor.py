"""실내 CFD (OpenFOAM buoyantSimpleFoam): 외주부 대표실의 기류·온도 분포 → 열쾌적(PMV/PPD·DR·수직온도차·ADPI)·공기연령.

대표실: 기준층에서 면적당 현열부하가 가장 큰 외주부 존(EnergyPlus 설계일 해석, eplus.room_conditions)의 한 칸
  - 좌표: x = 창 벽(0)에서 실 안쪽(D), y = 실 폭(Wr), z = 바닥(0)~천장(H). 창은 x=0 벽.
  - 폭 Wr = 외벽 길이와 6 m 중 작은 값(최소 3 m), 깊이 D = 외주부 깊이 4.57 m(단일존이면 실 깊이, 최대 8 m)
  - 천장고 H = 층고가 3.3 m 를 넘으면 2.8 m(천장 속 공간 가정), 아니면 층고
경계조건(설계일 최대부하 시각):
  - 창·외벽: EnergyPlus 실내측 표면온도(고정온도), 그 밖의 벽은 단열(인접실 동일 조건)
  - 투과 일사: 직달 일사가 닿는 바닥 범위(태양 프로파일각)에 열유속으로 부여
  - 내부발열: 재실자·기기의 대류분은 책상 높이 체적 발열, 조명 대류분은 천장 하부 체적 발열, 복사분은 바닥 열유속(복사 모델 생략)
  - 급기: 공조 방식별 - 천장 선형 디퓨저(혼합), 벽걸이(주거 냉방), 외기+복사 천장/바닥난방, 창 자연환기
  - 급기온도: 정상상태 열수지(내부발열 + 일사 + 외피 대류 열전달)를 급기가 제거하도록 결정 → 실 평균 ≈ 설정온도
지표: comfort.py (ISO 7730, ASHRAE 55/113), 공기연령(OpenFOAM age 기능), 실 열수지 확인
한계: 복사 열교환은 계산하지 않고 평균복사온도를 표면온도·입체각으로 따로 계산, 재실자 직달 일사 미반영, 정상상태(RANS)
"""
import glob
import math
import os

import numpy as np

from . import comfort, foam
from .foam import Raw

RHO, CP = 1.20, 1005.0
SUPPLY = {"ceiling_slot": "천장 선형 디퓨저(혼합 환기)", "sidewall": "벽걸이 실내기(주거 냉방)",
          "radiant": "외기 천장 공급 + 복사 냉난방 패널", "floor_heating": "바닥난방 + 외기 공급",
          "natural": "창 자연환기"}
QUALITY = {"coarse": 0.15, "medium": 0.10, "fine": 0.075}       # 격자 간격(m)


def supply_type(hvac, kind):
    if hvac == "doas_radiant":
        return "radiant"
    if hvac == "resi":
        return "sidewall" if kind == "cool" else "floor_heating"
    return "ceiling_slot"


# ------------------------------------------------------------------ 태양 위치·평균복사온도
def sun_profile(lat, month, hour, facade_az):
    """설계일(21일) 지방표준시 hour 의 태양 고도·방위와 창 면에 대한 프로파일각(°). 직달이 창에 안 닿으면 None."""
    n = int(np.cumsum([0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30])[month - 1] + 21)
    dec = math.radians(23.45 * math.sin(math.radians(360 * (284 + n) / 365)))
    ha = math.radians(15 * (hour - 12.0))
    la = math.radians(lat)
    sa = math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha)
    alt = math.asin(max(min(sa, 1.0), -1.0))
    if alt <= 0.02:
        return None
    az = math.degrees(math.atan2(math.sin(ha), math.cos(ha) * math.sin(la) - math.tan(dec) * math.cos(la))) + 180.0
    gam = math.radians(((az - facade_az + 180) % 360) - 180)
    if abs(gam) >= math.pi / 2 - 0.02:
        return None
    prof = math.degrees(math.atan(math.tan(alt) / math.cos(gam)))
    return {"alt": math.degrees(alt), "az": az % 360, "gamma": math.degrees(gam), "profile": prof}


def _solid_angle_rect(p, rect):
    """점 p 에서 축정렬 직사각형(rect: {'axis': 0|1|2, 'c': 좌표, 'u': (u0,u1), 'v': (v0,v1)})이 보이는 입체각."""
    ax = rect["axis"]
    o = [i for i in range(3) if i != ax]
    d = abs(p[ax] - rect["c"])
    if d < 1e-6:
        return 0.0

    def corner(a, b):         # 수선의 발을 한 꼭짓점으로 하는 a×b 직사각형의 입체각(부호 포함)
        return math.copysign(1, a) * math.copysign(1, b) * math.atan(abs(a * b) / (d * math.sqrt(d * d + a * a + b * b)))
    u0, u1 = rect["u"][0] - p[o[0]], rect["u"][1] - p[o[0]]
    v0, v1 = rect["v"][0] - p[o[1]], rect["v"][1] - p[o[1]]
    return abs(corner(u1, v1) - corner(u0, v1) - corner(u1, v0) + corner(u0, v0))


def mrt_points(pts, surfaces, t_air):
    """점별 평균복사온도: 작은 구(인체 근사)의 형태계수 F = Ω/4π. 나머지 방향은 실내 공기온도의 표면으로 본다.
    surfaces: [(rect, 온도°C)] (서로 겹치지 않게 넘김)."""
    out = np.empty(len(pts))
    for i, p in enumerate(pts):
        acc, fsum = 0.0, 0.0
        for rect, ts in surfaces:
            f = _solid_angle_rect(p, rect) / (4 * math.pi)
            acc += f * (ts + 273.15) ** 4
            fsum += f
        acc += max(1.0 - fsum, 0.0) * (t_air + 273.15) ** 4
        out[i] = acc ** 0.25 - 273.15
    return out


# ------------------------------------------------------------------ 대표실 조건
def room_spec(d, rc, kind, opts=None, q_design_m3s_m2=None):
    """설계값 d + room_conditions 결과(rc[kind]) → 대표실 CFD 입력(dict, 모두 숫자·문자열).
    opts: {'supply': 강제 급기방식, 'air_speed_fan': 천장팬 등 추가 기류(m/s), 'cool_sp_offset': 설정온도 완화(K),
           'natural': {'t_out', 'u_open'(개구부 유입 풍속), 'open_frac'}}"""
    from . import shapes
    o = dict(opts or {})
    c = rc[kind]
    g = d["geo"]
    h_floor = g["h"]
    H = 2.8 if h_floor > 3.3 else h_floor
    Wr = max(3.0, min(6.0, c["facade_len"]))
    D = shapes.PERIM_DEPTH if c["zone_area"] < 0.95 * c["facade_len"] * 8.0 else min(8.0, c["zone_area"] / c["facade_len"])
    D = min(max(D, 3.0), 8.0)
    A = D * Wr
    t_set = (d["cool_sp"] + o.get("cool_sp_offset", 0.0)) if kind == "cool" else d["heat_sp"]
    persons = A / d["occ_m2_pp"]
    q_people = persons * (75.0 if kind == "cool" else 75.0)          # 사무 작업 현열 약 75 W/인(ASHRAE HOF Ch.18 표 1)
    q_equip = d["epd"] * A if kind == "cool" else 0.0                # 난방 설계는 내부발열 없음(설계일 해석과 동일)
    q_light = d["lpd"] * A * float(d.get("light_ctrl", 1.0)) if kind == "cool" else 0.0
    if kind == "heat":
        q_people = 0.0
    solar = c["solar_w"] * Wr / c["facade_len"] if kind == "cool" else 0.0
    # 창 크기: 층고 기준 창면적비를 실 폭에 적용, 천장고 안에 들어가도록 제한
    wwr = c.get("wwr") or g.get("wwr") or 0.3
    a_win = wwr * Wr * h_floor
    hw = min(H - 0.5, max(1.0, a_win / (0.95 * Wr)))
    ww = min(0.95 * Wr, a_win / hw)
    sill = max(0.3, min(0.8, (H - hw) / 2))
    win = {"y0": (Wr - ww) / 2, "y1": (Wr + ww) / 2, "z0": sill, "z1": sill + hw}
    t_win = c["t_win"] if c["t_win"] is not None else t_set
    t_wall = c["t_wall"] if c["t_wall"] is not None else t_set
    # 직달 일사가 닿는 바닥 범위
    sun = None
    if solar > 0 and kind == "cool":
        sun = sun_profile(rc.get("lat", 37.5), rc.get("cool_month", 7), c["hour"], c.get("azimuth", 180.0))
    if sun and sun["profile"] > 1:
        depth = (win["z1"]) / math.tan(math.radians(sun["profile"]))
        sun_x = (max(0.0, win["z0"] / math.tan(math.radians(sun["profile"]))), min(D - 0.3, max(0.5, depth)))
    else:
        sun_x = (0.0, min(1.0, D - 0.3))                              # 확산 일사: 창가 1 m
    if sun_x[1] - sun_x[0] < 0.3:
        sun_x = (max(0.0, sun_x[1] - 0.3), sun_x[1])
    # 복사분(재실자·기기 30%, 조명 60%) → 바닥, 대류분 → 체적 발열
    rad = 0.3 * (q_people + q_equip) + 0.6 * q_light
    q_occ_conv = 0.7 * (q_people + q_equip)
    q_light_conv = 0.4 * q_light
    # 외피 대류 열전달(실내측 대류계수 3 W/m²K, ASHRAE HOF Ch.4 수직면 자연대류 근사)
    h_in = 3.0
    a_wall = D * 0 + Wr * H - ww * hw
    q_env = h_in * (ww * hw * (t_win - t_set) + a_wall * (t_wall - t_set))
    # 투과 일사 중 그 시각에 실내 공기로 전달되는 몫: EnergyPlus 존 현열부하(축열 시간지연 반영)와 맞춘다.
    # (정상상태 CFD 에 순간 일사를 모두 넣으면 구조체 축열분까지 공조가 처리하는 것으로 과대평가됨)
    q_ep = c["q_sens_w_m2"] * A
    solar_conv = min(solar, max(0.0, q_ep - (q_occ_conv + q_light_conv + rad + q_env))) if kind == "cool" else 0.0
    q_net = q_occ_conv + q_light_conv + rad + solar_conv + q_env     # >0 이면 냉각 필요(냉방), <0 이면 가열 필요
    oa = (persons * d["oa_lps_person"] + A * d["oa_lps_m2"]) / 1000.0
    sup = o.get("supply") or supply_type(d.get("hvac_system", "fcu"), kind)
    panel = 0.0
    if sup == "natural":
        nat = o["natural"]
        u_in = nat["u_open"]
        # 혼합운전 제어처럼 실 열부하를 처리하는 데 필요한 풍량만큼만 연다(최대 open_frac): Q = q / (ρ·cp·(설정 − 외기))
        q_max = u_in * ww * max(0.3, hw * nat.get("open_frac", 0.3))
        q_req = max(q_net, 0.0) / (RHO * CP * max(t_set - nat["t_out"], 1.0))
        q_flow = min(q_max, max(q_req, oa))
        open_h = max(0.1, q_flow / (u_in * ww))
        t_sup = nat["t_out"]
        inlet = {"kind": "window", "x": 0.0, "y0": win["y0"], "y1": win["y1"], "z0": win["z1"] - open_h, "z1": win["z1"], "U": (u_in, 0.0, 0.0)}
    else:
        if sup in ("radiant", "floor_heating"):
            q_flow = max(oa, 1e-3)
            t_sup = (18.0 if kind == "cool" else 20.0)
            q_air = RHO * CP * q_flow * (t_set - t_sup)                # 급기가 제거하는 열(+), 난방 시 음수면 가열
            panel = -(q_net - q_air)                                   # 패널 열유속 합계(W, + 는 실을 가열, − 는 냉각)
        elif kind == "cool":
            dt = 10.0 if sup == "ceiling_slot" else 9.0
            q_flow = max(q_net / (RHO * CP * dt), oa, 2.0 * A * H / 3600.0)
            t_sup = t_set - q_net / (RHO * CP * q_flow)
        else:
            q_flow = max(q_design_m3s_m2 * A if q_design_m3s_m2 else 0.0, oa, 4.0 * A * H / 3600.0)
            t_sup = min(t_set - q_net / (RHO * CP * q_flow), 45.0)
        if sup == "sidewall":
            # 벽걸이 실내기: 안쪽 벽 상부 0.8 m × 0.1 m 토출구, 창 쪽 수평 토출
            a_out = 0.8 * 0.1
            inlet = {"kind": "sidewall", "x": D, "y0": Wr / 2 - 0.4, "y1": Wr / 2 + 0.4, "z0": H - 0.35, "z1": H - 0.25,
                     "U": (-q_flow / a_out, 0.0, 0.0)}
        else:
            # 천장 선형 디퓨저: 창에서 0.8 m, 폭 0.1 m, 실 폭 −1 m 길이. 창 쪽 45° 하향 토출(법선 성분 = 풍량/면적)
            xs = min(0.8, D / 3)
            a_slot = 0.1 * (Wr - 1.0)
            vn = q_flow / a_slot
            inlet = {"kind": "ceiling", "x0": xs - 0.05, "x1": xs + 0.05, "y0": 0.5, "y1": Wr - 0.5, "U": (-vn, 0.0, -vn)}
    t_mean_expect = t_set
    return {"kind": kind, "supply": sup, "supply_label": SUPPLY[sup], "D": D, "W": Wr, "H": H, "area": A,
            "t_set": t_set, "t_win": t_win, "t_wall": t_wall, "t_out": (o.get("natural") or {}).get("t_out", c["t_out"]), "win": win,
            "persons": persons, "q_occ_conv": q_occ_conv, "q_light_conv": q_light_conv, "q_floor_rad": rad,
            "q_solar": solar_conv, "q_solar_transmitted": solar, "q_solar_stored": solar - solar_conv, "sun_x": sun_x, "sun": sun, "q_env": q_env, "q_net": q_net, "q_eplus_w": c["q_sens_w_m2"] * A,
            "oa_m3s": oa, "flow_m3s": q_flow, "t_sup": t_sup, "inlet": inlet, "panel_w": panel,
            "air_speed_fan": o.get("air_speed_fan", 0.0), "zone": c["zone"], "azimuth": c.get("azimuth"), "hour": c["hour"],
            "dni": c.get("dni") if kind == "cool" else 0.0, "win_tsol": c.get("win_tsol"),
            "pmv_method": "ashrae" if o.get("air_speed_fan") else "iso",
            "met": 1.2, "clo": (0.7 if sup == "natural" else 0.5) if kind == "cool" else 1.0,     # 자연환기 = 중간기(봄·가을 옷차림 0.7 clo)
            "rh": 50.0 if kind == "cool" else 35.0, "t_mean_expect": t_mean_expect}


# ------------------------------------------------------------------ OpenFOAM 케이스
def _box(x0, y0, z0, x1, y1, z1):
    return f"({x0:.4f} {y0:.4f} {z0:.4f}) ({x1:.4f} {y1:.4f} {z1:.4f})"


def _snap_spec(r, nx, ny, nz):
    """창·급배기구·일사 범위를 격자선에 맞추고(면 선택 오차 제거) 실제 면적으로 급기 속도를 다시 계산한 사양 사본."""
    import copy
    s = copy.deepcopy(r)
    D, W, H = s["D"], s["W"], s["H"]
    gx, gy, gz = D / nx, W / ny, H / nz

    def sn(v, g, lo, hi, n_min=1):
        return min(max(round(v / g) * g, lo), hi)

    def span(a, b, g, L):
        a2, b2 = sn(a, g, 0.0, L), sn(b, g, 0.0, L)
        if b2 - a2 < g - 1e-9:
            b2 = min(a2 + g, L)
            a2 = b2 - g
        return a2, b2
    w = s["win"]
    w["y0"], w["y1"] = span(w["y0"], w["y1"], gy, W)
    w["z0"], w["z1"] = span(w["z0"], w["z1"], gz, H)
    i = s["inlet"]
    i["y0"], i["y1"] = span(i["y0"], i["y1"], gy, W)
    if i["kind"] == "ceiling":
        i["x0"], i["x1"] = span(i["x0"], i["x1"], gx, D)
        area = (i["x1"] - i["x0"]) * (i["y1"] - i["y0"])
        vn = s["flow_m3s"] / area
        i["U"] = (-vn, 0.0, -vn)                                     # 45° 하향, 창 쪽
    else:
        i["z0"], i["z1"] = span(i["z0"], i["z1"], gz, H)
        area = (i["z1"] - i["z0"]) * (i["y1"] - i["y0"])
        vn = s["flow_m3s"] / area
        i["U"] = (-vn, 0.0, 0.0) if i["kind"] == "sidewall" else (vn, 0.0, 0.0)
    i["area"] = area
    s["sun_x"] = span(s["sun_x"][0], s["sun_x"][1], gx, D)
    return s


def build_case(r, quality="medium", end_iter=2500):
    """대표실 사양 r(room_spec) → (files, steps, meta). meta['spec'] 은 격자에 맞춘 실제 형상."""
    dx = QUALITY[quality]
    D, W, H = r["D"], r["W"], r["H"]
    nx, ny, nz = max(12, round(D / dx)), max(12, round(W / dx)), max(12, round(H / dx))
    r = _snap_spec(r, nx, ny, nz)
    e = 1e-3
    win, inl = r["win"], r["inlet"]
    F = {}
    F["system/blockMeshDict"] = foam.foam_file("dictionary", "blockMeshDict", {
        "scale": 1,
        "vertices": Raw(f"( (0 0 0) ({D} 0 0) ({D} {W} 0) (0 {W} 0) (0 0 {H}) ({D} 0 {H}) ({D} {W} {H}) (0 {W} {H}) )"),
        "blocks": Raw(f"( hex (0 1 2 3 4 5 6 7) ({nx} {ny} {nz}) simpleGrading (1 1 1) )"),
        "edges": Raw("()"),
        "boundary": Raw(f"""(
    floor   {{ type wall; faces ((0 3 2 1)); }}
    ceiling {{ type wall; faces ((4 5 6 7)); }}
    wallExt {{ type wall; faces ((0 4 7 3)); }}
    walls   {{ type wall; faces ((1 2 6 5) (0 1 5 4) (3 7 6 2)); }}
)"""),
        "mergePatchPairs": Raw("()")})
    # 면 집합(창·급기·배기·일사 바닥) + 셀 영역(재실 발열·조명 발열)
    acts = []

    def faceset(name, patch, box):
        acts.append({"name": name, "type": "faceSet", "action": "new", "source": "boxToFace", "box": Raw(box)})
        acts.append({"name": name, "type": "faceSet", "action": "subset", "source": "patchToFace", "patch": patch})
    # 자연환기: 창 상부 개구부(유입구)는 창 면에서 빼야 한다(같은 면이 두 경계에 들어가면 솔버가 멈춤 - 2026-11-19 확인)
    win_top = inl["z0"] if inl["kind"] == "window" else win["z1"]
    faceset("windowF", "wallExt", _box(-e, win["y0"], win["z0"], e, win["y1"], win_top))
    if inl["kind"] == "ceiling":
        faceset("inletF", "ceiling", _box(inl["x0"], inl["y0"], H - e, inl["x1"], inl["y1"], H + e))
    elif inl["kind"] == "sidewall":
        faceset("inletF", "walls", _box(D - e, inl["y0"], inl["z0"], D + e, inl["y1"], inl["z1"]))
    else:      # 자연환기: 창 상부 개구부가 유입구, 안쪽 벽 문(0.9×2.1 m)이 유출구
        faceset("inletF", "wallExt", _box(-e, inl["y0"], inl["z0"], e, inl["y1"], inl["z1"]))
    gx, gy, gz = D / nx, W / ny, H / nz
    meta_out = {}
    if r["supply"] == "natural":
        oy0, oy1 = round((W / 2 - 0.45) / gy) * gy, round((W / 2 + 0.45) / gy) * gy
        faceset("outletF", "walls", _box(D - e, oy0 - e, -e, D + e, oy1 + e, round(2.1 / gz) * gz + e))
        meta_out["a_out"] = (oy1 - oy0) * round(2.1 / gz) * gz
    else:
        xo = D - min(0.9, D / 4)
        ox0, ox1 = round((xo - 0.3) / gx) * gx, round((xo + 0.3) / gx) * gx
        oy0, oy1 = round((W / 2 - 0.3) / gy) * gy, round((W / 2 + 0.3) / gy) * gy
        faceset("outletF", "ceiling", _box(ox0 - e, oy0 - e, H - e, ox1 + e, oy1 + e, H + e))
    sx0, sx1 = r["sun_x"]
    faceset("sunF", "floor", _box(sx0, win["y0"], -e, sx1, win["y1"], e))
    acts.append({"name": "occZone", "type": "cellZoneSet", "action": "new", "source": "boxToCell",
                 "box": Raw(_box(min(1.0, D / 4), 0.3, 0.0, D - 0.3, W - 0.3, 1.2))})
    acts.append({"name": "lightZone", "type": "cellZoneSet", "action": "new", "source": "boxToCell",
                 "box": Raw(_box(0.0, 0.0, H - 0.25, D, W, H))})
    F["system/topoSetDict"] = foam.foam_file("dictionary", "topoSetDict", {"actions": acts})
    order = ["window", "inlet", "outlet", "sun"]
    F["system/createPatchDict"] = foam.foam_file("dictionary", "createPatchDict", {
        "pointSync": False,
        "patches": [{"name": nm, "patchInfo": {"type": "patch" if nm in ("inlet", "outlet") else "wall"},
                     "constructFrom": "set", "set": nm + "F"} for nm in order]})
    patches = ["floor", "ceiling", "wallExt", "walls", "window", "inlet", "outlet", "sun"]
    # ---------------- 물성·모델
    F["constant/g"] = foam.foam_file("uniformDimensionedVectorField", "g", {"dimensions": Raw("[0 1 -2 0 0 0 0]"), "value": (0, 0, -9.81)})
    F["constant/thermophysicalProperties"] = foam.foam_file("dictionary", "thermophysicalProperties", {
        "thermoType": {"type": "heRhoThermo", "mixture": "pureMixture", "transport": "const", "thermo": "hConst",
                       "equationOfState": "incompressiblePerfectGas", "specie": "specie", "energy": "sensibleEnthalpy"},
        "mixture": {"specie": {"molWeight": 28.96}, "equationOfState": {"pRef": 1e5},
                    "thermodynamics": {"Cp": CP, "Hf": 0}, "transport": {"mu": 1.8e-5, "Pr": 0.71}}})
    # 난류모델: realizable k-ε 유지. 문헌(Zhang, Zhai, Chen 2007)은 실내 기류에 RNG k-ε 를 권하지만, 이 설정(정상상태 부력 유동,
    # 반복 후반 평균장)에서 RNG 로 시험한 결과(2026-11-25) 난방 열수지 오차 −54%(realizable −9%), 냉방 감시점 변동 1.8 K 로 수렴성이 나빠
    # 보류. 원문 확보 후 IEA Annex 20 벤치마크로 재검토(reports/건물 에너지 설계 문헌 반영안.md P1-1).
    F["constant/turbulenceProperties"] = foam.foam_file("dictionary", "turbulenceProperties", {
        "simulationType": "RAS", "RAS": {"RASModel": "realizableKE", "turbulence": "on", "printCoeffs": "on"}})
    # 체적 발열(재실·기기 대류분, 조명 대류분)
    zl = r["W"] * (r["D"] - 0.3 - min(1.0, r["D"] / 4)) * 1.2
    fvo = {}
    if r["q_occ_conv"] > 0:
        fvo["occHeat"] = {"type": "scalarSemiImplicitSource", "selectionMode": "cellZone", "cellZone": "occZone",
                          "volumeMode": "absolute", "injectionRateSuSp": {"h": (round(r["q_occ_conv"], 3), 0)}}
    if r["q_light_conv"] > 0:
        fvo["lightHeat"] = {"type": "scalarSemiImplicitSource", "selectionMode": "cellZone", "cellZone": "lightZone",
                            "volumeMode": "absolute", "injectionRateSuSp": {"h": (round(r["q_light_conv"], 3), 0)}}
    F["constant/fvOptions"] = foam.foam_file("dictionary", "fvOptions", fvo)
    # ---------------- 초기·경계 조건
    T0 = r["t_set"] + 273.15
    a_sun = (sx1 - sx0) * (win["y1"] - win["y0"])
    a_floor = D * W - a_sun
    # 내부발열 복사분 + 일사의 절반(바닥·벽 상호반사로 퍼지는 몫, 근사)은 바닥 전체 균등, 나머지 일사 절반은 직달 범위
    q_floor = (r["q_floor_rad"] + 0.5 * r["q_solar"]) / (D * W)
    q_sun = 0.5 * r["q_solar"] / max(a_sun, 1e-6) + q_floor
    a_ceil = D * W - (inl.get("x1", 0) - inl.get("x0", 0)) * (inl["y1"] - inl["y0"]) * (inl["kind"] == "ceiling") - 0.36 * (r["supply"] != "natural")
    panel_floor = r["panel_w"] if r["supply"] == "floor_heating" else 0.0
    panel_ceil = r["panel_w"] if r["supply"] == "radiant" else 0.0

    def flux(q):
        return {"type": "externalWallHeatFluxTemperature", "mode": "flux", "q": Raw(f"uniform {q:.4f}"),
                "kappaMethod": "fluidThermo", "value": Raw(f"uniform {T0:.3f}")}
    Tb = {"floor": flux(q_floor + panel_floor / a_floor) if (q_floor or panel_floor) else {"type": "zeroGradient"},
          "ceiling": flux(panel_ceil / max(a_ceil, 1.0)) if panel_ceil else {"type": "zeroGradient"},
          "wallExt": {"type": "fixedValue", "value": Raw(f"uniform {r['t_wall'] + 273.15:.3f}")},
          "walls": {"type": "zeroGradient"},
          "window": {"type": "fixedValue", "value": Raw(f"uniform {r['t_win'] + 273.15:.3f}")},
          "inlet": {"type": "fixedValue", "value": Raw(f"uniform {r['t_sup'] + 273.15:.3f}")},
          "outlet": {"type": "inletOutlet", "inletValue": Raw(f"uniform {T0:.3f}"), "value": Raw(f"uniform {T0:.3f}")},
          "sun": flux(q_sun)}
    U_in = inl["U"]
    Ub = {p: {"type": "noSlip"} for p in patches}
    Ub["inlet"] = {"type": "fixedValue", "value": Raw(f"uniform ({U_in[0]:.5f} {U_in[1]:.5f} {U_in[2]:.5f})")}
    Ub["outlet"] = {"type": "pressureInletOutletVelocity", "value": Raw("uniform (0 0 0)")}
    # 주의(2026-11-20 시험): 창 자연환기(supply='natural')는 문을 압력 개구부로 두면 실내 성층과 바깥 기준압력 불일치로
    # 인위적 교환 흐름(최대 18 m/s, 공기연령 < 이론 하한)이 생겨 결과를 신뢰할 수 없음. 고정 유출·외삽 유출도 질량 보정 오류.
    # → 현재 버전은 자연환기 CFD 를 쓰지 않는다(cfd_verify.extra_measures 는 EnergyPlus 에너지 효과만 계산). 코드는 향후 개선용으로 남김.
    u_mag = max(math.sqrt(sum(c * c for c in U_in)), 0.1)
    k_in = 1.5 * (0.10 * u_mag) ** 2                       # 난류강도 10%
    eps_in = 0.09 ** 0.75 * k_in ** 1.5 / (0.07 * 0.1)       # 혼합길이 0.07 × 토출구 폭
    k0, eps0 = 1e-4, 1e-5

    def wallf(kind_, val):
        b = {p: {"type": kind_, "value": Raw(f"uniform {val}")} for p in patches}
        return b
    kb = wallf("kqRWallFunction", k0)
    kb["inlet"] = {"type": "fixedValue", "value": Raw(f"uniform {k_in:.6g}")}
    kb["outlet"] = {"type": "inletOutlet", "inletValue": Raw(f"uniform {k0}"), "value": Raw(f"uniform {k0}")}
    eb = wallf("epsilonWallFunction", eps0)
    eb["inlet"] = {"type": "fixedValue", "value": Raw(f"uniform {eps_in:.6g}")}
    eb["outlet"] = {"type": "inletOutlet", "inletValue": Raw(f"uniform {eps0}"), "value": Raw(f"uniform {eps0}")}
    nb = wallf("nutkWallFunction", 0)
    nb["inlet"] = nb["outlet"] = {"type": "calculated", "value": Raw("uniform 0")}
    ab = wallf("compressible::alphatJayatillekeWallFunction", 0)
    for p in patches:
        if p not in ("inlet", "outlet"):
            ab[p]["Prt"] = 0.85
    ab["inlet"] = ab["outlet"] = {"type": "calculated", "value": Raw("uniform 0")}
    pb = {p: {"type": "calculated", "value": Raw("uniform 1e5")} for p in patches}
    prb = {p: {"type": "fixedFluxPressure", "value": Raw("uniform 1e5")} for p in patches}
    prb["outlet"] = {"type": "prghPressure", "p": Raw("uniform 1e5"), "value": Raw("uniform 1e5")}

    def field(name, cls, dims, internal, bnd):
        return foam.foam_file(cls, name, {"dimensions": Raw(dims), "internalField": Raw(internal), "boundaryField": bnd}, location="0")
    F["0/T"] = field("T", "volScalarField", "[0 0 0 1 0 0 0]", f"uniform {T0:.3f}", Tb)
    F["0/U"] = field("U", "volVectorField", "[0 1 -1 0 0 0 0]", "uniform (0 0 0)", Ub)
    F["0/k"] = field("k", "volScalarField", "[0 2 -2 0 0 0 0]", f"uniform {k0}", kb)
    F["0/epsilon"] = field("epsilon", "volScalarField", "[0 2 -3 0 0 0 0]", f"uniform {eps0}", eb)
    F["0/nut"] = field("nut", "volScalarField", "[0 2 -1 0 0 0 0]", "uniform 0", nb)
    F["0/alphat"] = field("alphat", "volScalarField", "[1 -1 -1 0 0 0 0]", "uniform 0", ab)
    F["0/p"] = field("p", "volScalarField", "[1 -1 -2 0 0 0 0]", "uniform 1e5", pb)
    F["0/p_rgh"] = field("p_rgh", "volScalarField", "[1 -1 -2 0 0 0 0]", "uniform 1e5", prb)
    # ---------------- 수치 기법
    F["system/fvSchemes"] = foam.foam_file("dictionary", "fvSchemes", {
        "ddtSchemes": {"default": "steadyState"},
        "gradSchemes": {"default": "Gauss linear", "limited": Raw("cellLimited Gauss linear 1"), "grad(U)": Raw("$limited"),
                        "grad(k)": Raw("$limited"), "grad(epsilon)": Raw("$limited")},
        "divSchemes": {"default": "none", "div(phi,U)": Raw("bounded Gauss linearUpwind limited"),
                       "div(phi,h)": Raw("bounded Gauss upwind"), "div(phi,K)": Raw("bounded Gauss upwind"),
                       "div(phi,k)": Raw("bounded Gauss upwind"), "div(phi,epsilon)": Raw("bounded Gauss upwind"),
                       "div(phi,age)": Raw("bounded Gauss upwind"),
                       "div(((rho*nuEff)*dev2(T(grad(U)))))": Raw("Gauss linear")},
        "laplacianSchemes": {"default": "Gauss linear corrected"},
        "interpolationSchemes": {"default": "linear"},
        "snGradSchemes": {"default": "corrected"},
        "wallDist": {"method": "meshWave"}})
    F["system/fvSolution"] = foam.foam_file("dictionary", "fvSolution", {
        "solvers": {"p_rgh": {"solver": "GAMG", "tolerance": 1e-7, "relTol": 0.01, "smoother": "DICGaussSeidel"},
                    "\"(U|h|k|epsilon|age)\"": {"solver": "PBiCGStab", "preconditioner": "DILU", "tolerance": 1e-8, "relTol": 0.1}},
        "SIMPLE": {"momentumPredictor": "no", "nNonOrthogonalCorrectors": 0, "pRefCell": 0, "pRefValue": 1e5,
                   "residualControl": {"p_rgh": 1e-3, "U": 1e-4, "h": 1e-4, "\"(k|epsilon)\"": 1e-4}},
        "relaxationFactors": {"fields": {"rho": 1.0, "p_rgh": 0.7},
                              # 에너지식 완화계수(2026-11-19 서울 업무시설 시험, 2,500회):
                              #  난방(약한 성층, 작은 부하) h 0.3 → 열수지 오차 −51%, 0.7 → −8.8% ⇒ 0.7
                              #  냉방(일사 플룸) h 0.3 → 오차 2.0%·실 평균 26.5 °C, 0.7 → 진동 증가·27.2 °C ⇒ 0.3
                              "equations": {"U": 0.3, "h": 0.7 if r["kind"] == "heat" else 0.3,
                                            "\"(k|epsilon)\"": 0.7 if r["kind"] == "heat" else 0.5, "age": 1.0}}})
    # ---------------- 출력(단면·감시점·벽 열유속·급배기 열수지·공기연령)
    xc, yc = D / 2, W / 2
    probes = [(min(1.0, D / 3), yc, 1.1), (xc, yc, 1.1), (D - 0.6, yc, 1.1), (xc, yc, 0.1), (xc, yc, 1.7)]
    planes = {f"z{int(z * 100):03d}": z for z in (0.1, 0.6, 1.1, 1.7)}
    surfs = {nm: {"type": "cuttingPlane", "planeType": "pointAndNormal",
                  "pointAndNormalDict": {"point": (xc, yc, z), "normal": (0, 0, 1)}, "interpolate": False}
             for nm, z in planes.items()}
    surfs["yMid"] = {"type": "cuttingPlane", "planeType": "pointAndNormal",
                     "pointAndNormalDict": {"point": (xc, yc + 1e-3, H / 2), "normal": (0, 1, 0)}, "interpolate": False}
    funcs = {
        "probes": {"type": "probes", "libs": ["sampling"], "writeControl": "timeStep", "writeInterval": 1,
                   "fields": ["T", "U"], "probeLocations": probes},
        # 반복 후반(40% 이후) 평균장: 부력 유동의 약한 진동을 평균해 평가(통계적 정상상태)
        "avg": {"type": "fieldAverage", "libs": ["fieldFunctionObjects"], "timeStart": int(end_iter * 0.4), "writeControl": "writeTime",
                "fields": Raw("( T { mean on; prime2Mean off; base iteration; } U { mean on; prime2Mean off; base iteration; } "
                              "k { mean on; prime2Mean off; base iteration; } )")},
        "planes": {"type": "surfaces", "libs": ["sampling"], "writeControl": "writeTime", "surfaceFormat": "raw",
                   "fields": ["T", "U", "k", "age", "TMean", "UMean", "kMean"], "surfaces": surfs},
        "wallHeatFlux": {"type": "wallHeatFlux", "libs": ["fieldFunctionObjects"], "writeControl": "writeTime"},
        "inletFlow": {"type": "surfaceFieldValue", "libs": ["fieldFunctionObjects"], "writeControl": "writeTime",
                      "regionType": "patch", "name": "inlet", "operation": "sum", "fields": ["phi"], "writeFields": False},
        "outletFlow": {"type": "surfaceFieldValue", "libs": ["fieldFunctionObjects"], "writeControl": "writeTime",
                       "regionType": "patch", "name": "outlet", "operation": "sum", "fields": ["phi"], "writeFields": False},
        # 급·배기 엔탈피 유량 Σ(φ·h) [W] - 솔버가 실제로 계산한 값으로 열수지 확인
        "inletH": {"type": "surfaceFieldValue", "libs": ["fieldFunctionObjects"], "writeControl": "writeTime",
                   "regionType": "patch", "name": "inlet", "operation": "weightedSum", "weightField": "phi",
                   "fields": ["h"], "writeFields": False},
        "outletH": {"type": "surfaceFieldValue", "libs": ["fieldFunctionObjects"], "writeControl": "writeTime",
                    "regionType": "patch", "name": "outlet", "operation": "weightedSum", "weightField": "phi",
                    "fields": ["h"], "writeFields": False},
        "outletT": {"type": "surfaceFieldValue", "libs": ["fieldFunctionObjects"], "writeControl": "writeTime",
                    "regionType": "patch", "name": "outlet", "operation": "weightedAverage", "weightField": "phi",
                    "fields": ["T", "age"], "writeFields": False},
        "volT": {"type": "volFieldValue", "libs": ["fieldFunctionObjects"], "writeControl": "writeTime",
                 "regionType": "all", "operation": "volAverage", "fields": ["T", "age"], "writeFields": False},
        "age": {"type": "age", "libs": ["fieldFunctionObjects"], "executeControl": "writeTime", "writeControl": "writeTime",
                "phi": "phi", "rho": "rho", "tolerance": 1e-5, "nCorr": 1000, "diffusion": "on"},
    }
    # age 는 surfaces 보다 먼저 계산되도록 정의 순서 조정
    funcs = {k: funcs[k] for k in ("probes", "avg", "age", "planes", "wallHeatFlux", "inletFlow", "outletFlow", "inletH", "outletH",
                                   "outletT", "volT")}
    F["system/controlDict"] = foam.foam_file("dictionary", "controlDict", {
        "application": "buoyantSimpleFoam", "startFrom": "startTime", "startTime": 0, "stopAt": "endTime", "endTime": end_iter,
        "deltaT": 1, "writeControl": "timeStep", "writeInterval": end_iter, "purgeWrite": 1, "writeFormat": "ascii",
        "writePrecision": 7, "writeCompression": "off", "timeFormat": "general", "timePrecision": 6,
        "runTimeModifiable": "false", "functions": funcs})
    nproc = 8 if nx * ny * nz > 60000 else 4
    F["system/decomposeParDict"] = foam.foam_file("dictionary", "decomposeParDict", {"numberOfSubdomains": nproc, "method": "scotch"})
    steps = [("blockMesh", "blockMesh", False), ("topoSet", "topoSet", False), ("createPatch", "createPatch -overwrite", False),
             ("checkMesh", "checkMesh", False), ("decomposePar", "decomposePar -force", False),
             ("solver", "buoyantSimpleFoam", True)]
    meta = {"cells": nx * ny * nz, "dx": dx, "grid": (nx, ny, nz), "nproc": nproc, "end_iter": end_iter, "probes": probes,
            "planes": planes, "a_sun": a_sun, "q_sun_flux": q_sun, "q_floor_flux": q_floor, "spec": r}
    return F, steps, meta


# ------------------------------------------------------------------ 결과 읽기
def _read_raw(path):
    """OpenFOAM raw 표면 출력 → 배열(N×열). 주석(#) 줄 무시."""
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.startswith("#") or not ln.strip():
                continue
            rows.append([float(x) for x in ln.split()])
    return np.array(rows) if rows else np.zeros((0, 4))


def _find(run_dir, pattern):
    hits = sorted(glob.glob(os.path.join(run_dir, "postProcessing", "**", pattern), recursive=True))
    return hits[-1] if hits else None


def _fo_dat(run_dir, fo_name):
    """postProcessing/<기능 이름>/<시각>/*.dat 중 마지막 파일."""
    hits = sorted(glob.glob(os.path.join(run_dir, "postProcessing", fo_name, "**", "*.dat"), recursive=True))
    return hits[-1] if hits else None


def _last_dat(path):
    """functionObject .dat 마지막 줄 숫자 목록과 머리글."""
    if not path:
        return None, []
    head, last = [], None
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.startswith("#"):
                head = ln[1:].split()
            elif ln.strip():
                last = ln.split()
    return head, last


def read_plane(run_dir, name, field):
    p = _find(run_dir, f"{field}_{name}.raw")
    return _read_raw(p) if p else None


def probes_series(run_dir):
    out = {}
    for fld in ("T",):
        p = _find(run_dir, fld)
        if not p or os.path.isdir(p):
            continue
        vals = []
        with open(p, encoding="utf-8", errors="replace") as f:
            for ln in f:
                if ln.startswith("#") or not ln.strip():
                    continue
                vals.append([float(x) for x in ln.split()[1:]])
        if vals:
            a = np.array(vals)
            for j in range(a.shape[1]):
                out[f"{fld}{j}"] = list(a[:, j])
    return out


def solar_mrt(r, x, y, seated_h=1.2, beam=True):
    """SolarCal ΔMRT(점별): 직달 일사가 몸(바닥~1.2 m, 착석)에 닿는 비율 f_bes 는 창 위·아래 끝을 지난 광선이 거리 x 에서
    덮는 높이 구간의 겹침으로, 하늘 형태계수 f_svv 는 창 크기와 거리로 계산. 창 일사 투과율은 SHGC(차양 배수 포함)로 근사(보수적).
    재실자는 창을 향해 앉는다고 가정(SHARP = 태양 방위 − 창 방위). 측면 방향 광선 이동은 무시."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    sun, dni, tsol = r.get("sun"), r.get("dni") or 0.0, r.get("win_tsol") or 0.0
    if not sun or dni <= 0 or tsol <= 0 or r.get("kind") != "cool":
        return np.zeros(len(x))
    w = r["win"]
    tanp = math.tan(math.radians(max(sun["profile"], 0.5)))
    sharp = min(abs(sun["gamma"]), 180.0)
    ww, wh = w["y1"] - w["y0"], w["z1"] - w["z0"]
    out = np.zeros(len(x))
    for i, (xi, yi) in enumerate(zip(x, y)):
        lo, hi = w["z0"] - xi * tanp, w["z1"] - xi * tanp          # 거리 xi 에서 직달 광선이 지나는 높이 구간
        f_bes = max(0.0, min(hi, seated_h) - max(lo, 0.0)) / seated_h if (beam and w["y0"] <= yi <= w["y1"]) else 0.0
        fsvv = comfort.f_svv(ww, wh, max(xi, 0.3))
        out[i] = comfort.solar_gain(sun["alt"], sharp, dni, tsol, fsvv, f_bes, 0.7, True)[1]
    return out


def analyze(run_dir, r, meta):
    """단면 결과 → 쾌적 지표·열수지·공기연령. 반환 dict(JSON 저장 가능 값 + 그림용 배열)."""
    r = meta.get("spec", r)                 # 격자에 맞춘 실제 형상
    D, W = r["D"], r["W"]
    P = {}
    averaged = read_plane(run_dir, "z110", "TMean") is not None
    sfx = "Mean" if averaged else ""
    for nm in meta["planes"]:
        T = read_plane(run_dir, nm, "T" + sfx)
        U = read_plane(run_dir, nm, "U" + sfx)
        k = read_plane(run_dir, nm, "k" + sfx)
        A = read_plane(run_dir, nm, "age")
        if T is None or U is None or len(T) == 0:
            continue
        P[nm] = {"x": T[:, 0], "y": T[:, 1], "T": T[:, 3] - 273.15, "U": np.linalg.norm(U[:, 3:6], axis=1),
                 "Ux": U[:, 3], "Uz": U[:, 5], "k": k[:, 3] if k is not None and len(k) == len(T) else np.zeros(len(T)),
                 "age": A[:, 3] if A is not None and len(A) == len(T) else None}
    out = {"ok": "z110" in P and "z010" in P, "errors": [], "averaged_fields": averaged}
    if not out["ok"]:
        out["errors"].append("단면 결과(postProcessing/planes)를 찾지 못했습니다")
        return out
    p11, p01 = P["z110"], P["z010"]
    # 재실 영역(ASHRAE 55): 외벽(창 벽) 1.0 m, 내벽 0.3 m 안쪽. 창가 좌석대: 창에서 0.5~1.0 m
    occ = (p11["x"] >= 1.0) & (p11["x"] <= D - 0.3) & (p11["y"] >= 0.3) & (p11["y"] <= W - 0.3)
    near = (p11["x"] >= 0.5) & (p11["x"] < 1.0) & (p11["y"] >= 0.3) & (p11["y"] <= W - 0.3)
    # 발목(0.1 m) 온도: 같은 (x,y) 의 가장 가까운 점
    from scipy.spatial import cKDTree
    tree = cKDTree(np.column_stack([p01["x"], p01["y"]]))
    _, j = tree.query(np.column_stack([p11["x"], p11["y"]]))
    t_ankle = p01["T"][j]
    # 평균복사온도
    win = r["win"]
    surfs = [({"axis": 0, "c": 0.0, "u": (win["y0"], win["y1"]), "v": (win["z0"], win["z1"])}, r["t_win"])]
    for (u0, u1, v0, v1) in ((0.0, win["y0"], 0.0, r["H"]), (win["y1"], W, 0.0, r["H"]),
                             (win["y0"], win["y1"], 0.0, win["z0"]), (win["y0"], win["y1"], win["z1"], r["H"])):
        if u1 - u0 > 1e-3 and v1 - v0 > 1e-3:
            surfs.append(({"axis": 0, "c": 0.0, "u": (u0, u1), "v": (v0, v1)}, r["t_wall"]))
    t_room = float(np.mean(p11["T"][occ])) if occ.any() else r["t_set"]
    if r.get("q_solar_transmitted", 0) > 0:
        sx0, sx1 = r["sun_x"]
        # 일사 받는 바닥 표면온도 ≈ 실온 + 흡수 일사 / 12 W/m²K(대류 3 + 복사 5.5 + 슬래브 전도 근사), 상승폭 최대 15 K
        q_abs = 0.5 * r["q_solar_transmitted"] / max(meta["a_sun"], 1e-6)
        surfs.append(({"axis": 2, "c": 0.0, "u": (sx0, sx1), "v": (win["y0"], win["y1"])}, t_room + min(q_abs / 12.0, 15.0)))
    if r["supply"] == "radiant" and r["panel_w"]:
        surfs.append(({"axis": 2, "c": r["H"], "u": (0.0, D), "v": (0.0, W)}, t_room + r["panel_w"] / (D * W) / 11.0))
    if r["supply"] == "floor_heating" and r["panel_w"]:
        surfs.append(({"axis": 2, "c": 0.0, "u": (0.0, D), "v": (0.0, W)}, t_room + r["panel_w"] / (D * W) / 11.0))
    pts = np.column_stack([p11["x"], p11["y"], np.full(len(p11["x"]), 1.1)])
    mrt = mrt_points(pts, surfs, t_room)
    # v4.2: 창을 통과한 일사가 재실자 몸에 닿는 효과(ASHRAE 55 SolarCal, Arens 외 2015) - 착석 재실자가 창을 향한다고 가정.
    # 판정 기본 = 재실자가 블라인드로 직달 일사를 막음(f_bes=0, 확산·바닥반사만) - 일반 사무실 운영. 블라인드 없는 경우는 별도 지표.
    d_mrt_open = solar_mrt(r, p11["x"], p11["y"])
    d_mrt_blind = solar_mrt(r, p11["x"], p11["y"], beam=False)
    d_mrt_sun = d_mrt_open if r.get("occupant_sun", "blinds") == "open" else d_mrt_blind
    mrt_open = mrt + d_mrt_open
    mrt = mrt + d_mrt_sun
    vel = np.sqrt(p11["U"] ** 2 + r.get("air_speed_fan", 0.0) ** 2)
    S = comfort.summarize(p11["T"][occ], vel[occ], p11["k"][occ], t_ankle[occ], p11["T"][occ], mrt[occ],
                          r["rh"], r["met"], r["clo"], cat="B", method=r.get("pmv_method", "iso"))
    # 범주 C(|PMV|≤0.7) 충족 면적도 함께(판정 범주를 화면에서 고를 수 있게)
    S["pmv_ok_area_pct_C"] = float(np.mean(np.abs(S["pmv_field"]) <= comfort.LIMITS["C"]["pmv"]) * 100.0)
    S["pmv_ok_area_pct_A"] = float(np.mean(np.abs(S["pmv_field"]) <= comfort.LIMITS["A"]["pmv"]) * 100.0)
    Sn = comfort.summarize(p11["T"][near], vel[near], p11["k"][near], t_ankle[near], p11["T"][near], mrt[near],
                           r["rh"], r["met"], r["clo"], cat="B") if near.any() else None
    if r.get("pmv_method") == "ashrae":
        pmv_all = comfort.pmv_ashrae(p11["T"], mrt, vel, r["rh"], r["met"], r["clo"])[0]
    else:
        pmv_all, _ = comfort.pmv_ppd(p11["T"], mrt, vel, r["rh"], r["met"], r["clo"])
    dr_all = comfort.draft_rate(p11["T"], vel, np.clip(comfort.turbulence_intensity(p11["k"], vel), 0, 100))
    out.update({k: v for k, v in S.items() if not k.endswith("_field")})
    out["near_window"] = {k: v for k, v in (Sn or {}).items() if not k.endswith("_field")}
    out["mrt_mean"] = float(np.mean(mrt[occ]))
    out["sun_dmrt_max"] = float(d_mrt_sun.max()) if len(d_mrt_sun) else 0.0
    out["sun_dmrt_occ_mean"] = float(np.mean(d_mrt_sun[occ])) if occ.any() else 0.0
    out["occupant_sun"] = r.get("occupant_sun", "blinds")
    # 블라인드 없이 직달 일사에 노출될 때(참고): 직달이 닿는 재실 면적과 그때의 평균 PMV
    hit = (d_mrt_open - d_mrt_blind) > 1.0
    out["sun_hit_area_pct"] = float(np.mean(hit[occ]) * 100) if occ.any() else 0.0
    out["sun_dmrt_open_max"] = float(d_mrt_open.max()) if len(d_mrt_open) else 0.0
    if occ.any() and hit[occ].any():
        po = (comfort.pmv_ashrae if r.get("pmv_method") == "ashrae" else comfort.pmv_ppd)(p11["T"][occ], mrt_open[occ], vel[occ], r["rh"], r["met"], r["clo"])[0]
        out["pmv_mean_no_blinds"] = float(np.mean(po))
        out["pmv_max_no_blinds"] = float(np.max(po))
    out["pmv_method"] = r.get("pmv_method", "iso")
    # 공기연령·환기 효율
    _, vt = _last_dat(_fo_dat(run_dir, "volT"))          # Time volAverage(T) volAverage(age)
    _, ot = _last_dat(_fo_dat(run_dir, "outletT"))       # Time weightedAverage(T) weightedAverage(age)
    age_mean = float(vt[2]) if vt and len(vt) > 2 else None
    age_exh = float(ot[2]) if ot and len(ot) > 2 else None
    nominal = r["D"] * r["W"] * r["H"] / r["flow_m3s"]
    out["age_mean_s"], out["age_exhaust_s"], out["nominal_s"] = age_mean, age_exh, nominal
    out["air_change_eff"] = comfort.ventilation_effectiveness(age_mean, age_exh if age_exh else nominal)   # 0.5 완전혼합, 1 피스톤
    if p11.get("age") is not None:
        out["age_occ_mean_s"] = float(np.mean(p11["age"][occ]))
        # 재실 영역 공기교환지수 = 명목 시간상수 / 재실 영역 평균 공기연령 (1 = 완전혼합, <1 단락·정체)
        out["vent_eff"] = (age_exh or nominal) / max(out["age_occ_mean_s"], 1e-6)
    else:
        out["vent_eff"] = None
    # 열수지: 급기 엔탈피 제거량 vs 발열 + 벽 열유속
    t_out_exh = float(ot[1]) - 273.15 if ot and len(ot) > 1 else None
    m = RHO * r["flow_m3s"]
    removed = m * CP * (t_out_exh - r["t_sup"]) if t_out_exh is not None else None
    wall_in = None
    whf = _fo_dat(run_dir, "wallHeatFlux")
    if whf:
        rows = [ln.split() for ln in open(whf, encoding="utf-8", errors="replace") if ln.strip() and not ln.startswith("#")]
        last_t = rows[-1][0]
        q = {rw[1]: float(rw[4]) for rw in rows if rw[0] == last_t and len(rw) >= 5}     # Time patch min max integral
        wall_in = sum(q.values())       # OpenFOAM wallHeatFlux 적분값: 벽 → 유체(실로 들어오는 열)가 양(+) (일사 바닥으로 확인)
        out["wall_heat_w"] = q
    gains = r["q_occ_conv"] + r["q_light_conv"]
    _, hin = _last_dat(_fo_dat(run_dir, "inletH"))
    _, hout = _last_dat(_fo_dat(run_dir, "outletH"))
    if hin and hout:
        removed = float(hout[1]) + float(hin[1])          # φ 부호: 유입 −, 유출 + → Σφh(유출) + Σφh(유입) = 순 제거 열량
    if removed is not None and wall_in is not None:
        tot_in = gains + wall_in
        through = abs(gains) + sum(abs(v) for v in out.get("wall_heat_w", {}).values()) + abs(removed)
        out["balance"] = {"gains_w": gains, "walls_w": wall_in, "removed_w": removed, "t_exhaust": t_out_exh,
                          "error_w": removed - tot_in,
                          "error_pct": (removed - tot_in) / max(through / 2.0, 1.0) * 100.0}     # 열 출입 총량 대비
    # 그림용 단면(1.1 m) 배열
    out["plane"] = {"x": p11["x"], "y": p11["y"], "T": p11["T"], "U": vel, "PMV": pmv_all, "DR": dr_all, "MRT": mrt}
    yp = None
    for nm in ("yMid",):
        T = read_plane(run_dir, nm, "T" + sfx)
        U = read_plane(run_dir, nm, "U" + sfx)
        if T is not None and U is not None and len(T):
            yp = {"x": T[:, 0], "z": T[:, 2], "T": T[:, 3] - 273.15, "U": np.linalg.norm(U[:, 3:6], axis=1), "Ux": U[:, 3], "Uz": U[:, 5]}
    out["section"] = yp
    out["t_ankle_mean"] = float(np.mean(t_ankle[occ]))
    return out


def judge(m, crit=None, spec=None):
    """쾌적 판정. crit 기본(data/cfd_measures.json): PMV Cat.B 충족 면적 90% 이상, DR 20% 미만(최대), 수직 온도차 3 K 미만,
    재실 영역 공기교환지수 0.8 이상(ASHRAE 62.1 Ez 하한 준용).
    spec(room_spec) 이 있으면 사유마다 원인·개선 방향(hints)을 붙인다."""
    from . import db
    K = db.load("cfd_measures.json")["criteria"]        # 기준값과 출처는 data/cfd_measures.json
    c = {"cat": "B", "pmv_area": float(K["pmv_area_pct"]["value"]), "dr": float(K["dr_max_pct"]["value"]),
         "dt_v": float(K["dt_v_max_k"]["value"]), "vent_eff": float(K["vent_eff_min"]["value"])}
    cat = (crit or {}).get("cat", "B")
    if cat != "B":            # ISO 7730 범주별 국부 불쾌 한계(표 A.1)로 DR·수직 온도차 한계도 바꾼다
        c.update(cat=cat, dr=comfort.LIMITS[cat]["dr"], dt_v=comfort.LIMITS[cat]["dt_v"])
    c.update({k: v for k, v in (crit or {}).items() if k != "cat"})
    s = spec or {}
    reasons, hints = [], []
    hot = m.get("pmv_mean", 0) > 0
    plim = comfort.LIMITS[c["cat"]]["pmv"]
    area = m.get({"A": "pmv_ok_area_pct_A", "B": "pmv_ok_area_pct", "C": "pmv_ok_area_pct_C"}[c["cat"]], m.get("pmv_ok_area_pct", 0))
    if area < c["pmv_area"]:
        reasons.append(f"PMV ±{plim} 충족 면적 {area:.0f}% < {c['pmv_area']:.0f}% ({'더움' if hot else '추움'}, 평균 PMV {m['pmv_mean']:+.2f})")
        if hot and m.get("mrt_mean", 0) - m.get("t_mean", 0) > 1.5:
            hints.append(f"평균복사온도 {m['mrt_mean']:.1f} °C 가 공기온도보다 {m['mrt_mean'] - m['t_mean']:.1f} K 높음 → 외부 차양·낮은 SHGC 창·창 단열 개선")
        elif not hot and m.get("t_mean", 99) - m.get("mrt_mean", 0) > 1.0:
            hints.append("차가운 창·외벽 복사 → 창 U값 개선 또는 창 하부 방열")
    if m.get("dr_max", 0) >= c["dr"]:
        reasons.append(f"드래프트 DR 최대 {m['dr_max']:.0f}% ≥ {c['dr']:.0f}%")
        hints.append("급기 토출 풍속·방향 조정(디퓨저 수·위치) 또는 급기온도차 축소")
    if m.get("dt_v_max", 0) >= c["dt_v"]:
        reasons.append(f"수직 온도차 {m['dt_v_max']:.1f} K ≥ {c['dt_v']:.0f} K")
        hints.append("성층 완화: 급기 위치·방향 조정")
    if m.get("vent_eff") is not None and m["vent_eff"] < c["vent_eff"]:
        reasons.append(f"재실 영역 공기교환지수 {m['vent_eff']:.2f} < {c['vent_eff']} (급기 단락·정체)")
        if s.get("kind") == "heat" and s.get("supply") == "ceiling_slot":
            hints.append("천장 온풍이 재실 영역에 내려오지 못하고 천장 배기로 빠짐(ASHRAE 62.1 의 천장 온풍 공급 효율 저하와 같은 현상) "
                         "→ 창 하부 방열기·바닥 급기·하부 배기 또는 급기온도 낮추고 풍량 늘리기")
        else:
            hints.append("급기·배기구 위치 분리(단락 방지)")
    nw = m.get("near_window") or {}
    if nw and nw.get("pmv_max", 0) > 1.0:
        reasons.append(f"창가 좌석 과열(PMV 최대 {nw['pmv_max']:+.1f})")
        sun = s.get("sun") or {}
        if sun and sun.get("alt", 90) < 25:
            hints.append(f"창가 과열 원인: 태양고도 {sun['alt']:.0f}°의 낮은 일사(외벽 방위 {s.get('azimuth', 0):.0f}°, {s.get('hour', 0):.1f}시) - "
                         "수평 차양으로는 막기 어려움 → 수직 루버·외부 블라인드·SHGC 0.3 이하 창")
        else:
            hints.append("창가 과열 → 외부 차양(차양 옵션)·SHGC 0.3 이하 창")
    if nw and nw.get("pmv_min", 0) < -1.0:
        reasons.append(f"창가 좌석 냉복사·하강기류(PMV 최소 {nw['pmv_min']:+.1f})")
        hints.append("창 U값 개선·창 하부 방열")
    if m.get("pmv_mean_no_blinds") is not None and m["pmv_mean_no_blinds"] > plim:
        hints.append(f"블라인드 없이 직달 일사에 노출되면 재실 영역 {m.get('sun_hit_area_pct', 0):.0f}%에서 평균 PMV {m['pmv_mean_no_blinds']:+.1f} "
                     f"(ΔMRT 최대 +{m.get('sun_dmrt_open_max', 0):.0f} K, SolarCal) → 블라인드·외부 루버 등 직달 차단 수단 필수")
    if hot and s.get("kind") == "cool" and s.get("t_set", 0) >= 26 and m.get("mrt_mean", 99) - m.get("t_mean", 0) < 1.5 and reasons:
        hints.append(f"냉방 설정온도 {s['t_set']:.0f} °C·여름 옷차림(0.5 clo)에서는 창 영향이 없어도 PMV 가 약 +0.4~0.5 → 천장팬(상승 기류)이나 설정온도 −1 K 검토")
    # 판정 여유(조건부 제안 순위용): 범주 PMV 한계 대비 평균 PMV 초과량 + 그 밖의 위반 수
    score = max(0.0, abs(m.get("pmv_mean", 0)) - plim) + 0.1 * len(reasons)
    return {"ok": not reasons, "reasons": reasons, "hints": list(dict.fromkeys(hints)), "criteria": c, "score": score}


def run(r, quality="medium", progress=None, end_iter=2500, tag="indoor"):
    """대표실 1 케이스 실행 + 분석. 반환 dict: spec, meta, log, metrics(analyze), judge."""
    files, steps, meta = build_case(r, quality, end_iter)
    run_dir, log = foam.run_case(files, steps, tag=tag, nproc=meta["nproc"], timeout=10800, progress=progress,
                                 solver_log="solver", end_iter=end_iter)
    res = {"spec": meta["spec"], "meta": {k: v for k, v in meta.items() if k != "spec"},
           "log": {k: v for k, v in log.items() if k != "residuals"}, "ok": False}
    if not run_dir:
        return res
    if log.get("residuals"):
        res["residuals"] = {k: v[:: max(1, len(v) // 300)] for k, v in log["residuals"].items()}
    pr = {k: [v - 273.15 for v in s] for k, s in probes_series(run_dir).items()}       # 감시점 온도(°C)
    res["probes"] = {k: s[:: max(1, len(s) // 300)] for k, s in pr.items()}
    if log.get("residuals"):
        strict = foam.convergence(log["residuals"])
        # 부력 유동은 정상상태 해석이 약하게 진동(압력 잔차가 1e-2 수준에서 오르내림) → 평균장으로 평가.
        # 주 판정 = 물리량: 감시점 구간 평균 변화 ≤ 0.5 K + 열수지(아래). 보조 = 잔차 발산 없음(U·h·k·ε ≤ 1e-2, p_rgh ≤ 5e-2, 직전 구간의 2배 이내)
        res["convergence"] = strict if strict["ok"] else foam.convergence_averaged(log["residuals"], pr, tol=1e-2, tol_p=5e-2,
                                                                                    frac=0.25, mean_tol=0.5, growth=2.0)
        sh = max((res["convergence"].get("probe_shift") or {"_": 0.0}).values())
        # 결과 불확실성: 감시점 온도의 구간 평균 변화(K) × PMV 의 공기온도 민감도(약 0.3 /K, 사무 착의·활동량 기준)
        res["uncertainty"] = {"probe_shift_k": float(sh), "pmv_pm": round(0.3 * float(sh), 2)}
    try:
        m = analyze(run_dir, r, meta)
    except Exception as e:      # noqa: BLE001 - 후처리 오류는 결과에 기록
        import traceback
        m = {"ok": False, "errors": [f"후처리 오류: {e!r}", traceback.format_exc()[-800:]]}
    res["metrics"] = m
    res["ok"] = bool(m.get("ok"))
    cv, bal = res.get("convergence"), (m.get("balance") if isinstance(m, dict) else None)
    if cv is not None and bal:
        lim = 5.0 if r["kind"] == "cool" else 10.0          # 난방은 부하가 작아(수십~수백 W) 상대오차 허용 범위를 넓힘
        cv["balance_error_pct"] = bal["error_pct"]
        if abs(bal["error_pct"]) > lim:
            cv["ok"] = False
            cv.setdefault("notes", []).append(f"열수지 오차 {bal['error_pct']:+.1f}% > ±{lim:.0f}%")
    if res["ok"]:
        res["judge"] = judge(m, spec=res["spec"])
    return res
