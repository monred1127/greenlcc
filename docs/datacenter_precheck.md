# AI 데이터센터 사전검토 (🖥️)

전력·냉각·물·탄소·비용·전원 조달·폐열·입지 점검을 한 화면에서 거르는 **스크리닝 도구**입니다. 투자·설계·인허가 자문이 아닙니다.

## 구성
- `app/core/datacenter.py` 계산 (Streamlit 의존 없음)
- `app/data/datacenter_defaults.json` 편집 가능한 예시 기본값(각 항목에 note/source)
- `app/ui_datacenter.py` `page_datacenter(inp=None)`
- `tests/test_datacenter.py` 검증 8건

## 주요 산식
- 외기냉방 비율 f: (v4.4) EPW 시간별 건구(또는 습구)온도가 방식별 기준 이하인 시간 ÷ 8760. EPW 없을 때만 월평균 외기온 + 정규분포(σ=5℃) 근사
- PUE_t = 1 + [외기냉방 가능 ? cool_econ : cool_design] + 기타손실, 연 PUE = 평균(PUE_t)
- TUE = PUE × ITUE, ITUE = 1/(1 - 서버 팬 비중) → 액체·액침냉각은 팬 전력이 줄어 TUE 개선폭이 PUE 개선폭보다 큼
- 에너지 = IT 부하 × 가동률 × 8760 × PUE, 탄소 = 에너지 × 계통계수(factors.json KR), 물 = IT 에너지 × WUE
- 연 총비용 = 전기료 + 설비투자 연환산(할인율 6%, 15년)
- 전력 확보 지연 비용 = max(0, 확보개월 - 목표개월) × 월 손실 마진
- 폐열 = IT 에너지 × 회수율 × 이용률 → 세대수 = MWh_th ÷ 8 (기본), 탄소 상쇄 = MWh_th × 지역난방 계수

## 전력계통영향평가 사전점검
참고용 자체 점검표, 공식 평가 아님; 세부 매뉴얼 2027년 초 예정, 2026-11-16 시행 운영규정 기준. 통과점수 수도권 75 / 비수도권 70. 항목(전력이용밀도, 계통 접속 여유, 지역, 재생/자가발전 비중, 폐열활용)의 배점·구간은 자체 가정입니다.

## 한계
- 출처가 없는 기본값(설비투자, WUE 일부, 전원 단가·납기, 점검표 배점, 폐열 회수율)은 편집 가능한 예시이며 실제 견적·고지서·고시로 교체 필요
- 부분 외기냉방 구간, 열펌프 승온 전력, 금융, 공휴일 요금 구분은 미반영
- 건물 전환 점검(층고 4.2m, 하중)은 구조·소방 검토를 대체하지 않음

## v4.4 변경
조회일 2026-12-12. 출처가 확인되지 않은 값은 JSON에 "예시값(출처 미확인)"으로 남겼다.

1. **시간별 기상**: 정규분포 근사 대신 내장 EPW(`app/data/weather/KOR_*.epw`, TMYx 2011-2025, `core/weather.py` 로더 재사용)의 8760시간 건구온도로 외기냉방 시간을 센다. 방식별 `econ_basis`가 `wet`이면 습구온도(Stull 2011 근사, 상대습도 사용)를 쓴다(증발식 DLC 추가). 서울 기본, 화면에서 11개 관측소 선택. EPW가 없으면 기존 월평균+정규분포로 대체.
2. **실제 요금**: 한전 산업용(을) 고압A 선택Ⅰ·Ⅱ·Ⅲ, 고압B 선택Ⅱ. 기본요금(원/kW·월) × 계약전력(IT 설계부하 × 최대 PUE) + 계절·시간대별 전력량요금(2026-04-16 개편 후 시간대·단가) + 기후환경 9원 + 연료비조정 5원 + 전력기금 2.7%. IT 일정 부하 × 시간별 PUE로 월별·연간 요금 계산. `tariffs.json`에는 산업용(을)이 없어 이 모듈 JSON에 추가했다(고압B 전력량요금은 공식표 미확보로 추정, 화면 경고).
3. **설비 근거**: 냉각 전력비·팬 비중·PUE 범위·WUE 범위를 아래 문헌으로 교체/표시, 칠러 kW/ton 참고표.
4. **전력계통영향평가**: 통과점수 수도권 75/비수도권 70 재확인, 공식 평가 구조(기술 55 + 비기술 45, 항목명·배점, 전력이용밀도 -5 감점, 10MW 이상)를 참고표로 추가. 자체 점검표 배점은 유지하고 공식 세부 매뉴얼이 나오면 교체한다는 자리표시 문구 추가("참고용, 공식 평가 아님" 유지).
5. **배출계수**: 화면에 factors.json 값의 출처·연도(2023년도 확정 0.4173, 2025-12-17 공표) 표시. "2030 NDC 전력 배출계수 전망(참고)" 시나리오 추가(0.253~0.330, 기준 0.294).
6. **불확실성**: IT 가동률, UPS·배전 손실(PUE 구성), 전기요금 배율, 전력 확보 기간 배율(지연개월), 계통 배출계수를 낮음/기준/높음으로 한 번에 하나씩 바꿔 연 전기료·탄소·지연비용 범위와 토네이도 차트, 모두 낮음/높음 동시 범위를 보여준다.

### 출처
- 한국전력공사 전기요금표(종합) 2026-06-01 시행판(산업용(을) 2026-04-16 시행) — ECOK 인사이트 #44 정리표 https://www.ecokkorea.kr/energy-info/?bmode=view&idx=175573499 (한전 원표 접속 실패, 2차 자료). 교차검증: 헤럴드경제 2026-03-12 https://www.heraldk.com/article/2026031223125332715 (최대부하 -16.9/-13.2원, 경부하 +5.1원, 시간대 변경, 봄·가을 주말 11~14시 50% 할인). 한전 사이버지점 표(2023-05-16/2023-11-09 시행, 고압B 차이 산출용) https://cyber.kepco.co.kr/ckepco/front/jsp/CY/E/E/CYEEHP00103.jsp
- 연료비조정단가 +5원 2026 4분기 유지 — 뉴스웨이 2026-09-21 https://newsway.co.kr/news/view?ud=2026092109041207736
- 전력계통영향평가 제도 운영에 관한 규정(2026-11-16 시행) — 에너지신문 2026-11-15 https://www.energy-news.co.kr/news/articleView.html?idxno=229786 ; Shin&Kim 뉴스레터 https://www.shinkim.com/kor/media/newsletter/3607 ; 한국일보 2026-11-15 https://www.hankookilbo.com/news/article/A2026111514030003651 (고시 원문 미확인)
- Uptime Institute Global Data Center Survey 2025 (평균 PUE 1.54, 신규 1.48, 20MW+ 1.44)
- ASHRAE TC 9.9, Emergence and Expansion of Liquid Cooling in Mainstream Data Centers (2021) — 서버 팬 2~20%, 액체냉각 PUE<1.1
- Zhang, Masanet, Wang, AI Surge Accelerates the Transition to Liquid Cooling, arXiv 2611.23903 (2026) — 냉각에너지 25~56% 절감, PUE 1.07~1.19, WUE 0.38~2.63 L/kWh
- Patterson et al., TUE, a New Energy-Efficiency Metric Applied at ORNL's Jaguar, ISC 2013 https://www.osti.gov/biblio/1567530
- ASHRAE/IES 90.1-2019 Table 6.8.1-3 (FEMP 요약, Addendum x) — 수냉 원심 칠러 0.54~0.61 kW/ton
- Netceed(2025), LiquidStack(2021) 백서 — 액체냉각 PUE 1.10~1.15 / 최저 1.01 (2차 요약 경유)
- Jeong et al., Energies 15(9) 3310 (2022) https://www.mdpi.com/1996-1073/15/9/3310 — 2030 NDC 시나리오 전력 배출강도 0.253~0.330
- Stull (2011) 습구온도 근사, J. Appl. Meteor. Climatol. 50(11)

### 아직 예시값(출처 미확인)
설비투자(억원/MW), 공랭 WUE 1.8·외기냉방 cool_econ 0.12 등 일부 냉각 파라미터, DLC·액침 서버 팬 비중·폐열 회수율, 전원안 단가·납기, 점검표 배점·구간, 월 손실 마진, 세대 난방량, UPS·배전 손실 0.08, 불확실성 범위 폭, 고압B 선택Ⅱ 전력량요금(추정).
