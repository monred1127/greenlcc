"""데이터베이스(JSON) 로더. 인증기준·단가·요금을 코드와 분리해 갱신이 쉽도록 한다."""
import copy
import json
import os
from functools import lru_cache

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(APP_DIR, "data")
WEATHER_DIR = os.path.join(DATA_DIR, "weather")
ROOT_DIR = os.path.dirname(APP_DIR)
EPLUS_DIR = os.path.join(ROOT_DIR, "EnergyPlus")
RUNS_DIR = os.path.join(ROOT_DIR, "runs")

CURRENCY = {"KR": "KRW", "US": "USD", "NL": "EUR"}
CURRENCY_SYMBOL = {"KR": "₩", "US": "$", "NL": "€"}


@lru_cache(maxsize=None)
def _load(name):
    with open(os.path.join(DATA_DIR, name), encoding="utf-8") as f:
        return json.load(f)


def load(name):
    """JSON 데이터의 복사본(수정해도 캐시가 오염되지 않음)."""
    return copy.deepcopy(_load(name))


def cities():
    return _load("cities.json")["cities"]


def city(city_id):
    for c in cities():
        if c["id"] == city_id:
            return c
    if str(city_id).startswith("SITE_"):      # 지도에서 선택한 사용자 부지(SQLite)
        from . import sitedb
        s = sitedb.get_site(city_id)
        if s and s.get("country") and s.get("epw"):
            return {"id": s["id"], "country": s["country"], "name": s.get("name") or s.get("admin") or city_id,
                    "epw": s["epw"], "climate_zone": s.get("climate_zone"), "site": s}
    raise KeyError(city_id)


def schemes():
    return _load("certifications.json")["schemes"]


def eplus_exe():
    exe = os.path.join(EPLUS_DIR, "energyplus.exe")
    return exe if os.path.exists(exe) else None


def eplus_version():
    exe = eplus_exe()
    if not exe:
        return None
    import subprocess
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
        return out.stdout.strip()
    except Exception:
        return None
