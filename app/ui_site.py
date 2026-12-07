"""화면 1(프로젝트 생성·부지 선택)과 화면 2(건물 모델 설정)."""
import math
import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import building, climate, codecheck, db, shapes, site as site_mod, sitedb, weather
import ui_presets
from ui_common import completed, country_of, cur_site, num, status_table, wkey

FLAG = {"KR": "🇰🇷", "US": "🇺🇸", "NL": "🇳🇱"}
REP_ICON = {"양호": "🟢", "주의": "🟡", "부적합 가능": "🔴"}


# ====================================================================== 기후 표시(화면 1·3 공용)
def render_climate(inp, select=True):
    try:
        epw = weather.resolve_epw(inp["project"])[0]
        wx = weather.load(epw)
    except Exception as e:
        st.error(f"기상데이터를 읽을 수 없습니다: {e}")
        return None
    ds = climate.design_summary(wx)
    h, c, e = ds["heating"], ds["cooling"], ds["extremes"]
    st.caption(f"관측소: **{ds['station']}** (WMO {ds['wmo']}, 위도 {ds['lat']:.3f}°, 경도 {ds['lon']:.3f}°, 표고 {ds['elev']:.0f} m) · "
               f"설계조건 출처: **{ds['source']}** · 상태: {ds['status']}")
    a, b, c3 = st.columns(3)
    with a:
        st.markdown("**난방 설계 외기조건 (Heating)**")
        rows = [("건구온도 DB 99.6%", num(h.get("db996"), 1, " °C")), ("건구온도 DB 99%", num(h.get("db990"), 1, " °C"))]
        if h.get("dp996") is not None:
            rows += [("노점 DP 99.6% / 절대습도", f"{num(h.get('dp996'), 1)} °C / {num(h.get('hr996'), 1)} g/kg"),
                     ("노점 DP 99% / 절대습도", f"{num(h.get('dp990'), 1)} °C / {num(h.get('hr990'), 1)} g/kg"),
                     ("99.6% DB 동시 풍속·주풍향", f"{num(h.get('mcws_db996'), 1)} m/s · {num(h.get('pcwd_db996'), 0)}°")]
        rows += [("최한월", f"{int(h['coldest_month'])}월" if h.get("coldest_month") else "-")]
        st.dataframe(pd.DataFrame(rows, columns=["항목", "값"]), hide_index=True, use_container_width=True)
        st.markdown("**기후 지표**")
        st.dataframe(pd.DataFrame([("HDD 18.3°C", num(ds["hdd18"], 0)), ("CDD 10°C", num(ds["cdd10"], 0)), ("CDD 18.3°C", num(ds["cdd18"], 0)),
                                   ("연평균 기온 / 상대습도", f"{ds['annual_mean_t']:.1f} °C / {ds['annual_mean_rh']:.0f} %"),
                                   ("ASHRAE 169 기후대", wx.ashrae_cz() + " (EPW 계산, 근사)")], columns=["항목", "값"]),
                     hide_index=True, use_container_width=True)
    with b:
        st.markdown("**냉방 설계 외기조건 (Cooling)**")
        rows = []
        for tag, lab in (("004", "0.4%"), ("010", "1%"), ("020", "2%")):
            p = ds["cooling_points"].get(lab)
            rows.append({"기준": lab, "DB °C": num(c.get("db" + tag), 1), "MCWB °C": num(c.get("mcwb_db" + tag), 1),
                         "RH %": num(p["rh"], 0) if p else "-", "절대습도 g/kg": num(p["w_g_kg"], 1) if p else "-", "엔탈피 kJ/kg": num(p["h_kj_kg"], 1) if p else "-"})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        rows = []
        for tag, lab in (("004", "0.4%"), ("010", "1%"), ("020", "2%")):
            rows.append({"기준": lab, "습구 WB °C": num(c.get("wb" + tag), 1), "(동시 DB)": num(c.get("mcdb_wb" + tag), 1),
                         "노점 DP °C": num(c.get("dp" + tag), 1), "DP 절대습도": num(c.get("hr_dp" + tag), 1), "엔탈피 kJ/kg": num(c.get("enth" + tag), 1)})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        st.caption(f"최난월 {int(c['hottest_month']) if c.get('hottest_month') else '-'}월 · 일교차 {num(c.get('db_range'), 1)} K · "
                   f"0.4% DB 동시 풍속 {num(c.get('mcws_db004'), 1)} m/s, 주풍향 {num(c.get('pcwd_db004'), 0)}° · "
                   f"극한 풍속 1%/2.5%/5% {num(e.get('ws010'), 1)}/{num(e.get('ws025'), 1)}/{num(e.get('ws050'), 1)} m/s")
    with c3:
        st.markdown("**극한 기온 (N년 재현기간, Extreme annual DB)**")
        if ds["extremes_available"]:
            rows = [{"재현기간": f"N={n}년", "최저 DB °C": num(e.get(f"db_min_n{n}"), 1), "최고 DB °C": num(e.get(f"db_max_n{n}"), 1),
                     "최고 WB °C": num(e.get(f"wb_max_n{n}"), 1)} for n in (5, 10, 20, 50)]
            st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
            st.caption(f"연 극한 평균 최저/최고 {num(e.get('db_min_mean'), 1)}/{num(e.get('db_max_mean'), 1)} °C, 표준편차 {num(e.get('db_min_sd'), 1)}/{num(e.get('db_max_sd'), 1)} K "
                       "(ASHRAE HOF Ch.14: Tn = M ± F·s)")
        else:
            st.warning("이 기상파일에는 ASHRAE 극한기온(N년) 수록값이 없습니다. 다른 관측소(TMYx 2011-2025 등)를 선택하세요.")
        st.info("극한기온(N=20·50년 등)은 **설비 용량(최대부하) 산정용 설계일 해석에만** 사용합니다. 연간 에너지 해석은 항상 시간별 대표년(TMY/EPW 8,760시간) 자료를 씁니다.")
    if select:
        op = climate.design_options(ds)
        hk, ck = [x[0] for x in op["heating"]], [x[0] for x in op["cooling"]]
        s1, s2 = st.columns(2)
        with s1:
            cur = inp["project"].get("design_heat", "99.6%")
            sel = st.selectbox("난방 설계조건 선택 (최대 난방부하 산정용)", hk, index=hk.index(cur) if cur in hk else 0, key=wkey("dh"),
                               format_func=lambda k: next(f"{x[0]} — {x[1]:.1f} °C ({x[2]})" for x in op["heating"] if x[0] == k))
            inp["project"]["design_heat"] = sel
        with s2:
            cur = inp["project"].get("design_cool", "0.4%")
            sel = st.selectbox("냉방 설계조건 선택 (최대 냉방부하 산정용)", ck, index=ck.index(cur) if cur in ck else 0, key=wkey("dc"),
                               format_func=lambda k: next(f"{x[0]} — DB {x[1]:.1f} / WB {x[2]:.1f} °C ({x[3]})" for x in op["cooling"] if x[0] == k))
            inp["project"]["design_cool"] = sel
    with st.expander("기상자료 출처·라이선스·선택 근거"):
        cm = [l for l in open(epw, encoding="latin-1").read(6000).splitlines() if l.startswith("COMMENTS")]
        st.write(f"- 연간 해석용 시간별 자료: `{os.path.basename(epw)}` (EPW, 8,760시간 대표년). 원자료: {wx.source}")
        for l in cm:
            st.write("- " + l[:400])
        st.write("- TMYx: Climate.OneBuilding.Org가 NOAA ISD 관측·ERA5 재분석 자료로 ISO 15927-4 방식의 대표년을 구성한 공개 데이터(무료 배포). "
                 "TMY3: 미국 NREL/DOE 공개 자료. 유료 자료(ASHRAE Weather Data Viewer, IWEC2)는 사용하지 않았습니다.")
        st.write("- 설계조건은 EPW 머리말에 수록된 ASHRAE Handbook—Fundamentals Chapter 14 관측소 값입니다. 최종 설계에는 ASHRAE 원자료(유료)의 해당 판을 확인하세요. "
                 "기후대는 ASHRAE Standard 169 기준(열적 구분 HDD18.3·CDD10)으로 계산한 근사입니다.")
    return ds


# ====================================================================== 화면 1
def _apply_site(inp, s):
    st.session_state.site = s
    if s.get("country") and s.get("epw"):
        site_mod.register(s)
        inp["project"]["city_id"] = s["id"]
        inp["project"]["epw_override"] = None
        if s.get("site_area"):
            inp["geometry"]["site_area"] = round(s["site_area"], 1)
            # 대지면적 입력칸에 전에 직접 넣은 값이 남아 조회한 면적(그린 경계·공식 필지)을 덮어쓰지 않도록 입력칸을 새로 만든다
            st.session_state.wver = st.session_state.get("wver", 0) + 1
        st.session_state.R = None
        st.session_state.pop("base_res", None)
        return True
    return False


def page_site(inp):
    st.header("1. 프로젝트 생성 · 부지 선택")
    inp["project"]["name"] = st.text_input("프로젝트명", inp["project"]["name"], key=wkey("pname"))
    site = cur_site(inp)
    tab_map, tab_city = st.tabs(["🗺 지도에서 부지 선택 (인터넷 필요)", "🏙 저장된 도시에서 선택 (인터넷 없이)"])
    with tab_map:
        _map_tab(inp, site)
    with tab_city:
        cities = db.cities()
        ids = [c["id"] for c in cities]
        cur = inp["project"]["city_id"] if inp["project"]["city_id"] in ids else ids[0]
        sel = st.selectbox("국가 및 도시", ids, index=ids.index(cur), format_func=lambda i: FLAG[db.city(i)["country"]] + " " + db.city(i)["name"])
        if st.button("이 도시를 프로젝트 위치로 적용"):
            inp["project"]["city_id"], inp["project"]["epw_override"] = sel, None
            st.session_state.site, st.session_state.R = None, None
            st.session_state.pop("base_res", None)
            st.rerun()
        up = st.file_uploader("직접 가진 기상데이터(EPW) 사용 (선택)", type=["epw"])
        if up is not None:
            p = os.path.join(db.RUNS_DIR, "user_epw")
            os.makedirs(p, exist_ok=True)
            fp = os.path.join(p, up.name)
            open(fp, "wb").write(up.getvalue())
            inp["project"]["epw_override"] = fp
            st.caption(f"사용자 EPW 적용: {up.name}")
        elif inp["project"].get("epw_override") and st.button("사용자 EPW 해제"):
            inp["project"]["epw_override"] = None
    st.divider()
    c = country_of(inp)
    if not c:
        st.error("프로젝트 위치가 지정되지 않았습니다. 지도에서 부지를 조회하거나 도시를 선택하세요.")
        return
    site = cur_site(inp)
    st.subheader("부지 정보 요약")
    cz = db.city(inp["project"]["city_id"])["climate_zone"]
    m = st.columns(4)
    if site:
        m[0].metric("국가 · 행정구역", f"{FLAG.get(c, '')} {site.get('admin') or site.get('country_name')}"[:28])
        m[1].metric("위도 / 경도", f"{site['lat']:.4f} / {site['lon']:.4f}")
        m[2].metric("표고(추정)", num(site.get("elevation"), 0, " m"))
        m[3].metric("지역·기후대", f"{cz} · ASHRAE {site.get('ashrae_cz', '-')}")
        st.caption(f"주소: {site.get('display_name', '')} · 표고 출처: {site.get('elevation_source')} · {site.get('region_basis', '')}")
        for x in st.session_state.get("site_msgs") or []:
            st.info(x)
        if site.get("proxy_country"):
            st.warning(f"이 부지의 국가는 지원 대상(대한민국·미국·네덜란드)이 아니어서 **{c} 기준(법규·요금·단가)을 대체 적용**했습니다. 기후만 실제 부지 값입니다.")
    else:
        ct = db.city(inp["project"]["city_id"])
        m[0].metric("국가 · 도시", f"{FLAG.get(c, '')} {ct['name']}"[:28])
        m[3].metric("지역·기후대", str(cz))
        st.caption("저장된 도시 목록에서 선택한 위치입니다(부지 좌표·표고·대지경계 없음).")

    with st.expander("📡 기상 관측소 (가까운 순 · 대표성 검토)", expanded=bool(site)):
        if site and site.get("candidates"):
            rows = []
            for s in site["candidates"]:
                rep = climate.representativeness(site["lat"], site["lon"], site.get("elevation"), s)
                rows.append({"관측소": s["name"], "WMO": s["wmo"], "거리 km": round(s["dist_km"], 1), "관측소 표고 m": s["elev"],
                             "표고차 m": None if s.get("elev_diff") is None else round(s["elev_diff"]), "자료기간": s["period"] or "전체기간",
                             "ASHRAE 설계조건": {True: "수록", False: "없음(추정 계산)"}.get(s.get("ashrae"), "미확인"),
                             "대표성": REP_ICON.get(rep["level"], "") + " " + rep["level"], "비고": "; ".join(rep["notes"])[:90],
                             "사용 중": "✔" if site.get("station", {}).get("url") == s["url"] else ""})
            st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
            names = [f"{s['name']} ({s['dist_km']:.0f} km, {s['period'] or '전체기간'})" for s in site["candidates"]]
            curi = next((i for i, s in enumerate(site["candidates"]) if site.get("station", {}).get("url") == s["url"]), 0)
            k = st.selectbox("적용할 관측소 변경", range(len(names)), index=curi, format_func=lambda i: names[i], key=wkey("stsel"))
            if k != curi and st.button("이 관측소 적용 (기상자료 내려받기)"):
                msgs = []
                with st.spinner("기상자료 확보 중…"):
                    site_mod.attach_station(site, site["candidates"][k], msgs)
                for x in msgs:
                    st.warning(x)
                _apply_site(inp, site)
                st.rerun()
            rp = site.get("rep")
            if rp:
                (st.success if rp["level"] == "양호" else st.warning)(
                    f"적용 관측소 대표성: {rp['level']} — " + "; ".join(rp["notes"]) + " · 관측소 값은 실제 관측 통계이며, 부지와의 차이는 보정하지 않았습니다(추정 보정값은 참고로만 표시).")
        else:
            st.write("도시 목록의 기본 관측소를 사용합니다. 지도에서 부지를 조회하면 반경 400 km 내 관측소를 거리·표고차·자료기간으로 비교합니다.")
    with st.expander("🌡 ASHRAE 기후 설계조건 (Climatic Design Conditions)", expanded=True):
        render_climate(inp)
    with st.expander("📜 적용 가능한 건축·에너지 법규", expanded=True):
        st.dataframe(pd.DataFrame(codecheck.applicable_codes(c, inp["project"]["use"], site)), hide_index=True, use_container_width=True)
        st.caption("※ 설계 초기 검토용 목록입니다. 실제 인허가 판단은 허가권자·전문가 검토로 확정됩니다. 건물 용도는 화면 2에서 정하며 용도에 따라 목록이 달라집니다.")
    with st.expander("☀ 일사 조건과 건물 방위"):
        try:
            wx = weather.load(weather.resolve_epw(inp["project"])[0])
            si = site_mod.solar_info(site["lat"] if site else wx.lat, wx)
            k = st.columns(4)
            k[0].metric("연간 수평면 일사량", f"{si['ghi_kwh_m2']:,.0f} kWh/m²")
            k[1].metric("남중고도 하지/동지", f"{si['noon_alt_summer']:.0f}° / {si['noon_alt_winter']:.0f}°")
            k[2].metric("유리한 주 입면 방향", si["best_orientation"])
            k[3].metric("태양광 권장 경사(참고)", f"약 {si['pv_tilt_hint']}°")
            st.dataframe(pd.DataFrame([{"수직면 방위": n, "연간 일사량 kWh/m²": round(si[key])} for n, key in
                                       (("남", "south_vert_kwh_m2"), ("동", "east_vert_kwh_m2"), ("서", "west_vert_kwh_m2"), ("북", "north_vert_kwh_m2"))]),
                         hide_index=True, use_container_width=True)
            st.caption("건물 방향은 화면 2에서 정하고, 화면 4에서 방향을 바꿔 가며 에너지 성능을 비교할 수 있습니다. 주변 건물·지형에 의한 음영은 해석에 반영하지 않습니다.")
        except Exception as e:
            st.error(str(e))
    with st.expander("📐 대지 경계 · 용도지역 · 건폐율/용적률"):
        g = inp["geometry"]
        pc = (site or {}).get("parcel")
        if pc:
            st.info(f"🇳🇱 **공식 지적 필지**: {pc.get('municipality')} {pc.get('section')} {pc.get('number')} ({pc.get('id')}) · 등록 면적 **{pc.get('area'):,.0f} m²** "
                    f"({pc.get('area_kind') or '-'}) · 도형 계산 면적 {pc.get('geom_area', 0):,.1f} m² · 등록 기준일 {pc.get('valid_from')} · 조회일 {pc.get('retrieved')}  \n"
                    f"출처: {pc.get('source')}  \n"
                    "⚠ 지적도의 경계선은 표시용이며 위치 오차가 있을 수 있습니다. 법적 경계 확정, 용도(omgevingsplan)·건축 가능 여부는 Kadaster·지자체 확인이 필요합니다.")
        if site and site.get("site_area"):
            if "Kadaster" in (site.get("boundary_source") or ""):
                st.success(f"대지 경계와 면적은 공식 지적 필지에서 가져왔습니다: **{site['site_area']:,.0f} m²** (둘레 {site['site_perimeter']:,.1f} m). 다른 범위를 쓰려면 지도에 직접 그리세요.")
            else:
                st.success(f"지도에 그린 대지 경계 면적: **{site['site_area']:,.1f} m²** (둘레 {site['site_perimeter']:,.1f} m, WGS84 측지 계산). "
                           "지도에 그린 경계는 법적 필지 경계가 아닙니다 — 지적도·토지이용계획확인서로 확인하세요.")
        v = st.number_input("대지면적 (m²)", value=None if not g.get("site_area") else float(g["site_area"]), min_value=0.0, step=10.0, placeholder="대지경계를 그리거나 직접 입력", key=wkey("sarea"))
        g["site_area"] = v
        zn = inp["site"].setdefault("zoning", {"name": None, "bcr": None, "far": None})
        z1, z2, z3 = st.columns(3)
        if c == "KR":
            opts = ["(미지정)"] + list(site_mod.KR_ZONING)
            with z1:
                sel = st.selectbox("용도지역 (토지이용계획확인서 기준으로 직접 선택)", opts, index=opts.index(zn["name"]) if zn.get("name") in opts else 0, key=wkey("zname"))
            if sel != "(미지정)" and sel != zn.get("name"):
                zn["name"], (zn["bcr"], zn["far"]) = sel, site_mod.KR_ZONING[sel]
            elif sel == "(미지정)":
                zn["name"] = None
        else:
            with z1:
                zn["name"] = st.text_input("용도지역/Zoning 명칭 (선택)", zn.get("name") or "", key=wkey("zname2")) or None
        with z2:
            zn["bcr"] = st.number_input("건폐율 한도 (%)", value=_f(zn.get("bcr")), min_value=0.0, max_value=100.0, step=5.0, placeholder="조례·계획 한도", key=wkey("zb") + str(zn.get("name")))
        with z3:
            zn["far"] = st.number_input("용적률 한도 (%)", value=_f(zn.get("far")), min_value=0.0, step=50.0, placeholder="조례·계획 한도", key=wkey("zf") + str(zn.get("name")))
        st.caption("용도지역·토지이용 규제의 공식 데이터 자동 조회는 구현되어 있지 않습니다(한국 토지이음·브이월드는 인증키, 미국·네덜란드는 지자체별 서비스 필요). "
                   "한국은 선택한 용도지역의 **법정 상한**(국토계획법 시행령)을 기본값으로 넣으며, 실제 한도는 시·군 조례와 지구단위계획에 따릅니다.")
    with st.expander("🏘 부지 주변 건축물 (OpenStreetMap)"):
        if not site:
            st.write("지도에서 부지를 조회한 경우에만 사용할 수 있습니다.")
        else:
            if st.button("주변 150 m 건물 조회"):
                with st.spinner("OpenStreetMap 조회 중…"):
                    st.session_state.nearby = site_mod.nearby_buildings(site["lat"], site["lon"])
            nb = st.session_state.get("nearby")
            if nb:
                lst, err = nb
                if err:
                    st.warning(err)
                elif not lst:
                    st.write("등록된 주변 건물이 없습니다(지도 자료에 없을 수 있음).")
                else:
                    st.dataframe(pd.DataFrame([{"거리 m": round(x["dist_m"]), "종류": x["type"], "층수": x["levels"], "높이 m(추정)": x["height_m"], "명칭": x["name"]} for x in lst[:40]]),
                                 hide_index=True, use_container_width=True)
                    st.caption("OSM 자료는 누락·오류가 있을 수 있습니다. 주변 건물에 의한 일조·음영 영향은 에너지 해석에 반영하지 않습니다(참고 정보).")


def _f(v):
    """number_input 은 value·min·step 자료형이 같아야 한다 - 정수로 저장된 값을 실수로 맞춘다."""
    return None if v is None else float(v)


def _map_tab(inp, site):
    import folium
    from folium.plugins import Draw
    from streamlit_folium import st_folium
    ss = st.session_state
    if "map_center" not in ss:
        if site:
            ss.map_center = (site["lat"], site["lon"], 17)
        else:
            try:
                wx = weather.load(weather.resolve_epw(inp["project"])[0])
                ss.map_center = (wx.lat, wx.lon, 11)
            except Exception:
                ss.map_center = (37.5665, 126.978, 11)
    if site and "pick" not in ss:
        ss.pick = (site["lat"], site["lon"])
    q1, q2 = st.columns([4, 1])
    with q1:
        q = st.text_input("주소·지명 검색", placeholder="예: 경기도 용인시 수지구 / Utrecht Centraal / Denver, CO", key="geo_q")
    with q2:
        st.write("")
        if st.button("🔍 검색", use_container_width=True) and q:
            res, err = site_mod.geocode(q)
            ss.geo_res = res
            if err:
                st.warning(err)
            elif not res:
                st.warning("검색 결과가 없습니다.")
    if ss.get("geo_res"):
        names = [r["name"][:90] for r in ss.geo_res]
        k = st.selectbox("검색 결과", range(len(names)), format_func=lambda i: names[i], key="geo_sel")
        if st.button("이 위치로 지도 이동"):
            r = ss.geo_res[k]
            ss.pick, ss.map_center = (r["lat"], r["lon"]), (r["lat"], r["lon"], 17)
            ss.map_ver = ss.get("map_ver", 0) + 1
            st.rerun()
    lat0, lon0, zoom = ss.map_center
    sat = st.toggle("위성사진 배경 (Esri World Imagery)", value=False, key="map_sat")
    if sat:
        m = folium.Map(location=[lat0, lon0], zoom_start=zoom, control_scale=True, max_zoom=19, attr="Esri World Imagery",
                       tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}")
    else:
        m = folium.Map(location=[lat0, lon0], zoom_start=zoom, control_scale=True, tiles="OpenStreetMap")
    Draw(export=False, draw_options={"polyline": False, "circle": False, "circlemarker": False, "marker": False,
                                     "polygon": {"allowIntersection": False, "showArea": True}, "rectangle": True},
         edit_options={"edit": True, "remove": True}).add_to(m)
    # 마커·저장된 경계·관측소는 별도 레이어로 전달(지도를 다시 만들지 않고 갱신 → 경계를 그리는 도중에도 지도가 유지됨)
    fg = folium.FeatureGroup(name="선택")
    if ss.get("pick"):
        folium.Marker(list(ss.pick), tooltip="선택한 부지", icon=folium.Icon(color="red", icon="home")).add_to(fg)
    if site and site.get("boundary"):
        folium.Polygon(site["boundary"], color="#D32F2F", weight=2, fill=True, fill_opacity=0.15, tooltip="저장된 대지 경계").add_to(fg)
    if site:
        for s in site.get("candidates", [])[:6]:
            used = site.get("station", {}).get("url") == s["url"]
            folium.CircleMarker([s["lat"], s["lon"]], radius=6, color="#1565C0" if used else "#78909C", fill=True,
                                tooltip=f"기상 관측소 {s['name']} ({s['dist_km']:.0f} km)").add_to(fg)
    st.caption("지도를 **클릭**하면 부지 위치가 선택됩니다. 왼쪽 도구(⬠ 다각형 / ▭ 사각형)로 **대지 경계**를 그릴 수 있습니다(다각형은 첫 점을 다시 클릭하면 닫힙니다).")
    out = st_folium(m, height=500, use_container_width=True, key=f"sitemap{ss.get('map_ver', 0)}{int(sat)}", feature_group_to_add=fg,
                    returned_objects=["last_clicked", "all_drawings"])
    boundary = None
    if out:
        dr = [d for d in (out.get("all_drawings") or []) if d.get("geometry", {}).get("type") == "Polygon"]
        if dr:
            ring = dr[-1]["geometry"]["coordinates"][0]
            boundary = [(p[1], p[0]) for p in ring[:-1]]
        lc = out.get("last_clicked")
        if lc and (not ss.get("pick") or abs(ss.pick[0] - lc["lat"]) > 1e-9 or abs(ss.pick[1] - lc["lng"]) > 1e-9) and ss.get("last_click") != (lc["lat"], lc["lng"]):
            ss.last_click = (lc["lat"], lc["lng"])
            ss.pick = (lc["lat"], lc["lng"])
            st.rerun()
    if boundary and len(boundary) >= 3:
        a, p = site_mod.polygon_area_m2(boundary)
        st.info(f"그린 대지 경계: 꼭짓점 {len(boundary)}개, 면적 **{a:,.1f} m²**, 둘레 {p:,.1f} m")
        if not ss.get("pick"):
            ss.pick = (sum(b[0] for b in boundary) / len(boundary), sum(b[1] for b in boundary) / len(boundary))
    c1, c2 = st.columns([2, 1])
    with c1:
        if ss.get("pick"):
            st.write(f"선택 좌표: 위도 **{ss.pick[0]:.5f}**, 경도 **{ss.pick[1]:.5f}**")
        else:
            st.write("아직 선택한 위치가 없습니다.")
    with c2:
        go_ = st.button("📍 이 위치로 부지 조회 (기후·법규 자동 확인)", type="primary", disabled=not ss.get("pick"), use_container_width=True)
    st.caption("조회 시 선택한 좌표가 외부 공개 서비스로 전송됩니다: 행정구역(OpenStreetMap Nominatim), 표고(Open-Meteo), 기상자료(Climate.OneBuilding.Org), "
               "네덜란드 부지는 공식 지적 필지(Kadaster PDOK). 계정·결제는 필요 없습니다. 한국·미국은 공식 필지 자동 조회가 없어 대지 경계를 직접 그리거나 면적을 입력합니다.")
    if go_:
        if boundary and len(boundary) >= 3:
            from shapely.geometry import Point, Polygon
            poly = Polygon([(b[1], b[0]) for b in boundary])
            if not poly.contains(Point(ss.pick[1], ss.pick[0])):
                ss.pick = (poly.representative_point().y, poly.representative_point().x)
        bd = boundary if boundary else (site.get("boundary") if site and abs(site["lat"] - ss.pick[0]) < 1e-6 and abs(site["lon"] - ss.pick[1]) < 1e-6 else None)
        with st.spinner("행정구역·표고·가까운 기상 관측소 조회, 기상자료 확보 중… (10~30초)"):
            s, msgs = site_mod.build_site(ss.pick[0], ss.pick[1], name=None, boundary=bd)
        for x in msgs:
            st.warning(x)
        ss.site_msgs = msgs
        if not s.get("country") and s.get("epw"):
            ss.pending_site = s
        elif _apply_site(inp, s):
            ss.map_center = (s["lat"], s["lon"], 17)
            ss.pop("pending_site", None)
            st.success("부지 조회 완료 — 아래 '부지 정보 요약'을 확인하세요.")
            st.rerun()
        else:
            st.error("부지를 등록하지 못했습니다(국가 또는 기상자료 확인 실패). 인터넷 연결을 확인하거나 '저장된 도시' 탭을 이용하세요.")
    ps = ss.get("pending_site")
    if ps:
        st.warning(f"선택한 위치({ps.get('country_name') or '국가 미확인'})는 법규·요금·단가 DB 지원 국가가 아닙니다. 기후는 실제 위치 값을 쓰고, 법규·요금·단가는 아래에서 고른 국가 기준을 **대체 적용**할 수 있습니다.")
        pc = st.selectbox("대체 적용할 기준 국가", ["US", "KR", "NL"], format_func=lambda x: {"US": "미국 (ASHRAE 기후대 기준 - 권장)", "KR": "대한민국", "NL": "네덜란드"}[x])
        if st.button("대체 기준으로 부지 등록"):
            ps["country"], ps["proxy_country"] = pc, True
            ps["climate_zone"] = {"US": ps.get("ashrae_cz"), "NL": "NL", "KR": site_mod.kr_region_by_latlon(ps["lat"])}[pc]
            ps["region_basis"] = f"지원 국가 아님 → {pc} 기준 대체 적용(사용자 선택)"
            _apply_site(inp, ps)
            ss.pop("pending_site", None)
            st.rerun()


# ====================================================================== 화면 2
def _rot(poly, deg):
    """시계방향 deg 회전(북=+y)."""
    t = math.radians(deg)
    return [(x * math.cos(t) + y * math.sin(t), -x * math.sin(t) + y * math.cos(t)) for x, y in poly]


def model_figure(geo, site=None, mesh=None):
    poly = geo["poly"]
    cx, cy = sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)
    P = _rot([(x - cx, y - cy) for x, y in poly], geo["orientation"])
    M = shapes.mesh3d(P, geo["floors"], geo["h"])
    fig = go.Figure()
    fig.add_trace(go.Mesh3d(x=M["x"], y=M["y"], z=M["z"], i=M["i"], j=M["j"], k=M["k"], color="#90CAF9", opacity=0.75, flatshading=True, name="건물 매스", hoverinfo="skip"))
    for lx, ly, lz in M["lines"]:
        fig.add_trace(go.Scatter3d(x=lx, y=ly, z=lz, mode="lines", line=dict(color="#0D47A1", width=3), showlegend=False, hoverinfo="skip"))
    r = max(geo["L"], geo["W"]) * 0.75
    fig.add_trace(go.Scatter3d(x=[0, 0], y=[r, r * 1.25], z=[0, 0], mode="lines+text", text=["", "N"], textposition="top center",
                               line=dict(color="#D32F2F", width=6), showlegend=False, hoverinfo="skip"))
    if site and site.get("boundary"):
        try:
            bx = site_mod.to_local_xy(site["boundary"])
            from shapely.geometry import Polygon
            c0 = Polygon(bx).centroid
            bx = [(x - c0.x, y - c0.y) for x, y in bx]
            fig.add_trace(go.Scatter3d(x=[p[0] for p in bx] + [bx[0][0]], y=[p[1] for p in bx] + [bx[0][1]], z=[0] * (len(bx) + 1), mode="lines",
                                       line=dict(color="#E53935", width=4), name="대지 경계"))
        except Exception:
            pass
    fig.update_layout(height=430, margin=dict(l=0, r=0, t=0, b=0), scene=dict(aspectmode="data", xaxis_title="동(E) m", yaxis_title="북(N) m", zaxis_title="높이 m"),
                      showlegend=False)
    return fig


def page_model(inp):
    st.header("2. 건물 모델 설정")
    c = country_of(inp)
    if not c:
        st.error("먼저 화면 1에서 프로젝트 위치를 지정하세요.")
        return False
    g, pj = inp["geometry"], inp["project"]
    ui_presets.starter_block(inp)
    c1, c2, c3 = st.columns([1.2, 1, 1])
    with c1:
        uses = list(building.USE_LABELS)
        new_use = st.selectbox("건물 용도 *", uses, index=uses.index(pj["use"]), format_func=building.USE_LABELS.get, key=wkey("use"))
        if new_use != pj["use"]:
            pj["use"] = new_use
            g["floor_height"] = None       # 용도별 기본 층고 다시 제안
        pj["project_type"] = st.radio("신축 / 기존", ["new", "existing"], horizontal=True, index=0 if pj["project_type"] == "new" else 1,
                                      format_func=lambda x: "신축 (New)" if x == "new" else "기존·리모델링 (Existing)", key=wkey("ptype"))
        pj["public"] = st.checkbox("공공 건축물 (Public)", pj.get("public", False), key=wkey("pub"))
    with c2:
        g["gfa"] = st.number_input("연면적 GFA (m²) *", value=float(g["gfa"]), min_value=20.0, step=10.0, key=wkey("gfa"))
        g["floors"] = int(st.number_input("지상 층수 *", value=int(g["floors"] or 1), min_value=1, max_value=120, key=wkey("floors")))
        fh = building.FLOOR_HEIGHT.get(pj["use"], 4.0)
        g["floor_height"] = st.number_input("층고 (m) *", value=float(g.get("floor_height") or fh), min_value=2.2, max_value=20.0, step=0.1, key=wkey("fh") + pj["use"],
                                            help=f"{building.USE_LABELS[pj['use']]} 기본 제안값 {fh} m")
    with c3:
        pj["mode"] = st.radio("해석 방식", ["detailed", "quick"], index=0 if pj.get("mode") == "detailed" else 1, key=wkey("mode"),
                              format_func=lambda x: "정밀 (EnergyPlus 실해석)" if x == "detailed" else "간편 (월간 열수지 추정, 수 초)")
        if pj["use"] in building.RESI_USES:
            v = st.number_input("거주 인원 (명)", value=None if not inp["systems"].get("occupants") else float(inp["systems"]["occupants"]), min_value=1.0, step=1.0,
                                placeholder="비우면 면적 기준 추정", key=wkey("occ"))
            inp["systems"]["occupants"] = v
            if pj["use"] == "residential":
                hv = st.number_input("세대수", value=None if not pj.get("households") else float(pj["households"]), min_value=1.0, step=1.0, placeholder="비우면 추정", key=wkey("hh"))
                pj["households"] = None if hv is None else int(hv)
            else:
                pj["households"] = 1
        else:
            v = st.number_input("상주 인원 (명)", value=None if not inp["systems"].get("occupants") else float(inp["systems"]["occupants"]), min_value=1.0, step=10.0,
                                placeholder="비우면 용도별 재실밀도", key=wkey("occ"))
            inp["systems"]["occupants"] = v
    g["footprint"] = None            # 건축면적 = 연면적 ÷ 층수 (사용자 평면은 이 면적에 맞춰 축척)
    st.subheader("건물 형태")
    left, right = st.columns([1, 1.25])
    with left:
        shp = st.radio("평면 형태", list(shapes.SHAPES), index=list(shapes.SHAPES).index(g.get("shape") or "rect"), format_func=shapes.SHAPES.get,
                       horizontal=True, key=wkey("shape"))
        if shp != g.get("shape"):
            g["shape"] = shp
            if shp != "custom":
                g["footprint_xy"], g["model_source"] = None, None
        if shp != "custom":
            fp = g["gfa"] / g["floors"]
            ar = st.slider("장단변비 (외곽 길이 ÷ 폭)", 1.0, 6.0, float(g.get("aspect_ratio") or 1.5), 0.1, key=wkey("ar"))
            g["aspect_ratio"] = ar
            sp = g.setdefault("shape_params", {})
            if shp == "L":
                sp["notch_x"] = st.slider("잘라낸 모서리 길이 비율", 0.2, 0.8, float(sp.get("notch_x", 0.5)), 0.05, key=wkey("nx"))
                sp["notch_y"] = st.slider("잘라낸 모서리 폭 비율", 0.2, 0.8, float(sp.get("notch_y", 0.5)), 0.05, key=wkey("ny"))
            elif shp == "U":
                sp["court_w"] = st.slider("중정(오목부) 길이 비율", 0.2, 0.7, float(sp.get("court_w", 0.4)), 0.05, key=wkey("cw"))
                sp["court_d"] = st.slider("중정(오목부) 깊이 비율", 0.2, 0.8, float(sp.get("court_d", 0.6)), 0.05, key=wkey("cd"))
            poly = shapes.footprint(shp, fp, ar, sp)
            Lb, Wb = shapes.bbox(poly)
            d1, d2 = st.columns(2)
            nl = d1.number_input("외곽 길이 (m)", value=round(Lb, 2), min_value=1.0, step=0.5, key=wkey("len") + f"{shp}{fp:.1f}{ar:.2f}{sp}")
            nw = d2.number_input("외곽 폭 (m)", value=round(Wb, 2), min_value=1.0, step=0.5, key=wkey("wid") + f"{shp}{fp:.1f}{ar:.2f}{sp}")
            if abs(nl - Lb) > 0.02 or abs(nw - Wb) > 0.02:
                # 길이·폭을 직접 고치면: 장단변비와 층별 면적(→연면적)을 그에 맞춤
                k = abs(shapes._area(poly)) / (Lb * Wb)
                g["aspect_ratio"] = max(nl, nw) / min(nl, nw)
                g["gfa"] = round(nl * nw * k * g["floors"], 1)
                st.rerun()
        else:
            _stl_block(inp)
        g["orientation"] = float(st.slider("건물 방향 (°, 시계방향 회전: 0 = 긴 변이 동서 방향·주 입면 남향)", 0, 345, int(round((g.get("orientation") or 0) / 15) * 15) % 360, 15, key=wkey("ori")))
        ui_presets.pick(inp, "geometry", "wwr", fmt="%.2f", step=0.05, minv=0.02, maxv=0.95)
    with right:
        ci, err = completed(inp)
        if err:
            st.error(f"입력 확인 필요: {err}")
            return False
        geo = building.geometry(ci)
        site = cur_site(inp)
        st.plotly_chart(model_figure(geo, site), use_container_width=True)
        k = st.columns(4)
        k[0].metric("외곽 길이 × 폭", f"{geo['L']:.1f} × {geo['W']:.1f} m")
        k[1].metric("높이", f"{geo['h'] * geo['floors']:.1f} m")
        k[2].metric("건축면적", f"{geo['footprint']:,.1f} m²")
        k[3].metric("체적", f"{geo['volume']:,.0f} m³")
        k = st.columns(4)
        k[0].metric("외벽+창 면적", f"{geo['wall_area'] + geo['win_area']:,.0f} m²")
        k[1].metric("창 면적", f"{geo['win_area']:,.0f} m²")
        k[2].metric("지붕 면적", f"{geo['roof_area']:,.0f} m²")
        k[3].metric("외피면적/연면적", f"{geo['envelope_area'] / geo['gfa']:.2f}")
        zp, _, zmode = shapes.zone_polys(geo["poly"], single=min(geo["L"], geo["W"]) < 2 * shapes.PERIM_DEPTH + 3.0)
        st.caption(f"열해석 구역: 층별 {len(zp)}개 존 ({'외주부(4.57 m)+내주부' if zmode == 'perimeter_core' else '단일 존 — 평면 폭이 좁거나 형상이 복잡'}), "
                   f"대표층(최하·중간·최상) 방식. 창은 각 외벽에 창면적비 {geo['wwr']:.2f}로 균등 배치합니다.")
        if site and site.get("boundary"):
            zn = inp["site"].get("zoning") or {}
            fit = site_mod.fit_check(site["boundary"], geo["poly"], geo["orientation"])
            (st.success if fit["ok"] else st.warning)("대지 경계 안 배치 검토(대지 중심 배치·이격 1 m 단순 가정): " + ("배치 가능" if fit["ok"] else "건물 평면이 대지 경계를 벗어납니다 — 형태·층수 조정 필요"))
            status_table(site_mod.zoning_check(site.get("site_area"), geo["footprint"], geo["gfa"], zn.get("bcr"), zn.get("far")))
        elif inp["geometry"].get("site_area"):  # 대지경계를 그리지 않고 대지면적만 직접 입력한 경우
            zn = inp["site"].get("zoning") or {}
            st.caption("건폐율·용적률 검토 (화면 1에서 직접 입력한 대지면적 기준 — 대지 경계 안 배치 가능 여부는 경계를 그려야 검토됩니다)")
            status_table(site_mod.zoning_check(inp["geometry"]["site_area"], geo["footprint"], geo["gfa"], zn.get("bcr"), zn.get("far")))
    _massing_block(inp, geo, site)
    return True


def _massing_block(inp, geo, site):
    """법규 범위 내 건물 규모 후보(건폐율·용적률 기준) — 착안: 부지 기반 개발 검토 도구(랜드북·TestFit)의 규모 검토."""
    from core import massing
    g = inp["geometry"]
    zn = inp["site"].get("zoning") or {}
    sa = (site or {}).get("site_area") or g.get("site_area")
    with st.expander("📐 법규 범위 내 건물 규모 후보 (건폐율·용적률 기준, 초기 검토용)"):
        if not sa or not zn.get("bcr") or not zn.get("far"):
            st.info("화면 1의 '대지 경계 · 용도지역 · 건폐율/용적률'에서 **대지면적**과 **건폐율·용적률 한도**를 입력하면, 그 범위 안에서 지을 수 있는 규모 후보를 계산합니다.")
            return
        hl = st.number_input("높이 한도 (m, 선택 — 지구단위계획·고도지구 등에서 확인한 값)", value=None, min_value=3.0, step=1.0, placeholder="없으면 비워 두세요", key=wkey("mass_h"))
        L = massing.limits(sa, zn["bcr"], zn["far"], geo["h"], hl)
        c = st.columns(4)
        c[0].metric("대지면적", f"{sa:,.0f} m²")
        c[1].metric("최대 건축면적", f"{L['max_footprint']:,.0f} m²", f"건폐율 {zn['bcr']:g}%", delta_color="off")
        c[2].metric("최대 지상 연면적", f"{L['max_gfa']:,.0f} m²", f"용적률 {zn['far']:g}%", delta_color="off")
        c[3].metric("현재 계획", f"{geo['gfa']:,.0f} m² · {geo['floors']}층", f"용적률 한도의 {geo['gfa'] / L['max_gfa'] * 100:.0f}%", delta_color="off")
        cands = massing.candidates(sa, zn["bcr"], zn["far"], geo["h"], hl, target_gfa=geo["gfa"])
        st.dataframe(pd.DataFrame([{"후보": x["label"], "층수": x["floors"], "건축면적 m²": None if x["footprint"] is None else round(x["footprint"], 1),
                                    "지상 연면적 m²": round(x["gfa"], 1), "높이 m": None if x["height"] is None else round(x["height"], 1),
                                    "건폐율 %": None if x["bcr"] is None else round(x["bcr"], 1), "용적률 %": round(x["far"], 1),
                                    "용적률 활용 %": round(x["far_use"], 0), "비고": ("⚠ " if x.get("infeasible") else "") + x["note"]} for x in cands]),
                     hide_index=True, use_container_width=True)
        ok = [x for x in cands if not x.get("infeasible")]
        if ok:
            a, b = st.columns([3, 1])
            i = a.selectbox("적용할 후보", range(len(ok)), format_func=lambda j: f"{ok[j]['label']} — {ok[j]['gfa']:,.0f} m², {ok[j]['floors']}층", key=wkey("mass_sel"))
            if b.button("이 규모를 건물 모델에 적용", key=wkey("mass_apply"), use_container_width=True):
                g["gfa"], g["floors"], g["footprint"] = round(ok[i]["gfa"], 1), int(ok[i]["floors"]), None
                st.session_state.wver = st.session_state.get("wver", 0) + 1
                st.rerun()
        st.caption(f"층고 {geo['h']:.1f} m 기준. 입력한 한도가 법정 상한이면 실제 조례·지구단위계획 한도는 더 낮을 수 있습니다. "
                   "지하층·주차장 면적 제외, 일조·사선·건축선·이격거리, 주차 대수, 대지 형상에 따른 배치는 반영하지 않습니다 — **건축 가능 규모를 확정하는 계산이 아닙니다.** "
                   "후보를 적용한 뒤 화면 3·4에서 에너지·비용을 비교하세요.")


def _stl_block(inp):
    g = inp["geometry"]
    ss = st.session_state
    st.markdown("**SketchUp 등 3D 모델 불러오기 (STL)**")
    st.caption("SketchUp 무료 웹 버전: 메뉴 ☰ → 내보내기(Export) → STL. (SKP 파일은 Trimble 전용 형식이라 무료 도구로 직접 읽을 수 없어 지원하지 않습니다.) "
               "건물 외형만 남기고 내보내면 가장 정확합니다.")
    up = st.file_uploader("STL 파일", type=["stl"], key=wkey("stl"))
    if up is not None:
        ss.stl_bytes, ss.stl_name = up.getvalue(), up.name
    if not ss.get("stl_bytes"):
        if g.get("footprint_xy"):
            st.info(f"적용된 3D 모델 평면: {g.get('model_source') or '사용자 평면'} (꼭짓점 {len(g['footprint_xy'])}개)")
        else:
            st.warning("STL 파일을 올리면 형상을 분석합니다. 파일이 없으면 직사각형·L·U자형을 선택하세요.")
        return
    u1, u2 = st.columns(2)
    unit = u1.selectbox("모델 단위", ["자동 추정", "mm", "cm", "m", "inch", "ft"], key=wkey("stlu"))
    up_ax = u2.selectbox("위쪽 축", ["z", "y"], format_func=lambda x: "Z-up (SketchUp 기본)" if x == "z" else "Y-up", key=wkey("stla"))
    rep = shapes.analyze_stl(ss.stl_bytes, None if unit == "자동 추정" else unit, up_ax, building.FLOOR_HEIGHT.get(inp["project"]["use"], 3.5))
    for x in rep["checks"]:
        st.write("✔ " + x)
    for x in rep["warnings"]:
        st.warning(x)
    if not rep["ok"]:
        return
    st.dataframe(pd.DataFrame([("외곽 길이 × 폭 × 높이", f"{rep['length']:.2f} × {rep['width']:.2f} × {rep['height']:.2f} m"), ("평면(건축) 면적", f"{rep['footprint_area']:,.1f} m²"),
                               ("체적", f"{rep['volume']:,.1f} m³"), ("외피 면적(전체 표면)", f"{rep['envelope_area']:,.1f} m²"), ("지붕 면적(위를 향한 면)", f"{rep['roof_area']:,.1f} m²"),
                               ("수직 외벽 면적", f"{rep['wall_area']:,.1f} m²"), ("장변 방위(건물 방향)", f"{rep['orientation']:.0f}°"),
                               ("체적 ÷ (평면×높이)", f"{rep['prism_ratio'] * 100:.0f}%")], columns=["분석 항목", "값"]), hide_index=True, use_container_width=True)
    st.caption("STL에 없는 정보(직접 입력·기본값으로 보완): " + ", ".join(rep["not_in_stl"]))
    if rep.get("mesh"):
        with st.expander("불러온 3D 모델 원형 보기"):
            mm = rep["mesh"]
            fig = go.Figure(go.Mesh3d(x=mm["x"], y=mm["y"], z=mm["z"], i=mm["i"], j=mm["j"], k=mm["k"], color="#FFCC80", opacity=0.9, flatshading=True))
            fig.update_layout(height=320, margin=dict(l=0, r=0, t=0, b=0), scene=dict(aspectmode="data"))
            st.plotly_chart(fig, use_container_width=True)
    f1, f2 = st.columns(2)
    nf = int(f1.number_input("층수 (모델 높이 기준 추정값)", value=int(rep["floors_est"]), min_value=1, max_value=120, key=wkey("stlf")))
    f2.metric("층고", f"{rep['height'] / nf:.2f} m")
    if st.button("✅ 이 형상을 건물 모델로 적용", type="primary"):
        fh = rep["height"] / nf
        gfa = rep["volume"] / fh
        g.update(shape="custom", footprint_xy=rep["footprint_xy"], floors=nf, floor_height=round(fh, 3), gfa=round(gfa, 1), footprint=round(gfa / nf, 2),
                 orientation=float(round(rep["orientation"] / 15) * 15 % 360), aspect_ratio=round(rep["aspect"], 2), model_source=ss.get("stl_name"))
        ss.wver = ss.get("wver", 0) + 1
        st.success("적용했습니다. 연면적은 체적÷층고로 추정했습니다(위 입력란에서 수정 가능).")
        st.rerun()
