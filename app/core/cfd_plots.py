"""CFD 결과 그림(matplotlib PNG) - 화면과 보고서에서 같은 그림을 쓴다."""
import math

import numpy as np

from .charts import _png, plt     # 한글 글꼴 설정 포함

LAWSON_COLORS = {"A": "#1a9850", "B": "#91cf60", "C": "#fee08b", "D": "#fc8d59", "E": "#d73027"}


def _tri(ax, x, y, v, cmap, label, vmin=None, vmax=None, levels=14):
    import matplotlib.tri as mtri
    t = mtri.Triangulation(x, y)
    cs = ax.tricontourf(t, v, levels=np.linspace(vmin if vmin is not None else np.nanmin(v),
                                                 vmax if vmax is not None else np.nanmax(v), levels), cmap=cmap, extend="both")
    cb = plt.colorbar(cs, ax=ax, shrink=0.85, pad=0.02)
    cb.set_label(label, fontsize=7)
    cb.ax.tick_params(labelsize=6)
    return cs


def plane_panels(res, title=""):
    """실내 1.1 m 단면: 온도·풍속·PMV·DR 4장 + 재실 영역 경계. res: cfd_indoor.run 결과."""
    m, s = res["metrics"], res["spec"]
    p = m["plane"]
    D, W = s["D"], s["W"]
    fig, axs = plt.subplots(1, 4, figsize=(13, 3.3))
    specs = [("T", "공기온도 (°C)", "RdYlBu_r", None, None), ("U", "풍속 (m/s)", "viridis", 0.0, max(0.4, float(np.nanmax(p["U"])))),
             ("PMV", "PMV", "RdBu_r", -1.5, 1.5), ("DR", "드래프트율 DR (%)", "magma_r", 0.0, 40.0)]
    for ax, (k, lab, cm, lo, hi) in zip(axs, specs):
        _tri(ax, p["x"], p["y"], p[k], cm, lab, lo, hi)
        ax.add_patch(plt.Rectangle((1.0, 0.3), D - 1.3, W - 0.6, fill=False, ls="--", lw=0.8, ec="k"))
        ax.plot([0, 0], [s["win"]["y0"], s["win"]["y1"]], color="#29b6f6", lw=5, solid_capstyle="butt")
        ax.set_aspect("equal")
        ax.set_xlim(0, D)
        ax.set_ylim(0, W)
        ax.set_xlabel("창에서 거리 x (m)", fontsize=7)
        ax.tick_params(labelsize=6)
        ax.set_title(lab, fontsize=8)
    axs[0].set_ylabel("실 폭 y (m)", fontsize=7)
    fig.suptitle(title or "재실 높이 1.1 m 단면 (점선: ASHRAE 55 재실 영역, 파란 선: 창)", fontsize=9)
    return _png(fig)


def section_panel(res, title=""):
    """실 중앙 연직 단면: 온도 + 속도 벡터."""
    sec, s = res["metrics"].get("section"), res["spec"]
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    if sec is None:
        ax.text(0.5, 0.5, "단면 결과 없음", ha="center")
        return _png(fig)
    _tri(ax, sec["x"], sec["z"], sec["T"], "RdYlBu_r", "공기온도 (°C)")
    k = max(1, len(sec["x"]) // 350)
    ax.quiver(sec["x"][::k], sec["z"][::k], sec["Ux"][::k], sec["Uz"][::k], scale=4.0, width=0.003, color="k", alpha=0.7)
    w = s["win"]
    ax.plot([0, 0], [w["z0"], w["z1"]], color="#29b6f6", lw=5, solid_capstyle="butt")
    ax.axhline(1.1, color="gray", lw=0.6, ls=":")
    ax.set_aspect("equal")
    ax.set_xlim(0, s["D"])
    ax.set_ylim(0, s["H"])
    ax.set_xlabel("창에서 거리 x (m)", fontsize=7)
    ax.set_ylabel("높이 z (m)", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.set_title(title or f"실 중앙 연직 단면 - {s['supply_label']}", fontsize=8)
    return _png(fig)


def residual_panel(res, title="잔차 이력"):
    r = res.get("residuals") or {}
    fig, ax = plt.subplots(figsize=(5.0, 2.8))
    for k, v in r.items():
        ax.semilogy(np.linspace(1, res["meta"]["end_iter"], len(v)), v, lw=0.9, label=k)
    ax.set_xlabel("반복", fontsize=7)
    ax.set_ylabel("초기 잔차", fontsize=7)
    ax.legend(fontsize=6, ncol=3)
    ax.tick_params(labelsize=6)
    ax.set_title(title, fontsize=8)
    return _png(fig)


def cp_panel(outdoor):
    """풍향별 외벽 방위 Cp 막대."""
    fig, ax = plt.subplots(figsize=(6.5, 3.0))
    tab = outdoor.get("cp_table") or {}
    dirs = sorted(tab)
    if not dirs:
        ax.text(0.5, 0.5, "Cp 결과 없음", ha="center")
        return _png(fig)
    azs = sorted({round(a) % 360 for wd in dirs for a, _ in tab[wd]})
    wbar = 0.8 / len(dirs)
    for j, wd in enumerate(dirs):
        vals = {round(a) % 360: c for a, c in tab[wd]}
        ax.bar(np.arange(len(azs)) + j * wbar, [vals.get(a) or 0 for a in azs], wbar, label=f"풍향 {wd:.0f}°")
    ax.axhline(0, color="k", lw=0.6)
    ax.set_xticks(np.arange(len(azs)) + 0.4 - wbar / 2, [f"{a}°" for a in azs], fontsize=7)
    ax.set_xlabel("외벽 방위(외향 법선, 북=0°)", fontsize=7)
    ax.set_ylabel("면 평균 풍압계수 Cp", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.legend(fontsize=6, ncol=4)
    ax.set_title("대상 건물 외벽 풍압계수 (실외 CFD)", fontsize=8)
    return _png(fig)


def lawson_panel(outdoor, target=None):
    c = outdoor.get("comfort")
    fig, ax = plt.subplots(figsize=(5.6, 5.0))
    if not c:
        ax.text(0.5, 0.5, "풍쾌적 결과 없음", ha="center")
        return _png(fig)
    for cls, col in LAWSON_COLORS.items():
        m = c["cls"] == cls
        if m.any():
            ax.scatter(c["x"][m], c["y"][m], s=9, c=col, marker="s", lw=0, label=f"{cls} ({c['share_pct'][cls]:.0f}%)")
    if c["unsafe"].any():
        ax.scatter(c["x"][c["unsafe"]], c["y"][c["unsafe"]], s=10, facecolors="none", edgecolors="k", lw=0.6, label="안전 위험(15 m/s)")
    if target:
        xs, ys = zip(*(list(target) + [target[0]]))
        ax.fill(xs, ys, color="#555", alpha=0.9)
    ax.set_aspect("equal")
    ax.set_xlabel("동 (m)", fontsize=7)
    ax.set_ylabel("북 (m)", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.legend(fontsize=6, loc="upper right", markerscale=3)
    ax.set_title("보행자 풍쾌적(Lawson, 지상 1.5 m)\nA 앉기 · B 서기 · C 걷기 · D 빠른 걸음 · E 불쾌", fontsize=8)
    return _png(fig)


def rose_panel(outdoor):
    s = outdoor["rose"]["sectors"]
    fig = plt.figure(figsize=(3.2, 3.2))
    ax = fig.add_subplot(projection="polar")
    th = np.radians([x["deg"] for x in s])
    ax.set_theta_zero_location("N")
    ax.set_theta_direction(-1)
    ax.bar(th, [x["freq_pct"] for x in s], width=math.radians(40), color=["#ef6c00" if x["deg"] in outdoor["dirs"] else "#90a4ae" for x in s])
    ax.set_xticks(th, [x["sector"] for x in s], fontsize=7)
    ax.tick_params(labelsize=6)
    ax.set_title("풍배도(빈도 %) - 주황: 해석 풍향", fontsize=8)
    return _png(fig)
