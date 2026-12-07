"""EnergyPlus 연동: 설계안 → epJSON 모델 자동 생성 → 실행 → 시간별 냉난방부하 해석.

모델링 방식(정밀 모드)
- 장방형 매스, 층별 단일 열존. 3층 이상은 최하층/중간층(ZoneMultiplier)/최상층 대표존으로 해석.
- 층간 바닥·천장은 단열(Adiabatic) 경계, 최하층 바닥은 지중(Ground, 월별 지중온도 EPW 기반) 경계.
- 냉난방은 ZoneHVAC:IdealLoadsAirSystem(외기량·열회수·DCV·이코노마이저 반영)으로 부하를 산출하고,
  열원 효율/COP·송풍기·펌프 에너지는 core.energy.plant()에서 시간별로 변환(간편모드와 동일 로직).
- 데이터센터 IT 발열·냉각은 해석적(analytic) 계산 - EnergyPlus 모델에는 포함하지 않음.
"""
import csv
import json
import math
import os
import shutil
import subprocess
import time
import uuid

import numpy as np

from . import db
from .energy import schedules, facade_azimuths

J2KWH = 1.0 / 3.6e6


def _v(x, y, z):
    return {"vertex_x_coordinate": round(x, 4), "vertex_y_coordinate": round(y, 4), "vertex_z_coordinate": round(z, 4)}


def _wall_vertices(p0, dvec, length, z0, z1):
    x0, y0 = p0
    dx, dy = dvec
    x1, y1 = x0 + dx * length, y0 + dy * length
    return [_v(x0, y0, z1), _v(x0, y0, z0), _v(x1, y1, z0), _v(x1, y1, z1)]


def _window_vertices(p0, dvec, length, z0, h, wwr):
    area = wwr * length * h
    if area <= 0.01:
        return None
    hw = min(h - 0.9, max(1.0, area / (0.95 * length)))
    w = area / hw
    if w > 0.98 * length:
        w = 0.98 * length
        hw = area / w
    sill = z0 + max(0.3, min(0.8, (h - hw) / 2))
    off = (length - w) / 2
    x0, y0 = p0[0] + dvec[0] * off, p0[1] + dvec[1] * off
    x1, y1 = x0 + dvec[0] * w, y0 + dvec[1] * w
    zz0, zz1 = sill, sill + hw
    pts = [(x0, y0, zz1), (x0, y0, zz0), (x1, y1, zz0), (x1, y1, zz1)]
    out = {}
    for i, (x, y, z) in enumerate(pts, 1):
        out[f"vertex_{i}_x_coordinate"] = round(x, 4)
        out[f"vertex_{i}_y_coordinate"] = round(y, 4)
        out[f"vertex_{i}_z_coordinate"] = round(z, 4)
    return out


def _ins_layer(u, r_other):
    r = 1.0 / max(u, 0.05) - r_other
    return max(r, 0.01)


def _doy(month, day):
    return int(np.cumsum([0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30])[month - 1] + day - 1)


def build_model(d, wx, run_dir, design_day=None, extra_vars=None):
    """epJSON 모델 생성. design_day가 주어지면 설계일(SizingPeriod:DesignDay) 피크부하 해석용 모델:
    {'kind': 'heat'|'cool', 'month','day','tmax','range','twb','wind','pressure'}
    extra_vars: 설계일 해석에 추가할 Output:Variable 이름 목록(CFD 경계조건용 표면온도·투과일사 등)."""
    g = d["geo"]
    L, W, h, n = g["L"], g["W"], g["h"], g["floors"]
    sch = schedules(d)
    on = sch["on"]
    heat_sp = np.where(on, d["heat_sp"], d["heat_sb"])
    cool_sp = np.where(on, d["cool_sp"], d["cool_sb"])
    if (d.get("sched") or d["use"]) == "residential":
        heat_sp[:] = d["heat_sp"]
        cool_sp[:] = d["cool_sp"]
    light_frac = sch["light"] * d["light_ctrl"] * (1 - d.get("light_save", 0))
    occ_s, equip_s, on_s = sch["occ"].copy(), sch["equip"].copy(), on.astype(float)
    if design_day:
        sl = slice(_doy(design_day["month"], design_day["day"]) * 24, _doy(design_day["month"], design_day["day"]) * 24 + 24)
        if design_day["kind"] == "heat":
            # 난방 설계일: 내부발열·일사 없음, 설정온도 상시 유지, 환기 상시(보수적 표준 관행)
            occ_s[sl], light_frac = 0.0, light_frac.copy()
            light_frac[sl], equip_s[sl], on_s[sl] = 0.0, 0.0, 1.0
            heat_sp, cool_sp = heat_sp.copy(), cool_sp.copy()
            heat_sp[sl], cool_sp[sl] = d["heat_sp"], 50.0
        else:
            # 냉방 설계일: 해당 월의 운영일 스케줄(가장 가까운 운영일의 형상)을 설계일에 적용
            days = np.arange(365)
            cand = [k for k in days if sch["opday"][k * 24] and abs(k - _doy(design_day["month"], design_day["day"])) <= 6]
            k = min(cand, key=lambda x: abs(x - _doy(design_day["month"], design_day["day"]))) if cand else _doy(design_day["month"], design_day["day"])
            src = slice(k * 24, k * 24 + 24)
            light_frac, heat_sp, cool_sp = light_frac.copy(), heat_sp.copy(), cool_sp.copy()
            for arr in (occ_s, light_frac, equip_s, on_s, cool_sp):
                arr[sl] = arr[src]
            heat_sp[sl] = -50.0
    # CFD 기반 선택 기능(v4): 자연환기 혼합운전(natvent) - 외기 조건 충족 운영 시간에 창 개방 + 그 시간 냉방 설정온도 상향,
    # 천장팬(fans) - 운영 중 외기 t_on 이상일 때 가동(전력 = 실내 발열)
    on_b = np.asarray(on).astype(bool)
    nv_s, fan_s = np.zeros(8760), np.zeros(8760)
    nv = d.get("natvent")
    if nv and not design_day:
        mnv = on_b & (wx.tdb >= nv["t_lo"]) & (wx.tdb <= nv["t_hi"])
        if nv.get("adaptive"):
            # v4.2: 자연환기 시간의 냉방 전환 온도 = ASHRAE 55 §5.4 적응형 80% 상한(0.31·Trm + 17.8 + 3.5, Trm 은 7일 지수가중
            # 이동평균 외기온 α=0.8). 적용 범위(Trm 10~33.5 °C) 밖인 날은 자연환기 안 함. 상한은 30 °C 로 제한.
            from .comfort import hourly_running_mean
            trm = hourly_running_mean(wx.tdb)
            ok = (trm >= 10.0) & (trm <= 33.5)
            mnv = mnv & ok
            sp_nv = np.clip(0.31 * trm + 17.8 + 3.5, cool_sp, 30.0)
            cool_sp = np.where(mnv, sp_nv, cool_sp)
        else:
            cool_sp = np.where(mnv, np.maximum(cool_sp, nv.get("cool_sp_nv", 27.0)), cool_sp)
        nv_s = mnv.astype(float)
    fans = d.get("fans")
    if fans:
        fan_s = (on_b & (wx.tdb >= fans.get("t_on", 20.0))).astype(float)
        if design_day and design_day["kind"] == "cool":
            fan_s = on_s.copy()
    cols = np.column_stack([occ_s, light_frac, equip_s, on_s, heat_sp, cool_sp, nv_s, fan_s])
    sched_csv = os.path.join(run_dir, "schedules.csv")
    with open(sched_csv, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["occ", "light", "equip", "on", "heat_sp", "cool_sp", "natvent", "fans"])
        wr.writerows(np.round(cols, 4).tolist())

    m = {}
    m["Version"] = {"Version 1": {"version_identifier": "26.2"}}
    m["SimulationControl"] = {"SimulationControl 1": {
        "do_zone_sizing_calculation": "No", "do_system_sizing_calculation": "No", "do_plant_sizing_calculation": "No",
        "run_simulation_for_sizing_periods": "Yes" if design_day else "No",
        "run_simulation_for_weather_file_run_periods": "No" if design_day else "Yes"}}
    if design_day:
        dd = design_day
        m["SizingPeriod:DesignDay"] = {("Heating" if dd["kind"] == "heat" else "Cooling") + " Design Day": {
            "month": dd["month"], "day_of_month": dd["day"],
            "day_type": "WinterDesignDay" if dd["kind"] == "heat" else "SummerDesignDay",
            "maximum_dry_bulb_temperature": dd["tmax"], "daily_dry_bulb_temperature_range": dd["range"],
            "dry_bulb_temperature_range_modifier_type": "DefaultMultipliers",
            "humidity_condition_type": "WetBulb", "wetbulb_or_dewpoint_at_maximum_dry_bulb": dd["twb"],
            "barometric_pressure": dd["pressure"], "wind_speed": dd["wind"], "wind_direction": 0,
            "rain_indicator": "No", "snow_indicator": "No", "daylight_saving_time_indicator": "No",
            "solar_model_indicator": "ASHRAEClearSky", "sky_clearness": 0.0 if dd["kind"] == "heat" else 1.0}}
    m["Building"] = {"GreenLCC Building": {"north_axis": g["orientation"], "terrain": "City",
                                           "solar_distribution": "FullExterior",
                                           "maximum_number_of_warmup_days": 25}}
    m["Timestep"] = {"Timestep 1": {"number_of_timesteps_per_hour": 4}}
    m["RunPeriod"] = {"Annual": {"begin_month": 1, "begin_day_of_month": 1, "end_month": 12, "end_day_of_month": 31,
                                 "day_of_week_for_start_day": "Monday",
                                 "use_weather_file_holidays_and_special_days": "No",
                                 "use_weather_file_daylight_saving_period": "No"}}
    m["GlobalGeometryRules"] = {"GlobalGeometryRules 1": {"starting_vertex_position": "UpperLeftCorner",
                                                          "vertex_entry_direction": "Counterclockwise",
                                                          "coordinate_system": "Relative"}}
    gt = wx.ground_temps()
    months = ["january", "february", "march", "april", "may", "june", "july", "august", "september",
              "october", "november", "december"]
    m["Site:GroundTemperature:BuildingSurface"] = {"Ground 1": {f"{mm}_ground_temperature": t for mm, t in zip(months, gt)}}
    m["ScheduleTypeLimits"] = {
        "Fraction": {"lower_limit_value": 0, "upper_limit_value": 1, "numeric_type": "Continuous"},
        "Temperature": {"numeric_type": "Continuous", "unit_type": "Temperature"},
        "Control": {"lower_limit_value": 0, "upper_limit_value": 4, "numeric_type": "Discrete", "unit_type": "Control"},
        "Any": {"numeric_type": "Continuous"}}
    sf = {}
    for i, (nm, lim) in enumerate([("OccSch", "Fraction"), ("LightSch", "Fraction"), ("EquipSch", "Fraction"),
                                   ("OnSch", "Fraction"), ("HeatSP", "Temperature"), ("CoolSP", "Temperature"),
                                   ("NVSch", "Fraction"), ("FanSch", "Fraction")], 1):
        sf[nm] = {"schedule_type_limits_name": lim, "file_name": "schedules.csv", "column_number": i,
                  "rows_to_skip_at_top": 1, "number_of_hours_of_data": 8760, "column_separator": "Comma",
                  "adjust_schedule_for_daylight_savings": "No"}
    m["Schedule:File"] = sf
    m["Schedule:Constant"] = {"ActivitySch": {"schedule_type_limits_name": "Any", "hourly_value": 120},
                              "ControlType4": {"schedule_type_limits_name": "Control", "hourly_value": 4},
                              "AlwaysOn": {"schedule_type_limits_name": "Fraction", "hourly_value": 1}}
    # 재료·구조체
    conc = {"roughness": "MediumRough", "thickness": 0.2, "conductivity": 1.95, "density": 2240, "specific_heat": 900}
    slab = dict(conc, thickness=0.15)
    r_conc = 0.2 / 1.95
    m["Material"] = {"Concrete200": conc, "Slab150": slab,
                     "Gypsum13": {"roughness": "Smooth", "thickness": 0.013, "conductivity": 0.16, "density": 800, "specific_heat": 1090}}
    shgc = d["shgc"] * (d.get("shgc_mult", 1.0) if d.get("shading") else 1.0) * d.get("solar_mult", 1.0)
    m["Material:NoMass"] = {
        "WallIns": {"roughness": "MediumRough", "thermal_resistance": _ins_layer(d["wall_u"], 0.13 + 0.04 + r_conc + 0.08)},
        "RoofIns": {"roughness": "MediumRough", "thermal_resistance": _ins_layer(d["roof_u"], 0.10 + 0.04 + r_conc)},
        "FloorIns": {"roughness": "MediumRough", "thermal_resistance": _ins_layer(d["floor_u"], 0.17 + 0.04 + 0.15 / 1.95)}}
    m["WindowMaterial:SimpleGlazingSystem"] = {"Glazing": {"u_factor": d["win_u"], "solar_heat_gain_coefficient": round(shgc, 3),
                                                           "visible_transmittance": 0.6}}
    m["Construction"] = {
        "ExtWall": {"outside_layer": "WallIns", "layer_2": "Concrete200", "layer_3": "Gypsum13"},
        "Roof": {"outside_layer": "RoofIns", "layer_2": "Concrete200"},
        "GroundFloor": {"outside_layer": "FloorIns", "layer_2": "Slab150"},
        "InterFloor": {"outside_layer": "Slab150"},
        "Window": {"outside_layer": "Glazing"}}
    # 층 구성(대표층 + ZoneMultiplier)
    if n == 1:
        floors = [("Z_F1", 0.0, 1, True, True)]
    elif n == 2:
        floors = [("Z_Bot", 0.0, 1, True, False), ("Z_Top", h, 1, False, True)]
    else:
        floors = [("Z_Bot", 0.0, 1, True, False), ("Z_Mid", h, n - 2, False, False),
                  ("Z_Top", (n - 1) * h, 1, False, True)]
    # 평면 존: 외주부(깊이 4.57m, ASHRAE/DOE 프로토타입 관례) 4개 + 내주부 1개. 평면 폭이 좁으면 단일존.
    # 임의 평면(직사각형·L·U·3D 모델 외곽): 변마다 외주부 존 1개 + 내주부 존. 직사각형은 종전과 동일한 4+1 존.
    from . import shapes
    fp_poly = g.get("poly") or [(0, 0), (L, 0), (L, W), (0, W)]
    polys, ext_edges, _zmode = shapes.zone_polys(fp_poly, single=(d.get("zoning", "perimeter_core") == "single"
                                                                  or min(L, W) < 2 * shapes.PERIM_DEPTH + 3.0))

    def area(poly):
        return 0.5 * abs(sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                             for i in range(len(poly))))

    m["Zone"], m["BuildingSurface:Detailed"], m["FenestrationSurface:Detailed"] = {}, {}, {}
    wwr = g.get("wwr", g["win"]["S"] / g["walls"]["S"] if g["walls"]["S"] else 0)
    zones = []
    for fn, z0, mult, ground, roof in floors:
        z1 = z0 + h
        for pk, poly in polys.items():
            zn = f"{fn}_{pk}"
            zones.append((zn, mult))
            m["Zone"][zn] = {"z_origin": 0.0, "multiplier": mult, "ceiling_height": h, "volume": area(poly) * h,
                             "floor_area": area(poly)}
            for i in range(len(poly)):
                p, q = poly[i], poly[(i + 1) % len(poly)]
                ln = ((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2) ** 0.5
                if ln < 1e-6:
                    continue
                dv = ((q[0] - p[0]) / ln, (q[1] - p[1]) / ln)
                ext = i in ext_edges[pk]
                sn = f"{zn}_Wall{i}"
                m["BuildingSurface:Detailed"][sn] = {
                    "surface_type": "Wall", "construction_name": "ExtWall" if ext else "InterFloor", "zone_name": zn,
                    "outside_boundary_condition": "Outdoors" if ext else "Adiabatic",
                    "sun_exposure": "SunExposed" if ext else "NoSun", "wind_exposure": "WindExposed" if ext else "NoWind",
                    "vertices": _wall_vertices(p, dv, ln, z0, z1)}
                if ext:
                    wv = _window_vertices(p, dv, ln, z0, h, wwr)
                    if wv:
                        m["FenestrationSurface:Detailed"][f"{zn}_Win{i}"] = dict(
                            {"surface_type": "Window", "construction_name": "Window", "building_surface_name": sn}, **wv)
            # 오목(비볼록) 평면의 바닥·천장은 볼록 조각으로 나눠 입력(EnergyPlus 일사·대류 계산 안정성)
            parts = shapes.triangulate(poly)
            for pi, part in enumerate(parts):
                sfx = "" if len(parts) == 1 else f"_{pi}"
                m["BuildingSurface:Detailed"][f"{zn}_Ceil{sfx}"] = {
                    "surface_type": "Roof" if roof else "Ceiling", "construction_name": "Roof" if roof else "InterFloor",
                    "zone_name": zn, "outside_boundary_condition": "Outdoors" if roof else "Adiabatic",
                    "sun_exposure": "SunExposed" if roof else "NoSun", "wind_exposure": "WindExposed" if roof else "NoWind",
                    "vertices": [_v(x, y, z1) for x, y in part]}
                m["BuildingSurface:Detailed"][f"{zn}_Floor{sfx}"] = {
                    "surface_type": "Floor", "construction_name": "GroundFloor" if ground else "InterFloor",
                    "zone_name": zn, "outside_boundary_condition": "Ground" if ground else "Adiabatic",
                    "sun_exposure": "NoSun", "wind_exposure": "NoWind", "vertices": [_v(x, y, z0) for x, y in reversed(part)]}
    # 내부발열
    zl = [z[0] for z in zones]
    m["People"] = {f"{z}_People": {"zone_or_zonelist_or_space_or_spacelist_name": z, "number_of_people_schedule_name": "OccSch",
                                   "number_of_people_calculation_method": "People/Area",
                                   "people_per_floor_area": 1.0 / d["occ_m2_pp"], "fraction_radiant": 0.3,
                                   "activity_level_schedule_name": "ActivitySch"} for z in zl}
    m["Lights"] = {f"{z}_Lights": {"zone_or_zonelist_or_space_or_spacelist_name": z, "schedule_name": "LightSch",
                                   "design_level_calculation_method": "Watts/Area", "watts_per_floor_area": d["lpd"],
                                   "fraction_radiant": 0.4, "fraction_visible": 0.2} for z in zl}
    m["ElectricEquipment"] = {f"{z}_Equip": {"zone_or_zonelist_or_space_or_spacelist_name": z, "schedule_name": "EquipSch",
                                             "design_level_calculation_method": "Watts/Area", "watts_per_floor_area": d["epd"],
                                             "fraction_radiant": 0.3} for z in zl}
    pgain = d.get("process_kw", 0) * d.get("process_gain_frac", 1.0)
    if pgain > 0:
        for z in zl:
            m["ElectricEquipment"][f"{z}_Process"] = {"zone_or_zonelist_or_space_or_spacelist_name": z, "schedule_name": "AlwaysOn",
                                                      "design_level_calculation_method": "Watts/Area",
                                                      "watts_per_floor_area": round(pgain * 1000.0 / g["gfa"], 4),
                                                      "fraction_radiant": 0.2, "end_use_subcategory": "Process"}
    m["ZoneInfiltration:DesignFlowRate"] = {f"{z}_Inf": {"zone_or_zonelist_or_space_or_spacelist_name": z, "schedule_name": "AlwaysOn",
                                                         "design_flow_rate_calculation_method": "AirChanges/Hour",
                                                         "air_changes_per_hour": round(d["n50"] * 0.05, 4)} for z in zl}
    iw = d.get("infil_wind")
    if iw:
        # CFD 풍압계수 반영 침기: ACH(t) = ACH0 × (0.5 + 0.5·(V/V평균)·√(ΔCp/ΔCp기준 1.0)) - 연평균은 ΔCp=1 이면 종전과 같음
        for o in m["ZoneInfiltration:DesignFlowRate"].values():
            o.update(constant_term_coefficient=0.5, temperature_term_coefficient=0.0,
                     velocity_term_coefficient=round(0.5 * math.sqrt(max(iw["dcp"], 0.0)) / max(iw["v_mean"], 0.5), 5),
                     velocity_squared_term_coefficient=0.0)
    if fans:
        for z in zl:
            m["ElectricEquipment"][f"{z}_CeilingFans"] = {"zone_or_zonelist_or_space_or_spacelist_name": z, "schedule_name": "FanSch",
                                                          "design_level_calculation_method": "Watts/Area",
                                                          "watts_per_floor_area": fans["w_m2"], "fraction_radiant": 0.0,
                                                          "end_use_subcategory": "CeilingFans"}
    if nv and not design_day:
        # 외주부 존 창 개방(풍력+연돌): 개구면적 = 창면적 × open_frac, 유효계수 Cw = Cd·√ΔCp/√2 (CFD ΔCp 없으면 Autocalculate)
        th0 = g.get("orientation") or 0.0
        vent = {}
        for fn, z0_, mult, ground, roof in floors:
            for pk, poly in polys.items():
                for i in sorted(ext_edges[pk]):
                    p, q = poly[i], poly[(i + 1) % len(poly)]
                    ln = math.hypot(q[0] - p[0], q[1] - p[1])
                    if ln < 1e-6 or wwr <= 0:
                        continue
                    nx_, ny_ = (q[1] - p[1]) / ln, -(q[0] - p[0]) / ln
                    az = (math.degrees(math.atan2(nx_, ny_)) + th0) % 360
                    a_win = wwr * ln * h
                    cw = "Autocalculate" if nv.get("dcp") is None else round(min(0.6, max(0.1, 0.6 * math.sqrt(max(nv["dcp"], 0.0)) / math.sqrt(2))), 3)
                    vent[f"{fn}_{pk}_NV{i}"] = {"zone_or_space_name": f"{fn}_{pk}", "opening_area": round(a_win * nv["open_frac"], 3),
                                                "opening_area_fraction_schedule_name": "NVSch", "opening_effectiveness": cw,
                                                "effective_angle": round(az, 1), "height_difference": round(0.5 * min(h - 0.9, 2.0), 2),
                                                "discharge_coefficient_for_opening": "Autocalculate",
                                                "minimum_indoor_temperature": round(d["heat_sp"] + 1.0, 1), "maximum_indoor_temperature": 100.0,
                                                "delta_temperature": nv.get("delta_t", 1.0),
                                                "minimum_outdoor_temperature": nv["t_lo"], "maximum_outdoor_temperature": nv["t_hi"],
                                                "maximum_wind_speed": 15.0}
        if vent:
            m["ZoneVentilation:WindandStackOpenArea"] = vent
    m["DesignSpecification:OutdoorAir"] = {"OA_Spec": {"outdoor_air_method": "Sum",
                                                       "outdoor_air_flow_per_person": d["oa_lps_person"] / 1000.0,
                                                       "outdoor_air_flow_per_zone_floor_area": d["oa_lps_m2"] / 1000.0,
                                                       "outdoor_air_schedule_name": "OnSch"}}
    m["ThermostatSetpoint:DualSetpoint"] = {"DualSP": {"heating_setpoint_temperature_schedule_name": "HeatSP",
                                                       "cooling_setpoint_temperature_schedule_name": "CoolSP"}}
    m["ZoneControl:Thermostat"], m["ZoneHVAC:IdealLoadsAirSystem"] = {}, {}
    m["ZoneHVAC:EquipmentList"], m["ZoneHVAC:EquipmentConnections"] = {}, {}
    for z in zl:
        m["ZoneControl:Thermostat"][f"{z}_Tstat"] = {"zone_or_zonelist_name": z, "control_type_schedule_name": "ControlType4",
                                                     "control_1_object_type": "ThermostatSetpoint:DualSetpoint",
                                                     "control_1_name": "DualSP"}
        il = {"zone_supply_air_node_name": f"{z}_Supply", "zone_exhaust_air_node_name": f"{z}_Exhaust",
              "maximum_heating_supply_air_temperature": 40.0,
              "minimum_cooling_supply_air_temperature": 13.0,
              "dehumidification_control_type": "ConstantSensibleHeatRatio", "cooling_sensible_heat_ratio": 0.75,
              "design_specification_outdoor_air_object_name": "OA_Spec",
              "demand_controlled_ventilation_type": "OccupancySchedule" if d.get("dcv") else "None",
              "outdoor_air_economizer_type": "DifferentialDryBulb" if d.get("economizer") else "NoEconomizer",
              "heat_recovery_type": d.get("hr_type", "None") if d["hr_eff"] > 0 else "None",
              "sensible_heat_recovery_effectiveness": d["hr_eff"] if d["hr_eff"] > 0 else 0.7,
              "latent_heat_recovery_effectiveness": d.get("hr_lat", 0) or 0.65}
        if d.get("economizer"):
            # 이코노마이저 사용 시 최대 냉방풍량 제한 필요(무제한 외기 방지): 설계 냉방부하 기준 ΔT 11K 풍량 × 1.25
            from .energy import thermal_quick
            pk = thermal_quick(d, wx)["peak_cool_kw"]
            il["cooling_limit"] = "LimitFlowRate"
            il["maximum_cooling_air_flow_rate"] = round(pk / (1.2 * 1.005 * 11.0) * 1.25 * m["Zone"][z]["floor_area"] / (g["footprint"] * n), 4)
        m["ZoneHVAC:IdealLoadsAirSystem"][f"{z}_Ideal"] = il
        m["ZoneHVAC:EquipmentList"][f"{z}_EqList"] = {"load_distribution_scheme": "SequentialLoad", "equipment": [
            {"zone_equipment_object_type": "ZoneHVAC:IdealLoadsAirSystem", "zone_equipment_name": f"{z}_Ideal",
             "zone_equipment_cooling_sequence": 1, "zone_equipment_heating_or_no_load_sequence": 1}]}
        m["ZoneHVAC:EquipmentConnections"][f"{z}_Conn"] = {"zone_name": z, "zone_conditioning_equipment_list_name": f"{z}_EqList",
                                                           "zone_air_inlet_node_or_nodelist_name": f"{z}_Supply",
                                                           "zone_air_exhaust_node_or_nodelist_name": f"{z}_Exhaust",
                                                           "zone_air_node_name": f"{z}_AirNode"}
    variables = ["Zone Ideal Loads Supply Air Total Heating Energy", "Zone Ideal Loads Supply Air Total Cooling Energy",
                 "Zone Lights Electricity Energy", "Zone Electric Equipment Electricity Energy",
                 "Site Outdoor Air Drybulb Temperature"]
    if design_day:
        variables = ["Zone Ideal Loads Supply Air Total Heating Rate", "Zone Ideal Loads Supply Air Total Cooling Rate",
                     "Zone Ideal Loads Supply Air Sensible Cooling Rate", "Site Outdoor Air Drybulb Temperature"] + list(extra_vars or [])
        m["Site:Location"] = {"Site": {"latitude": wx.lat, "longitude": wx.lon, "time_zone": wx.tz, "elevation": wx.elev}}
        m.pop("RunPeriod", None)
    m["Output:Variable"] = {f"OV{i}": {"key_value": "*", "variable_name": v,
                                       "reporting_frequency": "Timestep" if design_day else "Hourly"}
                            for i, v in enumerate(variables)}
    m["OutputControl:Files"] = {"OutputControl:Files 1": {"output_csv": "Yes", "output_mtr": "Yes", "output_eso": "Yes",
                                                          "output_sqlite": "No", "output_json": "No", "output_dxf": "No",
                                                          "output_bnd": "No", "output_shd": "No", "output_wrl": "No",
                                                          "output_screen": "No", "output_audit": "No"}}
    m["OutputControl:Table:Style"] = {"OutputControl:Table:Style 1": {"column_separator": "HTML", "unit_conversion": "JtoKWH"}}
    m["Output:Table:SummaryReports"] = {"Output:Table:SummaryReports 1": {"reports": [{"report_name": "AnnualBuildingUtilityPerformanceSummary"}]}}
    path = os.path.join(run_dir, "in.epJSON")
    with open(path, "w") as f:
        json.dump(m, f, indent=1)
    return path, dict(zones)


def run(d, wx, epw_path, tag="run", keep=True):
    """EnergyPlus 1회 실행. 반환: (thermal dict 또는 None, log dict)."""
    exe = db.eplus_exe()
    log = {"tag": tag, "ok": False, "errors": [], "warnings": 0, "severe": 0, "elapsed_s": 0.0, "run_dir": None}
    if not exe:
        log["errors"].append("EnergyPlus 실행 파일을 찾을 수 없습니다 (C:\\GreenLCC\\EnergyPlus).")
        return None, log
    run_dir = os.path.join(db.RUNS_DIR, time.strftime("%Y%m%d_%H%M%S") + "_" + tag + "_" + uuid.uuid4().hex[:6])
    os.makedirs(run_dir, exist_ok=True)
    log["run_dir"] = run_dir
    shutil.copy(epw_path, os.path.join(run_dir, "weather.epw"))
    model, mults = build_model(d, wx, run_dir)
    t0 = time.time()
    try:
        p = subprocess.run([exe, "-w", "weather.epw", "-d", run_dir, "in.epJSON"], cwd=run_dir,
                           capture_output=True, text=True, timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log["returncode"] = p.returncode
        log["stdout_tail"] = (p.stdout or "")[-1500:]
    except subprocess.TimeoutExpired:
        log["errors"].append("EnergyPlus 실행 시간 초과(15분)")
        return None, log
    log["elapsed_s"] = round(time.time() - t0, 1)
    err = os.path.join(run_dir, "eplusout.err")
    if os.path.exists(err):
        txt = open(err, encoding="latin-1").read()
        log["warnings"] = txt.count("** Warning **")
        log["severe"] = txt.count("** Severe  **") + txt.count("**  Fatal  **")
        log["errors"] += [l.strip() for l in txt.splitlines() if ("Severe" in l or "Fatal" in l)][:20]
        log["completed"] = "EnergyPlus Completed Successfully" in txt
    csvp = os.path.join(run_dir, "eplusout.csv")
    if not os.path.exists(csvp) or not log.get("completed"):
        log["errors"].append("EnergyPlus 해석 실패 - eplusout.err 확인 필요")
        return None, log
    th = parse_csv(csvp, mults)
    th["on"] = schedules(d)["on"]
    pgain = d.get("process_kw", 0) * d.get("process_gain_frac", 1.0)
    if pgain > 0:      # 공정부하는 별도 용도(process_e)로 집계하므로 기기 전력에서 제외
        th["equip_h"] = np.maximum(th["equip_h"] - pgain, 0.0)
    log["ok"] = True
    if not keep:
        shutil.rmtree(run_dir, ignore_errors=True)
    return th, log


def design_day_loads(d, wx, epw_path, cond, tag="sizing", keep=False):
    """선택한 ASHRAE 설계조건(또는 N년 극한기온)으로 난방·냉방 설계일을 EnergyPlus로 해석해 최대부하(kW)를 구한다.
    cond: climate.pick() 결과. 극한기온은 이 설계일 해석에만 쓰이며 연간 해석(EPW 8,760시간)에는 적용하지 않는다."""
    from .climate import std_pressure
    exe = db.eplus_exe()
    out = {"ok": False, "errors": [], "cond": cond}
    if not exe:
        out["errors"].append("EnergyPlus 실행 파일을 찾을 수 없습니다.")
        return out
    p = round(std_pressure(wx.elev))
    days = {"heat": {"kind": "heat", "month": cond["heat_month"], "day": 21, "tmax": cond["heat_db"], "range": 0.0,
                     "twb": cond["heat_db"], "wind": cond.get("heat_ws", 3.0), "pressure": p},
            "cool": {"kind": "cool", "month": cond["cool_month"], "day": 21, "tmax": cond["cool_db"],
                     "range": cond.get("cool_range", 9.0), "twb": min(cond["cool_wb"], cond["cool_db"]),
                     "wind": cond.get("cool_ws", 3.0), "pressure": p}}
    for kind, dd in days.items():
        run_dir = os.path.join(db.RUNS_DIR, time.strftime("%Y%m%d_%H%M%S") + f"_{tag}_{kind}_" + uuid.uuid4().hex[:6])
        os.makedirs(run_dir, exist_ok=True)
        shutil.copy(epw_path, os.path.join(run_dir, "weather.epw"))
        build_model(d, wx, run_dir, design_day=dd)
        try:
            subprocess.run([exe, "-w", "weather.epw", "-d", run_dir, "in.epJSON"], cwd=run_dir, capture_output=True, text=True,
                           timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            out["errors"].append(f"{kind} 설계일 해석 시간 초과")
            continue
        csvp, errp = os.path.join(run_dir, "eplusout.csv"), os.path.join(run_dir, "eplusout.err")
        txt = open(errp, encoding="latin-1").read() if os.path.exists(errp) else ""
        if not os.path.exists(csvp) or "EnergyPlus Completed Successfully" not in txt:
            out["errors"] += [l.strip() for l in txt.splitlines() if ("Severe" in l or "Fatal" in l)][:5] or [f"{kind} 설계일 해석 실패"]
            continue
        with open(csvp, newline="") as f:
            rd = csv.reader(f)
            header = next(rd)
            data = np.array([[float(x) if x.strip() else 0.0 for x in r[1:]] for r in rd])
        data = data[-96:]                      # 수렴된 마지막 설계일(15분 간격 96개)
        hu = [x.upper() for x in header[1:]]
        tot = lambda key: data[:, [j for j, x in enumerate(hu) if key in x]].sum(axis=1) / 1000.0
        if kind == "heat":
            q = tot("TOTAL HEATING RATE")
            out["peak_heat_kw"] = float(q.max())
        else:
            q, qs = tot("TOTAL COOLING RATE"), tot("SENSIBLE COOLING RATE")
            k = int(q.argmax())
            out["peak_cool_kw"], out["peak_cool_sens_kw"], out["peak_cool_hour"] = float(q.max()), float(qs[k]), k / 4.0
            out["cool_profile_kw"] = [float(q[i * 4:(i + 1) * 4].mean()) for i in range(24)]
        if not keep:
            shutil.rmtree(run_dir, ignore_errors=True)
    out["ok"] = "peak_heat_kw" in out and "peak_cool_kw" in out
    return out


ROOM_VARS = ["Zone Ideal Loads Zone Sensible Cooling Rate", "Zone Ideal Loads Zone Sensible Heating Rate",
             "Surface Window Transmitted Solar Radiation Rate", "Surface Inside Face Temperature", "Zone Mean Air Temperature",
             "Site Direct Solar Radiation Rate per Area"]          # 법선면 직달 일사(SolarCal 재실자 일사용)
# (EnergyPlus 9.6 이후 존 단위 'Zone Windows Total Transmitted…'는 'Enclosure…'로 바뀌어 창별 변수를 합산해 쓴다)


def room_conditions(d, wx, epw_path, cond, keep=False):
    """CFD 실내 대표실 경계조건: 냉방·난방 설계일을 EnergyPlus 로 해석해, 기준층 외주부 존 중
    면적당 현열부하가 가장 큰 존(가장 불리한 방위)의 최대부하 시각 값을 돌려준다.
    반환 {'ok', 'errors', 'cool': {...}, 'heat': {...}} - 각 항목:
      zone, edge(외벽 변 index), facade_len, zone_area, q_sens_w(존 현열부하, 1개 층 기준), solar_w(투과일사),
      t_win, t_wall(실내측 표면온도), t_air, t_out, hour, wwr"""
    from . import shapes
    from .climate import std_pressure
    exe = db.eplus_exe()
    out = {"ok": False, "errors": []}
    if not exe:
        out["errors"].append("EnergyPlus 실행 파일을 찾을 수 없습니다.")
        return out
    g = d["geo"]
    L, W, n = g["L"], g["W"], g["floors"]
    fp_poly = g.get("poly") or [(0, 0), (L, 0), (L, W), (0, W)]
    single = d.get("zoning", "perimeter_core") == "single" or min(L, W) < 2 * shapes.PERIM_DEPTH + 3.0
    polys, ext_edges, _ = shapes.zone_polys(fp_poly, single=single)
    fl = "Z_F1" if n == 1 else ("Z_Bot" if n == 2 else "Z_Mid")      # 기준층(중간층, 없으면 최하층)
    mult = max(n - 2, 1) if fl == "Z_Mid" else 1
    p = round(std_pressure(wx.elev))
    days = {"heat": {"kind": "heat", "month": cond["heat_month"], "day": 21, "tmax": cond["heat_db"], "range": 0.0,
                     "twb": cond["heat_db"], "wind": cond.get("heat_ws", 3.0), "pressure": p},
            "cool": {"kind": "cool", "month": cond["cool_month"], "day": 21, "tmax": cond["cool_db"],
                     "range": cond.get("cool_range", 9.0), "twb": min(cond["cool_wb"], cond["cool_db"]),
                     "wind": cond.get("cool_ws", 3.0), "pressure": p}}

    def area(poly):
        return 0.5 * abs(sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                             for i in range(len(poly))))

    for kind, dd in days.items():
        run_dir = os.path.join(db.RUNS_DIR, time.strftime("%Y%m%d_%H%M%S") + f"_cfdbc_{kind}_" + uuid.uuid4().hex[:6])
        os.makedirs(run_dir, exist_ok=True)
        shutil.copy(epw_path, os.path.join(run_dir, "weather.epw"))
        build_model(d, wx, run_dir, design_day=dd, extra_vars=ROOM_VARS)
        try:
            subprocess.run([exe, "-w", "weather.epw", "-d", run_dir, "in.epJSON"], cwd=run_dir, capture_output=True, text=True,
                           timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            out["errors"].append(f"{kind} 설계일 해석 시간 초과")
            continue
        csvp, errp = os.path.join(run_dir, "eplusout.csv"), os.path.join(run_dir, "eplusout.err")
        txt = open(errp, encoding="latin-1").read() if os.path.exists(errp) else ""
        if not os.path.exists(csvp) or "EnergyPlus Completed Successfully" not in txt:
            out["errors"] += [l.strip() for l in txt.splitlines() if ("Severe" in l or "Fatal" in l)][:5] or [f"{kind} 설계일 해석 실패"]
            continue
        with open(csvp, newline="") as f:
            rd = csv.reader(f)
            header = [h.upper() for h in next(rd)[1:]]
            data = np.array([[float(x) if x.strip() else 0.0 for x in r[1:]] for r in rd])[-96:]

        def col(key, var):
            js = [j for j, h in enumerate(header) if h.startswith(key.upper() + ":") and var.upper() in h]
            return data[:, js[0]] if js else None

        te = col("Environment", "Site Outdoor Air Drybulb Temperature")
        dni = col("Environment", "Site Direct Solar Radiation Rate per Area")
        var = "Zone Ideal Loads Zone Sensible Cooling Rate" if kind == "cool" else "Zone Ideal Loads Zone Sensible Heating Rate"
        best = None
        for pk, poly in polys.items():
            if not ext_edges[pk]:
                continue
            zn = f"{fl}_{pk}"
            q = col(f"{zn}_IDEAL", var)
            if q is None:
                continue
            q = q / mult                                   # IdealLoads 출력은 ZoneMultiplier 포함 → 1개 층 기준
            k = int(q.argmax())
            qa = q[k] / area(poly)
            if best is None or qa > best[0]:
                best = (qa, pk, zn, k, q[k], poly)
        if best is None:
            out["errors"].append(f"{kind}: 외주부 존 결과를 찾지 못했습니다")
            continue
        qa, pk, zn, k, qk, poly = best
        ei = sorted(ext_edges[pk])[0]
        pa, pb = poly[ei], poly[(ei + 1) % len(poly)]
        facade_len = float(((pb[0] - pa[0]) ** 2 + (pb[1] - pa[1]) ** 2) ** 0.5)
        win_t = [c[k] for c in [col(f"{zn}_WIN{i}", "Surface Inside Face Temperature") for i in range(len(poly))] if c is not None]
        wall_t = [c[k] for c in [col(f"{zn}_WALL{i}", "Surface Inside Face Temperature") for i in sorted(ext_edges[pk])] if c is not None]
        sols = [c for c in [col(f"{zn}_WIN{i}", "Surface Window Transmitted Solar Radiation Rate") for i in range(len(poly))] if c is not None]
        sol = np.sum(sols, axis=0) if sols else None
        tair = col(zn, "Zone Mean Air Temperature")
        az_local = next((e[3] for e in shapes.edges(fp_poly) if _same_edge(e, pa, pb)), 0.0)
        out[kind] = {"zone": zn, "edge": ei, "facade_len": facade_len, "zone_area": area(poly), "q_sens_w": float(qk),
                     "q_sens_w_m2": float(qa), "solar_w": float(sol[k]) if sol is not None else 0.0,
                     "t_win": float(np.mean(win_t)) if win_t else None, "t_wall": float(np.mean(wall_t)) if wall_t else None,
                     "t_air": float(tair[k]) if tair is not None else (d["cool_sp"] if kind == "cool" else d["heat_sp"]),
                     "t_out": float(te[k]) if te is not None else dd["tmax"], "hour": k / 4.0, "wwr": g.get("wwr"),
                     "dni": float(dni[k]) if dni is not None else None,
                     "win_tsol": float(d["shgc"] * (d.get("shgc_mult", 1.0) if d.get("shading") else 1.0)),
                     "azimuth": float((az_local + (g.get("orientation") or 0.0)) % 360)}   # 실제 방위(건물 회전 포함)
        if not keep:
            shutil.rmtree(run_dir, ignore_errors=True)
    out["ok"] = "cool" in out and "heat" in out
    return out


def _same_edge(e, pa, pb):
    p, q = e[0], e[1]
    return abs(p[0] - pa[0]) + abs(p[1] - pa[1]) < 1e-6 and abs(q[0] - pb[0]) + abs(q[1] - pb[1]) < 1e-6


def parse_csv(path, mults):
    with open(path, newline="") as f:
        rd = csv.reader(f)
        header = next(rd)
        data = np.array([[float(x) if x.strip() else 0.0 for x in r[1:]] for r in rd])
    if data.shape[0] != 8760:
        raise ValueError("EnergyPlus 시간별 결과 행 수가 8760이 아닙니다: %d" % data.shape[0])
    QH, QC, LI, EQ = np.zeros(8760), np.zeros(8760), np.zeros(8760), np.zeros(8760)
    zq = {zn: {"QH": np.zeros(8760), "QC": np.zeros(8760)} for zn in mults}
    names = sorted(mults, key=len, reverse=True)      # 긴 이름 우선 매칭
    te = None
    for j, hname in enumerate(header[1:]):
        hu = hname.upper()
        mult, zone = 1, None
        for zn in names:
            zu = zn.upper()
            if hu.startswith(zu + " ") or hu.startswith(zu + "_") or hu.startswith(zu + ":"):
                mult, zone = mults[zn], zn
                break
        col = data[:, j]
        # IdealLoads 출력은 ZoneMultiplier가 이미 반영됨(검증: 연간 요약표 District Heating/Cooling과 일치),
        # Lights/ElectricEquipment 존 출력은 1개 존 기준이므로 multiplier를 곱함.
        if "IDEAL LOADS SUPPLY AIR TOTAL HEATING ENERGY" in hu:
            QH += col * J2KWH
            if zone:
                zq[zone]["QH"] += col * J2KWH
        elif "IDEAL LOADS SUPPLY AIR TOTAL COOLING ENERGY" in hu:
            QC += col * J2KWH
            if zone:
                zq[zone]["QC"] += col * J2KWH
        elif "ZONE LIGHTS ELECTRICITY ENERGY" in hu:
            LI += col * J2KWH * mult
        elif "ZONE ELECTRIC EQUIPMENT ELECTRICITY ENERGY" in hu:
            EQ += col * J2KWH * mult
        elif "OUTDOOR AIR DRYBULB" in hu:
            te = col
    return {"QH_h": QH, "QC_h": QC, "light_h": LI, "equip_h": EQ, "te": te, "source": "EnergyPlus",
            "zones": [v for v in zq.values() if v["QH"].any() or v["QC"].any()]}


def run_many(jobs, epw_path, wx, max_workers=None, progress=None):
    """여러 설계안을 병렬 실행. jobs: [(key, design)]."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    max_workers = max_workers or max(1, min(len(jobs), (os.cpu_count() or 4) - 2, 8))
    results = {}
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(run, d, wx, epw_path, str(k)[:24]): k for k, d in jobs}
        done = 0
        for f in as_completed(futs):
            k = futs[f]
            try:
                results[k] = f.result()
            except Exception as e:
                results[k] = (None, {"tag": str(k), "ok": False, "errors": [repr(e)]})
            done += 1
            if progress:
                progress(done, len(jobs))
    return results
