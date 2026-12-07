"""OpenFOAM(WSL Ubuntu) 연동: 설치 상태 확인, 케이스 파일 생성(Python dict → OpenFOAM 사전 형식), 실행, 수렴 판정.

실행 방식
- 케이스는 Windows 쪽 runs/cfd/<tag>_<hash>/case 에 만든 뒤, WSL 내부(~/greenlcc_cases/<id>)로 복사해 계산한다.
  (/mnt/c 위에서 직접 계산하면 파일 입출력이 매우 느림) 계산이 끝나면 로그·postProcessing 만 Windows 쪽으로 되가져온다.
- 같은 입력(케이스 내용 해시)의 결과가 있으면 다시 계산하지 않는다(캐시).
- OpenFOAM 이 없거나 실패하면 결과에 그 사실을 명시한다(다른 값으로 대체하지 않음).
설치: GreenLCC_CFD_Setup.bat (tools/setup_cfd.ps1 → tools/setup_cfd.sh)
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time

import numpy as np

from . import db

CFD_DIR = os.path.join(db.RUNS_DIR, "cfd")
CFG_PATH = os.path.join(db.DATA_DIR, "cfd_env.json")
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_status_cache = {"t": 0.0, "val": None}


# ------------------------------------------------------------------ WSL·설치 상태
def _wsl(args, timeout=60):
    env = dict(os.environ, WSL_UTF8="1")
    return subprocess.run(["wsl.exe"] + list(args), capture_output=True, timeout=timeout, env=env, creationflags=_NOWIN)


def _dec(b):
    return (b or b"").decode("utf-8", "replace").replace("\x00", "")


def config():
    """설치 스크립트가 기록한 설정(app/data/cfd_env.json). 없으면 None."""
    try:
        with open(CFG_PATH, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None


def win_to_wsl(path):
    """C:\\GreenLCC\\runs\\x → /mnt/c/GreenLCC/runs/x (설치 경로가 영문이라는 전제 - setup 단계에서 경고)."""
    p = os.path.abspath(path)
    drive, rest = os.path.splitdrive(p)
    return "/mnt/" + drive[0].lower() + rest.replace("\\", "/")


def status(refresh=False):
    """{'ok', 'distro', 'version', 'message', 'nproc'} - 결과를 60초 캐시."""
    now = time.time()
    if not refresh and _status_cache["val"] and now - _status_cache["t"] < 60:
        return _status_cache["val"]
    out = {"ok": False, "distro": None, "version": None, "nproc": None, "message": ""}
    cfg = config()
    try:
        if shutil.which("wsl.exe") is None:
            out["message"] = "WSL 이 설치되어 있지 않습니다."
        elif not cfg:
            out["message"] = "OpenFOAM 이 설치되지 않았습니다(GreenLCC_CFD_Setup.bat 미실행)."
        else:
            out["distro"], out["version"] = cfg["distro"], cfg["version"]
            p = _wsl(["-d", cfg["distro"], "--exec", "bash", "-c",
                      f". {cfg['foam_etc']} >/dev/null 2>&1; command -v buoyantSimpleFoam >/dev/null && nproc"], timeout=60)
            txt = _dec(p.stdout).strip()
            if p.returncode == 0 and txt.isdigit():
                out.update(ok=True, nproc=int(txt),
                           message=f"OpenFOAM v{cfg['version']} 사용 가능 (WSL {cfg['distro']}, CPU {txt}스레드)")
            else:
                out["message"] = f"OpenFOAM 실행 확인 실패: {(_dec(p.stderr) or txt)[-300:]}"
    except subprocess.TimeoutExpired:
        out["message"] = "WSL 응답 시간 초과(첫 실행이면 잠시 후 다시 확인하세요)."
    except Exception as e:      # noqa: BLE001 - 상태 확인은 어떤 오류든 메시지로 돌려준다
        out["message"] = f"WSL 확인 오류: {e!r}"
    _status_cache.update(t=now, val=out)
    return out


# ------------------------------------------------------------------ 사전(dict) → OpenFOAM 파일 형식
class Raw(str):
    """그대로 출력할 토큰(예: 'uniform (0 0 0)', '#include "x"')."""


def _fmt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(round(v, 8)) if isinstance(v, float) else str(v)
    if isinstance(v, tuple):                                   # 벡터·좌표: (x y z)
        return "(" + " ".join(_fmt(x) for x in v) + ")"
    if isinstance(v, list):                                    # 목록: ( a b c ) 또는 여러 줄
        if any(isinstance(x, dict) for x in v):
            return "(\n" + "\n".join(_block(x, 1) if isinstance(x, dict) else "    " + _fmt(x) for x in v) + "\n)"
        return "(" + " ".join(_fmt(x) for x in v) + ")"
    return str(v)


def _block(d, ind=0):
    pad = "    " * ind
    lines = [pad + "{"]
    lines += _body(d, ind + 1)
    lines.append(pad + "}")
    return "\n".join(lines)


def _body(d, ind=0):
    pad = "    " * ind
    out = []
    for k, v in d.items():
        if isinstance(v, dict):
            out.append(f"{pad}{k}")
            out.append(_block(v, ind))
        elif v is None:
            out.append(f"{pad}{k};")
        elif isinstance(k, str) and k.startswith("#"):        # 지시어(#include 등)
            out.append(f"{pad}{k} {v}")
        else:
            out.append(f"{pad}{k} {_fmt(v)};")
    return out


def foam_file(cls, obj, body, location=None):
    head = {"version": 2.0, "format": "ascii", "class": cls, "object": obj}
    if location:
        head["location"] = f'"{location}"'
    txt = "FoamFile\n" + _block(head) + "\n\n" + "\n".join(_body(body)) + "\n"
    return txt


def write_case(case_dir, files):
    """files: {'system/controlDict': text, ...} - 줄바꿈은 LF 로 기록."""
    for rel, text in files.items():
        p = os.path.join(case_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


def case_hash(files, steps):
    h = hashlib.sha1()
    for k in sorted(files):
        h.update(k.encode())
        h.update(files[k].encode())
    h.update(json.dumps(steps).encode())
    return h.hexdigest()[:12]


# ------------------------------------------------------------------ 로그 해석(잔차·수렴)
_RES = re.compile(r"Solving for (\w+), Initial residual = ([0-9.eE+-]+)")
_TIME = re.compile(r"^Time = ([0-9.eE+-]+)", re.M)


def parse_residuals(log_text):
    """반복별 초기 잔차: {'U': [..], 'p_rgh': [..], ...}. 성분(Ux,Uy,Uz)은 U 로 묶어 최댓값."""
    hist, cur = {}, {}
    for blk in re.split(r"\nTime = ", log_text)[1:]:
        cur = {}
        for nm, val in _RES.findall(blk):
            if nm == "age":                 # 공기연령은 마지막에 별도로 푸는 후처리 방정식 → 수렴 판정에서 제외
                continue
            key = "U" if nm in ("Ux", "Uy", "Uz") else nm
            cur[key] = max(cur.get(key, 0.0), float(val)) if key in cur else float(val)
        for k, v in cur.items():
            hist.setdefault(k, []).append(v)
    return hist


def convergence_averaged(hist, probes, tol=5e-3, tol_p=2e-2, mean_tol=0.1, frac=0.2, growth=1.2):
    """통계적 정상상태 판정(부력 유동처럼 정상상태 해석이 약하게 진동하는 경우, 반복 후반 평균장으로 평가할 때).
    ① 마지막 frac 구간 잔차 평균이 tol(압력 tol_p) 이하이고 앞 구간의 growth 배를 넘지 않음(발산 없음)
    ② 감시점(°C 등 절대값 단위)의 마지막 frac 구간 평균과 그 앞 frac 구간 평균 차이 ≤ mean_tol
    반환 {'ok', 'mode', 'final', 'iters', 'notes', 'probe_shift', 'probe_amp'}"""
    iters = max((len(v) for v in hist.values()), default=0)
    notes, ok = [], iters >= 50
    final = {}
    for k, v in hist.items():
        n = max(5, int(len(v) * frac))
        last, prev = float(np.mean(v[-n:])), float(np.mean(v[-2 * n:-n])) if len(v) >= 2 * n else float(np.mean(v[-n:]))
        final[k] = last
        lim = tol_p if k.startswith("p") else tol
        if last > lim:
            ok = False
            notes.append(f"{k} 잔차(구간 평균) {last:.1e} > {lim:.0e}")
        if last > growth * prev:
            ok = False
            notes.append(f"{k} 잔차 증가 추세({prev:.1e} → {last:.1e})")
    shift, amp = {}, {}
    for nm, s in (probes or {}).items():
        s = np.asarray(s, dtype=float)
        n = max(5, int(len(s) * frac))
        if len(s) < 2 * n:
            continue
        shift[nm] = float(abs(s[-n:].mean() - s[-2 * n:-n].mean()))
        amp[nm] = float(s[-n:].max() - s[-n:].min())
        if shift[nm] > mean_tol:
            ok = False
            notes.append(f"감시점 {nm} 구간 평균 변화 {shift[nm]:.2f} > {mean_tol}")
    if iters < 50:
        notes.append("반복 횟수 부족")
    return {"ok": ok, "mode": "averaged", "final": final, "iters": iters, "notes": notes, "probe_shift": shift, "probe_amp": amp}


def convergence(hist, tol=1e-4, tol_p=1e-3, probes=None, window=0.1, drift=0.01):
    """수렴 판정. 잔차: 속도·온도·난류 tol, 압력 tol_p 이하(마지막 반복). 감시점: 마지막 10% 반복에서 변동 1% 이하.
    반환 {'ok', 'final': {변수: 잔차}, 'iters', 'notes': [..]}"""
    final = {k: v[-1] for k, v in hist.items() if v}
    iters = max((len(v) for v in hist.values()), default=0)
    notes, ok = [], iters > 0
    for k, v in final.items():
        lim = tol_p if k.startswith("p") else tol
        if v > lim:
            ok = False
            notes.append(f"{k} 잔차 {v:.1e} > {lim:.0e}")
    if probes:
        for nm, series in probes.items():
            if len(series) < 20:
                continue
            n = max(5, int(len(series) * window))
            tail = series[-n:]
            ref = max(abs(sum(tail) / len(tail)), 1e-6)
            var = (max(tail) - min(tail)) / ref
            if var > drift:
                ok = False
                notes.append(f"감시점 {nm} 변동 {var * 100:.1f}% > {drift * 100:.0f}%")
    if iters == 0:
        notes.append("반복 계산 기록이 없습니다")
    return {"ok": ok, "final": final, "iters": iters, "notes": notes}


# ------------------------------------------------------------------ 실행
def _run_script(wsl_case, win_case, steps, nproc, keep_work=False):
    """steps: [(로그이름, 명령, 병렬여부)] → bash 스크립트. WSL 내부로 복사 → 순서대로 실행 → 결과 되가져오기."""
    L = ["#!/bin/bash", "set -o pipefail",
         f'. "$FOAM_ETC_FILE" >/dev/null 2>&1',
         f'WIN="{win_case}"', f'WORK="$HOME/greenlcc_cases/{wsl_case}"',
         'rm -rf "$WORK"; mkdir -p "$WORK"; cp -r "$WIN/case/." "$WORK/"; cd "$WORK"',
         # 성공·실패와 관계없이 끝나면 WSL 작업 폴더 정리(로그·결과는 단계마다 Windows 쪽에 복사됨)
         ('trap \'cd "$HOME"; rm -rf "$WORK"\' EXIT' if not keep_work else ': keep work dir'),
         'echo started > "$WIN/progress.txt"']
    for name, cmd, par in steps:
        full = f"mpirun --oversubscribe -np {nproc} {cmd} -parallel" if par and nproc > 1 else cmd
        L.append(f'echo "{name}" > "$WIN/stage.txt"')
        L.append(f'{full} > "log.{name}" 2>&1; rc=$?; cp "log.{name}" "$WIN/"')
        L.append(f'if [ $rc -ne 0 ]; then echo "FAILED {name} $rc" > "$WIN/progress.txt"; exit $rc; fi')
    L += ['[ -d postProcessing ] && cp -r postProcessing "$WIN/"']
    L.append('echo done > "$WIN/progress.txt"')
    return "\n".join(L) + "\n"


def run_case(files, steps, tag="cfd", nproc=None, timeout=3600, progress=None, solver_log=None, end_iter=None, keep_work=False):
    """케이스 실행. files: write_case 형식, steps: [(이름, 명령, 병렬)].
    progress(msg, frac) 콜백: solver_log(예 'solver') 로그의 반복 수 / end_iter 로 진행률 계산.
    반환 (out_dir 또는 None, log dict) - log: {'ok','cached','errors','elapsed_s','run_dir','residuals','convergence'}"""
    log = {"tag": tag, "ok": False, "cached": False, "errors": [], "elapsed_s": 0.0, "run_dir": None}
    st = status()
    if not st["ok"]:
        log["errors"].append("CFD 미실행: " + st["message"])
        return None, log
    cfg = config()
    nproc = max(1, min(nproc or (st["nproc"] or 2) - 2, 12))
    hid = case_hash(files, [list(s) for s in steps] + [nproc])
    run_dir = os.path.join(CFD_DIR, f"{tag}_{hid}")
    log["run_dir"] = run_dir
    # 같은 케이스(해시)가 다른 이름(tag)으로 이미 계산돼 있으면 그 결과를 쓴다(예: 절수 등급만 다른 후보)
    import glob as _glob
    for cand in [run_dir] + sorted(_glob.glob(os.path.join(CFD_DIR, f"*_{hid}"))):
        pf = os.path.join(cand, "progress.txt")
        if os.path.exists(pf) and open(pf).read().strip() == "done":
            log.update(ok=True, cached=True, run_dir=cand)
            _attach_logs(log, cand, solver_log)
            return cand, log
    done = os.path.join(run_dir, "progress.txt")
    shutil.rmtree(run_dir, ignore_errors=True)
    write_case(os.path.join(run_dir, "case"), files)
    script = os.path.join(run_dir, "run.sh")
    with open(script, "w", encoding="utf-8", newline="\n") as f:
        f.write(_run_script(f"{tag}_{hid}", win_to_wsl(run_dir), steps, nproc, keep_work))
    env = dict(os.environ, WSL_UTF8="1", FOAM_ETC_FILE=cfg["foam_etc"], WSLENV="FOAM_ETC_FILE/u")
    t0 = time.time()
    proc = subprocess.Popen(["wsl.exe", "-d", cfg["distro"], "--exec", "bash", win_to_wsl(script)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, creationflags=_NOWIN)
    try:
        while proc.poll() is None:
            if time.time() - t0 > timeout:
                proc.kill()
                log["errors"].append(f"CFD 계산 시간 초과({timeout // 60}분)")
                break
            if progress:
                stage = _read(os.path.join(run_dir, "stage.txt")).strip()
                frac = None
                if solver_log and stage == solver_log and end_iter:
                    n = len(_TIME.findall(_read(os.path.join(run_dir, f"log.{solver_log}"))))
                    frac = min(n / end_iter, 1.0)
                progress(stage or "준비", frac)
            time.sleep(2.0)
    finally:
        out = _dec(proc.stdout.read() if proc.stdout else b"")
    log["elapsed_s"] = round(time.time() - t0, 1)
    state = _read(done).strip()
    if state != "done":
        log["errors"].append(f"CFD 실패: {state or '중단됨'} {out[-500:]}".strip())
        stage = _read(os.path.join(run_dir, "stage.txt")).strip()
        if stage:
            tail = _read(os.path.join(run_dir, f"log.{stage}"))[-1500:]
            log["errors"].append(tail)
        return None, log
    log["ok"] = True
    _attach_logs(log, run_dir, solver_log)
    return run_dir, log


def _attach_logs(log, run_dir, solver_log):
    if solver_log:
        hist = parse_residuals(_read(os.path.join(run_dir, f"log.{solver_log}")))
        log["residuals"] = hist
        log["convergence"] = convergence(hist)


def _read(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""
