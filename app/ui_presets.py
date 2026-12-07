"""입력칸 선택값(프리셋): 숫자를 몰라도 '상황'을 골라 입력할 수 있게 한다.
- pick(): 입력칸 1개 = [자동(권장) | 일반적인 상황별 값 … | 직접 입력]
- level_block(): 건물 성능 수준을 한 번에 채우기
- starter_block(): 대표 건물 예시로 시작
- reference_table(): 선택값·출처·상태 표
모든 선택값은 data/presets.json 에 출처·상태(공식/문헌/2차 인용/추정)와 함께 들어 있다.
"""
import pandas as pd
import streamlit as st

from core import building, db
from ui_common import completed as completed_inputs  # noqa: F401  (app.py 에서 사용)
from ui_common import country_of, wkey

AUTO, MAN = "__auto__", "__manual__"
ST_ICON = {"공식": "🟢", "문헌": "🟢", "2차 인용": "🟡", "추정": "⚪"}


def data():
    return db._load("presets.json")      # 읽기 전용(캐시 원본)


def src_text(code):
    return data()["_meta"]["출처"].get(code, code)


def short_src(text):
    """수준 설명의 출처 코드 → 짧은 이름"""
    for code, name in data()["_meta"]["약칭"].items():
        text = text.replace(code, name)
    return text


def options(field, country, use=None, variant=None):
    f = data()["fields"].get(field) or {"options": []}
    resi = use in building.RESI_USES
    out = []
    for o in f["options"]:
        if o.get("c") and country not in o["c"]:
            continue
        if (o.get("u") == "resi" and not resi) or (o.get("u") == "nonresi" and resi):
            continue
        if o.get("k") and o["k"] != variant:
            continue
        out.append(o)
    return out


def pick(inp, sec, key, label=None, ci=None, variant=None, fmt="%.2f", step=0.01, minv=None, maxv=None, auto_key=None):
    """선택값이 있는 숫자 입력칸. inp[sec][key] 에 값(자동이면 None)을 쓴다."""
    field = f"{sec}.{key}"
    F = data()["fields"][field]
    unit = (" " + F["unit"]) if F.get("unit") else ""
    opts = options(field, country_of(inp), inp["project"]["use"], variant)
    cur = inp[sec].get(key)
    auto_v = None
    if ci is not None and cur is None:
        auto_v = (ci.get(sec) or {}).get(auto_key or key)
    ids = [AUTO] + list(range(len(opts))) + [MAN]

    def lab(i):
        if i == AUTO:
            if isinstance(auto_v, (int, float)):
                return f"자동 (권장) — 이 건물 기본값 {fmt % auto_v}{unit}"
            return "자동 (권장) — 법규·용도 기본값"
        if i == MAN:
            return "✏ 직접 입력"
        o = opts[i]
        return f"{o['name']} — {fmt % o['v']}{unit}"

    if cur is None:
        idx = 0
    else:
        hit = [i for i, o in enumerate(opts) if abs(float(o["v"]) - float(cur)) < 1e-9]
        idx = hit[0] + 1 if hit else len(ids) - 1
    sfx = field + (("@" + variant) if variant else "")
    sel = st.selectbox(label or F["title"], ids, index=idx, format_func=lab, key=wkey("ps." + sfx), help=F.get("plain"))
    if sel == AUTO:
        val = None
    elif sel == MAN:
        val = st.number_input("직접 입력", value=None if cur is None else float(cur), min_value=minv, max_value=maxv, step=step, format=fmt,
                              key=wkey("pn." + sfx), label_visibility="collapsed", placeholder=f"값 직접 입력{unit}")
    else:
        o = opts[sel]
        val = float(o["v"])
        st.caption(f"{ST_ICON.get(o['st'], '⚪')} {o['st']} · {src_text(o['src'])}")
    inp[sec][key] = val
    return val


# ------------------------------------------------------------------ 건물 성능 수준 한 번에 채우기
def levels(country):
    return [l for l in data()["levels"] if not l.get("c") or country in l["c"]]


def level_values(level, use, heat_type=None):
    """수준 → [(sec, key, value)] (조건 @resi/@nonresi/@열원 해석)"""
    resi = use in building.RESI_USES
    out = []
    for k, v in level["set"].items():
        name, _, cond = k.partition("@")
        if cond == "resi" and not resi:
            continue
        if cond == "nonresi" and resi:
            continue
        if cond and cond not in ("resi", "nonresi") and cond != heat_type:
            continue
        sec, key = name.split(".")
        out.append((sec, key, v))
    return out


def level_block(inp, ci=None):
    lv = levels(country_of(inp))
    st.markdown("**① 잘 모르겠으면: 건물 성능 수준을 한 번에 고르기**")
    c1, c2 = st.columns([3, 1])
    i = c1.selectbox("건물 성능 수준", range(len(lv)), format_func=lambda j: lv[j]["name"], key="preset_level", label_visibility="collapsed")
    L = lv[min(i, len(lv) - 1)]
    c1.caption(f"{L['desc']}  \n근거: {short_src(L['src'])} · 상태: {L['st']}")
    if c2.button("이 수준으로 채우기", key="preset_level_apply", use_container_width=True):
        ht = (ci or {}).get("systems", {}).get("heat_type") if ci else inp["systems"].get("heat_type")
        n = 0
        for sec, key, v in level_values(L, inp["project"]["use"], ht):
            inp[sec][key] = v
            n += 1
        st.session_state.wver = st.session_state.get("wver", 0) + 1
        st.session_state.preset_msg = f"'{L['name']}' 수준으로 {n}개 항목을 채웠습니다. 아래 항목별 값에서 확인·수정할 수 있습니다."
        st.rerun()
    msg = st.session_state.pop("preset_msg", None)
    if msg:
        st.success(msg)
    st.markdown("**② 항목별로 고르기** — 각 칸에서 '자동'을 두면 법규 기준값, 상황을 고르면 그에 맞는 값, '직접 입력'을 고르면 숫자를 넣을 수 있습니다. "
                "칸 옆 ❔에 쉬운 설명이 있습니다.")


# ------------------------------------------------------------------ 대표 건물 예시로 시작
def starter_block(inp):
    S = data()["starters"]
    with st.expander("🚀 처음이신가요? 대표 건물 예시로 시작하기 (용도·면적·층수를 한 번에 채움)"):
        c1, c2 = st.columns([3, 1])
        i = c1.selectbox("대표 건물 예시", range(len(S)), format_func=lambda j: S[j]["name"], key="starter_sel", label_visibility="collapsed")
        if c2.button("예시 값 채우기", key="starter_apply", use_container_width=True):
            s = S[i]
            pj, g = inp["project"], inp["geometry"]
            pj["use"], pj["households"] = s["use"], s["households"]
            g["gfa"], g["floors"], g["floor_height"], g["footprint"] = float(s["gfa"]), int(s["floors"]), None, None
            if g.get("shape") == "custom":
                g["shape"], g["footprint_xy"], g["model_source"] = "rect", None, None
            inp["systems"]["occupants"] = s["occupants"]
            for L in data()["levels"]:          # 이전 용도에서 고른 성능값(예: 사무실 조명 15 W/m²)이 새 용도에 남지 않게 '자동'으로 되돌림
                if L["id"] == "auto":
                    for sec, key, v in level_values(L, s["use"]):
                        inp[sec][key] = v
            st.session_state.wver = st.session_state.get("wver", 0) + 1
            st.session_state.starter_msg = f"예시 '{s['name']}' 값을 채웠습니다. 실제 건물에 맞게 고쳐 쓰세요."
            st.rerun()
        st.caption("예시 규모는 설명을 위한 가상의 대표값이며 통계값이 아닙니다. 예시를 채우면 단열·설비 성능 항목은 '자동'(위치·용도에 맞는 법규 기준값)으로 되돌아갑니다.")
    msg = st.session_state.pop("starter_msg", None)
    if msg:
        st.success(msg)


# ------------------------------------------------------------------ 근거표
def reference_table(country, use=None, fields=None):
    rows = []
    for field, F in data()["fields"].items():
        if fields and field not in fields:
            continue
        for o in F["options"]:
            if o.get("c") and country not in o["c"]:
                continue
            resi = use in building.RESI_USES
            if use and ((o.get("u") == "resi" and not resi) or (o.get("u") == "nonresi" and resi)):
                continue
            rows.append({"항목": F["title"], "상황": o["name"], "값": o["v"], "단위": F.get("unit", ""), "상태": f"{ST_ICON.get(o['st'], '⚪')} {o['st']}",
                         "근거": src_text(o["src"])})
    return pd.DataFrame(rows)


def reference_expander(inp, title="📚 일반적인 값과 근거 한눈에 보기 (선택값 근거표)"):
    with st.expander(title):
        st.caption("🟢 공식·문헌 = 법규·논문 원문에서 직접 확인 / 🟡 2차 인용 = 해설 자료에서 확인(원문 확인 필요) / ⚪ 추정 = 실무 통념값(원문 미확인, 참고용). "
                   "문헌 값은 조사 표본·조건에 한정된 값이므로 개별 건물과 다를 수 있습니다.")
        st.dataframe(reference_table(country_of(inp), inp["project"]["use"]), hide_index=True, use_container_width=True, height=380)


def level_for_form(inp, ci, key, widget_map, bounds):
    """화면 4 옵션 폼: 수준을 골라 폼 위젯 값(session_state)을 한 번에 바꾼다."""
    lv = [l for l in levels(country_of(inp)) if l["id"] != "auto"]
    if not lv:
        return
    c1, c2 = st.columns([3, 1])
    i = c1.selectbox("성능 수준으로 한 번에 바꾸기 (선택)", range(len(lv)), format_func=lambda j: lv[j]["name"], key=key + "plv")
    L = lv[i]
    c1.caption(f"{L['desc']} · 상태: {L['st']}")

    def _apply():
        for sec, k, v in level_values(L, ci["project"]["use"], ci["systems"].get("heat_type")):
            sfx = widget_map.get(k)
            if sfx is None or v is None:
                continue
            lo, hi = bounds.get(k, (None, None))
            v = float(v)
            if lo is not None:
                v = max(lo, v)
            if hi is not None:
                v = min(hi, v)
            st.session_state[key + sfx] = v
    c2.button("아래 옵션에 적용", key=key + "plvb", on_click=_apply, use_container_width=True)
