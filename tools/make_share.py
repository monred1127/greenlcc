"""GitHub 공유용 폴더와 압축 파일을 만든다(업로드는 하지 않음).
포함: 소스·데이터(JSON)·예제·테스트·도구·문서·검증 결과. 제외: 가상환경, EnergyPlus, 기상 파일, 로컬 DB, 실행 결과, 백업, 개인 설정.
실행: .venv\\Scripts\\python.exe tools\\make_share.py  → dist\\greenlcc\\ , dist\\greenlcc-source-<날짜>.zip
"""
import os
import re
import shutil
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
DST = os.path.join(ROOT, "dist", "greenlcc")
TOP_FILES = ["LICENSE", "README.md", "DEVELOPMENT.md", "CHANGELOG.md", "NOTICE.md", ".gitignore", ".env.example", "requirements.txt",
             "GreenLCC_Setup.bat", "GreenLCC_Start.bat", "GreenLCC_preview.bat", "GreenLCC_CFD_Setup.bat"]
TREES = ["app", "tests", "tools", "examples", "templates", "docs", ".streamlit", os.path.join("outputs", "validation")]
EXCLUDE_DIRS = {"__pycache__", "weather", "stations_src", ".claude", ".venv"}
EXCLUDE_FILES = re.compile(r"(\.pyc$|\.db$|\.db-journal$|\.lnk$|^secrets\.toml$|^\.env$|^cfd_env\.json$)", re.I)   # cfd_env.json: PC별 WSL 설정
EXTRA = [os.path.join("outputs", "examples", f) for f in ("12_경기도_단독주택_150m2_설계검토.xlsx", "12_경기도_단독주택_150m2_설계검토.pdf")]
SECRET = re.compile(r"(api[_-]?key|secret|password|token)\s*[=:]\s*['\"][A-Za-z0-9_\-]{16,}['\"]", re.I)

os.makedirs(DST, exist_ok=True)
for name in os.listdir(DST):          # 예전 내용은 지우되 Git 저장소(.git)는 남긴다 → 다시 만들면 GitHub Desktop에 바뀐 파일만 보인다
    if name == ".git":
        continue
    p = os.path.join(DST, name)
    shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
n, size, warn = 0, 0, []


def put(rel):
    global n, size
    src, dst = os.path.join(ROOT, rel), os.path.join(DST, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    n += 1
    size += os.path.getsize(src)
    if rel.lower().endswith((".py", ".json", ".md", ".bat", ".ps1", ".toml", ".txt")):
        try:
            txt = open(src, encoding="utf-8", errors="ignore").read()
            if SECRET.search(txt):
                warn.append(f"비밀값처럼 보이는 문자열: {rel}")
            if re.search(r"C:\\\\?Users\\\\?[^<\\\s]+\\\\", txt) and "make_share" not in rel:
                warn.append(f"개인 PC 사용자 경로 포함 가능: {rel}")
        except OSError:
            pass


for f in TOP_FILES:
    if os.path.exists(os.path.join(ROOT, f)):
        put(f)
for t in TREES:
    for base, dirs, files in os.walk(os.path.join(ROOT, t)):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for f in files:
            if not EXCLUDE_FILES.search(f):
                put(os.path.relpath(os.path.join(base, f), ROOT))
for f in EXTRA:
    if os.path.exists(os.path.join(ROOT, f)):
        put(f)

zname = os.path.join(ROOT, "dist", f"greenlcc-source-{time.strftime('%Y-%m-%d')}.zip")
with zipfile.ZipFile(zname, "w", zipfile.ZIP_DEFLATED) as z:
    for base, dirs, files in os.walk(DST):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            p = os.path.join(base, f)
            z.write(p, os.path.join("greenlcc", os.path.relpath(p, DST)))
print(f"공유 폴더: {DST}\n파일 {n}개, {size / 1e6:.1f} MB\n압축 파일: {zname} ({os.path.getsize(zname) / 1e6:.1f} MB)")
big = sorted(((os.path.getsize(os.path.join(b, f)), os.path.relpath(os.path.join(b, f), DST)) for b, _, fs in os.walk(DST) if ".git" not in os.path.relpath(b, DST).split(os.sep) for f in fs), reverse=True)[:5]
print("가장 큰 파일:", [(r, f"{s / 1e6:.1f} MB") for s, r in big])
print("점검 경고:", warn if warn else "없음")
