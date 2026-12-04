"""Backtest walk-forward con costos.

Regla de oro: en cada fecha de decisión el modelo solo conoce el pasado.
- El HMM se reentrena cada `refit` semanas con datos hasta esa fecha.
- La estandarización de variables usa solo la ventana de entrenamiento.
- Las probabilidades de régimen son filtradas (no suavizadas).
- La decisión de la semana t se aplica al retorno de la semana t+1.
- Cada cambio de cartera paga comisión + spread.

Estrategias comparadas:
- Buy & hold SPY (benchmark)
- Cartera actual estática (85% SPY / 15% BTC, rebalanceo anual)
- Tendencia 200 días (SPY o caja)
- Momentum dual (Antonacci): el mejor entre activos de riesgo si supera a caja, si no bonos
- Regímenes de Markov + optimización con costos (la estrategia propia)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..models.regime import RegimeModel, conditional_stats
from ..portfolio.allocate import bl_regime_target, regime_mixture
from ..portfolio.optimize import apply_band
from ..risk.metrics import performance


def _turnover_cost(w_new, w_old, costs):
    return float(np.sum(np.abs(w_new - w_old) * costs))


def regime_strategy(weekly_ret: pd.DataFrame, features: pd.DataFrame, costs: np.ndarray,
                    caps: np.ndarray, *, min_train: int = 260, refit: int = 13,
                    band: float = 0.05, risk_aversion: float = 2.5,
                    max_vol: float | None = 0.16, n_candidates=(2, 3, 4), n_inits: int = 4,
                    min_history: int = 104, seed: int = 0,
                    prior: np.ndarray | None = None) -> dict:
    """prior: cartera de referencia de Black-Litterman (por defecto, 100% primer activo)."""
    idx = features.index.intersection(weekly_ret.index)
    F, R = features.loc[idx], weekly_ret.loc[idx]
    N = R.shape[1]
    w = np.zeros(N)
    cash_col = list(R.columns).index("BIL") if "BIL" in R.columns else None
    if cash_col is not None:
        w[cash_col] = 1.0
    rets, weights, regimes, model, stats = [], [], [], None, None
    for t in range(min_train, len(idx) - 1):
        if model is None or (t - min_train) % refit == 0:
            Ftr = F.iloc[:t + 1]
            model = RegimeModel(n_candidates, n_inits=n_inits, seed=seed).fit(
                Ftr, asset_ret=R.iloc[:t + 1, 0])
            probs_tr = model.filter(Ftr)
            stats = conditional_stats(R.iloc[:t + 1].fillna(0), probs_tr)
            avail = (R.iloc[:t + 1].notna().sum() >= min_history).values
        p_t = model.filter(F.iloc[:t + 1]).iloc[-1].values
        p1 = p_t @ model.fit_.transmat
        mu, cov, n_eff = regime_mixture(p1, stats, model.fit_.names, N)
        ub = np.where(avail, caps, 0.0)
        w_prior = prior if prior is not None else np.eye(N)[0]
        w_prior = np.where(avail, w_prior, 0.0)
        w_prior = w_prior / w_prior.sum()
        target = bl_regime_target(mu, cov, n_eff, w_prior, w, costs, ub,
                                  delta=risk_aversion, max_vol=max_vol)["w"]
        new_w = apply_band(target, w, band, caps=ub)
        cost = _turnover_cost(new_w, w, costs)
        r_next = R.iloc[t + 1].fillna(0).values
        port = float(new_w @ r_next) - cost
        # deriva de pesos por el mercado
        grown = new_w * (1 + r_next)
        w = grown / grown.sum() if grown.sum() > 0 else new_w
        rets.append(port)
        weights.append(new_w)
        regimes.append(model.fit_.names[int(np.argmax(p_t))])
    dates = idx[min_train + 1: len(idx)]
    return {"ret": pd.Series(rets, index=dates),
            "weights": pd.DataFrame(weights, index=dates, columns=R.columns),
            "regime": pd.Series(regimes, index=dates)}


def buy_hold(weekly_ret: pd.Series) -> pd.Series:
    return weekly_ret.fillna(0)


def static_mix(weekly_ret: pd.DataFrame, target: dict, costs: dict, rebalance_weeks=52):
    cols = list(target)
    R = weekly_ret[cols].fillna(0)
    tw = np.array([target[c] for c in cols])
    c = np.array([costs.get(x, 0.006) for x in cols])
    w, out = tw.copy(), []
    for i, (_, r) in enumerate(R.iterrows()):
        cost = 0.0
        if i % rebalance_weeks == 0 and i > 0:
            cost = _turnover_cost(tw, w, c)
            w = tw.copy()
        out.append(float(w @ r.values) - cost)
        g = w * (1 + r.values)
        w = g / g.sum()
    return pd.Series(out, index=R.index)


def trend_200(daily_px: pd.Series, weekly_ret: pd.Series, cash_ret: pd.Series, cost: float):
    """Invertido si el precio del viernes está sobre la media de 200 días; si no, caja."""
    sig = (daily_px > daily_px.rolling(200).mean()).resample("W-FRI").last().shift(1)
    sig = sig.reindex(weekly_ret.index).fillna(False).astype(float)
    switches = sig.diff().abs().fillna(0)
    return sig * weekly_ret.fillna(0) + (1 - sig) * cash_ret.reindex(weekly_ret.index).fillna(0) \
        - switches * cost


def dual_momentum(weekly_ret: pd.DataFrame, risky: list, safe: str, cash: str, cost: float,
                  lookback: int = 52, every: int = 4):
    """Decide cada `every` semanas (mensual, como la versión original de Antonacci)."""
    mom = (1 + weekly_ret.fillna(0)).rolling(lookback).apply(np.prod, raw=True) - 1
    choice = []
    for t in range(len(weekly_ret)):
        if t % every and choice:
            choice.append(choice[-1])
            continue
        row = mom.iloc[t]
        if row[risky].isna().all():
            choice.append(cash)
            continue
        best = row[risky].idxmax()
        choice.append(best if row[best] > row[cash] else safe)
    ch = pd.Series(choice, index=weekly_ret.index).shift(1).fillna(cash)
    r = pd.Series([weekly_ret.loc[d, a] for d, a in ch.items()], index=ch.index).fillna(0)
    return r - (ch != ch.shift(1)).astype(float) * cost * 2


def compare(strategies: dict[str, pd.Series], rf_weekly: pd.Series | None = None) -> dict:
    common = None
    for s in strategies.values():
        common = s.index if common is None else common.intersection(s.index)
    out = {}
    for name, s in strategies.items():
        r = s.reindex(common)
        perf = performance(r, 52, rf_weekly if rf_weekly is not None else 0.0)
        yearly = (1 + r).groupby(r.index.year).prod() - 1
        perf["por_anio"] = {int(k): round(float(v), 4) for k, v in yearly.items()}
        perf["curva"] = (1 + r).cumprod().round(4).tolist()
        out[name] = perf
    return {"fechas": [str(d.date()) for d in common], "estrategias": out}
