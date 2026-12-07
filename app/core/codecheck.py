"""지역별 건축·에너지 법규 사전 검토(설계 초기 검토용 - 인허가 판단을 확정하지 않음).

각 항목 판정: '기준 충족' / '기준 미충족' / '정보 부족으로 확인 불가' / '추가 검토 필요'
"""
from . import db, regulations, site as site_mod

OK, NG, NA, RV = "기준 충족", "기준 미충족", "정보 부족으로 확인 불가", "추가 검토 필요"
ENV_LABEL = {"wall_u": "외벽 열관류율", "roof_u": "지붕 열관류율", "floor_u": "최하층 바닥 열관류율", "win_u": "창호 열관류율"}


def applicable_codes(country, use, site=None):
    """적용 가능한 법규·기준 목록 [{법규, 내용, 적용 버전·시행일, 출처, 상태}]."""
    R = db.load("regulations.json")
    rows = []
    if country == "KR":
        e = R["KR"]["ENVELOPE"]
        rows += [
            {"법규·기준": "건축법 / 건축물의 설비기준 등에 관한 규칙 제21조", "내용": "건축물의 열손실방지(부위별 열관류율)", "적용 버전·시행일": "현행", "출처": "국가법령정보센터 law.go.kr", "상태": "공식(요약)"},
            {"법규·기준": "건축물의 에너지절약설계기준 [별표1]", "내용": "지역(중부1·중부2·남부·제주)별 부위별 열관류율 상한, 연면적 500 m² 이상 에너지절약계획서", "적용 버전·시행일": "국토교통부 고시(제2024-421호 2024.8.8 시행, 2025.12 개정본 수치 확인)", "출처": e["source"], "상태": e["status"]},
            {"법규·기준": "녹색건축물 조성 지원법 / 제로에너지건축물 인증", "내용": R["KR"]["ZEB"]["requirements"] + " · 공공 500 m²↑, 민간 1,000 m²↑(2025~), 공동주택 30세대↑ ZEB 5등급 수준", "적용 버전·시행일": "2025.1.1 민간 확대", "출처": R["KR"]["ZEB"]["source"], "상태": R["KR"]["ZEB"]["status"]},
            {"법규·기준": "건축물 에너지효율등급 인증", "내용": "1차에너지소요량 등급(1+++~7)", "적용 버전·시행일": "현행", "출처": R["KR"]["EFF_GRADE"]["source"], "상태": R["KR"]["EFF_GRADE"]["status"]},
            {"법규·기준": "국토의 계획 및 이용에 관한 법률 시행령 제84조·제85조", "내용": "용도지역별 건폐율·용적률 상한(조례로 강화)", "적용 버전·시행일": "현행", "출처": R["KR"]["ZONING"]["source"], "상태": R["KR"]["ZONING"]["status"]}]
        if use in ("residential",):
            rows.append({"법규·기준": "에너지절약형 친환경주택의 건설기준(30세대 이상 공동주택)", "내용": "1차에너지 절감 설계 의무", "적용 버전·시행일": "현행", "출처": "주택건설기준 등에 관한 규정 제64조", "상태": "추가 검토 필요(미구현)"})
    elif country == "US":
        st = (site or {}).get("us_state")
        sc = R["US"].get("STATE_CODES", {}).get("states", {}).get(st or "", None)
        resi = use in ("house", "residential")
        if sc:
            rows.append({"법규·기준": f"{sc['name']} 주 에너지코드 ({'주거' if resi else '상업'})", "내용": sc["residential"] if resi else sc["commercial"],
                         "적용 버전·시행일": "ICC 채택 현황표(2026.4) 기준", "출처": R["US"]["STATE_CODES"]["source"], "상태": R["US"]["STATE_CODES"]["status"]})
        else:
            rows.append({"법규·기준": "주(State) 에너지코드", "내용": "주를 확인하지 못함 - 지도에서 부지를 선택하면 주별 채택 판을 표시", "적용 버전·시행일": "-", "출처": R["US"]["CODE"]["source"], "상태": "정보 부족"})
        rows += [
            {"법규·기준": "ASHRAE Standard 90.1 (상업) / IECC (주거·상업)", "내용": "기후대별 외피·설비·조명 처방기준 또는 성능경로(Appendix G)", "적용 버전·시행일": "주·지자체 채택 판에 따름", "출처": "ASHRAE / ICC", "상태": "프로그램 기준설계는 90.1-2019~2022·IECC 2021 수준 근사"},
            {"법규·기준": "지자체 건물성능기준(BPS)·상향 코드(stretch code)", "내용": R["US"]["BPS"]["label"], "적용 버전·시행일": "지자체별", "출처": "지자체", "상태": "추가 검토 필요"}]
    elif country == "NL":
        b = R["NL"]["BENG"]
        rows += [
            {"법규·기준": "Besluit bouwwerken leefomgeving (Bbl) / Omgevingswet", "내용": "신축 최소 열저항 Rc 외벽 4.7·지붕 6.3·바닥 3.7 m²K/W, 창 U ≤ 1.65", "적용 버전·시행일": "2024.1.1 시행(종전 Bouwbesluit 2012 승계)", "출처": R["NL"]["ENVELOPE"]["source"], "상태": R["NL"]["ENVELOPE"]["status"]},
            {"법규·기준": "BENG 1·2·3 (Bbl tabel 4.148A, NTA 8800 계산)", "내용": "사용기능별 에너지수요·1차 화석에너지·재생에너지 비율", "적용 버전·시행일": "2021.1.1 시행", "출처": b["source"], "상태": b["status"]},
            {"법규·기준": "MPG (Milieuprestatie Gebouwen)", "내용": "자재 환경성능 한도: 주거 0.8, 업무 1.0 €/m²·년", "적용 버전·시행일": "현행", "출처": R["NL"]["MPG"]["source"], "상태": R["NL"]["MPG"]["status"]},
            {"법규·기준": "Omgevingsplan (지자체 토지이용계획)", "내용": "건축 가능 범위·높이·용도", "적용 버전·시행일": "지자체별", "출처": "omgevingswet.overheid.nl (Regels op de kaart)", "상태": "추가 검토 필요(자동 조회 미구현)"}]
    return rows


def envelope_limits(country, use, cz):
    R = db.load("regulations.json")
    if country == "KR":
        t = R["KR"]["ENVELOPE"]["apartment" if use == "residential" else "non_apartment"]
        if cz not in t["wall_u"]:
            return None, "지역 구분 미확인"
        fl = "floor_u_heated" if use in ("house", "residential") else "floor_u"
        return {"wall_u": t["wall_u"][cz], "roof_u": t["roof_u"][cz], "floor_u": t[fl][cz], "win_u": t["win_u"][cz]}, \
            f"에너지절약설계기준 [별표1] {cz}지역 ({'공동주택' if use == 'residential' else '공동주택 외'})"
    if country == "NL":
        e = R["NL"]["ENVELOPE"]
        return {k: e[k] for k in ENV_LABEL}, "Bbl 신축 최소 열저항(Rc)·창 U"
    if country == "US":
        d = db.load("defaults.json")
        from .building import zone_lookup
        tbl = d["baselines_resi"]["US"]["envelope_by_zone"] if use in ("house", "residential") else d["baselines"]["US"]["envelope_by_zone"]
        z = zone_lookup(tbl, cz)
        return {k: z[k] for k in ENV_LABEL}, ("IECC 2021 R402.1.2" if use in ("house", "residential") else "ASHRAE 90.1 Table 5.5") + f" 기후대 {cz} 처방값(근사)"
    return None, "지원 국가 아님"


def check(inp, res, site=None, zoning=None):
    """설계안 1개의 항목별 법규 검토 표. inp: complete_inputs 결과, res: design.simulate 결과, zoning: {'name','bcr','far'}"""
    c, use = inp["project"]["country"], inp["project"]["use"]
    cz = inp["project"].get("climate_zone")
    rows = []
    lim, basis = envelope_limits(c, use, cz)
    k = res["key"]
    for key, lab in ENV_LABEL.items():
        if not lim:
            rows.append({"분야": "외피", "항목": lab, "설계값": f"{k[key]:.3f} W/m²K", "기준": "-", "판정": NA, "근거": basis})
            continue
        ok = k[key] <= lim[key] + 1e-9
        st = (OK if ok else NG) if c != "US" else (OK if ok else RV)
        note = basis + (" - 미국은 처방값 초과 시에도 성능경로(trade-off)로 충족 가능" if (c == "US" and not ok) else "")
        rows.append({"분야": "외피", "항목": lab, "설계값": f"{k[key]:.3f} W/m²K", "기준": f"≤ {lim[key]:.3f}", "판정": st, "근거": note})
    # 에너지 성능(국가별)
    for r in res.get("regs", []):
        j = r["판정"]
        st = OK if j.startswith("충족") else NG if j.startswith("미충족") else RV if ("검토" in j or "의무" in j) else None
        if st is None:
            continue
        rows.append({"분야": "에너지 성능", "항목": r["항목"], "설계값": r["값"], "기준": r["기준"], "판정": st,
                     "근거": "프로그램 근사 계산(공식 인증 계산 아님)" + (" · 추정" if "추정" in j else "")})
    if c == "KR":
        z = regulations.zeb_required(inp)
        if not z:
            rows.append({"분야": "에너지 성능", "항목": "제로에너지건축물(ZEB) 인증 의무", "설계값": f"연면적 {inp['geometry']['gfa']:,.0f} m²", "기준": "공공 500 m²↑ / 민간 1,000 m²↑ / 공동주택 30세대↑",
                         "판정": RV if (use == "residential" and (inp["project"].get("households") or 0) >= 30) else OK,
                         "근거": "의무 대상 아님(규모 기준)" if not (use == "residential" and (inp["project"].get("households") or 0) >= 30) else "30세대 이상 공동주택: ZEB 5등급 수준 설계 의무 - 별도 검토"})
        rows.append({"분야": "에너지 성능", "항목": "에너지절약계획서(EPI) 제출", "설계값": f"연면적 {inp['geometry']['gfa']:,.0f} m²", "기준": "연면적 합계 500 m² 이상",
                     "판정": OK if inp["geometry"]["gfa"] < 500 else RV, "근거": "제출 대상 아님" if inp["geometry"]["gfa"] < 500 else "제출 대상 - EPI 점수는 프로그램에서 산정하지 않음"})
    if c == "US":
        st_ = (site or {}).get("us_state")
        rows.append({"분야": "에너지 성능", "항목": "주 채택 에너지코드 판(version) 적합", "설계값": st_ or "-", "기준": "주·지자체 채택 판",
                     "판정": RV if st_ else NA, "근거": "기준설계는 90.1/IECC 최신 판 수준 근사 - 실제 채택 판·개정 조항은 AHJ 확인"})
    # 환기
    oa = k["oa_lps_person"], k["oa_lps_m2"]
    prof = db.load("defaults.json")["use_profiles"][use]
    ok = oa[0] >= prof["oa_lps_person"] - 1e-9 and oa[1] >= prof["oa_lps_m2"] - 1e-9
    rows.append({"분야": "환기", "항목": "최소 외기 도입량", "설계값": f"{oa[0]:.1f} L/s·인 + {oa[1]:.2f} L/s·m²", "기준": f"≥ {prof['oa_lps_person']:.1f} L/s·인 + {prof['oa_lps_m2']:.2f} L/s·m²",
                 "판정": OK if ok else NG, "근거": prof["source"][:70]})
    # 부지
    g = inp["geometry"]
    zn = zoning or {}
    sa = g.get("site_area") if (site or {}).get("site_area") or not any(a["항목"].startswith("대지면적") for a in inp.get("_assumptions", [])) else None
    for r in site_mod.zoning_check(sa, g["footprint"], g["gfa"], zn.get("bcr"), zn.get("far")):
        rows.append({"분야": "부지·규모", "항목": r["항목"], "설계값": r["값"], "기준": r["기준"], "판정": r["판정"], "근거": (zn.get("name") or "용도지역 미지정") + " · " + r["비고"]})
    rows.append({"분야": "부지·규모", "항목": "법정 대지경계·용도지역·건축선·높이제한·일조권", "설계값": "-", "기준": "토지이용계획확인서 / zoning ordinance / omgevingsplan",
                 "판정": RV, "근거": "지도 좌표만으로 확정 불가 - 공식 공간정보(토지이음, 지자체 GIS 등) 확인 필요"})
    return rows


def summary(rows):
    out = {OK: 0, NG: 0, NA: 0, RV: 0}
    for r in rows:
        out[r["판정"]] = out.get(r["판정"], 0) + 1
    return out
