"""화면: 🖥️ AI 데이터센터 사전검토 — 전력·냉각·물·탄소·비용·전원조달·폐열·입지 점검 (스크리닝용)."""
import copy

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import datacenter as dc

COL = ["#546E7A", "#1565C0", "#EF6C00", "#2E7D32"]
_OPT_COLS = {"name": "방식", "cool_design": "냉각 kW/IT kW(설계)", "cool_econ": "냉각 kW/IT kW(외기냉방)", "econ_threshold_c": "외기냉방 기준 외기온(℃)",
             "fan_share": "서버 팬 비중(IT 대비)", "wue_l_kwh": "WUE(L/kWh)", "capex_eok_per_mw": "설비투자(억원/MW)",
             "min_rack_kw": "권장 랙 하한(kW)", "max_rack_kw": "랙 상한(kW)", "heat_share": "폐열 회수율(IT열 대비)", "load_kn_m2": "요구 바닥하중(kN/㎡)"}


def _n(label, key, val, **kw):
    return st.number_input(label, value=val, key=f"dc.{key}", **kw)


def _edit_options(d):
    """냉각방식 표를 편집 가능한 data_editor로 보여주고 옵션 리스트로 되돌린다."""
    base = d["cooling_options"]
    df = pd.DataFrame([{k: o.get(k) for k in _OPT_COLS} for o in base]).rename(columns=_OPT_COLS)
    ed = st.data_editor(df, hide_index=True, use_container_width=True, disabled=["방식"], key="dc.opts")
    inv = {v: k for k, v in _OPT_COLS.items()}
    out = []
    for o, (_, row) in zip(base, ed.iterrows()):
        n = copy.deepcopy(o)
        for lab, key in inv.items():
            v = row[lab]
            if key == "name":
                continue
            n[key] = None if pd.isna(v) else float(v)
        out.append(n)
    return out


def _inputs(d):
    p = dc.default_inputs()
    st.caption("기본값은 편집 가능한 예시입니다(출처·가정은 app/data/datacenter_defaults.json의 note). 실제 견적·요금·기상자료로 바꿔 넣으세요.")
    with st.expander("① 부하·부지", expanded=True):
        c = st.columns(4)
        p["it_mw"] = _n("IT 부하(MW)", "it", 20.0, step=1.0, min_value=0.5)
        p["rack_kw"] = _n("랙 밀도(kW/랙)", "rk", d["rack"]["default_kw"], step=5.0, min_value=d["rack"]["min_kw"], max_value=d["rack"]["max_kw"])
        p["util"] = _n("평균 가동률(%)", "ut", 70.0, step=5.0, min_value=10.0, max_value=100.0) / 100
        p["region"] = c[3].selectbox("입지 지역", ["수도권", "비수도권"], key="dc.rg")
        c = st.columns(4)
        p["gfa_m2"] = _n("연면적(㎡, 전력이용밀도 계산용)", "gfa", 20000.0, step=1000.0, min_value=100.0)
        p["grid_spare_mw"] = _n("인근 계통 접속 여유(MW)", "gs", 30.0, step=5.0, min_value=0.0)
        p["sigma_c"] = _n("외기온 일변동 σ(℃)", "sg", d["climate"]["sigma_c"], step=0.5, min_value=1.0)
        p["other_loss"] = _n("UPS·배전·조명 손실(IT 대비)", "ol", d["general"]["other_loss_per_it"], step=0.01, min_value=0.0, format="%.2f")
    with st.expander("② 전기요금·탄소"):
        c = st.columns(2)
        p["tariff"] = c[0].number_input("전기요금(원/kWh)", value=float(d["general"]["tariff_won_kwh"]), step=5.0, key="dc.tf",
                                         help="산업용 평균 예시. 한전 요금표로 교체하세요.")
        p["grid_factor"] = c[1].number_input("계통 배출계수(kgCO2e/kWh)", value=float(dc.grid_factor()), step=0.01, format="%.4f", key="dc.gf",
                                              help="factors.json의 KR 전력계수가 기본값입니다.")
    with st.expander("③ 냉각방식 가정 (표에서 직접 수정)", expanded=False):
        opts = _edit_options(d)
    with st.expander("④ 전원 조달·가동 지연"):
        c = st.columns(4)
        names = {o["id"]: o["name"] for o in d["power_options"]}
        p["power_id"] = c[0].selectbox("점검표에 사용할 전원안", list(names), format_func=names.get, key="dc.pw")
        p["ppa_share"] = c[1].number_input("PPA 재생 비중(%)", value=50.0, step=5.0, min_value=0.0, max_value=100.0, key="dc.ps") / 100
        p["target_months"] = c[2].number_input("목표 가동까지(개월)", value=float(d["delay"]["target_months"]), step=3.0, min_value=0.0, key="dc.tm")
        p["monthly_margin_eok"] = c[3].number_input("지연 1개월당 손실 마진(억원)", value=float(d["delay"]["monthly_margin_eok"]), step=0.5, min_value=0.0, key="dc.mm")
        st.caption("전원안별 비용·배출·확보기간 예시는 JSON에서 수정할 수 있습니다.")
    with st.expander("⑤ 폐열"):
        c = st.columns(4)
        p["heat_util"] = c[0].number_input("연중 열수요 이용률(%)", value=d["waste_heat"]["utilization"] * 100, step=5.0, min_value=0.0, max_value=100.0, key="dc.hu") / 100
        p["mwh_th_per_hh"] = c[1].number_input("세대 난방(MWh_th/세대·년)", value=float(d["waste_heat"]["mwh_th_per_household_year"]), step=0.5, min_value=0.5, key="dc.hh")
        p["replace_district_heat"] = c[2].checkbox("지역난방 대체로 탄소 상쇄", value=True, key="dc.rd")
        p["has_heat_customer"] = c[3].checkbox("인근 열수요처 있음", value=True, key="dc.hc")
    with st.expander("⑥ 기존 건물 전환"):
        p["convert"] = st.checkbox("기존 건물을 전환해 사용", value=False, key="dc.cv")
        c = st.columns(2)
        p["height_m"] = c[0].number_input("층고(m)", value=d["building"]["default_height_m"], step=0.1, min_value=2.0, key="dc.hm")
        p["load_kn_m2"] = c[1].number_input("바닥 허용하중(kN/㎡)", value=d["building"]["default_load_kn_m2"], step=1.0, min_value=1.0, key="dc.ld")
    return p, opts


def _icon(s):
    return {"pass": "✅ 충족", "warn": "⚠️ 확인 필요"}[s]


def page_datacenter(inp=None):
    st.header("🖥️ AI 데이터센터 사전검토")
    st.caption("전력·냉각·물·탄소·비용·입지 사전 스크리닝 (자문 아님, 모든 기본값은 편집 가능한 예시)")
    d = dc.defaults()
    p, opts = _inputs(d)
    names = {o["id"]: o["name"] for o in opts}
    ids = ["(추천)"] + list(names)
    sel = st.selectbox("분석 기준 냉각방식 (폐열·점검표·건물 전환·전원안 계산에 사용)", ids, format_func=lambda x: x if x == "(추천)" else names[x], key="dc.sel")
    p["cooling_id"] = None if sel == "(추천)" else sel
    R = dc.run_all(p, opts)
    rows, rec, S = R["cooling"], R["recommended"], R["selected"]
    for w in R["warnings"]:
        st.warning(w)

    st.subheader("1. 냉각방식 비교")
    if rec:
        st.success(f"랙 {p['rack_kw']:.0f}kW 밀도 권장 냉각방식(권장 범위 내 연 총비용 최저): **{rec['name']}** — PUE {rec['pue']:.2f}, TUE {rec['tue']:.2f}")
    c = st.columns(4)
    c[0].metric("PUE (분석 기준)", f"{S['pue']:.3f}", f"외기냉방 {S['econ_fraction']*100:.0f}% 시간", delta_color="off")
    c[1].metric("TUE (분석 기준)", f"{S['tue']:.3f}", "서버 팬 전력 제외 기준", delta_color="off")
    c[2].metric("설비 전력량", f"{S['mwh']/1000:,.1f} GWh/년")
    c[3].metric("전기료", f"{S['cost_eok']:,.0f}억원/년")
    tbl = pd.DataFrame([{"방식": r["name"], "랙 적합": "적합" if r["suitable"] else "부적합", "권장 범위": "O" if r["in_range"] else "-",
                         "외기냉방 비율(%)": r["econ_fraction"] * 100, "PUE": r["pue"], "TUE": r["tue"], "전력량(MWh/년)": r["mwh"],
                         "전기료(억원/년)": r["cost_eok"], "탄소(tCO2e/년)": r["carbon_t"], "물(m3/년)": r["water_m3"],
                         "설비투자(억원)": r["capex_eok"], "연 총비용(억원)": r["total_ann_eok"]} for r in rows])
    st.dataframe(tbl.style.format({"외기냉방 비율(%)": "{:.0f}", "PUE": "{:.3f}", "TUE": "{:.3f}", "전력량(MWh/년)": "{:,.0f}", "전기료(억원/년)": "{:,.1f}",
                                   "탄소(tCO2e/년)": "{:,.0f}", "물(m3/년)": "{:,.0f}", "설비투자(억원)": "{:,.1f}", "연 총비용(억원)": "{:,.1f}"}),
                 hide_index=True, use_container_width=True)
    fig = go.Figure()
    fig.add_bar(x=[r["name"] for r in rows], y=[r["cost_eok"] for r in rows], name="전기료", marker_color=COL[1])
    fig.add_bar(x=[r["name"] for r in rows], y=[r["capex_ann_eok"] for r in rows], name="설비 연환산", marker_color=COL[2])
    fig.update_layout(barmode="stack", title="연 총비용 (억원)", height=340, margin=dict(t=40), yaxis_title="억원")
    st.plotly_chart(fig, use_container_width=True)
    st.caption("TUE = PUE × ITUE, ITUE = 1/(1 - 서버 팬 비중). 액체·액침냉각은 서버 팬 전력이 줄어 PUE 개선폭보다 TUE 개선폭이 큽니다.")

    st.subheader("2. 전원 조달안 비교")
    pw = pd.DataFrame([{"전원안": r["name"], "단가(원/kWh)": r["cost_won_kwh"], "전기료(억원/년)": r["energy_cost_eok"], "배출계수(kg/kWh)": r["carbon_kg_kwh"],
                        "탄소(tCO2e/년)": r["carbon_t"], "확보기간(개월)": r["lead_months"], "지연(개월)": r["delay_months"],
                        "전력 확보 지연 비용(억원)": r["delay_cost_eok"], "1년차 전기료+지연(억원)": r["energy_cost_eok"] + r["delay_cost_eok"]} for r in R["power"]])
    st.dataframe(pw.style.format({"단가(원/kWh)": "{:,.0f}", "전기료(억원/년)": "{:,.1f}", "배출계수(kg/kWh)": "{:.3f}", "탄소(tCO2e/년)": "{:,.0f}",
                                  "확보기간(개월)": "{:.0f}", "지연(개월)": "{:.0f}", "전력 확보 지연 비용(억원)": "{:,.1f}", "1년차 전기료+지연(억원)": "{:,.1f}"}),
                 hide_index=True, use_container_width=True)
    st.caption(f"지연 비용 = max(0, 확보기간 - 목표 {p['target_months']:.0f}개월) × 월 손실 마진 {p['monthly_margin_eok']:.1f}억원 (입력 가정).")

    st.subheader("3. 폐열 활용 (45℃급)")
    h = R["heat"]
    c = st.columns(4)
    c[0].metric("회수 열량", f"{h['mwh_th']:,.0f} MWh_th/년")
    c[1].metric("난방 가능 세대", f"{h['households']:,.0f} 세대", f"{p['mwh_th_per_hh']:.1f} MWh_th/세대·년 기준", delta_color="off")
    c[2].metric("탄소 상쇄", f"{h['offset_t']:,.0f} tCO2e/년")
    c[3].metric("회수열/IT에너지", f"{h['heat_ratio']*100:.0f}%")
    st.caption("공랭 방식은 회수 열이 거의 없습니다. 45℃ 온수는 지역난방 공급온도보다 낮아 열펌프 승온이 필요할 수 있으며 이 전력은 반영하지 않았습니다.")

    st.subheader("4. 전력계통영향평가 사전점검 (참고용)")
    ck = R["checklist"]
    st.warning(ck["label"])
    c = st.columns(3)
    c[0].metric("점검표 점수", f"{ck['total']:.1f} / 100")
    c[1].metric(f"통과 기준({p['region']})", f"{ck['pass_line']:.0f}")
    c[2].metric("판정(자체 가정)", "충족" if ck["passed"] else "미달")
    ct = pd.DataFrame(ck["items"])
    st.dataframe(ct.style.format({"점수": "{:.0f}", "배점비중": "{:.0f}"}), hide_index=True, use_container_width=True)

    if R["building"]:
        st.subheader("5. 기존 건물 전환 점검")
        b = R["building"]
        c = st.columns(2)
        c[0].metric("층고", _icon(b["height_status"]), b["height_note"], delta_color="off")
        c[1].metric("바닥 하중", _icon(b["load_status"]), b["load_note"], delta_color="off")
        st.caption("액침 탱크 등은 하중이 커서 구조검토가 필요합니다. 이 점검은 구조·소방 검토를 대체하지 않습니다.")

    csv = pd.DataFrame(dc.csv_rows(R)).to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ 결과 CSV 내려받기", csv, file_name="datacenter_precheck.csv", mime="text/csv")

    st.subheader("가정·한계")
    st.markdown(
        "- 모든 기본값(냉각 전력비, WUE, 설비투자, 전원 단가·납기, 점검표 배점)은 **편집 가능한 예시**입니다. 벤더 견적·한전 요금표·기상 자료·고시 원문으로 바꿔 넣어야 합니다.\n"
        "- 외기냉방 시간은 지역별 월평균 외기온 + 정규분포(σ) 근사입니다. 습도·습구온도, 부분 외기냉방 구간은 반영하지 않았습니다.\n"
        "- 점검표는 **참고용 자체 점검표이며 공식 평가가 아닙니다**(세부 매뉴얼 2027년 초 예정, 2026-11-16 시행 운영규정 기준). 통과 점수 75/70 외 배점·구간은 자체 가정입니다.\n"
        "- 이 화면은 대안을 거르는 스크리닝이며 **투자·설계·인허가 자문이 아닙니다.**")
