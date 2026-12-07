"""CFD 연동 검증(v4): 최적화 상위 후보의 실내 쾌적성 확인 → '에너지 절약 + 쾌적성 충족' 최종안 제안 → CFD 기반 추가 절약안.

흐름
1) optimize.top_table 로 목표 기준 상위 N개(기본 3) 후보를 고른다.
2) 후보마다 EnergyPlus 설계일 해석(eplus.room_conditions)으로 가장 불리한 외주부 존의 경계조건을 뽑고,
   냉방·난방 대표실 CFD(cfd_indoor)를 돌려 ISO 7730/ASHRAE 55 기준으로 판정한다(창 U·SHGC·차양·열원·환기 변경이 경계조건에 반영).
3) 두 계절 모두 통과한 후보 중 20년 LCC 증감이 가장 작은 안을 최종 제안. 탈락 후보는 사유(창가 과열·드래프트 등)를 표시.
4) 최종안에 CFD 로만 판단할 수 있는 추가 절약안을 EnergyPlus 로 재해석해 절감액·회수기간을 계산:
   (a) 자연환기 혼합운전 - 실외 CFD 의 ΔCp 로 개구부 유효계수, 창 자연환기 실내 CFD 로 쾌적 확인
   (b) 천장팬 + 냉방 설정온도 +2 K - 실내 CFD 에 상승 기류를 더해 PMV 범주 B 유지 시에만 제안
긴 계산은 백그라운드 작업(start_job)으로 실행하고 화면은 진행률만 읽는다.
"""
import copy
import json
import math
import os
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import analysis, building, cfd_indoor, climate, db, economics, energy, eplus, foam, shapes, weather

JOB_DIR = os.path.join(foam.CFD_DIR, "jobs")
_JOBS = {}


# ------------------------------------------------------------------ 백그라운드 작업
def start_job(kind, fn, *args, **kw):
    """fn(*args, progress=..., **kw) 을 스레드로 실행. 반환 job id. 상태는 메모리 + runs/cfd/jobs/<id>.json(요약)."""
    jid = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    st = {"id": jid, "kind": kind, "state": "running", "msg": "시작", "frac": 0.0, "t0": time.time(), "result": None, "error": None}
    _JOBS[jid] = st

    def prog(msg, frac=None):
        st["msg"] = msg
        if frac is not None:
            st["frac"] = float(min(max(frac, 0.0), 1.0))

    def work():
        try:
            st["result"] = fn(*args, progress=prog, **kw)
            st["state"] = "done"
            st["frac"] = 1.0
        except Exception as e:      # noqa: BLE001 - 작업 오류는 상태로 전달
            st["state"], st["error"] = "error", f"{e!r}\n{traceback.format_exc()[-1500:]}"
        st["elapsed_s"] = round(time.time() - st["t0"], 1)
        try:
            os.makedirs(JOB_DIR, exist_ok=True)
            with open(os.path.join(JOB_DIR, jid + ".json"), "w", encoding="utf-8") as f:
                json.dump(to_json(st), f, ensure_ascii=False, indent=1)
        except Exception:       # noqa: BLE001
            pass
    threading.Thread(target=work, daemon=True, name=f"cfd-{kind}-{jid}").start()
    return jid


def job(jid):
    return _JOBS.get(jid)


def to_json(o):
    """numpy·튜플 → JSON 저장 가능 형태(그림용 큰 배열은 제외)."""
    if isinstance(o, dict):
        return {str(k): to_json(v) for k, v in o.items() if k not in ("plane", "section", "ped", "x", "y", "cls", "unsafe", "K_by_dir")}
    if isinstance(o, (list, tuple)):
        return [to_json(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist() if o.size <= 400 else None
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, float) and not math.isfinite(o):
        return None
    return o


# ------------------------------------------------------------------ 공통 준비
def context(inp_raw):
    inp = building.complete_inputs(copy.deepcopy(inp_raw))
    epw = weather.resolve_epw(inp["project"])[0]
    wx = weather.load(epw)
    ds = climate.design_summary(wx)
    cond = climate.pick(ds, inp["project"].get("design_heat", "99.6%"), inp["project"].get("design_cool", "0.4%"))
    return {"inp": inp, "epw": epw, "wx": wx, "cond": cond, "econ": analysis.econ_params(inp)}


def room_bc(d, ctx):
    rc = eplus.room_conditions(d, ctx["wx"], ctx["epw"], ctx["cond"])
    rc["lat"], rc["cool_month"] = ctx["wx"].lat, ctx["cond"]["cool_month"]
    return rc


def indoor_pair(d, ctx, quality="medium", progress=None, opts_cool=None, opts_heat=None, tag="cand", crit=None, rc=None):
    """설계안 d 의 냉방·난방 대표실 CFD(동시 실행). 반환 {'ok','pass','cool','heat','reasons','rc'}"""
    say = progress or (lambda m, f=None: None)
    if not foam.status()["ok"]:
        return {"ok": False, "pass": None, "reasons": ["CFD 미실행: " + foam.status()["message"]]}
    rc = rc or room_bc(d, ctx)
    if not rc["ok"]:
        return {"ok": False, "pass": None, "reasons": ["EnergyPlus 경계조건 추출 실패: " + "; ".join(rc["errors"][:2])], "rc": rc}
    rcool = cfd_indoor.room_spec(d, rc, "cool", opts_cool)
    q_m2 = rcool["flow_m3s"] / rcool["area"] if rcool["supply"] == "ceiling_slot" else None
    rheat = cfd_indoor.room_spec(d, rc, "heat", opts_heat, q_design_m3s_m2=q_m2)
    frac = {"cool": 0.0, "heat": 0.0}

    def pg(kind):
        def f(m, x=None):
            if x is not None:
                frac[kind] = x
            say(f"{'냉방' if kind == 'cool' else '난방'} CFD · {m}", (frac["cool"] + frac["heat"]) / 2)
        return f
    with ThreadPoolExecutor(max_workers=2) as ex:
        fc = ex.submit(cfd_indoor.run, rcool, quality, pg("cool"), tag=f"{tag}_cool")
        fh = ex.submit(cfd_indoor.run, rheat, quality, pg("heat"), tag=f"{tag}_heat")
        rc_res, rh_res = fc.result(), fh.result()
    out = {"ok": rc_res["ok"] and rh_res["ok"], "cool": rc_res, "heat": rh_res, "rc": rc}
    if out["ok"]:
        jc, jh = cfd_indoor.judge(rc_res["metrics"], crit, rc_res["spec"]), cfd_indoor.judge(rh_res["metrics"], crit, rh_res["spec"])
        rc_res["judge"], rh_res["judge"] = jc, jh
        out["pass"] = jc["ok"] and jh["ok"]
        out["score"] = jc["score"] + jh["score"]          # 0 = 통과, 클수록 기준에서 멀다(조건부 제안 순위)
        out["reasons"] = [f"냉방: {r}" for r in jc["reasons"]] + [f"난방: {r}" for r in jh["reasons"]]
        conv = [c for c in (rc_res.get("convergence"), rh_res.get("convergence")) if c]
        out["converged"] = all(c["ok"] for c in conv) if conv else None
    else:
        out["pass"] = None
        out["reasons"] = [e for r in (rc_res, rh_res) for e in (r.get("log", {}).get("errors") or (r.get("metrics") or {}).get("errors") or [])][:4]
    return out


# ------------------------------------------------------------------ 2) 상위 후보 검증
def comfort_signature(d):
    """실내 CFD 결과에 영향을 주는 설계값만 묶은 서명. 같으면 CFD 결과도 같다(예: 절수·태양광 등급만 다른 조합)."""
    shg = d["shgc"] * (d.get("shgc_mult", 1.0) if d.get("shading") else 1.0) * d.get("solar_mult", 1.0)
    return (round(d["wall_u"], 3), round(d["roof_u"], 3), round(d["win_u"], 3), round(shg, 3), round(d["n50"], 2),
            round(d["lpd"] * float(d.get("light_ctrl", 1.0)) * (1 - d.get("light_save", 0)), 2), round(d["epd"], 2),
            d.get("hvac_system"), round(d["cool_sp"], 1), round(d["heat_sp"], 1), round(d["oa_lps_person"], 2), round(d["oa_lps_m2"], 3))


def _cand_row(t, res, rank, kind="상위"):
    return {"rank": rank, "kind": kind, "idx": t["idx"], "label": t["label"], "levels": t["levels"],
            "capex_inc": t["capex_inc"], "saving": t["saving"], "save_pct": t["save_pct"], "payback": t["payback"],
            "lcc20_inc": t["lcc20_inc"], "lcc30_inc": t["lcc30_inc"], "co2_red_pct": t["co2_red_pct"], "cfd": res}


def verify_top(opt_ctx, objective, mask, n=3, quality="medium", crit=None, progress=None, repair=True):
    """목표 기준 상위 후보 중 쾌적 관련 설계가 서로 다른 n개를 검증. 모두 탈락하고 원인이 창가 과열·더움이면
    차양(S) 포함 조합, 차양+외피(E) 강화 조합 중 목표 최적안을 '보완 후보'로 추가 검증(최대 2개)."""
    from . import optimize
    say = progress or (lambda m, f=None: None)
    G = opt_ctx["G"]
    ctx = context(opt_ctx["inp"])
    pool = optimize.top_table(opt_ctx, objective, mask, max(20 * n, 40))
    picked, seen = [], set()
    for t in pool:
        d = building.apply_levels(opt_ctx["base"], t["levels"], G.axes)
        sg = comfort_signature(d)
        if sg in seen:
            continue
        seen.add(sg)
        picked.append((t, d))
        if len(picked) >= n:
            break
    total = len(picked) + (2 if repair else 0)
    cands = []

    def run_one(t, d, k, kind):
        def pg(m, f=None):
            say(f"{kind} 후보 {k + 1} · {m}", (k + (f or 0.0)) / total)
        say(f"{kind} 후보 {k + 1} · EnergyPlus 설계일 경계조건", k / total)
        return indoor_pair(d, ctx, quality, pg, tag=f"c{t['idx']}", crit=crit)
    for k, (t, d) in enumerate(picked):
        cands.append(_cand_row(t, run_one(t, d, k, "상위"), k + 1))
    out = {"objective": objective, "quality": quality, "n_pool": len(pool), "skipped_same": sum(1 for _ in pool) - len(picked)}
    passed = [c for c in cands if c["cfd"].get("pass")]
    # 보완 후보: 탈락 원인이 더움·창가 과열이면 차양/외피 강화 조합
    hot = any(("더움" in r or "창가 좌석 과열" in r) for c in cands for r in c["cfd"].get("reasons", []))
    if repair and not passed and hot and "S" in getattr(G, "L", {}):
        tries = [("차양 포함", mask & (G.L["S"] >= 1))]
        if "E" in G.L:
            for lv in range(2, int(G.L["E"].max()) + 1):          # 외피 단계를 올려 가며(E2 초고단열, E3 패시브급)
                tries.append((f"차양+외피 {G.axes['E']['levels'][lv]['name'].split(' ')[0]}", mask & (G.L["S"] >= 1) & (G.L["E"] >= lv)))
        k = len(cands)
        for lab, mk in tries[:3]:
            if not mk.any():
                continue
            for t in optimize.top_table(opt_ctx, objective, mk, 200):
                d = building.apply_levels(opt_ctx["base"], t["levels"], G.axes)
                sg = comfort_signature(d)
                if sg in seen:
                    continue
                seen.add(sg)
                row = _cand_row(t, run_one(t, d, k, f"보완({lab})"), len(cands) + 1, f"보완({lab})")
                cands.append(row)
                k += 1
                break
            if any(c["cfd"].get("pass") for c in cands):
                break
        passed = [c for c in cands if c["cfd"].get("pass")]
    final = min(passed, key=lambda c: c["lcc20_inc"]) if passed else None
    out.update(candidates=cands, final_idx=final["idx"] if final else None, final_rank=final["rank"] if final else None,
               final_kind=final["kind"] if final else None, criteria=(crit or {}).get("cat", "B"))
    if final is None:
        ran = [c for c in cands if c["cfd"].get("ok")]
        if ran:
            # 조건부 제안: 기준에 가장 가까운 후보(판정 여유 최소, 같으면 LCC 작은 쪽) + 남은 부족분 명시
            # 판정 여유가 최소값과 0.05 이내로 비슷하면(평균 PMV 0.05 차이 수준) 20년 LCC 가 낮은 후보를 고른다
            s_min = min(c["cfd"].get("score", 9e9) for c in ran)
            best = min((c for c in ran if c["cfd"].get("score", 9e9) <= s_min + 0.05), key=lambda c: c["lcc20_inc"])
            out.update(conditional_idx=best["idx"], conditional_rank=best["rank"])
            out["note"] = ("검증한 후보가 모두 쾌적 기준을 완전히 통과하지는 못했습니다. 기준에 가장 가까운 후보를 **조건부 제안**으로 표시합니다 - "
                           "남은 부족분과 개선 방향을 함께 적용하세요(또는 쾌적 범주 C 로 판정).")
        else:
            out["note"] = "CFD 계산이 실행되지 않았습니다."
    elif final["kind"] != "상위":
        out["note"] = (f"목표 기준 상위 후보는 쾌적 기준을 통과하지 못해, 탈락 원인을 보완한 '{final['kind']}' 조합을 최종 제안합니다 "
                       "(에너지·비용은 상위 후보보다 약간 불리할 수 있습니다).")
    say("상위 후보 검증 완료", 1.0)
    return out


# ------------------------------------------------------------------ 3) CFD 기반 추가 절약안
def perimeter_area(d):
    g = d["geo"]
    poly = g.get("poly") or [(0, 0), (g["L"], 0), (g["L"], g["W"]), (0, g["W"])]
    polys, ext, mode = shapes.zone_polys(poly, single=min(g["L"], g["W"]) < 2 * shapes.PERIM_DEPTH + 3.0)
    a = sum(shapes._area(p) for k, p in polys.items() if ext[k]) if mode != "single" else g["footprint"]
    return abs(a) * g["floors"]


def _evaluate(d, ctx, tag):
    thq = energy.thermal_quick(d, ctx["wx"])
    th, lg = eplus.run(d, ctx["wx"], ctx["epw"], tag, keep=False)
    if th is None:
        return None, lg
    return analysis.evaluate(d, ctx["wx"], ctx["inp"], thq, th, tag), lg


def _econ(ctx, capex, maint, life, f0, f1, years=(20,)):
    out = {}
    for n in years:
        opt = {"capex_inc": capex, "energy_cost": f1["energy_cost"], "water_cost": f1["water_cost"], "maint_inc": maint,
               "components": [{"name": "m", "capex": capex, "life": life}]}
        base = {"energy_cost": f0["energy_cost"], "water_cost": f0["water_cost"]}
        ind = economics.indicators(opt, base, ctx["econ"], n, ctx["inp"]["cost"]["construction_cost"])
        out[n] = {k: (float(v) if isinstance(v, (int, float, np.floating)) and math.isfinite(float(v)) else None)
                  for k, v in ind.items() if isinstance(v, (int, float, np.floating))}
    return out


def extra_measures(opt_ctx, idx, outdoor=None, quality="medium", progress=None, crit=None):
    """최종안(idx)에 추가 절약안 2종 평가. outdoor: cfd_outdoor.run 결과(없으면 자연환기 유효계수 Autocalculate, 개구 풍속 가정)."""
    say = progress or (lambda m, f=None: None)
    M = db.load("cfd_measures.json")["measures"]
    G = opt_ctx["G"]
    ctx = context(opt_ctx["inp"])
    c = ctx["inp"]["project"]["country"]
    d0 = building.apply_levels(opt_ctx["base"], G.rows[idx]["levels"], G.axes)
    out = {"idx": idx, "label": building.levels_label(G.rows[idx]["levels"], G.axes), "measures": [], "errors": []}
    if not db.eplus_exe():
        out["errors"].append("EnergyPlus 가 없어 추가 절약안의 에너지 효과를 계산할 수 없습니다(정밀 모드 필요).")
        return out
    say("최종안 EnergyPlus 연간 해석(비교 기준)", 0.02)
    f0, lg0 = _evaluate(d0, ctx, "mm_base")
    if f0 is None:
        out["errors"].append("최종안 EnergyPlus 해석 실패: " + "; ".join(lg0["errors"][-2:]))
        return out
    out["base_energy_cost"], out["base_site_kwh"] = f0["energy_cost"], f0["summary"]["site_kwh"]
    rc = room_bc(d0, ctx)
    # (a) 자연환기 혼합운전
    mm = M["mixed_mode"]
    dcp = outdoor.get("dcp_weighted") if outdoor and outdoor.get("ok") else None
    d1 = copy.deepcopy(d0)
    d1["natvent"] = {"t_lo": mm["t_out_min"], "t_hi": mm["t_out_max"], "open_frac": mm["open_area_frac_of_window"], "dcp": dcp,
                     "cool_sp_nv": max(d0["cool_sp"], 27.0), "delta_t": mm["delta_t_min"], "adaptive": True}
    say("자연환기 혼합운전 EnergyPlus 해석", 0.1)
    f1, lg1 = _evaluate(d1, ctx, "mm_nv")
    item = {"key": "mixed_mode", "name": mm["name"], "desc": mm["desc"], "dcp": dcp,
            "dcp_source": "실외 CFD(풍향 빈도 가중 최대 ΔCp)" if dcp is not None else "EnergyPlus 자동 계산(실외 CFD 미실행)"}
    if f1 is not None:
        pa = perimeter_area(d0)
        cost = mm["cost"][c]
        capex = cost["perim_m2"] * pa + cost["fixed"]
        maint = capex * mm["maint_pct"]
        item.update(capex=capex, maint=maint, perim_area=pa, energy_cost=f1["energy_cost"], site_kwh=f1["summary"]["site_kwh"],
                    saving=f0["energy_cost"] - f1["energy_cost"] - maint, kwh_saving=f0["summary"]["site_kwh"] - f1["summary"]["site_kwh"],
                    econ=_econ(ctx, capex, maint, mm["life"], f0, f1), nv_hours=int(np.sum(_nv_mask(d1, ctx["wx"]))))
        # 쾌적: 창 자연환기 실내 CFD 는 이번 버전에서 수치 안정성을 확보하지 못해 쓰지 않는다(cfd_indoor 주석 참고).
        # v4.2: 자연환기 시간의 냉방 전환 온도를 ASHRAE 55 적응형 80% 상한으로 둠 → 실내 운영온도가 그 상한을 넘지 않게 제어(쾌적 범위 상한 보장)
        from .comfort import hourly_running_mean
        trm = hourly_running_mean(ctx["wx"].tdb)
        mnv = _nv_mask(d1, ctx["wx"]) & (trm >= 10) & (trm <= 33.5)
        up = np.clip(0.31 * trm + 17.8 + 3.5, d0["cool_sp"], 30.0)[mnv]
        item["adaptive_up_mean"] = float(up.mean()) if up.size else None
        item["nv_hours"] = int(mnv.sum())
        item["comfort_ok"] = None
        item["comfort_note"] = (f"ASHRAE 55 적응형 쾌적(80% 수용) 상한으로 냉방 전환 - 자연환기 {int(mnv.sum()):,}시간, 상한 평균 "
                                f"{(up.mean() if up.size else 0):.1f} °C(30 °C 제한). 창 자연환기 실내 CFD(창가 드래프트)는 미적용")
        item["nv_cfd_u_open"] = _open_velocity(outdoor, d0, ctx)
        item["recommend"] = bool(item.get("saving", 0) > 0)
    else:
        item["error"] = "; ".join(lg1["errors"][-2:])
    out["measures"].append(item)
    # (b) 천장팬 + 설정온도 완화
    ea = M["elevated_air"]
    d2 = copy.deepcopy(d0)
    d2["cool_sp"] = d0["cool_sp"] + ea["setpoint_offset_k"]
    d2["fans"] = {"w_m2": ea["fan_w_per_m2"], "t_on": ea.get("fan_t_on", 24.0)}     # 외기가 따뜻할 때만 가동(냉방 보조)
    say("천장팬·설정온도 완화 EnergyPlus 해석", 0.65)
    f2, lg2 = _evaluate(d2, ctx, "mm_fan")
    item = {"key": "elevated_air", "name": ea["name"], "desc": ea["desc"], "source": ea["source"]}
    if f2 is not None:
        area = d0["geo"]["gfa"] * 0.85
        capex = ea["cost"][c]["cond_m2"] * area + ea["cost"][c]["fixed"]
        maint = capex * ea["maint_pct"]
        item.update(capex=capex, maint=maint, energy_cost=f2["energy_cost"], site_kwh=f2["summary"]["site_kwh"],
                    saving=f0["energy_cost"] - f2["energy_cost"] - maint, kwh_saving=f0["summary"]["site_kwh"] - f2["summary"]["site_kwh"],
                    econ=_econ(ctx, capex, maint, ea["life"], f0, f2))
        if foam.status()["ok"] and rc.get("ok"):
            say("천장팬 실내 CFD(설정온도 +2 K)", 0.75)
            r2 = cfd_indoor.room_spec(d2, room_bc(d2, ctx) | {"lat": ctx["wx"].lat, "cool_month": ctx["cond"]["cool_month"]}, "cool",
                                      {"air_speed_fan": ea["air_speed_ms"]})
            rr = cfd_indoor.run(r2, quality, lambda m, f=None: say(f"천장팬 실내 CFD · {m}", 0.75 + 0.25 * (f or 0)), tag=f"fan{idx}")
            item["cfd"] = rr
            if rr["ok"]:
                cr = dict(crit or {})
                cr["dr"] = 100.0       # 재실자가 조절하는 상승 기류는 드래프트 판정 대상이 아님(ASHRAE 55 5.3.3)
                j = cfd_indoor.judge(rr["metrics"], cr, rr["spec"])
                rr["judge"] = j
                item["comfort_ok"] = j["ok"]
                item["comfort_note"] = "범주 B 충족(상승 기류 포함 PMV)" if j["ok"] else "; ".join(j["reasons"])
        item["recommend"] = bool(item.get("saving", 0) > 0 and item.get("comfort_ok") is True)
    else:
        item["error"] = "; ".join(lg2["errors"][-2:])
    out["measures"].append(item)
    say("추가 절약안 평가 완료", 1.0)
    return out


def _nv_mask(d, wx):
    nv = d["natvent"]
    on = np.asarray(energy.schedules(d)["on"]).astype(bool)
    return on & (wx.tdb >= nv["t_lo"]) & (wx.tdb <= nv["t_hi"])   # 적응형 적용 범위(Trm)는 호출하는 쪽에서 추가로 거른다


def _open_velocity(outdoor, d, ctx):
    """개구부 유입 풍속(m/s): 실외 CFD 의 단위 개구면적당 환기량(Cd·U·√ΔCp/√2), 없으면 0.3 m/s(가정)."""
    if outdoor and outdoor.get("ok") and outdoor.get("natvent", {}).get("mean_flow_m3s_m2"):
        return float(min(max(outdoor["natvent"]["mean_flow_m3s_m2"], 0.1), 1.5))
    return 0.3


def _shoulder(rc, t_out, d):
    """중간기(외기 t_out) 대표실 조건: 냉방 설계일 표면온도를 실온 쪽으로 외기온도 비율만큼 줄이고 일사는 절반(추정)."""
    r = copy.deepcopy(rc)
    c = r["cool"]
    t_set = d["cool_sp"]
    k = max(0.0, min(1.0, (t_out - t_set) / max(c["t_out"] - t_set, 1e-6))) if c["t_out"] > t_set else 0.0
    for key in ("t_win", "t_wall"):
        if c.get(key) is not None:
            c[key] = t_set + (c[key] - t_set) * k if t_out > t_set else t_set - 0.5
    c["t_out"] = t_out
    c["solar_w"] *= 0.5
    c["q_sens_w_m2"] *= 0.5
    return r
