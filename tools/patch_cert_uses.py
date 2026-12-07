"""인증제도별 신규 용도(단독주택·교육·숙박·의료·물류) 적용성 문구 추가."""
import json
import os

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "data", "certifications.json")
d = json.load(open(P, encoding="utf-8"))
ADD = {
    "LEED": {"house": "제한적(단독주택은 LEED Residential 체계 대상 - BD+C 항목으로 근사, 검토 필요)",
             "education": "적용(BD+C: Schools 적용지침 - 음향 등 추가 필수조건 미반영)", "hotel": "적용(BD+C: Hospitality 적용지침 - 검토 필요)",
             "hospital": "적용(BD+C: Healthcare 적용지침 - 추가 필수조건 미반영)", "warehouse": "적용(BD+C: Warehouses & Distribution Centers - 검토 필요)"},
    "GSEED": {"house": "제한적(단독주택 전용 배점표 미구현 - 비주거 항목으로 근사, 점수기준만 주거용 적용)",
              "education": "적용(학교시설 - 일반건축물 항목으로 근사)", "hotel": "적용(숙박시설 - 일반건축물 항목으로 근사)",
              "hospital": "제한적(의료시설 - 일반건축물 항목으로 근사)", "warehouse": "제한적(물류시설 - 일반건축물 항목으로 근사)"},
    "BREEAM-NL": {"house": "적용 불가(주거는 별도 체계 - 미구현)", "education": "적용(Onderwijs)", "hotel": "제한적(Logies - 검토 필요)",
                  "hospital": "제한적(Gezondheidszorg - 검토 필요)", "warehouse": "적용(Industrie/Logistiek)"}}
for sid, s in d["schemes"].items():
    for k, v in ADD[s["family"]].items():
        s["uses"].setdefault(k, v)
json.dump(d, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print({sid: len(s["uses"]) for sid, s in d["schemes"].items()})
