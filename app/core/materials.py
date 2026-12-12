"""저탄소 자재·CBAM 비교기 (스크리닝용, Streamlit 의존 없음). v4.4

산식
  내재탄소 A1-A3 = Σ 수량 × 원단위(kgCO2e/단위) / 1000  [tCO2e]
  운송 A4        = 레미콘 ㎥ × km × 계수 + 철강·시멘트 t × km × 계수
  운반시간(분)   = 편도 km / 속도 × 60 (+ 현장 대기·배출시간),  한계(기본 90분) 초과 시 경고
  자재비         = Σ 수량 × 단가
  탄소 1t 감축비용 = (대안 비용 - 기준 비용) / (기준 탄소 - 대안 탄소)   (감축이 0 이하이면 None)
  (a) 국내 K-ETS 비용 전가 = 내재탄소 A1-A3 × K-ETS 가격 × 전가율   (국내 프로젝트용 추정, 상한)
  (b) EU 수출 CBAM 비용   = max(0, 내재배출 - 벤치마크×물량×무상할당비중) × max(0, EU가격 - 기납부가격) × EU 수출비중
      ※ 국내 건설 자체는 CBAM 대상이 아니다. (b)는 철강·시멘트를 EU로 수출하는 경우만 해당하며 프로젝트 합계에 넣지 않는다.
기준안 = 품목별 첫 번째 대안. 값은 data/materials_defaults.json 의 출처 표기 값(또는 예시)이며 자문이 아니다.
"""
import copy
import re

from . import db


def defaults():
    return db.load("materials_defaults.json")


def default_inputs():
    d = defaults()
    t, cp, cb, ke = d["transport"], d["carbon_price"], d["cbam"], d["k_ets"]
    return {
        "boq": {it["id"]: 0.0 for it in d["items"]},
        "items": d["items"],
        "selection": default_package(d["items"]),
        "concrete_km": t["concrete_km"], "steel_km": t["steel_km"], "speed_kmh": t["speed_kmh"], "limit_min": t["limit_min"],
        "onsite_min": t.get("onsite_min", 0.0),
        "concrete_factor": t["concrete_kg_per_m3_km"], "steel_factor": t["steel_kg_per_t_km"],
        "kets": cp["kets_krw_per_t"], "eu_eur": cp["eu_eur_per_t"], "fx": cp["fx_krw_per_eur"],
        "pass_through": ke["pass_through"],
        "cbam_year": cb["year"], "free_share": free_share_for_year(cb["year"], d),
        "export_share": cb["export_share"], "origin_paid": cb["origin_paid_krw_per_t"],
    }


def free_share_for_year(year, d=None):
    """CBAM 무상할당 잔존 비중(연도 선택). 범위 밖 연도는 가장 가까운 연도 값."""
    d = d or defaults()
    tab = {int(k): float(v) for k, v in d["cbam"]["free_share_by_year"].items()}
    y = min(max(int(year), min(tab)), max(tab))
    return tab[y]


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


def transport_minutes(km, speed_kmh, onsite_min=0.0):
    return km / speed_kmh * 60.0 + onsite_min if speed_kmh > 0 else float("inf")


def transport_warning(km, speed_kmh, limit_min=90, onsite_min=0.0):
    """편도 운반시간(+현장 대기·배출)이 한계를 넘으면 경고 문구, 아니면 None.
    KS F 4009: 비비기 시작 후 1.5시간(90분) 이내 배출. KCS 14 20 10: 외기 25℃ 이상 90분, 미만 120분(타설 완료까지)."""
    m = transport_minutes(km, speed_kmh, onsite_min)
    if m > limit_min:
        return (f"레미콘 편도 운반시간 약 {m:,.0f}분(대기 {onsite_min:,.0f}분 포함)이 {limit_min:g}분 한계를 넘습니다"
                f"(거리 {km:,.0f}km, 평균 {speed_kmh:,.0f}km/h). KS F 4009는 비비기 후 90분 이내 배출을 요구합니다. "
                "지연제·가까운 공장·현장 믹싱 등을 검토하세요.")
    return None


def cbam_exposure(emb_t, benchmark_t_per_t, qty_t, free_share, eu_price_krw, origin_paid_krw=0.0, export_share=1.0):
    """EU 수출 시 CBAM 비용(원). emb_t: 내재배출 tCO2e, qty_t: 제품 물량 t. export_share: EU 수출 비중."""
    free_t = benchmark_t_per_t * qty_t * free_share
    taxable = max(0.0, emb_t - free_t)
    price = max(0.0, eu_price_krw - origin_paid_krw)
    return taxable * price * export_share


def kets_passthrough(a13_t, kets_krw, pass_through=1.0):
    """국내 K-ETS 비용 전가 추정(원) = 내재탄소 A1-A3 × K-ETS 가격 × 전가율."""
    return a13_t * kets_krw * pass_through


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
    """선택(품목ID → 대안ID)에 대한 총 내재탄소·비용·K-ETS 전가·EU수출 CBAM(참고)."""
    kets = inp["kets"]
    eu_krw = inp["eu_eur"] * inp["fx"]
    exp_share = inp.get("export_share", inp.get("import_share", 1.0))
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
            cb = cbam_exposure(e_t, it.get("benchmark_t_per_t", 0.0), q, inp["free_share"], eu_krw, inp["origin_paid"], exp_share)
        a13 += e_t
        a4 += t_kg / 1000.0
        cost += c
        cbam += cb
        lines.append({"item_id": it["id"], "품목": it["name"], "대안": a["name"], "수량": q, "단위": it["unit"],
                      "A1-A3(tCO2e)": e_t, "A4(tCO2e)": t_kg / 1000.0, "자재비(원)": c, "CBAM노출(원)": cb})
    tot = a13 + a4
    return {"a13_t": a13, "a4_t": a4, "total_t": tot, "cost": cost,
            "carbon_price_cost": kets_passthrough(a13, kets, inp.get("pass_through", 1.0)),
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
                "K-ETS 전가 추정(원)": s["carbon_price_cost"], "EU수출 CBAM(원, 참고)": s["cbam"],
                "비용+K-ETS 전가(원)": s["cost"] + s["carbon_price_cost"]}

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
    warn = transport_warning(inp["concrete_km"], inp["speed_kmh"], inp["limit_min"], inp.get("onsite_min", 0.0)) if any(
        float(inp["boq"].get(i["id"], 0) or 0) > 0 and i["unit"] == "㎥" for i in items) else None
    return {"base": base, "rows": rows, "package": prow, "ranking": ranking, "warning": warn,
            "package_lines": pkg["lines"], "base_lines": base["lines"]}


# ---------------------------------------------------------------- 불확실성 (v4.4)
def _scaled(inp, ef_dir=0, cost_dir=0, transport=1.0, kets=None):
    """원단위·단가를 대안별 ef_pct/cost_pct 만큼 (+1: 높게, -1: 낮게) 바꾼 사본. 운송계수 배율, K-ETS 가격 교체."""
    q = copy.deepcopy(inp)
    for it in q["items"]:
        for a in it["alternatives"]:
            a["kg_per_unit"] *= 1 + ef_dir * a.get("ef_pct", 0.2)
            a["unit_cost"] *= 1 + cost_dir * a.get("cost_pct", 0.1)
    q["concrete_factor"] *= transport
    q["steel_factor"] *= transport
    if kets is not None:
        q["kets"] = kets
    return q

def sensitivity(inp, package=None, d=None):
    """한 번에 한 변수씩 low/high로 바꾼 패키지 결과 범위표(OAT).
    반환: list of dict(변수, 낮음/높음 설명, 패키지 탄소(low/high), 감축률, 탄소 1t 감축비용, 추가비용)."""
    d = d or defaults()
    tr = d["uncertainty"]["transport_factor_range"]
    cp = d["carbon_price"]
    base = evaluate(inp, package)["package"]
    cases = [
        ("원단위(EF) ±", dict(ef_dir=-1), dict(ef_dir=+1)),
        ("단가 ±", dict(cost_dir=-1), dict(cost_dir=+1)),
        ("운송계수(×0.5~1.5)", dict(transport=tr[0]), dict(transport=tr[1])),
        ("K-ETS 가격(low~high)", dict(kets=cp.get("kets_low", inp["kets"] * 0.5)), dict(kets=cp.get("kets_high", inp["kets"] * 1.5))),
    ]
    out = []
    for name, lo, hi in cases:
        r = []
        for kw in (lo, hi):
            q = _scaled(inp, **kw)
            r.append(evaluate(q, package)["package"])
        out.append({"변수": name,
                    "내재탄소 낮음": r[0]["총 내재탄소(tCO2e)"], "내재탄소 높음": r[1]["총 내재탄소(tCO2e)"],
                    "감축률 낮음(%)": r[0]["감축률(%)"], "감축률 높음(%)": r[1]["감축률(%)"],
                    "추가비용 낮음(원)": r[0]["추가비용(원)"], "추가비용 높음(원)": r[1]["추가비용(원)"],
                    "1t 감축비용 낮음": r[0]["탄소 1t 감축비용(원/tCO2e)"], "1t 감축비용 높음": r[1]["탄소 1t 감축비용(원/tCO2e)"],
                    "K-ETS 전가 낮음(원)": r[0]["K-ETS 전가 추정(원)"], "K-ETS 전가 높음(원)": r[1]["K-ETS 전가 추정(원)"]})
    return {"base": base, "rows": out}


def monte_carlo_ranking(inp, package=None, d=None):
    """원단위·단가(대안별 ±%)·K-ETS 가격(low~high)을 균등분포로 섞어 감축비용 순위 범위를 구한다.
    반환: rows(시나리오별 P10/P50/P90, 순위 최소·최대, K-ETS 가격보다 싼 비율), pkg(패키지 감축비용 P10/50/90)."""
    import numpy as np
    d = d or defaults()
    u = d["uncertainty"]
    cp = d["carbon_price"]
    rng = np.random.default_rng(u["seed"])
    lo_k, hi_k = cp.get("kets_low", inp["kets"] * 0.5), cp.get("kets_high", inp["kets"] * 1.5)
    labels, samples, ranks, cheaper, pkg_mac, pkg_red = None, {}, {}, {}, [], []
    n_ok = 0
    for _ in range(int(u["n_mc"])):
        q = copy.deepcopy(inp)
        for it in q["items"]:
            for a in it["alternatives"]:
                a["kg_per_unit"] *= rng.uniform(1 - a.get("ef_pct", 0.2), 1 + a.get("ef_pct", 0.2))
                a["unit_cost"] *= rng.uniform(1 - a.get("cost_pct", 0.1), 1 + a.get("cost_pct", 0.1))
        kets = rng.uniform(lo_k, hi_k)
        q["kets"] = kets
        R = evaluate(q, package)
        singles = [r for r in R["rows"][1:-1]]
        order = sorted([r for r in singles if r["탄소 1t 감축비용(원/tCO2e)"] is not None],
                       key=lambda r: r["탄소 1t 감축비용(원/tCO2e)"])
        labels = [r["시나리오"] for r in singles]
        for k, r in enumerate(order, 1):
            ranks.setdefault(r["시나리오"], []).append(k)
        for r in singles:
            m = r["탄소 1t 감축비용(원/tCO2e)"]
            samples.setdefault(r["시나리오"], []).append(m if m is not None else np.nan)
            cheaper.setdefault(r["시나리오"], []).append(1.0 if (m is not None and m < kets) else 0.0)
        pm = R["package"]["탄소 1t 감축비용(원/tCO2e)"]
        pkg_mac.append(np.nan if pm is None else pm)
        pkg_red.append(R["package"]["감축률(%)"])
        n_ok += 1
    rows = []
    for lab in labels or []:
        s = np.array(samples[lab], dtype=float)
        ok = s[~np.isnan(s)]
        rk = ranks.get(lab, [])
        rows.append({"시나리오": lab,
                     "P10": float(np.percentile(ok, 10)) if len(ok) else None,
                     "P50": float(np.percentile(ok, 50)) if len(ok) else None,
                     "P90": float(np.percentile(ok, 90)) if len(ok) else None,
                     "순위 최소": int(min(rk)) if rk else None, "순위 최대": int(max(rk)) if rk else None,
                     "K-ETS보다 저렴한 비율(%)": float(np.mean(cheaper[lab]) * 100)})
    rows.sort(key=lambda r: (r["P50"] is None, r["P50"] if r["P50"] is not None else 0))
    pm = np.array(pkg_mac, dtype=float)
    pmo = pm[~np.isnan(pm)]
    return {"n": n_ok, "rows": rows,
            "pkg_mac": [float(np.percentile(pmo, p)) for p in (10, 50, 90)] if len(pmo) else None,
            "pkg_reduction_pct": [float(np.percentile(pkg_red, p)) for p in (10, 50, 90)]}


# ---------------------------------------------------------------- BOQ 가져오기 (v4.4)
_UNIT_NORM = {"m3": "㎥", "m³": "㎥", "㎥": "㎥", "루베": "㎥", "cum": "㎥", "m2": "㎡", "m²": "㎡", "㎡": "㎡", "t": "t", "ton": "t",
              "tons": "t", "톤": "t", "kg": "kg", "㎏": "kg"}


def _num(v):
    """'1,234.5', '12.5 m³', 숫자 → float. 실패 시 None."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return None if v != v else float(v)
    m = re.search(r"-?\d[\d,]*\.?\d*", str(v))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _norm_unit(u):
    return _UNIT_NORM.get(str(u or "").strip().lower().replace(" ", ""), str(u or "").strip())


def read_boq_file(src, name=None):
    """CSV/XLSX(경로 또는 file-like) → DataFrame. CSV는 utf-8-sig → cp949 순서로 시도."""
    import io
    import pandas as pd
    nm = (name or getattr(src, "name", None) or (src if isinstance(src, str) else "")).lower()
    if nm.endswith((".xlsx", ".xlsm", ".xls")):
        return pd.read_excel(src)
    raw = src.read() if hasattr(src, "read") else open(src, "rb").read()
    for enc in ("utf-8-sig", "cp949", "utf-16"):
        try:
            return pd.read_csv(io.StringIO(raw.decode(enc)), sep=None, engine="python")
        except Exception:
            continue
    raise ValueError("CSV 인코딩/구분자를 읽지 못했습니다.")


def detect_boq_format(df):
    cols = [str(c).strip().lower() for c in df.columns]
    if any("material: name" in c or "material:name" in c or c in ("material name", "재료: 이름", "재료: 이름") for c in cols):
        return "revit"
    if any(c in ("품명", "품목", "공종", "명칭") for c in cols):
        return "generic"
    return "unknown"


def _find_col(df, *cands, contains=False):
    for c in df.columns:
        lc = str(c).strip().lower()
        for k in cands:
            if (k in lc) if contains else (lc == k):
                return c
    return None


def map_keyword(text, d=None):
    """품명·규격·재료명 → 품목 ID(rmc/rebar/section/formwork/cement) 또는 None. 철근을 형강('steel')보다 먼저 검사."""
    d = d or defaults()
    kw = d["boq"]["keywords"]
    t = str(text or "").lower()
    for key in ("rebar", "formwork", "rmc", "cement", "section"):
        if any(k in t for k in kw[key]):
            return key
    return None


def concrete_item_from_text(text, items=None):
    """레미콘 규격 텍스트('25-24-150', 'C30', 'fck=27')에서 강도를 읽어 rmc24/rmc30/rmc40으로 구분. 강도 미상은 (rmc24, False)."""
    t = str(text or "")
    mpa = None
    m = re.search(r"\b\d{2}\s*[-–]\s*(\d{2})\s*[-–]\s*\d{2,3}\b", t)
    if m:
        mpa = float(m.group(1))
    else:
        m = re.search(r"(?:\bC|fck\s*=?\s*|\b)(\d{2})\s*(?:MPa|mpa)", t) or re.search(r"\bC(\d{2})\b", t, re.I) or re.search(r"fck\s*=?\s*(\d{2})", t, re.I)
        if m:
            mpa = float(m.group(1))
    if mpa is None:
        return "rmc24", False
    return ("rmc24" if mpa <= 27 else "rmc30" if mpa <= 35 else "rmc40"), True


def parse_boq(df, d=None):
    """BOQ DataFrame → dict(format, mapped[행], unmapped[행], qty{품목ID: 수량}).
    mapped/unmapped 행: {row, 원본명, 규격, 단위, 수량, item_id, 비고}. 변환 후 단위는 품목 단위(㎥/t/㎡)."""
    d = d or defaults()
    fmt = detect_boq_format(df)
    dens = d["boq"]["steel_density_t_per_m3"]
    items = {it["id"]: it for it in d["items"]}
    mapped, unmapped = [], []
    if fmt == "revit":
        c_name = _find_col(df, "material: name", "material:name", "material name", "재료: 이름")
        c_vol = _find_col(df, "material: volume", "재료: 체적", "재료: 부피", contains=True) or _find_col(df, "volume", contains=True)
        c_area = _find_col(df, "material: area", "재료: 면적", contains=True) or _find_col(df, "area", contains=True)
        for i, r in df.iterrows():
            name = r.get(c_name)
            if name is None or str(name).strip() == "" or str(name) == "nan":
                continue
            vol, area = _num(r.get(c_vol)) if c_vol else None, _num(r.get(c_area)) if c_area else None
            key = map_keyword(name, d)
            row = {"row": int(i), "원본명": str(name), "규격": "", "단위": "", "수량": None, "item_id": None, "비고": ""}
            if key is None:
                row["수량"] = vol if vol is not None else area
                row["단위"] = "㎥" if vol is not None else "㎡"
                unmapped.append(row)
                continue
            if key == "rmc":
                key, known = concrete_item_from_text(name)
                row["비고"] = "" if known else "강도 미상 → 24MPa 가정"
                q, u = vol, "㎥"
            elif key in ("rebar", "section", "cement"):
                q, u = (vol * dens if vol is not None else None), "t"
                row["비고"] = f"체적×{dens} t/㎥"
                if key == "cement":
                    row["비고"] = "체적×밀도 미적용: 시멘트는 t 직접 입력 권장"
                    q = None
            else:
                q, u = area, "㎡"
            if q is None:
                row["비고"] += " 수량 없음"
                unmapped.append(row)
                continue
            row.update(수량=q, 단위=u, item_id=key)
            mapped.append(row)
    elif fmt == "generic":
        c_name = _find_col(df, "품명", "품목", "공종", "명칭")
        c_spec = _find_col(df, "규격", "사양", "spec")
        c_unit = _find_col(df, "단위", "unit")
        c_qty = _find_col(df, "수량", "물량", "qty")
        for i, r in df.iterrows():
            name = r.get(c_name)
            if name is None or str(name).strip() in ("", "nan"):
                continue
            spec = "" if c_spec is None or str(r.get(c_spec)) == "nan" else str(r.get(c_spec))
            unit = _norm_unit(r.get(c_unit)) if c_unit else ""
            qty = _num(r.get(c_qty)) if c_qty else None
            text = f"{name} {spec}"
            key = map_keyword(text, d)
            row = {"row": int(i), "원본명": str(name), "규격": spec, "단위": unit, "수량": qty, "item_id": None, "비고": ""}
            if key is None or qty is None:
                row["비고"] = "수량 없음" if key else ""
                unmapped.append(row)
                continue
            if key == "rmc":
                key, known = concrete_item_from_text(text)
                row["비고"] = "" if known else "강도 미상 → 24MPa 가정"
            tgt = items[key]["unit"]
            q = _convert(qty, unit, tgt)
            if q is None:
                row["비고"] += f" 단위({unit}→{tgt}) 변환 불가"
                unmapped.append(row)
                continue
            if unit != tgt:
                row["비고"] += f" {unit}→{tgt} 환산"
            row.update(수량=q, 단위=tgt, item_id=key)
            mapped.append(row)
    return {"format": fmt, "mapped": mapped, "unmapped": unmapped, "qty": sum_qty(mapped)}


def _convert(qty, unit, target):
    if unit == target:
        return qty
    if unit == "kg" and target == "t":
        return qty / 1000.0
    if unit == "t" and target == "kg":
        return qty * 1000.0
    return None


def sum_qty(rows):
    out = {}
    for r in rows:
        if r.get("item_id") and r.get("수량") is not None:
            out[r["item_id"]] = out.get(r["item_id"], 0.0) + float(r["수량"])
    return out


def assign_unmapped(unmapped, assignment, d=None):
    """매핑 안 된 행에 사용자가 지정한 품목ID({row: item_id})를 적용해 수량 dict 반환(단위 변환 포함, 단위가 다르면 제외)."""
    d = d or defaults()
    items = {it["id"]: it for it in d["items"]}
    dens = d["boq"]["steel_density_t_per_m3"]
    out = {}
    for r in unmapped:
        k = assignment.get(r["row"])
        if not k or k not in items or r.get("수량") is None:
            continue
        tgt = items[k]["unit"]
        q = _convert(r["수량"], r["단위"], tgt)
        if q is None and r["단위"] == "㎥" and tgt == "t" and k != "cement":
            q = r["수량"] * dens
        if q is not None:
            out[k] = out.get(k, 0.0) + q
    return out
