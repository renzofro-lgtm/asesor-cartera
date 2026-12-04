"""Optimización de cartera.

- HRP (Hierarchical Risk Parity, López de Prado 2016): robusta, no invierte matrices
  mal condicionadas, no depende de pronósticos de retorno.
- Mínimo CVaR (Rockafellar-Uryasev 2000) como programa lineal sobre escenarios.
- Black-Litterman (1992, forma de He-Litterman): parte del equilibrio del mercado y
  ajusta por las "opiniones" de los agentes, cada una con su confianza.
- Mean-variance con costos de transacción y bandas: el optimizador "paga" por moverse.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import linkage, leaves_list
from scipy.optimize import linprog, minimize
from scipy.spatial.distance import squareform


# ------------------------------------------------------------------ HRP
def hrp(cov: pd.DataFrame) -> pd.Series:
    sd = np.sqrt(np.diag(cov.values))
    corr = cov.values / np.outer(sd, sd)
    dist = np.sqrt(np.clip((1 - corr) / 2, 0, 1))
    np.fill_diagonal(dist, 0)
    order = leaves_list(linkage(squareform(dist, checks=False), "single"))
    w = pd.Series(1.0, index=cov.index[order])
    clusters = [list(w.index)]
    while clusters:
        clusters = [c[i:j] for c in clusters for i, j in ((0, len(c) // 2), (len(c) // 2, len(c)))
                    if len(c) > 1]
        for k in range(0, len(clusters), 2):
            a, b = clusters[k], clusters[k + 1]
            va, vb = _cluster_var(cov, a), _cluster_var(cov, b)
            alpha = 1 - va / (va + vb)
            w[a] *= alpha
            w[b] *= 1 - alpha
    return w.reindex(cov.index)


def _cluster_var(cov: pd.DataFrame, items: list) -> float:
    c = cov.loc[items, items].values
    ivp = 1 / np.diag(c)
    ivp /= ivp.sum()
    return float(ivp @ c @ ivp)


# ------------------------------------------------------------------ CVaR
def min_cvar(scenarios: np.ndarray, alpha: float = 0.05, bounds=(0.0, 1.0),
             min_return: float | None = None, names=None) -> pd.Series:
    """scenarios: (S, N) retornos. Minimiza CVaR_alpha sujeto a sum(w)=1 y límites."""
    S, N = scenarios.shape
    # variables: w (N), z (1), u (S)
    c = np.r_[np.zeros(N), 1.0, np.full(S, 1 / (alpha * S))]
    A_ub = np.hstack([-scenarios, -np.ones((S, 1)), -np.eye(S)])
    b_ub = np.zeros(S)
    if min_return is not None:
        A_ub = np.vstack([A_ub, np.r_[-scenarios.mean(0), 0, np.zeros(S)]])
        b_ub = np.r_[b_ub, -min_return]
    A_eq = np.r_[np.ones(N), 0, np.zeros(S)][None]
    lo, hi = bounds
    bnds = [(lo, hi)] * N + [(None, None)] + [(0, None)] * S
    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=[1], bounds=bnds, method="highs")
    if not res.success:
        raise RuntimeError(res.message)
    return pd.Series(res.x[:N], index=names)


# ------------------------------------------------------------------ Black-Litterman
def implied_returns(cov: np.ndarray, w_mkt: np.ndarray, delta: float = 2.5) -> np.ndarray:
    return delta * cov @ w_mkt


def black_litterman(cov: np.ndarray, w_mkt: np.ndarray, P: np.ndarray, Q: np.ndarray,
                    confidence: np.ndarray, tau: float = 0.05, delta: float = 2.5):
    """confidence ∈ (0,1] por opinión (Idzorek simplificado): 1 = certeza, 0 = se ignora.

    Devuelve (mu_posterior, cov_posterior)."""
    pi = implied_returns(cov, w_mkt, delta)
    base = np.diag(P @ (tau * cov) @ P.T)
    conf = np.clip(confidence, 1e-3, 0.999)
    omega = np.diag(base * (1 - conf) / conf)
    ts = tau * cov
    M = np.linalg.inv(np.linalg.inv(ts) + P.T @ np.linalg.inv(omega) @ P)
    mu = M @ (np.linalg.inv(ts) @ pi + P.T @ np.linalg.inv(omega) @ Q)
    return mu, cov + M


# ------------------------------------------------------------------ MV con costos
def mean_variance_costs(mu: np.ndarray, cov: np.ndarray, w0: np.ndarray, costs: np.ndarray,
                        risk_aversion: float = 3.0, lb=None, ub=None,
                        max_vol: float | None = None) -> np.ndarray:
    """max  mu'w − (λ/2) w'Σw − Σ c_i |w_i − w0_i|   s.a. Σw = 1, lb ≤ w ≤ ub, vol ≤ max_vol."""
    N = len(mu)
    lb = np.zeros(N) if lb is None else lb
    ub = np.ones(N) if ub is None else ub

    def obj(w):
        return -(mu @ w - 0.5 * risk_aversion * w @ cov @ w
                 - costs @ np.sqrt((w - w0) ** 2 + 1e-10))

    cons = [{"type": "eq", "fun": lambda w: w.sum() - 1}]
    if max_vol:
        cons.append({"type": "ineq", "fun": lambda w: max_vol**2 - w @ cov @ w})
    start = np.clip(w0, lb, ub)
    start = start / start.sum() if start.sum() > 0 else np.full(N, 1 / N)
    res = minimize(obj, start, method="SLSQP", bounds=list(zip(lb, ub)), constraints=cons,
                   options={"maxiter": 500, "ftol": 1e-10})
    w = np.clip(res.x, 0, None)
    return w / w.sum()


def apply_band(w_target: np.ndarray, w_current: np.ndarray, band: float,
               caps: np.ndarray | None = None) -> np.ndarray:
    """Solo se mueve si algún peso se desvía más que la banda; entonces va al objetivo.
    Excepción: si la deriva del mercado llevó un activo por encima de su tope, se rebalancea
    igual (el tope de riesgo manda sobre el ahorro de comisiones)."""
    breach = caps is not None and np.any(w_current > caps + 1e-9)
    if np.max(np.abs(w_target - w_current)) < band and not breach:
        return w_current
    return w_target
