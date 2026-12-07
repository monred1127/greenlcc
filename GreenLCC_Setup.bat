@echo off
rem GreenLCC first-time setup - double-click. No administrator rights needed.
rem Creates .venv, installs Python packages, downloads EnergyPlus 26.2.0 and weather data (about 300 MB).
title GreenLCC Setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\setup.ps1"
echo.
pause
