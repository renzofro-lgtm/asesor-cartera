"""Corre el pipeline completo con datos simulados (sin red) para validar que no rompe."""
import json
import numpy as np
import pandas as pd
import pytest

from engine import pipeline
from engine.data import fetch


@pytest.fixture
def fake_data(monkeypatch, tmp_path):
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2004-01-01", "2026-11-30")
    def gbm(mu, sd, n=len(idx)):
        return 100 * np.exp(np.cumsum(rng.normal(mu / 252, sd / np.sqrt(252), n)))
    def yf_close(tickers, start="2004-01-01"):
        df = pd.DataFrame({t: gbm(0.07, 0.2) for t in tickers}, index=idx)
        if "BIL" in df:
            df["BIL"] = 100 * np.exp(np.arange(len(idx)) * 0.02 / 252)
        return df.loc[start:]
    def btc(symbol="BTCUSDT", start=None):
        d = pd.date_range("2017-08-17", "2026-11-30")
        return pd.Series(4000 * np.exp(np.cumsum(rng.normal(0.4/365, 0.7/np.sqrt(365), len(d)))), index=d)
    def fred(series=None, start=None):
        d = pd.bdate_range("2000-01-01", "2026-11-30")
        return pd.DataFrame({"VIXCLS": 18 + 5*np.sin(np.arange(len(d))/200) + rng.normal(0,1,len(d)).cumsum()*0.01,
                             "T10Y3M": 1 + np.sin(np.arange(len(d))/500), "DFF": 2.0,
                             "DGS10": 4.0, "CPIAUCSL": np.linspace(170, 320, len(d))}, index=d).abs()
    monkeypatch.setattr(fetch, "yf_close", yf_close)
    monkeypatch.setattr(fetch, "binance_klines", btc)
    monkeypatch.setattr(fetch, "fred", fred)
    monkeypatch.setattr(fetch, "data912_live", lambda k: pd.DataFrame())
    monkeypatch.setattr(fetch, "dolares", lambda: pd.DataFrame())
    monkeypatch.setattr(fetch, "binance_universe", lambda q="USDT": pd.DataFrame(
        {"symbol": ["BTCUSDT", "ETHUSDT", "USDCUSDT"], "base": ["BTC", "ETH", "USDC"], "quote": ["USDT"]*3}))
    monkeypatch.setattr(fetch, "binance_24h", lambda: pd.DataFrame(
        {"symbol": ["BTCUSDT", "ETHUSDT", "USDCUSDT"], "lastPrice": [90000, 3000, 1],
         "priceChangePercent": [1, 2, 0], "quoteVolume": [1e9, 5e8, 1e9]}))
    monkeypatch.setattr(pipeline, "OUT", tmp_path)
    S = pipeline.load_settings()
    S["regimenes"]["inicializaciones"] = 3
    S["montecarlo"]["simulaciones"] = 2000
    S["regimenes"]["reentrenar_cada_semanas"] = 52
    monkeypatch.setattr(pipeline, "load_settings", lambda: S)
    return tmp_path


def test_pipeline_end_to_end(fake_data):
    pipeline.run(weekly=True)
    meta = json.loads((fake_data / "meta.json").read_text())
    bad = {k: v for k, v in meta["estado"].items() if v != "ok"}
    assert not bad, bad
    for f in ["regimen_mercado", "regimen_btc", "tecnico_core", "universo", "macro", "cartera", "backtest"]:
        json.loads((fake_data / f"{f}.json").read_text())
    cart = json.loads((fake_data / "cartera.json").read_text())
    assert "prob_caida_mayor_35" in cart["montecarlo"]
    bt = json.loads((fake_data / "backtest.json").read_text())
    assert "Regímenes de Markov" in bt["estrategias"]
