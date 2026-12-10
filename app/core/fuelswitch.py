"""에너지비용 충격·연료전환 LCC 스크리닝 (Streamlit 의존 없음).

산식
  난방/냉방/급탕 부하 L_s [kWh_th/yr] = 원단위(kWh_th/㎡·yr) × 연면적 (냉방은 시나리오 냉방부하 배수 적용)
  연료 사용량 = Σ_s L_s / 효율(COP)         (하이브리드: 난방부하의 share 만큼은 2번째 열원)
  연 에너지비 = Σ_연료 사용량 × 단가 × 시나리오 가격배수
  설비용량 kW = 연면적 × 피크부하(W/㎡) / 1000,  capex = 용량 × 원/kW,  보조금 = 보조금률×capex + 정액 (대상 설비만)
  PV(에너지) = 1년차 비용 × economics.annuity_factor(할인율, 에너지상승률, N)   (연말 현금흐름)
  교체: 신설비는 t=0 설치, 수명 L마다 교체(명목 capex×(1+물가)^t), 현재설비는 잔여수명 후 교체
  잔존가치: 마지막 설치설비의 잔여수명 비율 × 설치비, 분석기간 말 차감
  냉매 누설 탄소 [tCO2e/yr] = 용량 kW × 충전량(kg/kW) × 연 누설률 × GWP / 1000
  운영 탄소 = Σ 연료 사용량 × 배출계수 (factors.json KR 우선)
  LCC = capex(순) + PV(에너지+유지) + PV(교체) - PV(잔존) ; 탄소비용 포함 LCC = LCC + PV(탄소가격×배출)
  단순회수기간 = 후보 순 capex / (현재설비 연 운영비 - 후보 연 운영비)
값은 data/fuelswitch_defaults.json 의 편집 가능한 예시이며, 투자·설계 의사결정 자문이 아닙니다.
"""
import copy

from . import db, economics

FUELS = ("gas", "elec", "district")
SERVICES = ("heat", "cool", "dhw")


def defaults():
    return db.load("fuelswitch_defaults.json")


def emission_factors():
    """연료별 배출계수 kgCO2e/kWh. factors.json(KR) 우선, 없으면 JSON 예비값."""
    d = defaults()["emission_fallback"]
    ef = {"elec": d["elec"], "gas": d["gas"], "district": d["district"]}
    try:
        k = db.load("factors.json")["co2"]["KR"]
        ef = {"elec": k.get("electricity", ef["elec"]), "gas": k.get("gas", ef["gas"]),
              "district": k.get("district_heat", ef["district"])}
    except Exception:
        pass
    return ef


def default_inputs(building_type="apartment"):
    D = defaults()
    bt = D["building_types"][building_type]
    e = D["economics"]
    return {
        "building_type": building_type, "area": 1000.0,
        "loads": {"heat": bt["heat"], "cool": bt["cool"], "dhw": bt["dhw"]},
        "peak_w_m2": bt["peak_w_m2"],
        "current": "gas_boiler", "candidates": ["district_heat", "ehp", "geo_hp", "hybrid", "elec_boiler"],
        "years": e["years"], "discount": e["discount"], "infl": e["infl"], "energy_esc": e["energy_esc"],
        "carbon_price": e["carbon_price"], "carbon_esc": e["carbon_esc"],
        "current_remaining_life": e["current_remaining_life"],
        "subsidy_pct": 0.0, "subsidy_won": 0.0,
        "prices": {k: v["won_per_kwh"] for k, v in D["prices"].items()},
        "systems": copy.deepcopy(D["systems"]),
        "scenarios": copy.deepcopy(D["scenarios"]),
    }


def get_system(p, sid):
    for s in p["systems"]:
        if s["id"] == sid:
            return s
    raise KeyError(sid)


def capacity_kw(p):
    return p["area"] * p["peak_w_m2"] / 1000.0


def loads_kwh(p, cooling_mult=1.0):
    a = p["area"]
    return {"heat": p["loads"]["heat"] * a, "cool": p["loads"]["cool"] * a * cooling_mult, "dhw": p["loads"]["dhw"] * a}


def energy_by_fuel(sysd, loads):
    """설비가 부하를 처리하는 데 쓰는 연료별 연간 사용량(kWh/yr). 전기=전력, 가스=연료열량, 지역난방=열."""
    out = {f: 0.0 for f in FUELS}
    s2 = min(1.0, max(0.0, float(sysd.get("hybrid_share", 0.0) or 0.0)))
    out[sysd["heat_fuel"]] += loads["heat"] * (1 - s2) / sysd["heat_eff"]
    if s2 > 0:
        out[sysd["hybrid_fuel"]] += loads["heat"] * s2 / sysd["hybrid_eff"]
    out[sysd["dhw_fuel"]] += loads["dhw"] / sysd["dhw_eff"]
    out[sysd["cool_fuel"]] += loads["cool"] / sysd["cool_eff"]
    return out


def refrigerant_leak_t(sysd, kw):
    """연간 냉매 누설 탄소 tCO2e/yr."""
    return kw * sysd["charge_kg_per_kw"] * sysd["leak_pct"] / 100.0 * sysd["gwp"] / 1000.0


def asset_pv(capex, life, years, first_year, rate, infl):
    """교체비 PV, 잔존가치 PV.
    first_year: 첫 (재)설치 연도. 0이면 t=0 설치(초기비용은 별도 계상), 현재설비는 잔여수명.
    교체비는 설치 시점 명목가(capex×(1+infl)^t), 잔존가치는 마지막 설치설비의 잔여수명 비율."""
    life = max(1, int(life))
    pv_repl = 0.0
    y = int(first_year)
    last = y - life if y > 0 else 0  # 마지막 설치 연도 (현재설비는 과거에 설치된 것으로 환산)
    while y < years:
        if y > 0:
            pv_repl += capex * (1 + infl) ** y / (1 + rate) ** y
        last = y
        y += life
    frac = max(0.0, (last + life - years) / life)
    resid = capex * (1 + infl) ** max(last, 0) * frac
    return pv_repl, resid / (1 + rate) ** years


def subsidy_amount(p, sysd, capex):
    if not sysd.get("subsidy_eligible"):
        return 0.0
    return min(capex, capex * p.get("subsidy_pct", 0.0) / 100.0 + p.get("subsidy_won", 0.0))


def evaluate(p, sid, scen, role="candidate"):
    """한 설비 × 한 시나리오 평가. scen: {gas, elec, district, cooling_load}. role: 'current'(이미 설치) / 'candidate'(t=0 교체)."""
    sysd = get_system(p, sid)
    n, r, g = int(p["years"]), p["discount"], p["infl"]
    kw = capacity_kw(p)
    L = loads_kwh(p, scen.get("cooling_load", 1.0))
    en = energy_by_fuel(sysd, L)
    ef = emission_factors()
    mult = {"gas": scen.get("gas", 1.0), "elec": scen.get("elec", 1.0), "district": scen.get("district", 1.0)}
    af_e = economics.annuity_factor(r, p["energy_esc"], n)
    af_m = economics.annuity_factor(r, g, n)
    af_c = economics.annuity_factor(r, p["carbon_esc"], n)
    cost_f = {f: en[f] * p["prices"][f] * mult[f] for f in FUELS}
    pv_f = {f: cost_f[f] * af_e for f in FUELS}  # 배수 1 기준이 아니라 시나리오 반영 PV
    pv_f_unit = {f: en[f] * p["prices"][f] * af_e for f in FUELS}  # 가격배수 1 기준 PV (손익분기 계산용)
    capex_gross = kw * sysd["capex_per_kw"]
    if role == "current":
        sub, capex_net, first = 0.0, 0.0, max(1, int(p["current_remaining_life"]))
    else:
        sub = subsidy_amount(p, sysd, capex_gross)
        capex_net, first = capex_gross - sub, 0
    maint1 = capex_gross * sysd["maint_pct"] / 100.0
    pv_maint = maint1 * af_m
    pv_repl, pv_resid = asset_pv(capex_gross, sysd["life"], n, first, r, g)
    energy1 = sum(cost_f.values())
    op_t = sum(en[f] * ef[f] for f in FUELS) / 1000.0
    ref_t = refrigerant_leak_t(sysd, kw)
    carbon_t = op_t + ref_t
    pv_carbon_cost = carbon_t * p["carbon_price"] * af_c
    lcc = capex_net + sum(pv_f.values()) + pv_maint + pv_repl - pv_resid
    return {
        "id": sid, "name": sysd["name"], "role": role,
        "energy_kwh": en, "energy_cost_by_fuel": cost_f, "energy_cost": energy1, "maint": maint1,
        "annual_cost": energy1 + maint1,
        "capex_gross": capex_gross, "subsidy": sub, "capex_net": capex_net,
        "pv_energy": sum(pv_f.values()), "pv_energy_unit_by_fuel": pv_f_unit, "pv_maint": pv_maint,
        "pv_repl": pv_repl, "pv_resid": pv_resid,
        "lcc": lcc, "pv_carbon_cost": pv_carbon_cost, "lcc_c": lcc + pv_carbon_cost,
        "op_carbon_t": op_t, "ref_carbon_t": ref_t, "carbon_t": carbon_t, "carbon_life_t": carbon_t * n,
        "kw": kw, "pv_other": pv_maint + pv_repl - pv_resid,
    }


def payback_years(cand, cur):
    """단순회수기간(년): 후보 순 capex / 연 운영비 절감. 절감이 없으면 None, capex<=0 이고 절감이면 0."""
    saving = cur["annual_cost"] - cand["annual_cost"]
    if saving <= 0:
        return None
    return max(0.0, cand["capex_net"]) / saving


def run_all(p):
    """시나리오 × (현재 + 후보) 결과 행 목록."""
    rows = []
    for sc in p["scenarios"]:
        cur = evaluate(p, p["current"], sc, "current")
        entries = [cur] + [evaluate(p, c, sc, "candidate") for c in p["candidates"] if c != p["current"]]
        ranked = sorted(entries, key=lambda e: e["lcc_c"])
        for e in entries:
            e = dict(e)
            e["scenario"], e["scenario_id"] = sc["label"], sc["id"]
            e["rank"] = ranked.index(next(x for x in ranked if x["id"] == e["id"])) + 1
            e["payback"] = None if e["role"] == "current" else payback_years(e, cur)
            e["dlcc_vs_current"] = e["lcc_c"] - cur["lcc_c"]
            rows.append(e)
    return rows


def lcc_at(res, mults, carbon=True):
    """가격배수 mults({gas,elec,district}) 하에서 LCC 재계산 (LCC는 가격배수에 대해 선형)."""
    energy = sum(res["pv_energy_unit_by_fuel"][f] * mults.get(f, 1.0) for f in FUELS)
    v = res["capex_net"] + energy + res["pv_other"]
    return v + res["pv_carbon_cost"] if carbon else v


def breakeven_map(p, cand_id, scen=None, gas_pct=None, elec_pct=None):
    """후보 vs 현재 ΔLCC(탄소비용 포함, 음수=전환 유리) 격자.
    평시 가격 대비 가스·전기 가격 변화율 격자, 지역난방 가격은 평시. 냉방부하 배수만 scen에서 가져옴."""
    D = defaults()["map"]
    gas_pct = gas_pct if gas_pct is not None else D["gas_changes_pct"]
    elec_pct = elec_pct if elec_pct is not None else D["elec_changes_pct"]
    base = {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": (scen or {}).get("cooling_load", 1.0)}
    cur = evaluate(p, p["current"], base, "current")
    cand = evaluate(p, cand_id, base, "candidate")
    z = [[lcc_at(cand, {"gas": 1 + gp / 100.0, "elec": 1 + ep / 100.0}) - lcc_at(cur, {"gas": 1 + gp / 100.0, "elec": 1 + ep / 100.0})
          for gp in gas_pct] for ep in elec_pct]
    return {"gas_pct": list(gas_pct), "elec_pct": list(elec_pct), "dlcc": z, "cand": cand, "cur": cur}


def breakeven_gas(p, cand_id, elec_mult=1.0, scen=None):
    """전기가격 배수 elec_mult에서 ΔLCC=0이 되는 가스가격 배수와 가스/전기 단가비.
    반환: {gas_mult, gas_pct, price_ratio, direction} 또는 후보와 현재의 가스 민감도가 같으면 None."""
    base = {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": (scen or {}).get("cooling_load", 1.0)}
    cur = evaluate(p, p["current"], base, "current")
    cand = evaluate(p, cand_id, base, "candidate")
    d0 = lcc_at(cand, {"elec": elec_mult}) - lcc_at(cur, {"elec": elec_mult})
    slope = cand["pv_energy_unit_by_fuel"]["gas"] - cur["pv_energy_unit_by_fuel"]["gas"]
    if abs(slope) < 1e-9:
        return None
    gm = 1.0 - d0 / slope
    ratio = gm * p["prices"]["gas"] / (elec_mult * p["prices"]["elec"])
    return {"gas_mult": gm, "gas_pct": (gm - 1) * 100.0, "price_ratio": ratio,
            "direction": "가스가격이 이 수준 이상이면 전환 유리" if slope < 0 else "가스가격이 이 수준 이하이면 전환 유리"}


def table_rows(rows):
    """CSV/표용 평탄화."""
    out = []
    for e in rows:
        out.append({
            "시나리오": e["scenario"], "순위(탄소비용 포함 LCC)": e["rank"], "설비": e["name"],
            "구분": "현재" if e["role"] == "current" else "후보",
            "연 에너지비(원)": round(e["energy_cost"]), "연 유지보수비(원)": round(e["maint"]),
            "순 초기비용(원)": round(e["capex_net"]), "보조금(원)": round(e["subsidy"]),
            "LCC(원)": round(e["lcc"]), "탄소비용 포함 LCC(원)": round(e["lcc_c"]),
            "현재설비 대비 ΔLCC(원)": round(e["dlcc_vs_current"]),
            "운영탄소(tCO2e/yr)": round(e["op_carbon_t"], 2), "냉매누설탄소(tCO2e/yr)": round(e["ref_carbon_t"], 2),
            "총탄소(tCO2e/yr)": round(e["carbon_t"], 2),
            "단순회수기간(년)": None if e["payback"] is None else round(e["payback"], 1),
        })
    return out
