"""저탄소 자재·CBAM 비교기 (스크리닝용, Streamlit 의존 없음).

산식
  내재탄소 A1-A3 = Σ 수량 × 원단위(kgCO2e/단위) / 1000  [tCO2e]
  운송 A4        = 레미콘 ㎥ × km × 계수 + 철강·시멘트 t × km × 계수
  운반시간(분)   = 편도 km / 속도 × 60,  한계(기본 90분) 초과 시 경고
  자재비         = Σ 수량 × 단가
  탄소 1t 감축비용 = (대안 비용 - 기준 비용) / (기준 탄소 - 대안 탄소)   (감축이 0 이하이면 None)
  탄소가격 노출   = 총 내재탄소(tCO2e) × K-ETS 가격
  CBAM 노출      = max(0, 내재배출 - 벤치마크×물량×무상할당비중) × max(0, EU가격 - 기납부가격) × 수입비중
기준안 = 품목별 첫 번째 대안. 값은 data/materials_defaults.json 의 편집 가능한 예시이며 자문이 아니다.
"""
import copy

from . import db


def defaults():
    return db.load("materials_defaults.json")


def default_inputs():
    d = defaults()
    t, cp, cb = d["transport"], d["carbon_price"], d["cbam"]
    return {
        "boq": {it["id"]: 0.0 for it in d["items"]},
        "items": d["items"],
        "selection": default_package(d["items"]),
        "concrete_km": t["concrete_km"], "steel_km": t["steel_km"], "speed_kmh": t["speed_kmh"], "limit_min": t["limit_min"],
        "concrete_factor": t["concrete_kg_per_m3_km"], "steel_factor": t["steel_kg_per_t_km"],
        "kets": cp["kets_krw_per_t"], "eu_eur": cp["eu_eur_per_t"], "fx": cp["fx_krw_per_eur"],
        "free_share": cb["free_share"], "import_share": cb["import_share"], "origin_paid": cb["origin_paid_krw_per_t"],
    }


def default_package(items):
    """품목별 감축량이 가장 큰 현재 공급 가능 대안(future 제외)."""
    sel = {}
    for it in items:
        ok = [a for a in it["alternatives"] if not a.get("future")]
        sel[it["id"]] = min(ok, key=lambda a: a["kg_per_unit"])["id"]
    return sel


def quickfill(gfa, kind, d=None):
    """연면적 × 대표 원단위 → 물량표 dict(품목ID → 수량)."""
    d = d or defaults()
    q = d["quickfill"][kind]["qty_per_m2"]
    return {k: float(gfa) * v for k, v in q.items()}


def apply_alt_rows(items, rows):
    """편집된 평면 표(rows: item_id, alt_id, kg_per_unit, unit_cost, name, note) → items 갱신 사본."""
    out = copy.deepcopy(items)
    idx = {(it["id"], a["id"]): a for it in out for a in it["alternatives"]}
    for r in rows:
        a = idx.get((r["item_id"], r["alt_id"]))
        if a is None:
            continue
        a["name"] = r.get("name", a["name"])
        a["kg_per_unit"] = float(r["kg_per_unit"])
        a["unit_cost"] = float(r["unit_cost"])
        a["note"] = r.get("note", a.get("note", ""))
    return out


def alt_rows(items):
    return [{"item_id": it["id"], "품목": it["name"], "alt_id": a["id"], "name": a["name"], "kg_per_unit": a["kg_per_unit"],
             "unit_cost": a["unit_cost"], "note": a.get("note", "")} for it in items for a in it["alternatives"]]


def transport_minutes(km, speed_kmh):
    return km / speed_kmh * 60.0 if speed_kmh > 0 else float("inf")


def transport_warning(km, speed_kmh, limit_min=90):
    """편도 운반시간이 한계를 넘으면 경고 문구, 아니면 None."""
    m = transport_minutes(km, speed_kmh)
    if m > limit_min:
        return (f"레미콘 편도 운반시간 약 {m:,.0f}분이 {limit_min}분 한계를 넘습니다(거리 {km:,.0f}km, 평균 {speed_kmh:,.0f}km/h). "
                "지연제·가까운 공장·현장 믹싱 등을 검토하세요.")
    return None


def cbam_exposure(emb_t, benchmark_t_per_t, qty_t, free_share, eu_price_krw, origin_paid_krw=0.0, import_share=1.0):
    """CBAM 노출액(원). emb_t: 내재배출 tCO2e, qty_t: 제품 물량 t."""
    free_t = benchmark_t_per_t * qty_t * free_share
    taxable = max(0.0, emb_t - free_t)
    price = max(0.0, eu_price_krw - origin_paid_krw)
    return taxable * price * import_share


def abatement_cost(d_cost, d_carbon_t):
    """탄소 1t 감축비용(원/tCO2e). d_cost = 대안-기준 비용, d_carbon_t = 기준-대안 탄소(감축량>0)."""
    if d_carbon_t is None or d_carbon_t <= 1e-12:
        return None
    return d_cost / d_carbon_t


def _alt(item, alt_id):
    for a in item["alternatives"]:
        if a["id"] == alt_id:
            return a
    return item["alternatives"][0]


def scenario(inp, selection):
    """선택(품목ID → 대안ID)에 대한 총 내재탄소·비용·탄소가격·CBAM 노출."""
    kets = inp["kets"]
    eu_krw = inp["eu_eur"] * inp["fx"]
    a13 = a4 = cost = cbam = 0.0
    lines = []
    for it in inp["items"]:
        q = float(inp["boq"].get(it["id"], 0) or 0)
        if q <= 0:
            continue
        a = _alt(it, selection.get(it["id"]))
        e_t = q * a["kg_per_unit"] / 1000.0
        if it["unit"] == "㎥":
            t_kg = q * inp["concrete_km"] * inp["concrete_factor"]
        elif it["unit"] == "t":
            t_kg = q * inp["steel_km"] * inp["steel_factor"]
        else:
            t_kg = 0.0
        c = q * a["unit_cost"]
        cb = 0.0
        if it.get("cbam"):
            cb = cbam_exposure(e_t, it.get("benchmark_t_per_t", 0.0), q, inp["free_share"], eu_krw, inp["origin_paid"], inp["import_share"])
        a13 += e_t
        a4 += t_kg / 1000.0
        cost += c
        cbam += cb
        lines.append({"item_id": it["id"], "품목": it["name"], "대안": a["name"], "수량": q, "단위": it["unit"],
                      "A1-A3(tCO2e)": e_t, "A4(tCO2e)": t_kg / 1000.0, "자재비(원)": c, "CBAM노출(원)": cb})
    tot = a13 + a4
    return {"a13_t": a13, "a4_t": a4, "total_t": tot, "cost": cost, "carbon_price_cost": a13 * kets + a4 * kets,
            "cbam": cbam, "lines": lines}


def evaluate(inp, package=None):
    """기준안·품목별 단일 교체안·사용자 패키지를 비교. 반환: dict(base, rows, package, ranking, warning)"""
    items = inp["items"]
    base_sel = {it["id"]: it["alternatives"][0]["id"] for it in items}
    base = scenario(inp, base_sel)

    def row(label, item, alt, s):
        d_c = s["cost"] - base["cost"]
        d_t = base["total_t"] - s["total_t"]
        return {"시나리오": label, "품목": item, "대안": alt, "총 내재탄소(tCO2e)": s["total_t"], "A1-A3(tCO2e)": s["a13_t"],
                "A4 운송(tCO2e)": s["a4_t"], "총 자재비(원)": s["cost"], "추가비용(원)": d_c, "탄소감축(tCO2e)": d_t,
                "감축률(%)": d_t / base["total_t"] * 100 if base["total_t"] > 0 else 0.0,
                "탄소 1t 감축비용(원/tCO2e)": abatement_cost(d_c, d_t),
                "탄소가격 노출(원)": s["carbon_price_cost"], "CBAM 노출(원)": s["cbam"],
                "비용+탄소가격+CBAM(원)": s["cost"] + s["carbon_price_cost"] + s["cbam"]}

    rows = [row("기준안", "-", "품목별 첫 대안", base)]
    for it in items:
        if float(inp["boq"].get(it["id"], 0) or 0) <= 0:
            continue
        for a in it["alternatives"][1:]:
            sel = dict(base_sel, **{it["id"]: a["id"]})
            rows.append(row(f"{it['name']} → {a['name']}", it["name"], a["name"], scenario(inp, sel)))
    pkg_sel = package or inp.get("selection") or default_package(items)
    pkg = scenario(inp, pkg_sel)
    prow = row("선택 패키지", "전체", ", ".join(f"{it['name']}:{_alt(it, pkg_sel.get(it['id']))['name']}" for it in items
                                           if float(inp["boq"].get(it["id"], 0) or 0) > 0), pkg)
    rows.append(prow)
    ranking = sorted([r for r in rows[1:-1] if r["탄소 1t 감축비용(원/tCO2e)"] is not None], key=lambda r: r["탄소 1t 감축비용(원/tCO2e)"])
    warn = transport_warning(inp["concrete_km"], inp["speed_kmh"], inp["limit_min"]) if any(
        float(inp["boq"].get(i["id"], 0) or 0) > 0 and i["unit"] == "㎥" for i in items) else None
    return {"base": base, "rows": rows, "package": prow, "ranking": ranking, "warning": warn,
            "package_lines": pkg["lines"], "base_lines": base["lines"]}
