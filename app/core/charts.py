"""보고서(PDF)용 matplotlib 차트. 화면(UI)은 plotly를 사용."""
import io
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

FONT_PATHS = [r"C:\Windows\Fonts\malgun.ttf", r"C:\Windows\Fonts\NanumGothic.ttf"]
for fp in FONT_PATHS:
    if os.path.exists(fp):
        font_manager.fontManager.addfont(fp)
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=fp).get_name()
        break
plt.rcParams["axes.unicode_minus"] = False
PALETTE = {"LEED": "#2E7D32", "GSEED": "#1565C0", "BREEAM-NL": "#EF6C00", "base": "#9E9E9E"}
MONTHS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"]


def _png(fig):
    bio = io.BytesIO()
    fig.tight_layout()
    fig.savefig(bio, format="png", dpi=160)
    plt.close(fig)
    bio.seek(0)
    return bio


def short(o):
    fam = {"LEED": "LEED", "GSEED": "G-SEED", "BREEAM-NL": "BREEAM"}[o["family"]]
    ver = " v5" if o["scheme"] == "LEED_v5" else (" v4.1" if o["scheme"] == "LEED_v41" else "")
    g = o["grade"].split("(")[0]
    return f"{fam}{ver}\n{g}"


def bar_capex(opts, sym):
    fig, ax = plt.subplots(figsize=(9, 3.6))
    labels = [short(o) for o in opts]
    v = [o["capex_inc"] / 1e6 for o in opts]
    ax.bar(range(len(v)), v, color=[PALETTE[o["family"]] for o in opts])
    ax.set_xticks(range(len(v)), labels, fontsize=7)
    ax.set_ylabel(f"추가 초기투자비 (백만 {sym})")
    ax.set_title("인증 등급별 추가 초기투자비 (법규 충족 기준안 대비)")
    ax.grid(axis="y", alpha=0.3)
    return _png(fig)


def bar_energy(opts, base, gfa):
    fig, ax = plt.subplots(figsize=(9, 3.6))
    labels = ["기준안"] + [short(o) for o in opts]
    v = [base["site_kwh"] / 1e3] + [o["site_kwh"] / 1e3 for o in opts]
    pv = [base["pv_kwh"] / 1e3] + [o["pv_kwh"] / 1e3 for o in opts]
    cols = [PALETTE["base"]] + [PALETTE[o["family"]] for o in opts]
    ax.bar(range(len(v)), v, color=cols, label="사이트 에너지 사용량")
    ax.bar(range(len(v)), [-p for p in pv], color="#FBC02D", label="태양광 발전(-)")
    ax.set_xticks(range(len(v)), labels, fontsize=7)
    ax.set_ylabel("MWh/년")
    ax.set_title("인증 등급별 연간 에너지 사용량")
    ax.legend(fontsize=7)
    ax.grid(axis="y", alpha=0.3)
    return _png(fig)


def bar_opex(opts, base, sym):
    fig, ax = plt.subplots(figsize=(9, 3.6))
    labels = ["기준안"] + [short(o) for o in opts]
    e = [base["energy_cost"] / 1e6] + [o["energy_cost"] / 1e6 for o in opts]
    w = [base["water_cost"] / 1e6] + [o["water_cost"] / 1e6 for o in opts]
    m = [0] + [(o["maint_inc"] + o["green_power"]) / 1e6 for o in opts]
    x = np.arange(len(e))
    ax.bar(x, e, label="에너지 비용", color="#455A64")
    ax.bar(x, w, bottom=e, label="상하수도", color="#4FC3F7")
    ax.bar(x, m, bottom=np.array(e) + np.array(w), label="추가 유지관리·재생에너지 조달", color="#FFB74D")
    ax.set_xticks(x, labels, fontsize=7)
    ax.set_ylabel(f"백만 {sym}/년")
    ax.set_title("인증 등급별 연간 운영비 (1년차)")
    ax.legend(fontsize=7)
    ax.grid(axis="y", alpha=0.3)
    return _png(fig)


def line_cum(opts, n, sym):
    fig, ax = plt.subplots(figsize=(9, 3.8))
    for o in opts:
        cf = o["ind"][n]["cashflow"]
        ax.plot(range(n + 1), cf["cum_disc"] / 1e6, label=short(o).replace("\n", " "), color=PALETTE[o["family"]],
                alpha=0.85, lw=1.4, ls="-" if "v5" in short(o) or o["family"] != "LEED" else "--")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xlabel("연도")
    ax.set_ylabel(f"누적 할인 순현금흐름 (백만 {sym})")
    ax.set_title(f"누적 절감액과 투자 회수 시점 ({n}년, 할인 기준)")
    ax.legend(fontsize=6, ncol=3)
    ax.grid(alpha=0.3)
    return _png(fig)


def bar_lcc(opts, base_lcc, sym):
    fig, ax = plt.subplots(figsize=(9, 3.8))
    labels = [short(o) for o in opts]
    x = np.arange(len(opts))
    for k, n in enumerate((10, 20, 30)):
        v = [(o["ind"][n]["lcc"] - o["ind"][n]["lcc_base"]) / 1e6 for o in opts]
        ax.bar(x + (k - 1) * 0.27, v, width=0.27, label=f"{n}년")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xticks(x, labels, fontsize=7)
    ax.set_ylabel(f"LCC 증감 (백만 {sym}, 기준안 대비)")
    ax.set_title("10·20·30년 생애주기비용(LCC) 비교 (음수 = 기준안보다 유리)")
    ax.legend(fontsize=7)
    ax.grid(axis="y", alpha=0.3)
    return _png(fig)


def sens(opts, sym):
    fig, ax = plt.subplots(figsize=(9, 3.6))
    scs = [("freeze", "동결"), ("esc2", "+2%/년"), ("esc5", "+5%/년"), ("custom", "사용자")]
    x = np.arange(len(opts))
    for k, (sc, lab) in enumerate(scs):
        v = [o["scenarios"][sc]["npv"] / 1e6 for o in opts]
        ax.bar(x + (k - 1.5) * 0.2, v, width=0.2, label=lab)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xticks(x, [short(o) for o in opts], fontsize=7)
    ax.set_ylabel(f"NPV (백만 {sym})")
    ax.set_title("에너지 가격 시나리오별 순현재가치(NPV) 민감도 - 가정에 따른 분석이며 예측이 아님")
    ax.legend(fontsize=7)
    ax.grid(axis="y", alpha=0.3)
    return _png(fig)


def scatter(opts, n, sym):
    fig, ax = plt.subplots(figsize=(7, 4))
    for o in opts:
        pv_sav = o["ind"][n]["npv"] + o["capex_inc"]
        ax.scatter(o["capex_inc"] / 1e6, pv_sav / 1e6, color=PALETTE[o["family"]], s=40)
        ax.annotate(short(o).replace("\n", " "), (o["capex_inc"] / 1e6, pv_sav / 1e6), fontsize=6)
    lim = max([o["capex_inc"] / 1e6 for o in opts] + [1])
    ax.plot([0, lim], [0, lim], "k--", lw=0.8, label="절감 현재가치 = 투자비 (손익분기)")
    ax.set_xlabel(f"추가 초기투자비 (백만 {sym})")
    ax.set_ylabel(f"{n}년 절감 현재가치 (백만 {sym})")
    ax.set_title("초기투자비와 장기 절감효과의 관계")
    ax.legend(fontsize=7)
    ax.grid(alpha=0.3)
    return _png(fig)


def monthly(base, opt):
    fig, ax = plt.subplots(figsize=(9, 3.4))
    from .energy import ELEC_EU, FUEL_EU
    for k, (lab, f, c) in enumerate((("기준안", base, "#9E9E9E"), ("추천안", opt, "#2E7D32"))):
        mon = f["summary"]["monthly"]
        e = sum(mon[x] for x in ELEC_EU) / 1e3
        g = sum(mon[x] for x in FUEL_EU) / 1e3 + (mon["heat_dh"] + mon["dhw_dh"] + mon["cool_dc"]) / 1e3
        x = np.arange(12) + (k - 0.5) * 0.38
        ax.bar(x, e, width=0.38, color=c, label=f"{lab} 전력")
        ax.bar(x, g, width=0.38, bottom=e, color=c, alpha=0.45, label=f"{lab} 연료·지역난방")
    ax.set_xticks(range(12), [m + "월" for m in MONTHS], fontsize=7)
    ax.set_ylabel("MWh")
    ax.set_title("월별 에너지 소비량")
    ax.legend(fontsize=7, ncol=2)
    ax.grid(axis="y", alpha=0.3)
    return _png(fig)
