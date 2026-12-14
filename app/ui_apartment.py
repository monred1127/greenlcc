"""화면: 🏢 노후 공동주택 판정 — 유지·리모델링·재건축 생애주기 비용·탄소 + 장기수선충당금 진단 (스크리닝용)."""
import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import apartment as apt

@st.cache_data(show_spinner=False, max_entries=32)
def _run_all(p):
    """run_all 결과 캐시: 입력 dict 가 같으면(다운로드 등 입력과 무관한 재실행) 다시 계산하지 않는다."""
    return apt.run_all(p)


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
    D = apt.defaults()                       # 위젯 기본값은 core 기본 입력·JSON 에서 가져온다(중복 하드코딩 금지)
    lim, fb = D["limits"], D["fund_benchmarks"]
    gx = D["area"]["gfa_per_exclusive"]
    mult, rates = D["repair_cost_multiplier"], apt.required_rates()
    st.caption("기본값은 1990년대 1기 신도시급 단지의 편집 가능한 예시입니다. 실제 자료로 바꿔 넣으세요.")
    with st.expander("① 단지 정보", expanded=True):
        c = st.columns(4)
        p["completion_year"] = int(_n("준공연도", "cy", p["completion_year"], step=1, min_value=1950, max_value=p["base_year"]))
        p["households"] = int(_n("세대수", "hh", p["households"], step=10, min_value=10))
        p["unit_area"] = _n("세대당 전용면적(㎡, 분양가·충당금 기준)", "ua", p["unit_area"], step=1.0, min_value=20.0)
        p["floors"] = int(_n("층수(참고용, 계산에 미반영)", "fl", p["floors"], step=1, min_value=1))
        c = st.columns(4)
        p["far_now"] = _n("현재 용적률(%)", "fn", p["far_now"], step=5.0, min_value=50.0)
        p["far_allowed"] = _n("허용 용적률(%)", "fa", p["far_allowed"], step=5.0, min_value=50.0)
        p["site_share"] = _n("대지지분(㎡/세대)", "ss", p["site_share"], step=1.0, min_value=1.0, help="전 세대 동일 가정이라 세대당 분담금(=(총사업비-일반분양수입)/세대수)에는 영향이 없고, 비례율·재초환 종료/개시 가액·리모델링 시세 프리미엄 기준에만 쓰입니다.")
        p["structure"] = c[3].selectbox("구조", ["벽식", "라멘", "무량판"], key="apt.st")
        c = st.columns(4)
        g0 = st.session_state.get("apt.sg", "미입력")          # ②의 안전진단 등급(아래에서 선택)을 반영한 자동 잔여수명
        auto_rl = apt.remaining_life(dict(p, remaining_life=None, safety_grade=None if g0 == "미입력" else g0))
        rl = c[0].number_input(f"잔여 내용연수(년, 0=자동 {auto_rl})", value=0, step=1, min_value=0, key="apt.rl",
                               help="자동 = 설계수명(벽식 50, 라멘·무량판 60) - 경과연수. 분석기간 안에 끝나면 유지안에 강제 재건축을 넣습니다.")
        p["remaining_life"] = int(rl) if rl else None
        auto = p["households"] * p["unit_area"] * gx
        if st.checkbox(f"연면적 직접 입력 (자동값: 세대수×전용×{gx:g} = {auto:,.0f}㎡)", key="apt.gfa_on"):
            p["gfa"] = _n("연면적(㎡)", "gfa", float(round(auto)), step=100.0, min_value=100.0)
    with st.expander("② 열화 지표 (선택, 0 = 미입력)"):
        c = st.columns(4)
        v = c[0].number_input("염분 함량(%)", value=0.0, step=0.01, min_value=0.0, format="%.3f", key="apt.cl", help=f"{lim['chloride_limit_pct']:g}% 초과 시 철근 부식 위험")
        p["chloride_pct"] = v or None
        v = c[1].number_input("중성화 깊이(mm)", value=0.0, step=1.0, key="apt.cb")
        p["carbonation_mm"] = v or None
        v = c[2].number_input("피복두께(mm)", value=0.0, step=1.0, key="apt.cv")
        p["cover_mm"] = v or None
        v = c[3].number_input("지하주차장 상부 방수 마지막 교체연도", value=0, step=1, key="apt.wp")
        p["waterproof_last_year"] = int(v) or None
        g = st.selectbox("안전진단 등급(선택)", ["미입력", "A", "B", "C", "D", "E"], key="apt.sg",
                         help=f"등급별 잔여수명 배율은 가정값입니다({', '.join(f'{g} {v:g}' for g, v in D['deterioration']['grade_life_factor'].items())}). 잔여 내용연수를 직접 넣으면 그 값이 우선합니다.")
        p["safety_grade"] = None if g == "미입력" else g
        p["deterioration_on"] = st.checkbox("염분·중성화 열화를 구조 보수비에 반영(유지·리모델링안 1년차, 가정 단가)", value=True, key="apt.det")
    with st.expander("③ 장기수선충당금", expanded=True):
        c = st.columns(3)
        p["fund_rate"] = c[0].number_input("현재 적립 단가(원/㎡·월)", value=p["fund_rate"], step=10.0, key="apt.fr")
        p["fund_balance"] = c[1].number_input("현재 적립 잔액(원)", value=p["fund_balance"], step=1e8, format="%.0f", key="apt.fb")
        p["fund_guideline"] = c[2].number_input(f"비교 단가(원/㎡·월, 기본 문헌 필요 적립 중앙값×{mult:g})", value=round(apt.required_rate_reference(), 1), step=10.0, key="apt.fg",
                                            help=f"필요 적립 문헌 {len(rates)}건({'·'.join(f'{v:g}' for v in rates)}원/㎡·월, 2015~17년 가격)의 중앙값 {apt.required_rate_median():g}원에 공사비 보정 {mult:g}를 곱한 값. 현재 단가 기본 {fb['national_avg_2024']:g}원은 2024 전국 평균(서울 {fb['seoul_avg_2024']:g}원, 아파트아이·한국경제 2025.3.26). 기존 695.3원은 원 보고서를 찾지 못했습니다.")
    with st.expander("④ 경제 가정"):
        c = st.columns(3)
        p["years"] = int(c[0].number_input("분석기간(년)", value=p["years"], step=5, min_value=10, max_value=60, key="apt.yr"))
        p["discount"] = c[1].number_input("할인율(%)", value=p["discount"] * 100, step=0.5, min_value=-5.0, max_value=30.0, key="apt.dr") / 100
        p["infl"] = c[2].number_input("공사비 물가상승률(%)", value=p["infl"] * 100, step=0.5, min_value=-50.0, max_value=100.0, key="apt.if") / 100
        c = st.columns(3)
        p["opex_growth"] = c[0].number_input("관리·에너지비 상승률(%)", value=p["opex_growth"] * 100, step=0.5, min_value=-50.0, max_value=100.0, key="apt.og") / 100
        p["mgmt_cost"] = c[1].number_input("일반관리비(원/㎡·년, 연면적)", value=p["mgmt_cost"], step=500.0, min_value=0.0, key="apt.mc")
        p["energy_cost"] = c[2].number_input("에너지비(원/㎡·년, 연면적)", value=p["energy_cost"], step=500.0, min_value=0.0, key="apt.ec")
    with st.expander("⑤ 재건축"):
        c = st.columns(4)
        p["rebuild_cost_py"] = c[0].number_input("평당 공사비(만원/평=3.3058㎡, 연면적 기준)", value=p["rebuild_cost_py"], min_value=800.0, max_value=1300.0, step=50.0, key="apt.rc")
        p["sale_price_py"] = c[1].number_input("일반분양가(만원/평=3.3058㎡, 전용면적 기준)", value=p["sale_price_py"], step=50.0, min_value=0.0, key="apt.sp")
        p["member_price_py"] = c[2].number_input("조합원 분양가(만원/평=3.3058㎡, 전용면적 기준)", value=p["member_price_py"], step=50.0, min_value=0.0, key="apt.mp",
                                             help="전 세대 동일 가정이라 세대당 분담금(=(총사업비-일반분양수입)/세대수)에는 영향이 없고, 비례율·재초환 종료/개시 가액·리모델링 시세 프리미엄 기준에만 쓰입니다.")
        v = c[3].number_input("종전자산 평가액(원/세대, 0=대지지분×토지단가+감가 건물가치로 추정)", value=0.0, step=1e7, min_value=0.0, format="%.0f", key="apt.pv",
                           help="전 세대 동일 가정이라 세대당 분담금(=(총사업비-일반분양수입)/세대수)에는 영향이 없고, 비례율·재초환 종료/개시 가액·리모델링 시세 프리미엄 기준에만 쓰입니다.")
        p["prior_value"] = v or None
        c = st.columns(4)
        p["rebuild_years"] = c[0].number_input("공사기간(년)", value=p["rebuild_years"], step=0.5, min_value=0.0, key="apt.ry")
        p["rent_month"] = c[1].number_input("이주기간 임차비용(원/월)", value=p["rent_month"], step=1e5, min_value=0.0, format="%.0f", key="apt.rm")
        p["other_cost_pct"] = c[2].number_input("기타사업비(공사비 대비 %)", value=p["other_cost_pct"], step=1.0, min_value=0.0, key="apt.oc")
        p["land_price"] = c[3].number_input("토지단가(만원/㎡, 종전자산 추정용)", value=p["land_price"], step=50.0, min_value=0.0, key="apt.lp",
                                        help="전 세대 동일 가정이라 세대당 분담금(=(총사업비-일반분양수입)/세대수)에는 영향이 없고, 비례율·재초환 종료/개시 가액·리모델링 시세 프리미엄 기준에만 쓰입니다.")
        p["asset_gain_py"] = st.number_input("자산가치 상승분(만원/평, 재건축·리모델링 후 세대 가치 증가, 기본 0)", value=p["asset_gain_py"], step=100.0, key="apt.ag")
        c = st.columns(3)
        p["premium_pct"] = c[0].number_input("재건축 후 시세 프리미엄(%)", value=D["premium"]["rebuild_pct"], step=1.0, min_value=-99.0, key="apt.pp",
                                             help="신축-구축 가격 차이를 직접 추정한 논문을 찾지 못해 기본 0입니다. 재건축 세대 가치(조합원 분양가)에 곱해 말기 자산가치로 차감합니다.")
        p["remodel_premium_pct"] = c[1].number_input("리모델링 후 시세 프리미엄(%)", value=D["premium"]["remodel_pct"], step=1.0, min_value=-99.0, key="apt.rpp")
        st.markdown("**재건축초과이익환수(재초환)**")
        c = st.columns(4)
        p["rc_on"] = c[0].checkbox("재초환 부담금 반영", value=True, key="apt.rcon")
        p["rc_period_years"] = c[1].number_input("개시~종료 기간(년, 최대 10)", value=float(D["rechobi_assumed"]["period_years"]), step=1.0, min_value=1.0, max_value=10.0, key="apt.rcn")
        p["rc_normal_rate"] = c[2].number_input("정상 주택가격 상승률(연 %)", value=D["rechobi_assumed"]["normal_rate"] * 100, step=0.5, min_value=-50.0, max_value=100.0, key="apt.rcr") / 100
        v = c[3].number_input("개시시점 주택가액(원/세대, 0=종전자산 평가액)", value=0.0, step=1e7, min_value=0.0, format="%.0f", key="apt.rcs")
        p["rc_start_value"] = v or None
        c = st.columns(2)
        p["rc_one_house"] = c[0].checkbox("1세대 1주택 장기보유 감면 적용(내 세대 기준)", value=False, key="apt.rc1")
        p["rc_holding_years"] = c[1].number_input("보유기간(년, 6년 이상부터 감면)", value=0, step=1, min_value=0, key="apt.rch", disabled=not p["rc_one_house"])
        st.markdown("**노후계획도시 특별법(1기 신도시) 특례**")
        c = st.columns(5)
        p["special_on"] = c[0].checkbox("특별정비구역 용적률·공공기여 적용", value=False, key="apt.sa")
        p["far_legal_cap"] = c[1].number_input("법정상한 용적률(%)", value=D["special_act"]["legal_cap_far"], step=10.0, key="apt.slc", help=f"특례 상한 = 법정상한 × {D['special_act']['multiplier']:g}")
        v = c[2].number_input(f"적용 용적률(%, 0=법정상한×{D['special_act']['multiplier']:g})", value=0.0, step=10.0, min_value=0.0, key="apt.sfs")
        p["far_special"] = v or None
        p["far_avg"] = c[3].number_input("평균 용적률(%, 공공기여 구간 기준)", value=D["special_act_assumed"]["far_avg"], step=10.0, key="apt.sfa")
        c2 = c[4].columns(2)
        p["pc_low"] = c2[0].number_input("기여율 이하구간(%)", value=D["special_act"]["rate_low"], step=5.0, min_value=0.0, max_value=100.0, key="apt.pcl")
        p["pc_high"] = c2[1].number_input("기여율 초과구간(%)", value=D["special_act"]["rate_high"], step=5.0, min_value=0.0, max_value=100.0, key="apt.pch")
    with st.expander("⑥ 리모델링"):
        c = st.columns(4)
        p["remodel_cost_m2"] = c[0].number_input("㎡당 공사비(원, 연면적 기준)", value=p["remodel_cost_m2"], step=1e5, min_value=0.0, format="%.0f", key="apt.mm")
        p["extra_units"] = int(c[1].number_input(f"증축 세대수(수평/별동, 최대 {lim['remodel_extra_max_ratio']:.0%})", value=p["extra_units"], step=10, min_value=0, key="apt.eu"))
        p["remodel_years"] = c[2].number_input("공사기간(년)", value=p["remodel_years"], step=0.5, min_value=0.0, key="apt.mry")
        p["remodel_other_pct"] = c[3].number_input("기타사업비(%)", value=p["remodel_other_pct"], step=1.0, min_value=0.0, key="apt.mo")
        p["remodel_life_ext"] = int(st.number_input("리모델링 후 수명 연장(년)", value=p["remodel_life_ext"], step=5, min_value=0, key="apt.rx"))
    return p


def page_apartment(inp=None):
    st.header("🏢 노후 공동주택 판정")
    st.caption("유지 · 리모델링 · 재건축 생애주기 비용·탄소 스크리닝 + 장기수선충당금 진단 (자문 아님)")
    p = _inputs()
    D = apt.defaults()
    rr = apt.required_rates()
    if p["far_allowed"] <= 0 or p["far_now"] <= 0:
        st.error("용적률은 0보다 커야 합니다.")
        return
    try:
        R = _run_all(p)
    except ValueError as e:          # 입력 검증(core.validate_inputs) 실패는 오류 화면 대신 안내 문구로
        st.error(f"입력값을 확인하세요: {e}")
        return
    S, fc, fg, rb = R["scenarios"], R["fund_current"], R["fund_guideline"], R["rebuild"]

    for w in R["warnings"]:
        st.warning(w)
    if S["keep"]["forced_year"]:
        msg = f"잔여 내용연수가 분석기간 안에 끝납니다: 유지안은 {S['keep']['forced_year']}년에 재건축(분담금·이주비·탄소 동일 논리, 시기 지연·물가 반영)을 하는 것으로 계산합니다."
        if S["keep"]["forced_year"] - p["base_year"] + max(1, math.ceil(p["rebuild_years"])) > p["years"]:
            msg += " 준공이 분석기간 이후라 기간 안의 공정률만큼만 분담금·이주비·내재탄소·잔존가치를 반영하고 재초환·시세 프리미엄은 반영하지 않습니다."
        st.info(msg)

    st.subheader("1. 장기수선 진단")
    c = st.columns(4)
    c[0].metric("충당금 최초 부족 연도", f"{fc['first_shortfall_year']}년" if fc["first_shortfall_year"] else f"{p['years']}년 내 없음")
    c[1].metric("세대당 부족액(명목)", _won(fc["shortfall_hh_nominal"]))
    c[2].metric("세대당 부족액(현재가치)", _won(fc["shortfall_hh_pv"]))
    c[3].metric("필요 단가(원/㎡·월)", f"{fc['required_rate']:,.0f}",
                f"기간 평준화 {fc['levelized_rate']:,.0f} · 현재 {p['fund_rate']:,.0f} · 비교 {p['fund_guideline']:,.1f}", delta_color="off",
                help="필요 단가 = 분석기간 내내 잔액이 음수가 되지 않는 최소 단가(초기 집중 수선에 좌우됨). 기간 평준화 = 기간 말 잔액이 0이 되는 단가.")
    fig = go.Figure()
    yrs = [p["base_year"] + r["t"] for r in fc["rows"]]
    fig.add_scatter(x=yrs, y=[r["balance"] / 1e8 for r in fc["rows"]], name=f"현재 단가 {p['fund_rate']:,.0f}", line=dict(color="#C62828"))
    fig.add_scatter(x=yrs, y=[r["balance"] / 1e8 for r in fg["rows"]], name=f"비교 단가 {p['fund_guideline']:,.1f}", line=dict(color="#1565C0"))
    fig.add_hline(y=0, line_color="black")
    fig.update_layout(title="장기수선충당금 잔액 (억원, 명목)", xaxis_title="연도", yaxis_title="억원", height=380, margin=dict(t=40))
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("2. 재건축 분담금")
    c = st.columns(4)
    c[0].metric("비례율", f"{rb['proportional_rate'] * 100:,.1f}%")
    c[1].metric("권리가액(세대당)", _won(rb["rights_value"]))
    c[2].metric("분담금(세대당)", _won(rb["contribution"]), "음수 = 환급", delta_color="off")
    c[3].metric("신축 세대수", f"{rb['new_units']:,}", f"일반분양 {rb['sale_units']:,}", delta_color="off")
    st.dataframe(pd.DataFrame([{"종후자산 총액": _won(rb["post_total"]), "총사업비": _won(rb["total_cost"]), "종전자산 총액": _won(rb["pre_total"]),
                                "조합원 분양가(세대)": _won(rb["member_unit_price"])}]), hide_index=True, use_container_width=True)
    rc = R["rechobi"]
    st.markdown("**재건축초과이익환수 부담금(재초환)**")
    c = st.columns(4)
    c[0].metric("조합원 1인 평균 초과이익", _won(rc["excess_per_member"]), f"면제 {D['rechobi']['exempt'] / 1e4:,.0f}만원 이하면 부담금 0", delta_color="off")
    c[1].metric("1인 평균 부담금(감면 전)", _won(rc["charge_avg"]))
    c[2].metric("내 세대 부담금(감면 후)", _won(rc["charge_hh"]), f"장기보유 감면 {rc['relief']:.0%}", delta_color="off")
    c[3].metric("단지 부담금 합계(감면 제외)", _won(rc["charge_total"]))
    st.caption(f"초과이익 = 종료시점 {_won(rc['end_total'])} - (개시시점 {_won(rc['start_total'])} + 정상상승분 {_won(rc['normal'])} + 개발비용 {_won(rc['dev_cost'])}) (단지 전체)")
    if p.get("special_on"):
        st.info(f"특례 적용 용적률 {rb['far_applied']:,.0f}%, 공공기여 {rb['public_rate']:.1f}% -> 공공 {rb['public_units']:,}세대 제외, 일반분양 {rb['sale_units']:,}세대")
    sens = R["sensitivity"]
    df = pd.DataFrame(sens).pivot(index="cost_py", columns="far", values="contribution") / 1e8
    df.index = [f"{i:,g}만원/평" for i in df.index]
    df.columns = [f"용적률 {c:g}%" for c in df.columns]
    st.caption("분담금 민감도 (세대당, 억원): 공사비 × 용적률")
    st.dataframe(df.style.format("{:,.2f}"), use_container_width=True)

    st.subheader("3. 3안 생애주기 비교")
    rows = []
    for k in ("keep", "remodel", "rebuild"):
        s = S[k]
        rows.append({"안": s["label"], "세대당 NPV(만원)": s["npv_hh"] / 1e4,
                     "수선비": s["pv_by_cat"]["repair"] / 1e4, "분담금·공사비": (s["pv_by_cat"]["contribution"] + s["pv_by_cat"]["construction"]) / 1e4,
                     "재초환 부담금": s["pv_by_cat"]["rechobi"] / 1e4, "이주비": s["pv_by_cat"]["relocation"] / 1e4, "관리·에너지": (s["pv_by_cat"]["mgmt"] + s["pv_by_cat"]["energy"]) / 1e4,
                     "잔존가치·자산가치(차감)": (s["pv_by_cat"]["residual"] + s["pv_by_cat"]["asset"]) / 1e4,
                     "내재탄소(tCO2e)": s["embodied_t"], "운영탄소(tCO2e)": s["operational_t"], "총탄소(tCO2e)": s["carbon_t"],
                     "탄소 포함 세대당 총비용(만원)": s["total_with_carbon_hh"] / 1e4,
                     "갈림길 연도(유지 누적비용 추월)": str(s["crossover_year"]) if s["crossover_year"] else "-"})
    st.dataframe(pd.DataFrame(rows).style.format({c: "{:,.0f}" for c in ("세대당 NPV(만원)", "수선비", "분담금·공사비", "재초환 부담금", "이주비", "관리·에너지", "잔존가치·자산가치(차감)", "내재탄소(tCO2e)", "운영탄소(tCO2e)", "총탄소(tCO2e)", "탄소 포함 세대당 총비용(만원)")}),
                 hide_index=True, use_container_width=True)
    fig = go.Figure()
    for k in ("keep", "remodel", "rebuild"):
        fig.add_scatter(x=[p["base_year"] + t for t in range(p["years"] + 1)], y=[v / 1e8 for v in S[k]["cum_pv"]], name=S[k]["label"], line=dict(color=COL[k]))
    fig.update_layout(title="세대당 누적 비용 (현재가치, 억원)", xaxis_title="연도", yaxis_title="억원", height=400, margin=dict(t=40))
    st.plotly_chart(fig, use_container_width=True)
    st.info(R["text"])

    st.subheader("4. 불확실성 범위 (하나씩 바꾼 세대당 NPV)")
    U = R["uncertainty"]
    names = {"keep": "유지", "remodel": "리모델링", "rebuild": "재건축"}
    ur = []
    for r in U["rows"]:
        row = {"변수": r["var"], "범위(낮음 / 높음)": f"{r['low_label']} / {r['high_label']}"}
        for k in apt.CASES:
            row[f"{names[k]} 낮음~높음(억원)"] = f"{r['low'][k] / 1e8:,.2f} ~ {r['high'][k] / 1e8:,.2f}"
        row["최저비용안(낮음/기준/높음)"] = f"{names[r['cheapest_low']]} / {names[r['cheapest_base']]} / {names[r['cheapest_high']]}"
        row["최저안 변동"] = "예" if r["changes"] else "아니오"
        ur.append(row)
    st.dataframe(pd.DataFrame(ur), hide_index=True, use_container_width=True)
    fig = go.Figure()
    for k in apt.CASES:
        base_v = U["base"][k] / 1e8
        fig.add_bar(y=[r["var"] for r in U["rows"]], x=[(r["high"][k] - r["low"][k]) / 1e8 for r in U["rows"]], base=[r["low"][k] / 1e8 for r in U["rows"]],
                    orientation="h", name=f"{names[k]} (기준 {base_v:,.2f}억)", marker_color=COL[k], opacity=0.55)
    fig.update_layout(title="세대당 NPV 민감도(토네이도, 억원): 변수별 낮음~높음", barmode="overlay", height=360, margin=dict(t=40), xaxis_title="억원")
    st.plotly_chart(fig, use_container_width=True)
    u = D["uncertainty"]
    st.caption(f"범위는 가정값입니다(할인율 ±{u['discount']['high'] * 100:g}%p, 공사비 {u['cost_scale']['low']:g}~{u['cost_scale']['high']:g}배, "
               f"분양가 {u['price_scale']['low']:g}~{u['price_scale']['high']:g}배, 시세 프리미엄 {u['premium_pct']['low']:g}~{u['premium_pct']['high']:g}%, "
               f"잔여수명 ±{u['life_years']['high']:g}년, 수선비 수준 문헌 최소 {min(rr):g}~최대 {max(rr):g}원/㎡·월). 기준 최저비용안: "
               f"**{names[U['cheapest_base']]}**.")

    csv = pd.DataFrame(apt.yearly_table(p, R)).to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ 연도별 표 CSV 내려받기", csv, file_name="apartment_yearly.csv", mime="text/csv")

    st.subheader("가정·한계")
    st.markdown(
        f"- 수선 주기·수선율은 공동주택관리법 시행규칙 [별표 1](2024.12.27 개정) 값, 단가는 이강희·채창우(2016, KIEAE 16(3)) 40년 누적 수선비를 환산한 뒤, 문헌 {len(rr)}건 필요 적립 단가의 중앙값({apt.required_rate_median():g}원/㎡·월)에 맞춰 일괄 보정하고 2026년 가격 ×{D['repair_cost_multiplier']:g}(가정)를 곱했습니다. 탄소 원단위·분양가·열화 보수 단가·등급별 잔여수명·시세 프리미엄(기본 0)·특례 공공기여율은 **예시/가정값**입니다. 단지 장기수선계획서·안전진단·감정평가·견적으로 바꿔 넣어야 합니다.\n"
        f"- 재초환은 2024.3.27 개정 부과구간(면제 {D['rechobi']['exempt'] / 1e4:,.0f}만원, 5천만원 단위 10~50%)·장기보유 감면을 2차 자료로 확인해 적용했으며(법제처 원문 미확인), 종료시점 가액은 분양가 기반 추정입니다.\n"
        "- 이 화면은 대안을 거르는 스크리닝이며 **투자·조합 의사결정 자문이 아닙니다.**\n"
        "- 잔존가치는 선형(잔여수명/설계수명 × 신축 공사비/㎡ × 연면적)이며 분석기간 말에 차감합니다. 자산가치 상승분은 입력 시에만 반영합니다(기본 0). 세금, 금융비용, 이주 중 탄소, 전력 탈탄소화는 반영하지 않았습니다. 분담금은 현재 가격 기준 산식의 단순 모형입니다.")

