"""v3(2026-11) 추가 기능 검증: SIR·AIRR(독립 계산 대조), 생애주기 탄소(항등식·출처값), 건물 규모 후보(경계값),
간편 모드 VAV 재열 수정(EnergyPlus 대조, 선택), 네덜란드 공식 필지 조회(네트워크 필요, 실패 시 '미검증'으로 표시).
실행: .venv\\Scripts\\python.exe tests\\t_v3_features.py [--eplus] [--net]
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
sys.stdout.reconfigure(encoding="utf-8")
from core import building, carbon, db, design, economics, massing  # noqa: E402

fails, n, skipped, log = [], 0, [], []


def chk(ok, msg, detail=""):
    global n
    n += 1
    log.append({"ok": bool(ok), "check": msg, "detail": detail})
    print(("OK   " if ok else "FAIL ") + msg + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(msg)


# ---------------------------------------------------------------- 1. SIR / AIRR / NS — 손계산(독립 수식) 대조
# 예제: 투자 100,000, 연 절감 12,000(상승률 0), 유지비 0, 교체 없음, 할인율 5%, 20년 → 등비급수 현재가치로 직접 계산
r, N = 0.05, 20
ind = economics.indicators({"capex_inc": 100000.0, "energy_cost": 0.0, "water_cost": 0.0, "maint_inc": 0.0, "components": []},
                           {"energy_cost": 12000.0, "water_cost": 0.0}, {"discount_rate": r, "inflation": 0.0, "escalation_rate": 0.0}, N, 0.0)
upv = (1 - (1 + r) ** -N) / r                     # 균등 현재가치계수 UPV(5%, 20년) = 12.4622
sir_hand = 12000 * upv / 100000
airr_hand = (1 + r) * sir_hand ** (1 / N) - 1
chk(abs(upv - 12.4622) < 1e-4, "UPV(5%,20년) = 12.4622 (재무 수식표 값)", f"{upv:.4f}")
chk(abs(ind["sir"] - sir_hand) < 1e-9, "SIR = 손계산 값", f"{ind['sir']:.4f} vs {sir_hand:.4f}")
chk(abs(ind["airr"] - airr_hand) < 1e-9, "AIRR = (1+r)·SIR^(1/N)−1 손계산 값", f"{ind['airr'] * 100:.3f}% vs {airr_hand * 100:.3f}%")
chk(abs((ind["pv_savings"] - ind["pv_investment"]) - ind["npv"]) < 1e-6, "순절감 NS = PV(절감) − PV(투자) = NPV (항등식)", f"{ind['npv']:,.1f}")
chk(abs(ind["simple_payback"] - 100000 / 12000) < 1e-9, "단순 회수기간 = 투자 ÷ 연 절감", f"{ind['simple_payback']:.3f}년")
# 교체·잔존가치 포함: 수명 15년 부품 → 15년차 교체, 20년차 잔존가치 = (15−5)/15 × 교체비
ind2 = economics.indicators({"capex_inc": 100000.0, "energy_cost": 0.0, "water_cost": 0.0, "maint_inc": 1000.0,
                             "components": [{"life": 15, "capex": 100000.0, "replace_fraction": 1.0}]},
                            {"energy_cost": 12000.0, "water_cost": 0.0}, {"discount_rate": r, "inflation": 0.0, "escalation_rate": 0.0}, N, 0.0)
inv_hand = 100000 + 100000 / (1 + r) ** 15 - (10 / 15) * 100000 / (1 + r) ** 20
sav_hand = (12000 - 1000) * upv
chk(abs(ind2["pv_investment"] - inv_hand) < 1e-6, "PV(투자) = 초기 + 15년차 교체 − 20년차 잔존가치 손계산", f"{ind2['pv_investment']:,.1f} vs {inv_hand:,.1f}")
chk(abs(ind2["sir"] - sav_hand / inv_hand) < 1e-9, "SIR(교체·유지비 포함) 손계산", f"{ind2['sir']:.4f}")
chk(ind2["sir"] < ind["sir"], "교체비·유지비가 있으면 SIR 감소(방향성)")

# ---------------------------------------------------------------- 2. 생애주기 탄소
F = db.load("factors.json")
chk(abs(F["co2"]["US"]["electricity"] - 770.884 * 0.45359237 / 1000) < 0.0006, "미국 전력 배출계수 = eGRID2023 Rev2 770.884 lb/MWh 환산값", f"{F['co2']['US']['electricity']}")
chk(F["co2"]["KR"]["electricity"] == 0.4173, "한국 전력 배출계수 = 0.4173 (2023 소비단, EG-TIPS 확인값)")
E = F["embodied"]["values"]
chk((E["office"]["bau"], E["office"]["t2025"], E["office"]["t2030"]) == (1400, 970, 750), "내재탄소 사무소 벤치마크 = RIBA 원문 1400/970/750")
chk((E["domestic"]["bau"], E["domestic"]["t2025"], E["domestic"]["t2030"]) == (1200, 800, 625), "내재탄소 주거 벤치마크 = RIBA 원문 1200/800/625")
chk((E["education"]["bau"], E["education"]["t2025"], E["education"]["t2030"]) == (1000, 675, 540), "내재탄소 학교 벤치마크 = RIBA 원문 1000/675/540")
rows = []
for city, use, gfa, fl in (("KR_Seoul", "house", 150.0, 2), ("KR_Seoul", "office", 3000.0, 5), ("US_Chicago", "office", 3000.0, 5), ("NL_Amsterdam", "residential", 6000.0, 8)):
    inp = building.default_inputs(city, use)
    inp["geometry"].update({"gfa": gfa, "floors": fl})
    res = design.simulate(inp, mode="quick", sizing=False)
    op = carbon.operational(res)
    chk(abs(op["total_t"] - res["co2_t"]) < 1e-6 * max(1, res["co2_t"]), f"{city}/{use}: 운영탄소 내역 합 = 기존 탄소배출량(일관성)", f"{op['total_t']:.3f} t/년")
    L30, L60 = carbon.lifecycle(res, 30), carbon.lifecycle(res, 60)
    chk(abs(L30["total_t"] - (L30["operational_annual_t"] * 30 + L30["embodied_kg_m2"] * gfa / 1000)) < 1e-6, f"{city}/{use}: 합계 = 운영×기간 + 원단위×연면적")
    chk(L60["operational_t"] > L30["operational_t"] and L60["embodied_t"] == L30["embodied_t"], f"{city}/{use}: 기간이 길면 운영탄소만 증가")
    chk(carbon.lifecycle(res, 30, "t2030")["embodied_t"] < L30["embodied_t"], f"{city}/{use}: 2030 목표 수준 < 일반 수준")
    chk(abs(carbon.lifecycle(res, 30, custom=500)["embodied_t"] - 500 * gfa / 1000) < 1e-9, f"{city}/{use}: 직접 입력 원단위 반영")
    rows.append((city, use, round(L30["operational_annual_t"], 2), round(L30["embodied_t"], 1), round(L30["embodied_share"] * 100)))
print("  30년 기준 [도시, 용도, 운영 t/년, 내재 t, 내재 비중 %]:", rows)
# PV를 늘리면 운영탄소 감소(입력 변경 반영)
inp = building.default_inputs("KR_Seoul", "house")
inp["geometry"].update({"gfa": 150.0, "floors": 2})
a = carbon.operational(design.simulate(inp, mode="quick", sizing=False))["total_t"]
inp["systems"]["pv_kwp"] = 3.0
b = carbon.operational(design.simulate(inp, mode="quick", sizing=False))["total_t"]
chk(b < a, "태양광 3 kWp 추가 시 운영탄소 감소", f"{a:.2f} → {b:.2f} t/년")

# ---------------------------------------------------------------- 3. 건물 규모 후보 (손계산·경계값)
L = massing.limits(1000.0, 60.0, 250.0, 3.0)
chk(L["max_footprint"] == 600.0 and L["max_gfa"] == 2500.0, "대지 1,000 m², 건폐 60%·용적 250% → 최대 건축면적 600, 최대 연면적 2,500")
chk(L["floors_at_max_coverage"] == 5, "최대 건폐로 용적률을 채우는 층수 = ceil(2500/600) = 5")
C = massing.candidates(1000.0, 60.0, 250.0, 3.0, target_gfa=1800.0)
chk(all(c["bcr"] <= 60 + 1e-9 and c["far"] <= 250 + 1e-9 for c in C if not c.get("infeasible")), "모든 후보가 건폐율·용적률 한도 이내")
A_ = [c for c in C if c["label"].startswith("A")][0]
chk(A_["floors"] == 5 and abs(A_["gfa"] - 2500) < 1e-9 and abs(A_["footprint"] - 500) < 1e-9, "후보 A: 5층 × 500 m² = 2,500 m² (용적률 100% 활용)")
D_ = [c for c in C if c["label"].startswith("D")][0]
chk(D_["floors"] == 3 and abs(D_["footprint"] - 600) < 1e-9, "후보 D: 계획 1,800 m² → 최소 3층 × 600 m²")
Ch = massing.candidates(1000.0, 60.0, 250.0, 3.0, height_limit=10.0)
chk(all(c["floors"] <= 3 for c in Ch), "높이 한도 10 m(층고 3 m) → 3층 이하 후보만", str([c["floors"] for c in Ch]))
chk(abs(Ch[0]["gfa"] - 1800) < 1e-9, "높이 한도 때문에 용적률을 다 못 쓰는 경우: 3층 × 600 = 1,800 m²")
Cx = massing.candidates(1000.0, 60.0, 250.0, 3.0, target_gfa=3000.0)
chk(any(c.get("infeasible") for c in Cx), "계획 연면적이 용적률 상한 초과 → 불가 표시")
chk(massing.candidates(0, 60, 250, 3.0) == [] and massing.candidates(1000, None, 250, 3.0) == [], "대지면적·한도 누락 시 빈 목록(오류 없음)")

# ---------------------------------------------------------------- 4. 간편 모드 VAV 재열 수정 — EnergyPlus 대조(선택)
PE = {"wall_u": 0.15, "roof_u": 0.10, "floor_u": 0.15, "win_u": 0.8, "shgc": 0.45, "n50": 0.6}


def us_office(env=None, sysv=None, mode="quick"):
    inp = building.default_inputs("US_Chicago", "office")
    inp["geometry"].update({"gfa": 3000.0, "floors": 5})
    inp["envelope"].update(env or {})
    inp["systems"].update(sysv or {})
    return design.simulate(inp, mode=mode, sizing=False)["annual"]["eui"]


q0, q1 = us_office(), us_office(PE, {"hr_eff": 0.80, "lpd": 5.0})
chk(q1 < q0, "간편 모드: 미국 VAV 업무시설에 패시브 수준 적용 시 EUI 감소(수정 전에는 증가)", f"{q0:.1f} → {q1:.1f}")
if "--eplus" in sys.argv:
    e0, e1 = us_office(mode="detailed"), us_office(PE, {"hr_eff": 0.80, "lpd": 5.0}, mode="detailed")
    chk(abs(q0 / e0 - 1) < 0.10, "기준안: 간편 vs EnergyPlus 차이 10% 이내", f"{q0:.1f} vs {e0:.1f} ({(q0 / e0 - 1) * 100:+.1f}%)")
    chk(abs(q1 / e1 - 1) < 0.15, "패시브 수준: 간편 vs EnergyPlus 차이 15% 이내(수정 전 +49%)", f"{q1:.1f} vs {e1:.1f} ({(q1 / e1 - 1) * 100:+.1f}%)")
else:
    skipped.append("EnergyPlus 대조(--eplus 옵션으로 실행)")

# ---------------------------------------------------------------- 5. 네덜란드 공식 필지 (네트워크)
if "--net" in sys.argv:
    from core import site as site_mod
    p, err = site_mod.nl_parcel(52.0907, 5.1214)           # 위트레흐트 도심
    if p is None:
        skipped.append(f"네덜란드 필지 조회 미검증(서비스 응답 없음: {err})")
    else:
        ga = site_mod.polygon_area_m2(p["boundary"])[0]
        chk(p["municipality"] == "Utrecht" and p["area"] > 0, "PDOK 필지 조회: 위트레흐트 좌표 → 필지 번호·등록 면적", f"{p['id']}, {p['area']} m²")
        chk(abs(ga / p["area"] - 1) < 0.05, "필지 도형에서 계산한 면적 vs Kadaster 등록 면적 차이 5% 이내", f"{ga:.1f} vs {p['area']} m² ({(ga / p['area'] - 1) * 100:+.1f}%)")
        from shapely.geometry import Point, Polygon
        chk(Polygon([(x[1], x[0]) for x in p["boundary"]]).contains(Point(5.1214, 52.0907)), "조회한 필지가 입력 좌표를 포함")
        p2, _ = site_mod.nl_parcel(37.5665, 126.9780)       # 서울 좌표 → 필지 없음
        chk(p2 is None, "네덜란드 밖 좌표에서는 필지 없음(오류 없이 None)")
else:
    skipped.append("네덜란드 필지 조회(--net 옵션으로 실행)")

# ---------------------------------------------------------------- 6. 미래 기후(기온 상승) 민감도
from core import future, weather  # noqa: E402

inp = building.default_inputs("KR_Seoul", "house")
inp["geometry"].update({"gfa": 150.0, "floors": 2})
src, _ = weather.resolve_epw(inp["project"])
w0, w2 = weather.load(src), weather.load(os.path.join(db.WEATHER_DIR, future.shifted_epw(src, 2.0)))
chk(abs((w2.tdb - w0.tdb).mean() - 2.0) < 0.01 and abs((w2.tdb - w0.tdb).max() - 2.0) < 0.06, "기온 +2 K 파일: 모든 시간의 건구온도가 2.0 K 상승", f"평균 {float((w2.tdb - w0.tdb).mean()):.3f} K")
chk(abs(float((w2.ghi - w0.ghi).sum())) < 1e-6, "기온 상승 파일: 일사량은 변하지 않음")
for md in (["quick", "detailed"] if "--eplus" in sys.argv else ["quick"]):
    R = future.sensitivity(inp, (1.0, 2.0, 3.0), md)
    h, c = [r["heat_kwh_m2"] for r in R], [r["cool_kwh_m2"] for r in R]
    chk(all(h[i] > h[i + 1] for i in range(3)), f"[{md}] 기온이 오를수록 난방 요구량 감소", " → ".join(f"{x:.1f}" for x in h))
    chk(all(c[i] < c[i + 1] for i in range(3)), f"[{md}] 기온이 오를수록 냉방 요구량 증가", " → ".join(f"{x:.1f}" for x in c))
    chk(abs(R[2]["mean_t"] - R[0]["mean_t"] - 2.0) < 0.05, f"[{md}] 결과의 연평균 기온이 +2 K 반영")
fz = future.freeze_design(inp)
chk(all(fz["envelope"][k] is not None for k in ("wall_u", "win_u", "n50")), "민감도 해석 시 외피 사양을 현재 기후 기준값으로 고정")

print(f"\n점검 {n}건, 실패 {len(fails)}건" + (f", 건너뜀: {skipped}" if skipped else ""))
os.makedirs(os.path.join(db.ROOT_DIR, "outputs", "validation"), exist_ok=True)
json.dump({"checks": n, "fails": fails, "skipped": skipped, "log": log}, open(os.path.join(db.ROOT_DIR, "outputs", "validation", "v3_features.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
sys.exit(1 if fails else 0)
