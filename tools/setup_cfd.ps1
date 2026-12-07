# GreenLCC CFD(OpenFOAM) 설치 스크립트 (Windows PowerShell 5.1 이상)
#   전제: WSL2 + Ubuntu 가 설치되어 있어야 함(관리자 PowerShell 에서 'wsl --install -d Ubuntu' → 재부팅 → 사용자 생성).
#   1) WSL·Ubuntu 확인(없으면 설치 방법만 안내하고 종료 - 시스템 설정을 자동으로 바꾸지 않음)
#   2) Ubuntu 안에 openfoam.com 공식 저장소의 OpenFOAM 설치(tools/setup_cfd.sh, root 로 실행 → Ubuntu 암호 불필요)
#   3) GreenLCC 에서 쓰는 설정 파일(app/data/cfd_env.json) 기록
# 사용: GreenLCC_CFD_Setup.bat 더블클릭  (또는 powershell -ExecutionPolicy Bypass -File tools\setup_cfd.ps1 [-Version 2512])
param([string]$Version = "2512")
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:WSL_UTF8 = "1"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
function Step($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Cyan }
function Fail($t) { Write-Host "[중단] $t" -ForegroundColor Red; exit 1 }

Step "1. WSL 과 Ubuntu 확인"
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Fail "WSL 이 없습니다. 관리자 PowerShell 에서 'wsl --install -d Ubuntu' 를 실행하고 재부팅한 뒤 다시 실행하세요."
}
$names = @(wsl.exe -l -q 2>$null | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ })
$distro = $names | Where-Object { $_ -match '^Ubuntu' } | Select-Object -First 1
if (-not $distro) {
    Fail "WSL 에 Ubuntu 가 없습니다. 관리자 PowerShell 에서 'wsl --install -d Ubuntu' 를 실행하고, 재부팅 후 Ubuntu 창에서 사용자 이름·암호를 만든 뒤 다시 실행하세요."
}
Write-Host "사용할 배포판: $distro"

Step "2. OpenFOAM v$Version 설치 (약 450 MB 내려받기, 몇 분 걸립니다)"
$sh = Join-Path $Root "tools\setup_cfd.sh"
$txt = [IO.File]::ReadAllText($sh) -replace "`r`n", "`n"          # bash 는 CRLF 를 읽지 못함
[IO.File]::WriteAllText($sh, $txt, (New-Object System.Text.UTF8Encoding($false)))
$wsh = (wsl.exe -d $distro -- wslpath -a ($sh -replace '\\', '/')).Trim()
wsl.exe -d $distro -u root --exec bash $wsh $Version
if ($LASTEXITCODE -ne 0) { Fail "OpenFOAM 설치에 실패했습니다(코드 $LASTEXITCODE). 인터넷 연결을 확인하고 다시 실행하세요." }

Step "3. GreenLCC 설정 기록"
$cfg = @{ distro = $distro; version = $Version; foam_etc = "/usr/lib/openfoam/openfoam$Version/etc/bashrc" } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $Root "app\data\cfd_env.json"), $cfg, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "app\data\cfd_env.json 기록"

Step "4. 동작 확인"
& (Join-Path $Root ".venv\Scripts\python.exe") -c "import sys; sys.path.insert(0, r'$Root\app'); from core import foam; s=foam.status(); print(s['message'])"
Write-Host ""
Write-Host "CFD 설치가 끝났습니다. GreenLCC 를 다시 시작하면 화면 7(CFD 환경 검증)을 쓸 수 있습니다." -ForegroundColor Green
exit 0
