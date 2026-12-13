"""생애주기 경제성 분석.

산식(연말 현금흐름, 명목 기준)
  t년 에너지 절감액  S_e,t = S_e,1 × (1+e)^(t-1)            e: 에너지가격 상승률(시나리오)
  t년 물·유지관리     S_w,t, M_t = (1년차 값) × (1+i)^(t-1)   i: 물가상승률
  교체비 R_t: 장비 수명 도래 연도에 (초기비용×교체비율)×(1+i)^t
  잔존가치 V_N: 분석기간 말 잔여수명 비율 × 최종 (재)투자액 (정액 감가)
  NPV = -C0 + Σ (S_e,t + S_w,t - M_t - R_t - G_t - Rc_t)/(1+r)^t + V_N/(1+r)^N
  LCC(대안) = 기준공사비 + C0 + Σ (에너지비_t + 물값_t + M_t + R_t + G_t + Rc_t)/(1+r)^t - V_N/(1+r)^N
  단순회수기간 = C0 / (1년차 순절감액),  할인회수기간 = 누적 할인현금흐름이 0 이상이 되는 첫 해(선형보간)
  IRR: NPV=0이 되는 할인율 (numpy_financial.irr)
"""
import numpy as np

try:
    import numpy_financial as npf
except Exception:  # pragma: no cover
    npf = None


def annuity_factor(rate, growth, n):
    if rate <= -1:
        raise ValueError(f"할인율은 -100%보다 커야 합니다(입력 {rate}).")
    t = np.arange(1, n + 1)
    return float((((1 + growth) ** (t - 1)) / (1 + rate) ** t).sum())


def replacement_pv(capex, life, frac, rate, infl, n, inverter=None):
    """수명 도래 교체비 현재가치와 잔존가치 현재가치."""
    pv_r, last_inv_year, last_inv = 0.0, 0, capex
    if life < 99 and capex > 0:
        y = life
        while y < n:
            amt = capex * frac * (1 + infl) ** y
            pv_r += amt / (1 + rate) ** y
            last_inv_year, last_inv = y, amt
            y += life
        if inverter:
            iy, ifr = inverter
            y = iy
            while y < n:
                if y % life != 0:
                    pv_r += capex * ifr * (1 + infl) ** y / (1 + rate) ** y
                y += iy
    used = n - last_inv_year
    resid = 0.0
    if life < 99 and capex > 0:
        resid = max(0.0, (life - used) / life) * last_inv
    else:
        resid = 0.0
    return pv_r, resid / (1 + rate) ** n


def cashflows(opt, base, econ, n):
    """대안(opt) vs 기준(base) 연도별 현금흐름 표(dict of arrays, 길이 n+1)."""
    r, i, e = econ["discount_rate"], econ["inflation"], econ["escalation_rate"]
    t = np.arange(n + 1)
    cf = {k: np.zeros(n + 1) for k in ["capex", "energy_saving", "water_saving", "maint", "replacement",
                                       "green_power", "recert", "residual", "net"]}
    cf["capex"][0] = -opt["capex_inc"]
    g = (1 + e) ** (t - 1)
    gi = (1 + i) ** (t - 1)
    cf["energy_saving"][1:] = (base["energy_cost"] - opt["energy_cost"]) * g[1:]
    cf["water_saving"][1:] = (base["water_cost"] - opt["water_cost"]) * gi[1:]
    cf["maint"][1:] = -opt["maint_inc"] * gi[1:]
    cf["green_power"][1:] = -opt.get("green_power", 0.0) * gi[1:]
    for comp in opt.get("components", []):
        life, cap, frac = comp["life"], comp["capex"], comp.get("replace_fraction", 1.0)
        if life < 99 and cap > 0:
            y = life
            last_y, last_amt = 0, cap
            while y <= n:
                if y < n:
                    amt = cap * frac * (1 + i) ** y
                    cf["replacement"][y] -= amt
                    last_y, last_amt = y, amt
                y += life
            if comp.get("inverter_year"):
                y = comp["inverter_year"]
                while y < n:
                    if y % life != 0:
                        cf["replacement"][y] -= cap * comp["inverter_fraction"] * (1 + i) ** y
                    y += comp["inverter_year"]
            cf["residual"][n] += max(0.0, (life - (n - last_y)) / life) * last_amt
    ri, rc = opt.get("recert_interval", 0), opt.get("recert_cost", 0.0)
    if ri:
        for y in range(ri, n + 1, ri):
            cf["recert"][y] -= rc * (1 + i) ** y
    cf["net"] = sum(cf[k] for k in cf if k != "net")
    cf["disc"] = cf["net"] / (1 + r) ** t
    cf["cum"] = np.cumsum(cf["net"])
    cf["cum_disc"] = np.cumsum(cf["disc"])
    return cf


def indicators(opt, base, econ, n, base_construction):
    cf = cashflows(opt, base, econ, n)
    r = econ["discount_rate"]
    t = np.arange(n + 1)
    npv = float(cf["disc"].sum())
    first = cf["net"][1] if n >= 1 else 0.0
    spb = opt["capex_inc"] / first if first > 0 else float("inf")

    def payback(cum):
        if cum[0] >= 0:
            return 0.0
        for y in range(1, n + 1):
            if cum[y] >= 0:
                return y - 1 + (-cum[y - 1]) / (cum[y] - cum[y - 1])
        return float("inf")

    irr = None
    if npf is not None and opt["capex_inc"] > 0:
        try:
            v = npf.irr(cf["net"])
            irr = None if v is None or np.isnan(v) else float(v)
        except Exception:
            irr = None
    e, i = econ["escalation_rate"], econ["inflation"]
    pv_energy_opt = opt["energy_cost"] * annuity_factor(r, e, n)
    pv_energy_base = base["energy_cost"] * annuity_factor(r, e, n)
    pv_water_opt = opt["water_cost"] * annuity_factor(r, i, n)
    pv_water_base = base["water_cost"] * annuity_factor(r, i, n)
    pv_other = -float(((cf["maint"] + cf["replacement"] + cf["green_power"] + cf["recert"] + cf["residual"]) / (1 + r) ** t).sum())
    lcc_opt = base_construction + opt["capex_inc"] + pv_energy_opt + pv_water_opt + pv_other
    lcc_base = base_construction + pv_energy_base + pv_water_base
    # NIST Handbook 135(BLCC) 보조 지표: 절감투자비율 SIR = PV(운영 절감) ÷ PV(추가 투자 = 초기투자 + 교체 − 잔존가치),
    # 조정내부수익률 AIRR = (1+r)·SIR^(1/N) − 1, 순절감 NS = PV(운영 절감) − PV(추가 투자) (= NPV)
    dsc = 1.0 / (1 + r) ** t
    pv_sav = float(((cf["energy_saving"] + cf["water_saving"] + cf["maint"] + cf["green_power"] + cf["recert"]) * dsc).sum())
    pv_inv = float((-(cf["capex"] + cf["replacement"] + cf["residual"]) * dsc).sum())
    sir = pv_sav / pv_inv if pv_inv > 1e-9 else None
    airr = ((1 + r) * sir ** (1.0 / n) - 1) if (sir is not None and sir > 0 and n > 0) else None
    return {"npv": npv, "simple_payback": spb, "disc_payback": payback(cf["cum_disc"]), "irr": irr,
            "sir": sir, "airr": airr, "pv_savings": pv_sav, "pv_investment": pv_inv,
            "lcc": lcc_opt, "lcc_base": lcc_base, "lcc_saving": lcc_base - lcc_opt,
            "net_saving_nominal": float(cf["net"].sum()), "cashflow": cf,
            "first_year_net": float(first)}
