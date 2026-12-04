"""Regímenes de mercado con cadenas de Markov.

Dos modelos complementarios:

1. HMM (modelo oculto de Markov) gaussiano multivariable. El régimen no se observa:
   se infiere de varias variables a la vez (retorno, volatilidad, estrés de crédito,
   curva, VIX). Da la probabilidad de cada régimen hoy, la matriz de transición,
   la duración esperada y el pronóstico a k semanas.

2. Cadena de Markov empírica sobre estados observables (quintiles de retorno semanal).
   Transparente y fácil de auditar: "cuando la semana fue de fuerte baja, la siguiente
   fue X con frecuencia p, en N casos".

Regla anti-sesgo: las probabilidades históricas se calculan con el filtro hacia
adelante (solo información disponible hasta cada fecha). Nunca se usan las suavizadas
(forward-backward) para decidir, porque miran el futuro.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd
from hmmlearn.hmm import GaussianHMM
from scipy.special import logsumexp
from scipy.stats import multivariate_normal

WEEK = "W-FRI"


# ------------------------------------------------------------------ features
def market_features(px: pd.DataFrame, macro: pd.DataFrame | None = None,
                    equity: str = "SPY") -> pd.DataFrame:
    """Variables semanales para el régimen de mercado.

    px: cierres diarios con al menos `equity`; opcionalmente HYG e IEF (estrés de crédito).
    macro: FRED diario con VIXCLS y T10Y3M si están.
    """
    d = np.log(px[equity]).diff()
    f = pd.DataFrame(index=px.resample(WEEK).last().index)
    f["ret_4s"] = np.log(px[equity]).resample(WEEK).last().diff(4)
    f["vol_4s"] = np.log(d.rolling(20).std().resample(WEEK).last() * np.sqrt(252))
    if {"HYG", "IEF"} <= set(px.columns):
        credit = np.log(px["HYG"] / px["IEF"]).resample(WEEK).last()
        f["credito_4s"] = credit.diff(4)
    if macro is not None and not macro.empty:
        m = macro.resample(WEEK).last()
        if "VIXCLS" in m:
            f["vix_log"] = np.log(m["VIXCLS"]).reindex(f.index).ffill(limit=2)
        if "T10Y3M" in m:
            f["curva"] = m["T10Y3M"].reindex(f.index).ffill(limit=2)
    return f.dropna()


def crypto_features(btc: pd.Series) -> pd.DataFrame:
    lr = np.log(btc)
    d = lr.diff()
    f = pd.DataFrame(index=btc.resample(WEEK).last().index)
    w = lr.resample(WEEK).last()
    f["ret_4s"] = w.diff(4)
    f["vol_4s"] = np.log(d.rolling(28).std().resample(WEEK).last() * np.sqrt(365))
    f["dist_ma50s"] = w - w.rolling(50).mean()     # posición en el ciclo
    return f.dropna()


# ------------------------------------------------------------------ HMM
@dataclass
class RegimeFit:
    n_states: int
    names: list[str]
    transmat: np.ndarray        # ordenada: fila = desde, columna = hacia
    means: np.ndarray           # en espacio estandarizado
    covars: np.ndarray
    startprob: np.ndarray
    mu_x: np.ndarray
    sd_x: np.ndarray
    features: list[str]
    bic_by_n: dict
    loglik: float


class RegimeModel:
    def __init__(self, n_candidates=(2, 3, 4, 5), n_inits: int = 12, seed: int = 0,
                 min_occupancy: float = 0.04):
        self.n_candidates = n_candidates
        self.n_inits = n_inits
        self.seed = seed
        self.min_occupancy = min_occupancy
        self.fit_: RegimeFit | None = None

    @staticmethod
    def _n_params(n, d):
        return (n - 1) + n * (n - 1) + n * d + n * d * (d + 1) / 2

    def fit(self, F: pd.DataFrame, asset_ret: pd.Series | None = None) -> "RegimeModel":
        """F: features semanales. asset_ret: retorno semanal del activo, para nombrar estados."""
        mu, sd = F.mean().values, F.std().values
        X = (F.values - mu) / sd
        T, d = X.shape
        rng = np.random.RandomState(self.seed)
        best_by_n, bic = {}, {}
        for n in self.n_candidates:
            if T < 5 * self._n_params(n, d):  # menos de 5 observaciones por parámetro
                continue
            best = None
            for _ in range(self.n_inits):
                m = GaussianHMM(n_components=n, covariance_type="full", n_iter=500, tol=1e-5,
                                min_covar=1e-3, random_state=rng.randint(1e9))
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    try:
                        m.fit(X)
                        ll = m.score(X)
                    except Exception:
                        continue
                occ = np.bincount(m.predict(X), minlength=n) / T
                if occ.min() < self.min_occupancy or not np.isfinite(ll):
                    continue
                if best is None or ll > best[1]:
                    best = (m, ll)
            if best:
                best_by_n[n] = best
                bic[n] = -2 * best[1] + self._n_params(n, d) * np.log(T)
        if not bic:
            raise RuntimeError("Ningún HMM convergió con ocupación mínima")
        n = min(bic, key=bic.get)
        m, ll = best_by_n[n]

        # Nombres y orden a partir de las características de cada estado (retorno y
        # volatilidad contemporáneos, estandarizados), no de lo que pasó después.
        cols = list(F.columns)
        rz = m.means_[:, cols.index("ret_4s")] if "ret_4s" in cols else m.means_[:, 0]
        vz = m.means_[:, cols.index("vol_4s")] if "vol_4s" in cols else np.zeros(n)
        cz = m.means_[:, cols.index("curva")] if "curva" in cols else None
        order = np.argsort(rz - vz)                      # de peor a mejor
        A = m.transmat_[np.ix_(order, order)]
        self.fit_ = RegimeFit(
            n_states=n, names=_name_states(rz[order], vz[order],
                                           cz[order] if cz is not None else None),
            transmat=A, means=m.means_[order], covars=m.covars_[order],
            startprob=m.startprob_[order], mu_x=mu, sd_x=sd, features=list(F.columns),
            bic_by_n={int(k): float(v) for k, v in bic.items()}, loglik=float(ll))
        return self

    # ---- inferencia sin mirar el futuro
    def filter(self, F: pd.DataFrame) -> pd.DataFrame:
        f = self.fit_
        X = (F[f.features].values - f.mu_x) / f.sd_x
        logB = np.column_stack([multivariate_normal(f.means[k], f.covars[k], allow_singular=True)
                                .logpdf(X) for k in range(f.n_states)])
        logA = np.log(f.transmat + 1e-300)
        la = np.log(f.startprob + 1e-300) + logB[0]
        la -= logsumexp(la)
        out = [la]
        for t in range(1, len(X)):
            la = logsumexp(out[-1][:, None] + logA, axis=0) + logB[t]
            la -= logsumexp(la)
            out.append(la)
        return pd.DataFrame(np.exp(np.array(out)), index=F.index, columns=f.names)

    def summary(self, probs: pd.DataFrame) -> dict:
        f = self.fit_
        A = f.transmat
        p = probs.iloc[-1].values
        cur = int(np.argmax(p))
        seq = probs.values.argmax(1)
        run = int(np.argmax(seq[::-1] != cur)) if (seq != cur).any() else len(seq)
        evals, evecs = np.linalg.eig(A.T)
        stat = np.real(evecs[:, np.argmin(np.abs(evals - 1))])
        stat = stat / stat.sum()
        fc = {f"{k}s": (p @ np.linalg.matrix_power(A, k)).round(4).tolist() for k in (1, 4, 13, 26)}
        return {
            "fecha": str(probs.index[-1].date()),
            "estados": f.names,
            "probabilidades_hoy": p.round(4).tolist(),
            "regimen_actual": f.names[cur],
            "confianza": float(p[cur]),
            "semanas_en_regimen": run,
            "duracion_esperada_semanas": (1 / np.clip(1 - np.diag(A), 1e-4, None)).round(1).tolist(),
            "prob_seguir_proxima_semana": float(A[cur, cur]),
            "matriz_transicion": A.round(4).tolist(),
            "pronostico": fc,
            "distribucion_largo_plazo": stat.round(4).tolist(),
            "variables": f.features,
            "bic_por_n_estados": f.bic_by_n,
            "medias_estandarizadas": f.means.round(3).tolist(),
        }


def _name_states(rz: np.ndarray, vz: np.ndarray, cz: np.ndarray | None = None) -> list[str]:
    """Nombre por nivel de volatilidad (lo que más distingue regímenes) y tendencia.
    rz, vz, cz: retorno 4s, volatilidad y pendiente de curva medios, en desvíos estándar."""
    names = []
    for r, v in zip(rz, vz):
        if v > 1.0:
            nm = "Crisis" if r < -0.3 else "Estrés"
        elif v > 0.25:
            nm = "Volatilidad elevada"
        elif v >= -0.5:
            nm = "Normal"
        else:
            nm = "Calma"
        if nm not in ("Crisis",) and r > 0.3:
            nm += " alcista"
        elif nm not in ("Crisis",) and r < -0.3:
            nm += " bajista"
        names.append(nm)
    for nm in set(names):                       # desambiguar: curva, luego volatilidad
        idx = [i for i, x in enumerate(names) if x == nm]
        if len(idx) < 2:
            continue
        if cz is not None and len(idx) == 2 and abs(cz[idx[0]] - cz[idx[1]]) > 0.5:
            for i in idx:
                names[i] = f"{nm}, curva {'invertida/plana' if cz[i] == min(cz[j] for j in idx) else 'positiva'}"
        else:
            for rank, i in enumerate(sorted(idx, key=lambda i: vz[i])):
                names[i] = f"{nm} {rank + 1}"
    return names


def conditional_stats(weekly_ret: pd.DataFrame, probs: pd.DataFrame,
                      periods: int = 52) -> dict:
    """Retorno, volatilidad y correlación anualizados de cada activo condicionales al régimen,
    ponderando cada semana por la probabilidad (filtrada) del régimen al INICIO de la semana."""
    P = probs.shift(1).reindex(weekly_ret.index).dropna()
    R = weekly_ret.reindex(P.index).dropna()
    P = P.reindex(R.index)
    out = {}
    for name in P.columns:
        w = P[name].values
        if w.sum() < 10:
            continue
        w = w / w.sum()
        mu = (R.values * w[:, None]).sum(0)
        dev = R.values - mu
        cov = (dev * w[:, None]).T @ dev
        sd = np.sqrt(np.diag(cov))
        out[name] = {
            "retorno_anual": dict(zip(R.columns, (mu * periods).round(4))),
            "vol_anual": dict(zip(R.columns, (sd * np.sqrt(periods)).round(4))),
            "correlacion": pd.DataFrame(cov / np.where(np.outer(sd, sd) > 0, np.outer(sd, sd), np.nan), index=R.columns,
                                        columns=R.columns).round(3).to_dict(),
            "semanas_equivalentes": float(P[name].sum()),
            "_mu": mu, "_cov": cov,
        }
    return out


# ------------------------------------------------------------------ Markov empírico
BINS = ["Fuerte baja", "Baja", "Lateral", "Suba", "Fuerte suba"]


def empirical_markov(weekly_ret: pd.Series, n_bins: int = 5) -> dict:
    """Cadena de Markov sobre quintiles de retorno semanal.

    Los cortes se fijan con toda la historia (es descriptivo, no se usa para operar)."""
    r = weekly_ret.dropna()
    edges = np.quantile(r, np.linspace(0, 1, n_bins + 1))
    edges[0], edges[-1] = -np.inf, np.inf
    s = np.digitize(r, edges[1:-1])
    C = np.zeros((n_bins, n_bins))
    for a, b in zip(s[:-1], s[1:]):
        C[a, b] += 1
    P = C / C.sum(1, keepdims=True)
    cur = int(s[-1])
    nxt_mean = [float(r.values[1:][s[:-1] == k].mean()) for k in range(n_bins)]
    labels = BINS if n_bins == 5 else [f"Q{i+1}" for i in range(n_bins)]
    return {
        "estados": labels,
        "cortes_retorno_semanal": [round(float(e), 4) for e in edges[1:-1]],
        "matriz_transicion": P.round(4).tolist(),
        "conteos": C.astype(int).tolist(),
        "estado_actual": labels[cur],
        "prob_proxima_semana": P[cur].round(4).tolist(),
        "retorno_medio_semana_siguiente": [round(x, 5) for x in nxt_mean],
        "muestras": int(len(r)),
    }
