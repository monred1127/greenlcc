"""에너지저장장치(ESS) 시간별 운전 모델(단순 규칙 기반).

운전 규칙: ① 태양광 잉여전력을 먼저 충전 ② 요금이 싼 시간대(해당 일의 단가 하위 구간)에 계통 충전(시간대별 요금제일 때)
③ 요금이 비싼 시간대·부하가 큰 시간에 방전(해당 일 최대부하를 깎는 방향). 왕복효율·출력 한도 반영.
※ 최적제어가 아닌 규칙 기반 근사이며, 수요요금 절감은 '매일 피크를 깎는 운전'이 실제로 유지된다는 가정이다.
"""
import numpy as np


def dispatch(elec_h, pv_h, rate_h, kwh, kw=None, rte=0.88, grid_charge=True):
    """반환: (계통 관점 부하 elec_eff, 태양광 pv_eff, 통계). elec_eff−min(pv_eff,elec_eff) = 계통 수전."""
    kw = kw or kwh / 2.0
    n = len(elec_h)
    eta = rte ** 0.5
    soc = 0.0
    ch_pv, ch_grid, dis = np.zeros(n), np.zeros(n), np.zeros(n)
    net = elec_h - pv_h
    for d0 in range(0, n, 24):
        sl = slice(d0, d0 + 24)
        nd, rd = net[sl], rate_h[sl]
        tou = float(np.ptp(rd)) > 1e-9          # 그날 안에서 단가 차이가 있을 때만 계통 충전(차익거래)
        # 방전 목표선: 그날 순부하를 저장용량만큼 깎을 수 있는 수평선(피크 저감)
        pos = np.clip(nd, 0, None)
        lo, hi = 0.0, float(pos.max())
        cap = kwh * eta
        for _ in range(25):
            mid = (lo + hi) / 2
            if np.clip(pos - mid, 0, kw).sum() > cap:
                lo = mid
            else:
                hi = mid
        target = hi
        cheap = rd <= np.quantile(rd, 0.3) if tou else np.zeros(24, bool)
        dear = rd >= np.quantile(rd, 0.7) if tou else np.ones(24, bool)
        for h in range(24):
            i = d0 + h
            if nd[h] < 0:                                   # PV 잉여 → 충전
                c = min(-nd[h], kw, (kwh - soc) / eta)
                ch_pv[i] = c
                soc += c * eta
            elif grid_charge and cheap[h] and nd[h] < target:        # 경부하 시간 계통 충전
                c = min(kw, (kwh - soc) / eta, max(target - nd[h], 0.0))
                ch_grid[i] = c
                soc += c * eta
            elif nd[h] > target and (dear[h] or not tou):
                x = min(nd[h] - target, kw, soc * eta)
                dis[i] = x
                soc -= x / eta
    elec_eff = elec_h + ch_grid - dis
    pv_eff = pv_h - ch_pv
    return elec_eff, pv_eff, {"charge_pv_kwh": float(ch_pv.sum()), "charge_grid_kwh": float(ch_grid.sum()),
                              "discharge_kwh": float(dis.sum()), "loss_kwh": float(ch_pv.sum() + ch_grid.sum() - dis.sum()),
                              "cycles": float(dis.sum() / max(kwh, 1e-9)),
                              "peak_before_kw": float(np.clip(net, 0, None).max()),
                              "peak_after_kw": float(np.clip(elec_eff - pv_eff, 0, None).max())}
