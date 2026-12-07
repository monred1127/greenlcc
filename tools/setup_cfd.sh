#!/bin/bash
# GreenLCC CFD(OpenFOAM) 설치 - WSL Ubuntu 안에서 root 로 실행된다(tools/setup_cfd.ps1 이 호출).
# openfoam.com 공식 apt 저장소를 등록하고 실행용 패키지(openfoamXXXX: 솔버·격자 도구, 약 450 MB)만 설치한다.
# 저장소 등록은 공식 add-debian-repo.sh 와 같은 동작(저장소 주소 + 서명 키)을 원격 스크립트 실행 없이 직접 수행.
set -euo pipefail
VER="${1:-2512}"
export DEBIAN_FRONTEND=noninteractive
if [ "$(id -u)" != "0" ]; then echo "[CFD 설치] root 권한이 필요합니다 (wsl -u root 로 실행)"; exit 1; fi
code="$(sed -ne 's/^UBUNTU_CODENAME=//p' /etc/os-release)"
[ -n "$code" ] || code="$(sed -ne 's/^VERSION_CODENAME=//p' /etc/os-release)"
arch="$(dpkg --print-architecture)"
echo "[CFD 설치] Ubuntu 코드명: $code / 아키텍처: $arch / OpenFOAM v$VER"

if [ -f "/usr/lib/openfoam/openfoam$VER/etc/bashrc" ] && [ -d "/usr/lib/openfoam/openfoam$VER/platforms" ]; then
  echo "[CFD 설치] OpenFOAM v$VER 이 이미 설치되어 있습니다."
else
  apt-get update -q
  apt-get install -y -q curl gnupg ca-certificates
  curl -fsSL https://dl.openfoam.com/pubkey.gpg | gpg --dearmor --yes -o /etc/apt/trusted.gpg.d/openfoam.gpg
  echo "deb [arch=$arch] https://dl.openfoam.com/repos/deb $code main" > /etc/apt/sources.list.d/openfoam.list
  apt-get update -q
  apt-get install -y -q "openfoam$VER"
fi

# 동작 확인: 환경 불러오기 + 핵심 도구 존재
# (etc/openfoam 은 셸 실행용 스크립트라 source 하면 셸이 끝남 → etc/bashrc 만 불러온다)
set +eu
. "/usr/lib/openfoam/openfoam$VER/etc/bashrc" >/dev/null 2>&1 || true
set -u
missing=0
for t in blockMesh snappyHexMesh surfaceFeatureExtract simpleFoam buoyantSimpleFoam decomposePar reconstructPar postProcess foamDictionary; do
  if command -v "$t" >/dev/null; then echo "  OK  $t"; else echo "  없음 $t"; missing=1; fi
done
command -v mpirun >/dev/null && echo "  OK  mpirun" || { echo "  없음 mpirun"; missing=1; }
if [ "$missing" = "0" ]; then echo "[CFD 설치] 완료: OpenFOAM v$VER"; else echo "[CFD 설치] 일부 도구가 없습니다"; exit 2; fi
