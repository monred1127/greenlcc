"""화면 7: CFD 환경 검증 (OpenFOAM) - 실외 풍환경 · 실내 쾌적성 · 최적화 상위 후보 검증 · CFD 기반 추가 절약안."""
import copy

import numpy as np
import pandas as pd
import streamlit as st

from core import building, cfd_indoor, cfd_outdoor, cfd_plots, cfd_verify, db, foam, site, weather
from ui_common import base_state, cur_site, country_of, money, num, raw, sig, sym_of

QUAL = {"coarse": "빠름(거친 격자)", "medium": "표준(권장)"}


# ------------------------------------------------------------------ 작업 진행 표시
def _job_box(key, label):
    """세션의 작업 id(key+'_job')를 추적해 진행률을 2초마다 갱신. 끝나면 결과를 session_state[key] 에 저장."""
    ss = st.session_state
    jid = ss.get(key + "_job")
    if not jid:
        return
    j = cfd_verify.job(jid)
    if j is None:
        ss.pop(key + "_job", None)
        return

    @st.fragment(run_every=2.0)
    def box():
        jj = cfd_verify.job(jid)
        if jj["state"] == "running":
            el = int(__import__("time").time() - jj["t0"])
            st.progress(jj["frac"], text=f"⏳ {label}: {jj['msg']} · 경과 {el // 60}분 {el % 60}초")
            st.caption("계산은 백그라운드에서 계속됩니다. 다른 화면으로 이동해도 되지만 프로그램 창은 닫지 마세요.")
        else:
            st.rerun()
    if j["state"] == "running":
        box()
    elif j["state"] == "done":
        ss[key] = j["result"]
        ss[key + "_sig"] = ss.get(key + "_pending_sig")
        ss.pop(key + "_job", None)
    else:
        st.error(f"{label} 오류")
        st.code(j["error"] or "")
        ss.pop(key + "_job", None)


def _start(key, label, fn, *args, sig_=None, **kw):
    ss = st.session_state
    if ss.get(key + "_job") and cfd_verify.job(ss[key + "_job"]) and cfd_verify.job(ss[key + "_job"])["state"] == "running":
        st.warning("이미 계산 중입니다.")
        return
    ss[key + "_pending_sig"] = sig_
    ss[key + "_job"] = cfd_verify.start_job(key, fn, *args, **kw)
    st.rerun()


def _design(inp):
    ci = building.complete_inputs(copy.deepcopy(raw(inp)))
    return ci, building.make_design(ci)


# ------------------------------------------------------------------ 화면
def page_cfd(inp):
    st.header("7. CFD 환경 검증 (OpenFOAM)")
    st.caption("에너지 해석(EnergyPlus)으로 고른 설계가 **실제로 쾌적한지**를 전산유체해석(CFD)으로 확인하고, CFD 로만 판단할 수 있는 "
               "에너지 절약 방안(자연환기 혼합운전, 천장팬으로 냉방 설정온도 완화)을 제안합니다.")
    st_ = foam.status()
    if not st_["ok"]:
        st.warning("CFD(OpenFOAM)를 사용할 수 없습니다: " + st_["message"])
        st.markdown(
            "**설치 방법 (처음 한 번)**\n"
            "1. 관리자 PowerShell 에서 `wsl --install -d Ubuntu` 실행 → 재부팅 → Ubuntu 창에서 사용자 이름·암호 만들기\n"
            "2. `C:\\GreenLCC\\GreenLCC_CFD_Setup.bat` 더블클릭(OpenFOAM 약 450 MB 설치)\n"
            "3. GreenLCC 를 다시 시작\n\n"
            "CFD 없이도 화면 1~6·8 은 그대로 사용할 수 있습니다.")
        if st.button("다시 확인"):
            foam.status(refresh=True)
            st.rerun()
        return
    st.success("✅ " + st_["message"])
    if not country_of(inp):
        st.error("먼저 화면 1에서 프로젝트 위치를 지정하세요.")
        return
    if inp["project"].get("mode") != "detailed" or not db.eplus_exe():
        st.warning("CFD 경계조건은 EnergyPlus 설계일 해석에서 가져옵니다. 정밀(EnergyPlus) 모드에서 사용하세요.")
    st.radio("쾌적 판정 범주 (ISO 7730)", ["B", "C", "A"], horizontal=True, key="cfd_cat",
             format_func={"A": "A (고급, |PMV|≤0.2)", "B": "B (권장·신축, |PMV|≤0.5)", "C": "C (완화·기존 건물, |PMV|≤0.7)"}.get,
             help="범주별 PMV·드래프트율·수직 온도차 한계(ISO 7730 표 A.1)로 판정합니다. 한국 사무실 냉방 26 °C·여름 옷차림은 창 영향이 없어도 PMV 가 약 +0.45 라 "
                  "범주 B 에서는 외주부 최대부하 시각에 탈락하기 쉽습니다.")
    t1, t2, t3, t4 = st.tabs(["① 실외 풍환경", "② 실내 쾌적성 (현재 설계)", "③ 상위 후보 검증 · 최종 제안", "④ CFD 기반 추가 절약안"])
    with t1:
        _outdoor(inp)
    with t2:
        _indoor(inp)
    with t3:
        _verify(inp)
    with t4:
        _extra(inp)


# ------------------------------------------------------------------ ① 실외
def _outdoor(inp):
    ss = st.session_state
    st.markdown("건물 주변 바람을 풍향별로 계산해 **외벽 풍압계수(Cp)**, **보행자 풍쾌적(Lawson 기준)**, **자연환기 가능 시간**을 구합니다. "
                "Cp 는 ③·④ 단계의 자연환기·침기 계산에 쓰입니다.")
    s = cur_site(inp)
    c1, c2, c3, c4 = st.columns(4)
    terr = c1.selectbox("부지 지면 거칠기", list(cfd_outdoor.TERRAIN_Z0), index=2, format_func=cfd_outdoor.TERRAIN_LABEL.get, key="cfdo_terr")
    nd = c2.selectbox("해석 풍향 수", [4, 8], format_func=lambda n: f"{n}개 (빈도·풍속 상위)" if n == 4 else "8방위 전체", key="cfdo_nd")
    q = c3.selectbox("격자", list(cfd_outdoor.QUALITY), format_func=QUAL.get, key="cfdo_q")
    use_sur = c4.checkbox("주변 건물 포함(OSM)", value=bool(s and s.get("lat")), disabled=not (s and s.get("lat")), key="cfdo_sur",
                          help="화면 1에서 지도로 부지를 고른 경우에만 가능합니다. 저장된 도시를 고른 경우 단독 건물로 계산합니다.")
    st.caption(f"예상 소요: 풍향당 약 {'3~7' if q == 'coarse' else '10~20'}분 (16스레드, 다른 CFD 와 동시에 돌리면 더 걸림). "
               "결과는 같은 입력이면 다시 계산하지 않습니다.")
    key = sig(inp) + f"|{terr}|{nd}|{q}|{use_sur}"
    if st.button("▶ 실외 풍환경 CFD 실행", type="primary", key="cfdo_run"):
        ci, d = _design(inp)
        epw = weather.resolve_epw(ci["project"])[0]
        lat, lon = (s["lat"], s["lon"]) if (use_sur and s) else (None, None)

        def job(d, epw, lat, lon, z0, q, nd, progress=None):
            around, err = ([], None)
            if lat is not None:
                progress("주변 건물 윤곽 조회(OpenStreetMap)", 0.0)
                around, err = site.nearby_footprints(lat, lon, radius=200)
            r = cfd_outdoor.run(d, epw, around, z0, q, nd, progress=progress)
            r["surround_error"] = err
            r["target"] = cfd_outdoor.target_true(d)
            return r
        _start("cfd_outdoor", "실외 CFD", job, d, epw, lat, lon, cfd_outdoor.TERRAIN_Z0[terr], q, nd, sig_=key)
    _job_box("cfd_outdoor", "실외 CFD")
    R = ss.get("cfd_outdoor")
    if not R:
        return
    if ss.get("cfd_outdoor_sig") != key:
        st.info("입력이나 설정이 바뀌었습니다. 아래는 이전 계산 결과입니다.")
    if R.get("surround_error"):
        st.warning(R["surround_error"] + " → 단독 건물로 계산했습니다.")
    for e in R.get("errors", []):
        st.error(e)
    if not R.get("ok"):
        return
    a, b = st.columns([1, 2])
    a.image(cfd_plots.rose_panel(R), use_container_width=True)
    b.image(cfd_plots.cp_panel(R), use_container_width=True)
    rows = []
    for wd, it in sorted(R["per_dir"].items()):
        cv = it.get("convergence") or {}
        rows.append({"풍향": f"{wd:.0f}°", "셀 수": f"{it.get('cells') or 0:,}", "격자 품질": "정상" if it.get("mesh_ok") else "확인 필요",
                     "폐색률 %": num(it["meta"]["blockage_pct"], 2), "주변 건물": it["meta"]["n_surround"],
                     "수렴": "✅" if cv.get("ok") else "⚠️ " + "; ".join(cv.get("notes", [])[:2]),
                     "최대 ΔCp": num(it.get("dcp_max"), 2), "지붕 Cp": num(it.get("roof_cp"), 2), "계산 시간": f"{it['log'].get('elapsed_s', 0):.0f}초"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    c = R["comfort"]
    x, y = st.columns([1.2, 1])
    x.image(cfd_plots.lawson_panel(R, R.get("target")), use_container_width=True)
    with y:
        st.metric("해석 풍향이 대표하는 바람 시간", f"{c['covered_pct']:.0f}%", help="해석하지 않은 풍향 시간은 가장 가까운 해석 풍향 결과로 대체")
        st.metric("안전 위험 면적 (15 m/s, 연 0.022% 초과)", f"{c['unsafe_pct']:.1f}%")
        st.metric("자연환기 가능 시간 (운영 시간 무관)", f"{R['natvent']['hours']:,} 시간/년", help=R["natvent"]["criteria"])
        st.metric("풍향 빈도 가중 최대 ΔCp", num(R["dcp_weighted"], 2))
        st.caption(f"관측소(개활지) → 부지 풍속 변환 계수 {c['site_factor']:.2f}. Lawson(LDDC) 기준: 등급별 풍속 초과 확률 5% 이하.")
        if c.get("nen_share_pct"):
            st.markdown("**NEN 8100 (5 m/s 초과 확률 등급)** - " + " · ".join(f"{k} {v:.0f}%" for k, v in c["nen_share_pct"].items()) +
                        f"  \n위험(15 m/s): 제한적 {c['nen_danger']['limited_pct']:.1f}% · 위험 {c['nen_danger']['danger_pct']:.1f}%")
            st.caption("기준마다 같은 장소의 등급이 크게 다를 수 있어(Janssen 외 2013) 두 기준을 함께 표시합니다. NEN 8100 경계값은 원문 확인 전(문헌 조사 노트).")
    pc = min((it["meta"].get("ped_cells_below_1p5") or 9) for it in R["per_dir"].values())
    if pc < 3:
        st.warning(f"보행자 높이(1.5 m) 아래 격자가 약 {pc:.1f}칸입니다. 지침(COST 732·Blocken 2015)은 3칸 이상을 권장합니다 - "
                   "'표준' 격자로 다시 계산하면 보행자 풍속 정확도가 높아집니다.")


# ------------------------------------------------------------------ ② 실내 (현재 설계)
def _indoor(inp):
    ss = st.session_state
    st.markdown("현재 설계(화면 2·3 입력)에서 **냉방·난방 부하가 가장 큰 외주부 존**의 한 칸(폭 6 m × 외주부 깊이)을 대표실로 해 "
                "설계일 최대부하 시각의 기류·온도 분포와 열쾌적(ISO 7730·ASHRAE 55)을 계산합니다.")
    q = st.selectbox("격자", list(cfd_indoor.QUALITY)[:2], index=1, format_func=lambda k: {"coarse": "빠름(15 cm)", "medium": "표준(10 cm, 권장)"}[k], key="cfdi_q")
    cat = ss.get("cfd_cat", "B")
    key = sig(inp) + "|" + q + "|" + cat
    if st.button("▶ 실내 쾌적성 CFD 실행 (냉방·난방 동시, 약 5~15분)", type="primary", key="cfdi_run"):
        ci, d = _design(inp)
        ctx = cfd_verify.context(raw(inp))
        _start("cfd_indoor", "실내 CFD", cfd_verify.indoor_pair, d, ctx, q, tag="base", crit={"cat": cat}, sig_=key)
    _job_box("cfd_indoor", "실내 CFD")
    R = ss.get("cfd_indoor")
    if not R:
        return
    if ss.get("cfd_indoor_sig") != key:
        st.info("입력이 바뀌었습니다. 아래는 이전 계산 결과입니다.")
    show_pair(R)


def show_pair(R, prefix=""):
    if not R.get("ok"):
        for e in R.get("reasons", []):
            st.error(e)
        return
    if R.get("pass"):
        st.success("✅ 냉방·난방 모두 쾌적 기준(ISO 7730 범주 B 등) 충족")
    else:
        st.error("❌ 쾌적 기준 미충족: " + " / ".join(R["reasons"]))
        hints = [h for k in ("cool", "heat") for h in ((R.get(k) or {}).get("judge") or {}).get("hints", [])]
        if hints:
            st.markdown("**개선 방향**\n" + "\n".join(f"- {h}" for h in dict.fromkeys(hints)))
    if R.get("converged") is False:
        notes = [n for k in ("cool", "heat") for n in ((R.get(k) or {}).get("convergence") or {}).get("notes", [])]
        st.warning("CFD 가 수렴 기준을 다 만족하지 못했습니다(" + "; ".join(notes[:3]) + "). 결과는 반복 후반 평균장으로 평가했으며 "
                   "PMV 옆 ± 값만큼 불확실성이 있습니다.")
    for kind, nm in (("cool", "냉방 설계일"), ("heat", "난방 설계일")):
        r = R[kind]
        s, m = r["spec"], r["metrics"]
        with st.expander(f"{nm} · {s['zone']} (외벽 방위 {s['azimuth']:.0f}°, {s['hour']:.1f}시) · {s['supply_label']}", expanded=(kind == "cool")):
            k = st.columns(6)
            unc = (r.get("uncertainty") or {}).get("pmv_pm")
            k[0].metric("평균 PMV", f"{m['pmv_mean']:+.2f}", (f"±{unc:.2f} · " if unc else "") + f"PPD {m['ppd_mean']:.0f}%", delta_color="off",
                        delta_arrow="off", help="± 는 반복 후반 감시점 온도 변동에서 추정한 결과 불확실성(부력 유동의 약한 진동)")
            k[1].metric("PMV ±0.5 면적", f"{m['pmv_ok_area_pct']:.0f}%")
            k[2].metric("드래프트 DR 최대", f"{m['dr_max']:.0f}%")
            k[3].metric("수직 온도차 최대", f"{m['dt_v_max']:.1f} K")
            k[4].metric("공기교환지수", num(m.get("vent_eff"), 2))
            k[5].metric("ADPI", f"{m['adpi']:.0f}%")
            st.image(cfd_plots.plane_panels(r), use_container_width=True)
            a, b = st.columns([1.3, 1])
            a.image(cfd_plots.section_panel(r), use_container_width=True)
            b.image(cfd_plots.residual_panel(r), use_container_width=True)
            bal = m.get("balance") or {}
            nw = m.get("near_window") or {}
            st.dataframe(pd.DataFrame([
                {"항목": "실 크기 (깊이×폭×천장고)", "값": f"{s['D']:.2f} × {s['W']:.1f} × {s['H']:.1f} m, 격자 {r['meta']['cells']:,}셀"},
                {"항목": "급기", "값": f"{s['flow_m3s'] * 3600:.0f} m³/h ({s['flow_m3s'] * 3600 / (s['D'] * s['W'] * s['H']):.1f}회/h), {s['t_sup']:.1f} °C"},
                {"항목": "창·외벽 실내 표면온도 (EnergyPlus)", "값": f"{s['t_win']:.1f} / {s['t_wall']:.1f} °C, 외기 {s['t_out']:.1f} °C"},
                {"항목": "일사 (투과 → 실내 전달 / 축열)", "값": f"{s.get('q_solar_transmitted', 0):,.0f} → {s['q_solar']:,.0f} / {s.get('q_solar_stored', 0):,.0f} W"},
                {"항목": "내부발열 (대류/복사)", "값": f"{s['q_occ_conv'] + s['q_light_conv']:,.0f} / {s['q_floor_rad']:,.0f} W"},
                {"항목": "실 현열부하: CFD 열수지 / EnergyPlus", "값": f"{s['q_net']:,.0f} / {s['q_eplus_w']:,.0f} W"},
                {"항목": "평균 공기온도 · 평균복사온도", "값": f"{m['t_mean']:.1f} °C · {m['mrt_mean']:.1f} °C (설정 {s['t_set']:.1f} °C)"},
                {"항목": "재실자 일사(SolarCal) ΔMRT - 판정 가정: 블라인드로 직달 차단",
                 "값": (f"확산·반사 일사 재실 평균 +{m.get('sun_dmrt_occ_mean', 0):.1f} K / 블라인드 없을 때 직달이 닿는 면적 {m.get('sun_hit_area_pct', 0):.0f}%, "
                        f"ΔMRT 최대 +{m.get('sun_dmrt_open_max', 0):.1f} K, 평균 PMV {m.get('pmv_mean_no_blinds', float('nan')):+.2f} "
                        f"(법선면 직달 {s.get('dni') or 0:.0f} W/m²)") if s.get("dni") else "해당 없음(직달 일사 없음)"},
                {"항목": "PMV 계산 방법", "값": "ASHRAE 55-2023 (상승 기류의 SET 냉각효과 반영)" if m.get("pmv_method") == "ashrae" else "ISO 7730"},
                {"항목": "창가 좌석대(0.5~1 m) PMV", "값": f"{nw.get('pmv_min', 0):+.2f} ~ {nw.get('pmv_max', 0):+.2f}" if nw else "-"},
                {"항목": "열수지 오차 (CFD 자체 검증)", "값": f"{bal.get('error_pct', 0):+.1f}% ({bal.get('error_w', 0):+.0f} W)" if bal else "-"},
                {"항목": "가정", "값": f"met {s['met']}, clo {s['clo']}, RH {s['rh']:.0f}%, 평균장 사용 {'예' if m.get('averaged_fields') else '아니오'}"},
            ]), hide_index=True, use_container_width=True)


# ------------------------------------------------------------------ ③ 상위 후보 검증
def _verify(inp):
    ss = st.session_state
    ctx = ss.get("opt_ctx")
    if not ctx:
        st.info("먼저 화면 6(자동 최적화)에서 조합 평가를 실행하세요. 그 목표·제약조건의 상위 후보를 CFD 로 검증합니다.")
        return
    from core import optimize
    ob = ss.get("opt_obj", "lcc20")
    msave = ss.get("opt_ms" + ob)
    mask = optimize.feasible(ctx, ss.get("opt_budget"), msave or None, ss.get("opt_pb"))
    st.markdown(f"화면 6 목표 **{optimize.OBJECTIVES[ob]}** 기준 상위 후보를 실내 CFD(냉방·난방)로 검증하고, "
                "쾌적 기준을 모두 통과한 후보 중 **20년 LCC 가 가장 낮은 안**을 최종 제안합니다.")
    c1, c2 = st.columns(2)
    n = c1.slider("검증할 후보 수", 2, 5, 3, key="cfdv_n")
    q = c2.selectbox("격자", ["coarse", "medium"], index=1, format_func=lambda k: {"coarse": "빠름", "medium": "표준(권장)"}[k], key="cfdv_q")
    st.caption(f"예상 소요: 후보당 약 {'4~6' if q == 'coarse' else '8~12'}분. 같은 조합은 다시 계산하지 않습니다.")
    cat = ss.get("cfd_cat", "B")
    key = f"{ss.get('opt_key')}|{ob}|{n}|{q}|{int(mask.sum())}|{cat}"
    if st.button("▶ 상위 후보 CFD 검증 실행", type="primary", key="cfdv_run"):
        _start("cfd_verify", "후보 검증", cfd_verify.verify_top, ctx, ob, mask, n, q, crit={"cat": cat}, sig_=key)
    _job_box("cfd_verify", "후보 검증")
    R = ss.get("cfd_verify")
    if not R:
        return
    if ss.get("cfd_verify_sig") != key:
        st.info("최적화 조건이 바뀌었습니다. 아래는 이전 검증 결과입니다.")
    sym = ctx["currency"]
    rows = []
    for c in R["candidates"]:
        cf = c["cfd"]
        mc = (cf.get("cool") or {}).get("metrics") or {}
        mh = (cf.get("heat") or {}).get("metrics") or {}
        rows.append({"순위": c["rank"], "구분": c.get("kind", "상위"), "조합": c["label"][:70], "추가 투자": money(c["capex_inc"], sym), "순절감/년": money(c["saving"], sym),
                     "20년 LCC 증감": money(c["lcc20_inc"], sym),
                     "냉방 PMV(평균)": num(mc.get("pmv_mean"), 2), "난방 PMV(평균)": num(mh.get("pmv_mean"), 2),
                     "DR 최대(냉/난)": f"{mc.get('dr_max', 0):.0f}/{mh.get('dr_max', 0):.0f}%" if mc else "-",
                     "판정": "✅ 통과" if cf.get("pass") else ("❌ " + "; ".join(cf.get("reasons", [])[:2]) if cf.get("ok") else "계산 실패"),
                     "★": "최종 제안" if c["idx"] == R.get("final_idx") else ("조건부 제안" if c["idx"] == R.get("conditional_idx") else "")})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption(f"판정 범주: ISO 7730 범주 {R.get('criteria', 'B')}")
    if R.get("skipped_same"):
        st.caption(f"상위 {R.get('n_pool')}개 조합 중 실내 쾌적에 영향을 주는 설계(외피·차양·조명·공조·설정온도·외기량)가 같은 조합 "
                   f"{R['skipped_same']}개는 CFD 결과가 같으므로 건너뛰었습니다(예: 절수·태양광 등급만 다른 조합).")
    fin = next((c for c in R["candidates"] if c["idx"] == R.get("final_idx")), None)
    if fin and R.get("note"):
        st.info(R["note"])
    if fin:
        st.success(f"**최종 제안 (에너지 절약 + 쾌적성 충족)**: {fin['label']}  \n"
                   f"추가 투자 {money(fin['capex_inc'], sym)} · 연간 순절감 {money(fin['saving'], sym)} · 20년 LCC {money(fin['lcc20_inc'], sym)} · "
                   f"에너지 절감 {fin['save_pct']:.1f}%")
        if fin.get("kind", "상위") != "상위":
            st.caption("보완 후보는 목표 기준 순위 밖이지만, 상위 후보의 탈락 원인(창가 과열)을 차양·외피로 해결한 조합 중 목표 최적안입니다.")
        if st.button("💾 최종 제안을 설계 대안으로 저장 (화면 4·5에서 비교)", key="cfdv_save"):
            from core import design, optimize as opt_
            import ui_design
            base, _ = base_state(inp)
            if not base:
                st.warning("화면 3에서 기준안을 먼저 해석해야 대안으로 저장할 수 있습니다.")
            else:
                with st.spinner("대안으로 변환해 해석 중…"):
                    ai = opt_.to_inputs(ctx, fin["idx"])
                    res = design.simulate(ai, label="CFD 검증 최종안")
                    ui_design.save_alt(inp, "CFD 검증 최종안", ai, res, design.compare(base, res), [fin["label"], "CFD 쾌적 검증 통과"])
                st.success("'CFD 검증 최종안'으로 저장했습니다.")
    else:
        st.warning(R.get("note", ""))
        cnd = next((c for c in R["candidates"] if c["idx"] == R.get("conditional_idx")), None)
        if cnd:
            hints = [h for k in ("cool", "heat") for h in ((cnd["cfd"].get(k) or {}).get("judge") or {}).get("hints", [])]
            st.info(f"**조건부 제안 (기준에 가장 가까운 안)**: {cnd['label']}  \n추가 투자 {money(cnd['capex_inc'], sym)} · 연간 순절감 {money(cnd['saving'], sym)} · "
                    f"20년 LCC {money(cnd['lcc20_inc'], sym)}  \n남은 부족분: " + "; ".join(cnd["cfd"].get("reasons", [])) +
                    ("  \n함께 적용할 개선: " + "; ".join(dict.fromkeys(hints)) if hints else ""))
    for c in R["candidates"]:
        if c["cfd"].get("ok"):
            with st.expander(f"후보 {c['rank']} 상세 · {c['label'][:60]}"):
                show_pair(c["cfd"])


# ------------------------------------------------------------------ ④ 추가 절약안
def _extra(inp):
    ss = st.session_state
    V = ss.get("cfd_verify")
    ctx = ss.get("opt_ctx")
    if not ctx or not V:
        st.info("③에서 상위 후보 검증을 먼저 실행하세요. 최종 제안(없으면 1순위 후보)에 추가 절약안을 적용합니다.")
        return
    idx = V.get("final_idx") or V.get("conditional_idx") or V["candidates"][0]["idx"]
    st.caption("적용 대상: " + ("최종 제안" if V.get("final_idx") else ("조건부 제안" if V.get("conditional_idx") else "1순위 후보")))
    out = ss.get("cfd_outdoor")
    st.markdown("CFD 결과로 판단하는 절약 방안을 최종안에 더해 **EnergyPlus 연간 해석으로 절감액**을 구합니다.\n"
                "- (a) **자연환기 혼합운전**: 외기 16~26 °C 운영 시간에 창을 열어 냉방 정지. 개구부 유효계수는 ①의 실외 CFD 풍압계수 차(ΔCp)에서. "
                "창 자연환기 상태의 실내 CFD 는 이번 버전에서 쓰지 않습니다(수치 안정성 미확보).\n"
                "- (b) **천장팬 + 냉방 설정온도 +2 K**: 실내 CFD 에 상승 기류(0.6 m/s)를 더해 PMV 가 판정 범주를 유지할 때만 제안")
    if not (out and out.get("ok")):
        st.caption("①의 실외 CFD 결과가 없으면 자연환기 유효계수는 EnergyPlus 자동 계산값을 씁니다.")
    q = st.selectbox("격자", ["coarse", "medium"], index=1, format_func=lambda k: {"coarse": "빠름", "medium": "표준(권장)"}[k], key="cfdx_q")
    key = f"{ss.get('cfd_verify_sig')}|{idx}|{q}|{bool(out and out.get('ok'))}"
    if st.button("▶ 추가 절약안 평가 실행 (EnergyPlus 3회 + 실내 CFD 1회)", type="primary", key="cfdx_run"):
        _start("cfd_extra", "추가 절약안", cfd_verify.extra_measures, ctx, idx, out, q, crit={"cat": ss.get("cfd_cat", "B")}, sig_=key)
    _job_box("cfd_extra", "추가 절약안")
    R = ss.get("cfd_extra")
    if not R:
        return
    for e in R.get("errors", []):
        st.error(e)
    sym = ctx["currency"]
    rows = []
    for m in R["measures"]:
        e20 = (m.get("econ") or {}).get(20) or (m.get("econ") or {}).get("20") or {}
        rows.append({"절약안": m["name"], "추가 투자": money(m.get("capex"), sym), "연간 순절감": money(m.get("saving"), sym),
                     "에너지 절감 kWh/년": num(m.get("kwh_saving"), 0), "단순 회수(년)": num(e20.get("simple_payback"), 1),
                     "20년 NPV": money(e20.get("npv"), sym), "쾌적 확인": m.get("comfort_note", "미확인"),
                     "제안": "✅ 제안" if m.get("recommend") else "보류", "비고": m.get("error", "")})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("단가는 추정값(app/data/cfd_measures.json)이며 견적으로 바꿔야 합니다. 자연환기 시간대에는 냉방 설정온도를 27 °C 로 올리는 혼합운전으로 모델링했습니다.")
    for m in R["measures"]:
        if m.get("cfd") and m["cfd"].get("ok"):
            with st.expander(f"{m['name']} - 실내 CFD"):
                r = m["cfd"]
                st.image(cfd_plots.plane_panels(r), use_container_width=True)
                st.image(cfd_plots.section_panel(r), use_container_width=True)
