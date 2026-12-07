# GreenLCC 설치 스크립트 (Windows PowerShell 5.1 이상, 관리자 권한 불필요)
#   1) Python 가상환경(.venv) 생성 + 필요한 패키지 설치(requirements.txt)
#   2) EnergyPlus 26.2.0 공식 배포본 내려받기(약 254 MB, GitHub NatLabRockies/EnergyPlus 릴리스)
#   3) 기상 관측소 목록·도시 기상 파일 내려받기(Climate.OneBuilding.Org)
#   4) 환경 점검
# 사용: GreenLCC_Setup.bat 더블클릭  (또는 powershell -ExecutionPolicy Bypass -File tools\setup.ps1 [-SkipEnergyPlus] [-EnergyPlusFrom <폴더>])
param([switch]$SkipEnergyPlus, [string]$EnergyPlusFrom = "", [switch]$NoPause)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root
function Step($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Cyan }
function Fail($t) { Write-Host "[중단] $t" -ForegroundColor Red; exit 1 }

Step "0. 설치 위치 확인"
Write-Host $Root
if ($Root -match '[^\x00-\x7F]') { Write-Host "[주의] 경로에 한글 등 비영문 문자가 있습니다. EnergyPlus가 실패할 수 있으니 C:\GreenLCC 같은 영문 경로를 권장합니다." -ForegroundColor Yellow }

Step "1. Python 확인"
$py = $null
foreach ($c in @(@("py", "-3.12"), @("py", "-3.11"), @("py", "-3.10"), @("python"))) {
    try {
        $exe = $c[0]; $a = @(); if ($c.Count -gt 1) { $a = $c[1..($c.Count - 1)] }
        $v = & $exe @a -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $v -and ([version]$v -ge [version]"3.10")) { $py = $c; Write-Host "Python $v 사용 ($($c -join ' '))"; break }
    } catch {}
}
if (-not $py) { Fail "Python 3.10 이상을 찾지 못했습니다. https://www.python.org/downloads/ 에서 설치(설치 화면에서 'Add python.exe to PATH' 체크)한 뒤 다시 실행하세요." }

Step "2. 가상환경과 패키지"
$vpy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) {
    $exe = $py[0]; $a = @(); if ($py.Count -gt 1) { $a = $py[1..($py.Count - 1)] }
    & $exe @a -m venv (Join-Path $Root ".venv")
    if (-not (Test-Path $vpy)) { Fail "가상환경을 만들지 못했습니다." }
}
& $vpy -m pip install --disable-pip-version-check -q --upgrade pip
& $vpy -m pip install --disable-pip-version-check -q -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { Fail "패키지 설치에 실패했습니다. 인터넷 연결을 확인하고 다시 실행하세요." }
Write-Host "패키지 설치 완료"

Step "3. EnergyPlus 26.2.0"
$ep = Join-Path $Root "EnergyPlus"
if (Test-Path (Join-Path $ep "energyplus.exe")) { Write-Host "이미 설치되어 있습니다." }
elseif ($SkipEnergyPlus) { Write-Host "건너뜀(-SkipEnergyPlus). 간편 모드만 사용할 수 있습니다." -ForegroundColor Yellow }
elseif ($EnergyPlusFrom -and (Test-Path (Join-Path $EnergyPlusFrom "energyplus.exe"))) {
    Write-Host "기존 EnergyPlus 폴더에서 복사: $EnergyPlusFrom"
    Copy-Item -Path $EnergyPlusFrom -Destination $ep -Recurse
}
else {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/NatLabRockies/EnergyPlus/releases/tags/v26.2.0" -Headers @{ "User-Agent" = "GreenLCC-setup" }
    $asset = $rel.assets | Where-Object { $_.name -like "*Windows-x86_64.zip" -and $_.name -notlike "*HardenedRuntime*" } | Select-Object -First 1
    if (-not $asset) { Fail "EnergyPlus 배포 파일을 찾지 못했습니다. https://github.com/NatLabRockies/EnergyPlus/releases/tag/v26.2.0 에서 Windows-x86_64.zip 을 받아 '$ep' 폴더에 풀어 주세요." }
    $zip = Join-Path $Root "_energyplus.zip"
    Write-Host ("내려받는 중: {0} ({1:N0} MB) — 몇 분 걸릴 수 있습니다" -f $asset.name, ($asset.size / 1MB))
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zip -UseBasicParsing
    $tmp = Join-Path $Root "_energyplus_tmp"
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    Expand-Archive -Path $zip -DestinationPath $tmp
    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
    Move-Item -Path $inner.FullName -Destination $ep
    Remove-Item $tmp -Recurse -Force; Remove-Item $zip -Force
    if (-not (Test-Path (Join-Path $ep "energyplus.exe"))) { Fail "EnergyPlus 압축 해제 후 실행 파일을 찾지 못했습니다." }
    Write-Host "EnergyPlus 설치 완료"
}

Step "4. 기상 관측소 목록과 도시 기상 파일"
& $vpy (Join-Path $Root "tools\fetch_data.py")

Step "5. 환경 점검"
& $vpy (Join-Path $Root "tools\check_env.py")
$code = $LASTEXITCODE
Write-Host ""
if ($code -eq 0) { Write-Host "설치가 끝났습니다. GreenLCC_Start.bat 을 더블클릭하면 프로그램이 열립니다." -ForegroundColor Green }
else { Write-Host "일부 항목에 문제가 있습니다. 위의 '해결' 안내를 확인하세요." -ForegroundColor Yellow }
exit $code
