"""화면 흐름 자동 시험(Streamlit AppTest, 브라우저 없이 실제 app.py 실행).
부지(저장된 도시) → 용도지역 → 대표 예시 → 규모 후보 → 기준안 EnergyPlus 해석 → 미래 기후 민감도 → 설계 대안 → 경제성·SIR·탄소 → 보고서 화면.
--net 을 주면 네덜란드 지도 좌표 부지 조회(공식 필지)도 시험한다.
실행: .venv\\Scripts\\python.exe tests\\t_ui_flow.py [--net]      (시험용 프로젝트 '_UI자동시험' 의 저장 자료는 끝나면 지운다)
"""
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
os.chdir(APP)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from streamlit.testing.v1 import AppTest  # noqa: E402

from core import sitedb  # noqa: E402

fails, n, log = [], 0, []
PROJ = "_UI자동시험"


def chk(ok, msg, detail=""):
    global n
    n += 1
    log.append({"ok": bool(ok), "check": msg, "detail": str(detail)[:200]})
    print(("OK   " if ok else "FAIL ") + msg + (f"  [{str(detail)[:150]}]" if detail else ""), flush=True)
    if not ok:
        fails.append(msg)


def texts(at):
    out = []
    for kind in ("title", "header", "subheader", "markdown", "caption", "info", "success", "warning", "error"):
        for e in getattr(at, kind):
            out.append(str(e.value))
    return "\n".join(out)


def tables(at):
    return "\n".join(df.value.to_string() for df in at.dataframe)


def go(at, page):
    at.sidebar.radio[0].set_value(page).run()
    chk(not at.exception, f"화면 이동: {page} — 예외 없음", at.exception[0].value if at.exception else "")


def click(at, label):
    for b in at.button:
        if label in b.label:
            b.click().run()
            return True
    return False


def wv(at):
    return at.session_state["wver"] if "wver" in at.session_state else 0


at = AppTest.from_file(os.path.join(APP, "app.py"), default_timeout=900)
at.run()
chk(not at.exception, "프로그램 시작 — 예외 없음", at.exception[0].value if at.exception else "")
pages = list(at.sidebar.radio[0].options)
chk(len(pages) == 14, "사이드바에 8개 화면(7: CFD 환경 검증 포함) + 신규 도구 5개(노후 공동주택·연료전환·저탄소 자재·데이터센터·서울 재건축 에너지) + 도움말", len(pages))
P = {p[0]: p for p in pages}

# ---- 화면 1: 프로젝트명, 대지면적·용도지역(저장된 도시 = 서울)
[t for t in at.text_input if "프로젝트명" in t.label][0].set_value(PROJ).run()
at.number_input(key=f"sarea.v{wv(at)}").set_value(1000.0).run()
at.selectbox(key=f"zname.v{wv(at)}").set_value("제2종일반주거지역").run()
zn = at.session_state["inp"]["site"]["zoning"]
chk(not at.exception and zn["bcr"] == 60 and zn["far"] == 250, "화면 1: 용도지역 선택 → 건폐율 60%·용적률 250% 자동 입력(이전 오류 재발 없음)", zn)

if "--net" in sys.argv:
    at.session_state["pick"] = (52.0907, 5.1214)                 # 지도 클릭 대신 좌표 지정(위트레흐트 도심)
    at.run()
    ok = click(at, "이 위치로 부지 조회")
    site_id = at.session_state["inp"]["project"]["city_id"]
    tx = texts(at)
    if "SITE_" in str(site_id):
        pl = [ln for ln in tx.splitlines() if "등록 면적" in ln and "공식 지적 필지" in ln]
        chk(bool(pl) and "Utrecht" in pl[0], "화면 1: 네덜란드 부지 조회 → 공식 지적 필지 번호·등록 면적 표시", pl[:1])
        chk("지적도의 경계선은 표시용" in tx, "화면 1: 필지 경계가 법적 확정 경계가 아니라는 주의 문구 표시")
        pc = (at.session_state["site"] or {}).get("parcel") or {}
        sa = at.session_state["inp"]["geometry"].get("site_area")
        chk(pc.get("area") and sa == float(pc["area"]) and sa != 1000.0, "화면 1: 대지면적이 직접 입력값(1,000)이 아닌 필지 등록 면적으로 바뀜", f"입력칸 {sa} / 필지 {pc.get('area')}")
        go(at, P["3"])
        # 서울로 되돌림(이후 시험은 저장된 도시 기준)
        go(at, P["1"])
        at.session_state["inp"]["project"]["city_id"] = "KR_Seoul"
        at.session_state["inp"]["geometry"]["site_area"] = 1000.0
        at.session_state["inp"]["site"]["zoning"] = {"name": "제2종일반주거지역", "bcr": 60.0, "far": 250.0}
        at.session_state["wver"] = wv(at) + 1
        at.run()
        con = sqlite3.connect(sitedb.DB_PATH)
        con.execute("delete from sites where id=?", (site_id,))
        con.commit()
        con.close()
    else:
        print("SKIP 네덜란드 부지 조회(외부 서비스 응답 없음) — 미검증:", [ln for ln in tx.splitlines() if "실패" in ln][:2])

# ---- 화면 2: 대표 예시, 선택값, 규모 후보
go(at, P["2"])
chk(click(at, "예시 값 채우기"), "화면 2: '예시 값 채우기' 버튼 실행")
inp = at.session_state["inp"]
chk(inp["project"]["use"] == "house" and inp["geometry"]["gfa"] == 150.0 and inp["geometry"]["floors"] == 2, "화면 2: 대표 예시(단독주택 150 m²·2층) 적용",
    (inp["project"]["use"], inp["geometry"]["gfa"], inp["geometry"]["floors"]))
tb = tables(at)
chk("A. 최대 용적" in tb and "2500" in tb, "화면 2: 규모 후보 표(대지 1,000 m²·60%·250% → 최대 연면적 2,500 m²) 표시")
sb = at.selectbox(key=f"ps.envelope.win_u.v{wv(at)}")
opt = [o for o in sb.options if "삼중유리" in o]
chk(len(sb.options) >= 4 and opt, "화면 2: 창호 단열 선택값 목록 표시", len(sb.options))
chk(click(at, "이 수준으로 채우기") and not at.exception, "화면 2: '이 수준으로 채우기' 실행(자동 수준) — 예외 없음")
chk(at.session_state["inp"]["envelope"]["wall_u"] is None, "화면 2: 자동 수준 → 외피 값은 법규 기준 자동(None)")

# ---- 화면 3: 기준안 EnergyPlus 해석, 미래 기후 민감도
go(at, P["3"])
chk(click(at, "기준 설계안 에너지 시뮬레이션 실행"), "화면 3: 기준 설계안 해석 실행")
chk(not at.exception, "화면 3: 해석 후 예외 없음", at.exception[0].value if at.exception else "")
mt = {m.label: m.value for m in at.metric}
eui = [v for k, v in mt.items() if "EUI" in k]
chk(bool(eui), "화면 3: EUI 지표 표시", eui[:1])
src = [str(c.value) for c in at.caption if "EnergyPlus" in str(c.value)] + [ln for ln in texts(at).splitlines() if "EnergyPlus" in ln]
chk(any("EnergyPlus" in s for s in src), "화면 3: 결과가 EnergyPlus 실해석임을 표시")
chk(click(at, "민감도 해석 실행"), "화면 3: 미래 기후 민감도 실행(간편)")
fr = at.session_state["fut_rows"]["rows"] if "fut_rows" in at.session_state else []
chk(len(fr) == 4 and fr[3]["cool_kwh_m2"] > fr[0]["cool_kwh_m2"] and fr[3]["heat_kwh_m2"] < fr[0]["heat_kwh_m2"], "화면 3: +1·+2·+3 K 결과 표(냉방 증가·난방 감소)",
    [(r["dT"], round(r["heat_kwh_m2"], 1), round(r["cool_kwh_m2"], 1)) for r in fr])

# ---- 화면 4: 수준 적용 → 대안 해석·저장
go(at, P["4"])
chk(click(at, "아래 옵션에 적용"), "화면 4: 성능 수준을 옵션 폼에 적용")
chk(click(at, "이 대안 에너지 시뮬레이션 실행"), "화면 4: 대안 해석 실행")
chk(not at.exception and not [e for e in at.error], "화면 4: 대안 해석 후 오류 없음", [str(e.value)[:120] for e in at.error][:1])
A = at.session_state["alts"] if "alts" in at.session_state else {}
chk(len(A) == 1, "화면 4: 대안 1개 저장", list(A))
if A:
    a = list(A.values())[0]
    i20 = a["cmp"]["ind"].get(20) or a["cmp"]["ind"].get("20")
    chk("sir" in i20 and "airr" in i20, "화면 4: 대안 경제성에 SIR·AIRR 포함", {k: i20.get(k) for k in ("sir", "airr", "npv")})
    chk(a["res"]["annual"]["eui"] > 0 and "EnergyPlus" in a["res"]["source"], "화면 4: 대안도 EnergyPlus로 재해석", a["res"]["source"])

# ---- 화면 5: 경제성·탄소
go(at, P["5"])
tb = tables(at)
chk("SIR(20년)" in tb and "AIRR(20년)" in tb, "화면 5: 요약표에 SIR·AIRR 열 표시")
chk("내재탄소 t (추정)" in tb and "운영탄소 tCO₂e/년" in tb, "화면 5: 생애주기 탄소 표(운영·내재 구분) 표시")
at.selectbox(key="carbon_level").set_value("t2030").run()
chk(not at.exception and "내재탄소 t (추정)" in tables(at), "화면 5: 내재탄소 수준 변경(2030 목표) — 예외 없음")
chk("RIBA" in texts(at), "화면 5: 탄소 출처(RIBA·배출계수) 표시")

# ---- 화면 6·7(CFD)·8·도움말: 열리는지 확인
for k in ("6", "7", "8", "ℹ"):
    if k in P:
        go(at, P[k])
        if k == "7":
            tx = texts(at)
            chk("OpenFOAM" in tx or "CFD" in tx, "화면 7: CFD 화면 표시(설치 상태 또는 탭)", tx[:80])

# ---- 시험 자료 정리
con = sqlite3.connect(sitedb.DB_PATH)
d = con.execute("delete from alternatives where project like ?", (PROJ + "|%",)).rowcount
con.commit()
con.close()
print(f"(정리: 시험용 대안 {d}건 삭제)")
print(f"\n화면 흐름 점검 {n}건, 실패 {len(fails)}건")
os.makedirs(os.path.join(ROOT, "outputs", "validation"), exist_ok=True)
json.dump({"checks": n, "fails": fails, "log": log}, open(os.path.join(ROOT, "outputs", "validation", "ui_flow.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
sys.exit(1 if fails else 0)
