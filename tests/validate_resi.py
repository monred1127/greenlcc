"""주거 모델 검증: 실측 통계(한국 국토부 2024 원단위, 미국 EIA RECS 2020, 네덜란드 CBS 2023) 대비 프로그램 예측.
통계는 '기존 재고' 평균·중앙값이므로 입력은 재고 수준의 가정값(외피·설비)이다 - 검증 수준은 '경향 확인'."""
import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import building, design  # noqa: E402

CASES = [
    {"id": "KR_HOUSE_STAT", "name": "한국 단독주택 재고 (국토부 2024 원단위, 중부 중앙값)", "role": "calibration", "city": "KR_Seoul", "use": "house",
     "obs": {"eui": 178.0}, "obs_note": "국토교통부 2025.7.30 발표 2024년 용도별 에너지 사용량 원단위(중앙값): 단독주택 중부 178 kWh/m² (최종/1차 기준은 보도자료 요약에서 미확인)",
     "geometry": {"gfa": 110.0, "floors": 1, "wwr": 0.18}, "envelope": {"wall_u": 0.58, "roof_u": 0.41, "floor_u": 0.58, "win_u": 3.4, "shgc": 0.65, "n50": 9.0},
     "systems": {"heat_eff": 0.82, "dhw_eff": 0.78, "occupants": 2.5, "cool_cop": 3.0}},
    {"id": "KR_APT_STAT", "name": "한국 아파트 재고 (국토부 2024 원단위, 중부 중앙값)", "role": "holdout", "city": "KR_Seoul", "use": "residential",
     "obs": {"eui": 136.0}, "obs_note": "동 자료: 아파트 중부 136 kWh/m² (남부 111)",
     "geometry": {"gfa": 12000.0, "floors": 15, "wwr": 0.30}, "envelope": {"wall_u": 0.47, "roof_u": 0.29, "floor_u": 0.41, "win_u": 3.0, "shgc": 0.6, "n50": 5.0},
     "systems": {"heat_eff": 0.84, "dhw_eff": 0.80, "hr_eff": 0.0, "sfp": 0.0, "cool_cop": 3.0}},
    {"id": "US_SFD_RECS", "name": "미국 단독주택 재고 (EIA RECS 2020 전국 평균)", "role": "holdout", "city": "US_Washington", "use": "house",
     "obs": {"eui": 131.9, "cost_m2": 10.44, "site_kwh": 27722.0}, "obs_note": "RECS 2020 Table CE1.1 Single-family detached: 94.6 MMBtu/가구, 41.8 kBtu/ft², $2,205/가구, $0.97/ft² (사이트 에너지)",
     "geometry": {"gfa": 210.0, "floors": 2, "wwr": 0.15}, "envelope": {"wall_u": 0.50, "roof_u": 0.25, "floor_u": 0.45, "win_u": 2.8, "shgc": 0.5, "n50": 8.0},
     "systems": {"heat_eff": 0.80, "dhw_eff": 0.60, "occupants": 2.63, "cool_cop": 3.0, "sfp": 0.0}},
    {"id": "NL_HOUSE_CBS", "name": "네덜란드 단독주택(vrijstaand) 재고 (CBS 81528NED, 2023)", "role": "calibration", "city": "NL_Utrecht", "use": "house",
     "obs": {"site_kwh": 2033 * 9.769 + 4060, "gas_kwh": 2033 * 9.769, "elec_kwh": 4060.0},
     "obs_alt": {"site_kwh": 1287 * 9.769 + 4023, "gas_kwh": 1287 * 9.769, "elec_kwh": 4023.0},
     "obs_note": "CBS StatLine 81528NED 단독주택(vrijstaande woning) 호당 평균: 2019~2021 가스 2,033 m³·전력 4,060 kWh(주 비교값) / 2023~2025 가스 1,287 m³·전력 4,023 kWh"
                 "(에너지 위기 이후 절약 행태, 보조 비교값). 면적은 표에 없어 170 m² 가정",
     "geometry": {"gfa": 170.0, "floors": 2, "wwr": 0.20}, "envelope": {"wall_u": 0.60, "roof_u": 0.40, "floor_u": 0.80, "win_u": 2.3, "shgc": 0.6, "n50": 6.0},
     "systems": {"heat_type": "gas_boiler", "heat_eff": 0.90, "dhw_type": "gas", "dhw_eff": 0.80, "hr_eff": 0.0, "sfp": 0.3, "cool_type": "none", "occupants": 2.6}},
    {"id": "NL_APT_CBS", "name": "네덜란드 아파트 재고 (CBS 81528NED, 2023)", "role": "holdout", "city": "NL_Utrecht", "use": "residential",
     "obs": {"site_kwh": 787 * 9.769 + 2000, "gas_kwh": 787 * 9.769, "elec_kwh": 2000.0},
     "obs_alt": {"site_kwh": 563 * 9.769 + 1827, "gas_kwh": 563 * 9.769, "elec_kwh": 1827.0},
     "obs_note": "CBS StatLine 81528NED 아파트 호당 평균: 2019~2021 가스 787 m³·전력 2,000 kWh(주 비교값) / 2023~2025 가스 563 m³·전력 1,827 kWh(보조). "
                 "지역난방·전기난방 세대 포함 평균. 호당 연면적 90 m² 가정",
     "geometry": {"gfa": 3600.0, "floors": 4, "wwr": 0.28}, "envelope": {"wall_u": 0.60, "roof_u": 0.40, "floor_u": 0.80, "win_u": 2.3, "shgc": 0.6, "n50": 5.0},
     "systems": {"heat_type": "gas_boiler", "heat_eff": 0.90, "dhw_type": "gas", "dhw_eff": 0.80, "hr_eff": 0.0, "sfp": 0.3, "cool_type": "none"},
     "project": {"households": 40}},
]

if __name__ == "__main__":
    tag = sys.argv[1] if len(sys.argv) > 1 else "resi"
    out = []
    for c in CASES:
        inp = building.default_inputs(c["city"], c["use"])
        inp["project"].update(name=c["name"], project_type="existing", mode="detailed", **c.get("project", {}))
        for sec in ("geometry", "envelope", "systems"):
            inp[sec].update(copy.deepcopy(c.get(sec, {})))
        r = design.simulate(inp, sizing=False)
        gfa = r["geo"]["gfa"]
        hh = max(building.complete_inputs(copy.deepcopy(inp))["project"].get("households") or 1, 1) if c["use"] == "residential" else 1
        pred = {"eui": r["annual"]["eui"], "site_kwh": r["annual"]["site_kwh"] / hh, "elec_kwh": r["annual"]["elec_kwh"] / hh,
                "gas_kwh": (r["annual"]["fuel_kwh"] + r["annual"]["dh_kwh"]) / hh, "cost_m2": r["energy_cost"] / gfa}
        row = {"id": c["id"], "name": c["name"], "role": c["role"], "obs": c["obs"], "obs_note": c["obs_note"], "pred": pred,
               "err_pct": {k: (pred[k] / v - 1) * 100 for k, v in c["obs"].items()}, "obs_alt": c.get("obs_alt"),
               "err_alt_pct": {k: (pred[k] / v - 1) * 100 for k, v in (c.get("obs_alt") or {}).items()},
               "end_use_m2": {k: v / gfa for k, v in r["end_use"].items()}, "heat_kwh_m2": r["thermal"]["heat_kwh_m2"], "cool_kwh_m2": r["thermal"]["cool_kwh_m2"],
               "source": r["source"], "inputs": {s: c.get(s, {}) for s in ("geometry", "envelope", "systems")}}
        out.append(row)
        print(f"{c['id']:14s} EUI {pred['eui']:6.1f}  호당 전력 {pred['elec_kwh']:8,.0f} 가스 {pred['gas_kwh']:8,.0f}  난방 {row['heat_kwh_m2']:5.1f} 냉방 {row['cool_kwh_m2']:5.1f}  "
              + "  ".join(f"{k}: 관측 {v:,.1f} → 오차 {row['err_pct'][k]:+.1f}%" for k, v in c["obs"].items()))
        print("     용도별 kWh/m²:", {k: round(v, 1) for k, v in row["end_use_m2"].items()})
    json.dump(out, open(os.path.join(ROOT, "outputs", "validation", f"{tag}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)
