"""근거자료 목록 및 분석 한계."""
from . import db

LIMITATIONS = [
    "간편 모드는 월간 준정상 열수지(ISO 52016-1/13790 방식) 추정모델이며 상세 동적 시뮬레이션과 동일한 정확도를 갖지 않습니다.",
    "정밀 모드의 EnergyPlus 모델은 장방형 매스의 하·중·상층 외주부(4.57 m)/내주부 존(대표층 ZoneMultiplier)과 IdealLoads 부하계산에 "
    "공조방식별 후처리(VAV 재열: 존별 최소풍량 30%·급기 13°C / DOAS: 외기 18°C 중립급기 / 팬코일·VRF·복사)를 더하는 방식입니다. "
    "냉동기 부분부하곡선·덕트 정압·밸브 제어 등 실제 HVAC 기기 동작은 상세 모델링하지 않습니다. 간편 모드의 VAV 재열은 건물 단일 존 근사입니다.",
    "실제 프로젝트 7건(미국 LEED Platinum 2, NREL 데이터센터, 한국·네덜란드·미국 실측 통계, The Edge 설계값) 대비 사이트 EUI 오차(정밀 모드)는 "
    "예측구간 밖의 성능격차를 포함해 수십 % 수준입니다(docs/실제프로젝트_검증보고서.md). 월별 실측자료가 없어 ASHRAE Guideline 14 판정은 수행하지 못했으며, "
    "에너지비용·LCC·회수기간은 실제 운영비 자료가 없어 실측 검증되지 않았습니다.",
    "LEED v5 EAc3/EAp2는 ASHRAE 90.1 Appendix G 기준건물(2004 수준 외피·VAV 재열·가스보일러, 기후대별 BPF)을 프로그램이 근사 생성해 PI를 계산합니다. "
    "실제 인증용 기준건물 모델(PRM)과 다를 수 있습니다. LEED v4.1 에너지 점수는 '사용자 입력 기준설계' 대비 절감률(비용·온실가스 평균) 근사입니다.",
    "G-SEED 에너지성능(1차에너지·효율등급)·ZEB 자립률, 네덜란드 BENG(NTA 8800)·MPG는 공식 인증 프로그램(ECO2, BRL9501 인증 소프트웨어) 계산이 아닌 근사치입니다.",
    "G-SEED 점수는 분야별 가중치(토지 10·에너지 30·재료 15·물 10·유지관리 7·생태 10·실내 18)로 환산하고 혁신(ID) 가산점은 별도 합산합니다. "
    "심의 승인이 필요한 가산 항목은 기본적으로 '구매 가능 점수'에서 제외합니다. 2026년 입법예고된 G-SEED 전면 개정안은 미반영입니다.",
    "LEED v5 점수표는 USGBC Reference Guide(2025.11) 공식값입니다. EAc4 Tier1+Tier3 합산 상한(5점)은 최종 검증 단계에서만 적용됩니다. "
    "BREEAM-NL 일부 항목(HEA10, HEA11, ENE10) 세부요건은 매뉴얼 확인이 필요한 추정치입니다.",
    "입력 불확실성(몬테카를로 200회)은 간편모델로 계산한 분포 형상을 정밀해석 결과에 맞춘 것으로, 기상(TMY)·요금·재실행태 변동은 포함하지 않습니다. "
    "실측 보정은 물리적 허용범위 안의 입력 조합 탐색이며, 연간 자료만으로는 서로 다른 입력 조합이 같은 결과를 낼 수 있습니다(비유일성).",
    "비에너지 항목의 이행비용과 설계개선 단가는 공개자료 범위 기반 엔지니어링 추정으로, 실제 견적·실적단가로 교체해야 합니다.",
    "입지(Location/Site) 관련 점수는 사용자가 선택한 입지 수준(우수 80%/보통 50%/불리 20%)만큼 인정한 가정값입니다.",
    "데이터센터는 IT부하·냉각을 해석적으로 계산하며(EnergyPlus 모델 미포함), G-SEED·BREEAM-NL은 데이터센터 전용 평가체계가 아니어서 적용성이 제한됩니다.",
    "에너지가격 시나리오(동결/2%/5%/사용자)는 미래 가격의 예측이 아닌 가정입니다. 임대료 프리미엄 등 간접편익은 확정수익에서 제외하고 선택 시나리오로만 표시합니다.",
    "공휴일, 서머타임, 시간대별 PV 잉여전력 판매 정산방식(국가별 상이)은 단순화하였습니다.",
    "지도에서 선택한 좌표·직접 그린 대지 경계는 법적 필지 경계가 아니며, 용도지역·건폐율·용적률·건축선·높이 제한의 공식 자료 자동 조회는 구현되어 있지 않습니다"
    "(한국은 선택한 용도지역의 법정 상한만 기본값으로 제시). 법규 검토 결과는 설계 초기 검토용이며 인허가 판단이 아닙니다.",
    "ASHRAE 설계조건은 기상파일(EPW) 머리말에 수록된 ASHRAE Handbook—Fundamentals 관측소 값입니다(수록되지 않은 관측소는 시간별 자료 백분위수로 추정해 '추정'으로 표시). "
    "N년 재현기간 극한 최고기온의 동시 습구온도는 추정값이며, 극한기온은 설계일 최대부하 해석에만 사용합니다. 관측소와 부지의 기후 차이(표고·도심 열섬 등)는 보정하지 않습니다.",
    "3D 모델은 STL 외곽 형상만 읽습니다(SKP 형식 미지원). 경사지붕·셋백·필로티가 있는 모델은 같은 평면의 수직 압출체로 단순화하고, 창호·재료·실 구획은 인식하지 않습니다. "
    "L·U자형과 사용자 평면의 자기 음영, 주변 건물·지형 음영은 간편모델에 반영되지 않습니다(EnergyPlus는 건물 자체 형상만 반영).",
    "단독주택·공동주택·교육·숙박·의료·물류시설의 부하·스케줄 프로파일은 ASHRAE 62.1/62.2·DOE 프로토타입 수준의 근사값입니다. 주거는 한국·미국·네덜란드 재고 통계와 "
    "비교해 평균 약 9%(최대 15%) 오차였으나 재고 수준 입력을 가정한 경향 검증이며, 교육·숙박·의료·물류는 실측 검증을 하지 못했습니다. 주거 냉방 가동률(한국 0.5 등)은 행태 가정입니다.",
    "설계 대안의 증감 공사비는 성능 변화량당 추정 단가(measures.json 'continuous')로 계산합니다. ESS는 규칙 기반 운전(태양광 잉여 충전·피크 저감·시간대 차익) 근사입니다.",
    "미국 주별 에너지코드는 ICC 채택 현황표(2026.4) 기준이며 주 개정·지자체 상향 코드는 반영하지 않았습니다. 미국 외피 처방값(90.1 Table 5.5, IECC R402.1.2)은 단위 환산 근사값입니다.",
]


def collect(R):
    out = []
    S = db.schemes()
    for sid in R["inputs"]["cert"].get("schemes", []):
        s = S[sid]
        out.append({"분류": "인증기준", "자료": f"{s['label']} — {s['version']}", "출처": s["source"] + (" " + s.get("source_url", "")), "상태": s["status"]})
    c = R["inputs"]["project"]["country"]
    T = db.load("tariffs.json")[c]
    for k, t in T["electricity"].items():
        out.append({"분류": "전기요금", "자료": t["label"], "출처": t["source"] + " " + t.get("source_url", ""), "기준일": t.get("base_date", ""), "상태": t["status"]})
    g = T["gas"]
    out.append({"분류": "가스요금", "자료": g["label"], "출처": g["source"] + " " + g.get("source_url", ""), "기준일": g.get("base_date", ""), "상태": g["status"]})
    out.append({"분류": "상하수도", "자료": "물 요금", "출처": T["water"]["source"], "상태": T["water"]["status"]})
    F = db.load("factors.json")
    out.append({"분류": "탄소계수", "자료": f"{c} 배출계수", "출처": F["co2"][c]["source"], "상태": F["co2"][c]["status"]})
    out.append({"분류": "1차에너지", "자료": f"{c} 환산계수", "출처": F["primary"][c]["source"], "상태": F["primary"][c]["status"]})
    w = R["weather"]
    out.append({"분류": "기상데이터", "자료": w["station"] + " / " + w["file"], "출처": "Climate.OneBuilding.Org TMYx 2011-2025 또는 EnergyPlus 배포 TMY3 (원 데이터: " + w["source"] + ")", "상태": "공식(공개 데이터셋)"})
    D = db.load("defaults.json")
    b = D["baselines"][c]
    out.append({"분류": "기준설계", "자료": b["label"], "출처": b["source"], "상태": b["status"]})
    out.append({"분류": "공사비", "자료": "기준 공사비 단가", "출처": D["construction_cost_m2"][c]["source"], "상태": D["construction_cost_m2"][c]["status"]})
    out.append({"분류": "경제성", "자료": "할인율·물가", "출처": D["economics"][c]["source"], "상태": D["economics"][c]["status"]})
    M = db.load("measures.json")
    out.append({"분류": "설계개선 단가", "자료": "measures.json (외피·설비·조명·BEMS·PV·절수)", "출처": M["_meta"]["cost_note"] + " PV: " + M["axes"]["P"]["cost_source"], "상태": "추정"})
    C = db.load("costs.json")
    out.append({"분류": "인증 비용", "자료": "costs.json 비에너지 항목·인증 수수료", "출처": C["_meta"]["warning"] + " / " + C["certification_fees"]["LEED"]["source"] + " / " + C["certification_fees"]["GSEED"]["source"] + " / " + C["certification_fees"]["BREEAMNL"]["source"], "상태": "추정"})
    Rg = db.load("regulations.json")
    if c == "KR":
        out.append({"분류": "법규", "자료": Rg["KR"]["ZEB"]["label"], "출처": Rg["KR"]["ZEB"]["source"], "상태": Rg["KR"]["ZEB"]["status"]})
        out.append({"분류": "법규", "자료": Rg["KR"]["EFF_GRADE"]["label"], "출처": Rg["KR"]["EFF_GRADE"]["source"], "상태": Rg["KR"]["EFF_GRADE"]["status"]})
    elif c == "NL":
        for k in ("BENG", "MPG"):
            out.append({"분류": "법규", "자료": Rg["NL"][k]["label"], "출처": Rg["NL"][k]["source"], "상태": Rg["NL"][k]["status"]})
    else:
        out.append({"분류": "인센티브", "자료": "179D / 48E", "출처": Rg["US"]["INCENTIVES"]["179D"] + " / " + Rg["US"]["INCENTIVES"]["48E"] + " — " + Rg["US"]["INCENTIVES"]["source"], "상태": "검토 필요"})
    out.append({"분류": "시뮬레이션", "자료": db.eplus_version() or "EnergyPlus 미설치", "출처": "U.S. DOE / NREL(현 NLR) EnergyPlus 공식 배포본 (GitHub releases v26.2.0)", "상태": "공식"})
    return out
