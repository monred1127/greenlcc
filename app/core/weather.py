"""EPW 기상데이터 해석 및 태양복사(경사면/수직면) 계산."""
import os
from functools import lru_cache

import numpy as np

from . import db

MONTH_DAYS = np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])
MONTH_OF_HOUR = np.repeat(np.arange(12), MONTH_DAYS * 24)          # 8760
DAY_OF_YEAR = np.repeat(np.arange(365), 24)
HOUR_OF_DAY = np.tile(np.arange(24), 365)


class Weather:
    def __init__(self, path):
        self.path = path
        with open(path, encoding="latin-1") as f:
            lines = f.read().splitlines()
        loc = lines[0].split(",")
        self.city = loc[1]
        self.country = loc[3]
        self.source = loc[4]
        self.wmo = loc[5]
        self.lat = float(loc[6])
        self.lon = float(loc[7])
        self.tz = float(loc[8])
        self.elev = float(loc[9])
        rows = [l.split(",") for l in lines[8:] if l.strip()]
        rows = rows[:8760]
        if len(rows) < 8760:
            raise ValueError("EPW 파일 시간 데이터가 8760개 미만입니다: %s" % path)
        a = np.array([[float(r[i]) for i in (1, 2, 3, 6, 7, 8, 9, 13, 14, 15)] for r in rows])
        self.month = a[:, 0].astype(int)
        self.tdb = a[:, 3]
        self.tdp = a[:, 4]
        self.rh = a[:, 5]
        self.pres = a[:, 6]
        self.ghi = np.clip(a[:, 7], 0, None)
        self.dni = np.clip(a[:, 8], 0, None)
        self.dhi = np.clip(a[:, 9], 0, None)
        # 습도비(kg/kg)
        pw = 610.94 * np.exp(17.625 * self.tdp / (self.tdp + 243.04))
        self.w = 0.622 * pw / np.maximum(self.pres - pw, 1.0)
        self._solar_pos()

    # ---- 태양 위치 ----
    def _solar_pos(self):
        n = DAY_OF_YEAR + 1
        b = 2 * np.pi * (n - 1) / 365.0
        decl = 0.006918 - 0.399912 * np.cos(b) + 0.070257 * np.sin(b) - 0.006758 * np.cos(2 * b) \
            + 0.000907 * np.sin(2 * b) - 0.002697 * np.cos(3 * b) + 0.00148 * np.sin(3 * b)
        eot = 229.18 * (0.000075 + 0.001868 * np.cos(b) - 0.032077 * np.sin(b)
                        - 0.014615 * np.cos(2 * b) - 0.040849 * np.sin(2 * b))
        local_std = HOUR_OF_DAY + 0.5            # EPW 시각 h는 (h-1~h) 구간 → 중앙값
        solar_time = local_std + (4 * (self.lon - 15 * self.tz) + eot) / 60.0
        ha = np.radians(15 * (solar_time - 12))
        lat = np.radians(self.lat)
        cosz = np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(ha)
        cosz = np.clip(cosz, -1, 1)
        zen = np.arccos(cosz)
        az = np.arctan2(np.sin(ha), np.cos(ha) * np.sin(lat) - np.tan(decl) * np.cos(lat))  # 남=0, 서=+
        self.cosz = cosz
        self.zen = zen
        self.az_s = az  # 남향 기준 방위각(rad)

    def poa(self, surface_az_deg, tilt_deg, albedo=0.2):
        """경사면 일사량 W/m² (8760). surface_az_deg: 북=0, 동=90, 남=180, 서=270."""
        key = (round(surface_az_deg, 2), round(tilt_deg, 2), albedo)
        cache = self.__dict__.setdefault("_poa_cache", {})
        if key not in cache:
            cache[key] = self._poa(surface_az_deg, tilt_deg, albedo)
        return cache[key]

    def _poa(self, surface_az_deg, tilt_deg, albedo=0.2):
        beta = np.radians(tilt_deg)
        gamma = np.radians(surface_az_deg - 180.0)  # 남향=0 기준
        cos_inc = np.cos(self.zen) * np.cos(beta) + np.sin(self.zen) * np.sin(beta) * np.cos(self.az_s - gamma)
        beam = self.dni * np.clip(cos_inc, 0, None) * (self.cosz > 0.01)
        diff = self.dhi * (1 + np.cos(beta)) / 2
        refl = self.ghi * albedo * (1 - np.cos(beta)) / 2
        return beam + diff + refl

    # ---- 월별 통계 ----
    def monthly_mean(self, arr):
        return np.bincount(MONTH_OF_HOUR, weights=arr, minlength=12) / (MONTH_DAYS * 24)

    def monthly_sum(self, arr):
        return np.bincount(MONTH_OF_HOUR, weights=arr, minlength=12)

    def design_temps(self):
        return float(np.percentile(self.tdb, 0.4)), float(np.percentile(self.tdb, 99.6))

    def ground_temps(self):
        tm = self.monthly_mean(self.tdb)
        lag = np.roll(tm, 1)
        return list(np.round(0.6 * tm.mean() + 0.4 * lag + 2.0, 2))

    def ashrae_cz(self):
        """ASHRAE 169 기후대 근사(열적 기준: CDD10·HDD18, 해양성(C) 기준: 최한월 -3~18°C·최난월<22°C·10°C 초과 4개월 이상).
        건조(B)·해양성(C)의 강수 기준은 EPW 강수자료 신뢰도가 낮아 연평균 상대습도로 대리 판정(RH<60% → B, 근사).
        cities.json에 지정값이 있으면 그 값을 우선 사용."""
        hdd18 = float(np.clip(18 - self.tdb, 0, None).sum() / 24)
        cdd10 = float(np.clip(self.tdb - 10, 0, None).sum() / 24)
        if cdd10 > 6000:
            n = 0
        elif cdd10 > 5000:
            n = 1
        elif cdd10 > 3500:
            n = 2
        elif hdd18 <= 2000:
            n = 3
        elif hdd18 <= 3000:
            n = 4
        elif hdd18 <= 4000:
            n = 5
        elif hdd18 <= 5000:
            n = 6
        elif hdd18 <= 7000:
            n = 7
        else:
            return "8"
        if n >= 7:
            return str(n)
        tm = self.monthly_mean(self.tdb)
        if n <= 6 and float(self.rh.mean()) < 60:     # 대리지표: Golden CO 53.7%(공식 5B), 습윤·해양성 도시 63.5~81.7%
            return f"{n}B"
        if n in (3, 4, 5) and -3 < tm.min() < 18 and tm.max() < 22 and (tm > 10).sum() >= 4:
            return f"{n}C"
        return f"{n}A"

    def summary(self):
        tmin, tmax = self.design_temps()
        return {
            "station": f"{self.city} ({self.country}) WMO {self.wmo}",
            "source": self.source,
            "lat": self.lat, "lon": self.lon, "elev": self.elev,
            "annual_mean_t": round(float(self.tdb.mean()), 1),
            "hdd18": round(float(np.clip(18 - self.tdb, 0, None).sum() / 24), 0),
            "cdd18": round(float(np.clip(self.tdb - 18, 0, None).sum() / 24), 0),
            "design_heat_t": round(tmin, 1), "design_cool_t": round(tmax, 1),
            "ghi_kwh_m2": round(float(self.ghi.sum() / 1000), 0),
            "file": os.path.basename(self.path),
        }


@lru_cache(maxsize=32)
def load(path):
    return Weather(path)


def epw_path_for_city(city_id):
    return os.path.join(db.WEATHER_DIR, db.city(city_id)["epw"])


def resolve_epw(project):
    """사용 EPW 경로와 '도시 기본 EPW 여부' 반환. 파일명만 주어진 대체 EPW는 data/weather에서 찾는다."""
    ep = project.get("epw_override")
    city_ep = epw_path_for_city(project["city_id"])
    if not ep:
        return city_ep, True
    if not os.path.isabs(ep) and not os.path.exists(ep):
        ep = os.path.join(db.WEATHER_DIR, ep)
    return ep, os.path.basename(ep).lower() == os.path.basename(city_ep).lower()
