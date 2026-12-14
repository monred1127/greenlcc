# 스크리닝 도구 신뢰성 테스트 (2026-12-14 22:03)

채점기: `tools/reliability_score.py` (배점과 규칙은 파일 머리말 참고)

| 항목 | 만점 | rebuild_energy |
|---|---|---|
| A 단위 테스트 | 15 | 15.0 |
| B 무작위 강건성 | 15 | 15.0 |
| C 잘못된 입력 | 5 | 5.0 |
| D 결정성 | 5 | 5.0 |
| E 독립 손계산 | 10 | 10.0 |
| F 외부 대조 | 20 | 20.0 |
| G 기본값 출처 | 15 | 11.8 |
| H 화면 | 10 | 10.0 |
| I 설명서 | 5 | 5.0 |
| **합계** | 100 | **96.8** |

## 세부
### rebuild_energy — 96.8점 (12.1 s)
- A 단위 테스트: 15.0/15 — exit 0: OK: 27 tests passed
- B 무작위 강건성: 15.0/15 — 성공 300/300, 변동 키 10/10, 기본입력 포괄 1.00
- C 잘못된 입력: 5.0/5 — 28/28 처리, 자체 사례 10건
- D 결정성: 5.0/5 — 반복 동일 True, 입력 불변 True
- E 독립 손계산: 10.0/10 — 10/10 일치(5건 이상 필요)
- F 외부 대조: 20.0/20 — 7/7 허용오차 이내(출처 있는 5건 이상 필요)
- G 기본값 출처: 11.8/15 — 26/33 출처 표기; 예: ['.engineering__hot_water.hot_water_reduction.pre1990', '.engineering__hot_water.hot_water_reduction.1990s', '.engineering__hot_water.hot_water_reduction.2000s', '.engineering__hot_water.hot_water_reduction.2010+']
- H 화면: 10.0/10 — 7/7 렌더 성공, 조합 6개
- I 설명서: 5.0/5 — 산식, 출처, 한계, 검증, 불확실성
