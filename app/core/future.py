"""미래 기후 '민감도' 분석: 현재 기상 파일(EPW)의 건구·노점온도를 일정 폭(ΔT)만큼 올린 파일로 같은 설계안을 다시 해석한다.

※ 기후 시나리오 파일이 아니다. 한국·미국·네덜란드용 무료 미래 기후 파일(SSP/RCP 기반 TMY)은 Climate.OneBuilding.Org에 없어서
  (2026-11-11 확인: 호주·뉴질랜드·캐나다·브라질·아일랜드만 제공), 연중 균일한 기온 상승을 가정한 민감도만 제공한다.
  - 반영: 건구온도 +ΔT, 노점온도 +ΔT(상대습도 대략 유지)
  - 미반영: 계절별·시간대별 상승 폭 차이, 일사·풍속·강수 변화, 폭염 빈도 변화, 설계용 기후조건(ASHRAE 설계온도·극한값)
  - 설계안(외피·설비 사양)은 현재 기후 기준으로 고정한다(기온이 오르면 기후대가 바뀌어 법규 기본값이 달라지는 효과를 배제).
"""
import copy
import os

from . import building, db, design, weather


def shifted_epw(src, dT):
    """src EPW를 ΔT만큼 올린 파일을 data/weather 에 만들고 파일명을 반환(이미 있으면 재사용)."""
    stem = os.path.splitext(os.path.basename(src))[0]
    name = f"{stem}__dT{dT:+.1f}K.epw"
    dst = os.path.join(db.WEATHER_DIR, name)
    if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
        return name
    with open(src, encoding="latin-1") as f:
        lines = f.read().splitlines()
    out = lines[:8]
    for ln in lines[8:]:
        p = ln.split(",")
        if len(p) > 8:
            try:
                db_, dp = float(p[6]), float(p[7])
                if db_ < 99:
                    p[6] = f"{db_ + dT:.1f}"
                if dp < 99:
                    p[7] = f"{min(dp + dT, db_ + dT):.1f}"
            except ValueError:
                pass
        out.append(",".join(p))
    with open(dst, "w", encoding="latin-1", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    return name


def freeze_design(inp_raw):
    """현재 기후에서 자동 적용되는 외피 기본값을 명시값으로 고정한 입력 사본."""
    ci = building.complete_inputs(copy.deepcopy(inp_raw))
    f = copy.deepcopy(inp_raw)
    for k in ("wall_u", "roof_u", "floor_u", "win_u", "shgc", "n50"):
        if f["envelope"].get(k) is None and ci["envelope"].get(k) is not None:
            f["envelope"][k] = ci["envelope"][k]
    return f


def sensitivity(inp_raw, deltas=(1.0, 2.0, 3.0), mode="quick", log=None):
    """ΔT별 연간 해석 결과 표. 반환: [{'dT','eui','heat_kwh_m2','cool_kwh_m2','peak_heat_kw','peak_cool_kw','energy_cost','co2_t','source'}]"""
    base = freeze_design(inp_raw)
    src, _ = weather.resolve_epw(base["project"])
    rows = []
    for dT in (0.0,) + tuple(deltas):
        inp = copy.deepcopy(base)
        if dT:
            inp["project"]["epw_override"] = shifted_epw(src, dT)
        if log:
            log(f"기온 +{dT:g} K 해석 중…")
        r = design.simulate(inp, mode=mode, sizing=False, label=f"+{dT:g}K")
        pk = r["peak"]
        rows.append({"dT": dT, "eui": r["annual"]["eui"], "heat_kwh_m2": r["thermal"]["heat_kwh_m2"], "cool_kwh_m2": r["thermal"]["cool_kwh_m2"],
                     "peak_heat_kw": pk.get("annual_heat_kw") or pk.get("quick_heat_kw"), "peak_cool_kw": pk.get("annual_cool_kw") or pk.get("quick_cool_kw"),
                     "energy_cost": r["energy_cost"], "co2_t": r["co2_t"], "source": r["source"], "symbol": r["symbol"],
                     "mean_t": r["weather"]["annual_mean_t"]})
    return rows
