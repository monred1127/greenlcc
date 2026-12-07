"""부지 조회: 주소 검색·역지오코딩(OpenStreetMap Nominatim), 표고(Open-Meteo/OpenTopoData DEM), 가까운 기상 관측소와
EPW 확보(Climate.OneBuilding.Org), 지역 구분(한국 에너지절약설계기준 지역, 미국 주·ASHRAE 기후대, 네덜란드),
대지경계 면적·건폐율/용적률 검토, 주변 건물(OSM Overpass).

※ 외부 서비스로 전송되는 정보는 '선택한 좌표 또는 검색한 주소'뿐이다. 인터넷이 없으면 저장된 도시 목록으로 대체된다.
※ 지도 좌표만으로 법적 필지 경계·용도지역·인허가 가능 여부를 확정하지 않는다(공식 자료 확인 필요로 표시).
"""
import hashlib
import io
import math
import os
import time
import zipfile

from . import db, sitedb

UA = {"User-Agent": "GreenLCC/2.0 (local building early-design tool)"}
SUPPORTED = {"kr": "KR", "us": "US", "nl": "NL"}
_last_nominatim = [0.0]


def _get(url, params=None, timeout=20, headers=None):
    import requests
    return requests.get(url, params=params, headers=dict(UA, **(headers or {})), timeout=timeout)


def _post(url, data, timeout=20):
    import requests
    return requests.post(url, data=data, headers=UA, timeout=timeout)


# OpenStreetMap Overpass 공개 서버(무료·로그인 없음). 한 곳이 과부하이면 다음 서버로 넘어간다. 전송 정보: 좌표와 반경뿐.
OVERPASS_URLS = ["https://overpass-api.de/api/interpreter",            # 독일 FOSSGIS 운영(기본)
                 "https://overpass.openstreetmap.fr/api/interpreter",  # OpenStreetMap France 운영
                 "https://overpass.private.coffee/api/interpreter"]    # Private.coffee(비영리) 운영
_overpass_ok = [None]


def _nominatim(path, params):
    wait = 1.1 - (time.time() - _last_nominatim[0])      # 이용정책: 초당 1회 이하
    if wait > 0:
        time.sleep(wait)
    _last_nominatim[0] = time.time()
    r = _get("https://nominatim.openstreetmap.org/" + path, dict(params, format="jsonv2", **{"accept-language": "ko,en"}))
    r.raise_for_status()
    return r.json()


def geocode(query, limit=5):
    """주소·지명 검색 → [{name, lat, lon}]"""
    try:
        res = _nominatim("search", {"q": query, "limit": limit, "addressdetails": 1})
        return [{"name": x.get("display_name", ""), "lat": float(x["lat"]), "lon": float(x["lon"]),
                 "address": x.get("address", {})} for x in res], None
    except Exception as e:
        return [], f"주소 검색 실패(인터넷 연결 확인): {e!r}"


def reverse(lat, lon):
    try:
        x = _nominatim("reverse", {"lat": lat, "lon": lon, "zoom": 16, "addressdetails": 1})
        return {"name": x.get("display_name", ""), "address": x.get("address", {})}, None
    except Exception as e:
        return {"name": "", "address": {}}, f"행정구역 조회 실패(인터넷 연결 확인): {e!r}"


def elevation(lat, lon):
    """표고(m)와 출처. DEM 격자값이므로 '추정'."""
    try:
        r = _get("https://api.open-meteo.com/v1/elevation", {"latitude": round(lat, 5), "longitude": round(lon, 5)}, timeout=12)
        v = r.json()["elevation"][0]
        return float(v), "Open-Meteo Elevation API (Copernicus DEM GLO-90, 약 90 m 격자) - 추정"
    except Exception:
        pass
    try:
        r = _get("https://api.opentopodata.org/v1/srtm90m", {"locations": f"{lat:.5f},{lon:.5f}"}, timeout=12)
        v = r.json()["results"][0]["elevation"]
        return float(v), "OpenTopoData SRTM 90m - 추정"
    except Exception:
        return None, "표고 조회 실패 - 직접 입력 필요"


# ------------------------------------------------------------------ 지역 구분
KR_C1_GG = ["연천", "포천", "가평", "남양주", "의정부", "양주", "동두천", "파주"]
KR_GW_C2 = ["고성", "속초", "양양", "강릉", "동해", "삼척"]
KR_GB_S = ["울진", "영덕", "포항", "경주", "청도", "경산"]


def kr_region(address):
    """건축물의 에너지절약설계기준 [별표1] 비고의 지역 구분(중부1/중부2/남부/제주). 반환: (지역, 근거)."""
    vals = [str(v) for k, v in (address or {}).items() if k not in ("country", "country_code", "postcode", "road", "house_number")]
    t = " ".join(vals)
    has = lambda names: next((n for n in names if n in t), None)
    if "제주" in t:
        return "제주", "제주특별자치도"
    if "강원" in t:
        n = has(KR_GW_C2)
        return ("중부2", f"강원특별자치도({n})") if n else ("중부1", "강원특별자치도(영동 6개 시·군 제외)")
    if "경기" in t:
        n = has(KR_C1_GG)
        return ("중부1", f"경기도({n})") if n else ("중부2", "경기도(북부 8개 시·군 제외)")
    if "충청북도" in t or "충북" in t:
        return ("중부1", "충청북도(제천)") if "제천" in t else ("중부2", "충청북도(제천 제외)")
    if "경상북도" in t or "경북" in t:
        if has(["봉화", "청송"]):
            return "중부1", "경상북도(봉화·청송)"
        n = has(KR_GB_S)
        return ("남부", f"경상북도({n})") if n else ("중부2", "경상북도")
    if "경상남도" in t or "경남" in t:
        n = has(["거창", "함양"])
        return ("중부2", f"경상남도({n})") if n else ("남부", "경상남도")
    if "대구" in t:
        return ("중부2", "대구광역시(군위)") if "군위" in t else ("남부", "대구광역시")
    if has(["부산", "울산", "광주광역시", "전라남도", "전남"]):
        return "남부", has(["부산", "울산", "광주광역시", "전라남도", "전남"])
    if has(["서울", "인천", "대전", "세종", "충청남도", "충남", "전북", "전라북도"]):
        return "중부2", has(["서울", "인천", "대전", "세종", "충청남도", "충남", "전북", "전라북도"])
    return None, "행정구역을 판별하지 못함 - 지역 직접 선택 필요"


def kr_region_by_latlon(lat):
    """행정구역 조회 실패 시 위도 기반 대략 추정(추정)."""
    if lat < 34.0:
        return "제주"
    return "남부" if lat < 35.9 else ("중부2" if lat < 37.75 else "중부1")


US_STATES = {"Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO", "Connecticut": "CT",
             "Delaware": "DE", "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL",
             "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
             "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT",
             "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
             "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
             "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT",
             "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY"}


def us_state(address):
    iso = (address or {}).get("ISO3166-2-lvl4", "")
    if iso.startswith("US-"):
        return iso[3:]
    return US_STATES.get((address or {}).get("state", ""))


def admin_summary(address, country):
    a = address or {}
    parts = [a.get(k) for k in ("state", "province", "region", "city", "county", "municipality", "town", "city_district",
                                "borough", "suburb", "village", "quarter", "neighbourhood")]
    seen, out = set(), []
    for p in parts:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return " ".join(out[:5])


# ------------------------------------------------------------------ 기상 관측소·EPW
def rank_stations(lat, lon, elev, n=6):
    """가까운 관측소를 거리·표고차·자료기간으로 평가해 정렬. score 낮을수록 대표성 우수(경험적 가중: 표고차 100 m ≈ 15 km)."""
    sts = sitedb.nearest_stations(lat, lon, n=12)
    for s in sts:
        de = 0.0 if elev is None else abs(elev - s["elev"])
        old = 0.0 if sitedb._period_rank(s["period"]) >= 2021 else 15.0
        s["elev_diff"] = None if elev is None else elev - s["elev"]
        s["score"] = s["dist_km"] + de * 0.15 + old
        s["recent"] = old == 0.0
    return sorted(sts, key=lambda s: s["score"])[:n]


def epw_filename(st):
    return st["url"].rsplit("/", 1)[-1].replace(".zip", ".epw")


def ensure_epw(st):
    """관측소 EPW를 내려받아 data/weather에 저장(이미 있으면 재사용). 반환: (파일명, 오류)."""
    fn = epw_filename(st)
    dst = os.path.join(db.WEATHER_DIR, fn)
    if os.path.exists(dst) and os.path.getsize(dst) > 100000:
        return fn, None
    try:
        r = _get(st["url"], timeout=90)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        epw = next((m for m in z.namelist() if m.lower().endswith(".epw")), None)
        if not epw:
            return None, "압축파일에 EPW가 없습니다."
        with open(dst, "wb") as f:
            f.write(z.read(epw))
        stat = next((m for m in z.namelist() if m.lower().endswith(".stat")), None)
        if stat:
            with open(dst[:-4] + ".stat", "wb") as f:
                f.write(z.read(stat))
        return fn, None
    except Exception as e:
        return None, f"기상데이터 내려받기 실패(인터넷 연결 확인): {e!r}"


def has_ashrae(st):
    """관측소 EPW에 ASHRAE Handbook 설계조건(극한기온 포함)이 수록되어 있는지. EPW를 내려받아 확인하고 결과를 DB에 기억한다.
    반환: True / False / None(확인 실패)"""
    from . import climate
    key = "dc:" + st["url"]
    with sitedb.conn() as c:
        r = c.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    if r:
        return r["v"] == "1"
    fn, err = ensure_epw(st)
    if err:
        return None
    dc = climate.parse_design_conditions(os.path.join(db.WEATHER_DIR, fn))
    ok = bool(dc["available"] and dc["extremes"].get("db_min_n50") is not None)
    with sitedb.conn() as c:
        c.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, "1" if ok else "0"))
    return ok


def pick_ashrae_station(cands, max_try=5):
    """대표성 점수 순으로 ASHRAE 설계조건이 수록된 첫 관측소를 고른다(없으면 1순위). 각 후보에 'ashrae' 표시."""
    chosen = None
    for i, s in enumerate(cands):
        if i >= max_try and chosen is not None:
            break
        if i >= max_try + 2:
            break
        s["ashrae"] = has_ashrae(s)
        if s["ashrae"] and chosen is None:
            chosen = s
            break
    return chosen or (cands[0] if cands else None)


def stat_climate_zone(epw_fn):
    """OneBuilding .stat 파일의 ASHRAE Standard 169 기후대(있으면)."""
    p = os.path.join(db.WEATHER_DIR, epw_fn[:-4] + ".stat")
    if not os.path.exists(p):
        return None
    import re
    best = None
    for line in open(p, encoding="latin-1"):
        m = re.search(r'Climate type "([0-8][ABC]?)" \(ASHRAE Standard[s]? ([^)]*)\)', line)
        if m:
            if "169" in m.group(2):
                best = m.group(1)          # 최신(169-2013/2020) 우선
            elif not best:
                best = m.group(1)
    return best


def local_station_for_file(fn):
    """이미 보유한 EPW 파일명과 일치하는 관측소 레코드."""
    with sitedb.conn() as c:
        r = c.execute("SELECT * FROM stations WHERE url LIKE ?", ("%/" + fn[:-4] + ".zip",)).fetchone()
    return dict(r) if r else None


# ------------------------------------------------------------------ 대지 경계
def polygon_area_m2(latlon):
    """[(lat, lon), ...] 다각형 면적(m², WGS84 타원체 측지 계산)과 둘레(m)."""
    from pyproj import Geod
    g = Geod(ellps="WGS84")
    lats, lons = [p[0] for p in latlon], [p[1] for p in latlon]
    area, perim = g.polygon_area_perimeter(lons, lats)
    return abs(area), perim


def to_local_xy(latlon, origin=None):
    """위경도 다각형 → 부지 중심 기준 지역 평면좌표(m, x=동, y=북)."""
    lat0 = origin[0] if origin else sum(p[0] for p in latlon) / len(latlon)
    lon0 = origin[1] if origin else sum(p[1] for p in latlon) / len(latlon)
    kx = 111320.0 * math.cos(math.radians(lat0))
    return [((p[1] - lon0) * kx, (p[0] - lat0) * 110540.0) for p in latlon]


def fit_check(boundary_latlon, footprint_xy, orientation_deg, setback=1.0):
    """건물 평면(지역좌표, 장변=x축)을 대지 중심에 방위각만큼 돌려 놓았을 때 대지경계(이격 setback m) 안에 들어가는지 단순 검토."""
    from shapely import affinity
    from shapely.geometry import Polygon
    site = Polygon(to_local_xy(boundary_latlon)).buffer(0)
    inner = site.buffer(-setback)
    fp = Polygon(footprint_xy)
    fp = affinity.translate(fp, -fp.centroid.x, -fp.centroid.y)
    best = None
    c = (inner if not inner.is_empty else site).representative_point()
    cands = [site.centroid, c]
    for ang in (orientation_deg, orientation_deg + 90):
        for p in cands:
            q = affinity.translate(affinity.rotate(fp, -ang, origin=(0, 0)), p.x, p.y)       # 방위각: 시계방향 +
            ok = (not inner.is_empty) and inner.contains(q)
            if best is None or (ok and not best["ok"]):
                best = {"ok": bool(ok), "angle": ang % 360, "xy": list(q.exterior.coords)[:-1]}
    best["site_xy"] = list(site.exterior.coords)[:-1]
    return best


KR_ZONING = {  # 국토의 계획 및 이용에 관한 법률 시행령 제84조(건폐율)·제85조(용적률)의 상한 - 실제 한도는 시·군 조례로 더 낮게 정함
    "제1종전용주거지역": (50, 100), "제2종전용주거지역": (50, 150), "제1종일반주거지역": (60, 200), "제2종일반주거지역": (60, 250),
    "제3종일반주거지역": (50, 300), "준주거지역": (70, 500), "중심상업지역": (90, 1500), "일반상업지역": (80, 1300),
    "근린상업지역": (70, 900), "유통상업지역": (80, 1100), "전용공업지역": (70, 300), "일반공업지역": (70, 350),
    "준공업지역": (70, 400), "보전녹지지역": (20, 80), "생산녹지지역": (20, 100), "자연녹지지역": (20, 100),
    "보전관리지역": (20, 80), "생산관리지역": (20, 80), "계획관리지역": (40, 100), "농림지역": (20, 80), "자연환경보전지역": (20, 80)}


def zoning_check(site_area, footprint, gfa, bcr_max=None, far_max=None):
    """건폐율·용적률 검토 행. 한도가 없으면 '정보 부족'."""
    rows = []
    if not site_area:
        return [{"항목": "건폐율·용적률", "값": "-", "기준": "-", "판정": "정보 부족으로 확인 불가", "비고": "대지면적 또는 대지경계 입력 필요"}]
    bcr, far = footprint / site_area * 100, gfa / site_area * 100
    for lab, v, lim in (("건폐율 (Building coverage)", bcr, bcr_max), ("용적률 (Floor area ratio, 지상 연면적 기준)", far, far_max)):
        if lim is None:
            st, basis = "정보 부족으로 확인 불가", "용도지역·조례 한도 미입력"
        else:
            st, basis = ("기준 충족" if v <= lim + 1e-6 else "기준 미충족"), f"≤ {lim:g}%"
        rows.append({"항목": lab, "값": f"{v:.1f}%", "기준": basis, "판정": st,
                     "비고": "법정 상한 기준 - 지자체 조례·지구단위계획 한도와 지하층·주차장 면적 산입 제외는 별도 확인"})
    return rows


def nearby_buildings(lat, lon, radius=150):
    """주변 건물(OSM). 반환: ([{'levels','height','dist','xy'}], 오류). 일조·차폐 영향은 해석에 미반영(참고 표시)."""
    q = f'[out:json][timeout:15];way["building"](around:{radius},{lat},{lon});out tags center 60;'
    try:
        data, errs = None, []
        for url in sorted(OVERPASS_URLS, key=lambda u: u != _overpass_ok[0]):   # 직전에 응답한 서버부터
            try:
                r = _post(url, {"data": q}, timeout=10)
                r.raise_for_status()
                data = r.json()
                _overpass_ok[0] = url
                break
            except Exception as e:      # 공개 서버는 과부하(시간 초과·502·429)가 잦다 → 다음 서버로
                errs.append(f"{url.split('/')[2]}: {type(e).__name__}")
        if data is None:
            return [], ("주변 건물 조회 실패 — OpenStreetMap 공개 서버(Overpass)가 지금 응답하지 않습니다. 잠시 후 다시 눌러 주세요. "
                        "이 정보는 참고용이며 에너지 해석 결과에는 영향이 없습니다. (" + "; ".join(errs) + ")")
        out = []
        for e in data.get("elements", []):
            t, c = e.get("tags", {}), e.get("center", {})
            if not c:
                continue
            lv = t.get("building:levels")
            h = t.get("height")
            try:
                hh = float(str(h).replace("m", "")) if h else (float(lv) * 3.3 if lv else None)
            except ValueError:
                hh = None
            out.append({"type": t.get("building"), "levels": lv, "height_m": hh, "name": t.get("name", ""),
                        "dist_m": sitedb.haversine(lat, lon, c["lat"], c["lon"]) * 1000, "lat": c["lat"], "lon": c["lon"]})
        return sorted(out, key=lambda x: x["dist_m"]), None
    except Exception as e:
        return [], f"주변 건물 조회 실패: {e!r}"


def nearby_footprints(lat, lon, radius=200):
    """실외 CFD 용 주변 건물 윤곽(OSM, 'out geom'). 반환 ([{'poly': [(x,y) m, 부지 기준 동(+x)·북(+y)], 'height_m', 'height_src'}], 오류).
    높이: OSM height → building:levels × 3.3 m → 없으면 10 m(가정, height_src 로 구분). 부지 좌표를 포함하는 건물(대상 건물 자리)은 제외."""
    import math
    from shapely.geometry import Point, Polygon
    q = f'[out:json][timeout:20];way["building"](around:{radius},{lat},{lon});out tags geom 300;'
    data, errs = None, []
    for url in sorted(OVERPASS_URLS, key=lambda u: u != _overpass_ok[0]):
        try:
            r = _post(url, {"data": q}, timeout=15)
            r.raise_for_status()
            data = r.json()
            _overpass_ok[0] = url
            break
        except Exception as e:      # noqa: BLE001 - 공개 서버 과부하 시 다음 서버
            errs.append(f"{url.split('/')[2]}: {type(e).__name__}")
    if data is None:
        return [], "주변 건물 윤곽 조회 실패(OpenStreetMap Overpass 서버 응답 없음): " + "; ".join(errs)
    kx = 111320.0 * math.cos(math.radians(lat))
    ky = 110540.0
    out = []
    for e in data.get("elements", []):
        g = e.get("geometry") or []
        if len(g) < 4:
            continue
        pts = [((p["lon"] - lon) * kx, (p["lat"] - lat) * ky) for p in g]
        if pts[0] == pts[-1]:
            pts = pts[:-1]
        try:
            P = Polygon(pts)
            if not P.is_valid:
                P = P.buffer(0)
            if P.is_empty or P.area < 15.0 or P.geom_type != "Polygon":
                continue
            if P.contains(Point(0.0, 0.0)):
                continue
        except Exception:       # noqa: BLE001
            continue
        t = e.get("tags", {})
        h, src = None, "가정(10 m)"
        try:
            if t.get("height"):
                h, src = float(str(t["height"]).replace("m", "").strip()), "OSM 높이"
            elif t.get("building:levels"):
                h, src = float(t["building:levels"]) * 3.3, "OSM 층수 × 3.3 m"
        except ValueError:
            h = None
        out.append({"poly": [tuple(c) for c in list(P.exterior.coords)[:-1]], "height_m": h or 10.0, "height_src": src,
                    "name": t.get("name", "")})
    return out, None


def solar_info(lat, wx=None):
    """일사·태양 고도 요약."""
    noon = lambda decl: 90 - abs(lat - decl)
    out = {"noon_alt_summer": noon(23.44), "noon_alt_winter": noon(-23.44), "noon_alt_equinox": noon(0.0),
           "best_orientation": "남향(북반구)" if lat >= 0 else "북향(남반구)", "pv_tilt_hint": round(min(max(abs(lat) * 0.76 + 3.1, 5), 45))}
    if wx is not None:
        out["ghi_kwh_m2"] = float(wx.ghi.sum() / 1000)
        out["south_vert_kwh_m2"] = float(wx.poa(180, 90).sum() / 1000)
        out["east_vert_kwh_m2"] = float(wx.poa(90, 90).sum() / 1000)
        out["west_vert_kwh_m2"] = float(wx.poa(270, 90).sum() / 1000)
        out["north_vert_kwh_m2"] = float(wx.poa(0, 90).sum() / 1000)
    return out


# ------------------------------------------------------------------ 네덜란드 공식 지적 필지 (Kadaster BRK, PDOK)
PDOK_WFS = "https://service.pdok.nl/kadaster/kadastralekaart/wfs/v5_0"
PDOK_SOURCE = ("Kadaster Basisregistratie Kadaster(BRK) Kadastrale kaart v5 — PDOK WFS (요금 없음, CC0 1.0, 인증키 불필요; "
               "서비스 메타데이터 Fees=none·AccessConstraints=CC0 2026-11-11 확인)")


def nl_parcel(lat, lon):
    """좌표가 속한 네덜란드 지적 필지. 반환: (parcel|None, 메시지|None).
    parcel = {id, municipality, section, number, area(등록 면적 m²), boundary[(lat, lon)], valid_from, source}
    ※ 지적도(kadastrale kaart)의 경계선은 위치 정확도에 한계가 있는 '표시용' 경계다. 법적 경계 확정은 Kadaster 경계 측량이 필요하다."""
    try:
        from shapely.geometry import Point, shape
        d = 0.0005
        crs = "urn:ogc:def:crs:EPSG::4326"            # WFS 2.0: 위도, 경도 순서
        r = _get(PDOK_WFS, {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": "kadastralekaart:Perceel",
                            "outputFormat": "application/json", "srsName": crs, "count": 80,
                            "bbox": f"{lat - d},{lon - d},{lat + d},{lon + d},{crs}"}, timeout=20)
        r.raise_for_status()
        pt, hit = Point(lon, lat), None
        for f in r.json().get("features", []):
            g = shape(f["geometry"])                  # GeoJSON 좌표는 (경도, 위도)
            if g.contains(pt):
                hit = (f, g)
                break
        if not hit:
            return None, "네덜란드 지적도(PDOK)에서 이 좌표를 포함하는 필지를 찾지 못했습니다(도로·수면이거나 조회 범위 밖일 수 있음)."
        f, g = hit
        if g.geom_type == "MultiPolygon":
            g = max(g.geoms, key=lambda x: x.area)
        p = f["properties"]
        ring = [(y, x) for x, y in list(g.exterior.coords)[:-1]]
        return {"id": f"{p.get('AKRKadastraleGemeenteCodeWaarde', '')} {p.get('sectie', '')} {p.get('perceelnummer', '')}".strip(),
                "municipality": p.get("kadastraleGemeenteWaarde"), "section": p.get("sectie"), "number": p.get("perceelnummer"),
                "area": p.get("kadastraleGrootteWaarde"), "area_kind": p.get("soortGrootteWaarde"), "boundary": ring,
                "valid_from": str(p.get("beginGeldigheid", ""))[:10], "retrieved": time.strftime("%Y-%m-%d"), "source": PDOK_SOURCE}, None
    except Exception as e:
        return None, f"네덜란드 지적 필지 조회 실패(PDOK 서비스 응답 없음 — 대지 경계는 직접 그려 주세요): {e!r}"


# ------------------------------------------------------------------ 부지 등록
def build_site(lat, lon, name=None, boundary=None, station=None, elev_override=None):
    """좌표 → 부지 레코드(행정구역·표고·관측소·기후대·법규 지역). EPW 내려받기 포함. 반환: (site, messages)."""
    msgs = []
    rv, err = reverse(lat, lon)
    if err:
        msgs.append(err)
    addr = rv["address"]
    cc = (addr.get("country_code") or "").lower()
    country = SUPPORTED.get(cc)
    parcel, boundary_source = None, ("사용자가 지도에 그린 경계(법적 필지 경계 아님)" if boundary and len(boundary) >= 3 else None)
    if country == "NL":                      # 공식 지적 필지를 키 없이 조회할 수 있는 유일한 지원 국가
        parcel, perr = nl_parcel(lat, lon)
        if perr:
            msgs.append(perr)
        if parcel and not boundary_source:
            boundary, boundary_source = parcel["boundary"], "Kadaster 지적도 필지 경계(PDOK) — 표시용 경계, 법적 확정은 경계 측량 필요"
    if elev_override is not None:
        elev, esrc = float(elev_override), "사용자 입력"
    else:
        elev, esrc = elevation(lat, lon)
    if elev is None:
        msgs.append(esrc)
    cands = rank_stations(lat, lon, elev)
    if not cands:
        msgs.append("반경 400 km 이내에 등록된 기상 관측소가 없습니다.")
    sitedb.init()
    st = station or pick_ashrae_station(cands)
    if st and cands and st is not cands[0]:
        msgs.append(f"가장 가까운 관측소 '{cands[0]['name']}'에는 ASHRAE 설계조건이 수록되어 있지 않아, 설계조건이 있는 '{st['name']}'"
                    f"({st['dist_km']:.0f} km)을(를) 적용했습니다. 관측소는 아래 목록에서 바꿀 수 있습니다.")
    elif st and st.get("ashrae") is False:
        msgs.append("가까운 관측소에 ASHRAE 설계조건 수록값이 없어 시간별 자료 백분위수로 추정한 설계조건을 표시합니다.")
    site = {"id": "SITE_" + hashlib.md5(f"{lat:.5f},{lon:.5f},{time.time()}".encode()).hexdigest()[:8],
            "lat": lat, "lon": lon, "display_name": rv["name"], "address": addr, "country_code": cc, "country": country,
            "country_name": addr.get("country", ""), "admin": admin_summary(addr, country),
            "elevation": elev, "elevation_source": esrc, "boundary": boundary, "candidates": cands, "created": time.strftime("%Y-%m-%d %H:%M")}
    site["name"] = name or (site["admin"] or f"{lat:.4f}, {lon:.4f}")
    if boundary and len(boundary) >= 3:
        a, p = polygon_area_m2(boundary)
        site["site_area"], site["site_perimeter"] = a, p
        site["boundary_source"] = boundary_source
    if parcel:
        site["parcel"] = {k: v for k, v in parcel.items() if k != "boundary"}
        site["parcel"]["geom_area"] = polygon_area_m2(parcel["boundary"])[0]
        if boundary is parcel["boundary"] and parcel.get("area"):
            site["site_area"] = float(parcel["area"])          # 대지면적 = 등기 등록 면적(공식), 도형 계산 면적은 geom_area 로 보관
    if not country:
        if not cc and err:
            msgs.append("국가를 확인하지 못했습니다(행정구역 조회 실패).")
        else:
            msgs.append(f"'{addr.get('country', cc)}'은(는) 법규·요금·단가 DB 지원 국가(대한민국·미국·네덜란드)가 아닙니다. 기후 정보만 제공합니다.")
    if st:
        attach_station(site, st, msgs)
    return site, msgs


def attach_station(site, st, msgs=None):
    """관측소 지정(EPW 확보, 기후대 판정)."""
    from . import climate, weather
    msgs = msgs if msgs is not None else []
    fn, err = ensure_epw(st)
    if err:
        msgs.append(err)
        return site
    wx = weather.load(os.path.join(db.WEATHER_DIR, fn))
    site["station"] = {k: st.get(k) for k in ("name", "wmo", "lat", "lon", "elev", "period", "source", "url", "state", "country")}
    site["station"]["dist_km"] = sitedb.haversine(site["lat"], site["lon"], st["lat"], st["lon"])
    site["epw"] = fn
    site["rep"] = climate.representativeness(site["lat"], site["lon"], site.get("elevation"), st)
    cz_stat = stat_climate_zone(fn)
    cz_calc = wx.ashrae_cz()
    site["ashrae_cz"] = cz_stat or cz_calc
    site["ashrae_cz_source"] = ("ASHRAE Standard 169 (관측소 .stat 파일 수록값)" if cz_stat
                                else "EPW 시간별 자료로 계산(HDD18·CDD10 기준, 습윤/건조 구분은 근사) - 추정")
    c = site.get("country")
    if c == "KR":
        reg, why = kr_region(site.get("address"))
        if not reg:
            reg, why = kr_region_by_latlon(site["lat"]), "행정구역 판별 실패 → 위도 기준 추정(확인 필요)"
        site["climate_zone"], site["region_basis"] = reg, f"에너지절약설계기준 [별표1] 지역 구분: {why}"
    elif c == "US":
        site["climate_zone"] = site["ashrae_cz"]
        site["us_state"] = us_state(site.get("address"))
        site["region_basis"] = f"ASHRAE 169 기후대 {site['ashrae_cz']} ({site['ashrae_cz_source']}) - 카운티별 공식 기후대는 IECC/90.1 부록 확인"
    elif c == "NL":
        site["climate_zone"], site["region_basis"] = "NL", "네덜란드 단일 기준(BBL) - NTA 8800은 De Bilt 기준기후 사용"
    else:
        site["climate_zone"] = site["ashrae_cz"]
    return site


def register(site):
    """부지를 DB에 저장하고 프로그램의 도시 ID로 사용할 수 있게 함."""
    sitedb.save_site(site)
    return site["id"]
