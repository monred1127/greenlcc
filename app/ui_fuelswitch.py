"""화면: 🔥 에너지비용 충격·연료전환 LCC (스크리닝)."""
import json
import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import fuelswitch as fs

SYS_COLS = ["id", "name", "heat_fuel", "heat_eff", "hybrid_fuel", "hybrid_eff", "hybrid_share", "dhw_fuel", "dhw_eff",
            "cool_fuel", "cool_eff", "capex_per_kw", "life", "maint_pct", "refrigerant", "charge_kg_per_kw", "gwp",
            "leak_pct", "subsidy_eligible"]
FUEL_LABEL = {"gas": "도시가스", "elec": "전기", "district": "지역난방"}


def _jd(o):
    return o.item() if hasattr(o, "item") else str(o)


def _pkey(p):
    """입력 사전 -> 캐시 키(JSON 문자열). st.cache_data 가 해시 가능한 인자만 받으므로 문자열로 직렬화."""
    return json.dumps(p, sort_keys=True, default=_jd)


@st.cache_data(show_spinner=False, max_entries=16)
def _run_all_c(pk):
    return fs.run_all(json.loads(pk))


@st.cache_data(show_spinner=False, max_entries=16)
def _sens_c(pk, sk):
    return fs.sensitivity(json.loads(pk), scen=json.loads(sk))


@st.cache_data(show_spinner=False, max_entries=16)
def _mc_c(pk, sk, n):
    return fs.monte_carlo(json.loads(pk), n=n, scen=json.loads(sk))


def _pct_label(v):
    """격자 눈금 라벨(+25%, -12.5%). JSON 에서 소수 변화율로 고쳐도 서식 오류가 나지 않게 :g 사용."""
    return f"{float(v):+g}%"


def _won(v):
    if v is None:
        return "-"
    a = abs(v)
    return f"{v / 1e8:,.2f}억원" if a >= 1e8 else f"{v / 1e4:,.0f}만원"


def _systems_editor(D, systems0):
    df = pd.DataFrame(systems0)[SYS_COLS]
    ed = st.data_editor(
        df, key="fsw.sys", num_rows="fixed", hide_index=True, width="stretch",
        column_config={
            "id": st.column_config.TextColumn("ID", disabled=True), "name": st.column_config.TextColumn("설비"),
            "heat_fuel": st.column_config.SelectboxColumn("난방 연료", options=list(fs.FUELS)),
            "heat_eff": st.column_config.NumberColumn("난방 효율/COP", min_value=0.1, format="%.2f"),
            "hybrid_fuel": st.column_config.SelectboxColumn("보조열원 연료", options=list(fs.FUELS)),
            "hybrid_eff": st.column_config.NumberColumn("보조열원 효율/COP", min_value=0.1, format="%.2f"),
            "hybrid_share": st.column_config.NumberColumn("보조열원 난방분담(0~1)", min_value=0.0, max_value=1.0, format="%.2f"),
            "dhw_fuel": st.column_config.SelectboxColumn("급탕 연료", options=list(fs.FUELS)),
            "dhw_eff": st.column_config.NumberColumn("급탕 효율/COP", min_value=0.1, format="%.2f"),
            "cool_fuel": st.column_config.SelectboxColumn("냉방 연료", options=list(fs.FUELS)),
            "cool_eff": st.column_config.NumberColumn("냉방 COP", min_value=0.1, format="%.2f"),
            "capex_per_kw": st.column_config.NumberColumn("설치비(원/kW)", min_value=0.0, format="%.0f"),
            "life": st.column_config.NumberColumn("수명(년)", min_value=1, step=1),
            "maint_pct": st.column_config.NumberColumn("유지보수(%/년)", min_value=0.0, format="%.1f"),
            "refrigerant": st.column_config.TextColumn("냉매"),
            "charge_kg_per_kw": st.column_config.NumberColumn("냉매충전(kg/kW)", min_value=0.0, format="%.2f"),
            "gwp": st.column_config.NumberColumn("GWP", min_value=0.0, format="%.0f"),
            "leak_pct": st.column_config.NumberColumn("연 누설률(%)", min_value=0.0, format="%.1f"),
            "subsidy_eligible": st.column_config.CheckboxColumn("보조금 대상"),
        })
    notes = {s["id"]: s.get("note", "") for s in D["systems"]}
    models = {s["id"]: s.get("cop_model") for s in D["systems"]}
    return clean_systems(ed.to_dict("records"), {s["id"]: s for s in systems0}, models, notes)


def _blank(v):
    if isinstance(v, str):
        return not v.strip()
    try:
        return v is None or bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def clean_systems(records, base_sys, models, notes):
    """표 편집 결과 정리: 지워서 비게 된 칸(숫자 NaN/None, 연료·이름·냉매 공백)은 직전 값으로 되돌리고 연료는 허용값만 인정."""
    systems = []
    for rec in records:
        b = base_sys[rec["id"]]
        for k, v in list(rec.items()):
            if k not in b:
                continue
            numeric = isinstance(b[k], (int, float)) and not isinstance(b[k], bool)
            if (numeric or isinstance(b[k], str)) and _blank(v):
                rec[k] = b[k]
        for k in ("heat_fuel", "hybrid_fuel", "dhw_fuel", "cool_fuel"):
            if rec.get(k) not in fs.FUELS:
                rec[k] = b[k]
        rec["cop_model"] = models.get(rec["id"])
        rec["subsidy_eligible"] = bool(rec["subsidy_eligible"]) if not _blank(rec.get("subsidy_eligible")) else bool(b["subsidy_eligible"])
        rec["life"] = max(1, int(rec["life"]))
        rec["note"] = notes.get(rec["id"], "")
        systems.append(rec)
    return systems


def _inputs(inp=None):
    D = fs.defaults()
    types = D["building_types"]
    with st.expander("① 건물·부하", expanded=True):
        c = st.columns(3)
        bt = c[0].selectbox("건물 유형", list(types), format_func=lambda k: types[k]["label"], key="fsw.bt")
        p = fs.default_inputs(bt)
        p["area"] = c[1].number_input("연면적(㎡)", value=float(D["defaults"]["area_m2"]), min_value=10.0, step=100.0, key="fsw.area")
        p["peak_w_m2"] = c[2].number_input("설계 피크부하(W/㎡)", value=float(types[bt]["peak_w_m2"]), min_value=10.0, step=5.0, key=f"fsw.peak.{bt}",
                                         help="설비 용량(kW)과 설치비·냉매 충전량 산정에 씁니다.")
        c = st.columns(3)
        p["loads"]["heat"] = c[0].number_input("난방부하(kWh_th/㎡·yr)", value=float(types[bt]["heat"]), min_value=0.0, step=1.0, key=f"fsw.h.{bt}")
        p["loads"]["cool"] = c[1].number_input("냉방부하(kWh_th/㎡·yr)", value=float(types[bt]["cool"]), min_value=0.0, step=1.0, key=f"fsw.c.{bt}")
        p["loads"]["dhw"] = c[2].number_input("급탕부하(kWh_th/㎡·yr)", value=float(types[bt]["dhw"]), min_value=0.0, step=1.0, key=f"fsw.w.{bt}")
        st.caption(f"예시 기본값입니다: {types[bt]['note']}. 연 부하는 서울 EPW 월별 HDD/CDD로 12개월에 배분합니다({p['climate']['source']}).")
        base = None
        if inp is not None or st.session_state.get("base_res"):
            res = st.session_state.get("base_res")
            base = fs.loads_from_baseline(res) if res else None
            if base is None:
                st.caption("GreenLCC 기준안 해석 결과가 없습니다. '설계' 화면에서 기준 설계안 에너지 시뮬레이션을 실행하면 부하를 불러올 수 있습니다.")
            else:
                use = st.toggle("GreenLCC 기준안 해석 결과 사용", value=False, key="fsw.usebase",
                                help="기준안 해석의 월별 난방·냉방 열부하(QH/QC)와 급탕 에너지(효율 환산)로 연면적·부하·월 배분을 대체합니다.")
                if use:
                    fs.apply_baseline(p, base)
                    stale = ""
                    try:
                        from ui_common import base_state
                        stale = " (설계 입력이 해석 후 바뀌었습니다: 결과가 오래됨)" if inp is not None and base_state(inp)[1] else ""
                    except Exception:
                        pass
                    st.success(f"기준안 결과 적용: 연면적 {p['area']:,.0f}㎡, 난방 {p['loads']['heat']:.1f} / 냉방 {p['loads']['cool']:.1f} / 급탕 {p['loads']['dhw']:.1f} kWh_th/㎡·yr{stale}. "
                               f"급탕은 최종에너지×효율(가스 {base['dhw_eff']['dhw_g']:g}, 지역난방 {base['dhw_eff']['dhw_dh']:g}, 전기 {base['dhw_eff']['dhw_e']:g})로 환산한 근사입니다. "
                               "난방·냉방 월별 분포는 기준안 결과에 없어 서울 EPW 기후(HDD/CDD) 분포를 그대로 씁니다.")
        p["_use_base"] = bool(base is not None and st.session_state.get("fsw.usebase"))
    with st.expander("② 설비 옵션 표 (편집 가능)"):
        st.caption("효율/COP는 계절 평균, 설치비는 난방·냉방·급탕 일체(원/kW). 값은 모두 예시이며 견적·제조사 자료로 교체하세요.")
        p["systems"] = _systems_editor(D, p["systems"])
    ids = [s["id"] for s in p["systems"]]
    names = {s["id"]: s["name"] for s in p["systems"]}
    with st.expander("③ 현재·후보 설비", expanded=True):
        c = st.columns(3)
        p["current"] = c[0].selectbox("현재 설비", ids, format_func=names.get, key="fsw.cur")
        p["candidates"] = c[1].multiselect("후보 설비", [i for i in ids if i != p["current"]],
                                          default=D_default_candidates(ids, p["current"]), format_func=names.get, key=f"fsw.cand.{p['current']}")
        p["current_remaining_life"] = int(c[2].number_input("현재 설비 잔여수명(년)", value=int(D["economics"]["current_remaining_life"]), min_value=1, step=1, key="fsw.rem"))
    with st.expander("④ 가격·경제성·보조금"):
        V = fs.v44()
        mode = st.radio("에너지 요금 방식", ["실요금(GreenLCC tariff 엔진: 누진제·기본요금·계절별)", "단일 평균 단가(원/kWh, 기존 방식)"], horizontal=True, key="fsw.pmode")
        p["price_mode"] = "tariff" if mode.startswith("실요금") else "flat"
        if p["price_mode"] == "tariff":
            T = fs.tariff.tariff_data("KR")["electricity"]
            tkeys = [k for k, t in T.items() if t["type"] in ("kr_residential", "seasonal")]
            c = st.columns(4)
            p["elec_tariff_key"] = c[0].selectbox("전기 요금제", tkeys, index=tkeys.index(p["elec_tariff_key"]) if p["elec_tariff_key"] in tkeys else 0,
                                                 format_func=lambda k: T[k]["label"], key=f"fsw.tk.{bt}",
                                                 help="교육용 요금은 tariffs.json에 없어 학교는 일반용(갑)Ⅰ로 근사합니다. 일반용(을) 시간대별 요금은 월 단위 모델에서 제외했습니다.")
            p["include_vat"] = c[1].checkbox("부가세 10% 포함", value=True, key="fsw.vat")
            p["non_hvac_kwh_hh_month"] = c[2].number_input("세대당 비냉난방 전력(kWh/월)", value=float(V["elec_tariff"]["non_hvac_kwh_per_household_month"]), min_value=0.0, step=25.0, key="fsw.nh",
                                                         help="주택용 누진 구간 위치를 정합니다. " + V["elec_tariff"]["non_hvac_note"])
            p["gross_area_per_hh"] = c[3].number_input("세대당 연면적(㎡)", value=float(V["elec_tariff"]["gross_area_per_household_m2"]), min_value=20.0, step=10.0, key="fsw.gah",
                                                     help=V["elec_tariff"]["gross_area_note"])
            p["district_season"] = "seasonal" if st.checkbox("지역난방 사용요금 계절별 적용", value=True, key="fsw.dseason") else "flat"
            gv = V["gas"]["residential" if p["building_type"] == "apartment" else "commercial"]
            dr = V["district"]["residential"]
            u = dr["usage_won_per_mcal"]
            st.caption(f"도시가스: {gv['label']} {gv['per_mj']} 원/MJ (1 kWh = {V['gas']['mj_per_kwh']:g} MJ). "
                       f"지역난방(주택용): 기본요금 {dr['basic_won_per_m2_month']} 원/㎡·월 + 사용요금 원/Mcal(동절기 {u['winter']} / 춘추 {u['spring_fall']} / 하절기 {u['summer']}, {u['flat']} 단일). "
                       "출처·확인 수준은 JSON 'source'와 docs 참고(지역난방 기본요금·계절별 단가는 2차자료).")
        else:
            c = st.columns(3)
            for col, f in zip(c, fs.FUELS):
                p["prices"][f] = col.number_input(f"{D['prices'][f]['label']} 단가(원/kWh)", value=float(D["prices"][f]["won_per_kwh"]), min_value=0.0, step=5.0, key=f"fsw.pr.{f}",
                                                  help=D["prices"][f]["note"])
        c = st.columns(3)
        cm = c[0].radio("히트펌프 COP", ["월별(외기온 의존)", "계절 평균(고정)"], horizontal=True, key="fsw.copmode")
        p["cop_mode"] = "monthly" if cm.startswith("월별") else "seasonal"
        basis = c[1].selectbox("냉매 GWP 기준", ["ar4", "ar5", "ar6"], index=["ar4", "ar5", "ar6"].index(V["gwp"]["default_basis"]),
                               format_func=lambda k: k.upper() + " (IPCC)", key="fsw.gwpb", help=V["gwp"]["source"])
        if basis != V["gwp"]["default_basis"]:
            fs.apply_gwp_basis(p, basis)      # 기본 기준(AR5)이 아니면 표의 GWP를 해당 기준 값으로 덮어씀
        p["facility_won_per_kw"] = c[2].number_input("계약전력 증설 시설부담금(원/kW)", value=float(V["facility_charge"]["won_per_kw"]), min_value=0.0, step=5000.0, key="fsw.fac",
                                                     help=V["facility_charge"]["source"])
        st.caption("공기열 COP 곡선(7℃/-7℃ 정격점·제상 감소)은 " + V["cop_curves"]["ashp"]["note"] + " / 지열: " + V["cop_curves"]["gshp"]["note"])
        e = D["economics"]
        c = st.columns(4)
        p["years"] = int(c[0].number_input("분석기간(년)", value=int(e["years"]), min_value=5, max_value=50, step=1, key="fsw.yr"))
        p["discount"] = c[1].number_input("할인율(%)", value=e["discount"] * 100, min_value=-50.0, max_value=100.0, step=0.5, key="fsw.dr") / 100
        p["infl"] = c[2].number_input("물가상승률(%)", value=e["infl"] * 100, step=0.5, key="fsw.if") / 100
        p["energy_esc"] = c[3].number_input("에너지가격 상승률(%/년)", value=e["energy_esc"] * 100, step=0.5, key="fsw.ee") / 100
        c = st.columns(4)
        p["carbon_price"] = c[0].number_input("탄소가격(원/tCO2e)", value=float(e["carbon_price"]), min_value=0.0, step=1000.0, key="fsw.cp")
        p["carbon_esc"] = c[1].number_input("탄소가격 상승률(%/년)", value=e["carbon_esc"] * 100, step=0.5, key="fsw.ce") / 100
        p["subsidy_pct"] = c[2].number_input("히트펌프 보조금(% capex)", value=0.0, min_value=0.0, max_value=100.0, step=5.0, key="fsw.sp",
                                             help="기본 0%. 한국에너지공단 신재생(지열) 주택·건물지원사업과 서울시 재생열(지열·수열) 공사비 보조 등이 있으나 2026-12 조회에서 지원단가·보조율을 확인하지 못해 예시로도 넣지 않았습니다. 공고 확인 후 입력하세요.")
        p["subsidy_won"] = c[3].number_input("히트펌프 보조금(정액, 원/설비)", value=0.0, min_value=0.0, step=100000.0, format="%.0f", key="fsw.sw",
                                          help="보조금 대상 체크된 설비에 각각 적용. 보조금률과 정액은 합산하되 설치비를 넘지 않습니다.")
    with st.expander("⑤ 사용자 정의 시나리오"):
        c = st.columns(4)
        cs = D["defaults"]["custom_scenario_pct"]
        g = c[0].number_input("가스 가격 변화(%)", value=float(cs["gas"]), step=10.0, key="fsw.ug")
        el = c[1].number_input("전기 가격 변화(%)", value=float(cs["elec"]), step=5.0, key="fsw.ue")
        d = c[2].number_input("지역난방 가격 변화(%)", value=float(cs["district"]), step=5.0, key="fsw.ud")
        cl = c[3].number_input("냉방부하 변화(%)", value=float(cs["cooling_load"]), step=5.0, key="fsw.uc")
        p["scenarios"].append({"id": "custom", "label": "사용자 정의", "gas": 1 + g / 100, "elec": 1 + el / 100,
                               "district": 1 + d / 100, "cooling_load": 1 + cl / 100, "note": "사용자 입력"})
    return p


def D_default_candidates(ids, current):
    pref = fs.defaults()["defaults"]["candidates"]
    return [i for i in pref if i in ids and i != current]


def page_fuelswitch(inp=None):
    st.header("🔥 에너지비용 충격·연료전환 LCC")
    st.caption("가스·전기 가격 충격 시나리오에서 난방·냉방·급탕 설비 교체안의 생애주기비용·탄소(냉매 누설 포함)·손익분기 가격 비교 (스크리닝, 자문 아님)")
    p = _inputs(inp)
    if not p["candidates"]:
        st.info("후보 설비를 하나 이상 선택하세요.")
        return
    pk = _pkey(p)
    try:
        rows = _run_all_c(pk)
    except ValueError as e:      # 도메인 밖 입력(예: 표에서 효율을 0 이하로 편집)은 화면 오류 대신 안내
        st.error(f"입력을 확인하세요: {e}")
        return
    scen_labels = [s["label"] for s in p["scenarios"]]
    sc_by_label = {s["label"]: s for s in p["scenarios"]}

    st.subheader("1. 시나리오별 순위·비용")
    tab = st.radio("시나리오", scen_labels, horizontal=True, key="fsw.sc")
    cur_rows = sorted([e for e in rows if e["scenario"] == tab], key=lambda e: e["rank"])
    df = pd.DataFrame(fs.table_rows(cur_rows)).drop(columns=["시나리오"])
    st.dataframe(df.style.format({c: "{:,.0f}" for c in df.columns if "(원)" in c} | {"운영탄소(tCO2e/yr)": "{:,.1f}",
                                  "냉매누설탄소(tCO2e/yr)": "{:,.2f}", "총탄소(tCO2e/yr)": "{:,.1f}"}),
                 hide_index=True, width="stretch")
    best = cur_rows[0]
    cur = next(e for e in cur_rows if e["role"] == "current")
    c = st.columns(4)
    c[0].metric("탄소비용 포함 LCC 1위", best["name"])
    c[1].metric("1위 LCC", _won(best["lcc_c"]), f"현재 대비 {_won(best['dlcc_vs_current'])}", delta_color="off")
    c[2].metric("현재설비 연 운영비", _won(cur["annual_cost"]))
    pbs = [e["payback"] for e in cur_rows if e["role"] != "current" and e["payback"] is not None]
    c[3].metric("최단 단순회수기간", f"{min(pbs):,.1f}년" if pbs else "회수 불가")

    fig = go.Figure()
    for sc in scen_labels:
        sub = [e for e in rows if e["scenario"] == sc]
        fig.add_bar(x=[e["name"] for e in sub], y=[e["lcc_c"] / 1e8 for e in sub], name=sc)
    fig.update_layout(barmode="group", title="설비 × 시나리오 LCC (탄소비용 포함, 억원)", yaxis_title="억원", height=400, margin=dict(t=40))
    st.plotly_chart(fig, width="stretch")

    sub = [e for e in rows if e["scenario"] == tab]
    fig = go.Figure()
    fig.add_bar(x=[e["name"] for e in sub], y=[e["op_carbon_t"] for e in sub], name="운영 탄소", marker_color="#546E7A")
    fig.add_bar(x=[e["name"] for e in sub], y=[e["ref_carbon_t"] for e in sub], name="냉매 누설 탄소", marker_color="#EF6C00")
    fig.update_layout(barmode="stack", title=f"연간 탄소 (tCO2e/yr) - {tab}", yaxis_title="tCO2e/yr", height=380, margin=dict(t=40))
    st.plotly_chart(fig, width="stretch")

    st.subheader("2. 손익분기 지도")
    names = {s["id"]: s["name"] for s in p["systems"]}
    cid = st.selectbox("후보 설비", p["candidates"], format_func=names.get, key="fsw.mapc")
    m = fs.breakeven_map(p, cid, sc_by_label[tab])
    z = [[v / 1e8 for v in r] for r in m["dlcc"]]
    fig = go.Figure(go.Heatmap(z=z, x=[_pct_label(v) for v in m["gas_pct"]], y=[_pct_label(v) for v in m["elec_pct"]],
                               colorscale="RdYlGn_r", zmid=0, colorbar=dict(title="ΔLCC(억원)"),
                               hovertemplate="가스 %{x}, 전기 %{y}<br>ΔLCC %{z:.2f}억원<extra></extra>"))
    fig.update_layout(title=f"ΔLCC = {names[cid]} - {names[p['current']]} (음수=전환 유리)", xaxis_title="가스 가격 변화(평시 대비)",
                      yaxis_title="전기 가격 변화(평시 대비)", height=420, margin=dict(t=50))
    st.plotly_chart(fig, width="stretch")
    st.caption("지도는 평시 가격 기준에서 가스·전기 가격을 각각 바꾼 격자이며 지역난방 가격은 평시로 고정, 냉방부하 배수는 위에서 고른 시나리오를 따릅니다.")
    be, base_ratio = [], {}
    for c_id in p["candidates"]:
        row = {"후보": names[c_id]}
        ev = fs.base_evals(p, c_id, sc_by_label[tab])
        for em in (1.0, 1.2):
            b = fs.breakeven_gas(p, c_id, em, sc_by_label[tab], evals=ev)
            if b is not None and b["base_price_ratio"] is not None:
                base_ratio[c_id] = b["base_price_ratio"]
            key = f"전기 {int(round((em - 1) * 100)):+d}%"
            if b is None:
                row[f"{key}: 손익분기 가스 변화"], row[f"{key}: 가스/전기 단가비"] = "-", "-"
            else:
                row[f"{key}: 손익분기 가스 변화"] = f"{b['gas_pct']:+,.0f}%" + (" 이상" if "이상" in b["direction"] else " 이하")
                row[f"{key}: 가스/전기 단가비"] = "-" if b["price_ratio"] is None else f"{b['price_ratio']:.2f}"
        be.append(row)
    st.markdown("**손익분기 가스 가격** (이 값 이상/이하에서 후보로 전환하는 편이 유리, 탄소비용 포함)")
    st.dataframe(pd.DataFrame(be), hide_index=True, width="stretch")
    ratio0 = base_ratio.get(cid, p["prices"]["gas"] / p["prices"]["elec"] if p["prices"]["elec"] > 0 else None)
    st.caption(f"현재 단가비(가스/전기, 실효단가 기준: 가스=현재설비, 전기={names[cid]}) = {'-' if ratio0 is None else f'{ratio0:.2f}'}. 음수 변화율은 현재 가격에서도 이미 전환이 유리하다는 뜻입니다.")

    st.subheader("3. 불확실성: 입력이 흔들리면 순위가 바뀌는가")
    sc_norm = {"gas": 1.0, "elec": 1.0, "district": 1.0, "cooling_load": 1.0}
    sk = _pkey(sc_norm)
    sens = _sens_c(pk, sk)
    best_c = sens["best_cand"]
    st.caption(f"평시 기준 1위: {names[sens['base'][0][0]]}. 아래는 가스·전기 가격, 히트펌프 COP, 설치비, 할인율을 한 번에 하나씩 저/고 값으로 바꾼 결과입니다 "
               f"(범위는 모두 예시값: {fs.v44()['uncertainty']['note']}).")
    srows = []
    for r in sens["rows"]:
        fmt = (lambda v: f"{v * 100:.1f}%") if r["lever"] == "discount" else (lambda v: f"×{v:g}")
        srows.append({"변수": r["label"], "저": fmt(r["low"]), "고": fmt(r["high"]),
                      "1위(저)": names[r["winner_low"]], "1위(기준)": names[r["winner_base"]], "1위(고)": names[r["winner_high"]],
                      "순위 변화": "예" if r["changed"] else "아니오",
                      f"ΔLCC 저(억원, {names[best_c]}-현재)": round(r["dlcc_low"] / 1e8, 2), "ΔLCC 고(억원)": round(r["dlcc_high"] / 1e8, 2)})
    st.dataframe(pd.DataFrame(srows), hide_index=True, width="stretch")
    fig = go.Figure()
    base_d = sens["rows"][0]["dlcc_base"] / 1e8
    for r in sorted(sens["rows"], key=lambda r: abs(r["dlcc_high"] - r["dlcc_low"])):
        lo, hi = r["dlcc_low"] / 1e8, r["dlcc_high"] / 1e8
        fig.add_bar(y=[r["label"]], x=[lo - base_d], base=[base_d], orientation="h", name="저", marker_color="#42A5F5", showlegend=False,
                    hovertemplate=f"저: ΔLCC {lo:.2f}억원<extra></extra>")
        fig.add_bar(y=[r["label"]], x=[hi - base_d], base=[base_d], orientation="h", name="고", marker_color="#EF5350", showlegend=False,
                    hovertemplate=f"고: ΔLCC {hi:.2f}억원<extra></extra>")
    fig.add_vline(x=0, line_dash="dash")
    fig.update_layout(barmode="overlay", title=f"토네이도: ΔLCC = {names[best_c]} - {names[p['current']]} (억원, 0 이하면 전환 유리)", height=320, margin=dict(t=45))
    st.plotly_chart(fig, width="stretch")
    n_mc = st.slider("동시 변동 몬테카를로 횟수", 50, 500, 150, 50, key="fsw.mc")
    mc = _mc_c(pk, sk, n_mc)
    mdf = pd.DataFrame([{"설비": names[i], "1위 확률": f"{mc['win_share'].get(i, 0) * 100:.0f}%",
                         "LCC P10(억원)": round(v[0] / 1e8, 2), "P50": round(v[1] / 1e8, 2), "P90": round(v[2] / 1e8, 2)}
                        for i, v in sorted(mc["lcc_pct"].items(), key=lambda kv: kv[1][1])])
    st.dataframe(mdf, hide_index=True, width="stretch")
    st.caption(f"삼각분포(저/기준/고)로 가스·전기·COP·설치비·할인율·냉매누설률을 동시에 흔든 {mc['n']}회 시행. "
               f"{names[best_c]}가 현재설비보다 LCC가 낮을 확률 {mc['p_switch_better'] * 100:.0f}%.")

    with st.expander("월별 부하·COP·전기요금 확인"):
        sid = st.selectbox("설비", [s["id"] for s in p["systems"]], format_func=names.get, key="fsw.mo")
        sd = fs.get_system(p, sid)
        C = fs.monthly_cops(p, sd)
        L = fs.loads_kwh(p)
        em = fs.energy_monthly(p, sd, L)
        mdf = pd.DataFrame({"월": list(range(1, 13)), "월평균 외기온(℃)": [round(x, 1) for x in p["climate"]["tm"]],
                            "난방부하(kWh)": [round(L["heat"] * w) for w in p["weights"]["heat"]],
                            "냉방부하(kWh)": [round(L["cool"] * w) for w in p["weights"]["cool"]],
                            "급탕부하(kWh)": [round(L["dhw"] * w) for w in p["weights"]["dhw"]],
                            "난방 COP/효율": [round(x, 2) for x in C["heat"]], "냉방 COP": [round(x, 2) for x in C["cool"]],
                            "전력(kWh)": [round(x) for x in em["elec"]], "가스(kWh)": [round(x) for x in em["gas"]],
                            "지역난방(kWh)": [round(x) for x in em["district"]]})
        st.dataframe(mdf, hide_index=True, width="stretch")
        ep = fs.effective_prices(p, sd, L) if p["price_mode"] == "tariff" else {}
        st.caption(f"부하 출처: {p.get('load_source')}. 난방 계절 COP {fs.seasonal_cop(p, sd, 'heat'):.2f} / 급탕 {fs.seasonal_cop(p, sd, 'dhw'):.2f} / 냉방 {fs.seasonal_cop(p, sd, 'cool'):.2f}. "
                   + ("실효단가(요금÷사용량, 세금 포함): " + ", ".join(f"{FUEL_LABEL[f]} {v:,.0f}원/kWh" for f, v in ep.items() if v) if ep else ""))

    ei = fs.emission_info()
    st.caption(f"전력 배출계수 {ei['factors']['elec']} kgCO2e/kWh (factors.json). 출처: {ei['source']}. 확인: {ei['check']['checked']}")

    csv = pd.DataFrame(fs.table_rows(rows)).to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ 결과표 CSV 내려받기", csv, file_name="fuelswitch_results.csv", mime="text/csv")

    st.subheader("가정·한계")
    Vv = fs.v44()
    st.markdown(
        "- v4.4: 전기·가스·지역난방 요금은 실요금 구조(누진제/일반용(갑)·MJ 단가·지역난방 기본+사용요금)로 계산합니다. 단 지역난방 기본요금·계절별 단가는 2차자료, 서울 도시가스 시행일과 업무용 단가는 tariffs.json과 달라 재확인이 필요하며, "
        f"시설부담금({Vv['facility_charge']['won_per_kw']:,.0f}원/kW)·COP 정격점·누설률 대표값·비냉난방 전력({Vv['elec_tariff']['non_hvac_kwh_per_household_month']:g} kWh/세대·월)·세대당 {Vv['elec_tariff']['gross_area_per_household_m2']:g}㎡는 **예시값(출처 미확인)**입니다.\n"
        "- 부하 원단위, 설치비, 수명, 유지보수율, 충전량, 평시·LNG 충격·폭염 시나리오 배수, 탄소가격은 여전히 **예시 기본값**입니다(사용자 정의 시나리오의 가스·전기·지역난방 기본 변화율만 2022년 보도된 인상률).  요금표·견적·제조사 자료·실측으로 바꿔 넣어야 합니다.\n"
        "- 이 화면은 대안을 거르는 스크리닝이며 **투자·설계·법률 자문이 아닙니다.**\n"
        "- 교육용 요금과 일반용(을) 시간대별 요금은 월 단위 모델에서 다루지 않습니다(학교는 일반용(갑)Ⅰ 근사). 주택용은 슈퍼유저·복지할인·세대별 편차를 반영하지 않고 모든 세대가 같은 사용량이라고 가정합니다. 도시가스 요금은 총발열량 기준 MJ 단가이므로 보일러 효율도 같은 기준이어야 합니다.\n"
        "- 부하는 설비와 무관한 고정값(열부하)이며 12개월 배분은 HDD/CDD 비례 근사입니다. 월평균 외기온으로 COP를 구하므로 일중 온도 변동·부분부하·실제 제상 손실은 단순화했습니다. 피크 전력은 계약전력 증설분(시설부담금)·일반용 기본요금에만 반영하고 배전 용량·설치 공간은 다루지 않습니다.\n"
        "- 현재 설비는 설치비 0(이미 설치)에서 잔여수명 후 동일 사양으로 교체한다고 가정합니다. 냉매는 연 누설만 반영하고 폐기 시 회수 손실은 제외했습니다. 전력 배출계수는 factors.json 값을 분석기간 내내 고정합니다(전력 탈탄소화 미반영).\n"
        "- LCC는 명목 현금흐름(연말)이며 에너지·탄소 가격은 상승률로 증가, 설치비는 물가로 증가합니다. 세금·금융비용·철거비는 제외했습니다.")
