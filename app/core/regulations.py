"""법적 의무사항 검토 (자발적 인증과 구분)."""
import numpy as np

from . import db

GRADE_ORDER = ["1+++", "1++", "1+", "1", "2", "3", "4", "5", "6", "7"]


def beng_limits(use, inp=None):
    """BENG 1·2·3 한도(형태계수 Als/Ag 반영). 요건이 없는 사용기능(industrie·overige)은 None."""
    lim = db.load("regulations.json")["NL"]["BENG"]["limits"].get(use)
    if not lim:
        return None
    x = None
    if inp is not None:
        g = inp["geometry"]
        try:
            fp = g.get("footprint") or g["gfa"] / g["floors"]
            from . import shapes
            poly = shapes.footprint(g.get("shape") or "rect", fp, g.get("aspect_ratio") or 1.5, g.get("shape_params"), g.get("footprint_xy"))
            per = sum(e[2] for e in shapes.edges(poly))
            x = (per * g["floors"] * (g.get("floor_height") or 3.5) + 2 * fp) / g["gfa"]     # Als/Ag 근사: 외피면적(바닥 포함)/연면적
        except Exception:
            x = None
    b1 = lim["BENG1"]
    if x is not None and lim.get("thr") is not None and x > lim["thr"]:
        if lim.get("thr2") and x > lim["thr2"]:
            b1 = lim["base2"] + lim["slope2"] * (x - lim["thr2"])
        else:
            b1 = lim.get("slope_base", lim["BENG1"]) + lim["slope"] * (x - lim.get("slope_from", lim["thr"]))
    return {"BENG1": round(b1, 1), "BENG2": lim["BENG2"], "BENG3": lim["BENG3"], "function": lim["function"], "als_ag": x}


def zeb_required(inp):
    if inp["project"]["country"] != "KR" or inp["project"]["project_type"] != "new":
        return None
    gfa = inp["geometry"]["gfa"]
    pub = inp["project"].get("public")
    use = inp["project"]["use"]
    if pub and gfa >= 500:
        return {"grade": 5, "who": "공공 건축물 연면적 500m² 이상"}
    if (not pub) and gfa >= 1000 and use not in ("residential", "house"):
        return {"grade": 5, "who": "민간 건축물 연면적 1,000m² 이상"}
    return None


def legal_mask(G, inp):
    """법규 충족 조합(True). 반환: (mask, 적용 규정 설명 목록)."""
    M = G.M
    c = inp["project"]["country"]
    use = inp["project"]["use"]
    mask = np.ones(G.n, bool)
    rules = []
    if c == "KR":
        z = zeb_required(inp)
        if z:
            req = db.load("regulations.json")["KR"]["ZEB"]["grade_selfsufficiency"][str(z["grade"])]
            g_ok = np.array([GRADE_ORDER.index(g) <= 1 if g in GRADE_ORDER else False for g in M["kr_grade"]])
            m = (M["zeb_ratio"] >= req) & g_ok & (M["bems"] > 0)
            rules.append(f"ZEB {z['grade']}등급 의무({z['who']}): 에너지자립률 ≥{req}%, 에너지효율 1++ 이상, BEMS/원격검침")
            if use == "datacenter":
                rules.append("※ 데이터센터는 IT부하 특성상 ZEB 기준 적용 시 별도 검토 필요 → 본 분석은 ZEB 제약을 참고로만 표시")
            else:
                mask &= m
    elif c == "NL" and inp["project"]["project_type"] == "new":
        lim = beng_limits(use, inp)
        if lim:
            m = (M["beng1"] <= lim["BENG1"]) & (M["beng2"] <= lim["BENG2"]) & (M["beng3"] >= lim["BENG3"])
            rules.append(f"BENG 의무({lim['function']}): BENG1 ≤ {lim['BENG1']:g}, BENG2 ≤ {lim['BENG2']} kWh/m²·년, BENG3 ≥ {lim['BENG3']}% (NTA 8800 근사)")
            mask &= m
        else:
            rules.append("BENG: 해당 사용기능(industriefunctie·overige gebruiksfunctie)은 BENG 요건 없음 - 제약 미적용")
    elif c == "US":
        rules.append("에너지코드(ASHRAE 90.1/IECC): 기준설계를 코드 수준으로 가정 - 별도 제약 없음")
    if not mask.any():
        rules.append("⚠ 현재 설계개선 범위 내에서 법규를 만족하는 조합이 없어 법규 제약을 해제하고 분석함 - 추가 조치 필요")
        mask = np.ones(G.n, bool)
    return mask, rules


def check(inp, metrics, label):
    """설계안 1개에 대한 법규 항목별 판정 표."""
    c = inp["project"]["country"]
    use = inp["project"]["use"]
    R = db.load("regulations.json")
    rows = []
    if c == "KR":
        z = zeb_required(inp)
        req = R["KR"]["ZEB"]["grade_selfsufficiency"]["5"]
        okg = metrics["kr_grade"] in ("1+++", "1++")
        rows.append({"구분": "법적 의무", "항목": "건축물 에너지효율등급(1차에너지, 근사)", "값": f"{metrics['kr_primary']:.0f} kWh/m²·년 → {metrics['kr_grade']}등급",
                     "기준": "ZEB 의무 시 1++ 이상" if z else "의무대상 아님(공공 등 일부)", "판정": ("충족" if okg else "미충족") if z else "참고"})
        rows.append({"구분": "법적 의무", "항목": "에너지자립률 (ZEB)", "값": f"{metrics['zeb_ratio']:.1f}% (ZEB {metrics['zeb'] or '-'}등급)",
                     "기준": f"≥{req}% (ZEB 5등급)" if z else "의무대상 아님", "판정": ("충족" if metrics["zeb_ratio"] >= req else "미충족") if z else "참고"})
        rows.append({"구분": "법적 의무", "항목": "BEMS/원격검침", "값": "설치" if metrics["bems"] else "미설치",
                     "기준": "ZEB 인증 요건" if z else "-", "판정": ("충족" if metrics["bems"] else "미충족") if z else "참고"})
        rows.append({"구분": "법적 의무", "항목": "에너지절약계획서", "값": "-", "기준": "연면적 500m² 이상 제출", "판정": "별도 검토(EPI 미산정)"})
        if inp["project"].get("public") and inp["geometry"]["gfa"] >= 3000:
            rows.append({"구분": "법적 의무", "항목": "공공건축물 녹색건축 인증", "값": "-", "기준": R["KR"]["GSEED_PUBLIC"]["label"], "판정": "의무(검토 필요)"})
    elif c == "NL":
        lim = beng_limits(use, inp)
        for k, unit, op in (("beng1", "kWh/m²·년", "≤"), ("beng2", "kWh/m²·년", "≤"), ("beng3", "%", "≥")):
            v = metrics[k]
            if not lim:
                rows.append({"구분": "법적 의무", "항목": f"{k.upper()} (NTA 8800 근사)", "값": f"{v:.1f} {unit}", "기준": "해당 사용기능 요건 없음", "판정": "참고"})
                continue
            L = lim[k.upper()]
            ok = v <= L if op == "≤" else v >= L
            rows.append({"구분": "법적 의무", "항목": f"{k.upper()} (NTA 8800 근사, {lim['function']})", "값": f"{v:.1f} {unit}", "기준": f"{op} {L:g}",
                         "판정": "충족" if ok else "미충족"})
        mp = R["NL"]["MPG"]
        lim_m = mp["limits"].get(use)
        val = mp["baseline_estimate"].get(use, 0.75) * (1 - (mp["low_carbon_reduction"] if metrics.get("low_carbon_mat") else 0))
        rows.append({"구분": "법적 의무", "항목": "MPG (자재 환경성능, 추정)", "값": f"{val:.2f} €/m²·년",
                     "기준": f"≤ {lim_m}" if lim_m else "해당 기준 없음", "판정": ("충족(추정)" if (lim_m is None or val <= lim_m) else "미충족(추정)")})
        if inp["project"]["project_type"] == "existing" and use == "office":
            rows.append({"구분": "법적 의무", "항목": "업무시설 에너지라벨 C", "값": "-", "기준": "기존 업무시설 ≥100m²", "판정": "별도 검토"})
    else:
        rows.append({"구분": "법적 의무", "항목": "에너지코드", "값": "-", "기준": R["US"]["CODE"]["label"], "판정": "별도 검토"})
        rows.append({"구분": "인센티브", "항목": "179D 세액공제", "값": "-", "기준": R["US"]["INCENTIVES"]["179D"], "판정": "기본 미반영"})
        rows.append({"구분": "인센티브", "항목": "48E 투자세액공제", "값": "-", "기준": R["US"]["INCENTIVES"]["48E"], "판정": "기본 미반영"})
    for r in rows:
        r["설계안"] = label
    return rows
