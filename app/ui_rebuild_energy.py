"""화면: ♨️ 서울 재건축 에너지 절감 예측 (스크리닝)."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import rebuild_energy as re_

MONTHS = [f"{i}월" for i in range(1, 13)]
COLORS = {"난방": "#E64A19", "급탕": "#FFA000", "가스": "#8D6E63", "전기": "#1976D2", "수도": "#00897B"}
HEAT_OPTS = ["individual", "central", "district"]


def _won(v):
    a = abs(v)
    return f"{v / 1e8:,.2f}억원" if a >= 1e8 else f"{v / 1e4:,.1f}만원" if a >= 1e4 else f"{v:,.0f}원"


def _stack(res_side, title, unit_area):
    fig = go.Figure()
    for k in re_.ITEMS:
        fig.add_bar(x=MONTHS, y=res_side["monthly"][k] * unit_area / 1e4, name=k, marker_color=COLORS[k])
    fig.update_layout(barmode="stack", title=title, yaxis_title="만원/세대·월", height=340, margin=dict(t=40, b=10))
    return fig


def page_rebuild_energy(inp=None):
    st.header("♨️ 서울 재건축 에너지 절감 예측")
    st.caption("K-apt 공개 관리비(서울 25개 구, 2025-12~2026-10) 집계로 재건축 전 에너지 관련 관리비를 항목별로 예측하고, "
               "재건축(2010년 이후 준공 수준) 후와 비교합니다. 스크리닝 도구입니다.")
    m = re_.model()
    d0 = re_.defaults()["defaults_input"]
    with st.expander("① 단지 정보", expanded=True):
        c = st.columns(4)
        gu = c[0].selectbox("자치구", m.gus, index=m.gus.index(d0["gu"]), key="re.gu")
        year = int(c[1].number_input("준공연도", value=d0["year"], step=1, min_value=1960, max_value=2025, key="re.yr"))
        heat = c[2].selectbox("난방방식(현재)", HEAT_OPTS, index=HEAT_OPTS.index(d0["heat"]),
                              format_func=lambda h: re_.HEAT_LABEL[h], key="re.h")
        hh = int(c[3].number_input("세대수", value=d0["households"], step=10, min_value=10, key="re.hh"))
        c = st.columns(4)
        ua = c[0].number_input("평균 전용면적(㎡)", value=d0["unit_area"], step=1.0, min_value=20.0, key="re.ua")
        dp = re_.default_post_heat(gu, m)
        post = c[1].selectbox("재건축 후 난방방식", HEAT_OPTS, index=HEAT_OPTS.index(dp),
                              format_func=lambda h: re_.HEAT_LABEL[h] + (" (구 기본)" if h == dp else ""), key=f"re.ph.{gu}")
        disc = c[2].number_input("할인율(%)", value=re_.defaults()["economics"]["discount"] * 100, step=0.5, min_value=-50.0, max_value=100.0, key="re.dr") / 100
        esc = c[3].number_input("에너지비 상승률(%)", value=re_.defaults()["economics"]["energy_escalation"] * 100, step=0.5, min_value=-50.0, max_value=100.0, key="re.es") / 100
    with st.expander("② 고급 가정(편집 가능한 예시)"):
        ic = re_.defaults()["individual_correction"]
        c = st.columns(2)
        corr = c[0].checkbox("개별난방 세대 직접납부 가스 보정(열에너지 비교용)", value=ic["on"], key="re.corr", help=ic["note"])
        ratio = c[1].number_input("보정 비율(같은 연대 지역난방 난방+급탕 대비)", value=float(ic["ratio"]), step=0.1, min_value=0.0, key="re.ratio")

    res = re_.rebuild_savings(gu, year, heat, post, hh, ua, disc, None, esc, corr, ratio, m)
    b, a = res["before"], res["after"]
    st.subheader(f"재건축 전 기대 비용 — {gu}, {year}년({re_.DEC_LABEL[b['decade']]}), {re_.HEAT_LABEL[heat]}")
    if b["corrected"]:
        st.info("개별난방은 난방·급탕을 세대가 도시가스로 직접 내서 관리비에 거의 안 잡힙니다. 그래서 같은 연대 지역난방 값에 보정 비율을 곱한 "
                "추정 직접납부분을 난방·급탕에 더했습니다(가정).")
    cols = st.columns(6)
    for col, k in zip(cols, re_.ITEMS + ["열에너지"]):
        col.metric(k + (" (난방+급탕+가스)" if k == "열에너지" else ""), f"{_won(b['annual'][k] * ua)}/세대·년",
                   help=f"{b['annual'][k]:,.0f} 원/㎡·년, 단지 전체 {_won(b['annual'][k] * ua * hh)}/년")
    ph, cx = re_.scale(b["annual"], ua, hh)
    tab = pd.DataFrame({"원/㎡·년": b["annual"], "원/㎡·월(평균)": {k: v / 12 for k, v in b["annual"].items()},
                        "원/세대·년": ph, "원/세대·월": {k: v / 12 for k, v in ph.items()}, "단지 전체 원/년": cx})
    st.dataframe(tab.style.format("{:,.0f}"), width="stretch")
    st.caption("전기·수도는 공용+세대, 열에너지=난방+급탕+가스, 합계=열에너지+전기+수도(장기수선충당금·일반관리비 등 제외).")

    f1, f2 = st.columns(2)
    f1.plotly_chart(_stack(b, "재건축 전 월별(세대당)", ua), width="stretch")
    f2.plotly_chart(_stack(a, f"재건축 후 월별(세대당, 2010+ {re_.HEAT_LABEL[post]})", ua), width="stretch")

    st.subheader("재건축 절감: 데이터 기반 vs 공학 교차검증")
    yrs = re_.defaults()["economics"]["years"]
    rows = []
    for k in re_.ITEMS + ["열에너지", "합계"]:
        rows.append({"항목": k, "전(원/세대·년)": b["annual"][k] * ua, "후-데이터": a["annual"][k] * ua,
                     "절감-데이터": res["hh_data"][k], "후-공학": res["eng_after"][k] * ua, "절감-공학": res["hh_eng"][k],
                     "단지 절감-데이터(원/년)": res["cx_data"][k], "단지 절감-공학(원/년)": res["cx_eng"][k],
                     f"{yrs}년 PV-데이터(원)": res["pv_data"][k], f"{yrs}년 PV-공학(원)": res["pv_eng"][k],
                     "판정(데이터)": re_.sign_label(res["hh_data"][k])})
    st.dataframe(pd.DataFrame(rows).style.format({c: "{:,.0f}" for c in
                 ["전(원/세대·년)", "후-데이터", "절감-데이터", "후-공학", "절감-공학", "단지 절감-데이터(원/년)",
                  "단지 절감-공학(원/년)", f"{yrs}년 PV-데이터(원)", f"{yrs}년 PV-공학(원)"]}), width="stretch", hide_index=True)
    st.caption("절감 = 전 − 후(양수=절감, 음수=증가). 공학 교차검증은 난방·급탕에만 저감률을 적용(그 외 항목 변화 0). "
               f"PV = 연 절감 × 연금계수 {res['annuity']:.2f}(할인율 {disc * 100:.1f}%, 상승률 {esc * 100:.1f}%, {yrs}년, economics.annuity_factor).")
    if res["sav_data"]["전기"] < 0:
        st.warning("전기는 신축에서 오히려 늘어납니다(음의 절감). 데이터상 2010년 이후 단지의 공용 전기가 높습니다 — 커뮤니티 시설, 승강기, "
                   "전기차 충전, 환기설비 등이 원인일 수 있으나 이 데이터만으로 원인을 가릴 수는 없습니다.")
    if res["sav_data"]["합계"] < 0:
        st.warning("데이터 기반 합계 절감이 음수입니다. 그대로 보여 드립니다(난방방식 변경에 따른 청구 방식·요금 차이 포함).")
    k1, k2, k3 = st.columns(3)
    k1.metric("세대당 연 절감(데이터/공학)", f"{_won(res['hh_data']['합계'])} / {_won(res['hh_eng']['합계'])}")
    k2.metric(f"단지 {yrs}년 PV(데이터/공학)", f"{_won(res['pv_data']['합계'])} / {_won(res['pv_eng']['합계'])}")
    k3.metric("CO2 감축(데이터 기반)", f"{res['co2_reduction_t_complex']:,.0f} tCO2/년",
              help=f"{res['co2_reduction_kg_m2']:.1f} kgCO2/㎡·년. 공학 기준 {res['co2_reduction_eng_kg_m2']:.1f} kgCO2/㎡·년(난방·급탕만).")
    fk = re_.db.load("factors.json")["co2"]["KR"]
    st.caption(f"CO2: 비용을 예시 단가(원/kWh)로 kWh로 환산 후 factors.json(KR)의 전력 {fk['electricity']}·가스 {fk['gas']}·지역난방 {fk['district_heat']} kgCO2/kWh 적용. "
               "지역난방 계수 0.15는 factors.json의 '추정' 값(예시)이며 공식 값이 아닙니다.")

    st.subheader("구별 비교")
    c = st.columns(3)
    rh = c[0].selectbox("난방방식 기준", HEAT_OPTS, index=2, format_func=lambda h: re_.HEAT_LABEL[h], key="re.rh")
    rd = c[1].selectbox("준공 연대(표)", re_.DECADES, index=0, format_func=lambda x: re_.DEC_LABEL[x], key="re.rd")
    rt = re_.region_table(rd, rh, corr, ratio, m)
    st.dataframe(rt.style.format({c: "{:,.0f}" for c in rt.columns if c != "구"}), width="stretch", hide_index=True)
    st.caption("구 × 항목 기대 비용(원/㎡·년).")
    rc = re_.region_compare(rh, corr, ratio, m)
    fig = go.Figure()
    for col, color in zip(rc.columns[1:], ["#B71C1C", "#F9A825", "#2E7D32"]):
        fig.add_bar(x=rc["구"], y=rc[col], name=col, marker_color=color)
    fig.update_layout(barmode="group", yaxis_title="합계 원/㎡·년(열에너지+전기+수도)", height=380, margin=dict(t=20, b=10))
    st.plotly_chart(fig, width="stretch")

    st.subheader("모형 적합도·검증")
    c = st.columns(3)
    c[0].metric("총 관리비 OLS R²", f"{m.ols_r2:.2f}", help=f"log(원/㎡) ~ 구+준공연대+난방방식+log(전용면적), 단지 {m.ols_n:,}개")
    c[1].metric("총 관리비 OLS MAPE", f"{m.ols_mape:.1f}%")
    c[2].metric(f"이 단지 총 관리비(1월, OLS)", f"{m.ols_total(gu, year, heat, ua * hh):,.0f} 원/㎡·월",
                help="장기수선충당금·일반관리비 포함 총액이라 항목 합계와 다릅니다.")
    tab_v, met = re_.validate(m)
    st.dataframe(met.style.format({"MAPE(%)": "{:.1f}", "WAPE(%)": "{:.1f}", "평균 실제": "{:,.0f}", "평균 모형": "{:,.0f}"}),
                 width="stretch", hide_index=True)
    vc = re_.defaults()["validation"]
    st.caption(f"전체 14개 단지 중 세대당 전용면적 {vc['min_area_per_household_m2']:g}㎡ 미만(면적 오류 의심) 단지를 뺀 {len(tab_v)}개 단지의 1~9월 평균, 관리비 청구분 기준. "
               f"MAPE는 실제값 {vc['mape_floor_won_m2']:g}원/㎡ 이상인 단지만, WAPE는 전체 합 기준. 표본이 작아 참고용입니다. 구 계수·집계에 이 단지들이 포함되어 있어 완전한 독립 검증은 아닙니다.")
    with st.expander("단지별 검증 표"):
        st.dataframe(tab_v.round(0), width="stretch", hide_index=True)

    st.download_button("⬇️ 결과 CSV 내려받기", re_.result_csv(res).to_csv(index=False).encode("utf-8-sig"),
                       file_name="rebuild_energy.csv", mime="text/csv")

    with st.expander("가정·한계", expanded=True):
        st.markdown(
            "- **자료**: 공동주택관리정보시스템 K-apt 공개 관리비(2025-12~2026-10), 2026-12-12 수집. 구·준공연대·난방방식 **집계 평균**과 "
            "1월 단지 3,150개 총액, 항목별 상세 14개 단지(검증용)입니다.\n"
            "- **집계 평균**은 항목마다 다른 단지 부분집합의 평균이라 항목 합이 총액과 안 맞고, 음수(급탕 공용)는 0으로 잘랐습니다.\n"
            "- **기준 면적은 주거전용면적**(원/㎡)이며 관리비부과면적이 아닙니다. 세대당 값은 입력한 평균 전용면적을 곱했습니다.\n"
            "- **2025-12~2026-09**만 사용, 10·11월은 9월~12월 사이를 선형 보간했습니다.\n"
            "- **비용은 에너지량이 아닙니다.** 난방방식별 요금 체계가 달라 같은 열을 써도 비용이 다릅니다. 개별난방은 난방·급탕이 관리비에 안 잡혀 "
            "보정(가정)을 넣었고, 보정을 끄면 개별→지역난방 절감이 크게 음수로 나옵니다.\n"
            "- 재건축 후 값은 '같은 구의 2010년 이후 준공 단지 평균'으로, 신축 설계·설비를 반영한 값이 아닙니다.\n"
            "- 공학 교차검증의 저감률은 편집 가능한 예시이며 수도권 264개 단지 연구(koreascience JAKO201610235351582) 등을 근거로 한 가정입니다.\n"
            "- **스크리닝 추정**이며 투자·설계·법률 자문이 아닙니다.")


