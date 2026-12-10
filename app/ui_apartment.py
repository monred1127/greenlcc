"""화면: 🏢 노후 공동주택 판정 — 유지·리모델링·재건축 생애주기 비용·탄소 + 장기수선충당금 진단 (스크리닝용)."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import apartment as apt

COL = {"keep": "#546E7A", "remodel": "#EF6C00", "rebuild": "#2E7D32"}


def _won(v):
    if v is None:
        return "-"
    a = abs(v)
    return f"{v / 1e8:,.2f}억원" if a >= 1e8 else f"{v / 1e4:,.0f}만원"


def _n(label, key, val, **kw):
    return st.number_input(label, value=val, key=f"apt.{key}", **kw)


def _inputs():
    p = apt.default_inputs()
    st.caption("기본값은 1990년대 1기 신도시급 단지의 편집 가능한 예시입니다. 실제 자료로 바꿔 넣으세요.")
    with st.expander("① 단지 정보", expanded=True):
        c = st.columns(4)
        p["completion_year"] = int(_n("준공연도", "cy", 1992, step=1, min_value=1950, max_value=p["base_year"]))
        p["households"] = int(_n("세대수", "hh", 1000, step=10, min_value=10))
        p["unit_area"] = _n("세대당 전용면적(㎡)", "ua", 59.0, step=1.0, min_value=20.0)
        p["floors"] = int(_n("층수", "fl", 15, step=1, min_value=1))
        c = st.columns(4)
        p["far_now"] = _n("현재 용적률(%)", "fn", 200.0, step=5.0, min_value=50.0)
        p["far_allowed"] = _n("허용 용적률(%)", "fa", 300.0, step=5.0, min_value=50.0)
        p["site_share"] = _n("대지지분(㎡/세대)", "ss", 30.0, step=1.0, min_value=1.0)
        p["structure"] = c[3].selectbox("구조", ["벽식", "라멘", "무량판"], key="apt.st")
        c = st.columns(4)
        auto_rl = apt.remaining_life(dict(p, remaining_life=None))
        rl = c[0].number_input(f"잔여 내용연수(년, 0=자동 {auto_rl})", value=0, step=1, min_value=0, key="apt.rl",
                               help="자동 = 설계수명(벽식 50, 라멘·무량판 60) - 경과연수. 분석기간 안에 끝나면 유지안에 강제 재건축을 넣습니다.")
        p["remaining_life"] = int(rl) if rl else None
        auto = p["households"] * p["unit_area"] * 1.35
        if st.checkbox(f"연면적 직접 입력 (자동값: 세대수×전용×1.35 = {auto:,.0f}㎡)", key="apt.gfa_on"):
            p["gfa"] = _n("연면적(㎡)", "gfa", float(round(auto)), step=100.0, min_value=100.0)
    with st.expander("② 열화 지표 (선택, 0 = 미입력)"):
        c = st.columns(4)
        v = c[0].number_input("염분 함량(%)", value=0.0, step=0.01, format="%.3f", key="apt.cl", help="0.04% 초과 시 철근 부식 위험")
        p["chloride_pct"] = v or None
        v = c[1].number_input("중성화 깊이(mm)", value=0.0, step=1.0, key="apt.cb")
        p["carbonation_mm"] = v or None
        v = c[2].number_input("피복두께(mm)", value=0.0, step=1.0, key="apt.cv")
        p["cover_mm"] = v or None
        v = c[3].number_input("지하주차장 상부 방수 마지막 교체연도", value=0, step=1, key="apt.wp")
        p["waterproof_last_year"] = int(v) or None
    with st.expander("③ 장기수선충당금", expanded=True):
        c = st.columns(3)
        p["fund_rate"] = c[0].number_input("현재 적립 단가(원/㎡·월)", value=279.0, step=10.0, key="apt.fr")
        p["fund_balance"] = c[1].number_input("현재 적립 잔액(원)", value=1.5e9, step=1e8, format="%.0f", key="apt.fb")
        p["fund_guideline"] = c[2].number_input("가이드라인 단가(원/㎡·월)", value=695.3, step=10.0, key="apt.fg")
    with st.expander("④ 경제 가정"):
        c = st.columns(3)
        p["years"] = int(c[0].number_input("분석기간(년)", value=40, step=5, min_value=10, max_value=60, key="apt.yr"))
        p["discount"] = c[1].number_input("할인율(%)", value=3.0, step=0.5, key="apt.dr") / 100
        p["infl"] = c[2].number_input("공사비 물가상승률(%)", value=2.5, step=0.5, key="apt.if") / 100
        c = st.columns(3)
        p["opex_growth"] = c[0].number_input("관리·에너지비 상승률(%)", value=2.0, step=0.5, key="apt.og") / 100
        p["mgmt_cost"] = c[1].number_input("일반관리비(원/㎡·년, 연면적)", value=12000.0, step=500.0, key="apt.mc")
        p["energy_cost"] = c[2].number_input("에너지비(원/㎡·년, 연면적)", value=14000.0, step=500.0, key="apt.ec")
    with st.expander("⑤ 재건축"):
        c = st.columns(4)
        p["rebuild_cost_py"] = c[0].number_input("평당 공사비(만원/3.3㎡)", value=900.0, min_value=800.0, max_value=1300.0, step=50.0, key="apt.rc")
        p["sale_price_py"] = c[1].number_input("일반분양가(만원/3.3㎡)", value=3200.0, step=50.0, key="apt.sp")
        p["member_price_py"] = c[2].number_input("조합원 분양가(만원/3.3㎡)", value=2900.0, step=50.0, key="apt.mp")
        v = c[3].number_input("종전자산 평가액(원/세대, 0=대지지분×토지단가+감가 건물가치로 추정)", value=0.0, step=1e7, format="%.0f", key="apt.pv")
        p["prior_value"] = v or None
        c = st.columns(4)
        p["rebuild_years"] = c[0].number_input("공사기간(년)", value=4.0, step=0.5, key="apt.ry")
        p["rent_month"] = c[1].number_input("이주기간 임차비용(원/월)", value=1.0e6, step=1e5, format="%.0f", key="apt.rm")
        p["other_cost_pct"] = c[2].number_input("기타사업비(공사비 대비 %)", value=25.0, step=1.0, key="apt.oc")
        p["land_price"] = c[3].number_input("토지단가(만원/㎡, 종전자산 추정용)", value=800.0, step=50.0, key="apt.lp")
        p["asset_gain_py"] = st.number_input("자산가치 상승분(만원/3.3㎡, 재건축·리모델링 후 세대 가치 증가, 기본 0)", value=0.0, step=100.0, key="apt.ag")
    with st.expander("⑥ 리모델링"):
        c = st.columns(4)
        p["remodel_cost_m2"] = c[0].number_input("㎡당 공사비(원)", value=1.8e6, step=1e5, format="%.0f", key="apt.mm")
        p["extra_units"] = int(c[1].number_input("증축 세대수(수평/별동, 최대 15%)", value=150, step=10, min_value=0, key="apt.eu"))
        p["remodel_years"] = c[2].number_input("공사기간(년)", value=2.5, step=0.5, key="apt.mry")
        p["remodel_other_pct"] = c[3].number_input("기타사업비(%)", value=15.0, step=1.0, key="apt.mo")
        p["remodel_life_ext"] = int(st.number_input("리모델링 후 수명 연장(년)", value=25, step=5, min_value=0, key="apt.rx"))
    return p


def page_apartment(inp=None):
    st.header("🏢 노후 공동주택 판정")
    st.caption("유지 · 리모델링 · 재건축 생애주기 비용·탄소 스크리닝 + 장기수선충당금 진단 (자문 아님)")
    p = _inputs()
    if p["far_allowed"] <= 0 or p["far_now"] <= 0:
        st.error("용적률은 0보다 커야 합니다.")
        return
    R = apt.run_all(p)
    S, fc, fg, rb = R["scenarios"], R["fund_current"], R["fund_guideline"], R["rebuild"]

    for w in R["warnings"]:
        st.warning(w)
    if S["keep"]["forced_year"]:
        st.info(f"잔여 내용연수가 분석기간 안에 끝납니다: 유지안은 {S['keep']['forced_year']}년에 재건축(분담금·이주비·탄소 동일 논리, 시기 지연·물가 반영)을 하는 것으로 계산합니다.")

    st.subheader("1. 장기수선 진단")
    c = st.columns(4)
    c[0].metric("충당금 최초 부족 연도", f"{fc['first_shortfall_year']}년" if fc["first_shortfall_year"] else f"{p['years']}년 내 없음")
    c[1].metric("세대당 부족액(명목)", _won(fc["shortfall_hh_nominal"]))
    c[2].metric("세대당 부족액(현재가치)", _won(fc["shortfall_hh_pv"]))
    c[3].metric("필요 단가(원/㎡·월)", f"{fc['required_rate']:,.0f}",
                f"기간 평준화 {fc['levelized_rate']:,.0f} · 현재 {p['fund_rate']:,.0f} · 가이드라인 {p['fund_guideline']:,.1f}", delta_color="off",
                help="필요 단가 = 분석기간 내내 잔액이 음수가 되지 않는 최소 단가(초기 집중 수선에 좌우됨). 기간 평준화 = 기간 말 잔액이 0이 되는 단가.")
    fig = go.Figure()
    yrs = [p["base_year"] + r["t"] for r in fc["rows"]]
    fig.add_scatter(x=yrs, y=[r["balance"] / 1e8 for r in fc["rows"]], name=f"현재 단가 {p['fund_rate']:,.0f}", line=dict(color="#C62828"))
    fig.add_scatter(x=yrs, y=[r["balance"] / 1e8 for r in fg["rows"]], name=f"가이드라인 {p['fund_guideline']:,.1f}", line=dict(color="#1565C0"))
    fig.add_hline(y=0, line_color="black")
    fig.update_layout(title="장기수선충당금 잔액 (억원, 명목)", xaxis_title="연도", yaxis_title="억원", height=380, margin=dict(t=40))
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("2. 재건축 분담금")
    c = st.columns(4)
    c[0].metric("비례율", f"{rb['proportional_rate'] * 100:,.1f}%")
    c[1].metric("권리가액(세대당)", _won(rb["rights_value"]))
    c[2].metric("분담금(세대당)", _won(rb["contribution"]), "음수 = 환급", delta_color="off")
    c[3].metric("신축 세대수", f"{rb['new_units']:,}", f"일반분양 {rb['add_units']:,}", delta_color="off")
    st.dataframe(pd.DataFrame([{"종후자산 총액": _won(rb["post_total"]), "총사업비": _won(rb["total_cost"]), "종전자산 총액": _won(rb["pre_total"]),
                                "조합원 분양가(세대)": _won(rb["member_unit_price"])}]), hide_index=True, use_container_width=True)
    sens = apt.rebuild_sensitivity(p)
    df = pd.DataFrame(sens).pivot(index="cost_py", columns="far", values="contribution") / 1e8
    df.index = [f"{int(i):,}만원/평" for i in df.index]
    df.columns = [f"용적률 {c:g}%" for c in df.columns]
    st.caption("분담금 민감도 (세대당, 억원): 공사비 × 용적률")
    st.dataframe(df.style.format("{:,.2f}"), use_container_width=True)

    st.subheader("3. 3안 생애주기 비교")
    rows = []
    for k in ("keep", "remodel", "rebuild"):
        s = S[k]
        rows.append({"안": s["label"], "세대당 NPV(만원)": s["npv_hh"] / 1e4,
                     "수선비": s["pv_by_cat"]["repair"] / 1e4, "분담금·공사비": (s["pv_by_cat"]["contribution"] + s["pv_by_cat"]["construction"]) / 1e4,
                     "이주비": s["pv_by_cat"]["relocation"] / 1e4, "관리·에너지": (s["pv_by_cat"]["mgmt"] + s["pv_by_cat"]["energy"]) / 1e4,
                     "잔존가치·자산가치(차감)": (s["pv_by_cat"]["residual"] + s["pv_by_cat"]["asset"]) / 1e4,
                     "내재탄소(tCO2e)": s["embodied_t"], "운영탄소(tCO2e)": s["operational_t"], "총탄소(tCO2e)": s["carbon_t"],
                     "탄소 포함 세대당 총비용(만원)": s["total_with_carbon_hh"] / 1e4,
                     "갈림길 연도(유지 누적비용 추월)": s["crossover_year"] if s["crossover_year"] else "-"})
    st.dataframe(pd.DataFrame(rows).style.format({c: "{:,.0f}" for c in ("세대당 NPV(만원)", "수선비", "분담금·공사비", "이주비", "관리·에너지", "잔존가치·자산가치(차감)", "내재탄소(tCO2e)", "운영탄소(tCO2e)", "총탄소(tCO2e)", "탄소 포함 세대당 총비용(만원)")}),
                 hide_index=True, use_container_width=True)
    fig = go.Figure()
    for k in ("keep", "remodel", "rebuild"):
        fig.add_scatter(x=[p["base_year"] + t for t in range(p["years"] + 1)], y=[v / 1e8 for v in S[k]["cum_pv"]], name=S[k]["label"], line=dict(color=COL[k]))
    fig.update_layout(title="세대당 누적 비용 (현재가치, 억원)", xaxis_title="연도", yaxis_title="억원", height=400, margin=dict(t=40))
    st.plotly_chart(fig, use_container_width=True)
    st.info(R["text"])

    csv = pd.DataFrame(apt.yearly_table(p, R)).to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ 연도별 표 CSV 내려받기", csv, file_name="apartment_yearly.csv", mime="text/csv")

    st.subheader("가정·한계")
    st.markdown(
        "- 수선 항목·주기·단가, 탄소 원단위, 분양가 등은 **예시 기본값**입니다. K-apt, 단지의 장기수선계획서, 안전진단·감정평가·시공사 견적으로 바꿔 넣어야 합니다.\n"
        "- 이 화면은 대안을 거르는 스크리닝이며 **투자·조합 의사결정 자문이 아닙니다.**\n"
        "- 잔존가치는 선형(잔여수명/설계수명 × 신축 공사비/㎡ × 연면적)이며 분석기간 말에 차감합니다. 자산가치 상승분은 입력 시에만 반영합니다(기본 0). 세금, 금융비용, 이주 중 탄소, 전력 탈탄소화는 반영하지 않았습니다. 분담금은 현재 가격 기준 산식의 단순 모형입니다.")
