"""화면: 🧱 저탄소 자재·CBAM 비교 — 자재 대안별 내재탄소·원가·탄소가격·CBAM 노출과 탄소 1t 감축비용 (스크리닝용)."""
import hashlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import materials as mt


@st.cache_data(show_spinner=False, max_entries=8)
def _parse_upload(raw: bytes, name: str):
    """업로드 파일 바이트 → 파싱 결과(rerun마다 다시 읽지 않도록 내용·파일명 기준 캐시). 실패는 (None, 메시지)."""
    try:
        return mt.parse_boq(mt.read_boq_file(raw, name), mt.defaults()), None
    except Exception as e:  # noqa: BLE001
        return None, str(e)


@st.cache_data(show_spinner=False, max_entries=16)
def _uncertainty(p):
    """OAT 민감도 + 300회 몬테카를로(시드 고정). 입력 dict(p)가 같으면 재계산하지 않는다."""
    d = mt.defaults()
    return mt.sensitivity(p, p["selection"], d), mt.monte_carlo_ranking(p, p["selection"], d)


def _tornado(lo, mac0):
    """토네이도 그림. lo = [(낮음 값, 높음 값, 변수명)]. 두 막대가 기준선 한쪽에 함께 있을 때 쌓이지 않게(relative→overlay) 겹쳐 그린다."""
    lo = sorted(lo, key=lambda x: abs(x[1] - x[0]))
    fig = go.Figure()
    fig.add_bar(y=[x[2] for x in lo], x=[max(x[0], x[1]) - mac0 for x in lo], orientation="h", name="높은 쪽", marker_color="#EF6C00", opacity=0.65)
    fig.add_bar(y=[x[2] for x in lo], x=[min(x[0], x[1]) - mac0 for x in lo], orientation="h", name="낮은 쪽", marker_color="#1565C0", opacity=0.65)
    fig.update_layout(barmode="overlay", title=f"패키지 탄소 1t 감축비용 토네이도 (기준 {mac0:,.0f}원/tCO2e 대비 변화)", height=300, margin=dict(t=40, l=10))
    return fig


def _won(v):
    a = abs(v)
    return f"{v / 1e8:,.2f}억원" if a >= 1e8 else f"{v / 1e4:,.0f}만원"


def _n(col, label, key, val, **kw):
    v = col.number_input(label, value=val, key=f"mat.{key}", **kw)
    return val if v is None else v                       # 입력칸을 지우면 None 이 올 수 있음 → 기본값


def _boq_table(d, items):
    st.caption("물량표(편집 가능). 연면적 × 대표 원단위 예시로 채울 수도 있고, 구조 물량산출서 값을 직접 넣어도 됩니다.")
    if "mat.boq" not in st.session_state:
        st.session_state["mat.boq"] = mt.quickfill(d["quickfill"]["default_gfa_m2"], "apartment_rc", d)
    st.session_state.setdefault("mat.ver", 0)
    c = st.columns([1, 1, 1, 1])
    g0 = float(d["quickfill"]["default_gfa_m2"])
    gfa = c[0].number_input("연면적(㎡)", value=g0, step=500.0, min_value=1.0, key="mat.gfa") or g0
    qf = d["quickfill"]
    for i, k in enumerate(("apartment_rc", "office_steel", "apartment_flat")):
        qpm = ", ".join(f"{next(x['name'] for x in items if x['id'] == a)} {b:g}/㎡" for a, b in qf[k]["qty_per_m2"].items())
        if c[i + 1].button(f"{qf[k]['label']} 채우기", key=f"mat.qf{i}", help=f"예시 원단위: {qpm}"):
            st.session_state["mat.boq"] = mt.quickfill(gfa, k, d)
            st.session_state["mat.ver"] += 1
    _boq_upload(d, items)
    cur = st.session_state["mat.boq"]
    df = pd.DataFrame([{"품목": it["name"], "단위": it["unit"], "수량": float(cur.get(it["id"], 0.0))} for it in items])
    ed = st.data_editor(df, hide_index=True, width="stretch", disabled=["품목", "단위"],
                        column_config={"수량": st.column_config.NumberColumn("수량", min_value=0.0, format="%.1f")},
                        key=f"mat.boq_ed.{st.session_state['mat.ver']}")
    return {it["id"]: max(0.0, mt._num(q) or 0.0) for it, q in zip(items, ed["수량"])}   # 빈칸(NaN)은 0


def _boq_upload(d, items):
    """CSV/XLSX 물량산출서(내역서 또는 Revit 자재 물량표) 업로드 → 매핑 → 물량표 반영."""
    up = st.file_uploader("내역서/Revit 자재 물량표 업로드 (CSV·XLSX)", type=["csv", "xlsx", "xls"], key="mat.upload",
                          help="(a) 일반 내역서: 품명, 규격, 단위, 수량 열. (b) Revit Material Takeoff: 'Material: Name', 'Material: Volume', 'Material: Area' 열.")
    if up is None:
        return
    raw = up.getvalue()
    res, err = _parse_upload(raw, up.name)
    if res is None:
        st.error(f"파일을 읽지 못했습니다: {err}")
        return
    sig = hashlib.md5(raw).hexdigest()[:8]
    if res["format"] == "unknown":
        st.error("인식 가능한 열이 없습니다. '품명/규격/단위/수량' 또는 'Material: Name/Volume/Area' 열이 필요합니다.")
        return
    st.caption(f"인식 형식: {'Revit 자재 물량표' if res['format'] == 'revit' else '일반 내역서'} · 매핑 {len(res['mapped'])}행 · 미매핑 {len(res['unmapped'])}행"
               + (f" · 소계/합계 {len(res['skipped'])}행 제외(이중 계상 방지)" if res.get("skipped") else ""))
    if res["mapped"]:
        st.dataframe(pd.DataFrame(res["mapped"]).assign(품목=lambda x: x["item_id"].map({i["id"]: i["name"] for i in items}))
                     .drop(columns=["item_id"]), hide_index=True, width="stretch")
    assign = {}
    if res["unmapped"]:
        st.markdown(f"**미매핑 행** - 품목을 지정하면 반영됩니다(단위가 맞지 않으면 제외, ㎥→t는 강재 밀도 {d['boq']['steel_density_t_per_m3']:g} t/㎥ 적용).")
        names = {"": "(제외)"} | {i["id"]: i["name"] for i in items}
        un = pd.DataFrame(res["unmapped"])[["row", "원본명", "규격", "단위", "수량", "비고"]].assign(지정="")
        ed = st.data_editor(un, hide_index=True, width="stretch", disabled=["row", "원본명", "규격", "단위", "수량", "비고"],
                            column_config={"지정": st.column_config.SelectboxColumn("품목 지정", options=list(names), required=True, format_func=names.get)},
                            key=f"mat.unmapped_ed.{sig}")
        # selectbox 표시는 ID지만 아래 안내로 보충
        assign = {int(r["row"]): r["지정"] for _, r in ed.iterrows() if r["지정"]}
    if st.button("이 물량을 물량표에 반영", key="mat.apply_boq"):
        q = dict(res["qty"])
        for k, v in mt.assign_unmapped(res["unmapped"], assign, d).items():
            q[k] = q.get(k, 0.0) + v
        st.session_state["mat.boq"] = q
        st.session_state["mat.ver"] = st.session_state.get("mat.ver", 0) + 1
        st.rerun()


def page_materials(inp=None):
    st.header("🧱 저탄소 자재·CBAM 비교")
    st.caption("물량표 → 자재 대안별 내재탄소·원가·탄소가격·CBAM 노출 → 탄소 1t 감축비용 순위 (스크리닝용, 자문 아님)")
    d = mt.defaults()
    p = mt.default_inputs()

    with st.expander("① 물량표", expanded=True):
        p["boq"] = _boq_table(d, p["items"])

    with st.expander("② 자재 대안표 (원단위·단가 편집 가능; 첫 줄 = 기준안)"):
        st.caption("kgCO2e/단위, 단가(원/단위). 비고 열에 출처·조회일(2026-12-12)이 있고 '예시값(출처 미확인)'은 공개 출처를 찾지 못한 값입니다. 직접 편집해 EPD·조달청 값으로 교체하세요.")
        ed = st.data_editor(pd.DataFrame(mt.alt_rows(p["items"])), hide_index=True, width="stretch",
                            disabled=["item_id", "품목", "alt_id"], key="mat.alt_ed",
                            column_config={"item_id": None, "alt_id": None,
                                           "kg_per_unit": st.column_config.NumberColumn("kgCO2e/단위", min_value=0.0, format="%.1f"),
                                           "unit_cost": st.column_config.NumberColumn("단가(원/단위)", min_value=0.0, format="%.0f"),
                                           "name": "대안", "note": "비고"})
        p["items"] = mt.apply_alt_rows(p["items"], ed.to_dict("records"))
        with st.expander("출처 목록"):
            for k, v in d["_sources"].items():
                st.markdown(f"- {v}")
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
        p["concrete_km"] = _n(c[0], "실제 레미콘 공장~현장 거리(km, 편도)", "ckm", t["concrete_km"], step=1.0, min_value=0.0,
                              help="납품 레미콘 공장의 실제 도로거리를 입력하세요(기본 30km는 대표값).")
        p["speed_kmh"] = _n(c[1], "평균 속도(km/h, 경고 판정용)", "spd", t["speed_kmh"], step=5.0, min_value=5.0,
                              help="운반시간 경고(KS F 4009)에만 쓰이며 탄소·비용 계산에는 영향이 없는 참고용 입력입니다(탄소는 거리×계수).")
        p["onsite_min"] = _n(c[2], "현장 대기·배출 시간(분, 경고 판정용)", "onsite", float(t["onsite_min"]), step=5.0, min_value=0.0,
                             help="KS F 4009의 90분은 비비기 시작~현장 배출까지이므로 현장 대기시간도 포함해 검토합니다. 경고 판정에만 쓰이는 참고용 입력입니다.")
        hot, cool = f"25℃ 이상: {t['limit_min']:g}분", f"25℃ 미만: {t['limit_min_cool']:g}분"
        temp = c[3].selectbox("외기온도 구분(KCS 14 20 10, 경고 한계)", [hot, cool], key="mat.temp",
                           help="운반시간 경고의 한계(90분/120분)만 바꾸는 참고용 입력입니다.")
        p["limit_min"] = float(t["limit_min"] if temp == hot else t["limit_min_cool"])
        c = st.columns(4)
        p["concrete_factor"] = _n(c[0], "레미콘 계수(kgCO2e/㎥·km)", "cf", t["concrete_kg_per_m3_km"], step=0.05, format="%.3f")
        p["steel_km"] = _n(c[1], "철강·시멘트 운송거리(km)", "skm", t["steel_km"], step=10.0, min_value=0.0)
        p["steel_factor"] = _n(c[2], "철강 계수(kgCO2e/t·km)", "sf", t["steel_kg_per_t_km"], step=0.01, format="%.3f")
        st.caption(t["limit_note"])
        st.caption(t["concrete_note"] + " " + t["steel_note"])

    with st.expander("④-a 국내 K-ETS 비용 전가 (국내 프로젝트)"):
        cp, ke = d["carbon_price"], d["k_ets"]
        c = st.columns(2)
        p["kets"] = _n(c[0], "K-ETS 가격(원/tCO2e)", "kets", float(cp["kets_krw_per_t"]), step=1000.0, min_value=0.0)
        p["pass_through"] = _n(c[1], "전가율(%)", "pt", ke["pass_through"] * 100, step=10.0, min_value=0.0, max_value=100.0) / 100
        st.caption(cp["kets_note"])
        st.caption(ke["note"])

    with st.expander("④-b EU 수출 시 CBAM 비용 (철강·시멘트를 EU로 수출하는 경우만)"):
        cb = d["cbam"]
        st.info("국내 건설 프로젝트 자체는 EU CBAM 대상이 아닙니다. 아래는 이 물량의 철강·시멘트를 EU로 수출한다고 가정한 참고 계산이며 프로젝트 합계에는 넣지 않습니다.")
        yrs = sorted(int(k) for k in cb["free_share_by_year"])
        c = st.columns(4)
        p["cbam_year"] = c[0].selectbox("수입(수출) 연도", yrs, index=yrs.index(cb["year"]), key="mat.cbam_year")
        sh_default = mt.free_share_for_year(p["cbam_year"], d) * 100
        fs = c[1].number_input("무상할당 잔존 비중(%)", value=sh_default, step=2.5, min_value=0.0, max_value=100.0,
                               key=f"mat.free.{p['cbam_year']}", help="연도 선택 시 단계 축소표 값으로 채워지며 직접 수정 가능")
        p["free_share"] = (sh_default if fs is None else fs) / 100
        p["eu_eur"] = _n(c[2], "EU ETS 가격(€/tCO2e)", "eu", cp["eu_eur_per_t"], step=5.0, min_value=0.0)
        p["fx"] = _n(c[3], "환율(원/€)", "fx", cp["fx_krw_per_eur"], step=10.0, min_value=1.0)
        c = st.columns(2)
        p["origin_paid"] = _n(c[0], "원산지 기납부 탄소가격(원/t)", "paid", cb["origin_paid_krw_per_t"], step=1000.0, min_value=0.0)
        p["export_share"] = _n(c[1], "EU 수출 비중(%)", "exp", cb["export_share"] * 100, step=10.0, min_value=0.0, max_value=100.0) / 100
        st.caption(cp["eu_note"])
        st.caption(cb["note"])
        st.caption(cb["free_note"])
        st.caption(cb["benchmark_note"] + " 이 모형은 EU 공식 산정(직접·간접 배출, 기본값 등)을 대체하지 않습니다.")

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
    c[1].metric("패키지 내재탄소(tCO2e)", f"{pk['총 내재탄소(tCO2e)']:,.0f}", f"{-pk['탄소감축(tCO2e)'] + 0.0:+,.0f} ({-pk['감축률(%)'] + 0.0:+.1f}%)", delta_color="inverse")
    c[2].metric("패키지 추가비용", _won(pk["추가비용(원)"]), f"기준 자재비 {_won(b['cost'])}", delta_color="off")
    mac = pk["탄소 1t 감축비용(원/tCO2e)"]
    c[3].metric("탄소 1t 감축비용", f"{mac:,.0f}원/tCO2e" if mac is not None else "-", help="추가비용 ÷ 탄소 감축량. 음수면 비용도 줄어드는 대안.")
    c = st.columns(4)
    c[0].metric("국내 K-ETS 전가 추정(기준)", _won(b["carbon_price_cost"]), help="A1-A3 × K-ETS 가격 × 전가율. 국내 프로젝트용 상한 추정.")
    c[1].metric("국내 K-ETS 전가 추정(패키지)", _won(pk["K-ETS 전가 추정(원)"]))
    c[2].metric(f"EU 수출 CBAM({p['cbam_year']}, 기준)", _won(b["cbam"]), help="철강·시멘트를 EU로 수출할 때만 해당. 프로젝트 합계 제외.")
    c[3].metric(f"EU 수출 CBAM({p['cbam_year']}, 패키지)", _won(pk["EU수출 CBAM(원, 참고)"]))
    st.caption("위 두 줄은 서로 다른 개념입니다: 앞 두 칸 = 국내 K-ETS 비용 전가(국내 건설), 뒤 두 칸 = EU 수출 시 CBAM 비용(국내 건설에는 해당 없음).")

    st.subheader("2. 대안별 비교표")
    df = pd.DataFrame(R["rows"])
    st.dataframe(df.style.format({c: "{:,.0f}" for c in df.columns if c.endswith("(원)") or c.endswith("(원/tCO2e)")} |
                                 {"총 내재탄소(tCO2e)": "{:,.1f}", "A1-A3(tCO2e)": "{:,.1f}", "A4 운송(tCO2e)": "{:,.2f}",
                                  "탄소감축(tCO2e)": "{:,.1f}", "감축률(%)": "{:,.1f}"}, na_rep="-"),
                 hide_index=True, width="stretch")

    st.subheader("3. 탄소 1t 감축비용 순위 (한계감축비용)")
    rk = R["ranking"]
    if rk:
        fig = go.Figure(go.Bar(x=[r["탄소 1t 감축비용(원/tCO2e)"] for r in rk][::-1], y=[r["시나리오"] for r in rk][::-1], orientation="h",
                               marker_color="#2E7D32"))
        fig.add_vline(x=p["kets"], line_dash="dash", line_color="#C62828", annotation_text=f"K-ETS {p['kets']:,.0f}원")
        fig.update_layout(title="탄소 1t 감축비용 (원/tCO2e, 낮을수록 유리)", height=max(300, 60 + 40 * len(rk)), margin=dict(t=40, l=10))
        st.plotly_chart(fig, width="stretch")
        st.caption("붉은 점선보다 짧은 막대는 K-ETS 가격보다 싸게 감축하는 대안입니다. 음수는 비용도 줄어드는 대안입니다.")
    else:
        st.info("기준안보다 탄소가 줄어드는 대안이 없습니다.")

    st.subheader("4. 패키지 품목별 내역")
    ln = pd.DataFrame(R["package_lines"])
    st.dataframe(ln.drop(columns=["item_id"]).style.format({"수량": "{:,.1f}", "A1-A3(tCO2e)": "{:,.1f}", "A4(tCO2e)": "{:,.2f}",
                                                           "자재비(원)": "{:,.0f}", "CBAM노출(원)": "{:,.0f}"}), hide_index=True, width="stretch")

    st.subheader("5. 불확실성 (원단위 ±, 단가 ±, 운송계수, K-ETS 가격)")
    S, M = _uncertainty(p)
    st.caption(d["uncertainty"]["note"] + f" K-ETS 가격 범위 {d['carbon_price']['kets_low']:,.0f}~{d['carbon_price']['kets_high']:,.0f}원"
               f"(입력값이 범위 밖이면 입력값까지 확장), 운송계수 ×{d['uncertainty']['transport_factor_range'][0]:g}~×{d['uncertainty']['transport_factor_range'][1]:g}.")
    srows = pd.DataFrame([{"변수": r["변수"], "내재탄소 낮음(t)": r["내재탄소 낮음"], "내재탄소 높음(t)": r["내재탄소 높음"],
                           "감축률 낮음(%)": r["감축률 낮음(%)"], "감축률 높음(%)": r["감축률 높음(%)"],
                           "추가비용 낮음(원)": r["추가비용 낮음(원)"], "추가비용 높음(원)": r["추가비용 높음(원)"],
                           "1t 감축비용 낮음(원)": r["1t 감축비용 낮음"], "1t 감축비용 높음(원)": r["1t 감축비용 높음"],
                           "K-ETS 전가 낮음(원)": r["K-ETS 전가 낮음(원)"], "K-ETS 전가 높음(원)": r["K-ETS 전가 높음(원)"]} for r in S["rows"]])
    st.dataframe(srows.style.format({c: "{:,.0f}" for c in srows.columns if c.endswith("(t)") or c.endswith("(원)")} |
                                    {"감축률 낮음(%)": "{:,.1f}", "감축률 높음(%)": "{:,.1f}"}, na_rep="-"), hide_index=True, width="stretch")
    lo = [(r["1t 감축비용 낮음"], r["1t 감축비용 높음"], r["변수"]) for r in S["rows"] if r["1t 감축비용 낮음"] is not None and r["1t 감축비용 높음"] is not None]
    mac0 = S["base"]["탄소 1t 감축비용(원/tCO2e)"]
    if lo and mac0 is not None:
        st.plotly_chart(_tornado(lo, mac0), width="stretch")
    st.markdown(f"**감축비용 순위 범위** (원단위·단가·K-ETS 동시 변동 {M['n']}회 시뮬레이션, 원/tCO2e)")
    mr = pd.DataFrame(M["rows"])
    if len(mr):
        st.dataframe(mr.style.format({"P10": "{:,.0f}", "P50": "{:,.0f}", "P90": "{:,.0f}", "K-ETS보다 저렴한 비율(%)": "{:,.0f}"}, na_rep="-"),
                     hide_index=True, width="stretch")
    if M["pkg_mac"]:
        st.caption(f"패키지: 감축률 P10~P90 {M['pkg_reduction_pct'][0]:.1f}~{M['pkg_reduction_pct'][2]:.1f}% , 1t 감축비용 P10/P50/P90 = "
                   f"{M['pkg_mac'][0]:,.0f} / {M['pkg_mac'][1]:,.0f} / {M['pkg_mac'][2]:,.0f}원/tCO2e. "
                   "순위 최소~최대 폭이 넓으면 순위가 입력값 불확실성에 민감하다는 뜻입니다.")

    csv = df.to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ 대안 비교표 CSV 내려받기", csv, file_name="materials_compare.csv", mime="text/csv")

    st.subheader("가정·한계")
    st.markdown(
        "- 원단위·단가는 항목별 비고의 출처(조회일 2026-12-12)를 따르며, '예시값(출처 미확인)'은 공개 출처를 찾지 못한 값입니다. 레미콘 25-24-150은 환경성적표지 평균, 철강은 worldsteel 국제 평균(한국 제품 EPD·국가 LCI DB 값 아님)이므로 실제 납품 제품 EPD·조달청 가격정보로 교체해야 합니다.\n"
        "- 범위는 제품 단계(A1-A3)와 운송(A4)만이며 시공·사용·해체(A5·B·C)와 격리 효과는 제외합니다. 철강·시멘트 운송은 단순 평균 계수입니다.\n"
        "- **국내 건설은 EU CBAM 대상이 아닙니다.** EU 수출 CBAM은 철강·시멘트를 EU로 수출할 때만 해당하는 참고 계산(단순 모형)이며 EU 공식 산정(직접·간접 배출, 기본값, 인증서 정산)을 대체하지 않습니다. 국내 K-ETS 전가는 상한 추정(전가율 입력)입니다.\n"
        "- 레미콘 90분: KS F 4009는 비비기 시작 후 1.5시간 내 배출, 현장 시공기준 KCS 14 20 10은 25℃ 이상 90분·미만 120분(타설 완료)입니다. 운반시간 경고는 참고용이며 계약·감리 문서 원문을 확인하세요.\n"
        "- 불확실성 범위는 판단에 의한 ±% 가정이며 통계적 신뢰구간이 아닙니다.\n"
        "- 이 화면은 대안을 거르는 스크리닝이며 **투자·설계·법률 자문이 아닙니다.**")
