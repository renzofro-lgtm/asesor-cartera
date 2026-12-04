"""Métricas de rendimiento y riesgo, y pronóstico de volatilidad con GARCH."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm, skew, kurtosis


def drawdown(equity: pd.Series) -> pd.Series:
    return equity / equity.cummax() - 1


def performance(ret: pd.Series, periods: int = 52, rf: float | pd.Series = 0.0) -> dict:
    """ret: retornos simples por período."""
    r = ret.dropna()
    if r.empty:
        return {}
    rf_p = (rf.reindex(r.index).fillna(0) if isinstance(rf, pd.Series) else rf / periods)
    eq = (1 + r).cumprod()
    years = len(r) / periods
    cagr = eq.iloc[-1] ** (1 / years) - 1
    vol = r.std() * np.sqrt(periods)
    ex = r - rf_p
    down = r[r < 0].std() * np.sqrt(periods)
    dd = drawdown(eq)
    mdd = dd.min()
    return {
        "cagr": float(cagr), "vol": float(vol),
        "sharpe": float(ex.mean() / r.std() * np.sqrt(periods)) if r.std() > 0 else None,
        "sortino": float(ex.mean() * periods / down) if down > 0 else None,
        "max_caida": float(mdd),
        "calmar": float(cagr / -mdd) if mdd < 0 else None,
        "peor_periodo": float(r.min()), "mejor_periodo": float(r.max()),
        "pct_periodos_positivos": float((r > 0).mean()),
        "anios": float(years),
        "caida_actual": float(dd.iloc[-1]),
    }


def var_cvar(ret: pd.Series, alpha: float = 0.05) -> dict:
    """VaR/CVaR histórico, normal y Cornish-Fisher (corrige asimetría y colas)."""
    r = ret.dropna().values
    q = np.quantile(r, alpha)
    z = norm.ppf(alpha)
    s, k = skew(r), kurtosis(r)  # exceso de curtosis
    zcf = z + (z**2 - 1) * s / 6 + (z**3 - 3 * z) * k / 24 - (2 * z**3 - 5 * z) * s**2 / 36
    mu, sd = r.mean(), r.std()
    return {
        "nivel": 1 - alpha,
        "var_historico": float(-q), "cvar_historico": float(-r[r <= q].mean()),
        "var_normal": float(-(mu + z * sd)),
        "var_cornish_fisher": float(-(mu + zcf * sd)),
        "asimetria": float(s), "exceso_curtosis": float(k),
    }


def garch_forecast(daily_ret: pd.Series, periods_per_year: int = 252,
                   horizons=(5, 21, 63)) -> dict:
    """GJR-GARCH(1,1) con innovaciones t de Student: captura el efecto apalancamiento
    (las caídas suben más la volatilidad que las subas)."""
    from arch import arch_model
    r = daily_ret.dropna().iloc[-2520:] * 100   # últimos ~10 años, en %
    am = arch_model(r, vol="GARCH", p=1, o=1, q=1, dist="t", mean="Constant")
    res = am.fit(disp="off")
    f = res.forecast(horizon=max(horizons), reindex=False).variance.values[-1]
    out = {"vol_actual_anual": float(np.sqrt(res.conditional_volatility.iloc[-1] ** 2
                                             * periods_per_year) / 100)}
    for h in horizons:
        out[f"vol_pronostico_{h}d_anual"] = float(np.sqrt(f[:h].mean() * periods_per_year) / 100)
    p = res.params
    out["persistencia"] = float(p["alpha[1]"] + p["beta[1]"] + 0.5 * p["gamma[1]"])
    if out["persistencia"] < 0.995:
        out["vol_largo_plazo_anual"] = float(np.sqrt(p["omega"] / (1 - out["persistencia"])
                                                     * periods_per_year) / 100)
    else:   # IGARCH: los shocks no se disipan; no existe una vol de largo plazo estable
        out["vol_largo_plazo_anual"] = None
        out["nota"] = "Persistencia ≈ 1: los shocks de volatilidad no se disipan (IGARCH)."
    out["grados_libertad_t"] = float(p["nu"])
    return out


def risk_contributions(w: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """Qué fracción del riesgo total aporta cada activo (suma 1)."""
    port_var = w @ cov @ w
    return w * (cov @ w) / port_var
