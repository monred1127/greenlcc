@echo off
rem GreenLCC CFD setup - double-click. Installs OpenFOAM inside WSL Ubuntu (about 450 MB).
rem Requires WSL + Ubuntu first: run 'wsl --install -d Ubuntu' in an administrator PowerShell, then reboot.
title GreenLCC CFD Setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\setup_cfd.ps1"
echo.
pause
