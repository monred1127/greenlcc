"""저탄소 자재·CBAM 비교기 (스크리닝용, Streamlit 의존 없음). v4.6

산식
  내재탄소 A1-A3 = Σ 수량 × 원단위(kgCO2e/단위) / 1000  [tCO2e]
  운송 A4        = (레미콘 ㎥ × km × 계수 + 철강·시멘트 t × km × 계수) / 1000  [tCO2e]
  운반시간(분)   = 편도 km / 속도 × 60 (+ 현장 대기·배출시간),  한계(기본 90분) 초과 시 경고 (경고 판정에만 쓰는 참고용)
  자재비         = Σ 수량 × 단가
  탄소 1t 감축비용 = (대안 비용 - 기준 비용) / (기준 탄소 - 대안 탄소)   (감축이 0 이하·부동소수 잡음이면 None)
  입력 정리: 빈칸·NaN·inf·비수치는 JSON 기본값, 음수는 0, 비율은 0~1 (scenario 가 한 번만 정리)
  (a) 국내 K-ETS 비용 전가 = 내재탄소 A1-A3 × K-ETS 가격 × 전가율   (국내 프로젝트용 추정, 상한)
  (b) EU 수출 CBAM 비용   = max(0, 내재배출 - 벤치마크×물량×무상할당비중) × max(0, EU가격 - 기납부가격) × EU 수출비중
      ※ 국내 건설 자체는 CBAM 대상이 아니다. (b)는 철강·시멘트를 EU로 수출하는 경우만 해당하며 프로젝트 합계에 넣지 않는다.
기준안 = 품목별 첫 번째 대안. 값은 data/materials_defaults.json 의 출처 표기 값(또는 예시)이며 자문이 아니다.
"""
import copy
import functools
import math
import re
import types
import unicodedata
import warnings

from . import db


def _flatten(obj):
    """JSON 의 g_* 묶음(숫자 + 그 숫자에 공통인 'source')을 한 단계 위로 펼친다. 출처는 묶음 단위로 적고, 코드는 예전과 같은 평평한 모양을 쓴다."""
    if isinstance(obj, list):
        return [_flatten(v) for v in obj]
    if not isinstance(obj, dict):
        return obj
    out = {}
    for k, v in obj.items():
        if k.startswith("g_") and isinstance(v, dict):
            out.update({kk: _flatten(vv) for kk, vv in v.items() if kk != "source"})
        else:
            out[k] = _flatten(v)
    return out


def defaults():
    return _flatten(db.load("materials_defaults.json"))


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
    """CBAM 무상할당 잔존 비중(연도 선택). 범위 밖 연도는 가장 가까운 연도 값, 표에 없는(소수·결측) 연도는 인접 연도 선형 보간."""
    d = d or defaults()
    tab = sorted((int(k), float(v)) for k, v in d["cbam"]["free_share_by_year"].items())
    ys = [k for k, _ in tab]
    if year is None or year != year:
        year = d["cbam"]["year"]
    y = min(max(float(year), ys[0]), ys[-1])
    for (y0, v0), (y1, v1) in zip(tab, tab[1:]):
        if y0 <= y <= y1:
            return v0 if y1 == y0 else v0 + (v1 - v0) * (y - y0) / (y1 - y0)
    return tab[-1][1]


def default_package(items):
    """품목별 감축량이 가장 큰 현재 공급 가능 대안(future 제외)."""
    sel = {}
    for it in items:
        ok = [a for a in it["alternatives"] if not a.get("future")] or it["alternatives"]
        sel[it["id"]] = min(ok, key=lambda a: a["kg_per_unit"])["id"]
    return sel


def quickfill(gfa, kind, d=None):
    """연면적 × 대표 원단위 → 물량표 dict(품목ID → 수량)."""
    d = d or defaults()
    q = d["quickfill"][kind]["qty_per_m2"]
    g = min(max(0.0, _num(gfa) or 0.0), 1e12)
    return {k: g * v for k, v in q.items()}


def apply_alt_rows(items, rows):
    """편집된 평면 표(rows: item_id, alt_id, kg_per_unit, unit_cost, name, note) → items 갱신 사본."""
    out = copy.deepcopy(items)
    idx = {(it["id"], a["id"]): a for it in out for a in it["alternatives"]}
    for r in rows:
        a = idx.get((r["item_id"], r["alt_id"]))
        if a is None:
            continue
        nm = r.get("name")
        if isinstance(nm, str) and nm.strip():
            a["name"] = nm
        for key in ("kg_per_unit", "unit_cost"):        # 빈칸(NaN)·음수·비수치는 기존 값 유지
            v = _num(r.get(key))
            if v is not None and v >= 0:
                a[key] = v
        nt = r.get("note")
        a["note"] = nt if isinstance(nt, str) else a.get("note", "")
    return out


def alt_rows(items):
    return [{"item_id": it["id"], "품목": it["name"], "alt_id": a["id"], "name": a["name"], "kg_per_unit": a["kg_per_unit"],
             "unit_cost": a["unit_cost"], "note": a.get("note", "")} for it in items for a in it["alternatives"]]


@functools.lru_cache(maxsize=1)
def _pct_defaults():
    """대안에 ef_pct/cost_pct 가 없을 때 쓰는 ± 불확실성 비율(JSON uncertainty.default_*), (원단위, 단가)."""
    u = defaults()["uncertainty"]
    return float(u["default_ef_pct"]), float(u["default_cost_pct"])


def _pos(v, default=0.0, hi=1e12):
    """스칼라 입력 정리: 빈칸·NaN·inf·비수치는 default, 음수는 0, hi 초과는 hi로 제한(오버플로로 inf가 생기는 것 방지)."""
    if v.__class__ is float and 0.0 <= v <= hi:                # 빠른 경로(NaN 은 비교가 거짓이라 아래로 간다)
        return v
    f = _num(v)
    if f is None:
        return default
    return min(max(f, 0.0), hi)


@functools.lru_cache(maxsize=1)
def _fallback():
    """잘못된 스칼라 입력(빈칸·NaN)에 쓰는 기본값 = JSON 기본 입력(읽기 전용)."""
    return types.MappingProxyType({k: v for k, v in default_inputs().items() if isinstance(v, (int, float)) and not isinstance(v, bool)})


def transport_minutes(km, speed_kmh, onsite_min=0.0):
    """편도 운반시간(분) = km / 속도 × 60 + 현장 대기. 속도가 0 이하·비수치면 inf(계산 불가)."""
    km, onsite = _pos(km), _pos(onsite_min)
    sp = _num(speed_kmh)
    return km / sp * 60.0 + onsite if sp is not None and sp > 0 else float("inf")


def transport_warning(km, speed_kmh, limit_min=None, onsite_min=0.0):
    """편도 운반시간(+현장 대기·배출)이 한계를 넘으면 경고 문구, 아니면 None.
    KS F 4009: 비비기 시작 후 1.5시간(90분) 이내 배출. KCS 14 20 10: 외기 25℃ 이상 90분, 미만 120분(타설 완료까지)."""
    m = transport_minutes(km, speed_kmh, onsite_min)
    limit_min = _pos(limit_min, _fallback()["limit_min"])
    if not math.isfinite(m):
        return "레미콘 운반시간을 계산할 수 없습니다(평균 속도가 0 이하). 평균 속도를 입력하세요."
    if m > limit_min:
        return (f"레미콘 편도 운반시간 약 {m:,.0f}분(대기 {_pos(onsite_min):,.0f}분 포함)이 {limit_min:g}분 한계를 넘습니다"
                f"(거리 {_pos(km):,.0f}km, 평균 {_num(speed_kmh):,.0f}km/h). KS F 4009는 비비기 후 90분 이내 배출을 요구합니다. "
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


def abatement_cost(d_cost, d_carbon_t, scale_t=0.0):
    """탄소 1t 감축비용(원/tCO2e). d_cost = 대안-기준 비용, d_carbon_t = 기준-대안 탄소(감축량>0).
    감축량이 부동소수 잡음 수준(절대 1e-12 t, 또는 비교 대상 총량 scale_t 의 1e-9 이하)이면 감축 없음(None)으로 본다."""
    if d_carbon_t is None or not math.isfinite(d_carbon_t) or d_carbon_t <= max(1e-12, 1e-9 * abs(scale_t)):
        return None
    return d_cost / d_carbon_t


def _qty(inp, it):
    """품목 수량(BOQ). 빈칸·NaN·inf·음수·문자열은 0 으로 본다(표에서 셀을 지웠을 때 합계 전체가 NaN이 되는 것 방지)."""
    v = inp["boq"].get(it["id"], 0)
    c = v.__class__
    q = v if (c is int or (c is float and v - v == 0.0)) else _num(v)    # 유한 수는 바로, 그 외(inf·NaN·문자열)는 _num
    return min(q, 1e15) if q is not None and q > 0 else 0.0              # NaN 은 q > 0 이 거짓 → 0


def _alt(item, alt_id):
    for a in item["alternatives"]:
        if a["id"] == alt_id:
            return a
    return item["alternatives"][0]


def _scalars(inp):
    """스칼라 입력을 한 번 정리해 튜플로: (kets, 전가율, EU가격(원), 수출비중, 무상할당비중, 기납부가, 레미콘km, 레미콘계수, 철강km, 철강계수).
    빈칸·NaN·inf·비수치→JSON 기본값, 음수→0, 비율은 0~1."""
    fb = _fallback()
    g = lambda k: _pos(inp.get(k), fb[k])                   # noqa: E731
    return (g("kets"), min(1.0, g("pass_through")), min(g("eu_eur") * g("fx"), 1e15),
            min(1.0, _pos(inp.get("export_share", inp.get("import_share")), fb["export_share"])),
            min(1.0, g("free_share")), g("origin_paid"),
            g("concrete_km"), g("concrete_factor"), g("steel_km"), g("steel_factor"))


_RANGES = {   # 화면 입력칸이 허용하는 범위(min, max); 화면 밖(스크립트·API) 입력을 엄격히 검사할 때 쓴다
    "concrete_km": (0.0, None), "steel_km": (0.0, None), "speed_kmh": (5.0, None), "limit_min": (0.0, None),
    "onsite_min": (0.0, None), "concrete_factor": (0.0, None), "steel_factor": (0.0, None), "kets": (0.0, None),
    "eu_eur": (0.0, None), "fx": (1.0, None), "pass_through": (0.0, 1.0), "export_share": (0.0, 1.0),
    "free_share": (0.0, 1.0), "origin_paid": (0.0, None),
}


def validate_inputs(inp):
    """엄격 검사: 화면 입력칸 범위를 벗어나거나 NaN·inf·비수치인 값, 선택에 없는 대안 ID 면 ValueError.
    화면(page_materials)은 입력칸이 범위를 막고 evaluate 는 잘못된 값을 기본값으로 바꿔 계속 계산하지만, 스크립트·검증용으로는 조용히 바꾸지 않고 알린다."""
    for k, (lo, hi) in _RANGES.items():
        if k not in inp or inp[k] is None:
            continue
        v = inp[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{k}: 유한한 숫자가 아닙니다 ({v!r})")
        if v < lo or (hi is not None and v > hi):
            raise ValueError(f"{k}: 허용 범위 {lo}~{hi if hi is not None else '∞'} 밖입니다 ({v})")
    for k, q in inp.get("boq", {}).items():
        if isinstance(q, bool) or not isinstance(q, (int, float)) or not math.isfinite(q) or q < 0:
            raise ValueError(f"boq[{k}]: 0 이상의 유한한 수량이어야 합니다 ({q!r})")
    sel = inp.get("selection") or {}
    for it in inp["items"]:
        if it["id"] in sel and sel[it["id"]] not in {a["id"] for a in it["alternatives"]}:
            raise ValueError(f"selection[{it['id']}]: 알 수 없는 대안 ID ({sel[it['id']]!r})")
    return inp


def scenario(inp, selection):
    """선택(품목ID → 대안ID)에 대한 총 내재탄소·비용·K-ETS 전가·EU수출 CBAM(참고)."""
    return _scenario(inp, selection, _scalars(inp))


def _scenario(inp, selection, sc):
    kets, pt, eu_krw, exp_share, free_share, origin, c_km, c_f, s_km, s_f = sc
    a13 = a4 = cost = cbam = 0.0
    lines = []
    for it in inp["items"]:
        q = _qty(inp, it)
        if q <= 0:
            continue
        a = _alt(it, selection.get(it["id"]))
        kg_u, cost_u = _pos(a["kg_per_unit"]), _pos(a["unit_cost"])
        e_t = q * kg_u / 1000.0
        if it["unit"] == "㎥":
            t_kg = q * c_km * c_f
        elif it["unit"] == "t":
            t_kg = q * s_km * s_f
        else:
            t_kg = 0.0
        c = q * cost_u
        cb = 0.0
        if it.get("cbam"):
            cb = cbam_exposure(e_t, it.get("benchmark_t_per_t", 0.0), q, free_share, eu_krw, origin, exp_share)
        a13 += e_t
        a4 += t_kg / 1000.0
        cost += c
        cbam += cb
        lines.append({"item_id": it["id"], "품목": it["name"], "대안": a["name"], "수량": q, "단위": it["unit"],
                      "A1-A3(tCO2e)": e_t, "A4(tCO2e)": t_kg / 1000.0, "자재비(원)": c, "CBAM노출(원)": cb})
    tot = a13 + a4
    return {"a13_t": a13, "a4_t": a4, "total_t": tot, "cost": cost,
            "carbon_price_cost": kets_passthrough(a13, kets, pt),
            "cbam": cbam, "lines": lines}


def evaluate(inp, package=None):
    """기준안·품목별 단일 교체안·사용자 패키지를 비교. 반환: dict(base, rows, package, ranking, warning)"""
    items = inp["items"]
    base_sel = {it["id"]: it["alternatives"][0]["id"] for it in items}
    sc = _scalars(inp)
    base = _scenario(inp, base_sel, sc)

    def row(label, item, alt, s):
        d_c = s["cost"] - base["cost"]
        d_t = base["total_t"] - s["total_t"]
        return {"시나리오": label, "품목": item, "대안": alt, "총 내재탄소(tCO2e)": s["total_t"], "A1-A3(tCO2e)": s["a13_t"],
                "A4 운송(tCO2e)": s["a4_t"], "총 자재비(원)": s["cost"], "추가비용(원)": d_c, "탄소감축(tCO2e)": d_t,
                "감축률(%)": d_t / base["total_t"] * 100 if base["total_t"] > 0 else 0.0,
                "탄소 1t 감축비용(원/tCO2e)": abatement_cost(d_c, d_t, base["total_t"]),
                "K-ETS 전가 추정(원)": s["carbon_price_cost"], "EU수출 CBAM(원, 참고)": s["cbam"],
                "비용+K-ETS 전가(원)": s["cost"] + s["carbon_price_cost"]}

    rows = [row("기준안", "-", "품목별 첫 대안", base)]
    for it in items:
        if _qty(inp, it) <= 0:
            continue
        for a in it["alternatives"][1:]:
            sel = dict(base_sel, **{it["id"]: a["id"]})
            rows.append(row(f"{it['name']} → {a['name']}", it["name"], a["name"], _scenario(inp, sel, sc)))
    pkg_sel = package or inp.get("selection") or default_package(items)
    pkg = _scenario(inp, pkg_sel, sc)
    prow = row("선택 패키지", "전체", ", ".join(f"{it['name']}:{_alt(it, pkg_sel.get(it['id']))['name']}" for it in items
                                           if _qty(inp, it) > 0), pkg)
    rows.append(prow)
    ranking = sorted([r for r in rows[1:-1] if r["탄소 1t 감축비용(원/tCO2e)"] is not None], key=lambda r: r["탄소 1t 감축비용(원/tCO2e)"])
    warn = transport_warning(inp["concrete_km"], inp["speed_kmh"], inp["limit_min"], inp.get("onsite_min", 0.0)) if any(
        _qty(inp, i) > 0 and i["unit"] == "㎥" for i in items) else None
    return {"base": base, "rows": rows, "package": prow, "ranking": ranking, "warning": warn,
            "package_lines": pkg["lines"], "base_lines": base["lines"]}


# ---------------------------------------------------------------- 불확실성 (v4.4)
def _copy_inp(inp):
    """원단위·단가만 바꾸는 계산용 얕은 사본(deepcopy보다 ~10배 빠름; 문자열 note 등은 공유)."""
    q = dict(inp)
    q["items"] = [dict(it, alternatives=[dict(a) for a in it["alternatives"]]) for it in inp["items"]]
    return q


def _kets_range(inp, cp):
    """K-ETS 가격 low~high. 현재 입력 가격이 범위 밖이면 범위를 넓혀 입력값을 포함시킨다."""
    k = _pos(inp.get("kets"), _fallback()["kets"])
    return min(cp.get("kets_low", k * 0.5), k), max(cp.get("kets_high", k * 1.5), k)


def _scaled(inp, ef_dir=0, cost_dir=0, transport=1.0, kets=None):
    """원단위·단가를 대안별 ef_pct/cost_pct 만큼 (+1: 높게, -1: 낮게) 바꾼 사본. 운송계수 배율, K-ETS 가격 교체."""
    q = _copy_inp(inp)
    for it in q["items"]:
        for a in it["alternatives"]:
            a["kg_per_unit"] *= max(0.0, 1 + ef_dir * a.get("ef_pct", _pct_defaults()[0]))
            a["unit_cost"] *= max(0.0, 1 + cost_dir * a.get("cost_pct", _pct_defaults()[1]))
    fb = _fallback()
    q["concrete_factor"] = _pos(q.get("concrete_factor"), fb["concrete_factor"]) * transport
    q["steel_factor"] = _pos(q.get("steel_factor"), fb["steel_factor"]) * transport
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
        ("K-ETS 가격(low~high)", dict(kets=_kets_range(inp, cp)[0]), dict(kets=_kets_range(inp, cp)[1])),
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
    lo_k, hi_k = _kets_range(inp, cp)
    labels, samples, ranks, cheaper, pkg_mac, pkg_red = None, {}, {}, {}, [], []
    n_ok = 0
    for _ in range(int(u["n_mc"])):
        q = _copy_inp(inp)
        for it in q["items"]:
            for a in it["alternatives"]:
                ep, cpct = a.get("ef_pct", _pct_defaults()[0]), a.get("cost_pct", _pct_defaults()[1])
                a["kg_per_unit"] *= rng.uniform(max(0.0, 1 - ep), 1 + ep)
                a["unit_cost"] *= rng.uniform(max(0.0, 1 - cpct), 1 + cpct)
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
            "pkg_reduction_pct": [float(np.percentile(pkg_red, p)) for p in (10, 50, 90)] if pkg_red else None}


# ---------------------------------------------------------------- BOQ 가져오기 (v4.4, v4.5 견고화)
_UNIT_NORM = {"m3": "㎥", "m^3": "㎥", "루베": "㎥", "cum": "㎥", "cbm": "㎥", "입방미터": "㎥",
              "m2": "㎡", "m^2": "㎡", "제곱미터": "㎡", "t": "t", "ton": "t", "tons": "t", "tonne": "t", "톤": "t",
              "kg": "kg", "kgs": "kg", "킬로그램": "kg", "sqm": "㎡", "sm": "㎡", "mt": "t", "tonnes": "t", "평": "평"}
# Revit 등에서 올 수 있는 다른 길이 단위 → ㎥·㎡ 환산 계수
_VOL_SCALE = {"m3": 1.0, "ft3": 0.028316846592, "cf": 0.028316846592, "cuft": 0.028316846592, "yd3": 0.764554857984,
              "cy": 0.764554857984, "cm3": 1e-6, "mm3": 1e-9, "l": 1e-3}
_AREA_SCALE = {"m2": 1.0, "ft2": 0.09290304, "sf": 0.09290304, "sqft": 0.09290304, "yd2": 0.83612736, "cm2": 1e-4, "mm2": 1e-6}
PYEONG_M2 = 400.0 / 121.0          # 1평 = 3.3058㎡ (건축물 면적 환산 관행 3.3㎡가 아니라 법정 환산 400/121)
_NUM_RE = re.compile(r"[-+]?(?:\d[\d,]*\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_SUBTOTAL_RE = re.compile(r"소\s*계|합\s*계|총\s*계|누\s*계|sub\s*-?\s*total|grand\s*total|^\W*total\b|^\W*계\W*$", re.I)
_RC_RE = re.compile(r"(철근|무근)\s*콘크리트|reinforced\s*concrete|plain\s*concrete", re.I)


def _nfkc(s):
    return unicodedata.normalize("NFKC", str(s))


def _txt(v):
    """셀 값 → 문자열. None·NaN·'nan'·빈칸은 ''."""
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "nat", "none", "<na>") else s


def _fix_grouping(s):
    """수량 문자열 앞쪽의 유럽식('1.234,5'→'1234.5', '1.234.567'→'1234567')·공백 천 단위('1 234'→'1234') 표기를 정리.
    점 하나뿐인 '12.345'는 소수로 둔다(한국 표기는 천 단위에 쉼표를 쓴다)."""
    m = re.match(r"(\s*[-+(]?\s*)(\d{1,3}(?:\.\d{3})+),(\d+)", s)
    if m:
        return m.group(1) + m.group(2).replace(".", "") + "." + m.group(3) + s[m.end():]
    m = re.match(r"(\s*[-+(]?\s*)(\d{1,3}(?:\.\d{3}){2,})(?![\d.])", s)
    if m:
        return m.group(1) + m.group(2).replace(".", "") + s[m.end():]
    m = re.match(r"(\s*[-+(]?\s*)(\d{1,3}(?:[   ]\d{3})+)(?!\d)", s)
    if m:
        return m.group(1) + re.sub(r"[   ]", "", m.group(2)) + s[m.end():]
    return s


def _num(v):
    """'1,234.5', '12.5 m³', '(1,200)', '１,２００', '.5', '1.2E+3', 숫자 → float. 실패·NaN·inf 는 None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    s = _nfkc(v).strip()
    acct = re.fullmatch(r"\(\s*[\d,.]+\s*\)", s) is not None        # 회계식 음수 (1,200)
    s = _fix_grouping(s)
    m = _NUM_RE.search(s)
    if not m:
        return None
    tok = m.group(0)
    rest = s[m.end():].lstrip()
    if rest.startswith(("%", "~")) or re.match(r"[-–—−]\s*\d", rest):       # '50%'·'100~200'·'2026-12-14' 는 수량이 아니다
        return None
    if "," in tok and "." not in tok and re.fullmatch(r"[-+]?\d+,\d{1,2}", tok):
        tok = tok.replace(",", ".")                 # 소수점 쉼표('85,5'→85.5, 유럽식 CSV). '1,234'는 천 단위로 유지
    try:
        f = float(tok.replace(",", ""))
    except ValueError:
        return None
    if not math.isfinite(f):
        return None
    return -f if acct else f


def _ukey(u):
    """단위 문자열 → 비교용 키(NFKC·소문자·공백/기호 제거; '㎥'→'m3', 'ft³'→'ft3')."""
    s = _nfkc(u).lower().split("(")[0]
    return re.sub(r"[^a-z0-9가-힣^]", "", s)


def _norm_unit(u):
    k = _ukey(u or "")
    return _UNIT_NORM.get(k, str(u or "").strip() if _txt(u) else "")


def _unit_in_text(v):
    """수량 셀 '85.5 t' 처럼 숫자 뒤에 붙은 단위. 없거나 모르는 단위면 ''."""
    if not isinstance(v, str):
        return ""
    s = _fix_grouping(_nfkc(v).strip())
    m = _NUM_RE.search(s)
    rest = s[m.end():].strip() if m else ""
    return _UNIT_NORM.get(_ukey(rest), "") if rest else ""


def _unit_in_header(h):
    """수량 열 이름의 '(t)'·'[㎥]' 단위('수량(t)'). 없거나 모르는 단위면 ''."""
    if h is None:
        return ""
    m = re.search(r"[(\[]([^)\]]+)[)\]]", _nfkc(h))
    return _UNIT_NORM.get(_ukey(m.group(1)), "") if m else ""


def _scaled_qty(v, header, table):
    """Revit 체적·면적 셀 → (㎥ 또는 ㎡ 값, 환산에 쓴 단위 또는 ''). 셀 안 단위 또는 열 이름의 '(ft³)'를 인식."""
    n = _num(v)
    if n is None:
        return None, ""
    u = ""
    if isinstance(v, str):
        s = _fix_grouping(_nfkc(v).strip())
        m = _NUM_RE.search(s)
        u = _ukey(s[m.end():]) if m else ""
    if not u:
        h = re.search(r"[\(\[]([^)\]]+)[\)\]]", _nfkc(header))
        u = _ukey(h.group(1)) if h else ""
    f = table.get(u, 1.0)
    return n * f, (u if f != 1.0 else "")


def _promote_header(df):
    """첫 행이 제목·빈 줄이라 열 이름이 'Unnamed'인 경우, 앞 30행 중 인식 가능한 머리글 행을 찾아 열 이름으로 승격."""
    if detect_boq_format(df) != "unknown":
        return df
    for i in range(min(30, len(df))):
        cols = [_txt(x) for x in df.iloc[i].tolist()]
        trial = df.iloc[i + 1:].copy()
        seen, names = {}, []
        for j, c in enumerate(cols):                       # 빈 칸·중복 머리글은 고유한 이름으로 (r.get(열)이 Series가 되지 않게)
            c = c or f"Unnamed: {j}"
            n = seen.get(c, 0)
            seen[c] = n + 1
            names.append(c if n == 0 else f"{c}.{n}")
        trial.columns = names
        if detect_boq_format(trial) != "unknown":
            return trial.reset_index(drop=True)
    return df


def _trim_to_header(text):
    """CSV 앞에 제목·빈 줄이 있으면(열 수가 달라 파싱이 깨짐) 인식 가능한 머리글 줄부터 남긴다. 못 찾으면 원문 그대로."""
    import pandas as pd
    lines = text.lstrip("﻿").splitlines()
    for i, ln in enumerate(lines[:30]):
        cells = [c.strip().strip('"') for c in re.split(r"[,\t;]", ln)]
        if len(cells) > 1 and detect_boq_format(pd.DataFrame(columns=cells)) != "unknown":
            return "\n".join(lines[i:])
    return text


def read_boq_file(src, name=None):
    """CSV/XLSX(경로·bytes·file-like) → DataFrame. CSV는 utf-8-sig → cp949 → utf-16 순서로 시도.
    XLSX는 인식 가능한 머리글이 있는 첫 시트를 쓰고, 머리글이 몇 행 아래에 있어도 찾는다. 빈 파일은 ValueError."""
    import io
    import pandas as pd
    if isinstance(src, (bytes, bytearray)):
        src = io.BytesIO(bytes(src))
    nm = (name or getattr(src, "name", None) or (src if isinstance(src, str) else "")).lower()
    if nm.endswith((".xlsx", ".xlsm", ".xls")):
        try:
            sheets = pd.read_excel(src, sheet_name=None)
        except ImportError as e:                      # .xls 는 xlrd 가 필요(미설치 환경)
            raise ValueError("이 형식(.xls)을 읽으려면 추가 라이브러리가 필요합니다. 엑셀에서 .xlsx 또는 CSV로 저장해 올려주세요.") from e
        except Exception as e:  # noqa: BLE001  손상·암호화·형식 불일치(zip이 아닌 .xlsx 등)
            raise ValueError("엑셀 파일을 읽지 못했습니다(손상·암호화·형식 오류). 엑셀에서 다시 저장하거나 CSV로 올려주세요.") from e
        if not sheets:
            raise ValueError("빈 파일입니다.")
        first = None
        for df in sheets.values():
            df = _promote_header(df)
            if first is None:
                first = df
            if detect_boq_format(df) != "unknown":
                return df
        return first
    raw = src.read() if hasattr(src, "read") else open(src, "rb").read()
    if not raw or not raw.strip():
        raise ValueError("빈 파일입니다.")
    dec_err = parse_err = None
    for enc in ("utf-8-sig", "cp949", "utf-16"):
        try:
            text = _trim_to_header(raw.decode(enc))
        except UnicodeDecodeError as e:
            dec_err = dec_err or e
            continue
        for sep in (None, ","):                       # 구분자 자동 판별 실패(열이 하나뿐인 파일 등)는 쉼표로 재시도
            try:
                # index_col=False: 데이터 행의 칸이 머리글보다 많아도(줄 끝 쉼표 등) 첫 열을 인덱스로 삼아 열이 밀리지 않게 한다
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", pd.errors.ParserWarning)
                    return _promote_header(pd.read_csv(io.StringIO(text), sep=sep, engine="python", index_col=False))
            except Exception as e:  # noqa: BLE001
                parse_err = parse_err or e
    raise ValueError("CSV 인코딩/구분자를 읽지 못했습니다. UTF-8·CP949·UTF-16 CSV 또는 XLSX로 저장해 올려주세요. "
                     f"({parse_err or dec_err})")


def _hkey(c):
    """머리글 비교 키: NFKC·소문자·모든 공백 제거 ('품 명'→'품명', 'Material: Name'→'material:name')."""
    return re.sub(r"[\s._*·ㆍ]+", "", _nfkc(c)).lower()


_REVIT_NAME = ("material:name", "materialname", "재료:이름", "재료이름")
_G_NAME = ("품명", "품목", "자재명", "품명및규격", "규격및품명", "공종", "공종명", "항목", "명칭", "내역", "itemdescription", "description", "item",
           "품목명", "항목명", "재료", "재료명", "자재", "material", "materials", "materialdescription")
_G_SPEC = ("규격", "사양", "spec", "specification", "규격및사양")
_G_UNIT = ("단위", "unit", "uom")
_G_QTY = ("수량", "물량", "qty", "quantity", "합계수량")
_NOT_QTY = ("단가", "금액", "가격", "cost", "price", "amount")


def detect_boq_format(df):
    cols = [_hkey(c) for c in df.columns]
    if any(c in _REVIT_NAME or "material:name" in c for c in cols):
        return "revit"
    if any(c in _G_NAME for c in cols):
        return "generic"
    return "unknown"


def _find_col(df, *cands, contains=False, exclude=()):
    """후보 우선순위대로 열 찾기(공백·대소문자 무시). 반환: 열 이름 또는 None (열 이름이 0 이어도 구분 가능)."""
    keys = [(c, _hkey(c)) for c in df.columns]
    for k in cands:
        k = _hkey(k)
        for c, lc in keys:
            if ((k in lc) if contains else (lc == k)) and not any(x in lc for x in exclude):
                return c
    return None


def map_keyword(text, d=None):
    """품명·규격·재료명 → 품목 ID(rmc/rebar/section/formwork/cement) 또는 None. 철근을 형강('steel')보다 먼저 검사.
    '철근콘크리트'·'무근콘크리트'는 철근이 아니라 콘크리트(㎥)로 본다."""
    d = d or defaults()
    kw = d["boq"]["keywords"]
    t = _RC_RE.sub("콘크리트", _nfkc(text or "")).lower()
    if any(k in t for k in d["boq"].get("exclude_keywords", [])):      # 타설·펌프카·양생 같은 시공 공종은 자재 물량이 아니다
        return None
    for key in ("rebar", "formwork", "rmc", "cement", "section"):
        if any(k in t for k in kw[key]):
            return key
    return None


def concrete_item_from_text(text, items=None):
    """레미콘 규격 텍스트('25-24-150', 'C30', 'fck=27', '30MPa')에서 강도를 읽어 rmc24/rmc30/rmc40으로 구분. 강도 미상은 (rmc24, False)."""
    t = _nfkc(text or "")
    mpa = None
    m = re.search(r"(?<!\d)\d{2}\s*[-–]\s*(\d{2})\s*[-–]\s*\d{2,3}(?!\d)", t)
    if m:
        mpa = float(m.group(1))
    else:
        m = (re.search(r"(?<!\d)(\d{2})\s*mpa", t, re.I) or re.search(r"(?<![A-Za-z])C(\d{2})(?!\d)", t, re.I)
             or re.search(r"fck\s*[=:]?\s*(\d{2})(?!\d)", t, re.I))
        if m:
            mpa = float(m.group(1))
    if mpa is None:
        return "rmc24", False
    return ("rmc24" if mpa <= 27 else "rmc30" if mpa <= 35 else "rmc40"), True


def parse_boq(df, d=None):
    """BOQ DataFrame → dict(format, mapped[행], unmapped[행], skipped[행], qty{품목ID: 수량}).
    mapped/unmapped 행: {row, 원본명, 규격, 단위, 수량, item_id, 비고}. 변환 후 단위는 품목 단위(㎥/t/㎡).
    skipped: 소계·합계 행(이중 계상 방지로 제외). 빈 행은 조용히 건너뛰고, 이름 없이 수량만 있는 행은 unmapped로 남긴다."""
    d = d or defaults()
    df = _promote_header(df)
    fmt = detect_boq_format(df)
    dens = d["boq"]["steel_density_t_per_m3"]
    items = {it["id"]: it for it in d["items"]}
    mapped, unmapped, skipped = [], [], []
    if fmt == "revit":
        c_name = _find_col(df, *_REVIT_NAME, contains=True)
        c_vol = _find_col(df, "material: volume", "재료: 체적", "재료: 부피", contains=True) or _find_col(df, "volume", "체적", contains=True)
        c_area = _find_col(df, "material: area", "재료: 면적", contains=True) or _find_col(df, "area", "면적", contains=True)
        for i, (_, r) in enumerate(df.iterrows()):          # 행 번호는 위치(문자열 인덱스여도 안전)
            name = _txt(r.get(c_name))
            if not name:
                continue
            if _SUBTOTAL_RE.search(name):
                skipped.append({"row": int(i), "원본명": name, "사유": "소계·합계 행"})
                continue
            vol, vu = _scaled_qty(r.get(c_vol), c_vol, _VOL_SCALE) if c_vol is not None else (None, "")
            area, au = _scaled_qty(r.get(c_area), c_area, _AREA_SCALE) if c_area is not None else (None, "")
            key = map_keyword(name, d)
            row = {"row": int(i), "원본명": name, "규격": "", "단위": "", "수량": None, "item_id": None, "비고": ""}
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
            if (vu if u in ("㎥", "t") else au):
                row["비고"] = (row["비고"] + f" {vu if u in ('㎥', 't') else au}→{'㎡' if u == '㎡' else '㎥'} 환산").strip()
            if q is None:
                row["비고"] += " 수량 없음"
                unmapped.append(row)
                continue
            row.update(수량=q, 단위=u, item_id=key)
            mapped.append(row)
    elif fmt == "generic":
        c_name = _find_col(df, *_G_NAME)
        c_spec = _find_col(df, *_G_SPEC)
        if c_spec is not None and c_spec == c_name:
            c_spec = None
        c_unit = _find_col(df, *_G_UNIT) or _find_col(df, "단위", "unit", contains=True, exclude=_NOT_QTY)
        c_qty = _find_col(df, *_G_QTY) or _find_col(df, "수량", "물량", "qty", "quantity", contains=True, exclude=_NOT_QTY)
        hdr_unit = _unit_in_header(c_qty)
        for i, (_, r) in enumerate(df.iterrows()):
            name = _txt(r.get(c_name))
            spec = _txt(r.get(c_spec)) if c_spec is not None else ""
            raw_q = r.get(c_qty) if c_qty is not None else None
            qty = _num(raw_q)
            if not name and not spec:
                if qty is None:
                    continue                                     # 완전한 빈 행
                name = "(품명 없음)"
            elif not name:
                name = spec                                      # 병합 셀 등으로 품명이 비고 규격만 있는 행
            if _SUBTOTAL_RE.search(name):
                skipped.append({"row": int(i), "원본명": name, "사유": "소계·합계 행"})
                continue
            unit = _norm_unit(r.get(c_unit)) if c_unit is not None else ""
            unit = _unit_in_text(raw_q) or unit or hdr_unit          # 수량 칸에 붙은 단위('5000 kg')가 단위 열보다 구체적
            text = f"{name} {spec}"
            key = map_keyword(text, d)
            row = {"row": int(i), "원본명": name, "규격": spec, "단위": unit, "수량": qty, "item_id": None, "비고": ""}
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
                row["비고"] += f" 단위({unit or '없음'}→{tgt}) 변환 불가"
                unmapped.append(row)
                continue
            if unit != tgt:
                row["비고"] += f" {unit}→{tgt} 환산"
            row.update(수량=q, 단위=tgt, item_id=key)
            mapped.append(row)
    return {"format": fmt, "mapped": mapped, "unmapped": unmapped, "skipped": skipped, "qty": sum_qty(mapped)}



def _convert(qty, unit, target):
    if unit == target:
        return qty
    if unit == "kg" and target == "t":
        return qty / 1000.0
    if unit == "t" and target == "kg":
        return qty * 1000.0
    if unit == "평" and target == "㎡":
        return qty * PYEONG_M2
    return None


def sum_qty(rows):
    out = {}
    for r in rows:
        q = _num(r.get("수량"))
        if r.get("item_id") and q is not None:
            out[r["item_id"]] = out.get(r["item_id"], 0.0) + q
    return out


def assign_unmapped(unmapped, assignment, d=None):
    """매핑 안 된 행에 사용자가 지정한 품목ID({row: item_id})를 적용해 수량 dict 반환(단위 변환 포함, 단위가 다르면 제외)."""
    d = d or defaults()
    items = {it["id"]: it for it in d["items"]}
    dens = d["boq"]["steel_density_t_per_m3"]
    out = {}
    for r in unmapped:
        k = assignment.get(r["row"])
        qty = _num(r.get("수량"))
        if not k or k not in items or qty is None:
            continue
        tgt = items[k]["unit"]
        unit = r.get("단위") or tgt                      # 단위가 비어 있으면 사용자가 지정한 품목의 단위로 본다
        q = _convert(qty, unit, tgt)
        if q is None and unit == "㎥" and tgt == "t" and k != "cement":
            q = qty * dens
        if q is not None:
            out[k] = out.get(k, 0.0) + q
    return out
