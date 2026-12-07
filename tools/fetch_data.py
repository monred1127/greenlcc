"""재배포하지 않는 외부 데이터를 공식 출처에서 내려받아 준비한다(설치 스크립트가 호출).

1) 기상 관측소 목록(Climate.OneBuilding.Org TMYx locations 엑셀 3종) → app/data/greenlcc.db 의 stations 표
2) 저장된 도시의 기상 파일(EPW): 한국·네덜란드는 OneBuilding, 미국 TMY3는 EnergyPlus 동봉 WeatherData 폴더에서 복사
이미 있는 것은 건너뛴다. 실행: .venv\\Scripts\\python.exe tools\\fetch_data.py
"""
import io
import os
import shutil
import sqlite3
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import requests  # noqa: E402

from core import db, sitedb  # noqa: E402

UA = {"User-Agent": "GreenLCC/2.0 (local building early-design tool)"}
LISTS = ["Region2_Asia_TMYx_EPW_Processing_locations.xlsx", "Region4_USA_TMYx_EPW_Processing_locations.xlsx",
         "Region6_Europe_TMYx_EPW_Processing_locations.xlsx"]
BASE = "https://climate.onebuilding.org/sources/"
ok = True


def stations():
    global ok
    sitedb.init()
    con = sqlite3.connect(sitedb.DB_PATH)
    n = con.execute("select count(*) from stations").fetchone()[0]
    con.close()
    if n > 1000:
        print(f"[관측소 목록] 이미 있음 ({n:,}건)")
        return
    src = os.path.join(db.DATA_DIR, "stations_src")
    os.makedirs(src, exist_ok=True)
    paths = []
    for name in LISTS:
        p = os.path.join(src, name)
        if not os.path.exists(p):
            print(f"[관측소 목록] 내려받는 중: {name}")
            r = requests.get(BASE + name, headers=UA, timeout=120)
            r.raise_for_status()
            with open(p, "wb") as f:
                f.write(r.content)
        paths.append(p)
    sitedb.import_stations(paths)
    con = sqlite3.connect(sitedb.DB_PATH)
    print(f"[관측소 목록] 등록 {con.execute('select count(*) from stations').fetchone()[0]:,}건")
    con.close()


def city_weather():
    global ok
    os.makedirs(db.WEATHER_DIR, exist_ok=True)
    con = sqlite3.connect(sitedb.DB_PATH)
    ep_wd = os.path.join(db.EPLUS_DIR, "WeatherData")
    for c in db.cities():
        dst = os.path.join(db.WEATHER_DIR, c["epw"])
        if os.path.exists(dst):
            continue
        stem = c["epw"].rsplit(".", 1)[0]
        local = os.path.join(ep_wd, c["epw"])
        try:
            if os.path.exists(local):                       # 미국 TMY3: EnergyPlus 동봉 파일
                shutil.copyfile(local, dst)
                for ext in (".stat", ".ddy"):
                    if os.path.exists(os.path.join(ep_wd, stem + ext)):
                        shutil.copyfile(os.path.join(ep_wd, stem + ext), os.path.join(db.WEATHER_DIR, stem + ext))
                print(f"[기상 파일] {c['name']}: EnergyPlus 동봉 파일 복사")
                continue
            row = con.execute("select url from stations where url like ?", ("%/" + stem + ".zip",)).fetchone()
            if not row:
                print(f"[기상 파일] {c['name']}: 출처를 찾지 못함 ({c['epw']}) — 화면 1의 지도에서 부지를 조회하면 가까운 관측소 파일을 자동으로 받습니다")
                ok = False
                continue
            r = requests.get(row[0], headers=UA, timeout=120)
            r.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                for m in z.namelist():
                    if m.lower().endswith((".epw", ".stat")):
                        with open(os.path.join(db.WEATHER_DIR, os.path.basename(m)), "wb") as f:
                            f.write(z.read(m))
            print(f"[기상 파일] {c['name']}: 내려받음")
        except Exception as e:  # noqa: BLE001
            print(f"[기상 파일] {c['name']}: 실패 — {e!r}")
            ok = False
    con.close()


if __name__ == "__main__":
    try:
        stations()
    except Exception as e:  # noqa: BLE001
        print(f"[관측소 목록] 실패 — {e!r} (인터넷 연결을 확인한 뒤 설치를 다시 실행하세요. 저장된 도시만으로도 사용할 수 있습니다)")
        ok = False
    city_weather()
    print("데이터 준비 완료" if ok else "데이터 준비가 일부 실패했습니다 — 위 메시지를 확인하세요")
    sys.exit(0 if ok else 2)
