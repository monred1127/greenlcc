# GreenLCC 개발 설명서

이 문서는 코드를 처음 보는 사람이 구조와 계산 과정을 이해하고 고칠 수 있도록 쓴 것입니다. 내용은 2026-11-20 시점(v4, CFD 연동)의 코드와 일치합니다.

## 1. 사용 기술과 선택 이유
| 기술 | 용도 | 선택 이유 |
|---|---|---|
| Python 3.10 | 전체 | 과학 계산·데이터 라이브러리가 풍부하고 설치가 쉬움 |
| Streamlit 1.65 | 화면(UI) | 웹 프런트엔드 코드 없이 Python만으로 입력 화면·표·그래프를 만들 수 있음. 로컬 브라우저에서 실행 |
| EnergyPlus 26.2.0 (epJSON 입력) | 정밀 에너지 해석 | 공개·검증된 해석 엔진. 포터블 zip이라 관리자 권한 없이 설치. epJSON은 Python dict로 바로 만들 수 있음 |
| numpy / pandas / scipy | 간편 열수지 모델, 격자 탐색, 표 처리 | 8,760시간·수만 조합 계산을 벡터 연산으로 수 초에 처리 |
| plotly / matplotlib | 화면 그래프 / PDF 그래프 | 대화형과 인쇄용을 구분 |
| openpyxl·XlsxWriter / reportlab | Excel(수식 포함)·PDF 보고서 | 검토자가 수식을 추적할 수 있는 Excel 필요 |
| folium + streamlit-folium | 지도(Leaflet), 대지 경계 그리기 | 인증키 없는 OpenStreetMap 타일 사용 가능 |
| shapely / pyproj / trimesh / mapbox_earcut | 필지·평면 다각형, 측지 면적, STL 분석, 삼각분할 | 형상 처리를 직접 구현하지 않기 위해 |
| SQLite | 관측소 4.1만 건, 부지·대안 저장 | 설치가 필요 없는 파일 DB |

외부 라이브러리는 화면·수치 연산·파일 형식·지도·형상 처리와 해석 엔진을 맡고, **건물 모델 생성, 간편 열수지, 요금·경제성·탄소·법규·인증·최적화 로직은 모두 자체 구현**입니다(`app/core/`).

## 2. 전체 구조
```
app/
  app.py            화면 라우터(사이드바 7개 화면) + 화면 2 상세 입력 + 기존 인증 분석 화면(화면 5·7 안)
  ui_common.py      공통 도우미(입력 사본 raw, 서명 sig, 위젯 키 wkey, 통화·판정 표)
  ui_site.py        화면 1(부지·기후·법규)·화면 2(건물 모델·STL·규모 후보)
  ui_design.py      화면 3(기준안)·4(옵션)·5 요약(경제성·탄소)·6(최적화)·7(보고서), 미래 기후 민감도
  ui_presets.py     선택값(프리셋)·건물 수준·대표 예시
  core/             계산 엔진 (아래 표)
  data/             JSON 데이터(기본값·요금·법규·단가·인증·배출계수·선택값) — 모든 값에 source/status
tests/              검증 스크립트      tools/  설치·데이터 준비·점검 스크립트      examples/  예제 입력
```

### core 모듈
| 모듈 | 역할 | 주요 함수 |
|---|---|---|
| `db.py` | 경로 상수, JSON 로더, 도시 조회 | `load`, `city`, `EPLUS_DIR`, `WEATHER_DIR` |
| `sitedb.py` | SQLite: 관측소·부지·대안 | `import_stations`, `nearest_stations`, `save_site`, `save_alternative` |
| `site.py` | 부지 조회 | `geocode`, `reverse`, `elevation`, `rank_stations`, `ensure_epw`, `pick_ashrae_station`, `nl_parcel`, `nearby_buildings`, `zoning_check`, `build_site` |
| `weather.py` | EPW 읽기(8,760시간), 경사면 일사, 기후대 | `Weather`, `resolve_epw` |
| `climate.py` | ASHRAE 설계조건(EPW 머리말), N년 극한, 습공기 | `parse_design_conditions`, `gumbel_factor`, `design_options`, `representativeness` |
| `shapes.py` | 평면 다각형, 외주부/내주부 존, STL 분석 | `footprint`, `facades`, `zone_polys`, `analyze_stl` |
| `massing.py` | 법규 범위 내 규모 후보 | `limits`, `at_floors`, `candidates` |
| `building.py` | 입력 구조, 기본값 보완, 형상 수량, 설계 변수 | `default_inputs`, `complete_inputs`, `geometry`, `make_design`, `apply_levels` |
| `energy.py` | 스케줄, 간편 모델(월간 열수지→시간별), 공조 2차측, 열원, 태양광 | `schedules`, `thermal_quick`, `air_side`, `plant`, `pv_hourly`, `summarize` |
| `eplus.py` | EnergyPlus 모델(epJSON) 생성·실행·결과 수집 | `build_model`, `run`, `parse_csv`, `design_day_loads` |
| `tariff.py` | 요금제(한전 일반용·주택용 누진, 미국·네덜란드), 가스 | `bill`, `kr_resi_total` |
| `ess.py` | 축전지 운전 | `dispatch` |
| `costs.py`, `economics.py` | 공사비·증감 공사비, 현금흐름·NPV·IRR·회수·LCC·SIR·AIRR | `cashflows`, `indicators` |
| `carbon.py` | 생애주기 탄소(운영+내재) | `operational`, `embodied_intensity`, `lifecycle` |
| `future.py` | 미래 기후(기온 상승) 민감도 | `shifted_epw`, `freeze_design`, `sensitivity` |
| `design.py` | 설계안 1개 해석과 대안 비교 | `simulate`, `capex_delta`, `compare`, `lcc_alone` |
| `regulations.py`, `codecheck.py` | 법규 지표(ZEB·BENG 등), 항목별 4단계 판정 | `applicable_codes`, `envelope_limits`, `check` |
| `grid.py`, `optimize.py`, `optimizer.py` | 조합 격자 탐색, 목표별 최적·파레토, 인증 등급별 조합 | `Grid`, `optimize.run`, `pick`, `pareto`, `verify` |
| `scoring.py`, `analysis.py`, `uncertainty.py` | 인증 점수·등급, 등급별 경제성, 민감도·불확실성·실측 보정 | `analysis.run_analysis`, `analysis.recommend` |
| `reports.py`, `reports_v2.py`, `charts.py`, `inputs_io.py` | 보고서(Excel·PDF), 입력 템플릿 | `excel`, `pdf` |
| `foam.py` (v4) | OpenFOAM(WSL) 실행기: 설치 상태, dict → OpenFOAM 사전 형식, 케이스 실행·캐시, 잔차·수렴 판정 | `status`, `foam_file`, `run_case`, `convergence`, `convergence_averaged` |
| `comfort.py` (v4) | 열쾌적 지표(ISO 7730 PMV/PPD·DR·수직 온도차, ASHRAE ADPI, 공기교환 효율) | `pmv_ppd`, `draft_rate`, `summarize` |
| `cfd_indoor.py` (v4) | 실내 대표실 CFD(buoyantSimpleFoam): 사양·케이스 생성·결과 해석·쾌적 판정 | `room_spec`, `build_case`, `analyze`, `judge`, `run` |
| `cfd_outdoor.py` (v4) | 실외 풍환경 CFD(simpleFoam·대기경계층·snappyHexMesh): 외벽 Cp, Lawson 풍쾌적, 자연환기 가능 시간 | `wind_rose`, `build_case`, `facade_cp`, `comfort_map`, `run` |
| `cfd_verify.py` (v4) | 최적화 상위 후보 CFD 검증·최종안 선정, CFD 기반 추가 절약안, 백그라운드 작업 | `verify_top`, `extra_measures`, `start_job` |
| `cfd_plots.py` (v4) | CFD 결과 그림(화면·보고서 공용 PNG) | `plane_panels`, `section_panel`, `cp_panel`, `lawson_panel` |

## 3. 데이터 흐름 (입력 → 결과)
1. **입력** `st.session_state.inp` (dict: project / geometry / envelope / systems / operation / site / econ …). 비운 값은 `None`.
2. **기본값 보완** `building.complete_inputs(inp)` — 국가·기후대·용도에 따라 `data/defaults.json`, `regulations.json` 에서 채우고, 채운 항목마다 (값, 출처, 상태)를 `_assumptions` 에 기록 → 화면 3 "기본 사양 제안".
3. **형상** `building.geometry()` → `shapes.footprint/facades` (면적·체적·방위별 벽·창).
4. **설계 변수** `building.make_design()` → 해석용 dict `d` (U값, 효율, 스케줄 종류, 환기량 …).
5. **해석** `design.simulate(inp, mode)`
   - `detailed`: `eplus.build_model(d, wx)` 가 epJSON을 만들어 `EnergyPlus/energyplus.exe` 실행 → 존별 시간별 부하(IdealLoads) 수집 → `energy.air_side`(공조방식 보정) → `energy.plant`(열원 효율·보조동력) → 용도별 최종에너지.
   - `quick`: `energy.thermal_quick`(월간 열수지) → 같은 2차측·열원 계산. 결과의 `source` 에 "간편모델"/"EnergyPlus"가 표시됨.
   - 설계일 최대부하: `eplus.design_day_loads` (선택한 ASHRAE 조건·N년 극한을 `SizingPeriod:DesignDay` 로).
6. **요금** `tariff.bill()` → 연간 에너지 비용. **탄소** `grid`/`carbon` → 배출계수 적용. **법규 지표** `regulations`.
7. **대안 비교** `design.compare(base, alt)` → `capex_delta`(바뀐 사양의 물량×단가) + `economics.indicators`(10/20/30년).
8. **최적화** `optimize.run` → `grid.Grid`: EnergyPlus 기준안 시간별 부하 × (간편 모델 조합/기준 비율)로 전 조합을 추정(`_blend`), 목표별 선택 후 `verify` 로 EnergyPlus 재해석.
9. **CFD 검증(v4, 화면 7)** `cfd_verify.verify_top` → 후보별 `eplus.room_conditions`(설계일 해석에서 면적당 현열부하 최대 외주부 존의 창·외벽 실내 표면온도, 투과 일사, 현열부하) → `cfd_indoor.room_spec`(대표실 6 m × 외주부 깊이, 급기 방식·급기온도 결정) → `foam.run_case`(WSL 내부에서 blockMesh·topoSet·createPatch·buoyantSimpleFoam 병렬) → `cfd_indoor.analyze`(반복 후반 평균장의 1.1 m·0.1 m 단면 → PMV/PPD·DR·수직 온도차·ADPI·공기연령·열수지) → `judge`. 통과 후보 중 20년 LCC 최소가 최종안. `extra_measures` 는 `eplus.build_model` 의 `natvent`·`fans` 선택 기능으로 연간 절감액을 계산하고 실내 CFD 로 쾌적을 확인. 실외는 `cfd_outdoor.run`(풍향별 snappyHexMesh·simpleFoam) → Cp·풍쾌적·ΔCp(자연환기 유효계수).
10. **보고서** `reports_v2.collect(…, cfd=)` → `excel`(CFD 시트 4종), `pdf`(7장).

화면은 해석 결과를 `st.session_state` (기준안 `base`, 대안 `alts`)와 SQLite(`alternatives`)에 저장합니다. 입력이 바뀌면 `ui_common.sig()` 서명이 달라져 "다시 해석 필요"가 표시됩니다.

## 4. 연결 방식
- **지도**: `ui_site._map_tab` — folium 지도 + Draw 플러그인. 클릭 좌표·그린 다각형을 `st_folium` 이 돌려줌 → `site.build_site(lat, lon, boundary)`.
- **행정구역·표고**: `site.reverse`(Nominatim), `site.elevation`(Open-Meteo). 한국 지역 구분은 주소 문자열로 `site.kr_region`.
- **공식 필지(네덜란드)**: `site.nl_parcel` — PDOK WFS `kadastralekaart:Perceel` 를 좌표 주변 bbox로 조회, 좌표를 포함하는 필지의 등록 면적·경계. 지도에 그린 경계와 출처를 구분(`site["boundary_source"]`).
- **기상 파일**: `site.rank_stations`(거리+표고차 점수) → `site.ensure_epw`(OneBuilding zip 내려받기). 연간 해석은 EPW 8,760시간, 설계용 조건은 EPW 머리말 `DESIGN CONDITIONS` 를 `climate.parse_design_conditions` 로 읽음. **N=20/50은 연 극한 건구온도의 재현기간(년)** 이며 `SizingPeriod:DesignDay` 에만 사용.
- **SketchUp**: SketchUp Free가 내보낼 수 있는 STL만 지원. `shapes.analyze_stl` 이 단위 추정·축·닫힘(watertight)·법선 검사 후 바닥 외곽선을 추출해 평면 다각형으로 변환(층별 동일 평면의 압출체로 단순화). 형상 불러오기 성공과 해석 모델 생성 성공은 화면에서 따로 표시.
- **OpenFOAM (v4)**: WSL 배포판 `Ubuntu` 의 `/usr/lib/openfoam/openfoam2512` (설치: `GreenLCC_CFD_Setup.bat` → `tools/setup_cfd.ps1` → `tools/setup_cfd.sh` 를 WSL root 로 실행, 설정은 `app/data/cfd_env.json`). `foam.run_case` 가 케이스를 `runs/cfd/<tag>_<해시>/case` 에 쓰고 `run.sh` 를 `wsl --exec bash` 로 실행 — 계산은 WSL 내부 `~/greenlcc_cases/` 에서(Windows 디스크 직접 계산은 느림), 로그·postProcessing 만 되가져옴. 같은 해시는 다시 계산하지 않음. `etc/openfoam` 은 셸 실행용이라 source 하면 셸이 끝나므로 `etc/bashrc` 를 불러온다.
- **EnergyPlus**: `eplus.build_model` 이 실행 폴더(`runs/` 아래)에 epJSON 입력을 쓰고 `eplus.run` 이 `EnergyPlus/energyplus.exe` 를 실행, `eplus.parse_csv` 가 시간별 출력(csv)을 읽음. 실행 파일이 없거나 실패하면 오류 로그를 결과에 담고 간편 모델로 대체하며 `source` 로 구분.
- **법규 데이터**: `data/regulations.json`(한국 별표1 지역별 U값·ZEB, 미국 주별 채택 코드, 네덜란드 BENG·외피) → `codecheck.check` 가 항목별로 기준 충족/미충족/정보 부족/추가 검토 필요를 판정.

## 5. 계산 방법과 가정 (요약)
- **간편 열수지**: 월별 전열·침기·환기 손실과 일사·내부 발열 이득의 이용률법 → 시간별 분배. VAV 재열은 최소풍량(30%) 과냉각분을 재열로 계산(설계풍량은 설계 최대 냉방부하로 제한).
- **요금**: 실제 요금 구조(기본요금·계절·시간대·누진·상계)를 월별로 계산. `data/tariffs.json`.
- **LCC**: `LCC = 초기 건축비 + 증감 공사비 + PV(에너지·물) + PV(유지관리·교체) − PV(잔존가치)`. 할인율·물가·에너지 상승률은 `econ` 입력. 교체는 부품 수명마다, 잔존가치는 남은 수명 비례.
- **SIR·AIRR** (NIST Handbook 135): `SIR = PV(운영 절감) ÷ PV(초기투자+교체−잔존가치)`, `AIRR = (1+r)·SIR^(1/N) − 1`. 구현 `economics.indicators`.
- **탄소**: 운영탄소 = 에너지원별 사용량 × `data/factors.json` 배출계수(기간 고정). 내재탄소 = 건물 유형별 벤치마크(kgCO₂e/m², RIBA 2030 Climate Challenge, RICS 모듈 A1–A5·B1–B5·C1–C4) × 연면적 — 자재 물량 계산이 아닌 **추정**. 구현 `carbon.lifecycle`.
- **인증**: 설계 조합별로 인증 항목 취득 가능 점수를 계산해 등급을 추정(`scoring.py`). 서로 다른 인증 점수를 환산하지 않고 인증별로 따로 계산.
- **미래 기후**: EPW 건구·노점온도 +ΔT (균일) — 시나리오가 아닌 민감도. 구현 `future.py`.
- 모든 기본값·단가·계수의 출처와 상태는 [docs/근거자료_출처.md](docs/근거자료_출처.md).

## 6. 기능별 구현 위치
| 기능 | 화면 | 파일·함수 |
|---|---|---|
| 지도 부지 선택·경계 그리기 | 1 | `ui_site._map_tab`, `site.build_site` |
| ASHRAE 설계기후·N년 극한 | 1 | `ui_site.render_climate`, `climate.design_summary/design_options` |
| 네덜란드 공식 필지 | 1 | `site.nl_parcel`, `ui_site.page_site`(대지 경계 칸) |
| 용도지역·건폐율/용적률 | 1, 2 | `site.KR_ZONING`, `site.zoning_check` |
| 법규 범위 내 규모 후보 | 2 | `massing.candidates`, `ui_site._massing_block` |
| 선택값·수준·대표 예시 | 2, 4 | `ui_presets.pick/level_block/starter_block`, `data/presets.json` |
| STL 가져오기 | 2 | `ui_site._stl_block`, `shapes.analyze_stl` |
| 기준 설계안·법규 판정 | 3 | `ui_design.page_baseline`, `design.simulate`, `codecheck.check` |
| 미래 기후 민감도 | 3 | `ui_design.future_block`, `future.sensitivity` |
| 설계 옵션·대안 | 4 | `ui_design._option_form/page_options`, `design.compare` |
| 경제성·SIR·AIRR·탄소 | 5 | `ui_design.econ_overview/carbon_overview`, `economics.indicators`, `carbon.lifecycle` |
| 인증 등급별 경제성 | 5 | `app.py`(legacy 블록 "2"~"4"), `analysis.run_analysis` |
| 자동 최적화 | 6 | `ui_design.page_optimize`, `optimize.py`, `grid.py` |
| CFD 실외 풍환경·실내 쾌적·상위 후보 검증·추가 절약안 | 7 | `ui_cfd.py`, `cfd_outdoor.py`, `cfd_indoor.py`, `cfd_verify.py`, `comfort.py`, `foam.py` |
| 보고서 | 8 | `ui_design.page_report`, `reports_v2.py`, `reports.py` |

## 7. 개발 단계별 코드 구분
| 단계 | 시기 | 추가·수정한 것 |
|---|---|---|
| v1 | 2026-10-31 | 인증 등급별 초기투자비·LCC: `analysis`, `scoring`, `optimizer`, `grid`, `energy`, `eplus`, `tariff`, `costs`, `economics`, `regulations`, `reports`, `uncertainty` |
| v1 검증 | 2026-11-01 | 실제 프로젝트 7건 검증에 따른 모델 수정(VAV 재열, DOAS, 스케줄 등), `validation_projects.json`, `tests/validate_projects.py` |
| v2 | 2026-11-10~11 | 7개 화면, 지도·부지(`site`, `sitedb`), ASHRAE 기후(`climate`), 형상(`shapes`), 주거 모델, 설계 대안(`design`), 최적화(`optimize`), 법규 판정(`codecheck`), `reports_v2`, `ui_*.py` |
| v2.1 | 2026-11-11 | 선택값(`ui_presets`, `presets.json`), 용도지역 입력 오류 수정, 주변 건물 조회 서버 3곳 순차 시도 |
| **v3** | 2026-11-11 | 간편 모드 VAV 재열 수정(`energy.air_side`), 생애주기 탄소(`carbon`), SIR·AIRR(`economics`), 규모 후보(`massing`), 네덜란드 필지(`site.nl_parcel`), 미래 기후 민감도(`future`), 설치 자동화(`tools/setup.ps1`, `fetch_data.py`, `check_env.py`), 공유용 문서 |
| **v4** | 2026-11-19 | OpenFOAM CFD 연동: `foam`, `comfort`, `cfd_indoor`, `cfd_outdoor`, `cfd_verify`, `cfd_plots`, `ui_cfd`(화면 7, 보고서는 화면 8), `eplus.room_conditions`·`build_model(natvent/infil_wind/fans)`, `site.nearby_footprints`, `reports_v2` CFD 절, 설치 `tools/setup_cfd.*`, `GreenLCC_CFD_Setup.bat`, 시험 `tests/t_cfd.py`·`t_cfd_run.py` |
다른 프로그램에서 참고한 기능과 반영 방식은 [CHANGELOG.md](CHANGELOG.md)의 표에 있습니다.

## 8. 테스트
가상환경의 Python으로 실행합니다(`.venv\Scripts\python.exe tests\<파일>`). 결과는 `outputs/validation/` 에 저장됩니다.
| 스크립트 | 내용 | 2026-11-11 결과 |
|---|---|---|
| `validate.py` | 산식·점수·최적화 일관성 | 실패 0 |
| `robustness.py` | 용도×국가×모드 경계값·비정상 입력 | CHANGELOG 참조 |
| `validate_projects.py <app> <tag> both` | 실제 프로젝트 7건(간편+정밀 14회) | CHANGELOG 참조 |
| `validate_resi.py`, `validate_costs.py` | 주거 통계 5건, 요금·공사비 | v2 검증보고서 |
| `t_presets.py` | 선택값 데이터 828건 점검 | 실패 0 |
| `t_v3_features.py --eplus --net` | SIR·AIRR 손계산, 탄소 항등식·출처값, 규모 후보, VAV 수정(EnergyPlus 대조), PDOK 필지, 미래 기후 | 59건, 실패 0 |
| `tools/check_env.py --net --run` | 설치 환경·외부 서비스·예제 해석 | 정상 |
| `t_ui_flow.py --net` | 화면 흐름(Streamlit AppTest): 부지·용도지역·네덜란드 필지 → 예시·규모 후보 → 기준안 EnergyPlus → 미래 기후 → 대안 → 경제성·탄소 → 화면 6·7 | 37건, 실패 0 |
지도 클릭·그리기, 파일 업로드, 보고서 내려받기 버튼은 자동 시험 범위 밖입니다(브라우저에서 수동 확인).

## 9. 알려진 한계
[docs/v2_확장기능_검증보고서.md](docs/v2_확장기능_검증보고서.md)와 CHANGELOG의 "미구현 기능" 참조. 구조상 알아 둘 점:
- Streamlit은 수정한 모듈을 안정적으로 다시 읽지 않으므로 코드를 고친 뒤에는 프로그램을 재시작해야 합니다.
- `number_input` 은 value·min·step의 자료형이 섞이면 오류를 냅니다(정수로 저장된 값은 float로 변환).
- 위젯 키는 `ui_common.wkey()` 로 버전(`wver`)을 붙입니다. 입력을 코드에서 바꾼 뒤에는 `wver` 를 올려야 화면에 반영됩니다.

## 10. 수정·확장 방법
- **기본값·단가·요금·법규 수치 갱신**: `app/data/*.json` 의 값과 `source`·`status` 를 함께 고칩니다. 코드 수정이 필요 없습니다.
- **선택값 추가**: `data/presets.json` 의 `fields` 에 옵션(`name`, `v`, `src`, `st`)을 추가 → `tests/t_presets.py` 실행.
- **새 국가 추가**: `cities.json`(도시·EPW), `defaults.json`(기준 사양), `regulations.json`(외피 기준·지표), `tariffs.json`(요금), `factors.json`(배출계수·1차에너지), `measures.json`·`costs.json`(단가) 에 국가 코드 항목을 추가하고 `site.SUPPORTED`, `codecheck.applicable_codes` 에 연결. 지원하지 않는 국가는 기후만 표시하도록 되어 있습니다.
- **새 설계 옵션**: `building.make_design`(변수 반영) → `energy`/`eplus`(물리 반영) → `design.capex_delta`(단가) → `ui_design._option_form`(화면). 최적화에 넣으려면 `measures.json` 의 축에 수준을 추가.
- **한국 공식 필지 연동(미구현)**: `site.nl_parcel` 과 같은 형태의 `kr_parcel(lat, lon, key)` 를 만들고 `build_site` 의 국가 분기에 추가하면 됩니다(브이월드 인증키 필요).
- 계산 로직을 고친 뒤에는 `validate.py`, `robustness.py`, `validate_projects.py`, `t_v3_features.py` 를 다시 돌려 결과 변화를 확인하세요.
