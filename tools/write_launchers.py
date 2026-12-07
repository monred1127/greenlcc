"""실행용 .bat 파일을 만든다. cmd.exe 는 한글(UTF-8)·LF 줄바꿈이 섞인 배치 파일을 잘못 해석하므로,
배치 파일은 반드시 ASCII 문자 + CRLF 줄바꿈으로만 쓴다(2026-11-11 실제 오류 확인 후 이 스크립트로 생성).
실행: python tools\\write_launchers.py
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 상태 확인은 127.0.0.1 로 한다: 이 PC에서 'localhost'는 IPv6(::1)를 먼저 시도해 응답에 ~2.1초가 걸려
# TimeoutSec 2 를 넘긴다(2026-11-12 확인) → 실행 중인데도 '꺼짐'으로 판정되던 문제
WAIT = ("for($i=0;$i -lt 90;$i++){try{$null=Invoke-WebRequest 'http://127.0.0.1:8501/_stcore/health' -UseBasicParsing -TimeoutSec 2; "
        "Start-Process 'http://localhost:8501'; break}catch{Start-Sleep -Seconds 1}}")
FILES = {
    "GreenLCC_Start.bat": [
        "@echo off",
        "rem GreenLCC launcher - double-click to start. The browser opens at http://localhost:8501",
        "rem NOTE: keep this file ASCII-only with CRLF line endings (see tools\\write_launchers.py).",
        "title GreenLCC",
        'if not exist "%~dp0.venv\\Scripts\\python.exe" goto notinstalled',
        # 이미 실행 중이면(8501 응답) 새로 띄우지 않고 브라우저만 연다 → 포트 충돌 오류 방지
        "powershell -NoProfile -Command \"try{$null=Invoke-WebRequest 'http://127.0.0.1:8501/_stcore/health' -UseBasicParsing -TimeoutSec 2; exit 0}catch{exit 1}\"",
        "if %errorlevel%==0 goto running",
        'cd /d "%~dp0app"',
        "echo Starting GreenLCC ... close this window to stop the program.",
        "echo The browser opens when the program is ready. If it does not, type http://localhost:8501 in the address bar.",
        f'start "" /b powershell -NoProfile -WindowStyle Hidden -Command "{WAIT}"',
        '"%~dp0.venv\\Scripts\\python.exe" -m streamlit run app.py --server.port 8501 --server.address localhost --server.headless true --browser.gatherUsageStats false',
        "echo.",
        "echo [GreenLCC] The program has stopped. If you see an error above, run the environment check described in README.md.",
        "pause",
        "exit /b 0",
        ":running",
        "echo [GreenLCC] Already running - opening http://localhost:8501 in the browser.",
        'start "" http://localhost:8501',
        "exit /b 0",
        ":notinstalled",
        "echo [GreenLCC] Not installed yet. Please double-click GreenLCC_Setup.bat first, then start again.",
        "pause",
        "exit /b 1",
    ],
    "GreenLCC_Setup.bat": [
        "@echo off",
        "rem GreenLCC first-time setup - double-click. No administrator rights needed.",
        "rem Creates .venv, installs Python packages, downloads EnergyPlus 26.2.0 and weather data (about 300 MB).",
        "title GreenLCC Setup",
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\\setup.ps1"',
        "echo.",
        "pause",
    ],
    "GreenLCC_CFD_Setup.bat": [
        "@echo off",
        "rem GreenLCC CFD setup - double-click. Installs OpenFOAM inside WSL Ubuntu (about 450 MB).",
        "rem Requires WSL + Ubuntu first: run 'wsl --install -d Ubuntu' in an administrator PowerShell, then reboot.",
        "title GreenLCC CFD Setup",
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\\setup_cfd.ps1"',
        "echo.",
        "pause",
    ],
}
for name, lines in FILES.items():
    data = ("\r\n".join(lines) + "\r\n").encode("ascii")          # ASCII 가 아니면 여기서 오류 → 한글이 들어가는 것을 막는다
    with open(os.path.join(ROOT, name), "wb") as f:
        f.write(data)
    print("wrote", name, len(data), "bytes")
