"""app.py의 기존 화면 블록을 새 7개 화면 구조(legacy 번호)로 연결. 한 번만 실행."""
import os

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "app.py")
t = open(P, encoding="utf-8").read().replace("\r\n", "\n")
REP = [
    ('elif page.startswith("2"):\n    st.header("2. 친환경 인증 선택")', 'elif legacy == "2":\n    st.markdown("#### ① 인증 선택·기준 설정")'),
    ('elif page.startswith("3"):\n    st.header("3. 분석 실행")', 'elif legacy == "3":\n    st.markdown("#### ② 분석 실행")'),
    ('elif page.startswith("4"):\n    st.header("4. 결과 비교")', 'elif legacy == "4":\n    st.markdown("#### ③ 결과 비교")'),
    ('elif page.startswith("5"):\n    st.header("5. 보고서 출력")', 'elif legacy == "5":'),
    ('# ------------------------------------------------------------------ 도움말\nelse:', '# ------------------------------------------------------------------ 도움말\nelif page.startswith("ℹ"):'),
    ('R = analysis.run_analysis(copy.deepcopy(inp), progress=cb)', 'R = analysis.run_analysis(copy.deepcopy(st.session_state.get("cert_inp") or inp), progress=cb)'),
    ("'4. 결과 비교' 화면으로 이동하세요.", "위 단계에서 '③ 결과 비교'를 선택하세요."),
    ("먼저 '3. 분석 실행'을 진행하세요.", "먼저 '② 분석 실행'을 진행하세요."),
    ('            num("재실인원 (명)", "systems", "occupants", step=10.0, help="비우면 용도별 재실밀도 기본값(업무 12 m²/인)")',
     '            num("난방 설정온도 (°C)", "operation", "heat_sp", step=0.5, minv=14.0, maxv=26.0)\n'
     '            num("냉방 설정온도 (°C)", "operation", "cool_sp", step=0.5, minv=20.0, maxv=30.0)'),
]
for a, b in REP:
    if a not in t:
        print("NOT FOUND:", a[:70].replace("\n", "\\n"))
        continue
    t = t.replace(a, b)
open(P, "w", encoding="utf-8", newline="\n").write(t)
print("done")
