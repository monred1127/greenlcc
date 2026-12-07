"""법규 범위 내 건물 규모 후보(초기 검토용).

대지면적과 건폐율·용적률 한도(선택: 높이 한도)에서 지을 수 있는 지상 규모의 범위와 대표 후보를 계산한다.
- 최대 건축면적 = 대지면적 × 건폐율, 최대 지상 연면적 = 대지면적 × 용적률
- 층수 n 일 때: 건축면적 = min(최대 건축면적, 최대 연면적 ÷ n), 연면적 = 건축면적 × n
※ 반영하지 않는 것: 지하층·주차장 면적 산입 제외, 조례·지구단위계획 한도, 일조·사선·건축선·이격거리, 주차 대수, 대지 형상에 따른 배치 가능 여부.
  → 결과는 '상한 범위'이며 실제 건축 가능 규모는 허가권자·설계자 검토로 확정된다.
"""
import math


def limits(site_area, bcr_pct, far_pct, floor_height, height_limit=None):
    max_fp = site_area * bcr_pct / 100.0
    max_gfa = site_area * far_pct / 100.0
    n_full = max(1, math.ceil(max_gfa / max_fp - 1e-9))            # 최대 건폐로 지을 때 용적률을 채우는 층수
    n_cap = int(height_limit // floor_height) if height_limit else None
    return {"max_footprint": max_fp, "max_gfa": max_gfa, "floors_at_max_coverage": n_full, "max_floors_by_height": n_cap}


def at_floors(site_area, bcr_pct, far_pct, n, floor_height):
    max_fp, max_gfa = site_area * bcr_pct / 100.0, site_area * far_pct / 100.0
    fp = min(max_fp, max_gfa / n)
    gfa = fp * n
    return {"floors": n, "footprint": fp, "gfa": gfa, "height": n * floor_height, "bcr": fp / site_area * 100.0, "far": gfa / site_area * 100.0,
            "open_space": site_area - fp, "far_use": gfa / max_gfa * 100.0}


def candidates(site_area, bcr_pct, far_pct, floor_height, height_limit=None, target_gfa=None):
    """대표 규모 후보 목록. target_gfa(현재 계획 연면적)가 있으면 그 연면적을 담는 후보도 만든다."""
    if not site_area or not bcr_pct or not far_pct or site_area <= 0 or bcr_pct <= 0 or far_pct <= 0:
        return []
    L = limits(site_area, bcr_pct, far_pct, floor_height, height_limit)
    ncap = L["max_floors_by_height"]

    def ok(n):
        return n >= 1 and (ncap is None or n <= ncap)

    out, seen = [], set()

    def add(label, n, note="", gfa=None):
        if not ok(n) or (label, n) in seen:
            return
        seen.add((label, n))
        c = at_floors(site_area, bcr_pct, far_pct, n, floor_height)
        if gfa is not None:                       # 계획 연면적에 맞춘 후보: 연면적 고정, 건축면적 = 연면적 ÷ 층수
            fp = gfa / n
            c.update({"footprint": fp, "gfa": gfa, "bcr": fp / site_area * 100.0, "far": gfa / site_area * 100.0, "open_space": site_area - fp,
                      "far_use": gfa / L["max_gfa"] * 100.0})
        c.update({"label": label, "note": note})
        out.append(c)

    nf = L["floors_at_max_coverage"]
    nlow = nf if ok(nf) else (ncap or 1)
    add("A. 최대 용적 · 저층(건폐율 최대)", nlow, "가장 낮은 층수로 용적률을 채움. 외부 공간이 가장 작음" if ok(nf) else "높이 한도 때문에 용적률을 다 쓰지 못함")
    add("B. 최대 용적 · 중층", max(nlow + 1, math.ceil(nf * 1.5)), "건축면적을 줄여 외부 공간 확보")
    add("C. 최대 용적 · 고층(건축면적 절반)", max(nlow + 2, nf * 2), "건축면적 약 절반, 외부 공간 최대. 승강기·구조 비용 증가 가능")
    if target_gfa:
        if target_gfa > L["max_gfa"] * (1 + 1e-9):
            out.append({"label": "D. 현재 계획 연면적", "note": f"계획 연면적 {target_gfa:,.0f} m²가 용적률 상한 연면적 {L['max_gfa']:,.0f} m²를 넘습니다", "floors": None,
                        "footprint": None, "gfa": target_gfa, "height": None, "bcr": None, "far": target_gfa / site_area * 100.0, "open_space": None,
                        "far_use": target_gfa / L["max_gfa"] * 100.0, "infeasible": True})
        else:
            nmin = max(1, math.ceil(target_gfa / L["max_footprint"] - 1e-9))
            if ok(nmin):
                add("D. 현재 계획 연면적 · 최소 층수", nmin, "계획 연면적을 건폐율 한도 안에서 담는 가장 낮은 층수", gfa=target_gfa)
            else:
                out.append({"label": "D. 현재 계획 연면적", "note": "높이 한도 안에서는 계획 연면적을 담을 수 없습니다", "floors": nmin, "footprint": target_gfa / nmin,
                            "gfa": target_gfa, "height": nmin * floor_height, "bcr": target_gfa / nmin / site_area * 100.0, "far": target_gfa / site_area * 100.0,
                            "open_space": None, "far_use": target_gfa / L["max_gfa"] * 100.0, "infeasible": True})
    return out
