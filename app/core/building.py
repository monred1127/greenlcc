"""건물 입력값 보완(기본값 + 출처 기록), 형상 계산, 기준설계안 생성, 설계개선 적용."""
import copy
import math

from . import db, shapes

USE_LABELS = {"house": "단독주택 (Detached house)", "residential": "공동주택 (Apartment)",
              "office": "업무시설 (Office)", "retail": "판매·상업시설 (Retail)",
              "education": "교육시설 (School)", "hotel": "숙박시설 (Hotel)", "hospital": "의료시설 (Hospital)",
              "warehouse": "물류시설 (Warehouse)", "datacenter": "데이터센터 (Data Center)"}
RESI_USES = ("house", "residential")                     # 주거용 기준설계·요금 적용
ALWAYS_ON_USES = ("house", "residential", "hotel", "hospital", "datacenter")   # 24시간 운영(급탕·설정온도 상시)
FLOOR_HEIGHT = {"house": 3.0, "residential": 2.9, "warehouse": 8.0, "hospital": 4.2, "hotel": 3.3}


def zone_lookup(table, cz):
    """기후대/지역 키 조회: 정확히 일치 → 숫자만 일치(미국 '5B'→'5') → 첫 항목."""
    if cz in table:
        return table[cz]
    if cz and str(cz)[0] in table:
        return table[str(cz)[0]]
    return list(table.values())[0]
HEAT_TYPES = {"gas_boiler": "가스보일러 (Gas boiler)", "ashp": "공기열원 히트펌프/EHP (ASHP)",
              "gshp": "지열 히트펌프 (GSHP)", "district": "지역난방 (District heating)",
              "electric": "전기히터 (Electric resistance)"}
COOL_TYPES = {"chiller": "전기식 냉동기/EHP·에어컨 (Electric chiller/AC)", "district_cooling": "지역냉방 (District cooling)",
              "none": "냉방 없음 (No cooling)"}
DHW_TYPES = {"gas": "가스 급탕 (Gas)", "electric": "전기 급탕 (Electric)", "hp": "히트펌프 급탕 (Heat pump)",
             "district": "지역난방 급탕 (District)"}


def default_inputs(city_id="KR_Seoul", use="office"):
    """간편 모드 최소 입력 예시."""
    return {
        "project": {"name": "예제 업무시설", "city_id": city_id, "use": use, "project_type": "new",
                    "public": False, "mode": "quick", "epw_override": None, "households": None,
                    "design_heat": "99.6%", "design_cool": "0.4%"},
        "geometry": {"gfa": 10000.0, "floors": 8, "floor_height": None, "footprint": None, "aspect_ratio": None,
                     "orientation": 0.0, "wwr": None, "cond_ratio": None, "site_area": None,
                     "shape": "rect", "shape_params": {}, "footprint_xy": None, "model_source": None},
        "spaces": [],
        "operation": {"op_start": None, "op_end": None, "op_days": None, "heat_setback": None, "cool_setback": None,
                      "heat_sp": None, "cool_sp": None},
        "envelope": {"wall_u": None, "roof_u": None, "floor_u": None, "win_u": None, "shgc": None, "n50": None,
                     "materials": ""},
        "systems": {"heat_type": None, "heat_eff": None, "cool_type": "chiller", "cool_cop": None, "cool_iplv": None,
                    "sfp": None, "hr_eff": None, "economizer": None, "dhw_type": None, "dhw_eff": None,
                    "lpd": None, "epd": None, "pv_kwp": 0.0, "heat_cap_kw": None, "cool_cap_kw": None,
                    "hvac_system": None, "occupants": None, "process_kw": 0.0, "process_gain_frac": None,
                    "light_ctrl": None, "misc_kwh_m2": None, "oa_mult": None, "shading": False, "bems": False,
                    "ess_kwh": 0.0, "ess_kw": None, "dcv": False, "hr_lat": None, "water_level": 0, "cool_use_frac": None,
                    "vent_system": "", "expected_elec_kwh": None, "expected_fuel_kwh": None},
        "measured": {"monthly_elec_kwh": None, "monthly_fuel_kwh": None, "annual_elec_kwh": None, "annual_fuel_kwh": None,
                     "annual_dh_kwh": None, "year": None},
        "datacenter": {"it_kw": None, "whitespace_m2": None, "it_utilization": None, "ups_eff": None,
                       "pue_target": None, "supply_temp": 18.0, "dc_cooling": None},
        "cost": {"construction_cost": None, "unit_overrides": {}},
        "prices": {"elec_tariff": None, "custom_elec_kwh": None, "custom_demand_kw": None,
                   "custom_gas_kwh": None, "include_vat": True},
        "econ": {"discount_rate": None, "inflation": None, "escalation": "esc2", "custom_escalation": 0.03,
                 "years": 30, "indirect": False, "rent_m2_year": None, "rent_premium_pct": 3.0,
                 "value_premium_pct": 0.0},
        "site": {"quality": "avg"},
        "cert": {"schemes": ["LEED_v5", "LEED_v41", "GSEED_2016", "BREEAM_NL_611"], "objective": "lcc",
                 "lcc_years": 20},
    }


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def complete_inputs(inp):
    """누락 입력을 합리적 기본값으로 보완하고 (항목, 값, 출처, 상태) 가정 목록을 반환."""
    inp = _merge(default_inputs(), inp)
    A = []

    def setd(sec, key, val, src, status="추정", label=None):
        if inp[sec].get(key) in (None, ""):
            inp[sec][key] = val
            A.append({"항목": label or f"{sec}.{key}", "값": val, "출처/근거": src, "상태": status})

    city = db.city(inp["project"]["city_id"])
    country = city["country"]
    inp["project"]["country"] = country
    inp["project"]["climate_zone"] = city["climate_zone"]
    use = inp["project"]["use"]
    defs = db.load("defaults.json")
    prof = defs["use_profiles"][use]
    cz = city["climate_zone"]
    if use in RESI_USES:
        # 주거 기준설계: 용도(단독/공동)별 값을 일반 기준설계와 같은 구조로 펼침
        rb = defs["baselines_resi"][country]
        ez = rb["envelope_by_zone"].get(use, rb["envelope_by_zone"]) if use in rb["envelope_by_zone"] else rb["envelope_by_zone"]
        base = dict(rb, envelope_by_zone=ez, wwr=rb["wwr"][use], sfp=rb["sfp"][use], hr_eff=rb["hr_eff"][use])
        zone_env = dict(zone_lookup(ez, cz))
        if use == "house" and rb.get("house_floor_u"):
            zone_env["floor_u"] = zone_lookup(rb["house_floor_u"], cz)
        if rb.get("n50_by_zone") and str(cz)[:1] in rb["n50_by_zone"]:
            base["n50"] = rb["n50_by_zone"][str(cz)[:1]]
    else:
        base = defs["baselines"][country]
        zone_env = zone_lookup(base["envelope_by_zone"], cz)
        if prof.get("lpd_factor") and use not in ("office", "retail", "datacenter"):
            base = dict(base, lpd_w_m2=round(base["lpd_w_m2"] * prof["lpd_factor"], 1))
    bsrc = base["source"]

    g = inp["geometry"]
    if not g.get("gfa"):
        raise ValueError("연면적(gfa)은 필수 입력입니다.")
    if not g.get("floors"):
        g["floors"] = max(1, round(g["gfa"] / (g["footprint"] or 1200)))
        A.append({"항목": "층수", "값": g["floors"], "출처/근거": "건축면적 대비 추정", "상태": "추정"})
    setd("geometry", "floor_height", FLOOR_HEIGHT.get(use, 4.0), "용도별 일반 층고(업무 4.0 / 주택 3.0 / 공동주택 2.9 / 물류 8.0 m)", label="층고(m)")
    setd("geometry", "aspect_ratio", 1.5, "장방형 평면 가정(장변/단변)", label="평면 장단변비")
    setd("geometry", "orientation", 0.0, "장변 남향 가정", label="건물 방향(°)")
    setd("geometry", "wwr", base["wwr"], "일반 설계 관행", label="창면적비 WWR")
    setd("geometry", "cond_ratio", 1.0 if use == "house" else 0.9, "냉난방면적/연면적 비율 가정", label="냉난방면적 비율")
    if not g.get("shape"):
        g["shape"] = "rect"
    if not g.get("footprint"):
        g["footprint"] = g["gfa"] / g["floors"]
    if not inp["project"].get("households"):
        if use == "house":
            inp["project"]["households"] = 1
        elif use == "residential":
            inp["project"]["households"] = max(1, round(g["gfa"] * 0.75 / 84.0))
            A.append({"항목": "세대수", "값": inp["project"]["households"], "출처/근거": "연면적×전용률 75% ÷ 전용 84 m² 가정(주택용 요금 누진 계산용)", "상태": "추정"})
    if not g.get("site_area"):
        g["site_area"] = g["footprint"] * 2.0
        A.append({"항목": "대지면적(m²)", "값": round(g["site_area"]), "출처/근거": "건축면적×2 가정(건폐율 50%)", "상태": "추정"})

    o = inp["operation"]
    for k, lab in (("op_start", "운영 시작시각"), ("op_end", "운영 종료시각"), ("op_days", "연간 운영일수")):
        setd("operation", k, prof[k], prof["source"], prof["status"], lab)

    e = inp["envelope"]
    setd("envelope", "wall_u", zone_env["wall_u"], bsrc, base["status"], "외벽 열관류율 U (W/m²K)")
    setd("envelope", "roof_u", zone_env["roof_u"], bsrc, base["status"], "지붕 열관류율 U (W/m²K)")
    setd("envelope", "floor_u", zone_env["floor_u"], bsrc, base["status"], "바닥 열관류율 U (W/m²K)")
    setd("envelope", "win_u", zone_env["win_u"], bsrc, base["status"], "창호 열관류율 U (W/m²K)")
    setd("envelope", "shgc", zone_env.get("win_shgc", base["win_shgc"]), bsrc, base["status"], "창호 SHGC")
    setd("envelope", "n50", base["n50"], "기밀성능 일반 수준(측정값 없음)", "추정", "기밀성능 n50 (1/h)")

    s = inp["systems"]
    if use == "datacenter" and s.get("heat_type") in (None, ""):
        s["heat_type"] = "electric"
        A.append({"항목": "난방방식", "값": "electric", "출처/근거": "데이터센터 사무공간 소량 난방", "상태": "추정"})
    if use == "datacenter" and s.get("dhw_type") in (None, ""):
        s["dhw_type"], s["dhw_eff"] = "electric", 0.95
        A.append({"항목": "급탕방식", "값": "electric", "출처/근거": "데이터센터 급탕 수요 미미 - 전기온수기 가정", "상태": "추정"})
    setd("systems", "heat_type", base["heating"]["type"], bsrc, base["status"], "난방방식")
    ht = s["heat_type"]
    default_eff = {"gas_boiler": base["heating"].get("eff", 0.87), "ashp": base["heating"].get("cop", 3.0),
                   "gshp": 4.0, "district": 0.98, "electric": 1.0}[ht]
    setd("systems", "heat_eff", default_eff, bsrc, base["status"], "난방 효율/COP")
    setd("systems", "cool_type", "chiller", "기본", "추정", "냉방방식")
    setd("systems", "cool_cop", base["cooling"]["cop"], bsrc, base["status"], "냉방 COP (계절 평균 기준)")
    setd("systems", "sfp", base["sfp"], "송풍기 비동력 SFP kW/(m³/s) 일반값", "추정", "송풍기 SFP")
    setd("systems", "hr_eff", base["hr_eff"], bsrc, base["status"], "열회수 효율")
    setd("systems", "economizer", base["economizer"], bsrc, base["status"], "외기냉방(이코노마이저)")
    setd("systems", "dhw_type", base["dhw"]["type"], bsrc, base["status"], "급탕방식")
    setd("systems", "dhw_eff", base["dhw"]["eff"] if s["dhw_type"] != "hp" else 3.0, bsrc, base["status"], "급탕 효율/COP")
    setd("systems", "lpd", base["lpd_w_m2"], bsrc, base["status"], "조명밀도 LPD (W/m²)")
    epd_c = prof.get("epd_by_country", {}).get(country)
    if epd_c and s.get("epd") in (None, ""):
        if epd_c.get("annual_kwh_m2"):
            from .energy import schedules
            tmp = {"use": use, "sched": prof.get("schedule"), "op_days": int(o["op_days"]), "op_start": int(o["op_start"]), "op_end": int(o["op_end"])}
            eqh = float(schedules(tmp)["equip"].sum())
            val = round(epd_c["annual_kwh_m2"] * 1000 / eqh, 1)
        else:
            val = epd_c["value"]
        setd("systems", "epd", val, epd_c["source"], epd_c["status"], "기기발열 EPD (W/m²)")
    setd("systems", "epd", prof["epd_w_m2"], prof["source"], prof["status"], "기기발열 EPD (W/m²)")
    setd("systems", "hvac_system", base.get("hvac_system", "fcu"), base.get("hvac_source", bsrc), "추정", "공조방식")
    setd("systems", "light_ctrl", 1.0, "주광·재실 연동제어 없음(기준)", "가정", "조명 제어계수(1=제어없음)")
    if s.get("oa_mult") in (None, ""):
        s["oa_mult"] = 1.0
    if use in RESI_USES:
        setd("systems", "cool_use_frac", base.get("cool_use_frac", 1.0), base.get("cool_use_source", "추정"), "실측통계 기반 추정", "주거 냉방 가동률(0~1)")
    elif s.get("cool_use_frac") in (None, ""):
        s["cool_use_frac"] = 1.0
    setd("operation", "heat_sp", prof["heat_sp"], prof["source"], prof["status"], "난방 설정온도(°C)")
    setd("operation", "cool_sp", prof["cool_sp"], prof["source"], prof["status"], "냉방 설정온도(°C)")
    misc = prof.get("misc_kwh_m2")
    if misc is not None:
        setd("systems", "misc_kwh_m2", misc["value"], misc["source"], misc["status"], "기타 설비(승강기·급수펌프 등, kWh/m²·년)")
    else:
        setd("systems", "misc_kwh_m2", 0.0, "해당 없음", "가정", "기타 설비(kWh/m²·년)")
    if s["hvac_system"] == "doas_radiant":
        setd("operation", "heat_setback", o["heat_sp"] - 2.0, "복사(TABS) 냉난방은 응답이 느려 야간 설정온도를 2K 이내로만 완화하는 운전 관행", "가정", "야간 난방 설정온도(°C)")
        setd("operation", "cool_setback", o["cool_sp"] + 2.0, "복사(TABS) 운전 관행", "가정", "야간 냉방 설정온도(°C)")
    else:
        # 설정온도를 바꾼 경우 야간 완화폭(기본 설정온도와 야간값의 차)을 유지
        setd("operation", "heat_setback", min(o["heat_sp"], prof["heat_sb"] + (o["heat_sp"] - prof["heat_sp"])), prof["source"], prof["status"], "야간 난방 설정온도(°C)")
        setd("operation", "cool_setback", max(o["cool_sp"], prof["cool_sb"] + (o["cool_sp"] - prof["cool_sp"])), prof["source"], prof["status"], "야간 냉방 설정온도(°C)")
    if not s.get("occupants"):
        A.append({"항목": "재실밀도 (m²/인)", "값": prof["occ_m2_per_person"], "출처/근거": prof["source"], "상태": prof["status"]})
    if s.get("process_kw") in (None, ""):
        s["process_kw"] = 0.0
    if s.get("cool_iplv"):
        # IPLV가 주어지면 계절 COP는 IPLV와 정격 COP의 평균으로 근사
        s["cool_cop_seasonal"] = 0.5 * (s["cool_cop"] + s["cool_iplv"])
        A.append({"항목": "냉방 계절 COP", "값": round(s["cool_cop_seasonal"], 2),
                  "출처/근거": "(정격 COP + IPLV)/2 근사", "상태": "추정"})
    else:
        s["cool_cop_seasonal"] = s["cool_cop"]

    if use == "datacenter":
        d = inp["datacenter"]
        ws = d.get("whitespace_m2") or g["gfa"] * prof["whitespace_fraction"]
        if not d.get("whitespace_m2"):
            d["whitespace_m2"] = ws
            A.append({"항목": "서버실 면적(m²)", "값": round(ws), "출처/근거": "연면적×%.0f%% 가정" % (prof["whitespace_fraction"] * 100), "상태": "추정"})
        setd("datacenter", "it_kw", round(ws * prof["it_load_w_m2_whitespace"] / 1000.0, 1), prof["source"], prof["status"], "IT 설계부하 (kW)")
        setd("datacenter", "it_utilization", prof["it_utilization"], prof["source"], prof["status"], "IT 평균 부하율")
        setd("datacenter", "ups_eff", prof["ups_eff"], prof["source"], prof["status"], "UPS 효율")
        setd("datacenter", "pue_target", prof["pue_target"], prof["source"], prof["status"], "목표/설계 PUE")
        setd("datacenter", "supply_temp", 18.0, "ASHRAE A1 권장 범위 하단 급기온도", "표준준용", "서버실 급기온도(°C)")
        setd("datacenter", "dc_cooling", "air", "공랭식 CRAH + 냉동기", "가정", "서버 냉각방식")

    ec = inp["econ"]
    edef = defs["economics"][country]
    setd("econ", "discount_rate", edef["discount_rate"], edef["source"], edef["status"], "할인율(명목)")
    setd("econ", "inflation", edef["inflation"], edef["source"], edef["status"], "물가상승률")

    c = inp["cost"]
    if not c.get("construction_cost"):
        unit = defs["construction_cost_m2"][country][use]
        c["construction_cost"] = unit * g["gfa"]
        A.append({"항목": "기준 공사비 (총액)", "값": round(c["construction_cost"]),
                  "출처/근거": defs["construction_cost_m2"][country]["source"] + f" ({unit:,.0f}/m²)", "상태": "추정"})
    inp["_assumptions"] = A
    inp["_profile"] = prof
    return inp


def geometry(inp):
    g = inp["geometry"]
    floors = int(g["floors"])
    fp = g["footprint"]
    ar = g["aspect_ratio"]
    h = g["floor_height"]
    H = h * floors
    wwr = g["wwr"]
    shape = g.get("shape") or "rect"
    poly = shapes.footprint(shape, fp, ar, g.get("shape_params"), g.get("footprint_xy"))
    L, W = shapes.bbox(poly)
    fac = shapes.facades(poly, H, wwr)             # [(방위각, 외벽 총면적, 창면적)]
    walls = {k: 0.0 for k in "SNEW"}
    for az, a, _ in fac:
        walls[shapes.cardinal(az)] += a
    win = {k: v * wwr for k, v in walls.items()}
    opaque = {k: walls[k] - win[k] for k in walls}
    return {
        "L": L, "W": W, "h": h, "floors": floors, "footprint": fp, "gfa": g["gfa"],
        "cond_area": g["gfa"] * g["cond_ratio"], "volume": fp * H,
        "walls": walls, "win": win, "opaque": opaque, "wwr": wwr, "shape": shape, "poly": poly, "facades": fac,
        "wall_area": sum(opaque.values()), "win_area": sum(win.values()),
        "roof_area": fp, "ground_area": fp, "site_area": g["site_area"],
        "envelope_area": sum(walls.values()) + 2 * fp,
        "orientation": g.get("orientation", 0.0) or 0.0,
    }


def blended_loads(inp):
    """주요 공간별 면적·용도가 입력되면 면적가중 부하밀도를 계산."""
    defs = db.load("defaults.json")["use_profiles"]
    prof = inp["_profile"]
    spaces = [s for s in inp.get("spaces") or [] if s.get("area")]
    keys = ("occ_m2_per_person", "oa_lps_person", "oa_lps_m2", "dhw_l_m2_day", "water_l_person_day")
    if not spaces:
        return {k: prof[k] for k in keys}
    tot = sum(s["area"] for s in spaces)
    out = {}
    for k in keys:
        if k == "occ_m2_per_person":
            dens = sum(s["area"] / defs[s.get("use", "office")][k] for s in spaces) / tot
            out[k] = 1.0 / dens
        else:
            out[k] = sum(s["area"] * defs[s.get("use", "office")][k] for s in spaces) / tot
    return out


def make_design(inp):
    """사용자 입력 = 기준설계안(Baseline). 미입력 항목은 법규 최소기준으로 채워짐."""
    s, e, o = inp["systems"], inp["envelope"], inp["operation"]
    prof = inp["_profile"]
    bl = blended_loads(inp)
    if s.get("occupants"):
        bl["occ_m2_per_person"] = inp["geometry"]["gfa"] / float(s["occupants"])
    if prof.get("dhw_l_person_day") and not inp.get("spaces"):       # 주거 급탕은 인원 기준
        bl["dhw_l_m2_day"] = prof["dhw_l_person_day"] / bl["occ_m2_per_person"]
    d = {
        "use": inp["project"]["use"], "country": inp["project"]["country"],
        "geo": geometry(inp),
        "wall_u": e["wall_u"], "roof_u": e["roof_u"], "floor_u": e["floor_u"],
        "win_u": e["win_u"], "shgc": e["shgc"], "n50": e["n50"],
        "lpd": s["lpd"], "light_ctrl": float(s.get("light_ctrl") or 1.0), "epd": s["epd"],
        "process_kw": float(s.get("process_kw") or 0.0), "misc_kwh_m2": float(s.get("misc_kwh_m2") or 0.0),
        "process_gain_frac": 1.0 if s.get("process_gain_frac") is None else float(s["process_gain_frac"]),
        "hvac_system": s.get("hvac_system") or "fcu",
        "occ_m2_pp": bl["occ_m2_per_person"],
        "oa_lps_person": bl["oa_lps_person"] * float(s.get("oa_mult") or 1.0), "oa_lps_m2": bl["oa_lps_m2"] * float(s.get("oa_mult") or 1.0),
        "dhw_l_m2_day": bl["dhw_l_m2_day"], "water_l_person_day": bl["water_l_person_day"],
        "op_start": int(o["op_start"]), "op_end": int(o["op_end"]), "op_days": int(o["op_days"]),
        "sched": prof.get("schedule") or ("residential" if inp["project"]["use"] == "residential" else "office"),
        "heat_sp": float(o.get("heat_sp") or prof["heat_sp"]), "heat_sb": float(o.get("heat_setback") or prof["heat_sb"]),
        "cool_sp": float(o.get("cool_sp") or prof["cool_sp"]), "cool_sb": float(o.get("cool_setback") or prof["cool_sb"]),
        "heat_type": s["heat_type"], "heat_eff": s["heat_eff"], "cool_type": s["cool_type"],
        "cool_cop": s["cool_cop_seasonal"], "sfp": s["sfp"], "hr_eff": s["hr_eff"] or 0.0, "hr_lat": float(s.get("hr_lat") or 0.0),
        "hr_type": ("Enthalpy" if s.get("hr_lat") else "Sensible") if (s["hr_eff"] or 0) > 0 else "None", "dcv": bool(s.get("dcv")),
        "economizer": bool(s["economizer"]),
        "dhw_type": s["dhw_type"], "dhw_eff": s["dhw_eff"], "dhw_reduction": 0.0,
        "pv_kwp": float(s.get("pv_kwp") or 0.0), "bems": False, "hvac_save": 0.0, "light_save": 0.0,
        "water_reduction": 0.0, "rainwater": False, "shading": False,
        "ess_kwh": float(s.get("ess_kwh") or 0.0), "ess_kw": s.get("ess_kw"),
        "cool_use_frac": float(s.get("cool_use_frac") if s.get("cool_use_frac") not in (None, "") else 1.0),
        "levels": {},
    }
    if d["hr_eff"] > 0 and d["sfp"] < 0.5:
        d["sfp"] = 1.2            # 열회수 환기장치는 급·배기 송풍기가 필요(자연환기 기준 SFP 0에 열회수만 넣는 비물리적 조합 방지, 주거용 ERV 일반 수준)
    if d["use"] in RESI_USES:
        # 주거 창호 유효 일사: 유리면적 비율 0.75(창틀 25%) × 실내 차폐(커튼·블라인드) 계수 0.92 − 0.21×SHGC (IECC R405 성능경로 표준 가정)
        d["solar_mult"] = 0.75 * (0.92 - 0.21 * float(e["shgc"]))
    m_ax = db.load("measures.json")["axes"]
    if s.get("shading"):          # 사용자 지정 설계 옵션(설계 대안 화면): 외부 차양·BEMS를 기준 설계에 직접 포함
        d["shading"], d["shgc_mult"] = True, m_ax["S"]["levels"][1]["shgc_mult"]
    if s.get("bems"):
        d["bems"], d["hvac_save"], d["light_save"] = True, m_ax["B"]["levels"][1]["hvac_save"], m_ax["B"]["levels"][1]["light_save"]
    wl = int(s.get("water_level") or 0)
    if wl:
        w = m_ax["W"]["levels"][min(wl, len(m_ax["W"]["levels"]) - 1)]
        d["water_reduction"], d["dhw_reduction"], d["rainwater"] = w["reduction"], w.get("dhw_reduction", 0.0), bool(w.get("rainwater"))
    d["water_level"] = wl
    if d["use"] == "datacenter":
        dc = inp["datacenter"]
        d.update({"it_kw": dc["it_kw"], "it_util": dc["it_utilization"], "ups_eff": dc["ups_eff"],
                  "dc_supply_t": dc["supply_temp"], "dc_free_cooling": False, "dc_cop_mult": 1.0,
                  "whitespace_m2": dc["whitespace_m2"], "dc_cooling": dc.get("dc_cooling") or "air"})
    return d


APPG_ENV = {  # ASHRAE 90.1 Appendix G 기준건물 외피(=90.1-2004 처방 수준 근사, 비주거 철골벽·지붕 단열재 상부형, W/m²K)
    "0": (0.70, 0.36, 6.93, 0.25), "1": (0.70, 0.36, 6.93, 0.25), "2": (0.70, 0.36, 6.93, 0.25), "3": (0.70, 0.36, 3.24, 0.25),
    "4": (0.48, 0.36, 3.24, 0.39), "5": (0.48, 0.36, 3.24, 0.39), "6": (0.36, 0.36, 3.24, 0.39), "7": (0.36, 0.36, 2.61, 0.49),
    "8": (0.36, 0.27, 2.61, 0.49)}
APPG_ECON = {"2B", "3B", "3C", "4B", "4C", "5B", "5C", "6B", "7", "8"}


def appendix_g_design(base, cz):
    """LEED v5 EAc3/EAp2용 ASHRAE 90.1 Appendix G 기준건물(BBP) 근사 설계안.
    외피: 90.1-2004 처방값(G3.4 근사), 조명 10.8 W/m²(사무, 2004 건물면적법), VAV 재열 + 가스보일러 80%,
    냉동기(대형: 원심식 COP 5.0, 중소형: 직팽 COP 3.0), 이코노마이저(해당 기후대), 플러그·공정부하는 제안설계와 동일(비규제)."""
    d = copy.deepcopy(base)
    num = cz[0]
    w, r, wu, sh = APPG_ENV.get(num, APPG_ENV["5"])
    d.update({"wall_u": w, "roof_u": r, "floor_u": min(base["floor_u"] * 1.5, 0.6), "win_u": wu, "shgc": sh,
              "lpd": {"office": 10.8, "retail": 15.1, "residential": 6.5, "house": 6.5, "datacenter": 10.8, "education": 12.9,
                      "hotel": 10.8, "hospital": 12.9, "warehouse": 8.6}.get(base["use"], 10.8),
              "light_ctrl": 1.0, "light_save": 0.0, "hvac_save": 0.0, "bems": False, "shading": False, "dcv": False,
              "hvac_system": "vav_reheat" if base["use"] not in RESI_USES else base.get("hvac_system", "fcu"),
              "heat_type": "gas_boiler", "heat_eff": 0.80, "hr_eff": 0.0, "hr_lat": 0.0, "hr_type": "None",
              "economizer": cz in APPG_ECON, "sfp": 2.75, "dhw_type": "gas", "dhw_eff": 0.80, "pv_kwp": 0.0,
              "cool_type": "chiller"})
    large = base["geo"]["gfa"] > 14000 or base["geo"]["floors"] > 5
    d["cool_cop"] = 5.0 if large else 3.0
    d["levels"] = {}
    return d


def axes_for(use):
    m = db.load("measures.json")
    axes = dict(m["axes"])
    if use == "datacenter":
        axes.pop("S", None)
        axes.pop("D", None)
        axes.update(m["datacenter_axes"])
    return axes


def apply_levels(base, levels, axes):
    """설계개선 레벨 조합을 기준설계에 적용한 새 설계안."""
    d = copy.deepcopy(base)
    d["levels"] = dict(levels)
    for ax, lv in levels.items():
        if lv == 0 or ax not in axes:
            continue
        m = axes[ax]["levels"][lv]
        if ax == "E":
            if "wall_u_mult" in m: d["wall_u"] = base["wall_u"] * m["wall_u_mult"]
            if "wall_u_max" in m: d["wall_u"] = min(base["wall_u"], m["wall_u_max"])
            if "roof_u_mult" in m: d["roof_u"] = base["roof_u"] * m["roof_u_mult"]
            if "roof_u_max" in m: d["roof_u"] = min(base["roof_u"], m["roof_u_max"])
            d["floor_u"] = min(base["floor_u"], d["wall_u"] * 1.2)
            d["win_u"] = min(base["win_u"], m.get("win_u_max", 9))
            d["shgc"] = min(base["shgc"], m.get("win_shgc_max", 1))
            if "n50_mult" in m: d["n50"] = base["n50"] * m["n50_mult"]
            if "n50_max" in m: d["n50"] = min(base["n50"], m["n50_max"])
        elif ax == "S":
            d["shading"] = True
            d["shgc_mult"] = m["shgc_mult"]
        elif ax == "H":
            if m.get("heat_type") in ("ashp", "gshp"):
                if base["heat_type"] in ("ashp", "gshp") and m["heat_type"] == "ashp":
                    d["heat_eff"] = max(base["heat_eff"] * m.get("hp_cop_mult", 1.0), m["heat_cop_min"])
                    d["heat_type"] = base["heat_type"]
                else:
                    d["heat_type"] = m["heat_type"]
                    d["heat_eff"] = max(m["heat_cop_min"], base["heat_eff"] if base["heat_type"] == m["heat_type"] else 0)
            else:
                if base["heat_type"] == "gas_boiler":
                    d["heat_eff"] = max(base["heat_eff"], m.get("boiler_eff", base["heat_eff"]))
                elif base["heat_type"] in ("ashp", "gshp"):
                    d["heat_eff"] = base["heat_eff"] * m.get("hp_cop_mult", 1.0)
            if "cool_cop_mult" in m: d["cool_cop"] = base["cool_cop"] * m["cool_cop_mult"]
            if "cool_cop_min" in m: d["cool_cop"] = max(base["cool_cop"], m["cool_cop_min"])
        elif ax == "V":
            if m["hr_eff"] > base["hr_eff"]:
                d["hr_eff"] = m["hr_eff"]
                d["hr_lat"] = m.get("hr_lat", 0.0)
                d["hr_type"] = m["hr_type"]
            # 자연환기(SFP≈0) 건물에 열회수환기를 넣으면 송풍기 동력이 새로 생김: 일반 ERV 1.5 kW/(m³/s)에서 출발
            d["sfp"] = (base["sfp"] if base["sfp"] >= 0.5 else 1.5) * m["sfp_mult"]
            d["dcv"] = bool(m.get("dcv"))
        elif ax == "L":
            d["lpd"] = base["lpd"] * m["lpd_mult"]
            d["light_ctrl"] = m.get("ctrl_factor", 1.0)
        elif ax == "B":
            d["bems"] = True
            d["hvac_save"], d["light_save"] = m["hvac_save"], m["light_save"]
        elif ax == "D":
            d["dhw_type"], d["dhw_eff"] = "hp", m["dhw_cop"]
        elif ax == "P":
            pm = db.load("measures.json")["axes"]["P"]
            d["pv_kwp"] = base["pv_kwp"] + d["geo"]["roof_area"] * m["roof_ratio"] * pm["kwp_per_m2"]
        elif ax == "W":
            d["water_reduction"] = m["reduction"]
            d["dhw_reduction"] = m.get("dhw_reduction", 0.0)
            d["rainwater"] = bool(m.get("rainwater"))
        elif ax == "C":
            d["dc_free_cooling"] = m["free_cooling"]
            d["dc_supply_t"] = max(base["dc_supply_t"], m["supply_t"])
            d["dc_cop_mult"] = m["cool_cop_mult"]
        elif ax == "U":
            d["ups_eff"] = max(base["ups_eff"], m["ups_eff"])
    return d


def levels_label(levels, axes):
    names = [axes[a]["levels"][l]["name"] for a, l in levels.items() if l and a in axes]
    return " + ".join(names) if names else "기준설계 (Baseline)"
