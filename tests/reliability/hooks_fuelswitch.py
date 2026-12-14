"""fuelswitch(에너지비용 충격·연료전환 LCC) 신뢰성 테스트 훅. tools/reliability_score.py 가 불러 쓴다.

run() 은 화면(ui_fuelswitch.page_fuelswitch)과 같은 순서로 입력을 조립해 같은 core 함수(run_all, sensitivity,
monte_carlo)를 호출하고, 화면 표·지표의 값을 그대로 돌려준다. 입력은 화면 위젯 단위(%, 원, ㎡)의 평탄한 사전이다.
"""
import copy
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import fuelswitch as fs  # noqa: E402

IDS = ["gas_boiler", "district_heat", "ehp", "geo_hp", "hybrid", "elec_boiler"]
TARIFF_KEYS = ["residential_low", "general_gap1_low"]
BUILDINGS = ["apartment", "office", "school", "retail"]
MC_N = 50

# 화면 위젯이 허용하는 범위(min, max). None 이면 위젯에 한계가 없어 모델이 의미를 갖는 합리적 범위를 쓴다.
RANGES = {
    "area": (10.0, 100000.0), "peak_w_m2": (10.0, 150.0),
    "heat": (0.0, 200.0), "cool": (0.0, 200.0), "dhw": (0.0, 100.0),
    "current_remaining_life": (1, 40), "years": (5, 50),
    "discount_pct": (-50.0, 100.0), "infl_pct": (-5.0, 20.0), "energy_esc_pct": (-5.0, 20.0),
    "carbon_price": (0.0, 200000.0), "carbon_esc_pct": (-5.0, 20.0),
    "subsidy_pct": (0.0, 100.0), "subsidy_won": (0.0, 1e8),
    "scn_gas_pct": (-90.0, 300.0), "scn_elec_pct": (-90.0, 300.0), "scn_district_pct": (-90.0, 300.0), "scn_cool_pct": (-90.0, 300.0),
    "non_hvac_kwh_hh_month": (0.0, 1000.0), "gross_area_per_hh": (20.0, 300.0), "facility_won_per_kw": (0.0, 500000.0),
    "price_gas": (0.0, 500.0), "price_elec": (0.0, 500.0), "price_district": (0.0, 500.0),
    "gas_boiler_heat_eff": (0.1, 1.2), "ehp_heat_eff": (0.1, 6.0), "geo_hp_heat_eff": (0.1, 8.0),
    "ehp_capex_per_kw": (0.0, 3e6), "geo_hp_capex_per_kw": (0.0, 6e6),
}


def default_inputs():
    D = fs.defaults()
    V = fs.v44()
    bt = "apartment"
    t = D["building_types"][bt]
    e = D["economics"]
    cs = D["defaults"]["custom_scenario_pct"]
    sysd = {s["id"]: s for s in D["systems"]}
    return {
        "building_type": bt, "area": float(D["defaults"]["area_m2"]), "peak_w_m2": float(t["peak_w_m2"]),
        "heat": float(t["heat"]), "cool": float(t["cool"]), "dhw": float(t["dhw"]),
        "current": D["defaults"]["current"],
        "candidates": [c for c in D["defaults"]["candidates"] if c != D["defaults"]["current"]],
        "current_remaining_life": int(e["current_remaining_life"]),
        "price_mode": "tariff", "elec_tariff_key": V["elec_tariff"]["apartment"], "include_vat": True,
        "non_hvac_kwh_hh_month": float(V["elec_tariff"]["non_hvac_kwh_per_household_month"]),
        "gross_area_per_hh": float(V["elec_tariff"]["gross_area_per_household_m2"]), "district_season": "seasonal",
        "price_gas": float(D["prices"]["gas"]["won_per_kwh"]), "price_elec": float(D["prices"]["elec"]["won_per_kwh"]),
        "price_district": float(D["prices"]["district"]["won_per_kwh"]),
        "cop_mode": "monthly", "gwp_basis": V["gwp"]["default_basis"], "facility_won_per_kw": float(V["facility_charge"]["won_per_kw"]),
        "years": int(e["years"]), "discount_pct": e["discount"] * 100, "infl_pct": e["infl"] * 100, "energy_esc_pct": e["energy_esc"] * 100,
        "carbon_price": float(e["carbon_price"]), "carbon_esc_pct": e["carbon_esc"] * 100,
        "subsidy_pct": 0.0, "subsidy_won": 0.0,
        "scn_gas_pct": float(cs["gas"]), "scn_elec_pct": float(cs["elec"]), "scn_district_pct": float(cs["district"]), "scn_cool_pct": float(cs["cooling_load"]),
        "gas_boiler_heat_eff": float(sysd["gas_boiler"]["heat_eff"]), "ehp_heat_eff": float(sysd["ehp"]["heat_eff"]),
        "geo_hp_heat_eff": float(sysd["geo_hp"]["heat_eff"]),
        "ehp_capex_per_kw": float(sysd["ehp"]["capex_per_kw"]), "geo_hp_capex_per_kw": float(sysd["geo_hp"]["capex_per_kw"]),
    }


def input_keys():
    return list(default_inputs())


def _check(i):
    """화면 위젯의 min/max 와 선택지를 그대로 검사한다. 어기면 ValueError."""
    for k, (lo, hi) in RANGES.items():
        v = i[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ValueError(f"{k} 는 유한한 숫자여야 합니다: {v!r}")
        if v < lo or v > hi:
            raise ValueError(f"{k}={v} 가 허용 범위 [{lo}, {hi}] 밖입니다.")
    if i["building_type"] not in BUILDINGS:
        raise ValueError("건물 유형이 올바르지 않습니다.")
    if i["price_mode"] not in ("tariff", "flat") or i["cop_mode"] not in ("monthly", "seasonal"):
        raise ValueError("요금 방식/COP 방식이 올바르지 않습니다.")
    if i["gwp_basis"] not in ("ar4", "ar5", "ar6") or i["district_season"] not in ("seasonal", "flat"):
        raise ValueError("GWP 기준/지역난방 요금 방식이 올바르지 않습니다.")
    if i["elec_tariff_key"] not in TARIFF_KEYS:
        raise ValueError("전기 요금제가 올바르지 않습니다.")
    if i["current"] not in IDS:
        raise ValueError("현재 설비가 올바르지 않습니다.")
    cands = list(i["candidates"])
    if not cands or any(c not in IDS or c == i["current"] for c in cands):
        raise ValueError("후보 설비가 비었거나 올바르지 않습니다.")


def _build(i):
    """화면 _inputs() 와 같은 순서로 core 입력 사전을 만든다."""
    p = fs.default_inputs(i["building_type"])
    p["area"], p["peak_w_m2"] = float(i["area"]), float(i["peak_w_m2"])
    p["loads"] = {"heat": float(i["heat"]), "cool": float(i["cool"]), "dhw": float(i["dhw"])}
    sysd = {s["id"]: s for s in p["systems"]}
    sysd["gas_boiler"]["heat_eff"] = float(i["gas_boiler_heat_eff"])
    sysd["ehp"]["heat_eff"] = float(i["ehp_heat_eff"])
    sysd["geo_hp"]["heat_eff"] = float(i["geo_hp_heat_eff"])
    sysd["ehp"]["capex_per_kw"] = float(i["ehp_capex_per_kw"])
    sysd["geo_hp"]["capex_per_kw"] = float(i["geo_hp_capex_per_kw"])
    p["current"], p["candidates"] = i["current"], list(i["candidates"])
    p["current_remaining_life"] = int(i["current_remaining_life"])
    p["price_mode"], p["elec_tariff_key"], p["include_vat"] = i["price_mode"], i["elec_tariff_key"], bool(i["include_vat"])
    p["non_hvac_kwh_hh_month"], p["gross_area_per_hh"] = float(i["non_hvac_kwh_hh_month"]), float(i["gross_area_per_hh"])
    p["district_season"] = i["district_season"]
    p["prices"] = {"gas": float(i["price_gas"]), "elec": float(i["price_elec"]), "district": float(i["price_district"])}
    p["cop_mode"] = i["cop_mode"]
    if i["gwp_basis"] != fs.v44()["gwp"]["default_basis"]:
        fs.apply_gwp_basis(p, i["gwp_basis"])
    p["facility_won_per_kw"] = float(i["facility_won_per_kw"])
    p["years"] = int(i["years"])
    p["discount"], p["infl"], p["energy_esc"] = i["discount_pct"] / 100, i["infl_pct"] / 100, i["energy_esc_pct"] / 100
    p["carbon_price"], p["carbon_esc"] = float(i["carbon_price"]), i["carbon_esc_pct"] / 100
    p["subsidy_pct"], p["subsidy_won"] = float(i["subsidy_pct"]), float(i["subsidy_won"])
    p["scenarios"].append({"id": "custom", "label": "사용자 정의", "gas": 1 + i["scn_gas_pct"] / 100, "elec": 1 + i["scn_elec_pct"] / 100,
                           "district": 1 + i["scn_district_pct"] / 100, "cooling_load": 1 + i["scn_cool_pct"] / 100, "note": "사용자 입력"})
    return p


def run(inputs):
    i = copy.deepcopy(inputs)
    _check(i)
    p = _build(i)
    rows = fs.run_all(p)
    by = {}
    for r in rows:
        by.setdefault(r["scenario_id"], []).append(r)
    normal = sorted(by["normal"], key=lambda r: r["rank"])
    cur = next(r for r in normal if r["role"] == "current")
    best = normal[0]
    cand_first = next(r for r in by["normal"] if r["id"] == p["candidates"][0])
    pbs = [r["payback"] for r in normal if r["role"] != "current" and r["payback"] is not None]
    area = p["area"]
    sk = {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": 1.0}
    sens = fs.sensitivity(p, scen=sk)
    mc = fs.monte_carlo(p, n=MC_N, scen=sk)
    loads = fs.loads_kwh(p)
    cf_energy = sum(cand_first["energy_kwh"].values())
    return {
        "current_annual_cost_won": cur["annual_cost"],
        "current_lcc_c_won": cur["lcc_c"],
        "best_lcc_c_won": best["lcc_c"],
        "best_dlcc_vs_current_won": best["dlcc_vs_current"],
        "min_payback_years": min(pbs) if pbs else -1.0,           # -1: 회수 불가(화면의 "회수 불가")
        "current_carbon_t": cur["carbon_t"],
        "best_carbon_t": best["carbon_t"],
        "best_lcc_c_lng_shock_won": min(r["lcc_c"] for r in by["lng_shock"]),
        "best_lcc_c_custom_won": min(r["lcc_c"] for r in by["custom"]),
        "sens_rank_changes": float(sum(1 for r in sens["rows"] if r["changed"])),
        "mc_p_switch_better": mc["p_switch_better"],
        "current_gas_kwh_per_m2": cur["energy_kwh"]["gas"] / area,
        "current_elec_kwh_per_m2": cur["energy_kwh"]["elec"] / area,
        "current_district_kwh_per_m2": cur["energy_kwh"]["district"] / area,
        "cand_first_annual_cost_won": cand_first["annual_cost"],
        "cand_first_lcc_c_won": cand_first["lcc_c"],
        "cand_first_capex_net_won": cand_first["capex_net"],
        "cand_first_op_carbon_t": cand_first["op_carbon_t"],
        "cand_first_ref_carbon_t": cand_first["ref_carbon_t"],
        "cand_first_load_per_energy": (loads["heat"] + loads["cool"] + loads["dhw"]) / cf_energy if cf_energy > 0 else 0.0,
        "cand_first_payback_years": cand_first["payback"] if cand_first["payback"] is not None else -1.0,
    }


def random_inputs(rng):
    d = default_inputs()
    i = dict(d)
    for k, (lo, hi) in RANGES.items():
        if k in ("current_remaining_life", "years"):
            i[k] = rng.randint(lo, hi)
        elif k == "area":
            i[k] = math.exp(rng.uniform(math.log(lo), math.log(hi)))
        else:
            i[k] = rng.uniform(lo, hi)
    i["building_type"] = rng.choice(BUILDINGS)
    i["price_mode"] = rng.choice(["tariff", "flat"])
    i["cop_mode"] = rng.choice(["monthly", "seasonal"])
    i["gwp_basis"] = rng.choice(["ar4", "ar5", "ar6"])
    i["district_season"] = rng.choice(["seasonal", "flat"])
    i["elec_tariff_key"] = rng.choice(TARIFF_KEYS)
    i["include_vat"] = rng.choice([True, False])
    i["current"] = rng.choice(IDS)
    others = [s for s in IDS if s != i["current"]]
    i["candidates"] = rng.sample(others, rng.randint(1, len(others)))
    return i


def invalid_inputs():
    d = default_inputs()
    out = []
    for k, v in [("area", -5.0), ("peak_w_m2", 0.0), ("years", 0), ("discount_pct", -100.0), ("heat", -1.0),
                 ("ehp_heat_eff", 0.0), ("subsidy_pct", 150.0), ("price_mode", "bogus"), ("elec_tariff_key", "none"),
                 ("current", "no_such_system"), ("candidates", [])]:
        x = copy.deepcopy(d)
        x[k] = v
        out.append(x)
    x = copy.deepcopy(d)
    x["candidates"] = [x["current"]]       # 후보가 현재 설비뿐
    out.append(x)
    return out


# ---------------------------------------------------------------- 독립 손계산
def _af(rate, growth, n):
    """연말 현금흐름 연금계수 Σ_{t=1..n} (1+g)^(t-1)/(1+r)^t 의 닫힌 식."""
    return (1.0 - ((1 + growth) / (1 + rate)) ** n) / (rate - growth)


def _flat_base():
    """손계산용 기본 사례: 공동주택 1,000㎡, 단일 평균 단가, 계절 COP, AR4 GWP, 시설부담금 0, 후보 1개(ehp)."""
    i = default_inputs()
    i.update(area=1000.0, peak_w_m2=60.0, heat=50.0, cool=15.0, dhw=20.0, current="gas_boiler", candidates=["ehp"],
             price_mode="flat", cop_mode="seasonal", gwp_basis="ar4", facility_won_per_kw=0.0, price_gas=89.2, price_elec=150.0,
             price_district=110.0, subsidy_pct=0.0, subsidy_won=0.0, discount_pct=4.0, infl_pct=2.0,
             energy_esc_pct=3.0, carbon_price=15000.0, carbon_esc_pct=3.0, current_remaining_life=8, years=20)
    return i


def oracle_cases():
    cases = []
    kw = 1000.0 * 60.0 / 1000.0                      # 60 kW
    # 1. 현재설비(가스보일러) 연 운영비 = (가스 열부하/효율×단가 + 냉방/COP×전기단가) + 설치비×유지보수율
    gas_kwh = (50.0 + 20.0) * 1000.0 / 0.92
    elec_kwh = 15.0 * 1000.0 / 3.5
    cur_capex = kw * 800000.0
    cur_annual = gas_kwh * 89.2 + elec_kwh * 150.0 + cur_capex * 0.02
    cases.append({"inputs": _flat_base(), "output_key": "current_annual_cost_won", "expected": cur_annual, "rtol": 0.01,
                  "how": "(70,000 kWh_th/0.92×89.2 + 15,000/3.5×150) + 60kW×800,000원/kW×2%"})
    # 2. 후보 EHP 연 운영비
    ehp_elec = 50000.0 / 3.0 + 20000.0 / 2.5 + 15000.0 / 3.8
    ehp_capex = kw * 900000.0
    ehp_annual = ehp_elec * 150.0 + ehp_capex * 0.025
    cases.append({"inputs": _flat_base(), "output_key": "cand_first_annual_cost_won", "expected": ehp_annual, "rtol": 0.01,
                  "how": "(50,000/3.0+20,000/2.5+15,000/3.8)kWh×150 + 60kW×900,000×2.5%"})
    # 3. 보조금: min(capex, 30%×capex + 100만원) 차감
    i = _flat_base()
    i.update(subsidy_pct=30.0, subsidy_won=1.0e6)
    sub = min(ehp_capex, 0.30 * ehp_capex + 1.0e6)
    cases.append({"inputs": i, "output_key": "cand_first_capex_net_won", "expected": ehp_capex - sub, "rtol": 0.01,
                  "how": "capex=60kW×900,000=54,000,000, 보조금=min(capex, 0.3×capex+1,000,000), 순 capex=capex-보조금"})
    # 4. 시설부담금: (후보 전기피크 - 현재 전기피크)+ × 단가. 후보 20 kW(난방 60/3.0) vs 현재 60/3.5
    i = _flat_base()
    i.update(facility_won_per_kw=80000.0)
    fac = max(0.0, max(kw / 3.0, kw / 3.8) - max(0.0, kw / 3.5)) * 80000.0
    cases.append({"inputs": i, "output_key": "cand_first_capex_net_won", "expected": ehp_capex + fac, "rtol": 0.01,
                  "how": "후보 전기피크=max(60/3.0, 60/3.8)=20kW, 현재=60/3.5=17.14kW, 시설부담금=(20-17.14)×80,000, 순 capex=54,000,000+시설부담금"})
    # 5. 냉매 누설 탄소 tCO2e/yr = kW×충전량×누설률×GWP/1000 (R410A AR4 2,088)
    cases.append({"inputs": _flat_base(), "output_key": "cand_first_ref_carbon_t", "expected": kw * 0.35 * 0.04 * 2088.0 / 1000.0, "rtol": 0.01,
                  "how": "60kW×0.35kg/kW×4%/년×2,088/1000"})
    # 6. 단순회수기간 = 후보 순 capex / (현재 연 운영비 - 후보 연 운영비)
    cases.append({"inputs": _flat_base(), "output_key": "min_payback_years", "expected": ehp_capex / (cur_annual - ehp_annual), "rtol": 0.01,
                  "how": "54,000,000/(현재 연 운영비-후보 연 운영비)"})
    # 7. 현재설비 탄소비용 포함 LCC (평시): 에너지PV+유지PV+교체PV-잔존PV+탄소비용PV, 닫힌 식 연금계수
    r, g, ee, ce, n = 0.04, 0.02, 0.03, 0.03, 20
    energy1 = gas_kwh * 89.2 + elec_kwh * 150.0
    maint1 = cur_capex * 0.02
    life, first = 15, 8
    repl = cur_capex * (1 + g) ** first / (1 + r) ** first                        # 8년차 교체(23년차는 분석기간 밖)
    frac = (first + life - n) / life                                              # 마지막 설치 8년차 → 잔여수명 3/15
    resid = cur_capex * (1 + g) ** first * frac / (1 + r) ** n
    carbon_t = (gas_kwh * 0.2020 * 39.4 / 43.6 + elec_kwh * 0.4173) / 1000.0 + kw * 0.25 * 0.02 * 675.0 / 1000.0
    lcc_c = energy1 * _af(r, ee, n) + maint1 * _af(r, g, n) + repl - resid + carbon_t * 15000.0 * _af(r, ce, n)
    cases.append({"inputs": _flat_base(), "output_key": "current_lcc_c_won", "expected": lcc_c, "rtol": 0.01,
                  "how": "연금계수 AF(r,g,n)=(1-((1+g)/(1+r))^n)/(r-g); 에너지×AF(4%,3%)+유지×AF(4%,2%)+교체 8년차-잔존(3/15)+탄소(배출×15,000×AF(4%,3%)), 배출계수 가스 0.2020(LHV)x39.4/43.6(NCV/GCV 총발열량 환산)·전력 0.4173"})
    # 8. 요금제 모드 가스요금(서울 주택용): (Q×3.6MJ×22.5268원/MJ + 1,250원×12월×세대수 10)×1.1 + 유지보수
    i = _flat_base()
    i.update(price_mode="tariff", cool=0.0, candidates=["ehp"])
    q = 70000.0 / 0.92
    bill = (q * 3.6 * 22.5268 + 1250.0 * 12 * 10) * 1.10 + cur_capex * 0.02
    cases.append({"inputs": i, "output_key": "current_annual_cost_won", "expected": bill, "rtol": 0.01,
                  "how": "(76,087kWh×3.6MJ×22.5268 + 기본요금 1,250×12×10세대)×1.1(부가세) + 유지보수 960,000"})
    # 9. 지역난방(주택용, 단일 사용요금): (열/1.163×112.32 + 52.40×㎡×12)×1.1 + 유지보수
    i = _flat_base()
    i.update(price_mode="tariff", cool=0.0, current="district_heat", candidates=["ehp"], district_season="flat")
    dh = 70000.0 / 0.95
    bill = (dh / 1.163 * 112.32 + 52.40 * 1000.0 * 12) * 1.10 + kw * 700000.0 * 0.015
    cases.append({"inputs": i, "output_key": "current_annual_cost_won", "expected": bill, "rtol": 0.01,
                  "how": "(73,684kWh/1.163 kWh/Mcal×112.32원/Mcal + 52.40원/㎡·월×1,000㎡×12)×1.1 + 60kW×700,000×1.5%"})
    return cases


# ---------------------------------------------------------------- 외부 실측·문헌 대조
def _bench_inputs(current, cands, **kw):
    i = default_inputs()
    i.update(current=current, candidates=cands, cool=0.0)      # 문헌값은 난방(+급탕)만 다루므로 냉방부하 0
    i.update(kw)
    return i


def benchmarks():
    out = []
    # (1) 대전 지역난방 31개 단지 열에너지 원단위(난방+급탕, 전용면적 기준) 103.7 kWh/㎡·a
    m = run(_bench_inputs("district_heat", ["ehp"]))["current_district_kwh_per_m2"]
    out.append({"label": "지역난방 공동주택 열사용 원단위(난방+급탕) 대전 31개 단지, kWh/㎡·a", "model": m, "observed": 103.7, "tolerance": 0.30,
                "source": "Lee WJ et al., 설비공학논문집 26(10):474-480 (2014), doi:10.6110/KJACR.2014.26.10.474, https://koreascience.kr/article/JAKO201433150756793.page",
                "note": "주의: v4.7 공동주택 기본 부하(난방+급탕 85)는 같은 연구자의 공급면적 기준 값(Lee 외 2014, 84.2/83.9/86.4)에서 온 것이라 독립 검증이 아니다. 관측은 전용면적 기준 103.7이고 모델은 입력(공급면적 해석)/0.95이므로 차이는 면적 기준(약 20%)과 설비 효율에서 온다."})
    # (2) 서울 강남구 78개 단지 지역난방 난방사용량 평균 98 kWh/㎡ (2010.10~2011.4, 난방만)
    # v4.9 경계 점검(논문 본문 PDF 확인): 자료는 K-apt '난방비용'(급탕 별도 항목)에서 환산, 기간 2010.10~2011.4(7개월), 면적은 '전체난방면적'.
    # -> 모델 쪽을 같은 경계로: 급탕 0, 현재설비 지역난방 사용량 중 10~4월 월별 합만 집계(월 분포는 모델의 서울 HDD18 가중치).
    i2 = _bench_inputs("district_heat", ["ehp"], dhw=0.0)
    _p = _build(copy.deepcopy(i2))
    _cur = next(r for r in fs.run_all(_p) if r["scenario_id"] == "normal" and r["role"] == "current")
    _mm = _cur["energy_monthly"]["district"]
    m = sum(_mm[k] for k in (9, 10, 11, 0, 1, 2, 3)) / _p["area"]
    out.append({"label": "지역난방 공동주택 난방사용량 서울 강남구 78개 단지, kWh/㎡(난방기)", "model": m, "observed": 98.0, "tolerance": 0.30,
                "source": "Park SH et al., 한국태양에너지학회 학술대회논문집 2012.03a:293-298, https://koreascience.kr/article/CFKO201230533383484.do",
                "note": "v4.9 경계 점검: 관측은 K-apt 난방비용 기반 난방만(급탕 별도)·2010.10~2011.4·'전체난방면적' 기준(본문). 모델도 급탕 0, 10~4월 월 합만 사용(연간 대비 약 3% 감소, 오히려 격차 확대). 면적 기준(난방면적이 전용인지 공급인지)은 논문에 정의가 없고 후속 논문(Lee 2014, KJACR 26(8))도 '면적기준 언급 없음'·'관리자 입력 금액 기반이라 정확도 낮음'으로 평가. 전용면적이라면 모델에 x1.25(대전 31개 단지 전용률 80.4%)를 곱해야 하나 확인 불가라 적용하지 않음. 노후 단지(압구정·대치) 실측이라 신축 가정 난방 원단위 60.7이 낮게 나오며, 값 조정은 하지 않아 실패로 유지."})
    # (3) Fraunhofer ISE WP-QS im Bestand 2024: 기존 건물 공기열 히트펌프 SPF 평균 3.4 (난방+급탕 겸용)
    m = run(_bench_inputs("gas_boiler", ["ehp"]))["cand_first_load_per_energy"]
    out.append({"label": "공기열 히트펌프 현장 SPF 평균(독일 기존 단독주택 49대, 2024)", "model": m, "observed": 3.4, "tolerance": 0.30,
                "source": "Fraunhofer ISE, WP-QS im Bestand, https://www.ise.fraunhofer.de/en/research-projects/wp-qs-im-bestand.html",
                "note": "모델 값 = (난방+급탕 부하)/EHP 전력 = 입력 계절 COP(난방 3.0·급탕 2.5)의 부하가중 조화평균."})
    # (3b) 같은 기관의 직전 프로젝트(WPsmart im Bestand): 공기열 히트펌프 평균 SPF 3.1
    out.append({"label": "공기열 히트펌프 현장 SPF 평균(독일 기존 주택, WPsmart 직전 프로젝트)", "model": m, "observed": 3.1, "tolerance": 0.30,
                "source": "Fraunhofer ISE 보도자료 2025 #30, https://www.ise.fraunhofer.de/en/press-media/press-releases/2025/fraunhofer-ise-research-project-completed-heat-pumps-provide-climate-friendly-heating-in-existing-buildings.html",
                "note": "보도자료의 'previous project 3.1' 인용(본문은 직접 열람 못 함: 요약 검색 결과 기반)."})
    # (4) Fraunhofer ISE WP im Bestand 2008-2009: 공기열 SPF 평균 2.6 (35대)
    out.append({"label": "공기열 히트펌프 현장 SPF 평균(독일 기존 주택 35대, 2008-09)", "model": m, "observed": 2.6, "tolerance": 0.30,
                "source": "Fraunhofer ISE, WP im Bestand, https://www.ise.fraunhofer.de/en/research-projects/wp-im-bestand-2013-waermepumpenfeldtests-in-bestehenden-wohngebaeuden.html",
                "note": "미개보수 기존 주택 위주의 초기 측정."})
    # (5) 같은 연구 지열 히트펌프 SPF 평균 3.3 (36대)
    m2 = run(_bench_inputs("gas_boiler", ["geo_hp"]))["cand_first_load_per_energy"]
    out.append({"label": "지열 히트펌프 현장 SPF 평균(독일 기존 주택 36대, 2008-09)", "model": m2, "observed": 3.3, "tolerance": 0.30,
                "source": "Fraunhofer ISE, WP im Bestand, https://www.ise.fraunhofer.de/en/research-projects/wp-im-bestand-2013-waermepumpenfeldtests-in-bestehenden-wohngebaeuden.html",
                "note": "모델 값 = (난방+급탕 부하)/지열 HP 전력(난방 4.2·급탕 3.2). 2024년 조사(SPF 3.6~5.4, 평균 미공표)는 범위 안."})
    return out


# ---------------------------------------------------------------- 화면 조합
def _set(at, kind, key, value):
    getattr(at, kind)(key=key).set_value(value)


def ui_cases():
    def c1(at):
        _set(at, "radio", "fsw.pmode", "단일 평균 단가(원/kWh, 기존 방식)")
        at.run()

    def c2(at):
        _set(at, "selectbox", "fsw.bt", "office")
        at.run()
        _set(at, "radio", "fsw.copmode", "계절 평균(고정)")
        at.run()

    def c3(at):
        _set(at, "selectbox", "fsw.cur", "district_heat")
        at.run()
        _set(at, "selectbox", "fsw.gwpb", "ar6")
        at.run()

    def c4(at):
        _set(at, "number_input", "fsw.sp", 30.0)
        _set(at, "number_input", "fsw.sw", 1000000.0)
        _set(at, "number_input", "fsw.yr", 30)
        _set(at, "number_input", "fsw.dr", 2.0)
        at.run()

    def c5(at):
        _set(at, "selectbox", "fsw.bt", "school")
        at.run()
        _set(at, "checkbox", "fsw.vat", False)
        _set(at, "checkbox", "fsw.dseason", False)
        at.run()

    def c6(at):
        _set(at, "radio", "fsw.sc", "LNG 충격")
        _set(at, "slider", "fsw.mc", 100)
        _set(at, "number_input", "fsw.ug", 80.0)
        at.run()

    def c7(at):
        _set(at, "selectbox", "fsw.bt", "retail")
        at.run()
        _set(at, "number_input", "fsw.area", 20000.0)
        _set(at, "selectbox", "fsw.mapc", "geo_hp")
        at.run()

    return [c1, c2, c3, c4, c5, c6, c7]



