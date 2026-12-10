"""화면: 🔥 에너지비용 충격·연료전환 LCC (스크리닝)."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import fuelswitch as fs

SYS_COLS = ["id", "name", "heat_fuel", "heat_eff", "hybrid_fuel", "hybrid_eff", "hybrid_share", "dhw_fuel", "dhw_eff",
            "cool_fuel", "cool_eff", "capex_per_kw", "life", "maint_pct", "refrigerant", "charge_kg_per_kw", "gwp",
            "leak_pct", "subsidy_eligible"]
FUEL_LABEL = {"gas": "도시가스", "elec": "전기", "district": "지역난방"}


def _won(v):
    if v is None:
        return "-"
    a = abs(v)
    return f"{v / 1e8:,.2f}억원" if a >= 1e8 else f"{v / 1e4:,.0f}만원"


def _systems_editor(D):
    df = pd.DataFrame(D["systems"])[SYS_COLS]
    ed = st.data_editor(
        df, key="fsw.sys", num_rows="fixed", hide_index=True, use_container_width=True,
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
    systems = []
    for rec in ed.to_dict("records"):
        rec["subsidy_eligible"] = bool(rec["subsidy_eligible"])
        rec["life"] = max(1, int(rec["life"]))
        rec["note"] = notes.get(rec["id"], "")
        systems.append(rec)
    return systems


def _inputs():
    D = fs.defaults()
    types = D["building_types"]
    with st.expander("① 건물·부하", expanded=True):
        c = st.columns(3)
        bt = c[0].selectbox("건물 유형", list(types), format_func=lambda k: types[k]["label"], key="fsw.bt")
        p = fs.default_inputs(bt)
        p["area"] = c[1].number_input("연면적(㎡)", value=1000.0, min_value=10.0, step=100.0, key=f"fsw.area")
        p["peak_w_m2"] = c[2].number_input("설계 피크부하(W/㎡)", value=float(types[bt]["peak_w_m2"]), min_value=10.0, step=5.0, key=f"fsw.peak.{bt}",
                                         help="설비 용량(kW)과 설치비·냉매 충전량 산정에 씁니다.")
        c = st.columns(3)
        p["loads"]["heat"] = c[0].number_input("난방부하(kWh_th/㎡·yr)", value=float(types[bt]["heat"]), min_value=0.0, step=1.0, key=f"fsw.h.{bt}")
        p["loads"]["cool"] = c[1].number_input("냉방부하(kWh_th/㎡·yr)", value=float(types[bt]["cool"]), min_value=0.0, step=1.0, key=f"fsw.c.{bt}")
        p["loads"]["dhw"] = c[2].number_input("급탕부하(kWh_th/㎡·yr)", value=float(types[bt]["dhw"]), min_value=0.0, step=1.0, key=f"fsw.w.{bt}")
        st.caption(f"예시 기본값입니다: {types[bt]['note']}. EnergyPlus 등 시뮬레이션 결과가 있으면 그 값(열부하)으로 바꿔 넣으세요.")
    with st.expander("② 설비 옵션 표 (편집 가능)"):
        st.caption("효율/COP는 계절 평균, 설치비는 난방·냉방·급탕 일체(원/kW). 값은 모두 예시이며 견적·제조사 자료로 교체하세요.")
        p["systems"] = _systems_editor(D)
    ids = [s["id"] for s in p["systems"]]
    names = {s["id"]: s["name"] for s in p["systems"]}
    with st.expander("③ 현재·후보 설비", expanded=True):
        c = st.columns(3)
        p["current"] = c[0].selectbox("현재 설비", ids, format_func=names.get, key="fsw.cur")
        p["candidates"] = c[1].multiselect("후보 설비", [i for i in ids if i != p["current"]],
                                          default=[i for i in D_default_candidates(ids, p["current"])], format_func=names.get, key=f"fsw.cand.{p['current']}")
        p["current_remaining_life"] = int(c[2].number_input("현재 설비 잔여수명(년)", value=int(D["economics"]["current_remaining_life"]), min_value=1, step=1, key="fsw.rem"))
    with st.expander("④ 가격·경제성·보조금"):
        c = st.columns(3)
        for col, f in zip(c, fs.FUELS):
            p["prices"][f] = col.number_input(f"{D['prices'][f]['label']} 단가(원/kWh)", value=float(D["prices"][f]["won_per_kwh"]), min_value=0.0, step=5.0, key=f"fsw.pr.{f}",
                                              help=D["prices"][f]["note"])
        e = D["economics"]
        c = st.columns(4)
        p["years"] = int(c[0].number_input("분석기간(년)", value=int(e["years"]), min_value=5, max_value=50, step=1, key="fsw.yr"))
        p["discount"] = c[1].number_input("할인율(%)", value=e["discount"] * 100, step=0.5, key="fsw.dr") / 100
        p["infl"] = c[2].number_input("물가상승률(%)", value=e["infl"] * 100, step=0.5, key="fsw.if") / 100
        p["energy_esc"] = c[3].number_input("에너지가격 상승률(%/년)", value=e["energy_esc"] * 100, step=0.5, key="fsw.ee") / 100
        c = st.columns(4)
        p["carbon_price"] = c[0].number_input("탄소가격(원/tCO2e)", value=float(e["carbon_price"]), min_value=0.0, step=1000.0, key="fsw.cp")
        p["carbon_esc"] = c[1].number_input("탄소가격 상승률(%/년)", value=e["carbon_esc"] * 100, step=0.5, key="fsw.ce") / 100
        p["subsidy_pct"] = c[2].number_input("히트펌프 보조금(% capex)", value=0.0, min_value=0.0, max_value=100.0, step=5.0, key="fsw.sp")
        p["subsidy_won"] = c[3].number_input("히트펌프 보조금(정액, 원/설비)", value=0.0, min_value=0.0, step=100000.0, format="%.0f", key="fsw.sw",
                                          help="보조금 대상 체크된 설비에 각각 적용. 보조금률과 정액은 합산하되 설치비를 넘지 않습니다.")
    with st.expander("⑤ 사용자 정의 시나리오"):
        c = st.columns(4)
        g = c[0].number_input("가스 가격 변화(%)", value=30.0, step=10.0, key="fsw.ug")
        el = c[1].number_input("전기 가격 변화(%)", value=10.0, step=5.0, key="fsw.ue")
        d = c[2].number_input("지역난방 가격 변화(%)", value=20.0, step=5.0, key="fsw.ud")
        cl = c[3].number_input("냉방부하 변화(%)", value=15.0, step=5.0, key="fsw.uc")
        p["scenarios"].append({"id": "custom", "label": "사용자 정의", "gas": 1 + g / 100, "elec": 1 + el / 100,
                               "district": 1 + d / 100, "cooling_load": 1 + cl / 100, "note": "사용자 입력"})
    return p


def D_default_candidates(ids, current):
    pref = ["district_heat", "ehp", "geo_hp", "hybrid", "elec_boiler"]
    return [i for i in pref if i in ids and i != current]


def page_fuelswitch(inp=None):
    st.header("🔥 에너지비용 충격·연료전환 LCC")
    st.caption("가스·전기 가격 충격 시나리오에서 난방·냉방·급탕 설비 교체안의 생애주기비용·탄소(냉매 누설 포함)·손익분기 가격 비교 (스크리닝, 자문 아님)")
    p = _inputs()
    if not p["candidates"]:
        st.info("후보 설비를 하나 이상 선택하세요.")
        return
    rows = fs.run_all(p)
    scen_labels = [s["label"] for s in p["scenarios"]]
    sc_by_label = {s["label"]: s for s in p["scenarios"]}

    st.subheader("1. 시나리오별 순위·비용")
    tab = st.radio("시나리오", scen_labels, horizontal=True, key="fsw.sc")
    cur_rows = sorted([e for e in rows if e["scenario"] == tab], key=lambda e: e["rank"])
    df = pd.DataFrame(fs.table_rows(cur_rows)).drop(columns=["시나리오"])
    st.dataframe(df.style.format({c: "{:,.0f}" for c in df.columns if "(원)" in c} | {"운영탄소(tCO2e/yr)": "{:,.1f}",
                                  "냉매누설탄소(tCO2e/yr)": "{:,.2f}", "총탄소(tCO2e/yr)": "{:,.1f}"}),
                 hide_index=True, use_container_width=True)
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
    st.plotly_chart(fig, use_container_width=True)

    sub = [e for e in rows if e["scenario"] == tab]
    fig = go.Figure()
    fig.add_bar(x=[e["name"] for e in sub], y=[e["op_carbon_t"] for e in sub], name="운영 탄소", marker_color="#546E7A")
    fig.add_bar(x=[e["name"] for e in sub], y=[e["ref_carbon_t"] for e in sub], name="냉매 누설 탄소", marker_color="#EF6C00")
    fig.update_layout(barmode="stack", title=f"연간 탄소 (tCO2e/yr) - {tab}", yaxis_title="tCO2e/yr", height=380, margin=dict(t=40))
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("2. 손익분기 지도")
    names = {s["id"]: s["name"] for s in p["systems"]}
    cid = st.selectbox("후보 설비", p["candidates"], format_func=names.get, key="fsw.mapc")
    m = fs.breakeven_map(p, cid, sc_by_label[tab])
    z = [[v / 1e8 for v in r] for r in m["dlcc"]]
    fig = go.Figure(go.Heatmap(z=z, x=[f"{v:+d}%" for v in m["gas_pct"]], y=[f"{v:+d}%" for v in m["elec_pct"]],
                               colorscale="RdYlGn_r", zmid=0, colorbar=dict(title="ΔLCC(억원)"),
                               hovertemplate="가스 %{x}, 전기 %{y}<br>ΔLCC %{z:.2f}억원<extra></extra>"))
    fig.update_layout(title=f"ΔLCC = {names[cid]} - {names[p['current']]} (음수=전환 유리)", xaxis_title="가스 가격 변화(평시 대비)",
                      yaxis_title="전기 가격 변화(평시 대비)", height=420, margin=dict(t=50))
    st.plotly_chart(fig, use_container_width=True)
    st.caption("지도는 평시 가격 기준에서 가스·전기 가격을 각각 바꾼 격자이며 지역난방 가격은 평시로 고정, 냉방부하 배수는 위에서 고른 시나리오를 따릅니다.")
    be = []
    for c_id in p["candidates"]:
        row = {"후보": names[c_id]}
        for em in (1.0, 1.2):
            b = fs.breakeven_gas(p, c_id, em, sc_by_label[tab])
            key = f"전기 {int(round((em - 1) * 100)):+d}%"
            if b is None:
                row[f"{key}: 손익분기 가스 변화"], row[f"{key}: 가스/전기 단가비"] = "-", "-"
            else:
                row[f"{key}: 손익분기 가스 변화"] = f"{b['gas_pct']:+,.0f}%" + (" 이상" if "이상" in b["direction"] else " 이하")
                row[f"{key}: 가스/전기 단가비"] = f"{b['price_ratio']:.2f}"
        be.append(row)
    st.markdown("**손익분기 가스 가격** (이 값 이상/이하에서 후보로 전환하는 편이 유리, 탄소비용 포함)")
    st.dataframe(pd.DataFrame(be), hide_index=True, use_container_width=True)
    st.caption(f"현재 단가비(가스/전기) = {p['prices']['gas'] / p['prices']['elec']:.2f}. 음수 변화율은 현재 가격에서도 이미 전환이 유리하다는 뜻입니다.")

    csv = pd.DataFrame(fs.table_rows(rows)).to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ 결과표 CSV 내려받기", csv, file_name="fuelswitch_results.csv", mime="text/csv")

    st.subheader("가정·한계")
    st.markdown(
        "- 부하, 계절 COP, 설치비, 수명, 유지보수율, 냉매(충전량·GWP·누설률), 에너지 단가, 시나리오 배수, 탄소가격은 모두 **예시 기본값**입니다. 요금표·견적·제조사 자료·실측으로 바꿔 넣어야 합니다.\n"
        "- 이 화면은 대안을 거르는 스크리닝이며 **투자·설계·법률 자문이 아닙니다.**\n"
        "- 전기는 평균 단가 하나로 계산해 누진제·계시별 요금·기본요금·계약전력은 반영하지 않았습니다. 지역난방은 접속 가능 여부와 기본요금을 다루지 않습니다.\n"
        "- 부하는 설비와 무관한 고정값(열부하)으로 두고 효율로만 환산했습니다. 히트펌프의 외기온 의존, 제상, 피크 전력 증가, 배전 용량, 설치 공간은 반영하지 않았습니다.\n"
        "- 현재 설비는 설치비 0(이미 설치)에서 잔여수명 후 동일 사양으로 교체한다고 가정합니다. 냉매는 연 누설만 반영하고 폐기 시 회수 손실은 제외했습니다. 전력 배출계수는 factors.json 값을 분석기간 내내 고정합니다(전력 탈탄소화 미반영).\n"
        "- LCC는 명목 현금흐름(연말)이며 에너지·탄소 가격은 상승률로 증가, 설치비는 물가로 증가합니다. 세금·금융비용·철거비는 제외했습니다.")
