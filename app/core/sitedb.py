"""SQLite 데이터베이스: 기상 관측소 목록, 사용자 부지(프로젝트), 설계 대안 저장.

- stations: Climate.OneBuilding.Org TMYx 관측소 목록(위치·표고·EPW 내려받기 주소)
- sites: 지도에서 선택한 부지(좌표·행정구역·표고·관측소·기후대·대지경계 등, JSON)
- alternatives: 설계 대안(입력 변경값 + 해석 결과, JSON)
"""
import json
import math
import os
import sqlite3
import time

from . import db

DB_PATH = os.path.join(db.DATA_DIR, "greenlcc.db")
ISO3 = {"KR": "KOR", "US": "USA", "NL": "NLD"}
ISO2 = {v: k for k, v in ISO3.items()}


def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init():
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS stations (
            id INTEGER PRIMARY KEY, country TEXT, state TEXT, name TEXT, wmo TEXT, source TEXT, period TEXT,
            lat REAL, lon REAL, tz REAL, elev REAL, url TEXT UNIQUE);
        CREATE INDEX IF NOT EXISTS ix_st_ll ON stations(lat, lon);
        CREATE TABLE IF NOT EXISTS sites (id TEXT PRIMARY KEY, name TEXT, created REAL, data TEXT);
        CREATE TABLE IF NOT EXISTS alternatives (
            id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, name TEXT, created REAL, params TEXT, result TEXT);
        CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
        """)


def station_count():
    init()
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM stations").fetchone()[0]


def import_stations(xlsx_paths):
    """OneBuilding 'TMYx_EPW_Processing_locations' 엑셀 → stations 테이블."""
    import openpyxl
    init()
    n = 0
    with conn() as c:
        for p in xlsx_paths:
            ws = openpyxl.load_workbook(p, read_only=True).worksheets[0]
            for i, r in enumerate(ws.iter_rows(values_only=True)):
                if i == 0 or not r or not r[9]:
                    continue
                url = str(r[9])
                fn = url.rsplit("/", 1)[-1].replace(".zip", "")
                period = fn.split("_TMYx", 1)[1].strip(".") if "_TMYx" in fn else ""
                wmo = str(r[3]).zfill(6) if r[3] is not None else ""
                c.execute("INSERT OR REPLACE INTO stations(country,state,name,wmo,source,period,lat,lon,tz,elev,url) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (r[0], r[1], r[2], wmo, r[4], period, float(r[5]), float(r[6]), float(r[7] or 0), float(r[8] or 0), url))
                n += 1
        c.execute("INSERT OR REPLACE INTO meta VALUES('stations_imported', ?)", (time.strftime("%Y-%m-%d"),))
    return n


def haversine(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def _period_rank(p):
    """최신 기간 우선(예: 2011-2025 > 2009-2023 > 2007-2021 > 전체기간)."""
    try:
        return int(p.split("-")[1])
    except Exception:
        return 0


def nearest_stations(lat, lon, n=6, max_km=400.0, country3=None):
    """가까운 관측소(WMO별 최신 기간 1건). 반환: [{..., dist_km}]"""
    init()
    dlat = max_km / 111.0
    dlon = max_km / (111.0 * max(math.cos(math.radians(lat)), 0.2))
    q = "SELECT * FROM stations WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?"
    args = [lat - dlat, lat + dlat, lon - dlon, lon + dlon]
    if country3:
        q += " AND country=?"
        args.append(country3)
    with conn() as c:
        rows = [dict(r) for r in c.execute(q, args)]
    best = {}
    for r in rows:
        r["dist_km"] = haversine(lat, lon, r["lat"], r["lon"])
        k = (r["wmo"], r["name"])
        if k not in best or _period_rank(r["period"]) > _period_rank(best[k]["period"]):
            best[k] = r
    out = sorted(best.values(), key=lambda r: r["dist_km"])
    return [r for r in out if r["dist_km"] <= max_km][:n]


# ------------------------------------------------------------------ 부지
def save_site(site):
    init()
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO sites VALUES(?,?,?,?)",
                  (site["id"], site.get("name", ""), time.time(), json.dumps(site, ensure_ascii=False)))


def get_site(site_id):
    init()
    with conn() as c:
        r = c.execute("SELECT data FROM sites WHERE id=?", (site_id,)).fetchone()
    return json.loads(r["data"]) if r else None


def list_sites():
    init()
    with conn() as c:
        return [json.loads(r["data"]) for r in c.execute("SELECT data FROM sites ORDER BY created DESC")]


# ------------------------------------------------------------------ 설계 대안
def save_alternative(project, name, params, result):
    init()
    with conn() as c:
        c.execute("DELETE FROM alternatives WHERE project=? AND name=?", (project, name))
        c.execute("INSERT INTO alternatives(project,name,created,params,result) VALUES(?,?,?,?,?)",
                  (project, name, time.time(), json.dumps(params, ensure_ascii=False, default=float),
                   json.dumps(result, ensure_ascii=False, default=float)))


def list_alternatives(project):
    init()
    with conn() as c:
        return [{"id": r["id"], "name": r["name"], "created": r["created"], "params": json.loads(r["params"]),
                 "result": json.loads(r["result"])}
                for r in c.execute("SELECT * FROM alternatives WHERE project=? ORDER BY id", (project,))]


def delete_alternative(project, name):
    init()
    with conn() as c:
        c.execute("DELETE FROM alternatives WHERE project=? AND name=?", (project, name))
