"""De régimen a cartera: Black-Litterman con opiniones condicionales al régimen.

Por qué no media-varianza directa: los retornos esperados estimados por régimen tienen
muchísimo error (con 140 semanas, el error estándar del retorno anual del SPY ronda ±12 pp).
La media-varianza toma esos números como verdad y concentra la cartera en el activo con
la estimación más afortunada.

Acá, en cambio:
1. El punto de partida (prior) es una cartera de referencia: el benchmark o tu política.
   Sin evidencia fuerte, la recomendación es no moverse de ahí.
2. Cada activo aporta una "opinión": su retorno esperado bajo la mezcla de regímenes
   pronosticada para la semana próxima.
3. La confianza en cada opinión sale de su significancia estadística (estadístico t con
   la muestra efectiva). Opiniones ruidosas casi no mueven la cartera.
4. La optimización final paga costos de transacción y respeta topes y volatilidad máxima.
"""
from __future__ import annotations

import numpy as np

from .optimize import black_litterman, mean_variance_costs


def regime_mixture(p_next: np.ndarray, stats: dict, names: list[str], n_assets: int,
                   periods: int = 52):
    """Media y covarianza anualizadas de la mezcla de regímenes, y muestra efectiva."""
    mu = np.zeros(n_assets)
    second = np.zeros((n_assets, n_assets))
    n_eff = 0.0
    for k, nm in enumerate(names):
        if nm not in stats:
            continue
        mk, ck = stats[nm]["_mu"], stats[nm]["_cov"]
        mu += p_next[k] * mk
        second += p_next[k] * (ck + np.outer(mk, mk))
        n_eff += p_next[k] * stats[nm]["semanas_equivalentes"]
    cov = (second - np.outer(mu, mu)) * periods + np.eye(n_assets) * 1e-6
    return mu * periods, cov, n_eff


def bl_regime_target(mu_reg: np.ndarray, cov: np.ndarray, n_eff: float, w_prior: np.ndarray,
                     w_now: np.ndarray, costs: np.ndarray, caps: np.ndarray, *,
                     delta: float = 2.5, tau: float = 0.05, max_conf: float = 0.6,
                     max_vol: float | None = None, periods: int = 52) -> dict:
    N = len(mu_reg)
    sd_annual = np.sqrt(np.diag(cov))
    se = sd_annual / np.sqrt(max(n_eff, 1) / periods)      # error estándar del retorno anual
    t = np.abs(mu_reg) / np.where(se > 0, se, np.inf)
    conf = np.clip(t / (t + 2.0), 0.0, max_conf)            # t=2 -> 0.5 ; t=0.5 -> 0.2
    has_view = conf > 0.02
    P = np.eye(N)[has_view]
    if P.shape[0]:
        mu_post, cov_post = black_litterman(cov, w_prior, P, mu_reg[has_view], conf[has_view],
                                            tau=tau, delta=delta)
    else:
        from .optimize import implied_returns
        mu_post, cov_post = implied_returns(cov, w_prior, delta), cov
    w = mean_variance_costs(mu_post, cov_post, w_now, costs, risk_aversion=delta,
                            ub=caps, max_vol=max_vol)
    return {"w": w, "mu_post": mu_post, "conf": conf, "t": t, "mu_reg": mu_reg}
