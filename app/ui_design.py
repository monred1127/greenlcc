"""화면 3(기준 설계안)·4(설계 옵션 변경)·6(자동 최적화)과 화면 5·7의 설계안 관련 부분."""
import copy
import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import building, codecheck, db, design, energy, optimize, sitedb
from ui_common import (alts, base_state, completed, country_of, cur_site, load_alts, money, num, project_key, raw, sig, status_table, sym_of, wkey)
import ui_presets
from ui_site import render_climate

EU_COLORS = ["#EF5350", "#42A5F5", "#66BB6A", "#FFA726", "#AB47BC", "#26C6DA", "#8D6E63", "#78909C", "#D4E157", "#EC407A", "#5C6BC0", "#FF7043", "#9CCC65"]
MONTHS = [f"{i}월" for i in range(1, 13)]


def _fmt_pb(v):
    return "-" if v is None else f"{v:.1f}년"


# ====================================================================== 결과 표시 공용
def result_cards(res, base=None):
    s = res["symbol"]
    a, th, pk = res["annual"], res["thermal"], res["peak"]
    d = (lambda v, b: None) if base is None else (lambda v, b: f"{(v / b - 1) * 100:+.1f}%" if b else None)
    c = st.columns(5)
    c[0].metric("연간 총에너지 (EUI)", f"{a['eui']:.1f} kWh/m²", d(a["eui"], base and base["annual"]["eui"]), delta_color="inverse")
    c[1].metric("난방 요구량", f"{th['heat_kwh_m2']:.1f} kWh/m²", d(th["heat_kwh_m2"], base and base["thermal"]["heat_kwh_m2"]), delta_color="inverse")
    c[2].metric("냉방 요구량", f"{th['cool_kwh_m2']:.1f} kWh/m²", d(th["cool_kwh_m2"], base and base["thermal"]["cool_kwh_m2"]), delta_color="inverse")
    c[3].metric("최대 난방부하", f"{pk['design_heat_kw']:,.1f} kW", d(pk["design_heat_kw"], base and base["peak"]["design_heat_kw"]), delta_color="inverse")
    c[4].metric("최대 냉방부하", f"{pk['design_cool_kw']:,.1f} kW", d(pk["design_cool_kw"], base and base["peak"]["design_cool_kw"]), delta_color="inverse")
    c = st.columns(5)
    c[0].metric("연간 전력 사용량", f"{a['elec_kwh']:,.0f} kWh", d(a["elec_kwh"], base and base["annual"]["elec_kwh"]), delta_color="inverse")
    fuel = a["fuel_kwh"] + a["dh_kwh"]
    c[1].metric("연간 가스·열 사용량", f"{fuel:,.0f} kWh", d(fuel, base and (base["annual"]["fuel_kwh"] + base["annual"]["dh_kwh"])) if fuel else None, delta_color="inverse")
    c[2].metric("연간 에너지 요금", money(res["energy_cost"], s), d(res["energy_cost"], base and base["energy_cost"]), delta_color="inverse")
    c[3].metric("태양광 발전량", f"{a['pv_kwh']:,.0f} kWh")
    c[4].metric("탄소배출량", f"{res['co2_t']:,.1f} tCO₂/년", d(res["co2_t"], base and base["co2_t"]), delta_color="inverse")
    cond = pk["cond"]
    st.caption(f"해석: **{res['source']}** ({res['elapsed_s']}초) · 기상: {res['weather']['station']} · 최대부하: {pk.get('design_source')} — "
               f"난방 {cond['heat_key']} {cond['heat_db']:.1f}°C, 냉방 {cond['cool_key']} DB {cond['cool_db']:.1f}/WB {cond['cool_wb']:.1f}°C · 요금제: {res['bill']['tariff']}")
    if pk.get("design_error"):
        st.warning("설계일 해석 실패로 간편식 최대부하를 표시했습니다: " + pk["design_error"])
    if res.get("pue"):
        st.caption(f"데이터센터 PUE(건물 전체) {res['pue']:.3f} · 전산설비 경계 PUE {res['pue_dc']:.3f}")


def end_use_fig(results, title="용도별 연간 에너지 (kWh/m²)"):
    """results: {이름: res}"""
    keys = []
    for r in results.values():
        for k in r["end_use"]:
            if k not in keys:
                keys.append(k)
    fig = go.Figure()
    for i, k in enumerate(keys):
        fig.add_trace(go.Bar(name=k, x=list(results), y=[r["end_use"].get(k, 0) / r["geo"]["gfa"] for r in results.values()], marker_color=EU_COLORS[i % len(EU_COLORS)]))
    fig.update_layout(barmode="stack", height=380, title=title, margin=dict(l=10, r=10, t=40, b=10), yaxis_title="kWh/m²·년", legend=dict(orientation="h", y=-0.2))
    return fig


def monthly_fig(res):
    fig = go.Figure()
    for i, (k, v) in enumerate(res["monthly"].items()):
        fig.add_trace(go.Bar(name=k, x=MONTHS, y=v, marker_color=EU_COLORS[i % len(EU_COLORS)]))
    if sum(res["monthly_pv"]) > 0:
        fig.add_trace(go.Scatter(name="태양광 발전", x=MONTHS, y=res["monthly_pv"], mode="lines+markers", line=dict(color="#F9A825", width=3)))
    fig.update_layout(barmode="stack", height=360, title="월별 에너지 사용량 (kWh)", margin=dict(l=10, r=10, t=40, b=10), legend=dict(orientation="h", y=-0.2))
    return fig


def lcc_table(res):
    L = design.lcc_alone(res)
    return {n: L[n] for n in (10, 20, 30)}


# ====================================================================== 화면 3
SPEC_ROWS = [("외벽 열관류율 U", "envelope", "wall_u", "W/m²K", 3), ("지붕 열관류율 U", "envelope", "roof_u", "W/m²K", 3), ("바닥 열관류율 U", "envelope", "floor_u", "W/m²K", 3),
             ("창호 열관류율 U", "envelope", "win_u", "W/m²K", 2), ("창호 SHGC", "envelope", "shgc", "", 2), ("기밀성능 n50", "envelope", "n50", "1/h", 1),
             ("창면적비 WWR", "geometry", "wwr", "", 2), ("난방 방식", "systems", "heat_type", "", 0), ("난방 효율/COP", "systems", "heat_eff", "", 2),
             ("냉방 COP", "systems", "cool_cop", "", 2), ("공조 방식", "systems", "hvac_system", "", 0), ("환기 열회수 효율", "systems", "hr_eff", "", 2),
             ("송풍기 비동력 SFP", "systems", "sfp", "kW/(m³/s)", 2), ("급탕 방식", "systems", "dhw_type", "", 0), ("급탕 효율/COP", "systems", "dhw_eff", "", 2),
             ("조명밀도 LPD", "systems", "lpd", "W/m²", 1), ("기기발열 EPD", "systems", "epd", "W/m²", 1),
             ("난방 설정온도", "operation", "heat_sp", "°C", 1), ("냉방 설정온도", "operation", "cool_sp", "°C", 1)]
LAB = {**building.HEAT_TYPES, **building.DHW_TYPES, **energy.HVAC_SYSTEMS}


def spec_table(ci, user_inp):
    src = {a["항목"]: a for a in ci["_assumptions"]}
    amap = {"wall_u": "외벽 열관류율 U (W/m²K)", "roof_u": "지붕 열관류율 U (W/m²K)", "floor_u": "바닥 열관류율 U (W/m²K)", "win_u": "창호 열관류율 U (W/m²K)",
            "shgc": "창호 SHGC", "n50": "기밀성능 n50 (1/h)", "wwr": "창면적비 WWR", "heat_type": "난방방식", "heat_eff": "난방 효율/COP",
            "cool_cop": "냉방 COP (계절 평균 기준)", "hvac_system": "공조방식", "hr_eff": "열회수 효율", "sfp": "송풍기 SFP", "dhw_type": "급탕방식",
            "dhw_eff": "급탕 효율/COP", "lpd": "조명밀도 LPD (W/m²)", "epd": "기기발열 EPD (W/m²)", "heat_sp": "난방 설정온도(°C)", "cool_sp": "냉방 설정온도(°C)"}
    rows = []
    for lab, sec, key, unit, dg in SPEC_ROWS:
        v = ci[sec].get(key)
        a = src.get(amap.get(key, ""), None)
        vs = LAB.get(v, v) if isinstance(v, str) else (num(v, dg) if v is not None else "-")
        rows.append({"항목": lab, "제안값": f"{vs} {unit}".strip(), "구분": "기본값 제안" if a else "사용자 입력",
                     "출처·근거": (a["출처/근거"][:110] if a else "화면 2 / 상세 입력"), "상태": a["상태"] if a else "입력"})
    return rows


def space_conditions(ci):
    p = ci["_profile"]
    d = building.make_design(ci)
    gfa = ci["geometry"]["gfa"]
    persons = gfa / d["occ_m2_pp"]
    oa = persons * d["oa_lps_person"] + gfa * d["oa_lps_m2"]
    vol = gfa * ci["geometry"]["floor_height"]
    return [("재실 인원(설계)", f"{persons:,.1f} 명 ({d['occ_m2_pp']:.1f} m²/인)"), ("운영 시간", f"{d['op_start']}시~{d['op_end']}시, 연 {d['op_days']}일"),
            ("실내 설정온도 난방/냉방", f"{d['heat_sp']:.0f} / {d['cool_sp']:.0f} °C (비운영 {d['heat_sb']:.0f} / {d['cool_sb']:.0f} °C)"),
            ("필요 환기량(외기)", f"{oa:,.0f} L/s = {oa * 3.6:,.0f} m³/h (환기횟수 약 {oa * 3.6 / vol:.2f} 회/h)"),
            ("환기 기준", f"{d['oa_lps_person']:.1f} L/s·인 + {d['oa_lps_m2']:.2f} L/s·m²"),
            ("급탕 사용량", f"{d['dhw_l_m2_day'] * gfa:,.0f} L/일 (45K 승온 기준)"), ("조명 / 기기 부하", f"{d['lpd']:.1f} / {d['epd']:.1f} W/m²"),
            ("프로파일 출처", p["source"][:120])]


def page_baseline(inp):
    st.header("3. 기준 설계안 생성 (Baseline)")
    c = country_of(inp)
    if not c:
        st.error("먼저 화면 1에서 프로젝트 위치를 지정하세요.")
        return
    ci, err = completed(inp)
    if err:
        st.error(f"입력 확인 필요: {err}")
        return
    site = cur_site(inp)
    g = ci["geometry"]
    st.write(f"**{inp['project']['name']}** · {db.city(inp['project']['city_id'])['name']} · {building.USE_LABELS[inp['project']['use']]} · "
             f"연면적 {g['gfa']:,.0f} m² · 지상 {g['floors']}층 · 층고 {g['floor_height']:.1f} m")
    t1, t2, t3, t4 = st.tabs(["🏗 기본 사양 제안", "🌡 ASHRAE 기후조건", "📏 규모·층고 비교 대안", "⚡ 기준 에너지 해석 · 법규 검토"])
    with t1:
        a, b = st.columns([1.6, 1])
        with a:
            st.markdown("**건축·기계설비 기본 사양** — 지역 법규 최소기준과 용도별 표준값으로 제안합니다. 화면 2 하단 '상세 입력'에서 언제든 수정할 수 있습니다.")
            st.dataframe(pd.DataFrame(spec_table(ci, inp)), hide_index=True, use_container_width=True, height=560)
        with b:
            st.markdown("**실내 사용조건** (용도별 스케줄·부하)")
            st.dataframe(pd.DataFrame(space_conditions(ci), columns=["항목", "값"]), hide_index=True, use_container_width=True)
            cst = ci["cost"]["construction_cost"]
            st.metric("예상 초기 건축비 (기준 공사비)", money(cst, sym_of(inp)), f"{cst / g['gfa']:,.0f} /m²", delta_color="off")
            st.caption("공사비 단가는 공개자료 범위 기반 **추정**입니다. 실제 견적이 있으면 화면 2 '상세 입력 → 공사비'에 입력하세요.")
        with st.expander("적용된 모든 기본값과 출처 보기"):
            st.dataframe(pd.DataFrame(ci["_assumptions"]).astype(str), hide_index=True, use_container_width=True)
    with t2:
        render_climate(inp)
    with t3:
        st.write("권장 면적·층고는 정답이 아니라 **비교 대안**입니다. 같은 연면적에서 층수와 층고를 바꿨을 때의 외피면적·에너지·요금을 간편모델로 빠르게 비교합니다(경향 비교용 추정).")
        if st.button("층수·층고 대안 비교 실행 (간편 추정, 약 5초)"):
            rows = []
            f0, h0 = g["floors"], g["floor_height"]
            for f in sorted({max(1, f0 - 1), f0, f0 + 1}):
                for h in sorted({round(max(2.3, h0 - 0.3), 2), round(h0, 2), round(h0 + 0.3, 2)}):
                    i2 = raw(inp)
                    i2["geometry"].update(floors=f, floor_height=h, footprint=None)
                    r = design.simulate(i2, mode="quick", sizing=False)
                    rows.append({"층수": f, "층고 m": h, "층별 면적 m²": round(g["gfa"] / f, 1), "건물 높이 m": round(f * h, 1),
                                 "외피면적/연면적": round(r["geo"]["envelope_area"] / r["geo"]["gfa"], 2), "EUI kWh/m²": round(r["annual"]["eui"], 1),
                                 "난방 kWh/m²": round(r["thermal"]["heat_kwh_m2"], 1), "냉방 kWh/m²": round(r["thermal"]["cool_kwh_m2"], 1),
                                 "연간 에너지요금": round(r["energy_cost"]), "현재 설계": "◀" if (f == f0 and abs(h - h0) < 1e-6) else ""})
            st.session_state.size_alts = rows
        if st.session_state.get("size_alts"):
            st.dataframe(pd.DataFrame(st.session_state.size_alts), hide_index=True, use_container_width=True)
            st.caption("층수를 늘리면 지붕·바닥 열손실은 줄고 외벽 면적은 늘어납니다. 층고를 높이면 외벽 면적과 체적(환기·침기 부하)이 함께 늘어납니다. "
                       "공간 활용성(천장고, 계단·코어 면적)은 계산에 포함되지 않으므로 함께 검토하세요.")
    with t4:
        res, stale = base_state(inp)
        mode = inp["project"].get("mode", "detailed")
        if mode == "detailed" and not db.eplus_exe():
            st.error("EnergyPlus를 찾을 수 없어 간편모델로 해석합니다.")
        lab = "▶ 기준 설계안 에너지 시뮬레이션 실행 " + ("(EnergyPlus 연간 해석 + 설계일 최대부하)" if mode == "detailed" else "(간편 추정)")
        if st.button(lab, type="primary", use_container_width=True):
            box = st.empty()
            with st.spinner("해석 중…"):
                try:
                    res = design.simulate(raw(inp), label="기준안", log=lambda m: box.info(m))
                    st.session_state.base_res, st.session_state.base_sig, st.session_state.base_inp = res, sig(inp), raw(inp)
                    stale = False
                    box.empty()
                except Exception as e:
                    import traceback
                    st.error(f"해석 오류: {e}")
                    st.code(traceback.format_exc())
        if not res:
            st.info("버튼을 눌러 기준 설계안의 연간 에너지 사용량·요금·최대부하를 계산하세요.")
            return
        if stale:
            st.warning("입력이 바뀌었습니다. 아래 결과는 이전 입력 기준입니다 — 다시 실행하세요.")
        result_cards(res)
        L = lcc_table(res)
        s = res["symbol"]
        k = st.columns(4)
        k[0].metric("예상 초기 건축비", money(res["construction_cost"], s))
        for j, n in enumerate((10, 20, 30)):
            k[j + 1].metric(f"{n}년 LCC (공사비+에너지·물)", money(L[n], s))
        st.caption(f"LCC 가정: 할인율 {res['econ']['discount_rate'] * 100:.1f}%, 물가 {res['econ']['inflation'] * 100:.1f}%, 에너지가격 시나리오 {res['econ']['escalation']} "
                   "(화면 2 '상세 입력 → 경제성 가정'에서 변경). 유지관리·설비 교체비는 대안 비교에서 증감분으로 반영합니다.")
        a, b = st.columns(2)
        a.plotly_chart(end_use_fig({"기준안": res}), use_container_width=True)
        b.plotly_chart(monthly_fig(res), use_container_width=True)
        a, b = st.columns(2)
        with a:
            st.markdown("**연간 에너지 요금 내역**")
            st.dataframe(pd.DataFrame([{"항목": k_, "금액": f"{s}{v:,.0f}"} for k_, v in res["bill"]["items"].items() if abs(v) > 0.5] + [{"항목": "합계", "금액": f"{s}{res['energy_cost']:,.0f}"}]),
                         hide_index=True, use_container_width=True)
        with b:
            st.markdown("**용도별 연간 에너지**")
            st.dataframe(pd.DataFrame([{"용도": k_, "kWh/년": f"{v:,.0f}", "kWh/m²": f"{v / res['geo']['gfa']:.1f}"} for k_, v in res["end_use"].items()]),
                         hide_index=True, use_container_width=True)
        st.subheader("지역 법규 충족 여부 (설계 초기 검토)")
        rows = codecheck.check(ci, res, site, inp["site"].get("zoning"))
        sm = codecheck.summary(rows)
        st.write(" · ".join(f"{k_} {v}건" for k_, v in sm.items()))
        status_table(rows, ["분야", "항목", "설계값", "기준", "판정", "근거"])
        st.caption("※ 프로그램의 판정은 인허가 결과를 보장하지 않습니다. '추가 검토 필요' 항목은 공식 계산(에너지절약계획서, NTA 8800 인증 소프트웨어, COMcheck 등)과 허가권자 협의가 필요합니다.")
        if res.get("eplus"):
            e = res["eplus"]
            st.caption(f"EnergyPlus: {'정상 종료' if e['ok'] else '실패'} · 경고 {e['warnings']}건 · Severe {e['severe']}건 · {e['elapsed_s']}초")


def future_block(inp):
    """미래 기후(기온 상승) 민감도 — 착안: IES VE·RETScreen의 기후 변화 검토. 시나리오 파일이 아닌 균일 기온 상승 가정."""
    from core import future
    base, _ = base_state(inp)
    if not base:
        return
    with st.expander("🌡 미래 기후 민감도 — 기온이 오르면 이 설계안의 에너지가 어떻게 달라지나 (선택)"):
        st.caption("현재 기상 파일의 기온을 연중 일정하게 올려 같은 설계안을 다시 해석합니다. **기후 시나리오 예측이 아니라 민감도 시험**입니다 "
                   "(한국·미국·네덜란드용 무료 미래 기후 파일이 없어 균일 상승을 가정). 일사·습도 패턴·폭염 빈도 변화와 설계용 최대부하 조건은 바뀌지 않습니다.")
        c1, c2 = st.columns([2, 1])
        ds = c1.multiselect("기온 상승 폭 (K)", [1.0, 1.5, 2.0, 3.0, 4.0], default=[1.0, 2.0, 3.0], key="fut_d")
        md = c2.radio("해석 방식", ["quick", "detailed"], horizontal=True, key="fut_mode",
                      format_func=lambda x: "간편(수 초)" if x == "quick" else "정밀 EnergyPlus(상승 폭마다 1회)")
        if st.button("민감도 해석 실행", key="fut_run", disabled=not ds):
            ph = st.empty()
            try:
                with st.spinner("해석 중…"):
                    st.session_state.fut_rows = {"sig": sig(inp), "rows": future.sensitivity(raw(inp), tuple(sorted(ds)), md, log=ph.write)}
            except Exception as e:
                st.error(f"민감도 해석 실패: {e}")
            ph.empty()
        fr = st.session_state.get("fut_rows")
        if fr:
            if fr["sig"] != sig(inp):
                st.warning("입력이 바뀌었습니다. 아래 표는 이전 입력의 결과입니다 — 다시 실행하세요.")
            R, s = fr["rows"], fr["rows"][0]["symbol"]
            b = R[0]
            st.dataframe(pd.DataFrame([{"기온": "현재" if r["dT"] == 0 else f"+{r['dT']:g} K", "연평균 기온 °C": round(r["mean_t"], 1), "EUI kWh/m²": round(r["eui"], 1),
                                        "난방 요구량 kWh/m²": round(r["heat_kwh_m2"], 1), "냉방 요구량 kWh/m²": round(r["cool_kwh_m2"], 1),
                                        "연중 최대 냉방 kW": None if r["peak_cool_kw"] is None else round(r["peak_cool_kw"], 1),
                                        "에너지 비용/년": f"{s}{r['energy_cost']:,.0f}", "비용 변화": "-" if r["dT"] == 0 else f"{(r['energy_cost'] / b['energy_cost'] - 1) * 100:+.1f}%",
                                        "CO₂ t/년": round(r["co2_t"], 1)} for r in R]), hide_index=True, use_container_width=True)
            st.caption(f"해석 방식: {R[0]['source']}. 설계안의 외피·설비 사양은 현재 기후 기준으로 고정했습니다.")


# ====================================================================== 화면 4
def _start_values(inp_start):
    ci, err = completed(inp_start)
    if err:
        return None, None
    d = building.make_design(ci)
    return ci, d


def _option_form(ci, d, key):
    """옵션 입력 위젯. 반환: 폼 값 dict"""
    g, e, s, o = ci["geometry"], ci["envelope"], ci["systems"], ci["operation"]
    resi = ci["project"]["use"] in building.RESI_USES
    v = {}
    with st.expander("🧭 값을 잘 모르겠다면 — 성능 수준으로 한 번에 바꾸기 · 일반적인 값 보기"):
        ui_presets.level_for_form(ci, ci, key,
                                  {"wall_u": "wu", "roof_u": "ru", "floor_u": "fu", "win_u": "nu", "shgc": "sh", "n50": "n50", "hr_eff": "hr", "lpd": "lpd"},
                                  {"wall_u": (0.05, 3.0), "roof_u": (0.05, 3.0), "floor_u": (0.05, 3.0), "win_u": (0.4, 6.0), "shgc": (0.1, 0.9), "n50": (0.3, 15.0),
                                   "hr_eff": (0.0, 0.92), "lpd": (0.5, 30.0), "cool_cop": (1.5, 9.0)})
        st.caption("🟢 공식·문헌 = 원문에서 직접 확인 / 🟡 2차 인용 = 해설 자료에서 확인 / ⚪ 추정 = 실무 통념값(참고용)")
        st.dataframe(ui_presets.reference_table(country_of(ci), ci["project"]["use"]), hide_index=True, use_container_width=True, height=300)
        c = st.columns(4)
        v["orientation"] = c[0].number_input("건물 방향 (°)", value=float(g["orientation"]), min_value=0.0, max_value=359.0, step=15.0, key=key + "ori")
        shp = list(k for k in ("rect", "L", "U") ) + (["custom"] if g.get("shape") == "custom" else [])
        v["shape"] = c[1].selectbox("평면 형태", shp, index=shp.index(g.get("shape") or "rect"), format_func=lambda x: {"rect": "직사각형", "L": "L자형", "U": "U자형", "custom": "3D 모델 평면"}[x], key=key + "shp")
        v["aspect_ratio"] = c[2].number_input("장단변비 (길이÷폭)", value=float(g["aspect_ratio"]), min_value=1.0, max_value=8.0, step=0.1, key=key + "ar")
        v["wwr"] = c[3].number_input("창면적비 WWR", value=float(g["wwr"]), min_value=0.02, max_value=0.95, step=0.05, key=key + "wwr")
        c = st.columns(4)
        v["floors"] = int(c[0].number_input("층수 (연면적 유지)", value=int(g["floors"]), min_value=1, max_value=120, key=key + "fl"))
        v["floor_height"] = c[1].number_input("층고 (m)", value=float(g["floor_height"]), min_value=2.2, max_value=20.0, step=0.1, key=key + "fh")
        v["wall_u"] = c[2].number_input("외벽 U (W/m²K)", value=float(e["wall_u"]), min_value=0.05, max_value=3.0, step=0.01, format="%.3f", key=key + "wu")
        v["roof_u"] = c[3].number_input("지붕 U (W/m²K)", value=float(e["roof_u"]), min_value=0.05, max_value=3.0, step=0.01, format="%.3f", key=key + "ru")
        c = st.columns(4)
        v["floor_u"] = c[0].number_input("바닥 U (W/m²K)", value=float(e["floor_u"]), min_value=0.05, max_value=3.0, step=0.01, format="%.3f", key=key + "fu")
        v["win_u"] = c[1].number_input("창호 U (W/m²K)", value=float(e["win_u"]), min_value=0.4, max_value=6.0, step=0.05, format="%.2f", key=key + "nu")
        v["shgc"] = c[2].number_input("창호 SHGC", value=float(e["shgc"]), min_value=0.1, max_value=0.9, step=0.01, format="%.2f", key=key + "sh")
        v["n50"] = c[3].number_input("기밀성능 n50 (1/h)", value=float(e["n50"]), min_value=0.3, max_value=15.0, step=0.1, key=key + "n50")
        v["shading"] = st.checkbox("외부 차양 설치 (남·동·서 창, 유효 SHGC×0.65)", bool(s.get("shading")), key=key + "shd")
    with st.expander("⚙ 기계설비 옵션 (열원·환기·급탕·제어)", expanded=True):
        c = st.columns(4)
        ht = list(building.HEAT_TYPES)
        v["heat_type"] = c[0].selectbox("난방 열원", ht, index=ht.index(s["heat_type"]), format_func=building.HEAT_TYPES.get, key=key + "ht")
        same = v["heat_type"] == s["heat_type"]
        dflt = float(s["heat_eff"]) if same else {"gas_boiler": 0.92, "ashp": 3.2, "gshp": 4.2, "district": 0.98, "electric": 1.0}[v["heat_type"]]
        v["heat_eff"] = c[1].number_input("난방 효율 η / 계절 COP", value=dflt, min_value=0.5, max_value=7.0, step=0.05, key=key + "he" + v["heat_type"])
        v["cool_cop"] = c[2].number_input("냉방 계절 COP", value=float(s["cool_cop_seasonal"]), min_value=1.5, max_value=9.0, step=0.1, key=key + "cc")
        hs = [k for k in energy.HVAC_SYSTEMS if (k != "resi" or resi)]
        v["hvac_system"] = c[3].selectbox("공조·냉난방 방식", hs, index=hs.index(s["hvac_system"]) if s["hvac_system"] in hs else 0, format_func=energy.HVAC_SYSTEMS.get, key=key + "hv")
        c = st.columns(4)
        v["hr_eff"] = c[0].number_input("전열교환기(열회수) 효율 (0=없음)", value=float(s["hr_eff"] or 0.0), min_value=0.0, max_value=0.92, step=0.05, key=key + "hr")
        v["oa_mult"] = c[1].number_input("환기량 배율 (기준 대비)", value=float(s.get("oa_mult") or 1.0), min_value=1.0, max_value=2.0, step=0.1, key=key + "oa",
                                         help="법정·표준 최소 환기량은 줄일 수 없으므로 1.0 이상만 선택할 수 있습니다.")
        v["sfp"] = c[2].number_input("송풍기 비동력 SFP", value=float(s["sfp"]), min_value=0.0, max_value=5.0, step=0.1, key=key + "sfp")
        v["dcv"] = c[3].checkbox("수요제어환기 (CO₂ DCV)", bool(s.get("dcv")), key=key + "dcv")
        c = st.columns(4)
        v["economizer"] = c[0].checkbox("외기냉방 (이코노마이저/창 개방)", bool(s["economizer"]), key=key + "eco")
        dt = list(building.DHW_TYPES)
        v["dhw_type"] = c[1].selectbox("급탕 방식", dt, index=dt.index(s["dhw_type"]), format_func=building.DHW_TYPES.get, key=key + "dt")
        same = v["dhw_type"] == s["dhw_type"]
        dflt = float(s["dhw_eff"]) if same else {"gas": 0.88, "electric": 0.95, "hp": 3.0, "district": 0.95}[v["dhw_type"]]
        v["dhw_eff"] = c[2].number_input("급탕 효율/COP", value=dflt, min_value=0.5, max_value=5.0, step=0.05, key=key + "de" + v["dhw_type"])
        wl = ["기준", "W1 절수기구", "W2 고효율 절수", "W3 절수+빗물/중수"]
        v["water_level"] = c[3].selectbox("절수 설비", range(4), index=int(s.get("water_level") or 0), format_func=lambda i: wl[i], key=key + "wl")
        c = st.columns(4)
        v["heat_sp"] = c[0].number_input("난방 설정온도 (°C)", value=float(o["heat_sp"]), min_value=16.0, max_value=24.0, step=0.5, key=key + "hsp",
                                         help="쾌적 범위(16~24°C) 안에서만 조정")
        v["cool_sp"] = c[1].number_input("냉방 설정온도 (°C)", value=float(o["cool_sp"]), min_value=22.0, max_value=28.0, step=0.5, key=key + "csp")
        v["op_start"] = int(c[2].number_input("운영(공조) 시작 시각", value=int(o["op_start"]), min_value=0, max_value=23, key=key + "os"))
        v["op_end"] = int(c[3].number_input("운영(공조) 종료 시각", value=int(o["op_end"]), min_value=1, max_value=24, key=key + "oe"))
    with st.expander("💡 전기·신재생 옵션 (조명·태양광·ESS·BEMS)", expanded=True):
        c = st.columns(4)
        v["lpd"] = c[0].number_input("조명밀도 LPD (W/m²)", value=float(s["lpd"]), min_value=0.5, max_value=30.0, step=0.5, key=key + "lpd")
        v["light_ctrl"] = c[1].number_input("조명 제어계수 (1=제어 없음)", value=float(s["light_ctrl"]), min_value=0.3, max_value=1.0, step=0.05, key=key + "lc",
                                            help="재실·주광 연동 제어 시 0.6~0.8")
        roof_kwp = ci["geometry"]["gfa"] / ci["geometry"]["floors"] * 0.15
        v["pv_kwp"] = c[2].number_input("태양광 (kWp)", value=float(s.get("pv_kwp") or 0.0), min_value=0.0, step=1.0, key=key + "pv",
                                        help=f"지붕 전체 설치 시 약 {roof_kwp:,.0f} kWp (0.15 kWp/m²)")
        v["ess_kwh"] = c[3].number_input("ESS 용량 (kWh)", value=float(s.get("ess_kwh") or 0.0), min_value=0.0, step=1.0, key=key + "ess",
                                         help="출력은 용량의 1/2(2시간율) 가정. 태양광 잉여 저장·피크 저감·시간대 요금 차익 운전")
        v["bems"] = st.checkbox("BEMS / HEMS 적용 (공조 5%·조명 3% 운영 절감, 문헌 하한 추정)", bool(s.get("bems")), key=key + "bems")
    return v


FIELD_SEC = {"orientation": "geometry", "shape": "geometry", "aspect_ratio": "geometry", "wwr": "geometry", "floors": "geometry", "floor_height": "geometry",
             "wall_u": "envelope", "roof_u": "envelope", "floor_u": "envelope", "win_u": "envelope", "shgc": "envelope", "n50": "envelope",
             "heat_sp": "operation", "cool_sp": "operation", "op_start": "operation", "op_end": "operation"}
FIELD_LAB = {"orientation": "건물 방향", "shape": "평면 형태", "aspect_ratio": "장단변비", "wwr": "창면적비", "floors": "층수", "floor_height": "층고",
             "wall_u": "외벽 U", "roof_u": "지붕 U", "floor_u": "바닥 U", "win_u": "창호 U", "shgc": "SHGC", "n50": "기밀 n50", "shading": "외부 차양",
             "heat_type": "난방 열원", "heat_eff": "난방 효율", "cool_cop": "냉방 COP", "hvac_system": "공조 방식", "hr_eff": "열회수 효율", "oa_mult": "환기량 배율",
             "sfp": "SFP", "dcv": "DCV", "economizer": "외기냉방", "dhw_type": "급탕 방식", "dhw_eff": "급탕 효율", "water_level": "절수", "heat_sp": "난방 설정온도",
             "cool_sp": "냉방 설정온도", "op_start": "운영 시작", "op_end": "운영 종료", "lpd": "LPD", "light_ctrl": "조명 제어", "pv_kwp": "태양광 kWp",
             "ess_kwh": "ESS kWh", "bems": "BEMS"}


def _apply_changes(inp_start, ci, v):
    """폼 값 중 시작 설계와 다른 항목만 입력에 반영. 반환: (새 입력, 변경 목록)."""
    new = raw(inp_start)
    cur = {**{k: ci["geometry"].get(k) for k in ("orientation", "shape", "aspect_ratio", "wwr", "floors", "floor_height")},
           **{k: ci["envelope"].get(k) for k in ("wall_u", "roof_u", "floor_u", "win_u", "shgc", "n50")},
           **{k: ci["operation"].get(k) for k in ("heat_sp", "cool_sp", "op_start", "op_end")},
           **{k: ci["systems"].get(k) for k in ("heat_type", "heat_eff", "hvac_system", "hr_eff", "oa_mult", "sfp", "dcv", "economizer", "dhw_type", "dhw_eff",
                                                "water_level", "lpd", "light_ctrl", "pv_kwp", "ess_kwh", "bems", "shading")},
           "cool_cop": ci["systems"]["cool_cop_seasonal"]}
    changes = []
    for k, val in v.items():
        c0 = cur.get(k)
        if c0 is None and isinstance(val, (int, float)) and not isinstance(val, bool):
            c0 = 0
        if isinstance(val, bool) or isinstance(c0, bool):
            diff = bool(val) != bool(c0)
        elif isinstance(val, (int, float)) and isinstance(c0, (int, float)):
            diff = abs(float(val) - float(c0)) > 1e-9
        else:
            diff = val != c0
        if not diff:
            continue
        sec = FIELD_SEC.get(k, "systems")
        new[sec][k] = val
        if k == "cool_cop":
            new["systems"]["cool_iplv"] = None
        if k in ("heat_sp", "cool_sp"):
            new["operation"]["heat_setback" if k == "heat_sp" else "cool_setback"] = None
        if k == "floors":
            new["geometry"]["footprint"] = None
        fmt = lambda x: LAB.get(x, x) if isinstance(x, str) else ("적용" if x is True else "미적용" if x is False else (f"{x:g}" if x is not None else "-"))
        changes.append(f"{FIELD_LAB.get(k, k)}: {fmt(c0)} → {fmt(val)}")
    return new, changes


def compare_table(base, A, sym):
    rows = [{"설계안": "기준안", "EUI kWh/m²": round(base["annual"]["eui"], 1), "난방 kWh/m²": round(base["thermal"]["heat_kwh_m2"], 1),
             "냉방 kWh/m²": round(base["thermal"]["cool_kwh_m2"], 1), "최대 난방 kW": round(base["peak"]["design_heat_kw"], 1),
             "최대 냉방 kW": round(base["peak"]["design_cool_kw"], 1), "에너지요금/년": f"{sym}{base['energy_cost']:,.0f}", "절감액/년": "-", "증감 공사비": "-",
             "단순 회수": "-", "20년 NPV": "-", "30년 NPV": "-", "CO₂ t/년": round(base["co2_t"], 1), "변경 내용": "-"}]
    for name, a in A.items():
        r, c = a["res"], a["cmp"]
        rows.append({"설계안": name, "EUI kWh/m²": round(r["annual"]["eui"], 1), "난방 kWh/m²": round(r["thermal"]["heat_kwh_m2"], 1),
                     "냉방 kWh/m²": round(r["thermal"]["cool_kwh_m2"], 1), "최대 난방 kW": round(r["peak"]["design_heat_kw"], 1),
                     "최대 냉방 kW": round(r["peak"]["design_cool_kw"], 1), "에너지요금/년": f"{sym}{r['energy_cost']:,.0f}",
                     "절감액/년": f"{sym}{c['energy_saving']:,.0f}", "증감 공사비": f"{sym}{c['capex_inc']:,.0f}",
                     "단순 회수": _fmt_pb(_ind(c, 20)["simple_payback"]),
                     "20년 NPV": f"{sym}{_ind(c, 20)['npv']:,.0f}", "30년 NPV": f"{sym}{_ind(c, 30)['npv']:,.0f}", "CO₂ t/년": round(r["co2_t"], 1),
                     "변경 내용": "; ".join(a.get("changes", []))[:120]})
    return rows


def _ind(c, n):
    return c["ind"].get(n) or c["ind"].get(str(n))


def save_alt(inp, name, alt_inp, res, cmp_, changes):
    A = alts()
    A[name] = {"inp": alt_inp, "res": res, "cmp": cmp_, "changes": changes, "base_sig": st.session_state.get("base_sig")}
    try:
        sitedb.save_alternative(project_key(inp), name, alt_inp, {"res": res, "cmp": cmp_, "base_sig": st.session_state.get("base_sig"), "changes": changes})
    except Exception as e:
        st.warning(f"대안을 DB에 저장하지 못했습니다(화면에는 유지됩니다): {e}")


def page_options(inp):
    st.header("4. 설계 옵션 변경 · 대안 비교")
    base, stale = base_state(inp)
    if not base:
        st.warning("먼저 '3. 기준 설계안 생성'에서 기준 에너지 해석을 실행하세요.")
        return
    if stale:
        st.warning("기준 설계 입력이 바뀌었습니다. 화면 3에서 기준안을 다시 해석해야 대안과 정확히 비교됩니다.")
    A = load_alts(inp)
    for a in A.values():
        a.setdefault("changes", [])
    sym = base["symbol"]
    st.caption("옵션을 바꾸면 고정 절감률을 곱하는 것이 아니라 **바뀐 설계안 전체를 다시 열해석**합니다(여러 옵션의 상호작용 반영). 기준안과 같은 기상·요금·운영 조건으로 비교합니다.")
    names = ["기준안"] + list(A)
    c1, c2 = st.columns([1, 2])
    start = c1.selectbox("출발점 (이 설계에서 옵션을 변경)", names, key="opt_start")
    name = c2.text_input("새 대안 이름", value=f"대안 {len(A) + 1}", key=f"opt_name{len(A)}")
    inp_start = (st.session_state.get("base_inp") or raw(inp)) if start == "기준안" else A[start]["inp"]
    ci, d = _start_values(inp_start)
    if ci is None:
        st.error("출발점 입력을 해석할 수 없습니다.")
        return
    v = _option_form(ci, d, key=wkey("of") + start)
    new_inp, changes = _apply_changes(inp_start, ci, v)
    if changes:
        st.info("변경 항목: " + " · ".join(changes))
    else:
        st.write("변경한 항목이 없습니다. 위 옵션 값을 바꾸세요.")
    if st.button("▶ 이 대안 에너지 시뮬레이션 실행" + (" (EnergyPlus)" if inp["project"].get("mode") == "detailed" else " (간편 추정)"), type="primary", disabled=not changes,
                 use_container_width=True):
        box = st.empty()
        with st.spinner("대안 해석 중…"):
            try:
                res = design.simulate(new_inp, label=name, log=lambda m: box.info(m))
                cmp_ = design.compare(base, res)
                all_changes = (A[start]["changes"] if start != "기준안" else []) + changes
                save_alt(inp, name, new_inp, res, cmp_, all_changes)
                box.empty()
                st.success(f"'{name}' 해석 완료 ({res['elapsed_s']}초) — 아래 비교표에 추가했습니다.")
                st.rerun()
            except Exception as e:
                import traceback
                st.error(f"해석 오류: {e}")
                st.code(traceback.format_exc())
    st.divider()
    st.subheader("기준안 대비 대안 비교")
    if not A:
        st.write("저장된 대안이 없습니다.")
        return
    st.dataframe(pd.DataFrame(compare_table(base, A, sym)), hide_index=True, use_container_width=True)
    a, b = st.columns(2)
    a.plotly_chart(end_use_fig({"기준안": base, **{k: x["res"] for k, x in A.items()}}), use_container_width=True)
    fig = go.Figure()
    fig.add_trace(go.Bar(name="증감 공사비", x=list(A), y=[x["cmp"]["capex_inc"] for x in A.values()], marker_color="#90A4AE"))
    fig.add_trace(go.Bar(name="20년 순편익(NPV)", x=list(A), y=[_ind(x["cmp"], 20)["npv"] for x in A.values()], marker_color="#66BB6A"))
    fig.add_trace(go.Bar(name="30년 순편익(NPV)", x=list(A), y=[_ind(x["cmp"], 30)["npv"] for x in A.values()], marker_color="#2E7D32"))
    fig.update_layout(barmode="group", height=380, title=f"증감 공사비와 순현재가치 ({sym})", margin=dict(l=10, r=10, t=40, b=10), legend=dict(orientation="h", y=-0.2))
    b.plotly_chart(fig, use_container_width=True)
    sel = st.selectbox("대안 상세 보기", list(A), key="opt_detail")
    x = A[sel]
    result_cards(x["res"], base)
    t1, t2, t3 = st.tabs(["💰 증감 공사비·경제성", "📜 법규 검토", "⚙ 관리"])
    with t1:
        c = x["cmp"]
        if c["rows"]:
            st.dataframe(pd.DataFrame([{"항목": r[0], "물량": round(r[1], 2), "단위": r[2], "단가": f"{r[3]:,.2f}", "금액": f"{sym}{r[4]:,.0f}"} for r in c["rows"]]),
                         hide_index=True, use_container_width=True)
        else:
            st.write("공사비 증감이 없는 변경입니다(방향·설정온도·운전시간 등).")
        st.dataframe(pd.DataFrame([{"분석기간": f"{n}년", "LCC(대안)": f"{sym}{_ind(c, n)['lcc']:,.0f}", "LCC(기준안)": f"{sym}{_ind(c, n)['lcc_base']:,.0f}",
                                    "LCC 절감": f"{sym}{_ind(c, n)['lcc_saving']:,.0f}", "NPV": f"{sym}{_ind(c, n)['npv']:,.0f}",
                                    "단순 회수기간": _fmt_pb(_ind(c, n)["simple_payback"]), "할인 회수기간": _fmt_pb(_ind(c, n)["disc_payback"]),
                                    "IRR": "-" if _ind(c, n)["irr"] is None else f"{_ind(c, n)['irr'] * 100:.1f}%"} for n in (10, 20, 30)]),
                     hide_index=True, use_container_width=True)
        st.caption(f"연간 에너지 절감 {c['energy_saving_kwh']:,.0f} kWh · 유지관리비 증감 {sym}{c['maint_inc']:,.0f}/년 · 설비 수명 도래 시 교체비와 잔존가치 포함. "
                   "증감 공사비 단가는 대부분 **추정**(app/data/measures.json 'continuous') — 견적으로 교체하면 정확해집니다.")
    with t2:
        ca, _ = completed(x["inp"])
        if ca:
            rows = codecheck.check(ca, x["res"], cur_site(inp), inp["site"].get("zoning"))
            status_table(rows, ["분야", "항목", "설계값", "기준", "판정", "근거"])
    with t3:
        k1, k2 = st.columns(2)
        if k1.button("🗑 이 대안 삭제"):
            A.pop(sel, None)
            sitedb.delete_alternative(project_key(inp), sel)
            st.rerun()
        if k2.button("📌 이 대안을 현재 설계(기준 입력)로 적용"):
            st.session_state.inp = copy.deepcopy(x["inp"])
            st.session_state.wver = st.session_state.get("wver", 0) + 1
            st.session_state.R = None
            st.success("적용했습니다. 화면 3에서 기준안을 다시 해석하세요.")
            st.rerun()


# ====================================================================== 화면 5 보조
def cert_target(inp):
    """인증·경제성 분석 대상 설계안 선택. 반환: 분석에 쓸 입력."""
    A = load_alts(inp)
    opts = ["현재 설계(기준안)"] + list(A)
    sel = st.selectbox("인증·경제성 분석 대상 설계안", opts, key="cert_target",
                       help="설계 옵션을 바꾼 대안을 고르면, 그 대안을 출발점으로 인증 등급별 추가 조치·비용을 다시 계산합니다(에너지 성능 개선이 인증에 미치는 영향 확인).")
    st.session_state.cert_inp = raw(inp) if sel == opts[0] else copy.deepcopy(A[sel]["inp"])
    return st.session_state.cert_inp


def econ_overview(inp):
    base, _ = base_state(inp)
    A = load_alts(inp)
    if not base:
        st.info("화면 3·4에서 기준안과 대안을 해석하면 여기에 설계안별 초기투자비·에너지 비용·LCC·회수기간 요약이 표시됩니다.")
        return
    sym = base["symbol"]
    rows = []
    L0 = lcc_table(base)
    rows.append({"설계안": "기준안", "초기 건축비": f"{sym}{base['construction_cost']:,.0f}", "증감 공사비": "-", "연간 에너지 비용": f"{sym}{base['energy_cost']:,.0f}", "연간 절감액": "-",
                 "10년 LCC": f"{sym}{L0[10]:,.0f}", "20년 LCC": f"{sym}{L0[20]:,.0f}", "30년 LCC": f"{sym}{L0[30]:,.0f}", "단순 회수": "-", "할인 회수": "-"})
    for name, a in A.items():
        c = a["cmp"]
        rows.append({"설계안": name, "초기 건축비": f"{sym}{base['construction_cost'] + c['capex_inc']:,.0f}", "증감 공사비": f"{sym}{c['capex_inc']:,.0f}",
                     "연간 에너지 비용": f"{sym}{a['res']['energy_cost']:,.0f}", "연간 절감액": f"{sym}{c['energy_saving']:,.0f}",
                     "10년 LCC": f"{sym}{_ind(c, 10)['lcc']:,.0f}", "20년 LCC": f"{sym}{_ind(c, 20)['lcc']:,.0f}", "30년 LCC": f"{sym}{_ind(c, 30)['lcc']:,.0f}",
                     "단순 회수": _fmt_pb(_ind(c, 20)["simple_payback"]), "할인 회수": _fmt_pb(_ind(c, 30)["disc_payback"]),
                     "SIR(20년)": "-" if _ind(c, 20).get("sir") is None else f"{_ind(c, 20)['sir']:.2f}",
                     "AIRR(20년)": "-" if _ind(c, 20).get("airr") is None else f"{_ind(c, 20)['airr'] * 100:.1f}%"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("LCC = 초기 건축비(+증감 공사비) + 에너지·물 비용 현재가치 + 유지관리·교체비 − 잔존가치. 기준안 LCC는 공사비+에너지·물 비용만 포함합니다.  \n"
               "SIR(절감투자비율) = 운영 절감액의 현재가치 ÷ 추가 투자(초기투자+교체−잔존가치)의 현재가치 — 1보다 크면 투자비보다 절감이 큼. "
               "AIRR(조정내부수익률) = (1+할인율)×SIR^(1/N)−1 — 할인율보다 크면 경제성 있음. (NIST Handbook 135 / BLCC의 정의. "
               "이전에 저장한 대안은 '-'로 표시되며 다시 해석하면 계산됩니다.)")
    carbon_overview(base, A)


def carbon_overview(base, A):
    """생애주기 탄소(운영+내재) 비교."""
    from core import carbon
    st.markdown("#### 생애주기 탄소 (운영탄소 + 내재탄소)")
    E = db.load("factors.json")["embodied"]
    c1, c2, c3 = st.columns([1, 1.6, 1])
    yrs = c1.selectbox("분석기간 (년)", [20, 30, 50, 60], index=1, key="carbon_years")
    lv = c2.selectbox("내재탄소 수준 (건물 유형별 벤치마크)", list(E["levels"]) + ["custom"], key="carbon_level",
                      format_func=lambda k: "✏ 직접 입력" if k == "custom" else E["levels"][k])
    custom = None
    if lv == "custom":
        custom = c3.number_input("내재탄소 원단위 (kgCO₂e/m²)", value=1000.0, min_value=0.0, step=50.0, key="carbon_custom")
    rows, figs = [], []
    for name, res in [("기준안", base)] + [(n, a["res"]) for n, a in A.items()]:
        L = carbon.lifecycle(res, yrs, "bau" if lv == "custom" else lv, custom)
        rows.append({"설계안": name, "운영탄소 tCO₂e/년": round(L["operational_annual_t"], 2), f"운영탄소 {yrs}년 t": round(L["operational_t"], 1),
                     "내재탄소 t (추정)": round(L["embodied_t"], 1), "합계 t": round(L["total_t"], 1), "합계 kgCO₂e/m²": round(L["total_kg_m2"], 0),
                     "내재탄소 비중 %": None if L["embodied_share"] is None else round(L["embodied_share"] * 100, 0)})
        figs.append((name, L))
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    fig = go.Figure()
    fig.add_bar(name=f"운영탄소 ({yrs}년, 에너지 사용)", x=[n for n, _ in figs], y=[L["operational_t"] for _, L in figs], marker_color="#1565C0")
    fig.add_bar(name="내재탄소 (자재·시공·교체·폐기, 추정)", x=[n for n, _ in figs], y=[L["embodied_t"] for _, L in figs], marker_color="#8D6E63")
    fig.update_layout(barmode="stack", height=320, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="tCO₂e", legend=dict(orientation="h", y=1.12))
    st.plotly_chart(fig, use_container_width=True)
    L0 = figs[0][1]
    info, op = L0["embodied_info"], L0["op"]
    with st.expander("탄소 계산 범위·배출계수·출처"):
        st.markdown(f"- **운영탄소(B6)**: 연간 에너지원별 사용량 × 배출계수. 전력 {op['factors']['electricity']} · 가스 {op['factors']['gas']} · 지역난방 {op['factors']['district_heat']} kgCO₂e/kWh "
                    f"(기준: {op['year']}; {op['scope']}). 상태: {op['status']}  \n  출처: {op['source']}")
        st.markdown(f"- **내재탄소**: {L0['embodied_kg_m2']:,.0f} kgCO₂e/m² × 연면적 {L0['gfa']:,.0f} m². 범위 {info.get('scope', '사용자 입력')}. "
                    f"근거: {info['basis']}. 상태: **{info['status']}**  \n  출처: {info['source']}")
        for n in L0["notes"]:
            st.markdown(f"- {n}")


# ====================================================================== 화면 7 (설계 검토 보고서)
def opt_summary():
    ctx = st.session_state.get("opt_ctx")
    if not ctx:
        return None
    out = []
    for ob, lab in optimize.OBJECTIVES.items():
        m = optimize.feasible(ctx, min_save_pct=20.0 if ob == "capex" else None)
        i = optimize.pick(ctx, ob, m)
        if i is not None:
            out.append(dict(optimize.describe(ctx, i), objective=lab))
    return out


def cfd_bundle():
    ss = st.session_state
    return {k: ss.get("cfd_" + k) for k in ("outdoor", "indoor", "verify", "extra")}


def page_report(inp):
    from core import reports_v2
    st.header("8. 보고서 출력")
    st.subheader("① 설계 검토 보고서 (부지·기후·기준 설계안·법규·설계 대안·최적화)")
    base, stale = base_state(inp)
    if not base:
        st.info("화면 3에서 기준 설계안을 해석하면 설계 검토 보고서를 만들 수 있습니다.")
    else:
        if stale:
            st.warning("기준안 해석 이후 입력이 바뀌었습니다. 보고서는 마지막 해석 결과 기준으로 만들어집니다.")
        A = load_alts(inp)
        name = inp["project"]["name"]
        src = st.session_state.get("base_inp") or raw(inp)
        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown("**Excel** — 요약, 기준안 사양·가정(출처), ASHRAE 기후조건, 적용 법규·검토, 용도별·월별 에너지, 대안 비교, 증감 공사비(수량×단가 수식), 최적화, 단가 근거")
            if st.button("설계 검토 Excel 생성"):
                with st.spinner("생성 중…"):
                    st.session_state.dxlsx = reports_v2.excel(reports_v2.collect(src, base, A, cur_site(inp), opt_summary(), cfd_bundle()))
            if st.session_state.get("dxlsx"):
                st.download_button("⬇ 설계 검토 Excel 다운로드", st.session_state.dxlsx, file_name=f"{name}_설계검토.xlsx")
        with c2:
            st.markdown("**PDF** — 부지·기후, 기준 설계안 사양·결과, 법규 검토, 설계 대안 비교 그래프·표, 최적화 결과, 근거·한계")
            if st.button("설계 검토 PDF 생성"):
                with st.spinner("생성 중…"):
                    st.session_state.dpdf = reports_v2.pdf(reports_v2.collect(src, base, A, cur_site(inp), opt_summary(), cfd_bundle()))
            if st.session_state.get("dpdf"):
                st.download_button("⬇ 설계 검토 PDF 다운로드", st.session_state.dpdf, file_name=f"{name}_설계검토.pdf", mime="application/pdf")
        with c3:
            from core import inputs_io
            st.markdown("**입력조건·계산 근거 저장**")
            st.download_button("💾 입력값 저장 (JSON)", inputs_io.to_json(src), file_name=f"{name}_입력.json")
            if st.button("📁 outputs 폴더에 설계 검토 보고서 저장"):
                import os
                out = os.path.join(db.ROOT_DIR, "outputs")
                os.makedirs(out, exist_ok=True)
                ts = time.strftime("%Y%m%d_%H%M")
                D = reports_v2.collect(src, base, A, cur_site(inp), opt_summary(), cfd_bundle())
                open(os.path.join(out, f"{name}_{ts}_설계검토.xlsx"), "wb").write(reports_v2.excel(D))
                open(os.path.join(out, f"{name}_{ts}_설계검토.pdf"), "wb").write(reports_v2.pdf(D))
                open(os.path.join(out, f"{name}_{ts}_입력.json"), "w", encoding="utf-8").write(inputs_io.to_json(src))
                st.success(f"저장됨: {out}")
    st.divider()
    st.subheader("② 친환경 인증 경제성 보고서 (화면 5 분석 결과)")


# ====================================================================== 화면 6
OBJ_Y ={"lcc20": ("lcc20", "20년 LCC 증감"), "lcc30": ("lcc30", "30년 LCC 증감"), "capex": ("energy", "연간 순 에너지 사용량 kWh"), "energy": ("energy", "연간 순 에너지 사용량 kWh"),
         "opcost": ("opcost", "연간 운영비"), "peak": ("peak", "최대 냉난방 부하 kW"), "co2": ("co2", "탄소배출량 tCO₂/년"), "payback": ("lcc20", "20년 LCC 증감")}


def page_optimize(inp):
    st.header("6. 자동 최적화")
    c = country_of(inp)
    if not c:
        st.error("먼저 화면 1에서 프로젝트 위치를 지정하세요.")
        return
    st.caption("외피·차양·열원·환기·조명·BEMS·급탕·태양광·절수(데이터센터는 냉각·UPS 포함) 옵션 묶음의 **모든 조합**을 하나의 설계안으로 계산해, "
               "법규 최소기준을 지키면서 목표에 가장 유리한 조합을 찾습니다. 환기량·실내 설정온도는 바꾸지 않습니다(쾌적·환기 요건 유지).")
    A = load_alts(inp)
    opts = ["현재 설계(기준안)"] + list(A)
    c1, c2 = st.columns([1.2, 2])
    start = c1.selectbox("최적화 출발 설계안", opts, key="opt6_start")
    src = raw(inp) if start == opts[0] else copy.deepcopy(A[start]["inp"])
    ss = st.session_state
    key = sig(src)
    if c2.button("▶ 설계 옵션 조합 전수 평가 실행 (약 10~40초)", type="primary", use_container_width=True) or ss.get("opt_key") == "pending":
        bar = st.progress(0.0, text="준비 중…")
        try:
            ctx = optimize.run(src, progress=lambda m, f=None: bar.progress(min(max(f or 0.0, 0.0), 1.0), text=m))
            ss.opt_ctx, ss.opt_key = ctx, key
            ss.pop("opt_verify", None)
            bar.empty()
        except Exception as e:
            import traceback
            st.error(f"최적화 오류: {e}")
            st.code(traceback.format_exc())
            return
    ctx = ss.get("opt_ctx")
    if not ctx:
        st.info("버튼을 눌러 조합 평가를 실행하세요.")
        return
    if ss.get("opt_key") != key:
        st.warning("출발 설계안의 입력이 바뀌었습니다. 아래는 이전 평가 결과입니다 — 다시 실행하세요.")
    sym = ctx["currency"]
    G = ctx["G"]
    st.success(f"{G.n:,}개 조합 평가 완료 · 법규 충족 조합 {int(ctx['legal'].sum()):,}개 · 해석: {'EnergyPlus 기준안 보정' if ctx['calib'] else '간편모델'}")
    for r in ctx["rules"]:
        st.write("📜 " + r)
    st.subheader("최적화 목표와 제약조건")
    a, b, c_, d = st.columns([1.6, 1, 1, 1])
    ob = a.selectbox("최적화 목표", list(optimize.OBJECTIVES), format_func=optimize.OBJECTIVES.get, key="opt_obj")
    budget = b.number_input(f"추가 투자 예산 상한 ({sym}, 선택)", value=None, min_value=0.0, step=1e6 if sym == "₩" else 1e4, placeholder="제한 없음", key="opt_budget")
    msave = c_.number_input("최소 에너지 절감률 (%)", value=20.0 if ob == "capex" else 0.0, min_value=0.0, max_value=100.0, step=5.0, key="opt_ms" + ob)
    mpb = d.number_input("최대 회수기간 (년, 선택)", value=None, min_value=0.0, step=1.0, placeholder="제한 없음", key="opt_pb")
    mask = optimize.feasible(ctx, budget, msave or None, mpb)
    i = optimize.pick(ctx, ob, mask)
    if i is None:
        st.error("제약조건을 모두 만족하는 조합이 없습니다. 예산·절감률·회수기간 조건을 완화하세요.")
        return
    best = optimize.describe(ctx, i)
    st.subheader("추천 설계 조합")
    st.markdown(f"### {best['label']}")
    k = st.columns(6)
    k[0].metric("추가 초기투자비", money(best["capex_inc"], sym))
    k[1].metric("연간 순절감액", money(best["saving"], sym))
    k[2].metric("에너지 절감률(순)", f"{best['save_pct']:.1f}%")
    k[3].metric("회수기간", _fmt_pb(best["payback"]))
    k[4].metric("20년 LCC 증감", money(best["lcc20_inc"], sym), "절감" if best["lcc20_inc"] < 0 else "증가", delta_color="inverse" if best["lcc20_inc"] >= 0 else "normal")
    k[5].metric("최대부하 / CO₂ 저감", f"{best['peak_red_pct']:.0f}% / {best['co2_red_pct']:.0f}%")
    with st.expander("추천 조합의 구성 조치와 투자비 내역", expanded=True):
        if best["rows"]:
            st.dataframe(pd.DataFrame([{"조치": r[0], "물량": round(r[1], 1), "단위": r[2], "단가": f"{r[3]:,.0f}", "금액": f"{sym}{r[4]:,.0f}"} for r in best["rows"]]),
                         hide_index=True, use_container_width=True)
        else:
            st.write("기준 설계가 이미 목표에 가장 유리합니다(추가 조치 없음).")
    v1, v2 = st.columns(2)
    if v1.button("🔬 추천 조합을 EnergyPlus로 재해석해 검증"):
        with st.spinner("EnergyPlus 재해석 중…"):
            ss.opt_verify = (i, optimize.verify(ctx, i, best["label"]))
    if st.button("🌀 상위 후보를 CFD 로 쾌적성 검증 (화면 7 · 에너지 절약 + 쾌적성 충족 최종안 제안)", key="opt_to_cfd"):
        ss["nav_to"] = "7. CFD 환경 검증"
        st.rerun()
    if ss.get("opt_verify") and ss.opt_verify[0] == i:
        vf = ss.opt_verify[1]
        st.info(f"검증({vf['source']}): 연간 에너지요금 {sym}{vf['energy_cost']:,.0f} (조합 평가 {sym}{vf['screen_energy_cost']:,.0f}, 차이 {vf['diff_cost_pct']:+.1f}%), "
                f"에너지 사용량 차이 {vf['diff_kwh_pct']:+.1f}%")
    if v2.button("💾 추천 조합을 설계 대안으로 저장 (화면 4·5에서 비교)"):
        base, _ = base_state(inp)
        if not base:
            st.warning("화면 3에서 기준안을 먼저 해석해야 대안으로 저장할 수 있습니다.")
        else:
            with st.spinner("대안으로 변환해 해석 중…"):
                ai = optimize.to_inputs(ctx, i)
                res = design.simulate(ai, label="최적안")
                nm = f"최적안({optimize.OBJECTIVES[ob].split(' ')[0]} {optimize.OBJECTIVES[ob].split(' ')[1]})"
                save_alt(inp, nm, ai, res, design.compare(base, res), [best["label"]])
            st.success(f"'{nm}'(으)로 저장했습니다.")
    st.subheader("성능과 비용의 상충관계 (Trade-off)")
    ykey, ylab = OBJ_Y[ob]
    yopt = {"lcc20": "20년 LCC 증감", "lcc30": "30년 LCC 증감", "energy": "연간 순 에너지 사용량 kWh", "opcost": "연간 운영비", "peak": "최대 냉난방 부하 kW", "co2": "탄소배출량 tCO₂/년"}
    ysel = st.selectbox("세로축 지표", list(yopt), index=list(yopt).index(ykey), format_func=yopt.get, key="opt_y" + ob)
    idx, front = optimize.pareto(ctx, mask, "capex", ysel)
    V = ctx["V"]
    fig = go.Figure()
    fig.add_trace(go.Scattergl(x=V["capex"][idx], y=V[ysel][idx], mode="markers", marker=dict(size=4, color=V["save_pct"][idx], colorscale="Viridis", showscale=True,
                                                                                            colorbar=dict(title="절감률 %")), name="법규·제약 충족 조합",
                               text=[building.levels_label(G.rows[j]["levels"], G.axes)[:80] for j in idx], hovertemplate="%{text}<br>투자 %{x:,.0f}<br>%{y:,.0f}<extra></extra>"))
    fo = front[np.argsort(V["capex"][front])]
    fig.add_trace(go.Scatter(x=V["capex"][fo], y=V[ysel][fo], mode="lines+markers", line=dict(color="#E53935", width=2), marker=dict(size=7), name="파레토 전선(비지배 해)",
                             text=[building.levels_label(G.rows[j]["levels"], G.axes)[:80] for j in fo], hovertemplate="%{text}<br>투자 %{x:,.0f}<br>%{y:,.0f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=[V["capex"][i]], y=[V[ysel][i]], mode="markers", marker=dict(size=16, color="#FFD600", symbol="star", line=dict(color="black", width=1)), name="추천 조합"))
    fig.add_trace(go.Scatter(x=[0], y=[V[ysel][G.base_idx]], mode="markers", marker=dict(size=12, color="black", symbol="x"), name="출발 설계"))
    fig.update_layout(height=470, xaxis_title=f"추가 초기투자비 ({sym})", yaxis_title=yopt[ysel], margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.18))
    st.plotly_chart(fig, use_container_width=True)
    st.caption("오른쪽 아래로 갈수록 투자는 크고 지표는 좋아집니다. 빨간 선(파레토 전선) 위의 조합은 같은 투자로 더 나은 조합이 없는 해입니다.")
    with st.expander(f"목표 기준 상위 조합 8개 ({optimize.OBJECTIVES[ob]})"):
        st.dataframe(pd.DataFrame([{"조합": t["label"][:90], "추가 투자": f"{sym}{t['capex_inc']:,.0f}", "순절감/년": f"{sym}{t['saving']:,.0f}", "절감률 %": round(t["save_pct"], 1),
                                    "회수": _fmt_pb(t["payback"]), "20년 LCC 증감": f"{sym}{t['lcc20_inc']:,.0f}", "30년 LCC 증감": f"{sym}{t['lcc30_inc']:,.0f}",
                                    "최대부하 저감 %": round(t["peak_red_pct"], 1), "CO₂ 저감 %": round(t["co2_red_pct"], 1)} for t in optimize.top_table(ctx, ob, mask)]),
                     hide_index=True, use_container_width=True)
    with st.expander("목표별 최적 조합 한눈에 보기"):
        rows = []
        for o2 in optimize.OBJECTIVES:
            mm = optimize.feasible(ctx, budget, (msave or 20.0) if o2 == "capex" else (msave or None), mpb)
            j = optimize.pick(ctx, o2, mm)
            if j is None:
                continue
            t = optimize.describe(ctx, j)
            rows.append({"목표": optimize.OBJECTIVES[o2], "조합": t["label"][:70], "추가 투자": f"{sym}{t['capex_inc']:,.0f}", "순절감/년": f"{sym}{t['saving']:,.0f}",
                         "절감률 %": round(t["save_pct"], 1), "회수": _fmt_pb(t["payback"]), "20년 LCC 증감": f"{sym}{t['lcc20_inc']:,.0f}"})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        st.caption("'초기투자비 최소화'는 최소 에너지 절감률 조건(기본 20%)을 만족하는 조합 중 가장 싼 조합입니다.")
    with st.expander("두 옵션의 상호작용 확인 (예: 창호·단열 강화 vs 고효율 열원)"):
        ax = {a_: G.axes[a_]["label"] for a_ in G.axis_names}
        p1, p2, p3, p4 = st.columns(4)
        a1 = p1.selectbox("옵션 A 분야", list(ax), format_func=ax.get, key="ia_a")
        l1 = p2.selectbox("옵션 A 수준", range(1, len(G.axes[a1]["levels"])), format_func=lambda l: G.axes[a1]["levels"][l]["name"], key="ia_la" + a1)
        rest = [a_ for a_ in ax if a_ != a1]
        a2 = p3.selectbox("옵션 B 분야", rest, format_func=ax.get, index=min(2, len(rest) - 1), key="ia_b")
        l2 = p4.selectbox("옵션 B 수준", range(1, len(G.axes[a2]["levels"])), format_func=lambda l: G.axes[a2]["levels"][l]["name"], key="ia_lb" + a2)
        it = optimize.interaction(ctx, a1, l1, a2, l2)
        st.dataframe(pd.DataFrame([{"적용": lab, "조합": x["label"][:60], "추가 투자": f"{sym}{x['capex']:,.0f}", "순절감/년": f"{sym}{x['saving']:,.0f}",
                                    "에너지 절감 kWh": f"{x['kwh_saving']:,.0f}", "회수": _fmt_pb(x["payback"]), "20년 LCC 증감": f"{sym}{x['lcc20']:,.0f}"}
                                   for lab, x in (("A만", it["a"]), ("B만", it["b"]), ("A+B 동시", it["ab"]))]), hide_index=True, use_container_width=True)
        st.write(f"단독 효과의 단순 합 {sym}{it['sum_saving']:,.0f}/년 → 동시 적용 {sym}{it['ab']['saving']:,.0f}/년 (**상호작용 {it['interaction_pct']:+.1f}%**). "
                 "부하를 줄이는 조치와 설비 효율 조치를 함께 쓰면 절감액이 단순 합보다 작아지는 것이 일반적입니다.")
