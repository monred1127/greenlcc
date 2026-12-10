"""저탄소 자재·CBAM 비교기(core/materials.py) 검증: 수량×원단위 합, 감축비용, 운반 90분 경고, CBAM 노출, 빠른 채우기.
실행: .venv\\Scripts\\python.exe tests\\test_materials.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from core import materials as mt  # noqa: E402


def inp():
    p = mt.default_inputs()
    p["concrete_km"] = 0.0
    p["steel_km"] = 0.0
    return p


def test_quantity_times_factor():
    p = inp()
    p["boq"].update(rmc24=100.0, rebar=10.0)
    s = mt.scenario(p, {"rmc24": "base", "rebar": "bfbof"})
    # 100㎥×300 + 10t×2000 = 30,000 + 20,000 kg = 50 t
    assert abs(s["a13_t"] - 50.0) < 1e-9 and s["a4_t"] == 0.0
    assert abs(s["cost"] - (100 * 90000 + 10 * 950000)) < 1e-6
    assert abs(s["carbon_price_cost"] - 50.0 * p["kets"]) < 1e-6


def test_transport_a4():
    p = inp()
    p["boq"].update(rmc24=100.0)
    p["concrete_km"] = 20.0
    s = mt.scenario(p, {"rmc24": "base"})
    assert abs(s["a4_t"] - 100 * 20 * 0.15 / 1000) < 1e-12


def test_abatement_cost_hand_example():
    # 비용 +200만원, 감축 4t → 50만원/tCO2e. 감축 없음 → None
    assert abs(mt.abatement_cost(2_000_000, 4.0) - 500_000) < 1e-6
    assert mt.abatement_cost(1000, 0.0) is None and mt.abatement_cost(1000, -1.0) is None
    p = inp()
    p["boq"].update(rmc24=100.0)
    R = mt.evaluate(p)
    r = next(x for x in R["rows"] if x["대안"] == "고로슬래그 30% 대체")
    # 100㎥: 탄소 30t→23t 감축 7t, 비용 +2000×100 = 200,000 → 28,571.4원/t
    assert abs(r["탄소감축(tCO2e)"] - 7.0) < 1e-9
    assert abs(r["탄소 1t 감축비용(원/tCO2e)"] - 200000 / 7.0) < 1e-6
    costs = [x["탄소 1t 감축비용(원/tCO2e)"] for x in R["ranking"]]
    assert costs == sorted(costs) and len(costs) == 3


def test_transport_90min_warning():
    assert mt.transport_minutes(60, 40) == 90.0
    assert mt.transport_warning(60, 40, 90) is None          # 정확히 90분은 경고 없음
    assert mt.transport_warning(61, 40, 90) is not None      # 초과 시 경고
    assert mt.transport_warning(30, 40, 90) is None


def test_cbam_exposure_formula():
    # 내재 100t, 벤치마크 1.0×50t×무상 0.5=25t → 과세 75t × 10만원 × 수입 100% = 750만원
    assert abs(mt.cbam_exposure(100.0, 1.0, 50.0, 0.5, 100_000) - 7_500_000) < 1e-6
    # 기납부 3만원 차감, 수입비중 40%: 75 × 70,000 × 0.4
    assert abs(mt.cbam_exposure(100.0, 1.0, 50.0, 0.5, 100_000, 30_000, 0.4) - 75 * 70_000 * 0.4) < 1e-6
    # 무상할당이 내재배출보다 크면 0
    assert mt.cbam_exposure(10.0, 1.0, 50.0, 1.0, 100_000) == 0.0


def test_cbam_only_steel_cement():
    p = inp()
    p["boq"].update(rmc24=100.0, rebar=10.0)
    p["import_share"] = 1.0
    s = mt.scenario(p, {"rmc24": "base", "rebar": "bfbof"})
    cb = {l["item_id"]: l["CBAM노출(원)"] for l in s["lines"]}
    assert cb["rmc24"] == 0.0 and cb["rebar"] > 0
    eaf = mt.scenario(p, {"rmc24": "base", "rebar": "eaf"})
    assert eaf["cbam"] < s["cbam"]


def test_quickfill():
    q = mt.quickfill(10000, "apartment_rc")
    assert abs(q["rmc24"] - 8500) < 1e-9 and abs(q["rebar"] - 1000) < 1e-9
    o = mt.quickfill(10000, "office_steel")
    assert abs(o["section"] - 1200) < 1e-9 and abs(o["rmc24"] - 6000) < 1e-9


def test_default_package_and_edit():
    p = mt.default_inputs()
    assert p["selection"]["rebar"] == "eaf"                 # 수소환원(future)은 기본 패키지에서 제외
    rows = mt.alt_rows(p["items"])
    rows[0]["kg_per_unit"] = 123.0
    new = mt.apply_alt_rows(p["items"], rows)
    assert new[0]["alternatives"][0]["kg_per_unit"] == 123.0 and p["items"][0]["alternatives"][0]["kg_per_unit"] == 300


if __name__ == "__main__":
    n = 0
    for k, v in sorted(globals().items()):
        if k.startswith("test_") and callable(v):
            v()
            n += 1
            print("OK", k)
    print(f"OK {n} tests")
