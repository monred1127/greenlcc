"""화면 공통 도우미(세션 상태, 서식, 판정 색상)."""
import copy
import hashlib
import json

import numpy as np
import pandas as pd
import streamlit as st

from core import building, db, sitedb

STATUS_COLOR = {"기준 충족": "#E8F5E9", "기준 미충족": "#FFEBEE", "정보 부족으로 확인 불가": "#F5F5F5", "추가 검토 필요": "#FFF8E1"}
STATUS_ICON = {"기준 충족": "✅", "기준 미충족": "❌", "정보 부족으로 확인 불가": "❔", "추가 검토 필요": "⚠️"}


def raw(inp):
    """저장·해석용 입력 사본(내부 키 '_' 제거)."""
    return copy.deepcopy({k: v for k, v in inp.items() if not k.startswith("_")})


def sig(inp):
    return hashlib.md5(json.dumps(raw(inp), sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")).hexdigest()


def wkey(name):
    return f"{name}.v{st.session_state.get('wver', 0)}"


def cur_site(inp):
    """현재 프로젝트의 부지 레코드(지도 선택 부지만). 없으면 None."""
    cid = inp["project"].get("city_id", "")
    if not str(cid).startswith("SITE_"):
        return None
    s = st.session_state.get("site")
    if s and s.get("id") == cid:
        return s
    s = sitedb.get_site(cid)
    st.session_state.site = s
    return s


def country_of(inp):
    try:
        return db.city(inp["project"]["city_id"])["country"]
    except Exception:
        return None


def sym_of(inp):
    return db.CURRENCY_SYMBOL.get(country_of(inp), "")


def money(v, sym=""):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "-"
    a = abs(v)
    if sym == "₩":
        if a >= 1e8:
            return f"{sym}{v / 1e8:,.2f}억"
        if a >= 1e4:
            return f"{sym}{v / 1e4:,.0f}만"
        return f"{sym}{v:,.0f}"
    if a >= 1e6:
        return f"{sym}{v / 1e6:,.2f}M"
    if a >= 1e4:
        return f"{sym}{v / 1e3:,.1f}k"
    return f"{sym}{v:,.0f}"


def num(v, d=1, unit=""):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "-"
    return f"{v:,.{d}f}{unit}"


def status_table(rows, cols=None, height=None):
    """판정 열을 색으로 구분한 표."""
    df = pd.DataFrame(rows)
    if cols:
        df = df[[c for c in cols if c in df.columns]]
    if "판정" in df.columns:
        df["판정"] = [STATUS_ICON.get(v, "") + " " + v for v in df["판정"]]
        sty = df.style.map(lambda v: "background-color: " + next((c for k, c in STATUS_COLOR.items() if k in str(v)), "white"), subset=["판정"])
        st.dataframe(sty, use_container_width=True, hide_index=True, **({"height": height} if height else {}))
    else:
        st.dataframe(df, use_container_width=True, hide_index=True)


def completed(inp):
    """기본값이 채워진 입력(오류 시 None과 메시지)."""
    try:
        return building.complete_inputs(copy.deepcopy(raw(inp))), None
    except Exception as e:
        return None, str(e)


def alts():
    return st.session_state.setdefault("alts", {})


def project_key(inp):
    return f"{inp['project']['name']}|{inp['project'].get('city_id')}"


def load_alts(inp):
    """세션에 대안이 없으면 DB에서 같은 프로젝트의 대안을 불러옴."""
    A = alts()
    if not A and not st.session_state.get("alts_loaded") == project_key(inp):
        for a in sitedb.list_alternatives(project_key(inp)):
            A[a["name"]] = {"inp": a["params"], "res": a["result"].get("res"), "cmp": a["result"].get("cmp"), "base_sig": a["result"].get("base_sig")}
        st.session_state.alts_loaded = project_key(inp)
    return A


def base_state(inp):
    """기준안 해석 결과와 최신 여부. 반환: (res 또는 None, stale 여부)."""
    res = st.session_state.get("base_res")
    if not res:
        return None, False
    return res, st.session_state.get("base_sig") != sig(inp)
