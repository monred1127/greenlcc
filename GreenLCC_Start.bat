@echo off
rem GreenLCC launcher - double-click to start. The browser opens at http://localhost:8501
rem NOTE: keep this file ASCII-only with CRLF line endings (see tools\write_launchers.py).
title GreenLCC
if not exist "%~dp0.venv\Scripts\python.exe" goto notinstalled
powershell -NoProfile -Command "try{$null=Invoke-WebRequest 'http://127.0.0.1:8501/_stcore/health' -UseBasicParsing -TimeoutSec 2; exit 0}catch{exit 1}"
if %errorlevel%==0 goto running
cd /d "%~dp0app"
echo Starting GreenLCC ... close this window to stop the program.
echo The browser opens when the program is ready. If it does not, type http://localhost:8501 in the address bar.
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 90;$i++){try{$null=Invoke-WebRequest 'http://127.0.0.1:8501/_stcore/health' -UseBasicParsing -TimeoutSec 2; Start-Process 'http://localhost:8501'; break}catch{Start-Sleep -Seconds 1}}"
"%~dp0.venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501 --server.address localhost --server.headless true --browser.gatherUsageStats false
echo.
echo [GreenLCC] The program has stopped. If you see an error above, run the environment check described in README.md.
pause
exit /b 0
:running
echo [GreenLCC] Already running - opening http://localhost:8501 in the browser.
start "" http://localhost:8501
exit /b 0
:notinstalled
echo [GreenLCC] Not installed yet. Please double-click GreenLCC_Setup.bat first, then start again.
pause
exit /b 1
