# 외부 코드·데이터 출처와 이용 조건 (NOTICE)

확인일 2026-11-11. 라이선스 문구는 각 프로젝트의 공식 배포본·문서를 기준으로 적었으며, 공개 전에 최신 조건을 다시 확인하세요.

## 1. 프로젝트 라이선스 — MIT (2026-12-07 결정)
이 저장소의 자체 코드(`app/`, `tests/`, `tools/`)와 문서는 **MIT 라이선스**입니다([LICENSE](LICENSE)). 누구나 사용·수정·재배포·판매할 수 있으며, 저작권 표시와 라이선스 문구를 유지해야 합니다. 보증은 없습니다.

실행에 필요한 의존성은 모두 허용적(permissive) 라이선스라 MIT와 충돌하지 않습니다.
데이터 파일(`app/data/*.json`)에는 공개 법규·요금·통계에서 옮긴 수치와 추정값이 섞여 있습니다. 원 자료의 저작권·이용 조건은 각 출처를 따르며, 수치의 정확성은 보증하지 않습니다.

## 2. 실행에 필요한 외부 소프트웨어 (저장소에 포함하지 않고 설치 스크립트가 내려받음)
| 이름 | 용도 | 라이선스 | 받는 곳 |
|---|---|---|---|
| EnergyPlus 26.2.0 | 건물 에너지 해석 엔진 | BSD-3 계열(EnergyPlus 라이선스, 배포본 `LICENSE.txt`) | https://github.com/NatLabRockies/EnergyPlus/releases/tag/v26.2.0 |
| Python 패키지: streamlit(Apache-2.0), pandas·numpy·scipy(BSD-3), plotly(MIT), matplotlib(PSF 계열), openpyxl(MIT), XlsxWriter(BSD-2), reportlab(BSD), numpy-financial(BSD-3), requests(Apache-2.0), folium(MIT), streamlit-folium(MIT), shapely(BSD-3), pyproj(MIT), trimesh(MIT), mapbox_earcut(ISC) | 화면·계산·보고서·지도·형상 | 괄호 안 | PyPI (`requirements.txt`) |

개발 중 문서 추출에만 쓴 PyMuPDF(AGPL-3.0)는 프로그램 실행에 필요하지 않으며 `requirements.txt` 에 넣지 않았습니다(`tools/parse_icode_chart.py` 만 사용).

## 3. 실행 중 이용하는 공개 서비스·데이터 (재배포하지 않음)
| 서비스 | 용도 | 이용 조건 |
|---|---|---|
| OpenStreetMap 타일·Nominatim·Overpass | 지도, 주소 검색, 주변 건물 | 데이터 © OpenStreetMap contributors, ODbL. Nominatim 이용정책(초당 1회 이하, 식별 가능한 User-Agent) 준수. 대량·상업 이용 시 자체 서버 필요 |
| Esri World Imagery | 위성사진 배경(선택) | Esri 이용약관·출처 표기 필요. 공개 배포·상업 이용 전에 약관 확인 필요 |
| Open-Meteo Elevation API | 표고 | 비상업 무료(CC BY 4.0 데이터). 상업 이용은 유료 플랜 |
| Climate.OneBuilding.Org | 기상 파일(EPW)·관측소 목록·ASHRAE 설계조건(파일 머리말) | 무료 공개. 원자료별 조건이 다르므로 파일을 저장소에 재배포하지 않고 설치 시 내려받음 |
| PDOK Kadastrale kaart (Kadaster) | 네덜란드 지적 필지 | 요금 없음, CC0 1.0 (서비스 메타데이터 확인) |

## 4. 저장소에 포함된 데이터의 출처
- 법규·요금·배출계수·단가·인증 기준 요약: 항목별 출처와 상태(공식/문헌/2차 인용/추정)를 각 JSON의 `source`·`status` 필드와 [docs/근거자료_출처.md](docs/근거자료_출처.md)에 기록.
- 인증 기준(`app/data/certifications.json`): LEED(USGBC), G-SEED(한국), BREEAM-NL(DGBC/BRE)의 공개 기준에서 **항목 이름·배점 구조를 요약**한 것입니다. 기준서 원문은 포함하지 않았습니다. LEED®, BREEAM® 등은 각 기관의 상표이며 이 프로그램은 해당 기관과 무관합니다.
- 실제 프로젝트 검증 자료(`app/data/validation_projects.json`): 공개 보고서·통계의 수치와 출처 링크.
- 내재탄소 벤치마크: RIBA 2030 Climate Challenge v2(2021)의 수치 인용.
- **사용하지 않은 자료**: ICE Database(Circular Ecology)는 2026-09-30부터 교육 외 사용이 금지되어 사용하지 않았습니다.
- ASHRAE 설계조건: EPW 파일 머리말에 수록된 값을 읽어 표시합니다(ASHRAE Handbook 원자료는 유료이며 포함하지 않음).

## 5. 참고한 프로그램
아래 6절의 계산 절차를 제외하면 다른 프로그램의 코드·화면·데이터는 사용하지 않았고, 공개된 기능 설명에서 목적과 원리만 참고했습니다. 목록과 확인 날짜는 [docs/유사프로그램_기능비교.md](docs/유사프로그램_기능비교.md).

## 6. 옮겨 구현한 오픈소스 계산 절차 (v4 이후)
| 이름 | 사용한 부분 | 라이선스·저작권 | 위치 |
|---|---|---|---|
| OpenFOAM v2512 (ESI/OpenCFD) | CFD 엔진(WSL 에서 실행, 저장소에 포함하지 않음, `GreenLCC_CFD_Setup.bat` 이 공식 apt 저장소에서 설치) | GPL-3.0 | https://www.openfoam.com |
| pythermalcomfort 4.8.1 | SET(Gagge 2절점)·냉각효과·ASHRAE 55-2023 PMV·SolarCal(투영면적 계수표 포함)·적응형 쾌적·이동평균 계산 절차를 Python 으로 옮겨 구현(패키지는 설치하지 않음) | MIT License, Copyright (c) 2019 Federico Tartarini | `app/core/comfort.py` |
| validation-data-comfort-models v1.1.0 | 열쾌적 계산 검증 기준값(ASHRAE 55 2017 수록값 등)을 시험 코드에 수록 | 저장소 공개 데이터(F. Tartarini) | `tests/t_cfd.py` |

MIT License 전문(pythermalcomfort): Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
