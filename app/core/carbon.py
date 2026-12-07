"""생애주기 탄소: 운영탄소(B6, 에너지 사용)와 내재탄소(A1-A5·B1-B5·C1-C4, 건물 단위 벤치마크)를 범위를 구분해 합산한다.

- 운영탄소: 연간 에너지원별 사용량 × 국가 배출계수(data/factors.json 'co2', 출처·기준연도 표시). 분석기간 동안 계수 고정
  (전력 탈탄소화 전망 미반영 → 장기 운영탄소는 과대 추정 방향).
- 내재탄소: 자재 물량 기반 LCA가 아니라 건물 유형별 벤치마크 원단위(kgCO2e/m²) × 연면적. 사용자가 원단위를 직접 넣을 수 있다.
  (자재 DB인 ICE는 2026-09-30부터 교육 외 사용이 금지되어 쓰지 않는다. 벤치마크 출처: RIBA 2030 Climate Challenge v2.)
- 설계 대안의 추가 자재(단열재·창호·태양광 등)에 따른 내재탄소 증감은 계산하지 않는다(데이터 없음) — 대안 간 차이는 운영탄소에서만 생긴다.
"""
from . import db


def factors(country):
    F = db.load("factors.json")
    return F["co2"][country], F.get("co2_meta", {}).get(country, {})


def embodied_intensity(use, level="bau", custom=None):
    """내재탄소 원단위(kgCO2e/m²)와 근거. 반환: (값, 설명 dict)"""
    E = db.load("factors.json")["embodied"]
    if custom is not None:
        return float(custom), {"basis": "사용자 입력", "status": "사용자 입력", "source": "-", "proxy": False}
    key = E["use_map"].get(use, "office")
    v = E["values"][key]
    proxy = use in E["proxy_uses"]
    return float(v[level]), {"basis": v["basis"] + (" — 이 용도의 벤치마크가 없어 사무소 값을 대신 적용" if proxy else ""), "level": E["levels"][level],
                             "status": "추정(영국 벤치마크 적용" + (", 용도 대체" if proxy else "") + ")", "source": E["source"], "proxy": proxy,
                             "scope": "A1-A5, B1-B5, C1-C4 (RICS Whole Life Carbon, 운영에너지 B6 제외)", "study_period": E["study_period"]}


def operational(res):
    """연간 운영탄소(tCO2e)와 에너지원별 내역. res: design.simulate 결과"""
    f, meta = factors(res["country"])
    a = res["annual"]
    net_e = a["elec_kwh"] - a.get("pv_kwh", 0.0)          # 태양광 상계 후 순 전력(음수면 순 수출 → 회피 배출로 계산)
    parts = {"전력(태양광 상계 후)": net_e * f["electricity"] / 1000.0, "가스·연료": a.get("fuel_kwh", 0.0) * f["gas"] / 1000.0,
             "지역난방": a.get("dh_kwh", 0.0) * f["district_heat"] / 1000.0}
    return {"total_t": sum(parts.values()), "parts_t": parts, "factors": {k: f[k] for k in ("electricity", "gas", "district_heat")},
            "source": f["source"], "status": f["status"], "year": meta.get("year", "-"), "scope": meta.get("scope", "-")}


def lifecycle(res, years=30, level="bau", custom=None):
    """분석기간 생애주기 탄소. 반환 dict (t = tCO2e)
    내재탄소는 벤치마크의 기준 수명(60년) 전체값을 그대로 계상한다(분석기간이 짧아도 건설 단계 배출이 대부분이므로 안분하지 않음)."""
    gfa = res["geo"]["gfa"]
    op = operational(res)
    inten, info = embodied_intensity(res["use"], level, custom)
    emb_t = inten * gfa / 1000.0
    op_t = op["total_t"] * years
    tot = op_t + emb_t
    return {"years": years, "gfa": gfa, "operational_annual_t": op["total_t"], "operational_t": op_t, "embodied_t": emb_t, "total_t": tot,
            "embodied_kg_m2": inten, "operational_kg_m2_yr": op["total_t"] * 1000.0 / gfa, "total_kg_m2": tot * 1000.0 / gfa,
            "embodied_share": emb_t / tot if tot > 0 else None, "op": op, "embodied_info": info,
            "notes": ["운영탄소는 현재 배출계수를 분석기간 내내 고정해 계산했습니다(전력 탈탄소화 전망 미반영).",
                      "내재탄소는 자재 물량 계산이 아닌 건물 유형별 벤치마크 추정값입니다. 설계 대안의 추가 자재에 따른 내재탄소 증감은 포함하지 않습니다.",
                      "공식 탄소 인증·MPG(네덜란드)·G-SEED 전과정평가 결과가 아닙니다."]}
