"""GreenLCC — 친환경 건축물 인증 등급별 초기투자비·생애주기 경제성 분석 (Streamlit UI)."""
import copy
import json
import os
import sys
import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import analysis, building, db, energy, inputs_io, reports, sources, weather  # noqa: E402
from core.reports import SHORT  # noqa: E402

st.set_page_config(page_title="GreenLCC 건축물 설계·에너지·경제성 분석", page_icon="🌿", layout="wide")
import ui_design  # noqa: E402
import ui_presets  # noqa: E402
import ui_site  # noqa: E402
EXAMPLES = os.path.join(db.ROOT_DIR, "examples")
FAM_COLOR = {"LEED": "#2E7D32", "GSEED": "#1565C0", "BREEAM-NL": "#EF6C00"}

if "inp" not in st.session_state:
    st.session_state.inp = building.default_inputs()
    st.session_state.inp["project"]["mode"] = "detailed"      # 설계 검토 화면은 EnergyPlus 실해석이 기본
    st.session_state.R = None
inp = st.session_state.inp


def load_inputs(new_inp):
    """입력값 교체 시 기존 위젯 상태(이전 값)를 지워 불러온 값이 덮어써지지 않게 함."""
    ver = st.session_state.get("wver", 0) + 1
    for k in list(st.session_state.keys()):
        if k not in ("inp", "R", "xlsx", "pdf"):
            del st.session_state[k]
    st.session_state.wver = ver          # 위젯 key 버전 → 프런트엔드에 남은 이전 값과 분리
    st.session_state.inp = new_inp
    st.session_state.R = None


def short_label(o):
    return f"{SHORT.get(o['scheme'], o['scheme'])} {o['grade']}"


def fmt(v, sym=""):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "-"
    return f"{sym}{v:,.0f}"


def fmt_s(v, sym=""):
    """지표 카드용 축약 표기 (원화: 억/만, 그 외: M/k)."""
    if v is None or not np.isfinite(v):
        return "-"
    a = abs(v)
    if sym == "₩":
        if a >= 1e8:
            return f"{sym}{v / 1e8:,.1f}억"
        return f"{sym}{v / 1e4:,.0f}만"
    if a >= 1e6:
        return f"{sym}{v / 1e6:,.2f}M"
    return f"{sym}{v / 1e3:,.0f}k"


# ------------------------------------------------------------------ 사이드바
with st.sidebar:
    st.markdown("## 🌿 GreenLCC")
    st.caption("건축물 설계 · 에너지 시뮬레이션 · 경제성 최적화")
    if "nav_to" in st.session_state:                    # 다른 화면의 이동 버튼(예: 화면 6 → 7)
        st.session_state["nav"] = st.session_state.pop("nav_to")
    page = st.radio("화면", ["1. 프로젝트 생성·부지", "2. 건물 모델 설정", "3. 기준 설계안 생성", "4. 설계 옵션 변경", "5. 경제성·인증 비교",
                             "6. 자동 최적화", "7. CFD 환경 검증", "8. 보고서 출력", "🏢 노후 공동주택 판정", "🔥 에너지비용 충격·연료전환 LCC",
                             "🧱 저탄소 자재·CBAM 비교", "🖥️ AI 데이터센터 사전검토", "♨️ 서울 재건축 에너지 절감 예측",
                             "ℹ️ 도움말·근거자료"], label_visibility="collapsed", key="nav")
    st.divider()
    st.caption("현재 프로젝트")
    st.write(f"**{inp['project']['name']}**")
    try:
        st.write(f"{db.city(inp['project']['city_id'])['name']} · {building.USE_LABELS[inp['project']['use']]}")
    except KeyError:
        st.write("위치 미지정")
    st.write(f"연면적 {inp['geometry']['gfa']:,.0f} m² · {'정밀(EnergyPlus)' if inp['project']['mode'] == 'detailed' else '간편'} 모드")
    if st.session_state.get("base_res"):
        st.success(f"기준안 해석 완료 · 대안 {len(st.session_state.get('alts', {}))}개")
    if st.session_state.R:
        st.success("인증 분석 결과 있음")
    ev = db.eplus_version()
    st.caption(("✅ " + ev) if ev else "⚠️ EnergyPlus 미설치 (간편 모드만 가능)")


def num(label, sec, key, help=None, step=None, fmt_=None, minv=None, maxv=None, placeholder="비우면 기본값 적용"):
    v = inp[sec].get(key)
    kw = {}
    if step is not None:
        kw["step"] = step
    if fmt_:
        kw["format"] = fmt_
    out = st.number_input(label, value=None if v is None else float(v), help=help, placeholder=placeholder,
                          min_value=minv, max_value=maxv, key=f"{sec}.{key}.v{st.session_state.get('wver', 0)}", **kw)
    inp[sec][key] = out


# ------------------------------------------------------------------ 화면 구성(신규 7개 화면 + 기존 인증 분석 화면 연결)
# legacy: 기존 화면 블록 번호("1" 상세 입력, "2" 인증 선택, "3" 분석 실행, "4" 결과 비교, "5" 인증 보고서)
legacy = None
if page.startswith("1"):
    ui_site.page_site(inp)
elif page.startswith("2"):
    if ui_site.page_model(inp):
        legacy = "1"
elif page.startswith("3"):
    ui_design.page_baseline(inp)
    ui_design.future_block(inp)
elif page.startswith("4"):
    ui_design.page_options(inp)
elif page.startswith("5"):
    st.header("5. 경제성 및 인증 비교")
    with st.expander("설계안별 초기투자비 · 에너지 비용 · LCC · 회수기간 요약 (화면 3·4 결과)", expanded=True):
        ui_design.econ_overview(inp)
    st.subheader("친환경 인증 등급별 경제성 (LEED · G-SEED · BREEAM-NL)")
    ui_design.cert_target(inp)
    sub = st.radio("단계", ["① 인증 선택·기준 설정", "② 분석 실행", "③ 결과 비교"], horizontal=True, key="cert_sub", label_visibility="collapsed")
    legacy = {"①": "2", "②": "3", "③": "4"}[sub[0]]
elif page.startswith("6"):
    ui_design.page_optimize(inp)
elif page.startswith("7"):
    import ui_cfd
    ui_cfd.page_cfd(inp)
elif page.startswith("8"):
    ui_design.page_report(inp)
    legacy = "5"
elif page.startswith("🏢"):
    import ui_apartment
    ui_apartment.page_apartment(inp)
elif page.startswith("🔥"):
    import ui_fuelswitch
    ui_fuelswitch.page_fuelswitch(inp)
elif page.startswith("🧱"):
    import ui_materials
    ui_materials.page_materials(inp)
elif page.startswith("🖥"):
    import ui_datacenter
    ui_datacenter.page_datacenter(inp)
elif page.startswith("♨"):
    import ui_rebuild_energy
    ui_rebuild_energy.page_rebuild_energy(inp)

# ------------------------------------------------------------------ (화면 2 하단) 상세 입력
if legacy == "1":
    st.divider()
    st.subheader("상세 입력 (선택)")
    st.info("위의 필수 항목만으로 분석할 수 있습니다. 아래 항목을 비워 두면 건물 용도·지역·법규 기준에 따른 기본값이 **출처와 함께** 자동 적용되며, "
            "화면 3 '기본 사양 제안'에서 확인할 수 있습니다.")
    ci_p, _ = ui_presets.completed_inputs(inp)       # 자동 적용될 기본값 표시용
    ui_presets.level_block(inp, ci_p)
    ui_presets.reference_expander(inp)
    num("냉난방면적 비율 (0~1)", "geometry", "cond_ratio", step=0.05, minv=0.1, maxv=1.0)
    with st.expander("주요 공간별 면적 및 용도 (선택 - 입력 시 면적가중 부하밀도 적용)"):
        df = pd.DataFrame(inp.get("spaces") or [], columns=["name", "use", "area"])
        ed = st.data_editor(df, num_rows="dynamic", use_container_width=True,
                            column_config={"name": "공간명", "use": st.column_config.SelectboxColumn("용도", options=list(building.USE_LABELS)),
                                           "area": st.column_config.NumberColumn("면적(m²)", min_value=0.0)})
        inp["spaces"] = [r for r in ed.to_dict("records") if r.get("area")]
    with st.expander("운영 조건 (Operation)"):
        o1, o2, o3 = st.columns(3)
        with o1:
            num("운영 시작 시각", "operation", "op_start", step=1.0, minv=0.0, maxv=23.0)
        with o2:
            num("운영 종료 시각", "operation", "op_end", step=1.0, minv=1.0, maxv=24.0)
        with o3:
            num("연간 운영일수", "operation", "op_days", step=1.0, minv=1.0, maxv=365.0)
        o4, o5, o6 = st.columns(3)
        with o4:
            num("야간 난방 설정온도 (°C)", "operation", "heat_setback", step=0.5, help="비우면 공조방식별 기본값(복사냉난방 18°C, 기타 15°C)")
        with o5:
            num("야간 냉방 설정온도 (°C)", "operation", "cool_setback", step=0.5)
        with o6:
            ui_presets.pick(inp, "operation", "heat_sp", ci=ci_p, fmt="%.1f", step=0.5, minv=14.0, maxv=26.0)
            ui_presets.pick(inp, "operation", "cool_sp", ci=ci_p, fmt="%.1f", step=0.5, minv=20.0, maxv=30.0)
    with st.expander("건축 및 외피 성능 (Envelope) — '자동'이면 법규 최소기준", expanded=True):
        e1, e2, e3 = st.columns(3)
        with e1:
            ui_presets.pick(inp, "envelope", "wall_u", ci=ci_p, fmt="%.3f", step=0.01, minv=0.05, maxv=3.0)
            ui_presets.pick(inp, "envelope", "roof_u", ci=ci_p, fmt="%.3f", step=0.01, minv=0.05, maxv=3.0)
        with e2:
            ui_presets.pick(inp, "envelope", "floor_u", ci=ci_p, fmt="%.3f", step=0.01, minv=0.05, maxv=3.0)
            ui_presets.pick(inp, "envelope", "win_u", ci=ci_p, fmt="%.2f", step=0.05, minv=0.4, maxv=6.0)
        with e3:
            ui_presets.pick(inp, "envelope", "shgc", ci=ci_p, fmt="%.2f", step=0.01, minv=0.1, maxv=0.9)
            ui_presets.pick(inp, "envelope", "n50", ci=ci_p, fmt="%.1f", step=0.1, minv=0.3, maxv=15.0)
        inp["envelope"]["materials"] = st.text_area("주요 건축자재 및 단열 사양 (메모)", inp["envelope"].get("materials", ""))
    with st.expander("기계설비 및 에너지 시스템 (Systems) — 비우면 국가별 기준설비"):
        s1, s2, s3 = st.columns(3)
        ht = list(building.HEAT_TYPES)
        with s1:
            cur = inp["systems"].get("heat_type")
            sel = st.selectbox("난방 방식", ["(기본값)"] + ht, index=0 if not cur else ht.index(cur) + 1,
                               format_func=lambda x: building.HEAT_TYPES.get(x, x))
            if (None if sel == "(기본값)" else sel) != inp["systems"].get("heat_type"):
                inp["systems"]["heat_eff"] = None        # 열원을 바꾸면 이전 열원의 효율값을 지움(보일러 0.92가 히트펌프에 남지 않게)
            inp["systems"]["heat_type"] = None if sel == "(기본값)" else sel
            ui_presets.pick(inp, "systems", "heat_eff", ci=ci_p, fmt="%.2f", step=0.05, minv=0.5, maxv=7.0,
                            variant=inp["systems"]["heat_type"] or ((ci_p or {}).get("systems") or {}).get("heat_type"))
            inp["systems"]["cool_type"] = st.selectbox("냉방 방식", list(building.COOL_TYPES), format_func=building.COOL_TYPES.get,
                                                       index=list(building.COOL_TYPES).index(inp["systems"].get("cool_type") or "chiller"))
            ui_presets.pick(inp, "systems", "cool_cop", ci=ci_p, fmt="%.1f", step=0.1, minv=1.5, maxv=9.0)
            num("냉방 IPLV (선택)", "systems", "cool_iplv", step=0.1)
        with s2:
            num("송풍기 SFP (kW/(m³/s))", "systems", "sfp", step=0.1)
            ui_presets.pick(inp, "systems", "hr_eff", ci=ci_p, fmt="%.2f", step=0.05, minv=0.0, maxv=0.95)
            eco = inp["systems"].get("economizer")
            inp["systems"]["economizer"] = {"(기본값)": None, "있음": True, "없음": False}[
                st.selectbox("외기냉방(이코노마이저)", ["(기본값)", "있음", "없음"], index=0 if eco is None else (1 if eco else 2))]
            dt = list(building.DHW_TYPES)
            cur = inp["systems"].get("dhw_type")
            sel = st.selectbox("급탕 방식", ["(기본값)"] + dt, index=0 if not cur else dt.index(cur) + 1, format_func=lambda x: building.DHW_TYPES.get(x, x))
            inp["systems"]["dhw_type"] = None if sel == "(기본값)" else sel
            num("급탕 효율/COP", "systems", "dhw_eff", step=0.05)
            if inp["project"]["use"] in building.RESI_USES:
                ui_presets.pick(inp, "systems", "cool_use_frac", ci=ci_p, fmt="%.1f", step=0.1, minv=0.0, maxv=1.0)
        with s3:
            ui_presets.pick(inp, "systems", "lpd", ci=ci_p, fmt="%.1f", step=0.5, minv=0.5, maxv=30.0)
            num("기기발열 EPD (W/m²)", "systems", "epd", step=0.5)
            num("계획 태양광 (kWp)", "systems", "pv_kwp", step=10.0, placeholder="0")
            num("난방 설비용량 (kW, 참고)", "systems", "heat_cap_kw", step=10.0)
            num("냉방 설비용량 (kW, 참고)", "systems", "cool_cap_kw", step=10.0)
        y1, y2, y3, y4 = st.columns(4)
        with y1:
            hs = list(energy.HVAC_SYSTEMS)
            cur = inp["systems"].get("hvac_system")
            sel = st.selectbox("공조방식 (HVAC system)", ["(기본값)"] + hs, index=0 if not cur else hs.index(cur) + 1,
                               format_func=lambda x: energy.HVAC_SYSTEMS.get(x, x),
                               help="VAV 재열: 최소풍량 과냉각·재열 반영 / DOAS: 외기 18°C 중립 급기 반영")
            inp["systems"]["hvac_system"] = None if sel == "(기본값)" else sel
        with y2:
            ui_presets.pick(inp, "systems", "light_ctrl", ci=ci_p, fmt="%.2f", step=0.05, minv=0.2, maxv=1.0)
        with y3:
            num("공정·서버실 부하 (kW, 상시)", "systems", "process_kw", step=5.0, placeholder="0",
                help="사무 건물 내 전산실·실험장비 등 24시간 부하")
            num("공정부하 실내 방열 비율 (0~1)", "systems", "process_gain_frac", step=0.1, minv=0.0, maxv=1.0,
                help="전용 냉각·배기로 처리되면 0, 사무 공간으로 방열되면 1")
        with y4:
            num("기타 설비 (승강기·급수, kWh/m²·년)", "systems", "misc_kwh_m2", step=0.5)
        inp["systems"]["vent_system"] = st.text_input("공조·환기 시스템 설명 (메모)", inp["systems"].get("vent_system", ""))
        x1, x2 = st.columns(2)
        with x1:
            num("예상 연간 전력사용량 (kWh, 비교 참고)", "systems", "expected_elec_kwh", step=1000.0)
        with x2:
            num("예상 연간 연료사용량 (kWh, 비교 참고)", "systems", "expected_fuel_kwh", step=1000.0)
    if inp["project"]["use"] == "datacenter":
        with st.expander("데이터센터 특화 입력 (Data Center)", expanded=True):
            d1, d2, d3 = st.columns(3)
            with d1:
                num("IT 설계부하 IT Load (kW)", "datacenter", "it_kw", step=100.0)
                num("서버실 면적 White space (m²)", "datacenter", "whitespace_m2", step=100.0)
            with d2:
                num("IT 평균 부하율 (0~1)", "datacenter", "it_utilization", step=0.05)
                num("UPS 효율 (0~1)", "datacenter", "ups_eff", step=0.01)
            with d3:
                num("설계/목표 PUE", "datacenter", "pue_target", step=0.05)
                num("서버실 급기/냉각수 온도 (°C)", "datacenter", "supply_temp", step=1.0)
                dcc = {"air": "공랭식 CRAH + 냉동기", "liquid": "온수 직접액체냉각 (냉각탑 프리쿨링)"}
                cur = inp["datacenter"].get("dc_cooling") or "air"
                inp["datacenter"]["dc_cooling"] = st.selectbox("서버 냉각방식", list(dcc), index=list(dcc).index(cur), format_func=dcc.get)
    with st.expander("실측 에너지 사용량 (선택 - 기존 건물 보정·검증용)"):
        st.caption("기존 건물의 실측값을 입력하면 ASHRAE Guideline 14 지표(NMBE·CV(RMSE))로 모델 오차를 평가하고, 물리적 허용범위 내 입력 조합으로 보정합니다(임의 배율 보정 없음). 월별 12개월 입력 시 판정 가능.")
        mm = inp.setdefault("measured", {})
        m1, m2, m3 = st.columns(3)
        with m1:
            _fv = lambda x: None if x is None else float(x)      # 정수로 저장된 값도 실수로(자료형 혼용 오류 방지)
            mm["annual_elec_kwh"] = st.number_input("연간 전력 사용량 (kWh)", value=_fv(mm.get("annual_elec_kwh")), placeholder="선택", step=1000.0)
        with m2:
            mm["annual_fuel_kwh"] = st.number_input("연간 연료(가스)·지역난방 (kWh)", value=_fv(mm.get("annual_fuel_kwh")), placeholder="선택", step=1000.0)
        with m3:
            mm["year"] = st.number_input("측정 연도", value=_fv(mm.get("year")), placeholder="예: 2025", step=1.0)
        mdf = pd.DataFrame({"월": [f"{i}월" for i in range(1, 13)],
                            "전력(kWh)": mm.get("monthly_elec_kwh") or [None] * 12,
                            "연료(kWh)": mm.get("monthly_fuel_kwh") or [None] * 12})
        med = st.data_editor(mdf, disabled=["월"], hide_index=True, use_container_width=True)
        me = [v for v in med["전력(kWh)"].tolist() if v is not None and not pd.isna(v)]
        mf = [v for v in med["연료(kWh)"].tolist() if v is not None and not pd.isna(v)]
        mm["monthly_elec_kwh"] = [float(v) for v in med["전력(kWh)"]] if len(me) == 12 else None
        mm["monthly_fuel_kwh"] = [float(v) for v in med["연료(kWh)"]] if len(mf) == 12 else None
    with st.expander("공사비·에너지 단가·경제성 가정 (Cost, Tariff, Economics)"):
        k1, k2, k3 = st.columns(3)
        sym = db.CURRENCY_SYMBOL[db.city(inp["project"]["city_id"])["country"]]
        with k1:
            num(f"기준 공사비 총액 ({sym}, 선택)", "cost", "construction_cost", step=1e6)
            num(f"자체 계약 전력단가 ({sym}/kWh)", "prices", "custom_elec_kwh", step=0.01, placeholder="비우면 공식 요금표")
            num(f"자체 계약 수요요금 ({sym}/kW·월)", "prices", "custom_demand_kw", step=1.0, placeholder="선택")
            num(f"자체 계약 가스단가 ({sym}/kWh)", "prices", "custom_gas_kwh", step=0.01, placeholder="비우면 공식 요금표")
            inp["prices"]["include_vat"] = st.checkbox("요금에 부가세 포함", inp["prices"].get("include_vat", True))
        with k2:
            ui_presets.pick(inp, "econ", "discount_rate", ci=ci_p, fmt="%.3f", step=0.005, minv=0.0, maxv=0.3)
            num("물가상승률 (0~1)", "econ", "inflation", step=0.005, fmt_="%.3f")
            scs = {"freeze": "에너지 가격 동결", "esc2": "연 2% 상승", "esc5": "연 5% 상승", "custom": "사용자 지정"}
            inp["econ"]["escalation"] = st.selectbox("기본 에너지가격 시나리오", list(scs), format_func=scs.get,
                                                     index=list(scs).index(inp["econ"].get("escalation", "esc2")))
            inp["econ"]["custom_escalation"] = st.number_input("사용자 지정 상승률", value=float(inp["econ"].get("custom_escalation", 0.03)), step=0.005, format="%.3f")
            st.caption("※ 시나리오는 미래 가격의 확정적 예측이 아니라 가정에 따른 분석입니다.")
        with k3:
            inp["econ"]["indirect"] = st.checkbox("간접편익(임대료 프리미엄) 선택 시나리오 표시", inp["econ"].get("indirect", False))
            num(f"연간 임대료 ({sym}/m²·년)", "econ", "rent_m2_year", step=1000.0, placeholder="간접편익 계산 시 입력")
            inp["econ"]["rent_premium_pct"] = st.number_input("임대료 프리미엄 (%)", value=float(inp["econ"].get("rent_premium_pct", 3.0)), step=0.5)
            q = {"good": "우수 (역세권·고밀 복합)", "avg": "보통", "poor": "불리 (교외·대중교통 열악)"}
            inp["site"]["quality"] = st.selectbox("입지 조건 (Location 점수 인정 수준)", list(q), format_func=q.get,
                                                  index=list(q).index(inp["site"].get("quality", "avg")))
    with st.expander("단가 직접 수정 (Unit cost overrides)"):
        country = db.city(inp["project"]["city_id"])["country"]
        M = db.load("measures.json")
        rows = []
        for ax, axd in building.axes_for(inp["project"]["use"]).items():
            if ax == "P":
                rows.append({"key": "P.1.kwp", "항목": "태양광 설치비", "단위": "kWp", "기본단가": axd["cost"][country]["kwp"]})
                continue
            for lv, m in enumerate(axd["levels"]):
                for unit, price in m.get("cost", {}).get(country, {}).items():
                    rows.append({"key": f"{ax}.{lv}.{unit}", "항목": m["name"], "단위": unit, "기본단가": price})
        for iid, it in db.load("costs.json")["items"].items():
            rows.append({"key": f"item.{iid}", "항목": it["name"], "단위": it["basis"], "기본단가": it["price"][country]})
        ovr = inp["cost"].get("unit_overrides") or {}
        df = pd.DataFrame(rows)
        df["적용단가"] = [ovr.get(k, None) for k in df["key"]]
        st.caption(f"통화: {db.CURRENCY[country]} · 기준연도 2025-2026 · 상태: 추정(견적으로 교체 권장). '적용단가'를 입력한 항목만 덮어씁니다.")
        ed = st.data_editor(df, disabled=["key", "항목", "단위", "기본단가"], use_container_width=True, height=300, hide_index=True)
        if "P.1.kwp" in set(ed["key"]):
            pass
        newo = {r["key"]: float(r["적용단가"]) for r in ed.to_dict("records") if r["적용단가"] not in (None, "") and not pd.isna(r["적용단가"])}
        if "P.1.kwp" in newo:
            for lv in (2, 3):
                newo[f"P.{lv}.kwp"] = newo["P.1.kwp"]
        inp["cost"]["unit_overrides"] = newo
    st.subheader("입력값 저장·불러오기")
    b1, b2, b3, b4 = st.columns(4)
    with b1:
        st.download_button("💾 입력값 저장 (JSON)", inputs_io.to_json(inp), file_name=f"{inp['project']['name']}_입력.json", mime="application/json")
    with b2:
        f = st.file_uploader("📂 입력값 불러오기 (JSON)", type=["json"], key="up_json")
        if f is not None and st.button("JSON 적용"):
            load_inputs(inputs_io.from_json(f.getvalue().decode("utf-8")))
            st.rerun()
    with b3:
        st.download_button("📄 Excel 입력 템플릿 받기", inputs_io.template_xlsx(inp), file_name="GreenLCC_입력템플릿.xlsx")
    with b4:
        f2 = st.file_uploader("📥 Excel 템플릿 불러오기", type=["xlsx"], key="up_xlsx")
        if f2 is not None and st.button("Excel 적용"):
            load_inputs(inputs_io.from_xlsx(f2.getvalue()))
            st.rerun()
    if os.path.isdir(EXAMPLES):
        ex = sorted(x for x in os.listdir(EXAMPLES) if x.endswith(".json"))
        e1, e2 = st.columns([3, 1])
        with e1:
            pick = st.selectbox("예제 프로젝트 불러오기", ex) if ex else None
        with e2:
            st.write("")
            if pick and st.button("예제 적용"):
                load_inputs(inputs_io.from_json(open(os.path.join(EXAMPLES, pick), encoding="utf-8").read()))
                st.rerun()
    with st.expander("현재 입력값으로 적용될 기본값 미리보기 (출처 포함)"):
        try:
            filled = building.complete_inputs(copy.deepcopy(inp))
            st.dataframe(pd.DataFrame(filled["_assumptions"]).astype(str), use_container_width=True, hide_index=True)
            wxs = weather.load(weather.resolve_epw(inp["project"])[0]).summary()
            st.caption(f"기상: {wxs['station']} | 연평균 {wxs['annual_mean_t']}°C | HDD18 {wxs['hdd18']:.0f} | CDD18 {wxs['cdd18']:.0f} | 일사 {wxs['ghi_kwh_m2']:.0f} kWh/m²")
        except Exception as e:
            st.error(f"입력 확인 필요: {e}")

# ------------------------------------------------------------------ 화면 2
elif legacy == "2":
    st.markdown("#### ① 인증 선택·기준 설정")
    S = db.schemes()
    country = db.city(inp["project"]["city_id"])["country"]
    use = inp["project"]["use"]
    rows = []
    for sid, s in S.items():
        ok = country in s["countries"]
        rows.append({"선택": sid in (inp["cert"].get("schemes") or []), "id": sid, "인증제도": s["label"], "평가체계 버전": s["version"],
                     "적용 국가": ", ".join(s["countries"]),
                     "이 건물 적용성": ("✅ " + s["uses"].get(use, "")) if ok else f"❌ 적용 불가 ({country} 소재)",
                     "근거 상태": s["status"]})
    df = st.data_editor(pd.DataFrame(rows), disabled=[c for c in rows[0] if c != "선택"], hide_index=True, use_container_width=True)
    inp["cert"]["schemes"] = [r["id"] for r in df.to_dict("records") if r["선택"]]
    st.caption("적용 불가 제도도 선택하면 결과표에 '적용 불가' 사유와 함께 표시됩니다. 모든 유효 등급이 자동 비교됩니다.")
    st.subheader("등급 기준 (Grades)")
    cols = st.columns(max(len(inp["cert"]["schemes"]), 1))
    for c, sid in zip(cols, inp["cert"]["schemes"]):
        s = S[sid]
        with c:
            st.markdown(f"**{SHORT.get(sid, sid)}**")
            if "grades_by_type" in s:
                key = ("existing" if inp["project"]["project_type"] == "existing" else "new") + ("_res" if use in ("residential", "house") else "_nonres")
                grs = s["grades_by_type"][key]
            else:
                grs = s["grades"]
            unit = "%" if s["scoring"] == "weighted" else "점"
            for g in grs:
                st.write(f"- {g['name']}: {g['min']}{unit} 이상" + (" (+필수 조건)" if g.get("mins") else ""))
            st.caption(f"필수조건 {len(s.get('prereqs', []))}개 · 평가항목 {len(s['credits'])}개")
    st.subheader("법적 의무사항 (자발적 인증과 별도 분석)")
    R_ = db.load("regulations.json")
    if country == "KR":
        st.write("- " + R_["KR"]["ZEB"]["label"] + ": " + R_["KR"]["ZEB"]["requirements"])
        st.write("- " + R_["KR"]["ENERGY_SAVING_PLAN"]["label"])
    elif country == "NL":
        for k in ("BENG", "MPG", "LABEL_C"):
            st.write("- " + R_["NL"][k]["label"])
    else:
        st.write("- " + R_["US"]["CODE"]["label"])
        st.write("- " + R_["US"]["INCENTIVES"]["179D"])
    st.caption("법규 요건을 만족하는 최소비용 설계안을 '법규 충족 기준안'으로 자동 설정하고, 인증 추가비용은 이 기준안 대비로 산출합니다.")
    st.subheader("최적화·추천 기준")
    c1, c2 = st.columns(2)
    with c1:
        inp["cert"]["objective"] = st.radio("등급별 설계조합 선정 기준", ["lcc", "capex"], horizontal=True,
                                            index=0 if inp["cert"].get("objective", "lcc") == "lcc" else 1,
                                            format_func=lambda x: "생애주기비용 최소 (LCC)" if x == "lcc" else "추가 초기투자비 최소 (CAPEX)")
        inp["cert"]["lcc_years"] = st.select_slider("LCC 기준 분석기간 (년)", [10, 20, 30], value=int(inp["cert"].get("lcc_years", 20)))
        inp["cert"]["member"] = st.checkbox("USGBC 회원 / DGBC 파트너 요율 적용 (인증 수수료)", bool(inp["cert"].get("member", False)),
                                            help="LEED 등록 $1,350(회원)/$1,700(비회원), BREEAM-NL 파트너 요율 등 공식 수수료표 기준")
    with c2:
        st.caption("추천 가중치 (합계 자동 정규화)")
        w = dict(inp["cert"].get("weights") or analysis.DEFAULT_W)
        labels = {k: l for k, l, _ in analysis.CRIT}
        cc = st.columns(4)
        for j, k in enumerate(labels):
            with cc[j % 4]:
                w[k] = st.number_input(labels[k], value=float(w.get(k, 0.1)), min_value=0.0, max_value=1.0, step=0.05, key=f"w_{k}")
        tot = sum(w.values()) or 1
        inp["cert"]["weights"] = {k: v / tot for k, v in w.items()}

# ------------------------------------------------------------------ 화면 3
elif legacy == "3":
    st.markdown("#### ② 분석 실행")
    st.write("실행 단계: ① 입력 보완·기준설계 생성 → ② (정밀) EnergyPlus 기준설계 해석·보정 → ③ 설계개선 조합 전수 평가(상호작용 반영) → "
             "④ 법규 충족 기준안 → ⑤ 인증 평가항목·필수조건 검토 및 등급별 최소비용 조합 → ⑥ (정밀) 후보안 EnergyPlus 재해석·점수 재검증 → "
             "⑦ 요금·초기투자비·LCC·민감도 → ⑧ 추천")
    if inp["project"]["mode"] == "detailed" and not db.eplus_exe():
        st.error("EnergyPlus가 설치되어 있지 않아 간편 모드로 실행됩니다.")
    if st.button("▶ 분석 실행", type="primary", use_container_width=True):
        bar = st.progress(0.0, text="준비 중…")
        box = st.empty()
        msgs = []

        def cb(msg, frac):
            msgs.append(msg)
            if frac is not None:
                bar.progress(min(max(frac, 0.0), 1.0), text=msg)
            box.code("\n".join(msgs[-8:]))
        try:
            R = analysis.run_analysis(copy.deepcopy(st.session_state.get("cert_inp") or inp), progress=cb)
            st.session_state.R = R
            bar.progress(1.0, text="완료")
            st.success(f"분석 완료 — {R['elapsed_s']}초, 설계 조합 {R['grid_n']:,}개 평가. 위 단계에서 '③ 결과 비교'를 선택하세요.")
        except Exception as e:
            import traceback
            st.error(f"분석 오류: {e}")
            st.code(traceback.format_exc())
    R = st.session_state.R
    if R:
        st.subheader("실행 상태 및 해석 로그")
        c1, c2, c3 = st.columns(3)
        c1.metric("분석 모드", R["reliability"]["mode"])
        c2.metric("결과 신뢰도", R["reliability"]["level"])
        c3.metric("기본값 적용 항목", f"{R['reliability']['n_defaults']}개")
        if R["reliability"]["missing_key_inputs"]:
            st.warning("추가 입력 권장(신뢰도 향상): " + ", ".join(R["reliability"]["missing_key_inputs"]))
        if R["calib"]:
            st.info(f"EnergyPlus 보정계수 — 난방 {R['calib']['heat']:.2f}, 냉방 {R['calib']['cool']:.2f} (EnergyPlus ÷ 간편모델)")
        if R["eplus_logs"]:
            st.dataframe(pd.DataFrame([{"설계안": l.get("design"), "성공": "✅" if l.get("ok") else "❌", "경고": l.get("warnings"),
                                        "Severe/Fatal": l.get("severe"), "소요(초)": l.get("elapsed_s"),
                                        "오류": " | ".join(l.get("errors", [])[-2:]) if not l.get("ok") else "", "실행폴더": l.get("run_dir")}
                                       for l in R["eplus_logs"]]), use_container_width=True, hide_index=True)
        with st.expander("전체 실행 로그"):
            st.dataframe(pd.DataFrame(R["log"]), use_container_width=True, hide_index=True)

# ------------------------------------------------------------------ 화면 4
elif legacy == "4":
    st.markdown("#### ③ 결과 비교")
    R = st.session_state.R
    if not R:
        st.warning("먼저 '② 분석 실행'을 진행하세요.")
        st.stop()
    sym, n = R["symbol"], R["lcc_years"]
    st.caption("⚠️ " + R["disclaimer"])
    opts = [o for o in R["options"] if o.get("feasible")]
    lb, ub = R["legal_baseline"], R["user_baseline"]
    gfa = R["inputs"]["geometry"]["gfa"]
    rec = R["recommendation"]
    if rec:
        best = next(o for o in opts if f"{o['scheme']}|{o['grade']}" == rec["best"])
        i = best["ind"][n]
        st.success(f"### 🏆 경제성 추천: {rec['best_label']}")
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("추가 초기투자비", fmt_s(best["capex_inc"], sym), f"공사비의 {best['capex_inc'] / R['inputs']['cost']['construction_cost'] * 100:.1f}%", delta_color="off",
                  help=fmt(best["capex_inc"], sym))
        m2.metric("연간 에너지 절감액", fmt_s(best["energy_saving"], sym), f"{best['saving_pct']:.1f}% 절감", delta_color="off", help=fmt(best["energy_saving"], sym))
        m3.metric("단순 회수기간", f"{i['simple_payback']:.1f}년" if np.isfinite(i["simple_payback"]) else "회수불가",
                  f"할인 {i['disc_payback']:.1f}년" if np.isfinite(i["disc_payback"]) else "할인회수 불가", delta_color="off")
        m4.metric(f"NPV ({n}년)", fmt_s(i["npv"], sym), "투자 > 절감" if i["npv"] < 0 else "절감 > 투자", delta_color="normal" if i["npv"] >= 0 else "inverse",
                  help=fmt(i["npv"], sym))
        m5.metric(f"LCC 절감 ({n}년)", fmt_s(i["lcc_saving"], sym), f"IRR {i['irr'] * 100:.1f}%" if i["irr"] is not None else "IRR 계산불가", delta_color="off",
                  help=fmt(i["lcc_saving"], sym))
        st.markdown(f"**추천 이유(정량):** 종합점수 {best['rec_score']:.3f} (가중치: " +
                    ", ".join(f"{l} {rec['weights'][k]:.0%}" for k, l, _ in analysis.CRIT) + "). "
                    f"인증 취득 가능성 지표 {best['feasibility']:.2f}, 점수 {best['score_final']:.1f}/{best['min']} (여유 {best['margin']:+.1f}).")
        st.caption("기준별 1위: " + " · ".join(f"**{k}** {v}" for k, v in rec["by_criterion"].items()))
    unc = R.get("uncertainty")
    if unc:
        me_ = unc.get("model_error") or {}
        st.info(f"**불확실성(기준설계 EUI)**: P10 {unc['eui_p10']:.0f} · P50 {unc['eui_p50']:.0f} · P90 {unc['eui_p90']:.0f} kWh/m²·년 "
                f"(입력 기본값 의존도 반영, 에너지비용 {unc['cost_rel_p10']*100-100:+.0f}% ~ {unc['cost_rel_p90']*100-100:+.0f}%). "
                + (f"실제 건물 검증 결과 이 모드의 EUI 평균 절대오차율(MAPE) {me_.get('MAPE_%', 0):.0f}%, 평균 편향 {me_.get('MBE_%', 0):+.0f}% "
                   f"(n={me_.get('n')})." if me_ else ""))
    tabs = st.tabs(["📊 비교표", "📈 그래프", "⚡ 에너지", "🔎 등급별 상세", "🏛 법규·기준안", "🎯 불확실성·실측보정", "📋 가정·근거"])
    with tabs[0]:
        rows = []
        for o in R["options"]:
            if not o.get("feasible"):
                rows.append({"인증제도": SHORT.get(o["scheme"], o["scheme"]), "목표 등급": o["grade"], "취득 가능 여부": "❌ " + "; ".join(o.get("reasons", []))})
                continue
            ii = o["ind"][n]
            rows.append({"인증제도": SHORT.get(o["scheme"], o["scheme"]), "목표 등급": o["grade"],
                         "취득 가능 여부": ("✅ 가능" if o["achieved_final"] else "⚠️ 재검토") + f" (점수 {o['score_final']:.1f}/{o['min']})",
                         f"추가 초기투자비({sym})": o["capex_inc"], f"연간 에너지 절감액({sym})": o["energy_saving"],
                         f"연간 운영비({sym})": o["energy_cost"] + o["water_cost"] + o["maint_inc"] + o["green_power"],
                         "투자 회수기간(년)": ii["simple_payback"] if np.isfinite(ii["simple_payback"]) else None,
                         "할인 회수기간(년)": ii["disc_payback"] if np.isfinite(ii["disc_payback"]) else None,
                         f"NPV {n}년": ii["npv"], "IRR(%)": ii["irr"] * 100 if ii["irr"] is not None else None,
                         "LCC 10년": o["ind"][10]["lcc"], "LCC 20년": o["ind"][20]["lcc"], "LCC 30년": o["ind"][30]["lcc"],
                         "에너지 절감률(%)": o["saving_pct"], "CO2(t/년)": o["co2_t"], "취득 가능성": o["feasibility"],
                         "추천점수": o.get("rec_score")})
        df = pd.DataFrame(rows)
        st.dataframe(df.style.format({c: "{:,.0f}" for c in df.columns if any(x in c for x in (sym, "NPV", "LCC", "CO2"))} |
                                     {c: "{:.1f}" for c in df.columns if any(x in c for x in ("년)", "IRR", "%"))} |
                                     {"취득 가능성": "{:.2f}", "추천점수": "{:.3f}"}, na_rep="-"),
                     use_container_width=True, hide_index=True, height=min(600, 40 + 35 * len(df)))
        st.caption("추가 초기투자비 = 법규 충족 기준안 대비 증액(설계개선 + 비에너지 인증항목 + 필수조건 + 인증 수수료·컨설팅). "
                   "에너지 절감 효과와 인증 추가비용을 분리 표시하며, 임대료·자산가치 등 간접편익은 포함하지 않습니다.")
        if any(o.get("indirect") for o in opts):
            st.markdown("**선택 시나리오: 간접편익(임대료 프리미엄) 포함 시** — 확정 수익 아님")
            st.dataframe(pd.DataFrame([{"인증·등급": short_label(o), f"임대료 프리미엄 현재가치({sym})": o["indirect"]["rent_premium_pv"],
                                        f"NPV(간접편익 포함)": o["indirect"]["npv_with_indirect"]} for o in opts if o.get("indirect")]),
                         use_container_width=True, hide_index=True)
    with tabs[1]:
        labels = [short_label(o) for o in opts]
        colors = [FAM_COLOR[o["family"]] for o in opts]
        c1, c2 = st.columns(2)
        with c1:
            fig = go.Figure(go.Bar(x=labels, y=[o["capex_inc"] for o in opts], marker_color=colors,
                                   text=[f"{o['capex_inc'] / R['inputs']['cost']['construction_cost'] * 100:.1f}%" for o in opts]))
            fig.update_layout(title="인증 등급별 추가 초기투자비 (막대 위: 공사비 대비 %)", yaxis_title=sym, height=380, margin=dict(t=40))
            st.plotly_chart(fig, use_container_width=True)
        with c2:
            fig = go.Figure()
            fig.add_bar(x=["기준안"] + labels, y=[lb["site_kwh"] / 1e3] + [o["site_kwh"] / 1e3 for o in opts], name="사용량", marker_color=["#9E9E9E"] + colors)
            fig.add_bar(x=["기준안"] + labels, y=[-lb["pv_kwh"] / 1e3] + [-o["pv_kwh"] / 1e3 for o in opts], name="태양광 발전(-)", marker_color="#FBC02D")
            fig.update_layout(title="인증 등급별 연간 에너지 사용량", yaxis_title="MWh/년", barmode="relative", height=380, margin=dict(t=40))
            st.plotly_chart(fig, use_container_width=True)
        c1, c2 = st.columns(2)
        with c1:
            fig = go.Figure()
            x = ["기준안"] + labels
            fig.add_bar(x=x, y=[lb["energy_cost"]] + [o["energy_cost"] for o in opts], name="에너지 비용")
            fig.add_bar(x=x, y=[lb["water_cost"]] + [o["water_cost"] for o in opts], name="상하수도")
            fig.add_bar(x=x, y=[0] + [o["maint_inc"] + o["green_power"] for o in opts], name="추가 유지관리·재생에너지 조달")
            fig.update_layout(title="인증 등급별 연간 운영비 (1년차)", barmode="stack", yaxis_title=sym, height=380, margin=dict(t=40))
            st.plotly_chart(fig, use_container_width=True)
        with c2:
            fig = go.Figure()
            for o in opts:
                cf = o["ind"][n]["cashflow"]
                fig.add_scatter(x=list(range(n + 1)), y=cf["cum_disc"], name=short_label(o), line=dict(color=FAM_COLOR[o["family"]]))
            fig.add_hline(y=0, line_color="black")
            fig.update_layout(title=f"누적 할인 순절감액과 투자 회수 시점 ({n}년)", xaxis_title="연도", yaxis_title=sym, height=380, margin=dict(t=40))
            st.plotly_chart(fig, use_container_width=True)
        c1, c2 = st.columns(2)
        with c1:
            fig = go.Figure()
            for yy in (10, 20, 30):
                fig.add_bar(x=labels, y=[o["ind"][yy]["lcc"] - o["ind"][yy]["lcc_base"] for o in opts], name=f"{yy}년")
            fig.update_layout(title="10·20·30년 LCC 증감 (기준안 대비, 음수=유리)", yaxis_title=sym, height=380, margin=dict(t=40))
            st.plotly_chart(fig, use_container_width=True)
        with c2:
            fig = go.Figure()
            for sc, lab in (("freeze", "동결"), ("esc2", "+2%/년"), ("esc5", "+5%/년"), ("custom", f"사용자 {R['inputs']['econ'].get('custom_escalation', 0.03) * 100:.1f}%")):
                fig.add_bar(x=labels, y=[o["scenarios"][sc]["npv"] for o in opts], name=lab)
            fig.add_hline(y=0, line_color="black")
            fig.update_layout(title=f"에너지 가격 변화에 따른 NPV 민감도 ({n}년, 가정)", yaxis_title=sym, height=380, margin=dict(t=40))
            st.plotly_chart(fig, use_container_width=True)
        c1, c2 = st.columns(2)
        with c1:
            fig = go.Figure()
            for o in opts:
                fig.add_scatter(x=[o["capex_inc"]], y=[o["ind"][n]["npv"] + o["capex_inc"]], mode="markers", name=short_label(o),
                                hovertext=[short_label(o)], marker=dict(size=12, color=FAM_COLOR[o["family"]],
                                symbol={"LEED_v5": "circle", "LEED_v41": "diamond", "GSEED_2016": "square", "BREEAM_NL_611": "triangle-up"}.get(o["scheme"], "circle")))
            mx = max(o["capex_inc"] for o in opts)
            fig.add_scatter(x=[0, mx], y=[0, mx], mode="lines", line=dict(dash="dash", color="gray"), name="손익분기선")
            fig.update_layout(title=f"초기투자비 vs {n}년 절감 현재가치 (선 위 = 투자 회수)", xaxis_title=f"추가 초기투자비 ({sym})",
                              yaxis_title=f"절감 현재가치 ({sym})", height=420, margin=dict(t=40))
            st.plotly_chart(fig, use_container_width=True)
        with c2:
            if rec:
                # 토네이도: 추천안 NPV 민감도
                o = best
                base_npv = o["ind"][n]["npv"]
                ec = R["econ"]
                from core import economics
                items = []
                for lab, mod in (("할인율 ±2%p", "r"), ("에너지가격 ±20%", "e"), ("추가투자비 ±20%", "c"), ("에너지상승률 0%↔5%", "g")):
                    vals = []
                    for s in (-1, 1):
                        e2 = dict(ec)
                        oi = copy.deepcopy(o["opt_in"])
                        basee = {"energy_cost": lb["energy_cost"], "water_cost": lb["water_cost"]}
                        if mod == "r":
                            e2["discount_rate"] = max(ec["discount_rate"] + 0.02 * s, 0.0)
                        elif mod == "e":
                            oi["energy_cost"] *= 1 + 0.2 * s
                            basee["energy_cost"] *= 1 + 0.2 * s
                        elif mod == "c":
                            oi["capex_inc"] *= 1 + 0.2 * s
                        else:
                            e2["escalation_rate"] = 0.0 if s < 0 else 0.05
                        vals.append(economics.indicators(oi, basee, e2, n, R["inputs"]["cost"]["construction_cost"])["npv"])
                    items.append((lab, min(vals) - base_npv, max(vals) - base_npv))
                fig = go.Figure()
                fig.add_bar(y=[x[0] for x in items], x=[x[1] for x in items], orientation="h", name="하향", marker_color="#E57373")
                fig.add_bar(y=[x[0] for x in items], x=[x[2] for x in items], orientation="h", name="상향", marker_color="#81C784")
                fig.update_layout(title=f"추천안 NPV 민감도 (기준 {fmt(base_npv, sym)})", barmode="overlay", xaxis_title=f"NPV 변화 ({sym})",
                                  height=420, margin=dict(t=40))
                st.plotly_chart(fig, use_container_width=True)
    with tabs[2]:
        pick = st.selectbox("설계안 선택", ["법규 충족 기준안", "사용자 입력 기준설계"] + [short_label(o) for o in opts])
        f = lb if pick == "법규 충족 기준안" else (ub if pick.startswith("사용자") else next(o["final"] for o in opts if short_label(o) == pick))
        S_ = f["summary"]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("EUI (kWh/m²·년)", f"{S_['site_kwh'] / gfa:.1f}")
        c2.metric("연간 전력 (MWh)", f"{S_['elec_kwh'] / 1e3:,.0f}")
        c3.metric("연간 연료+지역난방 (MWh)", f"{(S_['fuel_kwh'] + S_['dh_kwh']) / 1e3:,.0f}")
        c4.metric("온실가스 (tCO2/년)", f"{f['co2_t']:,.0f}")
        if "pue" in S_:
            st.info(f"데이터센터 계산 PUE = {S_['pue']:.3f} (입력 목표 PUE {R['inputs']['datacenter'].get('pue_target')})")
        mon = S_["monthly"]
        fig = go.Figure()
        for k in energy.ALL_EU:
            if mon[k].sum() > 0:
                fig.add_bar(x=[f"{m}월" for m in range(1, 13)], y=mon[k] / 1e3, name=energy.EU_LABEL[k])
        fig.add_scatter(x=[f"{m}월" for m in range(1, 13)], y=-mon["pv"] / 1e3, name="태양광(-)", mode="lines+markers")
        fig.update_layout(barmode="relative", title=f"월별 용도별 에너지 소비량 ({f['source']})", yaxis_title="MWh", height=420)
        st.plotly_chart(fig, use_container_width=True)
        an = S_["annual"]
        st.dataframe(pd.DataFrame([{"용도": energy.EU_LABEL[k], "연간 kWh": an[k], "kWh/m²": an[k] / gfa} for k in energy.ALL_EU if an[k] > 0] +
                                  [{"용도": "태양광 발전", "연간 kWh": an["pv"], "kWh/m²": an["pv"] / gfa}]).style.format({"연간 kWh": "{:,.0f}", "kWh/m²": "{:.1f}"}),
                     hide_index=True, use_container_width=True)
        b = f["bill"]
        st.markdown(f"**적용 요금제:** {b['tariff']} · 최대수요전력 {b['peak_kw']:,.0f} kW · PV 자가소비 {b['pv_self_kwh'] / 1e3:,.0f} MWh / 잉여 {b['pv_export_kwh'] / 1e3:,.0f} MWh")
        st.dataframe(pd.DataFrame([{"요금 항목": k, f"연간({sym})": v} for k, v in b["items"].items()]).style.format({f"연간({sym})": "{:,.0f}"}),
                     hide_index=True, use_container_width=True)
        st.caption(f"온실가스 = 순수입전력×전력계수 + 연료×연료계수. KR 1차에너지 {f['kr_primary']:.0f} kWh/m²·년 (효율등급 {f['kr_grade']}), "
                   f"NL BENG1/2/3 = {f['beng1']:.0f}/{f['beng2']:.0f}/{f['beng3']:.0f} — 공식 계산 아님(근사).")
        exp_e = R["inputs"]["systems"].get("expected_elec_kwh")
        if exp_e:
            st.info(f"사용자 예상 전력사용량 {exp_e:,.0f} kWh 대비 기준설계 계산값 {ub['elec_kwh']:,.0f} kWh ({(ub['elec_kwh'] / exp_e - 1) * 100:+.0f}%)")
    with tabs[3]:
        pick = st.selectbox("인증·등급 선택", [short_label(o) for o in opts], index=[short_label(o) for o in opts].index(short_label(best)) if rec else 0)
        o = next(x for x in opts if short_label(x) == pick)
        st.markdown(f"**설계 조합:** {o['design_label']}")
        st.markdown(f"**점수:** 스크리닝 {o['score_screen']:.1f} → 최종 검증 {o['score_final']:.1f} / 기준 {o['min']} "
                    f"(에너지·물 연계 {o['energy_score']:.1f} + 입지 {o['site_score']:.1f} + 이행항목 {o['measure_score']:.1f})"
                    + ("" if o["achieved_final"] else " — ⚠️ 정밀해석 후 목표 미달/최소요건 미충족: 추가 조치 필요"))
        if o.get("note"):
            st.caption(o["note"])
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**초기투자비 구성**")
            st.dataframe(pd.DataFrame([{"구분": k, f"금액({sym})": v} for k, v in o["capex_breakdown"].items()] + [{"구분": "합계", f"금액({sym})": o["capex_inc"]}])
                         .style.format({f"금액({sym})": "{:,.0f}"}), hide_index=True, use_container_width=True)
            st.markdown("**우선 적용 기술 (비용 대비 효과 순)** — 각 단계는 앞 단계 적용 상태에서 재계산(중복 절감 없음)")
            st.dataframe(pd.DataFrame([{"순서": s["step"], "적용 기술": s["measure"], f"추가비용({sym})": s["capex_add"],
                                        f"연간 절감({sym})": s["annual_saving"], f"{n}년 순절감 PV({sym})": s["pv_saving"],
                                        "효과/비용": s["ratio"] if abs(s["ratio"]) < 1e8 else None, "CO2 저감(t/년)": s["co2_reduction_t"]}
                                       for s in o["sequence"]]).style.format(precision=2, thousands=","), hide_index=True, use_container_width=True)
        with c2:
            st.markdown("**인증 평가항목 점수 (에너지 성능 연계 = 시뮬레이션 결과 기반)**")
            st.dataframe(pd.DataFrame([{"항목": k, "점수": v} for k, v in o["energy_credit_pts"].items()]), hide_index=True, use_container_width=True, height=220)
            st.markdown("**비에너지 이행 항목 (최소비용 조합)**")
            st.dataframe(pd.DataFrame([{"항목": f"{m['id']} {m['name']}", "점수": m["pts"], f"비용({sym})": m["capex"], "상태": m.get("status", "")}
                                       for m in o["measures"]]).style.format({f"비용({sym})": "{:,.0f}"}), hide_index=True, use_container_width=True, height=260)
            st.markdown("**입지 항목 (사용자 입지 수준 적용 - 검토 필요)**")
            st.write(", ".join(f"{k}: {v}" for k, v in o["site_credit_pts"].items()) or "-")
        st.markdown("**설계개선 상세 비용 산출 내역 (물량 × 단가)**")
        st.dataframe(pd.DataFrame([{"항목": r[0], "물량": r[1], "단위": r[2], f"단가({sym})": r[3], f"금액({sym})": r[4]} for r in o["measure_rows"]])
                     .style.format({"물량": "{:,.1f}", f"단가({sym})": "{:,.0f}", f"금액({sym})": "{:,.0f}"}), hide_index=True, use_container_width=True)
        st.markdown("**필수조건 이행 · 인증 절차 비용**")
        st.dataframe(pd.DataFrame([{"항목": a, f"금액({sym})": b} for a, b in o["prereq_rows"] + o["fee_rows"]]).style.format({f"금액({sym})": "{:,.0f}"}),
                     hide_index=True, use_container_width=True)
        cf = o["ind"][n]["cashflow"]
        st.markdown("**연도별 현금흐름**")
        st.dataframe(pd.DataFrame({"연도": range(n + 1), "투자": cf["capex"], "에너지절감": cf["energy_saving"], "물절감": cf["water_saving"],
                                   "유지관리": cf["maint"], "교체": cf["replacement"], "재생에너지조달": cf["green_power"], "재인증": cf["recert"],
                                   "잔존가치": cf["residual"], "순현금흐름": cf["net"], "누적할인": cf["cum_disc"]}).style.format("{:,.0f}"),
                     hide_index=True, use_container_width=True, height=300)
    with tabs[4]:
        st.markdown(f"**법규 충족 기준안:** {R['legal_label']} (사용자 기준설계 대비 법규 대응 비용 {fmt(R['legal_capex'], sym)})")
        for x in R["legal_rules"]:
            st.write("- " + x)
        st.dataframe(pd.DataFrame(R["regulations"]), hide_index=True, use_container_width=True)
        st.caption("법적 의무(BENG·MPG·ZEB 등)와 자발적 인증(LEED·G-SEED·BREEAM-NL)은 구분하여 분석합니다. 인증 추가비용에는 법규 대응 비용을 포함하지 않습니다.")
    with tabs[5]:
        if unc:
            st.markdown("**입력 불확실성 (몬테카를로 %d회, 기본값 항목은 넓은 범위·입력 항목은 좁은 범위)**" % unc["n"])
            st.caption(unc["note"])
            st.dataframe(pd.DataFrame(unc["contrib"]).style.format({"순위상관": "{:+.2f}"}), hide_index=True, use_container_width=True)
            miss = [c["입력"] for c in unc["contrib"][:5] if c["기본값 적용"] and abs(c["순위상관"]) > 0.15]
            if miss:
                st.warning("결과에 영향이 큰데 기본값이 쓰인 항목 → 실제 값 입력 권장: " + ", ".join(miss))
        cal = R.get("calibration")
        if cal:
            st.markdown("**실측 대비 모델 오차 및 보정 (ASHRAE Guideline 14)**")
            c1, c2 = st.columns(2)
            c1.metric("보정 전 NMBE / CV(RMSE)", f"{cal['before']['NMBE_%']:+.1f}% / {cal['before']['CVRMSE_%']:.1f}%")
            c2.metric("보정 후 NMBE / CV(RMSE)", f"{cal['after']['NMBE_%']:+.1f}% / {cal['after']['CVRMSE_%']:.1f}%",
                      "기준 충족" if cal["after"]["pass"] else ("판정 불가(월별 자료 필요)" if cal["after"]["pass"] is None else "기준 미충족"), delta_color="off")
            st.caption(cal["after"]["criterion"] + " · " + cal["note"])
            st.dataframe(pd.DataFrame([{"입력": k, "보정 표본값(배율 또는 가감)": v} for k, v in cal["params"].items()]), hide_index=True)
        else:
            st.caption("실측 사용량을 화면 1 '실측 에너지 사용량'에 입력하면 모델 오차 평가와 보정을 수행합니다.")
        if R.get("appg"):
            ap = R["appg"]
            st.caption(f"LEED v5 EAc3 기준건물(ASHRAE 90.1 Appendix G 근사): 기후대 {ap['cz']}, 기준건물 EUI {ap['site_kwh'] / gfa:.0f} kWh/m²·년")
    with tabs[6]:
        st.markdown("**입력 기본값·가정사항 (출처·상태)**")
        st.dataframe(pd.DataFrame(R["assumptions"]).astype(str), hide_index=True, use_container_width=True)
        st.markdown("**근거자료**")
        st.dataframe(pd.DataFrame(sources.collect(R)), hide_index=True, use_container_width=True)
        st.markdown("**분석상 한계**")
        for x in sources.LIMITATIONS:
            st.write("- " + x)
        w = R["weather"]
        st.caption(f"기상데이터: {w['station']} ({w['file']}) — 연평균 {w['annual_mean_t']}°C, 설계외기 {w['design_heat_t']}/{w['design_cool_t']}°C")

# ------------------------------------------------------------------ 화면 5
elif legacy == "5":
    R = st.session_state.R
    if not R:
        st.warning("먼저 분석을 실행하세요.")
        st.stop()
    name = R["inputs"]["project"]["name"]
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("**Excel 보고서** — 입력·가정·비교표·투자비 내역(수량×단가 수식)·현금흐름(NPV/IRR 수식)·에너지·점수·법규·근거")
        if st.button("Excel 생성"):
            st.session_state.xlsx = reports.excel_report(R)
        if st.session_state.get("xlsx"):
            st.download_button("⬇ Excel 다운로드", st.session_state.xlsx, file_name=f"{name}_인증경제성분석.xlsx")
    with c2:
        st.markdown("**PDF 보고서 (발주처 보고용)** — 설계 조건, 분석 가정, 비용 산출, 경제성 비교 그래프, 법규·근거·한계")
        if st.button("PDF 생성"):
            with st.spinner("PDF 생성 중…"):
                st.session_state.pdf = reports.pdf_report(R)
        if st.session_state.get("pdf"):
            st.download_button("⬇ PDF 다운로드", st.session_state.pdf, file_name=f"{name}_인증경제성검토.pdf", mime="application/pdf")
    with c3:
        st.markdown("**결과 저장 및 재분석**")
        raw = R.get("inputs_raw", R["inputs"])
        st.download_button("💾 입력값 저장 (JSON)", inputs_io.to_json(raw), file_name=f"{name}_입력.json")
        if st.button("🔁 같은 입력으로 재분석"):
            new = inputs_io.from_json(inputs_io.to_json(raw))
            load_inputs(new)
            st.session_state.R = analysis.run_analysis(copy.deepcopy(new))
            st.success("재분석 완료")
        out = os.path.join(db.ROOT_DIR, "outputs")
        if st.button("📁 outputs 폴더에 모두 저장"):
            os.makedirs(out, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M")
            open(os.path.join(out, f"{name}_{ts}.xlsx"), "wb").write(reports.excel_report(R))
            open(os.path.join(out, f"{name}_{ts}.pdf"), "wb").write(reports.pdf_report(R))
            open(os.path.join(out, f"{name}_{ts}_입력.json"), "w", encoding="utf-8").write(inputs_io.to_json(R.get("inputs_raw", R["inputs"])))
            st.success(f"저장됨: {out}")

# ------------------------------------------------------------------ 도움말
elif page.startswith("ℹ"):
    st.header("도움말 · 근거자료")
    guide = os.path.join(db.ROOT_DIR, "docs", "사용자설명서.md")
    if os.path.exists(guide):
        st.markdown(open(guide, encoding="utf-8").read())
    st.subheader("실제 프로젝트 기반 검증 결과")
    vrep = os.path.join(db.ROOT_DIR, "docs", "실제프로젝트_검증보고서.md")
    if os.path.exists(vrep):
        with st.expander("검증 보고서 열기 (프로젝트 목록·비교표·오차지표·한계)", expanded=False):
            st.markdown(open(vrep, encoding="utf-8").read())
    v2rep = os.path.join(db.ROOT_DIR, "docs", "v2_확장기능_검증보고서.md")
    if os.path.exists(v2rep):
        with st.expander("v2 확장 기능 검증 보고서 열기 (지도·기후·형상·주거 모델·비용 검증, 미구현 목록)", expanded=False):
            st.markdown(open(v2rep, encoding="utf-8").read())
    vs = db.load("validation_summary.json") if os.path.exists(os.path.join(db.DATA_DIR, "validation_summary.json")) else None
    if vs:
        st.write(f"사이트 EUI 평균 절대오차율(MAPE): 간편 {vs['quick']['MAPE_%']:.0f}% · 정밀 {vs['detailed']['MAPE_%']:.0f}% "
                 f"(실측 5건), 별도검증(holdout) 정밀 {vs['holdout_detailed']['MAPE_%']:.0f}%")
    st.subheader("분석상 한계")
    for x in sources.LIMITATIONS:
        st.write("- " + x)
    st.subheader("인증 평가체계 DB")
    for sid, s in db.schemes().items():
        with st.expander(s["label"]):
            st.write(s["version"])
            st.caption(s["source"])
            st.dataframe(pd.DataFrame([{"ID": c["id"], "항목": c["name"], "분류": c["cat"], "배점": c["max"], "산정 방식": c["kind"], "상태": c.get("status", "")}
                                       for c in s["credits"]]), hide_index=True, use_container_width=True)
