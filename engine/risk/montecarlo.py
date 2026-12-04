"""Monte Carlo con cambio de régimen.

En vez de suponer retornos normales e independientes, se simula:
1. el camino de regímenes con la matriz de transición del HMM, partiendo de las
   probabilidades de hoy;
2. en cada semana, un vector de retornos REAL de la historia (todos los activos a la vez,
   así se preservan correlaciones y colas gordas) sorteado entre las semanas que
   pertenecían a ese régimen (bootstrap condicional).
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def regime_bootstrap(weekly_ret: pd.DataFrame, probs: pd.DataFrame, transmat: np.ndarray,
                     p0: np.ndarray, weights: np.ndarray, horizon: int = 52,
                     n_sims: int = 20000, seed: int = 7, dd_limit: float = 0.35) -> dict:
    rng = np.random.default_rng(seed)
    P = probs.shift(1).reindex(weekly_ret.index).dropna()
    R = weekly_ret.reindex(P.index).dropna()
    lab = P.reindex(R.index).values.argmax(1)
    pools = [R.values[lab == k] for k in range(transmat.shape[0])]
    fallback = R.values
    n = transmat.shape[0]
    cum = np.cumsum(transmat, 1)

    state = rng.choice(n, size=n_sims, p=p0 / p0.sum())
    wealth = np.ones(n_sims)
    peak = np.ones(n_sims)
    mdd = np.zeros(n_sims)
    paths = np.empty((horizon, n_sims))
    for t in range(horizon):
        rets = np.empty(n_sims)
        for k in range(n):
            idx = np.where(state == k)[0]
            if idx.size == 0:
                continue
            pool = pools[k] if len(pools[k]) >= 8 else fallback
            draw = pool[rng.integers(0, len(pool), idx.size)]
            rets[idx] = draw @ weights
        wealth *= 1 + rets
        peak = np.maximum(peak, wealth)
        mdd = np.minimum(mdd, wealth / peak - 1)
        paths[t] = wealth
        u = rng.random(n_sims)
        state = (u[:, None] > cum[state]).sum(1)
        state = np.minimum(state, n - 1)

    final = wealth - 1
    pct = [5, 25, 50, 75, 95]
    return {
        "horizonte_semanas": horizon, "simulaciones": n_sims,
        "retorno_percentiles": dict(zip([f"p{p}" for p in pct],
                                        np.percentile(final, pct).round(4).tolist())),
        "retorno_esperado": float(final.mean()),
        "prob_perdida": float((final < 0).mean()),
        "max_caida_percentiles": dict(zip([f"p{p}" for p in pct],
                                          np.percentile(mdd, pct).round(4).tolist())),
        f"prob_caida_mayor_{int(dd_limit*100)}": float((mdd <= -dd_limit).mean()),
        "abanico": {f"p{p}": np.percentile(paths, p, axis=1).round(4).tolist()
                    for p in (5, 25, 50, 75, 95)},
    }


STRESS = {
    "Crisis 2008 (oct-07 a mar-09)": ("2007-10-09", "2009-03-09"),
    "COVID 2020 (feb a mar)": ("2020-02-19", "2020-03-23"),
    "Bajista 2022 (ene a oct)": ("2022-01-03", "2022-10-12"),
    "Cripto invierno 2018": ("2017-12-17", "2018-12-15"),
    "Shock aranceles 2025 (feb a abr)": ("2025-02-19", "2025-04-08"),
}


def stress_tests(daily_px: pd.DataFrame, weights: dict[str, float]) -> list[dict]:
    """Rendimiento de la cartera actual si se repitieran episodios históricos.
    Activos sin historia en el episodio se marcan (no se inventa su comportamiento)."""
    out = []
    for name, (a, b) in STRESS.items():
        seg = daily_px.loc[a:b]
        row = {"escenario": name, "desde": a, "hasta": b, "por_activo": {}, "sin_datos": []}
        tot, wsum = 0.0, 0.0
        for t, w in weights.items():
            if t not in seg or seg[t].dropna().shape[0] < 2:
                row["sin_datos"].append(t)
                continue
            s = seg[t].dropna()
            r = float(s.iloc[-1] / s.iloc[0] - 1)
            row["por_activo"][t] = round(r, 4)
            tot += w * r
            wsum += w
        row["cartera"] = round(tot, 4) if wsum else None
        row["cobertura_peso"] = round(wsum, 4)
        out.append(row)
    return out
