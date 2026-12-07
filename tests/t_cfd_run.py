"""t_cfd.py --run 에서 불리는 OpenFOAM 실제 실행 시험(약 20~40분).
1) 실외: 단독 정육면체(20 m, 개활지 z0 0.03 m, 서풍) 면 평균 풍압계수 - 풍상면 +, 측면·지붕·풍하면 −(문헌 범위)
2) 실내: 서울 업무시설 서측 외주부 냉방 대표실 - 열수지 ±5%, 완전혼합 공기교환 효율 0.5±0.1, 실 평균온도 설정 ±1 K
3) 실내 난방 대표실 - 열수지 ±10%(부하가 작아 상대오차 허용 범위 넓힘), 감시점 통계적 정상상태
4) 격자 민감도: 냉방 대표실 거친 격자(15 cm) vs 표준 격자(10 cm) 평균 PMV 차이 ≤ 0.2
문헌 범위: AIJ 벤치마크(단독 건물), Richards & Hoxey(Silsoe cube) - 면 평균 Cp 풍상 0.4~0.9, 측면 −0.9~−0.3, 풍하 −0.5~−0.1, 지붕 −1.0~−0.3
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
from core import building, cfd_indoor, cfd_outdoor, cfd_verify, foam  # noqa: E402


def cube(chk):
    d = {"geo": {"poly": [(0, 0), (20, 0), (20, 20), (0, 20)], "L": 20, "W": 20, "h": 4.0, "floors": 5, "orientation": 0.0}}
    target = cfd_outdoor.target_true(d)
    files, steps, meta = cfd_outdoor.build_case(target, 20.0, None, 270.0, z0=0.03, quality="coarse", end_iter=800)
    chk(meta["blockage_pct"] < 3.0, "실외 영역: 폐색률 3% 미만(COST 732)", f"{meta['blockage_pct']:.2f}%")
    t = time.time()
    run_dir, log = foam.run_case(files, steps, tag="cube", nproc=meta["nproc"], timeout=3600, solver_log="solver", end_iter=800)
    chk(run_dir is not None, "실외 정육면체 CFD 실행", f"{time.time() - t:.0f}초 " + "; ".join(log["errors"][:1]))
    if not run_dir:
        return None
    a = cfd_outdoor.analyze(run_dir, meta)
    chk(a["ok"], "실외 결과 해석(Cp·보행자 풍속비)", "; ".join(a.get("errors", [])))
    if not a["ok"]:
        return a
    ul = a["u_ref_log"]
    chk(abs(a["u_ref_H"] / ul - 1) < 0.10, "유입 대기경계층 유지: 풍상 기준점 풍속 ≈ 대수 법칙(±10%)", f"{a['u_ref_H']:.2f} vs {ul:.2f} m/s")
    by = {round(f["azimuth"]) % 360: f["cp_mean"] for f in a["facades"]}
    ww, lw, s1, s2, roof = by.get(270), by.get(90), by.get(0), by.get(180), a["roof_cp"]
    chk(ww is not None and 0.4 <= ww <= 0.9, "정육면체 풍상면(서) 평균 Cp 0.4~0.9", f"{ww}")
    chk(lw is not None and -0.5 <= lw <= -0.1, "정육면체 풍하면(동) 평균 Cp −0.5~−0.1", f"{lw}")
    chk(s1 is not None and s2 is not None and -0.9 <= s1 <= -0.3 and -0.9 <= s2 <= -0.3, "정육면체 측면(북·남) 평균 Cp −0.9~−0.3", f"{s1}, {s2}")
    chk(s1 is not None and s2 is not None and abs(s1 - s2) < 0.1, "측면 대칭(북·남 Cp 차이 < 0.1)", f"{s1}, {s2}")
    chk(roof is not None and -1.0 <= roof <= -0.3, "정육면체 지붕 평균 Cp −1.0~−0.3", f"{roof}")
    k_free = cfd_outdoor.u_log(1.5, meta["ustar"], 0.03) / cfd_outdoor.U10        # 같은 높이(1.5 m) 교란 없는 풍속비
    chk(a["K_max"] / k_free > 1.2, "모서리 가속: 보행자 높이 최대 풍속 ≥ 교란 없는 풍속의 1.2배", f"K_max {a['K_max']:.2f} / 자유류 {k_free:.2f} = {a['K_max'] / k_free:.2f}")
    cv = foam.convergence(log["residuals"])
    chk(cv["ok"], "실외 정육면체: 잔차 1e-4 이하 수렴", "; ".join(cv["notes"][:2]))
    return a


def indoor(chk):
    inp = building.default_inputs("KR_Seoul", "office")
    ctx = cfd_verify.context(inp)
    d = building.make_design(ctx["inp"])
    rc = cfd_verify.room_bc(d, ctx)
    chk(rc["ok"], "EnergyPlus 설계일 경계조건(최대부하 외주부 존) 추출", "; ".join(rc["errors"][:1]))
    if not rc["ok"]:
        return
    out = {}
    for kind, q in (("cool", "medium"), ("cool", "coarse"), ("heat", "medium")):
        r = cfd_indoor.room_spec(d, rc, kind)
        t = time.time()
        res = cfd_indoor.run(r, q, tag=f"test_{kind}")
        chk(res["ok"], f"실내 {kind}·{q} CFD 실행·해석", f"{time.time() - t:.0f}초 " + "; ".join(res["log"].get("errors", [])[:1]))
        out[(kind, q)] = res
    c = out.get(("cool", "medium"))
    if c and c["ok"]:
        m, s = c["metrics"], c["spec"]
        b = m.get("balance") or {}
        chk(b and abs(b["error_pct"]) <= 5.0, "실내 냉방: 열수지(발열+벽 열유속 = 급기 제거열) ±5%", f"{b.get('error_pct', 0):+.2f}%")
        chk(abs(m["air_change_eff"] - 0.5) <= 0.1, "실내 냉방: 천장 혼합 급기 공기교환 효율 ≈ 0.5(완전혼합 이론값)", f"{m['air_change_eff']:.3f}")
        chk(abs(m["t_mean"] - s["t_set"]) <= 1.0, "실내 냉방: 재실 영역 평균 온도 ≈ 설정온도(±1 K)", f"{m['t_mean']:.2f} vs {s['t_set']}")
        chk(m.get("averaged_fields"), "실내: 반복 후반 평균장으로 평가")
        chk(m.get("sun_hit_area_pct", 0) > 0 and m.get("pmv_mean_no_blinds", -9) > m["pmv_mean"],
            "실내 냉방(서측 17.5시): SolarCal 직달 노출 시 PMV 가 블라인드 가정보다 높음",
            f"직달 면적 {m.get('sun_hit_area_pct', 0):.0f}%, PMV {m['pmv_mean']:+.2f} → {m.get('pmv_mean_no_blinds', 0):+.2f}, ΔMRT 최대 {m.get('sun_dmrt_open_max', 0):.1f} K")
        cv = c.get("convergence") or {}
        chk(cv.get("ok"), "실내 냉방: 수렴(엄격 또는 통계적 정상상태)", "; ".join(cv.get("notes", [])[:3]))
    h = out.get(("heat", "medium"))
    if h and h["ok"]:
        b = h["metrics"].get("balance") or {}
        chk(b and abs(b["error_pct"]) <= 10.0, "실내 난방: 열수지 ±10%(부하 작음)", f"{b.get('error_pct', 0):+.2f}% ({b.get('error_w', 0):+.0f} W)")
        cv = h.get("convergence") or {}
        chk(cv.get("ok"), "실내 난방: 수렴(엄격 또는 통계적 정상상태)", "; ".join(cv.get("notes", [])[:3]))
    cc = out.get(("cool", "coarse"))
    if c and cc and c["ok"] and cc["ok"]:
        dp = abs(c["metrics"]["pmv_mean"] - cc["metrics"]["pmv_mean"])
        chk(dp <= 0.2, "격자 민감도: 평균 PMV 차이(15 cm vs 10 cm) ≤ 0.2", f"{cc['metrics']['pmv_mean']:+.2f} vs {c['metrics']['pmv_mean']:+.2f}")
    return out


def run(chk, skipped):
    cube(chk)
    indoor(chk)
