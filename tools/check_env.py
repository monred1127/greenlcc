"""실행 환경 점검: Python·패키지·EnergyPlus·기상 파일·관측소 DB·외부 서비스 연결 상태를 확인해 한국어로 알려 준다.
실행: .venv\\Scripts\\python.exe tools\\check_env.py [--net] [--run]
  --net : 외부 공개 서비스 연결 확인(지도·표고·기상·필지)   --run : EnergyPlus로 예제 1건 실제 해석
"""
import importlib
import importlib.util
import os
import sqlite3
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
bad = 0


def line(ok, name, detail, fix=""):
    global bad
    if ok is False:
        bad += 1
    mark = {True: "[정상]", False: "[문제]", None: "[참고]"}[ok]
    print(f"{mark} {name}: {detail}" + (f"\n        → 해결: {fix}" if (ok is not True and fix) else ""))


v = sys.version_info
line(v >= (3, 10), "Python", f"{v.major}.{v.minor}.{v.micro}", "Python 3.10 이상을 설치한 뒤 GreenLCC_Setup.bat 을 다시 실행하세요")
try:
    ROOT.encode("ascii")
    line(True, "설치 경로", ROOT)
except UnicodeEncodeError:
    line(False, "설치 경로", f"{ROOT} — 경로에 한글 등 비영문 문자가 있으면 EnergyPlus가 실패할 수 있습니다", "C:\\GreenLCC 같은 영문 경로로 폴더를 옮기세요")
REQ = {"streamlit": "streamlit", "pandas": "pandas", "numpy": "numpy", "scipy": "scipy", "plotly": "plotly", "matplotlib": "matplotlib",
       "openpyxl": "openpyxl", "xlsxwriter": "XlsxWriter", "reportlab": "reportlab", "numpy_financial": "numpy-financial", "requests": "requests",
       "folium": "folium", "streamlit_folium": "streamlit-folium", "shapely": "shapely", "pyproj": "pyproj", "trimesh": "trimesh", "mapbox_earcut": "mapbox_earcut"}
miss = []
for mod, pkg in REQ.items():
    try:
        if importlib.util.find_spec(mod) is None:      # 실제 import 대신 설치 여부만 확인(빠르고 경고 없음)
            miss.append(pkg)
    except Exception:  # noqa: BLE001
        miss.append(pkg)
line(not miss, "Python 패키지", f"{len(REQ) - len(miss)}/{len(REQ)}개 확인" + (f", 없음: {', '.join(miss)}" if miss else ""), "GreenLCC_Setup.bat 을 다시 실행하세요")
if miss:
    print(f"\n문제 {bad}건 — 패키지를 설치한 뒤 다시 점검하세요.")
    sys.exit(1)

from core import db, sitedb  # noqa: E402

exe = os.path.join(db.EPLUS_DIR, "energyplus.exe")
if os.path.exists(exe):
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
        line(True, "EnergyPlus", out or "실행 파일 있음")
    except Exception as e:  # noqa: BLE001
        line(False, "EnergyPlus", f"실행 실패: {e!r}", "EnergyPlus 폴더를 지우고 GreenLCC_Setup.bat 을 다시 실행하세요")
else:
    line(False, "EnergyPlus", "없음 — 정밀 해석을 할 수 없습니다(간편 모드만 가능)", "GreenLCC_Setup.bat 을 실행하면 공식 배포본(약 254 MB)을 내려받습니다")
have = [c for c in db.cities() if os.path.exists(os.path.join(db.WEATHER_DIR, c["epw"]))]
line(len(have) == len(db.cities()), "저장된 도시 기상 파일", f"{len(have)}/{len(db.cities())}개", "GreenLCC_Setup.bat 을 다시 실행하세요(인터넷 필요)")
try:
    sitedb.init()
    con = sqlite3.connect(sitedb.DB_PATH)
    ns = con.execute("select count(*) from stations").fetchone()[0]
    con.close()
    line(ns > 1000, "기상 관측소 목록", f"{ns:,}건", "GreenLCC_Setup.bat 을 다시 실행하세요(인터넷 필요). 없어도 '저장된 도시에서 선택'은 사용할 수 있습니다")
except Exception as e:  # noqa: BLE001
    line(False, "기상 관측소 목록", repr(e))
try:
    from core import foam  # noqa: E402
    fs = foam.status(refresh=True)
    line(True if fs["ok"] else None, "CFD(OpenFOAM, 선택)", fs["message"] + ("" if fs["ok"] else " — 화면 7(CFD)만 쓸 수 없습니다"),
         "관리자 PowerShell 에서 'wsl --install -d Ubuntu' → 재부팅 → GreenLCC_CFD_Setup.bat 실행")
except Exception as e:  # noqa: BLE001
    line(None, "CFD(OpenFOAM, 선택)", f"확인 실패 {e!r}")
line(None, "인증키·계정", "필요 없음. (한국 공식 필지·용도지역 자동 조회는 미구현 — 브이월드 인증키가 필요한 기능이라 포함하지 않았습니다)")

if "--net" in sys.argv:
    import requests
    UA = {"User-Agent": "GreenLCC/2.0 (local building early-design tool)"}
    for name, url, kw in (("지도·주소 검색(OpenStreetMap Nominatim)", "https://nominatim.openstreetmap.org/status", {}),
                          ("표고(Open-Meteo)", "https://api.open-meteo.com/v1/elevation", {"params": {"latitude": 37.5, "longitude": 127.0}}),
                          ("기상자료(Climate.OneBuilding.Org)", "https://climate.onebuilding.org/", {}),
                          ("네덜란드 지적 필지(PDOK)", "https://service.pdok.nl/kadaster/kadastralekaart/wfs/v5_0", {"params": {"service": "WFS", "request": "GetCapabilities"}})):
        try:
            r = requests.get(url, headers=UA, timeout=20, **kw)
            line(r.status_code == 200 or None, name, f"응답 {r.status_code}", "방화벽·프록시 또는 서비스 일시 장애일 수 있습니다. 이 기능 없이도 저장된 도시로 분석할 수 있습니다")
        except Exception as e:  # noqa: BLE001
            line(None, name, f"연결 실패 ({type(e).__name__}) — 해당 기능만 쓸 수 없습니다")

if "--run" in sys.argv:
    from core import building, design
    try:
        inp = building.default_inputs("KR_Seoul", "house")
        inp["geometry"].update({"gfa": 150.0, "floors": 2})
        r = design.simulate(inp, mode="detailed", sizing=False)
        isep = "EnergyPlus" in r["source"]
        line(isep, "예제 해석(서울 단독주택 150 m²)", f"{r['source']} — EUI {r['annual']['eui']:.1f} kWh/m², {r['elapsed_s']:.0f}초",
             "EnergyPlus가 실행되지 않아 간편 모델로 대체되었습니다. 위 EnergyPlus 항목을 확인하세요")
    except Exception as e:  # noqa: BLE001
        line(False, "예제 해석", repr(e))

print(f"\n{'모든 필수 항목이 정상입니다.' if bad == 0 else f'문제 {bad}건 — 위의 해결 방법을 따라 주세요.'}")
sys.exit(1 if bad else 0)
