"""Tests con datos sintéticos de propiedades conocidas (no requieren internet)."""
import numpy as np
import pandas as pd
import pytest

from engine.backtest import walkforward as wf
from engine.models.regime import RegimeModel, conditional_stats, empirical_markov
from engine.portfolio import optimize as opt
from engine.risk import metrics, montecarlo


def synthetic_market(T=700, seed=3):
    """Dos regímenes: alcista calmo y crisis, con matriz de transición conocida."""
    rng = np.random.default_rng(seed)
    A = np.array([[0.97, 0.03], [0.10, 0.90]])
    s = [0]
    for _ in range(T - 1):
        s.append(rng.choice(2, p=A[s[-1]]))
    s = np.array(s)
    mu = np.array([[0.003, 0.0005, 0.006, 0.0008], [-0.012, 0.004, -0.03, 0.0008]])
    sd = np.array([[0.015, 0.01, 0.06, 0.0002], [0.04, 0.012, 0.12, 0.0002]])
    R = mu[s] + rng.normal(size=(T, 4)) * sd[s]
    idx = pd.date_range("2008-01-04", periods=T, freq="W-FRI")
    R = pd.DataFrame(R, index=idx, columns=["SPY", "IEF", "BTC", "BIL"])
    feat = pd.DataFrame({"ret_4s": R["SPY"].rolling(4).sum(),
                         "vol_4s": np.log(R["SPY"].rolling(4).std() + 1e-4)}, index=idx).dropna()
    return R, feat, s, A


def test_hmm_recovers_regimes():
    R, F, s, A = synthetic_market()
    m = RegimeModel((2, 3), n_inits=5).fit(F, asset_ret=R["SPY"])
    pr = m.filter(F)
    # las variables móviles de 4 semanas pueden generar un estado "de transición" extra
    assert m.fit_.n_states in (2, 3)
    pred_crisis = pr.values.argmax(1) == 0     # estado 0 del modelo = el peor
    truth_crisis = s[-len(pred_crisis):] == 1
    assert (pred_crisis == truth_crisis).mean() > 0.85
    sm = m.summary(pr)
    assert abs(sum(sm["probabilidades_hoy"]) - 1) < 1e-6
    assert np.allclose(np.array(sm["matriz_transicion"]).sum(1), 1)


def test_filter_is_causal():
    """Agregar datos futuros no cambia las probabilidades del pasado."""
    R, F, *_ = synthetic_market()
    m = RegimeModel((2,), n_inits=3).fit(F)
    p_short = m.filter(F.iloc[:400]).iloc[-1]
    p_long = m.filter(F).iloc[399]
    assert np.allclose(p_short.values, p_long.values)


def test_conditional_stats_and_markov():
    R, F, *_ = synthetic_market()
    m = RegimeModel((2,), n_inits=3).fit(F, asset_ret=R["SPY"])
    cs = conditional_stats(R, m.filter(F))
    worst, best = m.fit_.names
    assert cs[worst]["retorno_anual"]["SPY"] < cs[best]["retorno_anual"]["SPY"]
    em = empirical_markov(R["SPY"])
    assert np.allclose(np.array(em["matriz_transicion"]).sum(1), 1, atol=1e-3)


def test_hrp_and_cvar():
    R, *_ = synthetic_market()
    cov = R.cov()
    w = opt.hrp(cov)
    assert abs(w.sum() - 1) < 1e-9 and (w > 0).all()
    assert w["BTC"] < w["IEF"]             # el activo más volátil recibe menos peso
    wc = opt.min_cvar(R.values, names=R.columns, bounds=(0, 0.6))
    assert abs(wc.sum() - 1) < 1e-6 and wc.max() <= 0.6 + 1e-9


def test_black_litterman_moves_toward_view():
    cov = np.diag([0.04, 0.01, 0.25])
    w_mkt = np.array([0.6, 0.3, 0.1])
    pi = opt.implied_returns(cov, w_mkt)
    P = np.array([[0, 0, 1.0]])
    mu, _ = opt.black_litterman(cov, w_mkt, P, np.array([0.30]), np.array([0.8]))
    assert pi[2] < mu[2] < 0.30


def test_costs_discourage_small_trades():
    mu = np.array([0.08, 0.081])
    cov = np.diag([0.04, 0.04])
    w0 = np.array([1.0, 0.0])
    w = opt.mean_variance_costs(mu, cov, w0, np.array([0.02, 0.02]), risk_aversion=0.1)
    assert w[0] > 0.9                      # no vale la pena pagar 2% por 0.1% de ventaja


def test_metrics_and_montecarlo():
    R, F, *_ = synthetic_market()
    p = metrics.performance(R["SPY"])
    assert p["max_caida"] < 0 and p["vol"] > 0
    v = metrics.var_cvar(R["SPY"])
    assert v["cvar_historico"] >= v["var_historico"]
    m = RegimeModel((2,), n_inits=3).fit(F, asset_ret=R["SPY"])
    pr = m.filter(F)
    mc = montecarlo.regime_bootstrap(R, pr, m.fit_.transmat, pr.iloc[-1].values,
                                     np.array([0.85, 0, 0.15, 0]), n_sims=2000, horizon=26)
    assert 0 <= mc["prob_caida_mayor_35"] <= 1
    assert mc["retorno_percentiles"]["p5"] < mc["retorno_percentiles"]["p95"]


def test_walkforward_runs_with_costs():
    R, F, *_ = synthetic_market(T=520)
    out = wf.regime_strategy(R, F, costs=np.array([0.009, 0.009, 0.001, 0.0]),
                             caps=np.array([1, 1, 0.25, 1]), min_train=260, refit=26,
                             n_candidates=(2,), n_inits=2, min_history=52)
    assert len(out["ret"]) > 200
    assert np.allclose(out["weights"].sum(axis=1), 1)
    assert out["weights"]["BTC"].max() <= 0.25 + 1e-6
    cmp = wf.compare({"propia": out["ret"], "spy": R["SPY"]})
    assert set(cmp["estrategias"]) == {"propia", "spy"}
