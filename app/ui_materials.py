"""화면: 🧱 저탄소 자재·CBAM 비교 — 자재 대안별 내재탄소·원가·탄소가격·CBAM 노출과 탄소 1t 감축비용 (스크리닝용)."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import materials as mt


def _won(v):
    a = abs(v)
    return f"{v / 1e8:,.2f}억원" if a >= 1e8 else f"{v / 1e4:,.0f}만원"


def _n(col, label, key, val, **kw):
    return col.number_input(label, value=val, key=f"mat.{key}", **kw)


def _boq_table(d, items):
    st.caption("물량표(편집 가능). 연면적 × 대표 원단위 예시로 채울 수도 있고, 구조 물량산출서 값을 직접 넣어도 됩니다.")
    if "mat.boq" not in st.session_state:
        st.session_state["mat.boq"] = mt.quickfill(10000, "apartment_rc", d)
        st.session_state["mat.ver"] = 0
    c = st.columns([1, 1, 1, 1])
    gfa = c[0].number_input("연면적(㎡)", value=10000.0, step=500.0, min_value=1.0, key="mat.gfa")
    qf = d["quickfill"]
    for i, k in enumerate(("apartment_rc", "office_steel")):
        qpm = ", ".join(f"{next(x['name'] for x in items if x['id'] == a)} {b:g}/㎡" for a, b in qf[k]["qty_per_m2"].items())
        if c[i + 1].button(f"{qf[k]['label']} 채우기", key=f"mat.qf{i}", help=f"예시 원단위: {qpm}"):
            st.session_state["mat.boq"] = mt.quickfill(gfa, k, d)
            st.session_state["mat.ver"] += 1
    cur = st.session_state["mat.boq"]
    df = pd.DataFrame([{"품목": it["name"], "단위": it["unit"], "수량": float(cur.get(it["id"], 0.0))} for it in items])
    ed = st.data_editor(df, hide_index=True, use_container_width=True, disabled=["품목", "단위"],
                        column_config={"수량": st.column_config.NumberColumn("수량", min_value=0.0, format="%.1f")},
                        key=f"mat.boq_ed.{st.session_state['mat.ver']}")
    return {it["id"]: float(q or 0) for it, q in zip(items, ed["수량"])}


def page_materials(inp=None):
    st.header("🧱 저탄소 자재·CBAM 비교")
    st.caption("물량표 → 자재 대안별 내재탄소·원가·탄소가격·CBAM 노출 → 탄소 1t 감축비용 순위 (스크리닝용, 자문 아님)")
    d = mt.defaults()
    p = mt.default_inputs()

    with st.expander("① 물량표", expanded=True):
        p["boq"] = _boq_table(d, p["items"])

    with st.expander("② 자재 대안표 (원단위·단가 편집 가능; 첫 줄 = 기준안)"):
        st.caption("kgCO2e/단위, 단가(원/단위)는 대표 예시입니다. 국가 LCI DB·EPD·조달청 가격정보 값으로 교체하세요.")
        ed = st.data_editor(pd.DataFrame(mt.alt_rows(p["items"])), hide_index=True, use_container_width=True,
                            disabled=["item_id", "품목", "alt_id"], key="mat.alt_ed",
                            column_config={"item_id": None, "alt_id": None,
                                           "kg_per_unit": st.column_config.NumberColumn("kgCO2e/단위", min_value=0.0, format="%.1f"),
                                           "unit_cost": st.column_config.NumberColumn("단가(원/단위)", min_value=0.0, format="%.0f"),
                                           "name": "대안", "note": "비고"})
        p["items"] = mt.apply_alt_rows(p["items"], ed.to_dict("records"))
        st.markdown("**비교할 패키지 선택**")
        cols = st.columns(4)
        sel = {}
        for i, it in enumerate(p["items"]):
            ids = [a["id"] for a in it["alternatives"]]
            names = {a["id"]: a["name"] for a in it["alternatives"]}
            dflt = ids.index(mt.default_package(p["items"])[it["id"]])
            sel[it["id"]] = cols[i % 4].selectbox(it["name"], ids, index=dflt, format_func=names.get, key=f"mat.sel.{it['id']}")
        p["selection"] = sel

    with st.expander("③ 운송"):
        t = d["transport"]
        c = st.columns(4)
        p["concrete_km"] = _n(c[0], "레미콘 편도 운반거리(km)", "ckm", t["concrete_km"], step=5.0, min_value=0.0)
        p["speed_kmh"] = _n(c[1], "평균 속도(km/h)", "spd", t["speed_kmh"], step=5.0, min_value=5.0)
        p["concrete_factor"] = _n(c[2], "레미콘 계수(kgCO2e/㎥·km)", "cf", t["concrete_kg_per_m3_km"], step=0.01, format="%.3f")
        p["limit_min"] = _n(c[3], "타설 한계(분)", "lim", float(t["limit_min"]), step=5.0, min_value=10.0)
        c = st.columns(4)
        p["steel_km"] = _n(c[0], "철강·시멘트 운송거리(km)", "skm", t["steel_km"], step=10.0, min_value=0.0)
        p["steel_factor"] = _n(c[1], "철강 계수(kgCO2e/t·km)", "sf", t["steel_kg_per_t_km"], step=0.01, format="%.3f")

    with st.expander("④ 탄소가격·CBAM"):
        cp, cb = d["carbon_price"], d["cbam"]
        c = st.columns(4)
        p["kets"] = _n(c[0], "K-ETS 가격(원/tCO2e)", "kets", float(cp["kets_krw_per_t"]), step=1000.0, min_value=0.0)
        p["eu_eur"] = _n(c[1], "EU ETS 가격(€/tCO2e)", "eu", cp["eu_eur_per_t"], step=5.0, min_value=0.0)
        p["fx"] = _n(c[2], "환율(원/€)", "fx", cp["fx_krw_per_eur"], step=10.0, min_value=1.0)
        p["origin_paid"] = _n(c[3], "원산지 기납부 탄소가격(원/t)", "paid", cb["origin_paid_krw_per_t"], step=1000.0, min_value=0.0)
        c = st.columns(2)
        p["free_share"] = _n(c[0], "무상할당 비중(%)", "free", cb["free_share"] * 100, step=2.5, min_value=0.0, max_value=100.0) / 100
        p["import_share"] = _n(c[1], "수입(CBAM 대상) 비중(%)", "imp", cb["import_share"] * 100, step=10.0, min_value=0.0, max_value=100.0) / 100
        st.caption(cb["note"] + " " + cb["free_note"] + " 단, 이 모형은 EU 공식 산정(직접·간접 배출, 기본값 등)을 대체하지 않습니다.")

    if sum(p["boq"].values()) <= 0:
        st.info("물량표에 수량을 입력하세요.")
        return
    R = mt.evaluate(p)
    if R["warning"]:
        st.warning(R["warning"])
    b, pk = R["base"], R["package"]

    st.subheader("1. 기준안 대비 선택 패키지")
    c = st.columns(4)
    c[0].metric("기준안 내재탄소(tCO2e)", f"{b['total_t']:,.0f}", f"A1-A3 {b['a13_t']:,.0f} + A4 {b['a4_t']:,.1f}", delta_color="off")
    c[1].metric("패키지 내재탄소(tCO2e)", f"{pk['총 내재탄소(tCO2e)']:,.0f}", f"-{pk['탄소감축(tCO2e)']:,.0f} ({pk['감축률(%)']:.1f}%)", delta_color="inverse")
    c[2].metric("패키지 추가비용", _won(pk["추가비용(원)"]), f"기준 자재비 {_won(b['cost'])}", delta_color="off")
    mac = pk["탄소 1t 감축비용(원/tCO2e)"]
    c[3].metric("탄소 1t 감축비용", f"{mac:,.0f}원/tCO2e" if mac is not None else "-", help="추가비용 ÷ 탄소 감축량. 음수면 비용도 줄어드는 대안.")
    c = st.columns(4)
    c[0].metric("탄소가격 노출(기준, K-ETS)", _won(b["carbon_price_cost"]))
    c[1].metric("탄소가격 노출(패키지)", _won(pk["탄소가격 노출(원)"]))
    c[2].metric("CBAM 노출(기준)", _won(b["cbam"]))
    c[3].metric("CBAM 노출(패키지)", _won(pk["CBAM 노출(원)"]))

    st.subheader("2. 대안별 비교표")
    df = pd.DataFrame(R["rows"])
    st.dataframe(df.style.format({c: "{:,.0f}" for c in df.columns if c.endswith("(원)") or c.endswith("(원/tCO2e)")} |
                                 {"총 내재탄소(tCO2e)": "{:,.1f}", "A1-A3(tCO2e)": "{:,.1f}", "A4 운송(tCO2e)": "{:,.2f}",
                                  "탄소감축(tCO2e)": "{:,.1f}", "감축률(%)": "{:,.1f}"}, na_rep="-"),
                 hide_index=True, use_container_width=True)

    st.subheader("3. 탄소 1t 감축비용 순위 (한계감축비용)")
    rk = R["ranking"]
    if rk:
        fig = go.Figure(go.Bar(x=[r["탄소 1t 감축비용(원/tCO2e)"] for r in rk][::-1], y=[r["시나리오"] for r in rk][::-1], orientation="h",
                               marker_color="#2E7D32"))
        fig.add_vline(x=p["kets"], line_dash="dash", line_color="#C62828", annotation_text=f"K-ETS {p['kets']:,.0f}원")
        fig.update_layout(title="탄소 1t 감축비용 (원/tCO2e, 낮을수록 유리)", height=max(300, 60 + 40 * len(rk)), margin=dict(t=40, l=10))
        st.plotly_chart(fig, use_container_width=True)
        st.caption("붉은 점선보다 짧은 막대는 K-ETS 가격보다 싸게 감축하는 대안입니다. 음수는 비용도 줄어드는 대안입니다.")
    else:
        st.info("기준안보다 탄소가 줄어드는 대안이 없습니다.")

    st.subheader("4. 패키지 품목별 내역")
    ln = pd.DataFrame(R["package_lines"])
    st.dataframe(ln.drop(columns=["item_id"]).style.format({"수량": "{:,.1f}", "A1-A3(tCO2e)": "{:,.1f}", "A4(tCO2e)": "{:,.2f}",
                                                           "자재비(원)": "{:,.0f}", "CBAM노출(원)": "{:,.0f}"}), hide_index=True, use_container_width=True)

    csv = df.to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ 대안 비교표 CSV 내려받기", csv, file_name="materials_compare.csv", mime="text/csv")

    st.subheader("가정·한계")
    st.markdown(
        "- 모든 원단위·단가·탄소가격·무상할당 비중은 **편집 가능한 대표 예시**입니다. 국가 LCI DB·EPD(탄소성적표지), 조달청 가격정보, EU 공식 CBAM 기본값으로 교체해야 합니다.\n"
        "- 범위는 제품 단계(A1-A3)와 운송(A4)만이며 시공·사용·해체(A5·B·C)와 격리 효과는 제외합니다. 거푸집·철강 운송은 단순 계수입니다.\n"
        "- CBAM 노출은 단순 모형(시멘트·철강만, 수입 비중 적용)이며 EU 공식 산정(직접·간접 배출, 기본값, 인증서 가격 정산)을 대체하지 않습니다.\n"
        "- 레미콘 90분 경고는 편도 운반시간 기준 참고용입니다. G-SEED LCA 항목 대응 시 참고 근거로 쓸 수 있으나 인증 심사용 산정이 아닙니다.\n"
        "- 이 화면은 대안을 거르는 스크리닝이며 **투자·설계·법률 자문이 아닙니다.**")
